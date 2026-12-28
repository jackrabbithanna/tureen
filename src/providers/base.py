"""What every model provider offers, and what each one can do."""
import hashlib
import ipaddress
import math
import threading
from dataclasses import dataclass, field, fields, replace
from gettext import gettext as _
from typing import Any, ClassVar
from urllib.parse import urlsplit

from ..image_generation import image_parameters
from ..records import (FAST, THINKING, VERBOSITIES, ceiling_refused, is_ceiling, keep_nothing_title,
                       no_training_title)
from .transport import ProviderError, RequestCancelled, Transport


@dataclass(frozen=True)
class Capabilities:
    """Read by widgets and validation instead of asking which provider this is."""
    model_management: bool = False   # pull and delete
    running_models: bool = False     # list and unload loaded models
    embeddings: bool = False
    thinking_levels: bool = False
    structured_output: bool = False
    tools: bool = False
    logprobs: bool = False
    keep_alive: bool = False
    raw_generate: bool = False     # single responses outside a chat
    sampling_extras: bool = False  # top_k and min_p
    context_size: bool = False     # num_ctx
    thinking_text: bool = False    # returns what the model thought
    timing_stats: bool = False     # load, prompt, and generation durations
    model_verification: bool = False  # a content digest, not a fingerprint
    refuses_long_input: bool = False  # refuses text to embed that is longer than the model takes; others shorten it unseen
    image_embeddings: bool = False  # `embed` takes {'image': base64} inputs, where the model sees images
    decisions: bool = False        # decision models, asked through `decide`
    decision_images: bool = False  # images beside the state of a decision
    decision_boxes: bool = False   # box questions
    decision_question_limit: int = 0  # the most questions one decision takes; 0 where the server sets none
    # The image formats a decision takes, by name; empty where the server reads whatever it is sent.
    decision_image_formats: tuple = ()
    image_generation: bool = False  # image models, asked through `generate_image`
    image_references: bool = False  # images sent beside the prompt, where a model takes them
    # Takes back what its replies carried for it (`carried`, `carried_for`), from the host and model that made it.
    carries_reasoning: bool = False
    # Takes it back also with a reply kept word for word after an agent's summary; else nothing made before the latest
    # summary is sent after it.
    carries_past_summary: bool = False
    # The host may let another of its models answer a request the model asked declines, where the host's switch for
    # it is on (`Provider.refusal_fallback`).
    refusal_fallback: bool = False
    # The host may keep its cache an hour where a request asks it to, and the host's switch for it is on
    # (`Provider.cache_hour`): `chat` then takes `agent_turn`, which no other type's is given.
    cache_hour: bool = False
    # The host passes a request on to one of several providers, and may be told to use only those that keep nothing of it
    # and only those that do not train on it, where the host's two switches say so (`Provider.keep_nothing`,
    # `Provider.no_training`).
    privacy_switches: bool = False
    # The regions the host may be told to run a model in (`Provider.region`), by the names its API gives them
    # (`region_words`); empty where it takes none.
    regions: tuple = ()
    # The host may be told the most a provider may charge for a chat model's tokens (`Provider.max_input_price`,
    # `Provider.max_output_price`).
    price_ceiling: bool = False
    # The most other models of the host a request to a chat model may name, to be asked in order where it cannot answer
    # (`fallbacks`); 0 where the type takes none. `chat` then takes `fallbacks`, their names, which no other type's is given,
    # and its last chunk names the one that answered (`answered_by`).
    fallback_models: int = 0
    # The host searches the web for a model that says it can (`supports(details, 'web_search')`), offered as a tool of
    # the type `WEB_SEARCH` among the request's tools (`host_search`); the searches come back on the last chunk.
    web_search: bool = False
    # Reads a PDF sent with a message (`documents`), for a model whose details say it does (`supports(details,
    # 'documents')`); `page_tokens` is what one page is counted as in the context's measure, by the type's own figure.
    documents: bool = False
    page_tokens: int = 0
    # Says of a reply's text which words cite which page of a PDF, or which passage of a search (`passages`), for a model
    # whose details say it does (`supports(details, 'citations')`): on the last chunk (`citations`), by the place of each
    # among those the request held (`documents_of`, `passages_of`).
    citations: bool = False
    # Says how many tokens a request holds before it is sent (`Provider.count`), for every chat model it lists.
    exact_count: bool = False
    # Says what the key or the account has spent and what is left (`Provider.account`), when it is asked.
    account: bool = False
    # Loads one of its models when it is asked to, at a context size where one is given, and unloads each copy of it by its
    # own id (`Provider.load_state`, `load`, `running`, `unload`).
    loads_models: bool = False
    # Sampling options one model does not take, by the names in a WireOptions. No provider lacks them.
    left_out: tuple = ()
    # Untranslated; shown beside the options this provider lacks.
    options_notice: str = ''

    def unsupported(self, wire):
        """Names of the settings in a WireOptions that this provider cannot be sent."""
        options = wire.options or {}
        checks = [
            (self.sampling_extras, 'top_k' in options, _('Top K')),
            (self.sampling_extras, 'min_p' in options, _('Min P')),
            (self.context_size, 'num_ctx' in options, _('Context size (tokens)')),
            (self.structured_output, wire.format is not None, _('Structured output')),
            (self.keep_alive, wire.keep_alive is not None, _('Model Retention')),
            (self.tools, bool(wire.tools), _('Tool Calling')),
            (self.logprobs, bool(wire.logprobs), _('Return token probabilities (logprobs)')),
            (self.web_search, host_search(wire.tools) is not None, _('Web search by the host')),
        ] + [(False, name in options, _(label)) for name, label in OPTION_LABELS.items() if name in self.left_out]
        return [name for offered, used, name in checks if used and not offered]

    def require(self, wire, host, model=None):
        """Raise naming what `wire` asks of the host record `host`, or of `model` on it, that it cannot do."""
        missing = self.unsupported(wire)
        if missing:
            name = host.get('name') or host.get('hostname', '')
            raise ValueError(_('{host} does not support: {options}.').format(
                host=f'{name} ({model})' if model else name, options=', '.join(missing)))

    def both(self, other):
        """What this record and `other` both offer, for one request sent to a model of each."""
        flags = {f.name: getattr(self, f.name) and getattr(other, f.name) for f in fields(self) if f.type is bool}
        limits = [limit for limit in (self.decision_question_limit, other.decision_question_limit) if limit]
        mine, theirs = self.decision_image_formats, other.decision_image_formats
        formats = tuple(name for name in mine if name in theirs) if mine and theirs else mine or theirs
        return replace(self, **flags, left_out=tuple(dict.fromkeys(self.left_out + other.left_out)),
                       options_notice='', decision_question_limit=min(limits, default=0),
                       decision_image_formats=formats, page_tokens=max(self.page_tokens, other.page_tokens))


# What a local server (Ollama) can be sent: what a host record with no type has, and what a view assumes before it
# knows its host.
LOCAL_SERVER = Capabilities(model_management=True, running_models=True, embeddings=True,
                            thinking_levels=True, structured_output=True, tools=True,
                            logprobs=True, keep_alive=True, raw_generate=True,
                            sampling_extras=True, context_size=True, thinking_text=True,
                            timing_stats=True, model_verification=True, refuses_long_input=True,
                            image_embeddings=True, decisions=True, decision_images=True, decision_question_limit=64)


# The type of the entry among a request's tools that lets the host search the web (`host_search`): `{'type':
# WEB_SEARCH, 'max_uses': n, SEARCHES_LEFT: m}`, `max_uses` the most searches the host may make for one request,
# where it takes a limit, the same in every request of a run; `SEARCHES_LEFT` what was left of the run's count of
# calls when the turn began (None where none), which a provider reads to bound a turn it sends again, and never sends.
WEB_SEARCH = 'web_search'
SEARCHES_LEFT = 'left'


def host_search(tools):
    """The entry among a request's `tools` that lets the host search the web, or None."""
    return next((tool for tool in tools or () if isinstance(tool, dict) and tool.get('type') == WEB_SEARCH), None)


def function_tools(tools):
    """A request's `tools` without the host's search: the functions alone."""
    return [tool for tool in tools or () if not (isinstance(tool, dict) and tool.get('type') == WEB_SEARCH)]


def documents_of(messages):
    """The PDFs of a request's `messages` in the order a host counts them: the messages', and each message's own. By this
    order alone is a citation's place turned into the PDF it is of."""
    return [document for message in messages if message.get('role') not in ('system', 'assistant', 'tool')
            for document in message.get('documents') or ()]


def passages_of(messages):
    """The passages of a search a request's `messages` hold apart from their text (`knowledge.augmented_messages`), in the
    order a host counts them, as `documents_of` has the PDFs."""
    return [passage for message in messages if message.get('role') not in ('system', 'assistant', 'tool')
            for passage in message.get('passages') or ()]


# The sampling options without a flag, and the names the options panel gives them.
OPTION_LABELS = {'temperature': 'Temperature', 'top_p': 'Top P', 'seed': 'Seed', 'stop': 'Stop sequences',
                 'num_predict': 'Maximum output tokens'}


# The host id and model that thought a reply's thinking text (`chat_run.context_of`), where a run's log says the model of
# its stretch (`events.STRETCH_MODEL`): `carried_for` sends the text to that model alone.
THOUGHT_BY = 'thoughtBy'


def carried_for(messages, capabilities, host_id, kind, model, registration=None):
    """`messages` as a provider of the type `kind` is sent them for `model` on the host `host_id`: what a reply
    carried (`carried`, from `chat_run.context_of`) is kept only where the type takes it back (`carries_reasoning`)
    and only the parts that host, type and model made, never one made before an agent's latest summary unless the type
    says it may (`carries_past_summary`); each kept part is given as the provider made it (`value`, `type`, `call`).
    A connection with no host id is given nothing, and a part with none matches no host. A reply's thinking text whose
    model is known (`THOUGHT_BY`, a run whose model changed, WP-289) is held to it the same way: sent only to that host
    and model. The one place a message's `carried` and `THOUGHT_BY` are taken out: no provider is sent a key it does
    not know."""
    sent = []
    for message in messages:
        if not isinstance(message, dict) or ('carried' not in message and THOUGHT_BY not in message):
            sent.append(message)
            continue
        made = {key: value for key, value in message.items() if key not in ('carried', THOUGHT_BY)}
        if THOUGHT_BY in message and tuple(message[THOUGHT_BY] or ()) != (host_id, model):
            made.pop('thinking', None)
        if 'carried' not in message:
            sent.append(made)
            continue
        if capabilities.carries_reasoning and isinstance(host_id, str) and host_id:
            kept = [{key: part[key] for key in ('value', 'type', 'call') if key in part}
                    for part in message['carried'] or ()
                    if isinstance(part, dict) and isinstance(part.get('value'), str)
                    and (part.get('hostId'), part.get('provider'), part.get('model')) == (host_id, kind, model)
                    and part.get('registration') == registration and (kind != 'chatgpt' or registration)
                    and (capabilities.carries_past_summary or not part.get('summarised'))]
            if kept:
                made['carried'] = kept
        sent.append(made)
    return sent


# Fingerprints of what a reply carried that was in a request refused and then taken without it: never carried again,
# so that each later request of the same history is not refused first. In memory only; shared by every type that
# carries (`keep_refused`, `refused_before`).
REFUSED_MOST = 4096
_refused: set = set()
_refused_lock = threading.Lock()


def _mark(value):
    return hashlib.sha256(value.encode('utf-8', 'surrogatepass')).hexdigest()


def refused_before(value):
    """Whether a carried value was in a request refused and then taken without it."""
    with _refused_lock:
        return _mark(value) in _refused


def keep_refused(messages):
    """Remember every value the reply messages of a history carry, after a request that held them was refused and
    then taken without them: none is carried again. At most `REFUSED_MOST`; past it, the oldest are all forgotten."""
    marks = {_mark(part['value']) for message in messages if isinstance(message, dict)
             for part in (message.get('carried') or []) if isinstance(part, dict) and isinstance(part.get('value'), str)}
    with _refused_lock:
        if len(_refused | marks) > REFUSED_MOST:
            _refused.clear()
        _refused.update(marks)


def mark_refused(value):
    """Remember one value as `keep_refused` does: one a request held, refused and then taken without it."""
    mark = _mark(value)
    with _refused_lock:
        if len(_refused) >= REFUSED_MOST and mark not in _refused:
            _refused.clear()
        _refused.add(mark)


def forget_refused():
    """Forget what `keep_refused` kept."""
    with _refused_lock:
        _refused.clear()


def supports(details, name):
    """Whether a model's details say it has a capability: True, False, or None where they are silent.

    `capabilities` is a complete list, as Ollama gives it: a name it lacks is
    not supported. `supports` holds what a server reported one by one, and a
    name it lacks is unknown.
    """
    if not isinstance(details, dict):
        return None
    known = details.get('supports')
    if isinstance(known, dict) and isinstance(known.get(name), bool):
        return known[name]
    listed = details.get('capabilities')
    return name in listed if isinstance(listed, list) else None


# model-updates: ollama-no-off
def thinking_values(details):
    """The thinking settings a model's details offer, in `records.THINKING`'s order, the model's default (None) always
    among them: those its `thinking_levels` list; for gpt-oss, which cannot be turned off, its levels; none but the
    default for a model whose details say it does not think; and every one where its details say nothing, or are
    not known (None)."""
    if not isinstance(details, dict):
        return list(THINKING)
    family = str((details.get('details') or {}).get('family') or '').replace('-', '').lower()
    levels = details.get('thinking_levels')
    if isinstance(levels, list):
        return [value for value in THINKING if value is None or value in levels]
    if family == 'gptoss':
        return [None, 'low', 'medium', 'high']
    if supports(details, 'thinking') is False:
        return [None]
    return list(THINKING)


def takes_fast(details):
    """Whether a model's details say it has a fast tier (`speeds` lists `records.FAST`): one whose details do not say
    so, or are not known (None), has none."""
    listed = details.get('speeds') if isinstance(details, dict) else None
    return isinstance(listed, list) and FAST in listed


def sent_speed(wish, details):
    """The speed a request is sent for `wish`: Fast for a model that has it (`takes_fast`), else None, Standard."""
    return FAST if wish == FAST and takes_fast(details) else None


def takes_verbosity(details):
    """Whether a model's details say it takes how full a reply is to be (`verbosities` lists all of
    `records.VERBOSITIES`): one whose details do not say so, or are not known (None), does not."""
    listed = details.get('verbosities') if isinstance(details, dict) else None
    return isinstance(listed, list) and all(value in listed for value in VERBOSITIES)


def sent_verbosity(wish, details):
    """The Reply Detail a request is sent for `wish`: that, for a model that takes it (`takes_verbosity`), else None,
    Automatic."""
    return wish if wish in VERBOSITIES and takes_verbosity(details) else None


def generates(details):
    """Whether a model can be chatted with. False only where its capabilities are listed, and say it
    embeds, decides, or makes images and does not complete; a model that says nothing may chat."""
    listed = details.get('capabilities') if isinstance(details, dict) else None
    return not (isinstance(listed, list) and 'completion' not in listed
                and any(name in listed for name in ('embedding', 'decision', 'image')))


def advisory(details, name):
    """Whether the False that `supports` gives for `name` is the server's advice, not a refusal.

    A provider lists such names under `advisory`. The model still accepts what
    they name, so nothing is blocked; only the wording differs.
    """
    listed = details.get('advisory') if isinstance(details, dict) else None
    return isinstance(listed, list) and name in listed


def _address(url, suffix):
    parts = urlsplit(url.strip())
    port = parts.port if parts.port is not None else {'http': 80, 'https': 443}[parts.scheme]
    if not parts.hostname or parts.query or parts.fragment:
        raise ValueError(url)
    path = parts.path.rstrip('/')
    return parts.scheme, parts.username, parts.password, parts.hostname, port, path.removesuffix(suffix)


def on_this_machine(url):
    """Whether a URL certainly names this computer: `localhost` or a loopback address. Any doubt means it does not,
    but text that is not yet an address names nothing, and so is not called another machine either."""
    try:
        name = urlsplit(url.strip()).hostname
    except ValueError:
        return True
    if not name:
        return True
    if name == 'localhost' or name.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def same_address(first, second, suffix=''):
    """Whether two URLs certainly name one server; any doubt means they differ.

    The scheme and host name compare without case, a default port equals none,
    and trailing slashes are ignored. The path counts, so a `/v1` suffix differs
    unless it is given as a `suffix` that both ends leave out of the address.
    """
    try:
        return _address(first, suffix) == _address(second, suffix)
    except (ValueError, KeyError, AttributeError, TypeError):
        return False


def _origin(url):
    parts = urlsplit(url.strip())
    port = parts.port if parts.port is not None else {'http': 80, 'https': 443}[parts.scheme]
    if not parts.hostname:
        raise ValueError(url)
    return parts.scheme, parts.hostname, port


def same_origin(first, second):
    """Whether two URLs certainly name one server: the same scheme, host name and port; any doubt means they differ.

    The scheme and host name compare without case and a default port equals
    none. The path, a user and a password do not count.
    """
    try:
        return _origin(first) == _origin(second)
    except (ValueError, KeyError, AttributeError, TypeError):
        return False


def canonical(name):
    """A model name with the tag Ollama assumes for one that has none."""
    return name if ':' in name.rsplit('/', 1)[-1] else name + ':latest'


def named(entries, name):
    """The list entry for a model name as given, else as Ollama completes it, or None."""
    for same in (lambda entry: entry == name, lambda entry: canonical(entry) == canonical(name)):
        for entry in entries:
            if isinstance(entry.get('name'), str) and same(entry['name']):
                return entry
    return None


def embedding_texts(input, dimensions=None):
    """The texts of an embedding request as a list, once they and the dimensions asked for are valid."""
    texts = [input] if isinstance(input, str) else list(input)
    if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ProviderError(_('Enter nonempty text to embed.'))
    if dimensions is not None and (type(dimensions) is not int or dimensions <= 0):
        raise ProviderError(_('Embedding dimensions must be a positive integer.'))
    return texts


def embedding_inputs(input, dimensions=None):
    """The inputs of an embedding request as a list: nonempty texts, or {'image': base64} for an image."""
    items = [input] if isinstance(input, (str, dict)) else list(input)
    for item in items:
        if isinstance(item, dict):
            if set(item) != {'image'} or not isinstance(item['image'], str) or not item['image']:
                raise ProviderError(_('An image to embed is invalid.'))
        elif not isinstance(item, str) or not item.strip():
            raise ProviderError(_('Enter nonempty text to embed.'))
    if not items:
        raise ProviderError(_('Enter nonempty text to embed.'))
    if dimensions is not None and (type(dimensions) is not int or dimensions <= 0):
        raise ProviderError(_('Embedding dimensions must be a positive integer.'))
    return items


def check_vectors(vectors, count, dimensions=None):
    """Raise unless `vectors` holds one usable vector for each of `count` texts, all of one size."""
    if not isinstance(vectors, list) or len(vectors) != count:
        raise ProviderError(_('The server returned an incorrect number of embeddings.'))
    for vector in vectors:
        if (not isinstance(vector, list) or not vector or
                any(type(n) not in (int, float) or not math.isfinite(n) for n in vector)):
            raise ProviderError(_('The server returned an invalid embedding vector.'))
    sizes = {len(vector) for vector in vectors}
    if len(sizes) != 1 or not all(any(vector) for vector in vectors):
        raise ProviderError(_('Embedding dimensions do not match, or a vector is zero.'))
    if dimensions is not None and sizes != {dimensions}:
        # Some servers ignore the size asked for and answer in the model's own.
        raise ProviderError(_('The server returned {0} dimensions where {1} were requested. '
                              'It may not support choosing dimensions for this model.').format(
                                  sizes.pop(), dimensions))


def decision_capabilities(capabilities, details):
    """`Provider.decision_capabilities` for a type's `capabilities`: without images and boxes where `details` say
    the model does not see images."""
    if supports(details, 'vision') is False:
        return replace(capabilities, decision_images=False, decision_boxes=False)
    return capabilities


def routing_refusal(kind, given):
    """Why a host of the provider type `kind` cannot be given what `given` holds of a gateway's fields, by their names in
    a call and in the settings file (`keepNothing`, `noTraining`, `region`, `maxInputPrice`, `maxOutputPrice`): (the
    field, the words), or None. Off, any region and no ceiling are every type's."""
    offered = kind.capabilities
    for name, title in (('keepNothing', keep_nothing_title), ('noTraining', no_training_title)):
        if given.get(name) and not offered.privacy_switches:
            return name, _('A host of the type {type} has no switch “{name}”.').format(type=_(kind.label), name=title())
    region = given.get('region')
    if region and not offered.regions:
        return 'region', _('A host of the type {type} takes no region.').format(type=_(kind.label))
    if region and region not in offered.regions:
        return 'region', _('A host of the type {type} has no region “{region}”. It has: {regions}.').format(
            type=_(kind.label), region=region, regions=', '.join(offered.regions))
    for name in ('maxInputPrice', 'maxOutputPrice'):
        price = given.get(name)
        if price is not None and not offered.price_ceiling:
            return name, _('A host of the type {type} takes no price ceiling.').format(type=_(kind.label))
        if price is not None and not is_ceiling(price):
            return name, ceiling_refused()
    return None


def keeps_key(kind, host, url, suffixes):
    """`Provider.keeps_key` for `kind`, anything with a provider type's names, where `suffixes` gives each type's
    `optional_suffix`: the host editor asks it of the types `hosts/list` gives."""
    if not (kind.requires_key or kind.key_optional):
        return False
    previous = host.get('provider') or 'ollama'
    if previous == kind.kind:
        # Along the paths of one server; never to another (decision 9 of step 9).
        return same_origin(host.get('hostname'), url)
    # Only where the type left behind ignores the ending too; to any other it is part of the address.
    shared = kind.optional_suffix == suffixes.get(previous)
    return same_address(host.get('hostname'), url, kind.optional_suffix if shared else '')


@dataclass(frozen=True)
class Provider:
    """A request destination bound to its transport; never holds an API key.

    Chat and generate yield the chunks RequestState.consume reads: `message`
    (content, thinking, tool_calls) or `response`, optional `logprobs`, and a
    final chunk with `done` and metrics.
    """
    url: str
    host_id: str | None = None
    credential_id: str | None = None
    credentials: Any = field(default=None, repr=False, compare=False)
    transport: Transport = field(default_factory=Transport, repr=False, compare=False)
    # The host's switch: a type whose capabilities say `refusal_fallback` asks for another model to answer a request
    # the model declines (`hosts.refusal_fallback`, on to begin with).
    refusal_fallback: bool = field(default=False, compare=False)
    # The host's switch: a type whose capabilities say `cache_hour` marks what an agent's turn caches to be kept an hour
    # and not five minutes (`hosts.cache_hour`, off to begin with; in a run, as it was when the run began, `agent.loop`).
    cache_hour: bool = field(default=False, compare=False)
    # Where a gateway may send a request on to, in every request that holds anything of the person's: a type whose
    # capabilities say `privacy_switches` reads the first two (`hosts.keep_nothing`, `hosts.no_training`, off to begin
    # with), and one that has `regions` the third (`hosts.region`, None for any). No other type reads them.
    keep_nothing: bool = field(default=False, compare=False)
    no_training: bool = field(default=False, compare=False)
    region: str | None = field(default=None, compare=False)
    # The most US dollars a million input tokens and a million output tokens of a chat model may cost, for a type whose
    # capabilities say `price_ceiling`, None for no ceiling (`hosts.max_input_price`, `hosts.max_output_price`); and the
    # host's name, for the words of a refusal for it.
    max_input_price: float | None = field(default=None, compare=False)
    max_output_price: float | None = field(default=None, compare=False)
    host_name: str = field(default='', compare=False)

    kind = ''
    capabilities = Capabilities()
    fixed_url: ClassVar[str | None] = None  # The only URL this provider accepts, if any.
    requires_key = False
    key_optional = False  # Takes a key but works without one.
    is_paid = False  # A hosted service that charges for use; a host's own answer wins over this.
    # What the host editor shows for this type. Label, name, and name example
    # are untranslated.
    label = ''
    default_url = ''   # Suggested for a new host.
    default_name = ''  # Suggested while the name is empty.
    key_url = ''       # Where the user creates an API key.
    name_example = ''  # Placeholder of the name field, a whole sentence; none if empty.
    url_example = ''   # Placeholder of the address field; none if empty.
    optional_suffix = ''  # A path ending this type adds itself, so an address may hold it or not.
    empty_notice = ''  # Shown, translated, when the server lists no chat models; a default if empty.
    open_notice = ''   # Shown, translated, under an address that is not this computer; none if empty.

    @classmethod
    def keeps_key(cls, host, url):
        """Whether the key of the host record `host` stays when it is saved as this type at `url`.

        Storage and the host editor both ask here. A key follows a host to
        another type only at the same address, and within its type only at the
        same origin (`same_origin`), so it reaches no other server.
        """
        from .registry import PROVIDERS
        return keeps_key(cls, host, url, {name: kind.optional_suffix for name, kind in PROVIDERS.items()})

    @classmethod
    def check_url(cls, url):
        """Validate a URL entered for a host of this kind."""

    @property
    def key(self):
        """Identifies the destination for discovery caches."""
        return (self.kind, self.url, self.host_id, self.credential_id)

    def _unavailable(self, *args, **kwargs):
        raise NotImplementedError(f'{type(self).__name__} does not offer this operation')

    def model_capabilities(self, details):
        """What one model can be sent, given what `show_model` returned for it.

        Never more than the provider's own record, which also stands while the
        details are loading or could not be read (None).
        """
        return self.capabilities

    def decision_capabilities(self, details):
        """What one decision model can be asked, given its entry in `list_decision_models` or what
        `show_model` returned for it: without images and boxes where they say it does not see images.

        Never more than the provider's own record, which also stands where the details are silent.
        """
        return decision_capabilities(self.capabilities, details)

    def image_parameters(self, entry):
        """What one image model takes, from its entry in `list_image_models` (`image_generation.image_parameters`)."""
        return image_parameters(self.capabilities, entry)

    def check(self, wire, host, model, details):
        """Raise naming what `wire` asks that the host record `host`, or `model` on it, cannot do.

        Every path that sends a request asks here, with the details the options panel was shown.
        """
        self.capabilities.require(wire, host)
        self.model_capabilities(details).require(wire, host, model)

    def list_embedding_models(self, timeout=10, cancellable=None):
        """The listed models that can embed, each with its `context_length` where the server says.

        A model whose details cannot be read stays, since it may embed.
        """
        models = []
        for model in self.list_models(timeout=timeout, cancellable=cancellable):
            try:
                details = self.show_model(model['name'], timeout=timeout, cancellable=cancellable)
            except RequestCancelled:
                raise
            except ProviderError:
                details = None
            capabilities = details.get('capabilities') if isinstance(details, dict) else None
            if capabilities is None or 'embedding' in capabilities:
                length = details.get('context_length') if isinstance(details, dict) else None
                entry = dict(model, context_length=length) if type(length) is int else dict(model)
                if isinstance(capabilities, list):
                    entry['capabilities'] = list(capabilities)
                models.append(entry)
        return models

    def embeds_images(self, name, timeout=10, cancellable=None):
        """Whether an embedding model takes images: True, False, or None where the server does not say."""
        if not self.capabilities.image_embeddings:
            return False
        return supports(named(self.list_embedding_models(timeout=timeout, cancellable=cancellable), name), 'vision')

    def model_tag(self, name, timeout=10, cancellable=None):
        """The list entry, with its `digest`, of a chat or embedding model, or None."""
        return named(self.list_models(timeout=timeout, cancellable=cancellable), name)

    def embedding_context(self, name, timeout=10, cancellable=None):
        """The tokens an embedding model accepts in one input, or None where the server does not say."""
        details = self.show_model(name, timeout=timeout, cancellable=cancellable)
        length = details.get('context_length') if isinstance(details, dict) else None
        return length if type(length) is int and length > 0 else None

    list_models = show_model = chat = generate = embed = _unavailable
    # count(model, messages, …what `chat` takes…, timeout=3, cancellable=None) returns the input tokens the host counts in
    # the request `chat` would send for the same arguments. The model is not asked for a reply.
    count = _unavailable
    # account(timeout=10, cancellable=None) returns what the key or the account has spent and what is left, a
    # `host_account.HostAccount`: asked for when a person looks, never by itself.
    account = _unavailable
    # decide(model, state, questions, images=None, keep_alive=None, timeout=120, cancellable=None) returns
    # the server's answer as it came; list_decision_models(timeout=10, cancellable=None) returns entries as
    # list_models does, each with `capabilities` holding `decision`, and `vision` where it sees images.
    decide = list_decision_models = _unavailable
    # list_image_models(timeout=10, cancellable=None) returns entries as list_models does, each with
    # `capabilities` holding `image`, and `image_parameters`: a map of setting names to specs as
    # `image_generation.parameters_from_schema` reads them, `input_references` among them where the model
    # takes images. generate_image(model, prompt, options, references=None, timeout=300, cancellable=None)
    # returns the server's answer as it came, for `image_generation.parse_result`.
    list_image_models = generate_image = _unavailable
    pull = delete = running = unload = probe = _unavailable
    # Where `loads_models`: load_state(model, timeout=10, cancellable=None) returns the most tokens of context the model
    # takes (None where not known, or the model is not listed) and its loaded copies, as `running` lists them, the one that
    # answers a request by the model's name first; load(model, context_length=None, timeout=600, cancellable=None) loads
    # one copy more, at the server's own size where none is given, and returns it so.
    load_state = load = _unavailable
