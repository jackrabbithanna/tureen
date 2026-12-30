"""An image generation as a run of the engine: the request a tab or a `generate_image` call fills in, the kind
that makes the images, and a run read back from its events; no widgets."""
from gettext import gettext as _
import base64
import binascii
import copy
import json
import uuid
from dataclasses import dataclass, replace
from typing import Any, Optional

import jsonschema
from gi.repository import Gio

from .artifact_ids import ArtifactError, artifact_url, parse_artifact_url
from .chat_run import GONE, CannotSend
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import RunKind, Stopped
from .image_convert import in_formats
from .image_generation import ImageParameters, check_request, parse_result, told, unavailable, with_defaults
from .providers import RequestCancelled, validate_url
from .records import ImageSettings, ModelTarget
from .tools.tureen import GENERATE_IMAGE

TOOL = 'generate_image'
# The handle kind of each image a run makes: `image#3`, numbered in its session.
HANDLE = 'image'
# The formats references are sent in. Every image API takes PNG and JPEG; WebP, GIF and the rest that can be
# attached are not taken by all of them, so they are made PNG rather than refused by one model and not another.
REFERENCE_FORMATS = ('png', 'jpeg')
# The tool's own names for two settings, and the names the settings form and the hosts give them.
NAMED = {'aspect_ratio': 'aspect_ratio', 'count': 'n'}


@dataclass
class Prepared:
    """A request that can be sent: its host's connection, its settings as sent, and what the model takes."""
    connection: Any
    # Its options as they are sent: the model's PNG default applied.
    settings: ImageSettings
    prompt: str
    references: list
    parameters: ImageParameters


def prepare(context, host, settings, prompt, references=(), entry=None):
    """A request ready to send, or ValueError saying what has to change first.

    `host` is the host record `settings.target` names, and `entry` the model's
    entry in that host's list of image models.
    """
    target = settings.target
    if host is None or target is None or target.host_id != host['id']:
        raise ValueError(_('Select an available model before sending.'))
    connection = context.connection(host)
    reason = unavailable(connection.capabilities)
    if reason:
        raise ValueError(reason)
    if not target.model:
        raise ValueError(_('Select an available model before sending.'))
    parameters = connection.image_parameters(entry)
    reason = check_request(prompt, references, settings.options, connection.capabilities, parameters)
    if reason:
        raise ValueError(reason)
    resolved = replace(settings, options=with_defaults(settings.options, parameters), target=ModelTarget(
        host['id'], validate_url(host['hostname']), target.model, host.get('name')))
    return Prepared(connection, resolved, prompt, copy.deepcopy(list(references)), parameters)


# The request.

def session_title(prompt):
    """The first line of the first prompt."""
    return next(iter(prompt.strip().splitlines()), '')[:60] or 'Image'


def request_record(settings):
    """The request record of an image: its target, and the settings chosen, by the names of `OPTIONS`."""
    target = settings.target
    return rec.request_record('image', target=rec.target(target.host_id, target.model),
                              options=copy.deepcopy(settings.options))


def request_message(prompt, attachments=(), context_id=None, message_id=None, draft=None, project_id=None):
    """The message that starts an image: its prompt as text, then each reference, an artifact's (id, media type),
    by its URL. `draft` is the (id, revision) of the draft it was written in,
    `project_id` the project the session it makes is put in."""
    parts = [rec.text_part(prompt)] if prompt else []
    parts += [rec.url_part(artifact_url(artifact_id), media_type) for artifact_id, media_type in attachments]
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                       metadata=rec.start_metadata(draft, project_id=project_id))


def send_params(settings, prompt, attachments=(), context_id=None, draft=None, project_id=None):
    """`SendMessage` params that start an image in the session `context_id`, or in a new one; the run consumes
    the draft (id, revision) `draft` names."""
    return rec.send_params(request_message(prompt, attachments, context_id, draft=draft, project_id=project_id),
                           request_record(settings))


def request_from_generate_image(arguments, target=None, resolve=None, context_id=None):
    """The `SendMessage` params a `generate_image` tool call starts an image with.

    `target` is the (host id, model) its role or model was resolved to; without one, its `model` names them as
    `{"host", "name"}`. `resolve` turns a reference's handle (`{"ref": "image#2"}`) into an artifact's
    (id, media type). `aspect_ratio` and `count` are the settings `aspect_ratio` and `n`; `options` holds the
    others. Arguments the schema refuses raise `records.InvalidRequest`; settings the model does not take are
    refused when the run asks it, in the words the tab uses.
    """
    try:
        jsonschema.validate(arguments, GENERATE_IMAGE)
    except jsonschema.ValidationError as exc:
        raise rec.InvalidRequest(f'generate_image: {exc.message}', tuple(exc.absolute_path)) from None
    if target is None:
        model = arguments.get('model')
        if not (isinstance(model, dict) and isinstance(model.get('host'), str) and isinstance(model.get('name'), str)):
            raise rec.InvalidRequest('model: a generate_image call names its model, or is resolved to one', ('model',))
        target = (model['host'], model['name'])
    options = copy.deepcopy(arguments.get('options', {}))
    for name, option in NAMED.items():
        if name not in arguments:
            continue
        if option in options:
            raise rec.InvalidRequest(f'options/{option}: given twice, as {name} and in options', ('options', option))
        options[option] = arguments[name]
    try:
        check_options(options)
    except rec.InvalidRequest as exc:
        raise rec.InvalidRequest(str(exc), exc.path) from None
    references = arguments.get('references', [])
    if references and resolve is None:
        raise rec.InvalidRequest('references: no handle can be resolved here', ('references',))
    attachments = [resolve(reference['ref']) for reference in references]
    settings = ImageSettings(ModelTarget(target[0], model=target[1]), options)
    return send_params(settings, arguments['prompt'], attachments, context_id)


def check_options(options):
    """Refuse settings that are no setting's value: each is named, and is text or a whole number."""
    for name, value in options.items():
        if not name or isinstance(value, bool) or not isinstance(value, (str, int)):
            raise rec.InvalidRequest(f'options/{name}: {value!r} is not a setting an image is asked with',
                                     ('options', name))


def _usage(provider, model, extra):
    """One usage entry from the token counts a host reported in its answer's `usage`, or None."""
    usage = extra.get('usage') if isinstance(extra.get('usage'), dict) else {}
    def count(*names):
        return next((usage[name] for name in names if type(usage.get(name)) is int and usage[name] >= 0), None)
    counted = count('prompt_tokens', 'input_tokens'), count('completion_tokens', 'output_tokens')
    if counted == (None, None):
        return None
    named = extra.get('model') if isinstance(extra.get('model'), str) and extra.get('model') else model
    return ev.token_usage(provider, named, *counted)


def model_entry(app, connection, model, cancel=None):
    """The model's entry in the host's list of image models, as the catalogue `app.services.catalog` has it.

    Raises ValueError, saying why, when the list cannot be had, or `CannotSend` (`GONE`) when the model is not in
    it: what the model takes is not known then, and nothing is sent."""
    try:
        listed = app.services.catalog.request_image_models(connection, cancel).result()
    except Exception as exc:
        # As a model list that failed reads where the models are chosen: the host's own words.
        # The host's error stays its cause, for what kind of failure it was (`ProviderError.kind`).
        raise ValueError(str(exc) or _('Error occurred.')) from exc
    entry = next((entry for entry in listed if isinstance(entry, dict) and entry.get('name') == model), None)
    if entry is None:
        raise CannotSend(GONE, _('Selected model is no longer available.'))
    return entry


def send(app, prepared, model, cancellable, ready=None):
    """Ask the host of `prepared` (`prepare`) for images from `model`: its answer as it came. The references are
    made the formats every image API takes first; then `ready()` is called, when given, before anything reaches the
    host; the model is reserved while it is asked (`ModelUseRegistry.using`, ValueError when it is not free). Raises
    RequestCancelled when `cancellable` is set off, and the host's error otherwise. The image kind and the
    `generate_image` tool both send through here; `read_answer` reads what came."""
    references = prepared.references
    if references:
        try:
            references = in_formats(references, REFERENCE_FORMATS)
        except Exception:
            pass  # sent as they are; the server says what it does not take
    if ready is not None:
        ready()
    with app.services.models.using(prepared.connection, model):
        return prepared.connection.generate_image(model, prepared.prompt, prepared.settings.options,
                                                  references=references or None, cancellable=cancellable)


@dataclass
class Generated:
    """A host's answer read: `result` (an `ImageResult`), the tokens it used as one usage entry or None, and its
    images as (bytes, media type), each typed as its bytes show (the host's word only where they show none). `error`
    says why there is no image to keep: the model answered with none, or one cannot be read (then none is kept)."""
    result: Any
    usage: Optional[dict]
    images: list
    error: Optional[str] = None


def read_answer(connection, model, raw):
    """What the host of `connection` answered `model` (`send`), read: the `Generated`. Raises ValueError when the
    answer is no answer."""
    result = parse_result(raw)
    usage = _usage(connection.kind, model, result.extra)
    if not result.images:
        return Generated(result, usage, [], _('The model answered without an image.'))
    try:
        decoded = [base64.b64decode(image.data, validate=True) for image in result.images]
    except (ValueError, binascii.Error):
        return Generated(result, usage, [], _('The server returned an image that cannot be read.'))
    return Generated(result, usage, [(data, told(data) or image.media_type) for data, image in zip(decoded, result.images)])


# The run.

class ImageKind(RunKind):
    """One prompt and its references, sent to the host as one `generate_image` tool call; each image that comes
    back is stored as an artifact before the result that names it.

    Constructed with the application's context, for its hosts, providers, model claims and catalogue.
    """
    name = 'image'
    pausable = False  # it never reaches a safe point: a pause is refused

    def __init__(self, context):
        self.app = context

    def check(self, record):
        check_options(record.get('options') or {})

    def title(self, record, message):
        return session_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def run(self, context):
        """The model is counted in use from here until the run ends, however it ends."""
        host = self.app.storage.get_host(context.request['target']['hostId'])
        if host is None:
            return context.fail(_('Select an available model before sending.'))
        refused = context.led(host, context.request['target']['model'])  # before the host is asked anything
        if refused is not None:
            return context.fail(refused)
        connection = self.app.connection(host)
        claim = self.app.services.models.claim(connection, context.request['target']['model'])
        try:
            return self._run(context, host, connection)
        finally:
            claim.release()

    def _run(self, context, host, connection):
        app, record = self.app, context.request
        target = record['target']
        parts = (context.message or {}).get('parts', [])
        prompt = ''.join(part['text'] for part in parts if 'text' in part)
        try:
            references = [base64.b64encode(context.read_artifact(parse_artifact_url(part['url']))[0]).decode('ascii')
                          for part in parts if 'url' in part]
        except (KeyError, ValueError):
            return context.fail(_('Error occurred.'), 'artifact')
        settings = ImageSettings(ModelTarget(host['id'], model=target['model']), copy.deepcopy(record.get('options') or {}))
        try:
            prepared = prepare(app, host, settings, prompt, references, self._entry(connection, target['model'], context))
        except ValueError as exc:
            return context.fail(str(exc))
        options = prepared.settings.options
        call = context.tool_call(TOOL, dict(prompt=prompt, **({'options': options} if options else {})))
        cancellable = Gio.Cancellable()

        def ready():
            # A stop while the references were made ends the run cancelled, before anything reaches the host.
            context.check()
            context.on_cancel(cancellable)
        try:
            raw = send(app, prepared, target['model'], cancellable, ready)
        except Stopped:
            raise  # stopped while the references were made (`ready`): the run ends cancelled, as the engine stops it
        except RequestCancelled as exc:
            context.check()
            return context.fail(str(exc) or _('Stopped'), 'cancelled')
        except Exception as exc:
            return context.fail(str(exc) or _('Error occurred.'))
        # The host has answered, and was paid: a stop asked from here on waits until what came is stored and the
        # run ends as it says. One asked before this raises `Stopped` here, and the answer is dropped.
        with context.keeping():
            return self._kept(context, connection, target['model'], call, raw)

    @staticmethod
    def _kept(context, connection, model, call, raw):
        """Store what the host answered, and end the run as it says; inside the hold."""
        try:
            generated = read_answer(connection, model, raw)
        except Exception as exc:
            return context.fail(str(exc) or _('Error occurred.'))
        result = generated.result
        metadata = ev.tureen_metadata(extra=result.extra) if result.extra else None
        said = [ev.text_part(result.text)] if result.text else []
        # What it cost and used, however the run ends now.
        usage = [generated.usage] if generated.usage else None
        figures = ev.figures(cost=ev.cost(result.cost)) if result.cost is not None else None
        if not result.images:
            # Whatever the model wrote instead is kept with the run.
            failure = generated.error or _('Error occurred.')
            context.emit(ev.tool_call_result(context.new_id(), call, said or failure, metadata=metadata))
            return context.fail(failure, usage=usage, metadata=figures)
        if generated.error is not None:
            # An image that is not base64 keeps nothing; the run ends without what came.
            return context.fail(generated.error, usage=usage, metadata=figures)
        # The bytes first, then the result that names them, which stores their rows.
        files = [context.write_artifact(data, media_type, HANDLE) for data, media_type in generated.images]
        content = said + [ev.media_part('image', context.artifact_url(file), file.media_type) for file in files]
        context.emit(ev.tool_call_result(context.new_id(), call, content, metadata=metadata), files)
        artifacts = [context.artifact([rec.url_part(context.artifact_url(file), file.media_type)],
                                      name=context.handle(file.id)) for file in files]
        return context.finish(artifacts, usage=usage, metadata=figures)

    def _entry(self, connection, model, context):
        """The model's entry in the host's list of image models, as the catalogue has it (`model_entry`)."""
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        return model_entry(self.app, connection, model, cancel)


# A run, read back from its events.

# A refused run is shown failed, its refusal as its error.
STATUS = {rd.FINISHED_STATE: 'done', rd.FAILED: 'failed', rd.CANCELLED: 'cancelled', rd.REJECTED: 'failed'}


def run_from_tree(tree, position):
    """An image run as its view and its export show it, from a reader's tree of the run.

    `references` are the ids of the artifacts sent with it, and `images` those it made, each `{id, media_type}`.
    `options` are the settings as sent, the model's defaults applied; `chosen` those the request chose.
    `result` is what the host answered beside its images and text, or None where it did not answer.
    """
    fields = tree['fields']
    record = fields.get('request') or {}
    stretch = rd.find(tree, rd.STRETCH)
    asked = (rd.find(stretch, rd.MESSAGE, role='user') or {}).get('fields', {})
    call = (rd.find(stretch, rd.TOOL_CALL, name=TOOL) or {}).get('fields', {})
    status = STATUS.get(fields['state'], 'running')
    if (status == 'failed' and fields.get('code') == 'interrupted') or fields.get('truncated'):
        status = 'interrupted'
    content = call.get('result') if call.get('state') == rd.CALL_ANSWERED else None
    # A result the engine wrote, for a run that failed or was stopped, is text; the host's is content parts.
    parts = content if isinstance(content, list) else []
    images = []
    for part in parts:
        source = part.get('source') if part.get('type') == 'image' else None
        try:
            images.append(dict(id=parse_artifact_url(source['value']), media_type=source.get('mimeType')))
        except (TypeError, KeyError, ValueError):
            continue
    try:
        arguments = json.loads(call['arguments']) if call.get('arguments') else {}
    except ValueError:
        arguments = {}
    chosen = copy.deepcopy(record.get('options') or {})
    options = arguments.get('options') or {} if call and isinstance(arguments, dict) else chosen
    extra = ((call.get('metadata') or {}).get(ev.TUREEN) or {}).get('extra')
    cost = ((fields.get('figures') or {}).get('cost') or {}).get('amount')
    answered = bool(parts) or extra is not None or cost is not None
    result = dict(media_types=[image['media_type'] for image in images], cost=cost,
                  extra=copy.deepcopy(extra or {})) if answered else None
    target = record.get('target') or {}
    return dict(id=fields['taskId'], position=position, status=status, prompt=asked.get('text', ''),
                references=list(asked.get('artifacts') or []), options=copy.deepcopy(options), chosen=chosen,
                target=dict(host_id=target.get('hostId'), model=target.get('model')), images=images,
                text=''.join(part.get('text', '') for part in parts if part.get('type') == 'text'), result=result,
                error=fields.get('error') if status == 'failed' else None,
                messages=[message.get('id') for message in (stretch['fields'].get('given') or [])] if stretch else [])


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of an image session: its title, its last settings, and each run in order with its
    references and images as base64. `runs` are the session's runs as `read_session` gives them."""
    def encoded(artifact_id):
        try:
            return base64.b64encode(read_artifact(artifact_id)).decode('ascii')
        except (KeyError, OSError, ArtifactError):
            return None  # a file that is gone: the run is written without it
    made = []
    for position, reader in enumerate(rd.SessionReader.fold(runs)):
        run = run_from_tree(reader.tree(), position)
        run['references'] = [data for data in map(encoded, run['references']) if data is not None]
        run['images'] = [dict(data=data, media_type=image['media_type']) for image in run['images']
                         if (data := encoded(image['id'])) is not None]
        run['target']['host_name'] = host_name(run['target']['host_id'])
        del run['messages']
        made.append(run)
    last = made[-1] if made else {}
    target = last.get('target') or {}
    options = ImageSettings(ModelTarget(target['host_id'], None, target['model'], target['host_name'])
                            if target.get('host_id') else None, last.get('chosen', {})).to_stored()
    return dict(id=session['id'], title=session['title'], kind=session['kind'], created_at=session['created_at'],
                updated_at=session['updated_at'], options=options, messages=[], runs=made)
