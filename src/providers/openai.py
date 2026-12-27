"""The OpenAI-compatible chat API, as LM Studio, llama.cpp, vLLM, and others serve it."""
import base64
import copy
import hashlib
import json
import re
from dataclasses import dataclass, replace
from gettext import gettext as _

from gi.repository import Soup

from ..keys import CredentialError
from ..sent_files import FILE_NAME, PDF
from .base import Capabilities, Provider, check_vectors, embedding_inputs, embedding_texts
from .transport import ANSWER, ProviderError, RequestCancelled, error_code, error_text, validate_url

LABEL = 'OpenAI-Compatible Server'

NOTICE = ('This server type does not report what its models support, '
          'so thinking, image, and tool support are not checked.')

THINKING_LEVELS = ('low', 'medium', 'high')

# Sampling options this API takes, by the name the application uses.
OPTION_NAMES = {'temperature': 'temperature', 'top_p': 'top_p', 'seed': 'seed', 'stop': 'stop',
                'num_predict': 'max_tokens'}
# More that some servers take, where `Capabilities.sampling_extras` says so.
EXTRA_NAMES = {'top_k': 'top_k', 'min_p': 'min_p'}
JSON_OBJECT: dict = {'type': 'json_object'}

# For a service whose list names each model's `supported_parameters`: what it must list for each
# capability to stand, and for each sampling option to be sent: every name of a tuple, or any name of a set.
# model-updates: compatible-parameters
FLAG_PARAMETERS = dict(sampling_extras=('top_k', 'min_p'), logprobs=('logprobs',),
                       structured_output={'structured_outputs', 'response_format'}, tools=('tools',),
                       thinking_levels={'reasoning', 'reasoning_effort'},
                       thinking_text={'include_reasoning', 'reasoning'})
OPTION_PARAMETERS = dict(temperature=('temperature',), top_p=('top_p',), seed=('seed',), stop=('stop',),
                         num_predict={'max_tokens', 'max_completion_tokens'})

IMAGE_TYPES = ((b'\x89PNG', 'image/png'), (b'\xff\xd8\xff', 'image/jpeg'), (b'GIF8', 'image/gif'))

# A prompt cache's marker, kept five minutes, as the gateways take it on a text part of a message's content.
CACHED = {'type': 'ephemeral'}

DONE = object()


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('OpenAI-Compatible Server')
    _('For example: Local Server')
    _('This server type does not report what its models support, '
      'so thinking, image, and tool support are not checked.')


def image_url(image):
    if image.startswith('data:'):
        return image
    try:
        head = base64.b64decode(image[:24])
    except ValueError:
        head = b''
    mime = next((kind for magic, kind in IMAGE_TYPES if head.startswith(magic)), 'image/png')
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        mime = 'image/webp'
    return f'data:{mime};base64,{image}'


def embedding_input(item):
    """One input of an embedding request as the server takes it: text as it is, an image as a content part."""
    if isinstance(item, dict):
        return {'content': [{'type': 'image_url', 'image_url': {'url': image_url(item['image'])}}]}
    return item


def file_part(document):
    """A PDF of a message (`documents`: its base64 and its pages) as a part of the message's content."""
    return {'type': 'file', 'file': {'filename': FILE_NAME, 'file_data': f'data:{PDF};base64,{document["data"]}'}}


def wire_messages(messages, images=None, documents=False):
    """Translate history in Ollama's shape; `images` go on a final user message. Only where `documents`, a user's PDFs
    are `file` parts before the message's text and its images; every other caller makes its own part of one, or none."""
    made = 0

    def new_id():
        # Numbered in order, so a turn keeps its ids as the conversation grows.
        # Nine letters and digits is the strictest form a known server demands.
        nonlocal made
        made += 1
        return f'call{made:05d}'

    result: list = []
    pending: list = []  # (id, function name) of calls still waiting for a result
    for index, message in enumerate(messages):
        role = message.get('role')
        content = message.get('content') or ''
        pictures = message.get('images')
        if images and role == 'user' and index == len(messages) - 1:
            pictures = images
        item = {'role': role, 'content': content}
        files = [file_part(each) for each in message.get('documents') or ()] if documents and role == 'user' else []
        if files or pictures:
            parts: list = files + ([{'type': 'text', 'text': content}] if content else [])
            item['content'] = parts + [{'type': 'image_url', 'image_url': {'url': image_url(picture)}}
                                       for picture in pictures or ()]
        if role == 'assistant':
            pending = []
            calls = []
            for call in message.get('tool_calls') or []:
                function = call.get('function') or {}
                arguments = function.get('arguments')
                id = call.get('id') or new_id()
                pending.append((id, function.get('name')))
                calls.append({'id': id, 'type': 'function', 'function': {
                    'name': function.get('name'),
                    'arguments': arguments if isinstance(arguments, str) else json.dumps(arguments or {})}})
            if calls:
                item['tool_calls'] = calls
        elif role == 'tool':
            # Results follow their calls in order; a stored result names its function.
            id = message.get('tool_call_id')
            if id:
                match = next((call for call in pending if call[0] == id), None)
            else:
                match = next((call for call in pending if call[1] == message.get('tool_name')),
                             pending[0] if pending else None)
            if match:
                pending.remove(match)
            item['tool_call_id'] = id or (match[0] if match else new_id())
        result.append(item)
    return result


def level_fields(thinking):
    if thinking not in THINKING_LEVELS:
        raise ProviderError(_('This server accepts only the Low, Medium, and High thinking levels.'))
    return {'reasoning_effort': thinking}


def effort(thinking, efforts):
    """A server's name for a thinking setting, from the table of every setting it takes."""
    # By type as well: 1 and 0 are not the settings True and False.
    if type(thinking) not in (bool, str) or thinking not in efforts:
        raise ProviderError(_('Invalid thinking setting'))
    return efforts[thinking]


def fingerprint(*fields):
    """Stands where Ollama has a content digest; it changes when what the server reports does."""
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def find(entries, field, name):
    for entry in entries:
        if entry.get(field) == name:
            return entry
    raise ProviderError(_('Selected model is no longer available.'))


def accepts(names, parameters):
    return bool(names & parameters) if isinstance(names, set) else parameters.issuperset(names)


def narrowed(capabilities, details):
    """A type's capabilities for one model, by the `supported_parameters` in its details."""
    parameters = details.get('supported_parameters') if isinstance(details, dict) else None
    if not isinstance(parameters, list) or not parameters:
        return capabilities  # The list said nothing about this model.
    parameters = {name for name in parameters if isinstance(name, str)}
    # Only ever narrower: a flag the type lacks stays off whatever the model lists.
    flags = {flag: getattr(capabilities, flag) and accepts(names, parameters)
             for flag, names in FLAG_PARAMETERS.items()}
    return replace(capabilities, **flags, left_out=tuple(
        option for option, names in OPTION_PARAMETERS.items() if not accepts(names, parameters)))


def chat_body(model, messages, options=None, thinking=None, logprobs=False, top_logprobs=None,
              images=None, format=None, keep_alive=None, tools=None, *, names=OPTION_NAMES,
              thinking_fields=level_fields, json_mode=JSON_OBJECT, documents=False):
    """The request for the plain API; the keyword-only arguments are what a server type changes."""
    data = {'model': model, 'messages': wire_messages(messages, images, documents), 'stream': True,
            'stream_options': {'include_usage': True}}
    # Capability checks stop these earlier; nothing is ever dropped without saying so.
    refused = sorted(set(options or {}) - set(names)) + (['keep_alive'] if keep_alive is not None else [])
    if refused:
        raise ProviderError(_('This server does not accept: {0}.').format(', '.join(refused)))
    for name, value in (options or {}).items():
        if name == 'num_predict' and isinstance(value, (int, float)) and value < 0:
            continue
        data[names[name]] = copy.deepcopy(value)
    if format is not None:
        if format == 'json':
            data['response_format'] = copy.deepcopy(json_mode)
        elif isinstance(format, dict):
            data['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': 'response', 'schema': copy.deepcopy(format)}}
        else:
            raise ProviderError(_('Invalid output format'))
    if thinking is not None:
        data.update(thinking_fields(thinking))
    if logprobs:
        data['logprobs'] = True
        if top_logprobs is not None:
            if not isinstance(top_logprobs, int) or not 0 <= top_logprobs <= 20:
                raise ProviderError(_('Top logprobs must be between 0 and 20'))
            data['top_logprobs'] = top_logprobs
    if tools:
        data['tools'] = copy.deepcopy(tools)
    return data


def marked(content):
    """A message's content with the cache marker on its last text part that is not empty, a string made a list of one
    text part for it; None where it has no such text."""
    if isinstance(content, str):
        return [{'type': 'text', 'text': content, 'cache_control': dict(CACHED)}] if content.strip() else None
    for place in range(len(content) - 1, -1, -1) if isinstance(content, list) else ():
        part = content[place]
        if isinstance(part, dict) and part.get('type') == 'text' and text(part.get('text')).strip():
            return [*content[:place], dict(part, cache_control=dict(CACHED)), *content[place + 1:]]
    return None


def cache_marked(data):
    """A chat request with a prompt cache's two markers (`marked`): at the end of the system prompt, its last system
    message, and at the end of the history, its last message. Only those two messages change; nothing else is sent."""
    messages = list(data['messages'])
    systems = [place for place, message in enumerate(messages) if message.get('role') == 'system']
    for place in sorted({*systems[-1:], len(messages) - 1} - {-1}):
        content = marked(messages[place].get('content'))
        if content is not None:
            messages[place] = dict(messages[place], content=content)
    return dict(data, messages=messages)


def decode_event(line):
    """One line of a server-sent event stream: an object, DONE, or None to skip."""
    line = line.strip()
    if not line.startswith(b'data:'):
        return None  # Comments that keep the connection open, and event names.
    payload = line[5:].strip()
    if payload == b'[DONE]':
        return DONE
    try:
        event = json.loads(payload)
    except (ValueError, UnicodeError):
        event = None
    if not isinstance(event, dict):
        raise ProviderError(_('Invalid JSON received from the server'))
    if event.get('error'):
        raise ProviderError(error_text(event['error']), kind=ANSWER, code=error_code(event['error']))
    return event


def whole_calls(parts):
    """Tool calls in the shape the application stores, from accumulated deltas."""
    calls = []
    for index in sorted(parts):
        part = parts[index]
        try:
            arguments = json.loads(part['arguments']) if part['arguments'].strip() else {}
        except ValueError:
            arguments = None
        # Arguments that are not an object stay as text, to be reported as malformed.
        call = {'function': {'name': part['name'],
                             'arguments': arguments if isinstance(arguments, dict) else part['arguments']}}
        if part['id']:
            call['id'] = part['id']
        calls.append(call)
    return calls


def text(value):
    return value if isinstance(value, str) else ''


def table(value) -> dict:
    return value if isinstance(value, dict) else {}


# What a service may put after a model's name to say which build of it answered, before a variant's (`:free`):
# `gateway-fallbacks` of the pages on model updates.
BUILD_DATE = r'-(?:\d{8}|\d{4}-\d{2}-\d{2})'


def named_as(said, model):
    """Whether the name a reply gives (`said`) is of `model`: its name, or that name with a date after it."""
    plain, variant, kind = model.partition(':')
    return said == model or re.fullmatch(re.escape(plain) + BUILD_DATE + re.escape(variant + kind), said) is not None


def answered_by(said, model, fallbacks):
    """The one of `fallbacks` that answered a request to `model`, by the name its reply gives, `said`; None where that is the
    model's own (`named_as`), or nobody's asked: a service may name a model otherwise than it was asked."""
    if not isinstance(said, str) or named_as(said, model):
        return None
    return said if said in fallbacks else next((each for each in fallbacks if named_as(said, each)), None)


@dataclass(frozen=True)
class OpenAICompatibleProvider(Provider):
    """Chat, embeddings, and model listing under /v1, with an optional bearer key."""
    kind = 'openai'
    label = LABEL
    default_url = ''
    default_name = ''
    key_url = ''
    name_example = 'For example: Local Server'
    url_example = 'http://localhost:8080'
    key_optional = True
    capabilities = Capabilities(embeddings=True, thinking_levels=True, structured_output=True, tools=True,
                                logprobs=True, thinking_text=True, image_embeddings=True, options_notice=NOTICE)
    optional_suffix = '/v1'
    json_mode = JSON_OBJECT  # What asks for JSON without a schema.

    def thinking_fields(self, thinking):
        """Request fields for a thinking setting; raises for one this type cannot send."""
        return level_fields(thinking)

    def caches(self, model):
        """Whether a request to `model` is sent a prompt cache's markers (`cache_marked`): never on this type."""
        return False

    def routed(self, data, **rules):
        """A request's body with what the host's fields say of where a gateway may send it on to, and the `rules` of this
        request alone; as it is on a type that is no gateway. Every request that holds anything of the person's goes
        through it."""
        return data

    def request_body(self, model, messages, *settings, **named):
        names = OPTION_NAMES | (EXTRA_NAMES if self.capabilities.sampling_extras else {})
        data = chat_body(model, messages, *settings, **named, names=names,
                         thinking_fields=self.thinking_fields, json_mode=self.json_mode,
                         documents=self.capabilities.documents)
        return cache_marked(data) if self.caches(model) else data

    def _address(self, endpoint):
        return validate_url(self.url).removesuffix('/v1') + '/v1' + endpoint

    def _prepare(self, message, cancellable):
        if not self.credential_id and not (self.credentials and self.credentials.has_session(self.host_id)):
            return None
        # A redirect must not carry the key to another origin.
        message.add_flags(Soup.MessageFlags.NO_REDIRECT)
        try:
            key = self.credentials.lookup(self.host_id, self.credential_id, cancellable)
        except CredentialError as exc:
            if cancellable.is_cancelled():
                raise RequestCancelled(_('Request stopped')) from None
            raise ProviderError(str(exc)) from None
        message.get_request_headers().replace('Authorization', 'Bearer ' + key)
        return key

    def _explain(self, status, detail):
        if status in (401, 403):
            return _('The server rejected the API key, or requires one. Edit this host to check its API key.')
        if status == 429:
            return _('The server reported a usage or rate limit. Try again later.')
        return error_text(detail)

    def _hooks(self):
        return dict(prepare=self._prepare, explain=self._explain)

    def _explain_fallback(self, status, detail, model, fallbacks):
        """Why a request to `model` that named `fallbacks` was refused, where it is one of them; else None."""
        return None

    def _listed(self, address, field, name, timeout, cancellable):
        """The model objects under `field` of the list at `address()` that have a name under `name`."""
        result = self.transport.request(address, None, 'GET', timeout, cancellable, **self._hooks())
        models = result.get(field)
        if not isinstance(models, list):
            raise ProviderError(_('The server did not return a model list.'))
        return [model for model in models
                if isinstance(model, dict) and isinstance(model.get(name), str) and model[name]]

    def list_models(self, timeout=10, cancellable=None):
        # The server gives nothing to tell one build of a model from another, so the name alone identifies it.
        return [{'name': model['id'], 'digest': fingerprint(model['id'])}
                for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        # The list does not say which models embed.
        return self.list_models(timeout=timeout, cancellable=cancellable)

    def show_model(self, name, timeout=10, cancellable=None):
        # The server reports nothing about a model, so its capabilities stay unknown.
        return {'thinking_levels': list(THINKING_LEVELS)}

    def embed(self, model, input, dimensions=None, keep_alive=None, timeout=300, cancellable=None):
        """Return validated embeddings under `embeddings`, in the order of the texts.

        The API cannot be told to refuse an input longer than the model's context, and a
        server may shorten one without saying so; the caller checks the length first.
        """
        if self.capabilities.image_embeddings:
            texts = embedding_inputs(input, dimensions)
        else:
            texts = embedding_texts(input, dimensions)
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        data = {'model': model, 'input': [embedding_input(text) for text in texts]}
        if dimensions is not None:
            data['dimensions'] = dimensions
        data = self.routed(data)
        result = self.transport.request(lambda: self._address('/embeddings'), lambda: data, 'POST',
                                        timeout, cancellable, **self._hooks())
        rows = result.get('data')
        # Each vector says which text it is for; the order they arrive in is not promised.
        places = {row.get('index'): row.get('embedding') for row in rows if isinstance(row, dict)
                  and type(row.get('index')) is int} if isinstance(rows, list) else {}
        if not isinstance(rows, list) or len(rows) != len(texts) or set(places) != set(range(len(texts))):
            raise ProviderError(_('The server returned an incorrect number of embeddings.'))
        vectors = [places[index] for index in range(len(texts))]
        check_vectors(vectors, len(texts), dimensions)
        return {'embeddings': vectors}

    def probe(self, cancellable=None):
        return _('Connected\nAvailable models: {0}').format(len(self.list_models(cancellable=cancellable)))

    def chat(self, model, messages, options=None, thinking=None, logprobs=False,
             top_logprobs=None, images=None, timeout=300, cancellable=None, format=None,
             keep_alive=None, tools=None, fallbacks=()):
        # `fallbacks`: the names of the models to be asked in this one's place, in order, only of a type that takes any.
        data = self.request_body(model, messages, options, thinking, logprobs, top_logprobs, images,
                                 format, keep_alive, tools, **({'fallbacks': fallbacks} if fallbacks else {}))
        hooks, said = self._hooks(), None
        if fallbacks:
            hooks['explain'] = lambda status, detail: (self._explain_fallback(status, detail, model, fallbacks)
                                                       or self._explain(status, detail))
        parts: dict = {}
        finish = None
        usage: dict = {}
        lines = self.transport.stream_lines(lambda: self._address('/chat/completions'), lambda: data,
                                            timeout, cancellable, decode=decode_event, **hooks)
        try:
            for event in lines:
                if event is DONE:
                    break
                if event is None:
                    continue
                said = event.get('model') or said
                usage = table(event.get('usage')) or usage
                choices = event.get('choices')
                choice = table(choices[0] if isinstance(choices, list) and choices else None)
                finish = choice.get('finish_reason') or finish
                delta = table(choice.get('delta'))
                for item in delta.get('tool_calls') or []:
                    item = table(item)
                    index = item.get('index')
                    if not isinstance(index, int):
                        # Servers that omit the index send each call whole, with its id.
                        index = len(parts) if item.get('id') or not parts else max(parts)
                    part = parts.setdefault(index, {'id': '', 'name': '', 'arguments': ''})
                    function = table(item.get('function'))
                    part['id'] = text(item.get('id')) or part['id']
                    part['name'] += text(function.get('name'))
                    part['arguments'] += text(function.get('arguments'))
                chunk: dict = {'message': {
                    'content': text(delta.get('content')),
                    'thinking': text(delta.get('reasoning_content')) or text(delta.get('reasoning'))}}
                tokens = table(choice.get('logprobs')).get('content')
                if isinstance(tokens, list) and tokens:
                    chunk['logprobs'] = tokens
                if chunk['message']['content'] or chunk['message']['thinking'] or 'logprobs' in chunk:
                    yield chunk
        finally:
            lines.close()
        last: dict = {'message': {'content': '', 'thinking': ''}}
        if parts:
            last['message']['tool_calls'] = whole_calls(parts)
        if finish is None:
            # Ended early: hand over what arrived and let the caller report the missing end.
            if parts:
                yield last
            return
        last.update(done=True, done_reason=finish)
        counts = (('prompt_eval_count', usage.get('prompt_tokens')), ('eval_count', usage.get('completion_tokens')),
                  ('prompt_eval_cached_count', table(usage.get('prompt_tokens_details')).get('cached_tokens')))
        last.update({key: value for key, value in counts if type(value) is int})
        # Written to a cache: OpenRouter says it among the prompt's details, Vercel at the top of the usage.
        written = table(usage.get('prompt_tokens_details')).get('cache_write_tokens')
        if not (type(written) is int and written >= 0):
            written = usage.get('cache_creation_input_tokens')
        if type(written) is int and written >= 0:
            last['prompt_eval_cache_write_count'] = written
        # What the request cost, in US dollars, where the service says (OpenRouter's usage does).
        cost = usage.get('cost')
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
            last['cost'] = cost
        # Who answered, only where another might have: a name that comes back otherwise than asked is no other model.
        other = answered_by(said, model, fallbacks) if fallbacks else None
        if other is not None:
            last['answered_by'] = other
        yield last
