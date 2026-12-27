"""What a composer holds when Send is pressed, what its host's models can be sent, and the checks a tab makes
before it sends anything: the ones that need no host, in the words and order the chat has always used."""
import base64
import binascii
import copy
from dataclasses import dataclass, field
from gettext import gettext as _

from .attached_text import is_text
from .engine.own import read_capabilities
from .knowledge import validate_rag
from .providers import validate_url
from .records import ModelTarget, RequestSettings, ViewState, WireOptions
from .sent_files import is_pdf_type, remove_documents


def is_document(attachment):
    """Whether an attachment is a PDF: a composer's base64 by its first bytes, or a turn's (artifact id, media
    type) by its type. A text is none, whatever it begins with (`attached_text`)."""
    if is_text(attachment):
        return False
    if isinstance(attachment, (tuple, list)):
        return len(attachment) > 1 and is_pdf_type(attachment[1])
    head = str(attachment).split(',', 1)[-1][:8]
    try:
        return base64.b64decode(head + '=' * (-len(head) % 4)).startswith(b'%PDF-')
    except (ValueError, binascii.Error):
        return False


def is_image(attachment):
    """Whether an attachment is an image: neither a PDF nor a text."""
    return not is_text(attachment) and not is_document(attachment)


def unavailable(capabilities, mode):
    """Why a session of this mode cannot use a host with these capabilities, or ''."""
    if mode != 'chat' and not capabilities.raw_generate:
        return _('This server does not offer single responses. Open a chat to use it.')
    return ''


@dataclass(frozen=True)
class ComposerInput:
    """What the composer and its options held when Send was pressed."""
    prompt: str = ''
    images: tuple = ()
    host: dict | None = None
    model: str | None = None
    thinking: bool | str | None = None
    speed: str | None = None
    verbosity: str | None = None
    options: dict = field(default_factory=dict)
    # Output format, tools, and keep-alive, with the text they were parsed from.
    request: dict = field(default_factory=dict)
    system: str | None = None
    logprobs: bool = False
    top_logprobs: int | None = None
    show_stats: bool = True
    knowledge: dict = field(default_factory=dict)
    query_override: str = ''
    # Values the panel holds for options the host or model lacks: stored, never sent.
    unsent: dict = field(default_factory=dict)
    # None while unknown; False when the model cannot read images.
    image_support: bool | None = None
    capabilities_loading: bool = False

    def settings(self, url=None, endpoint='chat', history_images_omitted=False,
                 draft_settings=None, extra=None):
        """The one place a composer's values are sorted into what is sent and what is kept.

        The result shares nothing with the widgets it was read from.
        """
        request = self.request
        target = ModelTarget(self.host['id'], url, self.model, self.host.get('name')) if self.host else None
        wire = WireOptions(options=self.options, system=self.system, thinking=self.thinking,
                           format=request.get('format'), keep_alive=request.get('keep_alive'),
                           tools=request.get('tools'), logprobs=self.logprobs,
                           top_logprobs=self.top_logprobs, speed=self.speed, verbosity=self.verbosity)
        view = ViewState(show_stats=self.show_stats, output_mode=request.get('output_mode', 'text'),
                         schema_text=request.get('schema_text', ''),
                         tools_enabled=request.get('tools_enabled', False),
                         tools_text=request.get('tools_text', ''), knowledge=self.knowledge,
                         query_override=self.query_override, draft_settings=draft_settings or {},
                         unsent=self.unsent,
                         extra=extra or {})
        return copy.deepcopy(RequestSettings(target, wire, view, endpoint, history_images_omitted))


class ModelLimits:
    """What a host's models can be sent, from what the engine said of them (`models/get`, `models/list`), which
    the window's directory keeps a copy of.

    A view and the validation behind it ask the same instance. The directory
    drops its copy when the host's models change, so the last record seen is
    kept here and a request is checked against what the options panel was showing.
    """
    def __init__(self, context):
        self.context = context
        self._seen = (None, None)

    def of(self, host, model):
        """The record for `model` on the host record `host`; the provider's own while details are unknown."""
        directory = self.context.directory
        if not host or not model:
            return directory.capabilities(host)
        key = (host['id'], host['hostname'], model)
        found = directory.model(host['id'], model)
        if found is not None and 'capabilities' in found:
            self._seen = (key, read_capabilities(found['capabilities']))
        elif self._seen[0] != key:
            return directory.capabilities(host)
        return self._seen[1]


def check_target(context, host, model):
    """The validated address of the host record `host`, or ValueError saying what has to change first."""
    if not host:
        raise ValueError(_('No host configured.'))
    hostname = validate_url(host['hostname'])
    if not model:
        raise ValueError(_('Select an available model before sending.'))
    # By server, as the engine's own refusal is: another record of the same type at the address is the same.
    if context.directory.unloading_key(host, model) in context.directory.unloading:
        raise ValueError(_('Wait for this model to finish unloading before sending.'))
    return hostname


def check_send(context, limits, composer, mode='chat', history_images=False, extra=None):
    """The RequestSettings a composer's turn sends, or the error that keeps it from being sent, from the checks
    that ask no host, in the order the chat always made them: the target, what the host offers, the images,
    the options the host and model take, the sources. ValueError, `InvalidTools` and `InvalidSchema` (raised by
    the panel as it is read) and ProviderError are the reasons; nothing is stored. `history_images` says whether
    the session's earlier turns hold images."""
    hostname = check_target(context, composer.host, composer.model)
    offered = context.directory.capabilities(composer.host)
    reason = unavailable(offered, mode)
    if reason:
        raise ValueError(reason)
    documents = [item for item in composer.images if is_document(item)]
    images = [item for item in composer.images if is_image(item)]
    if composer.capabilities_loading and (images or documents or history_images):
        raise ValueError(_('Wait for image support to be checked before sending.'))
    if composer.image_support is False and images:
        raise ValueError(_('Remove draft images or select a vision model to send.'))
    # A chat's PDF goes to any model, as its text to one that reads none (`pdf_text`); nothing else takes one.
    if documents and mode != 'chat':
        raise ValueError(remove_documents())
    settings = composer.settings(hostname, mode, extra=extra,
                                 history_images_omitted=composer.image_support is False and history_images)
    offered.require(settings.wire, composer.host)
    limits.of(composer.host, composer.model).require(settings.wire, composer.host, composer.model)
    if mode == 'chat' and settings.view.knowledge.get('enabled'):
        validate_rag(settings.view.knowledge)
    return settings
