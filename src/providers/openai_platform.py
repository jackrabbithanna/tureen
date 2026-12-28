"""OpenAI's own API at one address: the Responses API for chat, with embeddings, images, and decisions.

The model list names each model and nothing else, so what a model takes comes from the table below.
"""
import copy
import json
import re
from dataclasses import dataclass, replace
from gettext import gettext as _

from ..records import FAST, VERBOSITIES
from ..sent_files import FILE_NAME, PDF
from . import imaging, systemone
from .base import (WEB_SEARCH, Capabilities, function_tools, host_search, keep_refused, named, refused_before,
                   supports)
from .openai import (OpenAICompatibleProvider, find, fingerprint, image_url, narrowed, table, text, whole_calls,
                     wire_messages)
from .transport import PROTOCOL, STATUS, ProviderError, RequestCancelled, error_text

# model-updates: openai-api
URL = 'https://api.openai.com'

# What a reasoning model may be asked, measured on 2026-11-24 by sending each effort and setting to each model;
# `gpt-6.3-astra` on 2026-12-26, with two names that end in `-healthcare`, which take the efforts of the name without it.
# The efforts are OpenAI's names. How temperature, Top P, and logprobs are taken:
# ALWAYS by a model that does not reason; DEFAULT with effort `none`, which is the model's own default;
# OFF only with effort `none` sent; NEVER at all.
ALWAYS, DEFAULT, OFF, NEVER = 'always', 'default', 'off', 'never'
TO_HIGH = ('low', 'medium', 'high')
NONE_TO_XHIGH = ('none',) + TO_HIGH + ('xhigh',)
TO_MAX = TO_HIGH + ('xhigh', 'max')
# model-updates: openai-thinking
MODELS = {
    'o3': (TO_HIGH, NEVER),
    'gpt-5': (('minimal',) + TO_HIGH, NEVER), 'gpt-5-mini': (('minimal',) + TO_HIGH, NEVER),
    'gpt-5-nano': (('minimal',) + TO_HIGH, NEVER), 'gpt-5-pro': (('high',), NEVER),
    'gpt-5.1': (('none',) + TO_HIGH, DEFAULT),
    'gpt-5.2': (NONE_TO_XHIGH, DEFAULT), 'gpt-5.3-codex': (NONE_TO_XHIGH, DEFAULT),
    'gpt-5.4': (NONE_TO_XHIGH, DEFAULT), 'gpt-5.4-mini': (NONE_TO_XHIGH, DEFAULT),
    'gpt-5.4-nano': (NONE_TO_XHIGH, DEFAULT),
    'gpt-5.2-pro': (('medium', 'high', 'xhigh'), NEVER), 'gpt-5.4-pro': (('medium', 'high', 'xhigh'), NEVER),
    'gpt-5.5-pro': (('medium', 'high', 'xhigh'), NEVER),
    'gpt-5.5': (NONE_TO_XHIGH, OFF),
    'gpt-5.6-luna': (('none',) + TO_MAX, OFF), 'gpt-5.6-sol': (('none',) + TO_MAX, OFF),
    'gpt-5.6-terra': (('none',) + TO_MAX, OFF), 'gpt-6-luna': (('none',) + TO_MAX, OFF),
    'gpt-6-sol': (('none',) + TO_MAX, OFF), 'gpt-6.1-terra': (('none',) + TO_MAX, OFF),
    'gpt-6-astra': (TO_MAX, NEVER), 'gpt-6.1-sol': (TO_MAX, NEVER), 'gpt-6.2-astra': (TO_MAX, NEVER),
    'gpt-6.2-sol': (TO_MAX, NEVER), 'gpt-6.3-astra': (TO_MAX, NEVER),
    'chat-latest': (('medium',), NEVER),  # It thinks, and takes no other effort.
    'gpt-4.1': ((), ALWAYS), 'gpt-4.1-mini': ((), ALWAYS), 'gpt-4.1-nano': ((), ALWAYS),
    'gpt-4o': ((), ALWAYS), 'gpt-4o-mini': ((), ALWAYS),
}
# Context and output limits where OpenAI documents them, by a model's base name; from `gpt-5.4` on, the published
# figures as OpenRouter's public list of models gave them for OpenAI's models on 2026-12-20.
# model-updates: openai-limits
LIMITS = {'gpt-4.1': (1047576, 32768), 'gpt-4.1-mini': (1047576, 32768), 'gpt-4.1-nano': (1047576, 32768),
          'gpt-4o': (128000, 16384), 'gpt-4o-mini': (128000, 16384), 'o3': (200000, 100000),
          **{name: (400000, 128000) for name in ('gpt-5', 'gpt-5-mini', 'gpt-5-nano', 'gpt-5-pro', 'gpt-5.1',
                                                  'gpt-5.2', 'gpt-5.2-pro', 'gpt-5.3-codex')},
          **{name: (1050000, 128000) for name in ('gpt-5.4', 'gpt-5.4-pro', 'gpt-5.5', 'gpt-5.5-pro')},
          **{name: (400000, 128000) for name in ('gpt-5.4-mini', 'gpt-5.4-nano', 'gpt-5.6-cyber')},
          **{name + pro: (1050000, 128000) for pro in ('', '-pro') for name in (
              'gpt-5.6-luna', 'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-6-astra', 'gpt-6-luna', 'gpt-6-sol', 'gpt-6.1-sol',
              'gpt-6.1-terra', 'gpt-6.2-astra', 'gpt-6.2-sol')},
          'gpt-6.3-astra': (1050000, 128000)}
# What a chat model the table does not name takes, so that one newer than the table is never of a context not known:
# the least context of the current models above. A model smaller than this is sent a request its host refuses as too
# long; an agent's run summarises and tries again on that refusal, and a chat shows the host's words.
DEFAULT_LIMITS = (400000, 128000)
# model-updates: openai-embedding-context
EMBEDDING_CONTEXT = 8191

# Models that do something other than chat, embed, or make images: speech, transcription, realtime, moderation,
# and search, which needs a tool of its own.
# model-updates: openai-kinds
LEFT_OUT = re.compile(r'(^|-)(tts|whisper|transcribe|audio|realtime|live|moderation|search)(-|$)|^(tts|dall-e)')
# What a name may end in that says nothing of what the model takes: a snapshot's date, a healthcare variant, or both.
SNAPSHOT = re.compile(r'(-\d{4}-\d{2}-\d{2}|-healthcare)+$')

# The thinking settings the application offers, from the efforts a model takes. Max is the highest it has.
LEVELS = ((False, 'none'), ('low', 'low'), ('medium', 'medium'), ('high', 'high'))

# The image settings every gpt-image model takes, measured on 2026-11-24; aspect ratios are sent as a size. On
# 2026-12-26 each of `gpt-image-2.5-flare`, `gpt-image-2.5-sunburst`, `gpt-image-2.6-flare` and
# `gpt-image-2.6-sunburst` made a transparent PNG of 1024x1024 at low quality, and named these qualities as its own.
# model-updates: openai-images
SIZES = {'1:1': '1024x1024', '3:2': '1536x1024', '2:3': '1024x1536'}
IMAGE_SETTINGS: dict = {
    'aspect_ratio': {'type': 'enum', 'values': list(SIZES)},
    'quality': {'type': 'enum', 'values': ['low', 'medium', 'high']},
    'output_format': {'type': 'enum', 'values': ['png', 'jpeg', 'webp']},
    'background': {'type': 'enum', 'values': ['transparent', 'opaque']},
    'n': {'type': 'range', 'min': 1, 'max': 10},
    'input_references': {'type': 'range', 'min': 0, 'max': 16},
}
# Models that refuse a transparent background, by base name.
OPAQUE = ('gpt-image-2',)

# The models the Decisions API takes, by base name: the one its reference lists, and the only one of the listed
# models it accepted on 2026-11-24. The model list does not say which decide.
# model-updates: openai-deciders
DECIDERS = ('gpt-6-luna',)
# The application's question types as the Decisions API names them. It has no box questions.
QUESTION_TYPES = {'noul': 'predicate', 'choice': 'choice', 'score': 'score'}

# The chat models that cannot search the web, by base name: OpenAI refuses the search's tool for them. Every other one
# measured took it, on 2026-12-25 by the count call (WP-317), so one the table does not name is taken to.
# model-updates: openai-search
NO_SEARCH = ('gpt-4.1-nano',)
# The host's search as the request's tools name it, what `include` names to be given the addresses each search found,
# an item of the reply for each thing the search did, and the actions of one that opened a page, which is no search.
SEARCH_TOOL = 'web_search'
SEARCH_SOURCES = 'web_search_call.action.sources'
SEARCH_CALL = 'web_search_call'
OPENED = ('open_page', 'find_in_page')

# The chat models with a fast tier, by base name: each answered a request with `service_tier: "fast"` at a fast tier on
# 2026-12-26. OpenAI refuses the word for no model, and one without the tier answers at its standard one: so did
# `gpt-5.4-nano`, `chat-latest`, `gpt-5.2-pro`, `gpt-5.4-pro` and `gpt-5.5-pro`. One not here is offered no Fast.
# model-updates: openai-fast
FAST_MODELS = ('gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'gpt-5.1', 'gpt-5.2', 'gpt-5.3-codex', 'gpt-5.4',
               'gpt-5.4-mini', 'gpt-5.5', 'gpt-5.6-luna', 'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-6-luna', 'gpt-6-sol',
               'gpt-6-astra', 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra')
# The reply's own `service_tier` where it was made at a fast tier: models to `gpt-5.6` say `priority`, later ones
# `fast`.
FAST_TIERS = ('fast', 'priority')

# The chat models that take how full a reply is to be, `text.verbosity`, by base name: each took `low` by the count call
# on 2026-12-26. `gpt-4o`, `gpt-4.1`, their smaller ones and `chat-latest` refuse all but `medium`; `o3` could not be
# asked. One not here is offered no Reply Detail.
# model-updates: openai-verbosity
VERBOSITY_MODELS = ('gpt-5', 'gpt-5-mini', 'gpt-5-nano', 'gpt-5-pro', 'gpt-5.1', 'gpt-5.2', 'gpt-5.2-pro', 'gpt-5.3-codex',
                    'gpt-5.4', 'gpt-5.4-mini', 'gpt-5.4-nano', 'gpt-5.4-pro', 'gpt-5.5', 'gpt-5.5-pro', 'gpt-5.6-luna',
                    'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-6-luna', 'gpt-6-sol', 'gpt-6-astra', 'gpt-6.1-sol',
                    'gpt-6.1-terra', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra')

# A PDF sent with a message (`documents`), as an `input_file` part before the message's text and its images, to every
# chat model. What one page is counted as in the context's measure: measured on 2026-12-25 (WP-317), a page is charged
# as its text and about 13 tokens more (815 for a page of 45 full lines), and one that is a picture alone, as a scan is,
# as an image: 956 at `detail` `low` and 2,878 at `high`, OpenAI's own choice from GPT-5.6 on. 1,000 is a full page of
# text with room; a scan on a newer model counts about three times that.
# model-updates: openai-documents
PAGE_TOKENS = 1000
# The most bytes the files of one request may hold, by OpenAI's guide, which states no limit of pages.
MOST_FILES = 50000000

# What a reply carries for the next request (`carried`), each part under its type. A reasoning item's encrypted
# content, asked for with `include` on a model that reasons and nothing stored (measured on 2026-12-13, WP-242), and
# sent back as `{type: "reasoning", encrypted_content, summary: []}`, its summary required and empty, with no id.
REASONING = 'reasoning'
ENCRYPTED = 'reasoning.encrypted_content'
# And the `phase` of its message items, `commentary` before a call or `final_answer` (measured on 2026-12-26), which
# OpenAI asks to be given back with each: one part whose value is JSON, `[[phase or null, length], ...]`, the items in
# order, each with the characters of its text, since a reply's text is kept as one. Any other phase is kept as it came.
PHASE = 'phase'
# The code of a request refused for a reasoning item another organisation's key made, or one changed.
NOT_VERIFIED = 'invalid_encrypted_content'

# Sampling options the Responses API takes, by the name the application uses. It has no seed or stop sequences.
OPTION_NAMES = {'temperature': 'temperature', 'top_p': 'top_p', 'num_predict': 'max_output_tokens'}
SAMPLING = ('temperature', 'top_p')


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('OpenAI')


def base_name(name):
    """The name a model's settings are listed under: without a date, a fine-tune, or a healthcare variant."""
    if name.startswith('ft:'):
        name = name[3:].split(':', 1)[0]
    return SNAPSHOT.sub('', name)


def kind(name):
    """What a listed model does: `chat`, `embedding`, `image`, or None for one left out."""
    base = base_name(name)
    if base.startswith('text-embedding-'):
        return 'embedding'
    if base.startswith(('gpt-image-', 'chatgpt-image')):
        return 'image'
    if LEFT_OUT.search(base):
        return None
    return 'chat' if base in MODELS or base.startswith(('gpt-', 'o', 'chat')) else None


def model_settings(name):
    """The efforts and sampling rule of a chat model. One not in the table is taken to reason as most do."""
    base = base_name(name)
    if base in MODELS:
        return MODELS[base]
    if base.startswith(('gpt-4.1', 'gpt-4o')):
        return (), ALWAYS
    return (('high',) if base.endswith('-pro') else TO_HIGH), NEVER


def thinking_levels(efforts):
    """The application's thinking settings for a model's efforts; Max stands for its highest above High."""
    levels = [level for level, effort in LEVELS if effort in efforts]
    return levels + ['max'] if {'xhigh', 'max'} & set(efforts) else levels


def effort(thinking, efforts):
    """OpenAI's effort for a thinking setting, refused where the model has none for it."""
    names: dict = dict(LEVELS)
    names['max'] = 'max' if 'max' in efforts else 'xhigh'
    if type(thinking) not in (bool, str) or thinking not in names or names[thinking] not in efforts:
        raise ProviderError(_('Invalid thinking setting'))
    return names[thinking]


def limits(name):
    """A model's context and most a reply may hold: the table's, else the default for a chat model."""
    known = LIMITS.get(base_name(name)) or (DEFAULT_LIMITS if kind(name) == 'chat' else None)
    return {'context_length': known[0], 'max_completion_tokens': known[1]} if known else {}


# model-updates: openai-capabilities
def describe(model):
    """Details of a chat model, in the shape the other hosted types give."""
    efforts, sampling = model_settings(model['id'])
    parameters = ['max_tokens', 'response_format', 'tools']
    parameters += ['reasoning'] if efforts else []
    parameters += ['temperature', 'top_p', 'logprobs'] if sampling != NEVER else []
    known = ['completion', 'vision', 'documents', 'tools'] + (['thinking'] if efforts else [])
    result: dict = {'capabilities': known, 'supported_parameters': parameters}
    if base_name(model['id']) not in NO_SEARCH:
        result['capabilities'].append(WEB_SEARCH)
    if efforts:
        result['thinking_levels'] = thinking_levels(efforts)
    if has_fast(model['id']):
        result['speeds'] = [FAST]
    if has_verbosity(model['id']):
        result['verbosities'] = list(VERBOSITIES)
    result.update(limits(model['id']))
    result.update(shutdown(model))
    return result


def has_fast(name):
    """Whether a chat model has a fast tier (`FAST_MODELS`)."""
    return base_name(name) in FAST_MODELS


def has_verbosity(name):
    """Whether a chat model takes how full a reply is to be (`VERBOSITY_MODELS`)."""
    return base_name(name) in VERBOSITY_MODELS


def shutdown(model):
    """The date OpenAI's list says a model is shut down on, as a detail of it; nothing where it says none."""
    return {'shutdown_date': model['shutdown_date']} if isinstance(model.get('shutdown_date'), str) else {}


def describe_embedding(model):
    return {'capabilities': ['embedding'], 'context_length': EMBEDDING_CONTEXT, **shutdown(model)}


def describe_image(model):
    settings = copy.deepcopy(IMAGE_SETTINGS)
    if base_name(model['id']) in OPAQUE:
        settings['background']['values'] = ['opaque']
    return {'capabilities': imaging.capabilities(True), 'image_parameters': settings, **shutdown(model)}


def tag(model):
    return {'name': model['id'], 'digest': fingerprint(model['id'], model.get('created'))}


def words(value):
    """Text for a field that takes only text: a description or label given as JSON is sent as JSON text."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def json_parts(value):
    """Content parts for a value given as JSON: an object, or a list of objects, as JSON; anything else as text."""
    if isinstance(value, dict) or (isinstance(value, list) and value and all(isinstance(item, dict) for item in value)):
        return [{'type': 'input_json', 'data': copy.deepcopy(value)}]
    return [{'type': 'input_text', 'text': words(value)}]


def decision_question(name, question):
    """One question of the application's canonical form, as the Decisions API takes it."""
    kind = question.get('type')
    if kind not in QUESTION_TYPES:
        raise ProviderError(_('This server does not accept: {0}.').format(f'{kind} questions'))
    instructions = question.get('instructions')
    criteria = question.get('criteria')
    # Instructions are required; a question without them asks what its name says.
    parts = json_parts(instructions) if instructions is not None and not isinstance(instructions, str) else []
    prompt = instructions if isinstance(instructions, str) else ('' if parts else name)
    if kind == 'noul' and criteria:
        # A predicate has no place of its own for what true and false mean, so the instructions say it.
        meaning = '\n'.join(f'{key}: {words(value)}' for key, value in criteria.items() if value is not None)
        prompt = '\n\n'.join(part for part in (prompt, meaning) if part)
    if parts:
        result_instructions: object = parts + ([{'type': 'input_text', 'text': prompt}] if prompt else [])
    else:
        result_instructions = prompt
    result: dict = {'type': QUESTION_TYPES[kind], 'name': name, 'instructions': result_instructions}
    if kind == 'choice':
        result['choices'] = [dict({'value': value}, **({'description': words(meaning)} if meaning is not None else {}))
                             for value, meaning in criteria.items()]
    elif kind == 'score':
        result['levels'] = [{'label': words(level)} for level in criteria]
    return result


def decision_input(state, images=None):
    """The state, with any images, as the input of a decision."""
    if not images and isinstance(state, str):
        return state
    parts = [] if state in (None, '') else (
        [{'type': 'input_text', 'text': state}] if isinstance(state, str) else json_parts(state))
    parts += [{'type': 'input_image', 'image_url': image_url(image)} for image in images or ()]
    return [{'role': 'user', 'content': parts}]


def decision_body(model, state, questions, images=None):
    return {'model': model, 'input': decision_input(state, images),
            'questions': [decision_question(name, question) for name, question in questions.items()]}


def system_one_answer(answer):
    """One answer of the Decisions API in the shape `decision.parse_result` reads; one it does not know stays."""
    kind = answer.get('type')
    rest = {key: copy.deepcopy(value) for key, value in answer.items()
            if key not in ('type', 'name', 'probability', 'choice', 'score', 'probabilities')}
    rows = [row for row in answer.get('probabilities') or [] if isinstance(row, dict)]
    if kind == 'predicate':
        return dict(rest, type='noul', noul=answer.get('probability'))
    if kind == 'choice':
        return dict(rest, type='choice', choice=answer.get('choice'),
                    probabilities={str(row.get('value')): row.get('probability') for row in rows})
    if kind == 'score':
        return dict(rest, type='score', score=answer.get('score'),
                    probabilities={str(row.get('value')): row.get('probability') for row in rows},
                    legend={str(row.get('value')): row.get('label') for row in rows})
    return copy.deepcopy(answer)


def system_one_result(raw, questions):
    """A decision as System One answers one: answers by question name, the rest as it came."""
    answers = raw.get('answers')
    if not isinstance(answers, list):
        raise ProviderError(_('The response has no answers.'))
    names = list(questions)
    named_answers = {}
    for index, answer in enumerate(answers):
        if not isinstance(answer, dict):
            continue
        # Each answer names its question; where it does not, its place does.
        name = answer.get('name') if answer.get('name') in questions else (
            names[index] if index < len(names) else None)
        if name is not None and name not in named_answers:
            named_answers[name] = system_one_answer(answer)
    return dict({key: copy.deepcopy(value) for key, value in raw.items() if key != 'answers'}, answers=named_answers)


def carried_items(message, calls):
    """The reasoning items a reply carried, by their place: (those before its text, those before the first call,
    {a call's place: those before that call}). A part with a call among the reply's `calls` goes before it; one with
    no call before the text; one whose call is not there before the first call. A part refused before, or one whose
    value is not a non-empty string (an empty one is refused), is left out; so is the reply's phases (`phased`)."""
    first: list = []
    lost: list = []
    by_call: dict = {}
    for part in message.get('carried') or ():
        value = table(part).get('value')
        if table(part).get('type') == PHASE:
            continue
        if not isinstance(value, str) or not value or refused_before(value):
            continue
        item = {'type': REASONING, 'encrypted_content': value, 'summary': []}
        place = part.get('call')
        if place is None:
            first.append(item)
        elif type(place) is int and 0 <= place < calls:
            by_call.setdefault(place, []).append(item)
        else:
            lost.append(item)
    return first, lost, by_call


def phased(message, content):
    """A reply's text as the messages it goes back as: [(words, phase or None)], one for each message item it was made
    of where the phases it carried (`PHASE`) fit the text; else the whole of it with none, as for a reply that
    carried none and one whose text is not what it was."""
    whole = [(content, None)]
    kept = next((part.get('value') for part in message.get('carried') or () if table(part).get('type') == PHASE), None)
    if not isinstance(kept, str) or not isinstance(content, str):
        return whole
    try:
        spans = [(phase, length) for phase, length in json.loads(kept)]
    except (TypeError, ValueError):
        return whole
    if (any(type(length) is not int or length < 1 or not isinstance(phase, (str, type(None))) for phase, length in spans)
            or sum(length for _phase, length in spans) != len(content)):
        return whole
    made, start = [], 0
    for phase, length in spans:
        made.append((content[start:start + length], phase))
        start += length
    return made


def file_part(document):
    """A PDF of a message (`documents`: its base64 and its pages) as a part of the message's content. Its `detail` is
    left to OpenAI."""
    return {'type': 'input_file', 'filename': FILE_NAME, 'file_data': f'data:{PDF};base64,{document["data"]}'}


def check_documents(messages):
    """Raise ProviderError, in words, where the PDFs of a request pass the limit (`MOST_FILES`), the images beside them
    counted too."""
    held = [document['data'] for message in messages for document in message.get('documents') or ()]
    if not held:
        return
    held += [image for message in messages for image in message.get('images') or () if isinstance(image, str)]
    if sum(len(data) * 3 // 4 for data in held) > MOST_FILES:
        raise ProviderError(_('The PDFs and images of this chat hold more than {0} MB, the most one request may hold. '
                              'Start a new chat, or send fewer or smaller files.').format(MOST_FILES // 1000000))


def input_items(messages, images=None, carry=True):
    """History in Ollama's shape as Responses input items; `images` go on a final user message. What a reply carried
    goes back at its place where `carry` (`carried_items`), and its text with its phases always (`phased`), which no
    request is refused for. A user's PDFs go before its text and its images."""
    items: list = []
    for given, message in zip(messages, wire_messages(messages, images)):
        role, content = message['role'], message.get('content')
        if role == 'tool':
            items.append({'type': 'function_call_output', 'call_id': message['tool_call_id'],
                          'output': content if isinstance(content, str) else json.dumps(content)})
            continue
        calls = message.get('tool_calls') or []
        first, lost, by_call = carried_items(given, len(calls)) if carry and role == 'assistant' else ([], [], {})
        items += first
        if isinstance(content, list):
            kind = 'output_text' if role == 'assistant' else 'input_text'
            content = [{'type': kind, 'text': part['text']} if part['type'] == 'text'
                       else {'type': 'input_image', 'image_url': part['image_url']['url']} for part in content]
        files = [file_part(document) for document in given.get('documents') or ()] if role == 'user' else []
        if files:
            content = files + (content if isinstance(content, list)
                               else [{'type': 'input_text', 'text': content}] if content else [])
        if role != 'assistant':
            items.append({'role': role, 'content': content})
        elif content:
            items += [dict({'role': role, 'content': words}, **({'phase': phase} if phase else {}))
                      for words, phase in phased(given, content)]
        items += lost
        for place, call in enumerate(calls):
            function = call['function']
            items += by_call.get(place, [])
            items.append({'type': 'function_call', 'call_id': call['id'], 'name': function['name'],
                          'arguments': function['arguments']})
    return items


def holds_carried(data):
    """Whether a request sends a reasoning item a reply carried."""
    return any(table(item).get('type') == REASONING for item in data.get('input') or ())


def flat_tools(tools):
    """Tools in the chat shape, as the Responses API takes them; strict mode would refuse loose schemas. The host's
    search, where the tools hold it (`base.host_search`), goes after the functions, which are the same without it."""
    result = []
    for tool in function_tools(tools):
        function = table(table(tool).get('function'))
        if table(tool).get('type') != 'function' or not function:
            raise ProviderError(_('This server does not accept: {0}.').format(table(tool).get('type')))
        result.append({'type': 'function', 'strict': False, **copy.deepcopy(function)})
    if host_search(tools) is not None:
        result.append({'type': SEARCH_TOOL})
    return result


def responses_body(model, messages, options=None, thinking=None, logprobs=False, top_logprobs=None,
                   images=None, format=None, keep_alive=None, tools=None, carry=True, speed=None,
                   verbosity=None):
    """A streamed Responses API request; nothing is kept on the server. A model that reasons is asked for its
    reasoning's encrypted content, and given back what its replies carried where `carry`. With the host's search among
    the `tools`, the most calls of the host's own tools (`max_tool_calls`, at least one) and the addresses each search
    found are asked for too. Fast is asked for with `speed`, of a model that has it; else no tier is named, so that one
    set in the person's OpenAI project holds. How full the reply is to be is asked for with `verbosity`, of a model that
    takes it, in the one `text` object that holds the output's format too; else nothing is said of it."""
    check_documents(messages)
    efforts, _sampling = model_settings(model)
    data: dict = {'model': model, 'input': input_items(messages, images, carry), 'stream': True, 'store': False}
    refused = sorted(set(options or {}) - set(OPTION_NAMES)) + (['keep_alive'] if keep_alive is not None else [])
    if refused:
        raise ProviderError(_('This server does not accept: {0}.').format(', '.join(refused)))
    for name, value in (options or {}).items():
        if name == 'num_predict' and isinstance(value, (int, float)) and value < 0:
            continue
        data[OPTION_NAMES[name]] = copy.deepcopy(value)
    if format is not None:
        if format == 'json':
            data['text'] = {'format': {'type': 'json_object'}}
        elif isinstance(format, dict):
            data['text'] = {'format': {'type': 'json_schema', 'name': 'response', 'schema': copy.deepcopy(format),
                                       'strict': False}}
        else:
            raise ProviderError(_('Invalid output format'))
    if verbosity in VERBOSITIES and has_verbosity(model):
        data.setdefault('text', {})['verbosity'] = verbosity
    if efforts:
        # Asked for whatever the effort, so that what the model thought is shown.
        data['reasoning'] = {'summary': 'auto'}
        if thinking is not None:
            data['reasoning']['effort'] = effort(thinking, efforts)
    elif thinking not in (None, False):
        raise ProviderError(_('Invalid thinking setting'))
    include = []
    if logprobs:
        include.append('message.output_text.logprobs')
        if top_logprobs is not None:
            if not isinstance(top_logprobs, int) or not 0 <= top_logprobs <= 20:
                raise ProviderError(_('Top logprobs must be between 0 and 20'))
            data['top_logprobs'] = top_logprobs
    if efforts:
        include.append(ENCRYPTED)
    found = host_search(tools)
    if found is not None:
        include.append(SEARCH_SOURCES)
    if include:
        data['include'] = include
    if tools:
        data['tools'] = flat_tools(tools)
    if found is not None:
        most = found.get('max_uses')
        data['max_tool_calls'] = most if type(most) is int and most >= 1 else 1
    if speed == FAST and has_fast(model):
        data['service_tier'] = FAST
    return data


# What OpenAI's count of a request (`/v1/responses/input_tokens`) refuses of the request itself, each with 400 "Unknown
# parameter", measured on 2026-12-26 (WP-346). It takes all the rest, and what it counts is the request's `input_tokens`.
# model-updates: openai-count
NOT_COUNTED = ('stream', 'store', 'max_output_tokens', 'include', 'max_tool_calls', 'service_tier', 'temperature',
               'top_p', 'top_logprobs')


def count_body(*settings, **named):
    """The body that has a request counted: the request's own (`responses_body`) without what the count refuses."""
    return {name: value for name, value in responses_body(*settings, **named).items() if name not in NOT_COUNTED}


def read_event(line, loads=json.loads):
    """One line of the event stream: an event object, or None for event names and comments."""
    line = line.strip()
    if not line.startswith(b'data:'):
        return None
    try:
        event = loads(line[5:].strip())
    except (ValueError, UnicodeError, RecursionError):
        event = None
    if not isinstance(event, dict):
        raise ProviderError(_('Invalid JSON received from the server'))
    return event


def decode_event(line):
    event = read_event(line)
    if event is None:
        return None
    kind = event.get('type')
    if kind == 'error':
        raise ProviderError(error_text(event.get('error') or event) or _('The response failed.'))
    if kind == 'response.failed':
        raise ProviderError(error_text(table(event.get('response')).get('error')) or _('The response failed.'))
    return event


# Why an incomplete response stopped, in the words a finish reason uses elsewhere.
STOPPED = {'max_output_tokens': 'length', 'content_filter': 'content_filter'}


def counts(usage, resent, searched=0):
    """The last chunk's figures: the prompt, the output (its reasoning within it), what was read from a cache, what was
    written to one (`prompt_eval_cache_write_count`), the reasoning alone (`eval_reasoning_count`), the searches the
    host made (`web_search_count`, where there were any), and whether the request was sent again without what it
    carried (`reasoning_resent_count`)."""
    # What was written is part of `input_tokens`, as what was read is: measured on 2026-12-26 (WP-346), when a first
    # request of 2,653 input tokens to `gpt-6-luna` wrote 2,650 of them and the next read as many.
    figures = (('prompt_eval_count', usage.get('input_tokens')), ('eval_count', usage.get('output_tokens')),
               ('prompt_eval_cached_count', table(usage.get('input_tokens_details')).get('cached_tokens')),
               ('eval_reasoning_count', table(usage.get('output_tokens_details')).get('reasoning_tokens')))
    found = {key: value for key, value in figures if type(value) is int}
    written = table(usage.get('input_tokens_details')).get('cache_write_tokens')
    if type(written) is int and written >= 0:
        found['prompt_eval_cache_write_count'] = written
    if searched > 0:
        found['web_search_count'] = searched
    if resent:
        found['reasoning_resent_count'] = resent
    return found


def served(tier, asked):
    """The speed a reply was made at, as its figures say it (`speed`), by its own `service_tier`: `fast`; `standard`
    where Fast was `asked` for and not given, which OpenAI may do and charges as such; else nothing."""
    return {'speed': FAST} if tier in FAST_TIERS else {'speed': 'standard'} if asked else {}


def entries(value):
    """The objects of a list the API gave; none where it is no list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def cited_in(message):
    """(address, title) of each citation in a message item's text, in order."""
    return [(text(note.get('url')), text(note.get('title'))) for part in entries(message.get('content'))
            for note in entries(part.get('annotations')) if note.get('type') == 'url_citation' and text(note.get('url'))]


def sources_of(cited):
    """The sources a reply cites, each once, in the order first cited: `[{'url', 'title'}]`, each address as OpenAI
    wrote it."""
    titles: dict = {}
    for url, title in cited:
        titles[url] = titles.get(url) or title
    return [{'url': url, 'title': title} for url, title in titles.items()]


def query_of(action):
    """What a search asked: its queries where it made several at once, else its one."""
    given = action.get('queries')
    queries = [query for query in given if isinstance(query, str) and query] if isinstance(given, list) else []
    return '; '.join(queries) if len(queries) > 1 else text(action.get('query')) or ''.join(queries)


def searches_of(items, sources):
    """What a reply's `web_search_call` items did: (its searches as the last chunk gives them, `searches`; the pages it
    opened before any search, `[{'url', 'title'}]`). A search is its query and what it found, or its error; the API
    names what it found by address alone, so a title is that of a citation of the same address among `sources`. A page
    opened is no search (it is not charged): it joins what the search before it found. An item left unfinished, as
    `max_tool_calls` leaves one, is nothing."""
    titles = {source['url']: source['title'] for source in sources}
    made: list = []
    alone: list = []
    places = alone  # Where a page opened goes: what the latest search found.
    for item in items:
        action, status = table(item.get('action')), item.get('status')
        opened = action.get('type') in OPENED
        if status == 'failed' and not opened:
            made.append({'query': query_of(action), 'results': [],
                         'error': text(table(item.get('error')).get('code')) or status})
        elif status == 'completed' and action.get('type') == 'search':
            places = []
            for url in (text(source.get('url')) for source in entries(action.get('sources'))):
                if url:
                    places.append({'title': titles.get(url, ''), 'url': url})
            made.append({'query': query_of(action), 'results': places})
        elif status == 'completed' and opened:
            url = text(action.get('url'))
            if url and all(place['url'] != url for place in places):
                places.append({'title': titles.get(url, ''), 'url': url})
    return made, alone


def _chain(first, lines):
    if first is not None:
        yield first
    yield from lines


@dataclass(frozen=True)
class OpenAIProvider(OpenAICompatibleProvider):
    kind = 'openai_official'
    label = default_name = name_example = 'OpenAI'
    url_example = ''  # The address is fixed.
    key_url = 'https://platform.openai.com/api-keys'
    fixed_url = URL
    requires_key = True
    is_paid = True
    key_optional = False
    optional_suffix = ''
    # The Responses API has no seed and no stop sequences.
    capabilities = Capabilities(embeddings=True, thinking_levels=True, structured_output=True, tools=True,
                                logprobs=True, thinking_text=True, image_generation=True, image_references=True,
                                decisions=True, decision_images=True, decision_question_limit=400,
                                decision_image_formats=systemone.ASSET_FORMATS, left_out=('seed', 'stop'),
                                carries_reasoning=True, carries_past_summary=True, web_search=True,
                                documents=True, page_tokens=PAGE_TOKENS, exact_count=True)

    @classmethod
    def check_url(cls, url):
        if url != cls.fixed_url:
            raise ValueError(_('OpenAI requires {0}.').format(cls.fixed_url))

    def _address(self, endpoint):
        if self.url != self.fixed_url:
            raise ProviderError(_('OpenAI requires {0}.').format(self.fixed_url))
        return super()._address(endpoint)

    def _explain(self, status, detail):
        # Only a 401 is about the key. A 403 is a region, a verification, or a project's limits on models, and
        # a 429 for want of credit is not a rate limit: OpenAI's words say which.
        if status == 403 or (status == 429 and table(detail).get('code') == 'insufficient_quota'):
            return error_text(detail)
        return super()._explain(status, detail)

    def model_capabilities(self, details):
        caps = narrowed(self.capabilities, details)
        # Details that say nothing of a model leave the type's record, as for its other capabilities.
        return replace(caps, web_search=caps.web_search and supports(details, WEB_SEARCH) is not False,
                       documents=caps.documents and supports(details, 'documents') is not False)

    def check(self, wire, host, model, details):
        super().check(wire, host, model, details)
        if kind(model) != 'chat':
            return
        _efforts, sampling = model_settings(model)
        sampled = [name for name in SAMPLING if name in (wire.options or {})] + (['logprobs'] if wire.logprobs else [])
        thinking_off = wire.thinking is False or (wire.thinking is None and sampling == DEFAULT)
        if sampled and sampling in (DEFAULT, OFF) and not thinking_off:
            name = host.get('name') or host.get('hostname', '')
            raise ValueError(_('{host} takes Temperature, Top P, and logprobs only with thinking Off.').format(
                host=f'{name} ({model})'))

    def request_body(self, model, messages, *settings, **named):
        return responses_body(model, messages, *settings, **named)

    def _catalog(self, wanted, timeout, cancellable):
        return [model for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
                if kind(model['id']) == wanted]

    def list_models(self, timeout=10, cancellable=None):
        return [tag(model) for model in self._catalog('chat', timeout, cancellable)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), context_length=EMBEDDING_CONTEXT, **shutdown(model))
                for model in self._catalog('embedding', timeout, cancellable)]

    def list_image_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **describe_image(model)) for model in self._catalog('image', timeout, cancellable)]

    def model_tag(self, name, timeout=10, cancellable=None):
        listed = self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
        return named([tag(model) for model in listed if kind(model['id']) in ('chat', 'embedding')], name)

    def embedding_context(self, name, timeout=10, cancellable=None):
        find(self._catalog('embedding', timeout, cancellable), 'id', name)
        return EMBEDDING_CONTEXT

    def show_model(self, name, timeout=10, cancellable=None):
        model = find(self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable), 'id', name)
        describer = {'chat': describe, 'embedding': describe_embedding, 'image': describe_image}.get(kind(name))
        if describer is None:
            raise ProviderError(_('Selected model is no longer available.'))
        return describer(model)

    def list_decision_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), capabilities=systemone.capabilities(True))
                for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
                if base_name(model['id']) in DECIDERS]

    def decide(self, model, state, questions, images=None, keep_alive=None, timeout=120, cancellable=None):
        """Ask a decision model the named `questions` about `state`; returns the answer in System One's shape."""
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        body = decision_body(model, state, questions, images)
        raw = self.transport.request(lambda: self._address('/decisions'), lambda: body, 'POST', timeout, cancellable,
                                     **self._hooks())
        return system_one_result(raw, questions)

    def generate_image(self, model, prompt, options, references=None, timeout=300, cancellable=None):
        """Ask an image model for images of `prompt`; returns the server's answer as it came."""
        options = imaging.chosen(options, tuple(name for name in IMAGE_SETTINGS if name != 'input_references'))
        ratio = options.pop('aspect_ratio', None)
        if ratio is not None:
            if ratio not in SIZES:
                raise ProviderError(_('This server does not accept: {0}.').format(f'aspect_ratio {ratio}'))
            options['size'] = SIZES[ratio]
        if references:
            # Edits take the images as JSON where each is a data URL.
            body = {'model': model, 'prompt': prompt, **options,
                    'images': [{'image_url': url} for url in imaging.urls(references)]}
            endpoint = '/images/edits'
        else:
            body, endpoint = {'model': model, 'prompt': prompt, **options}, '/images/generations'
        return imaging.post(self, lambda: self._address(endpoint), body, timeout, cancellable)

    def _stream(self, data, timeout, cancellable):
        """(the event lines of a request, its first event): an HTTP error is raised before anything streamed."""
        lines = self.transport.stream_lines(lambda: self._address('/responses'), lambda: data,
                                            timeout, cancellable, decode=decode_event, **self._hooks())
        try:
            first = next(lines)
        except StopIteration:
            return lines, None  # A body with no event: the spent stream, closed as any other.
        except BaseException:
            lines.close()
            raise
        return lines, first

    def chat(self, model, messages, options=None, thinking=None, logprobs=False,
             top_logprobs=None, images=None, timeout=300, cancellable=None, format=None,
             keep_alive=None, tools=None, speed=None, verbosity=None):
        settings = (options, thinking, logprobs, top_logprobs, images, format, keep_alive, tools)
        data = self.request_body(model, messages, *settings, speed=speed, verbosity=verbosity)
        resent = 0
        try:
            lines, first = self._stream(data, timeout, cancellable)
        except RequestCancelled:
            raise
        except ProviderError as exc:
            # A reasoning item works only in the organisation that made it, and a host's key may change in place: a
            # request refused for an item it carried is sent once more without any.
            if exc.kind != STATUS or exc.status != 400 or exc.code != NOT_VERIFIED or not holds_carried(data):
                raise
            data = self.request_body(model, messages, *settings, carry=False, speed=speed, verbosity=verbosity)
            resent = 1
            lines, first = self._stream(data, timeout, cancellable)
            keep_refused(messages)  # Taken without them: from now on they are not sent, and nothing is sent twice.
        yield from self._read(lines, first, resent, 'service_tier' in data)

    def count(self, model, messages, options=None, thinking=None, logprobs=False,
              top_logprobs=None, images=None, timeout=3, cancellable=None, format=None,
              keep_alive=None, tools=None, speed=None, verbosity=None):
        """The input tokens OpenAI counts in the request `chat` would send first for the same arguments. It answers
        nothing and charges nothing; whatever it refuses is raised, and nothing is asked again."""
        data = count_body(model, messages, options, thinking, logprobs, top_logprobs, images, format, keep_alive, tools,
                          speed=speed, verbosity=verbosity)
        raw = self.transport.request(lambda: self._address('/responses/input_tokens'), lambda: data, 'POST', timeout,
                                     cancellable, **self._hooks())
        counted = raw.get('input_tokens')
        if type(counted) is not int or counted < 0:
            raise ProviderError(_('Invalid JSON received from the server'), kind=PROTOCOL)
        return counted

    def _read(self, lines, first, resent, asked=False):
        """Tureen's chunks from the events of a reply: text, the reasoning's summary, calls, and a last chunk with
        the finish reason, the figures, the calls, what the reply carried, the searches the host made and the sources
        its text cites; `asked`, whether Fast was asked for (`served`)."""
        parts: dict = {}   # Calls by their place in the output.
        summaries: set = set()  # (item, index) of each summary part begun.
        carried: list = []  # (a reasoning item's encrypted content, the output index of the call it came before).
        waiting: list = []  # Of `carried`, the places of those since the last call or the text.
        spans: dict = {}  # [phase, length of the text] of each message item, by its place in the output.
        searched: list = []  # The items of the host's search, as each ended.
        cited: list = []  # (address, title) of each citation, in order.
        charged = None  # How many searches OpenAI says it charged.
        finish: str | None = None
        usage: dict = {}
        tier = None
        try:
            for event in _chain(first, lines):
                if event is None:
                    continue
                kind = event.get('type')
                chunk: dict = {'message': {'content': '', 'thinking': ''}}
                if kind == 'response.output_text.delta':
                    chunk['message']['content'] = text(event.get('delta'))
                    spans.setdefault(event.get('output_index'), [None, 0])[1] += len(chunk['message']['content'])
                    if isinstance(event.get('logprobs'), list) and event['logprobs']:
                        chunk['logprobs'] = event['logprobs']
                elif kind == 'response.reasoning_summary_part.added':
                    # Each part of a summary is a paragraph of its own.
                    if summaries:
                        chunk['message']['thinking'] = '\n\n'
                    summaries.add((event.get('item_id'), event.get('summary_index')))
                elif kind == 'response.reasoning_summary_text.delta':
                    chunk['message']['thinking'] = text(event.get('delta'))
                elif kind in ('response.output_item.added', 'response.output_item.done'):
                    item = table(event.get('item'))
                    if item.get('type') == 'function_call':
                        index = event.get('output_index')
                        if index not in parts:
                            for place in waiting:
                                carried[place][1] = index  # Before this call: sent back before it.
                            waiting = []
                        part = parts.setdefault(index, {'id': '', 'name': '', 'arguments': ''})
                        part['id'] = text(item.get('call_id')) or part['id']
                        part['name'] = text(item.get('name')) or part['name']
                        part['arguments'] = text(item.get('arguments')) or part['arguments']
                    elif item.get('type') == 'message':
                        waiting = []  # Before the text: sent back before it.
                        span = spans.setdefault(event.get('output_index'), [None, 0])
                        span[0] = text(item.get('phase')) or span[0]
                        if kind == 'response.output_item.done':
                            cited += cited_in(item)
                    elif item.get('type') == SEARCH_CALL:
                        # Not sent back: OpenAI does nothing with one it is given (measured, WP-317).
                        if kind == 'response.output_item.done':
                            searched.append(item)
                    elif (kind == 'response.output_item.done' and item.get('type') == REASONING
                          and isinstance(item.get('encrypted_content'), str) and item['encrypted_content']):
                        # The summary is shown as the reply's thinking and not kept: only what was encrypted is.
                        waiting.append(len(carried))
                        carried.append([item['encrypted_content'], None])
                elif kind == 'response.function_call_arguments.delta':
                    part = parts.setdefault(event.get('output_index'), {'id': '', 'name': '', 'arguments': ''})
                    part['arguments'] += text(event.get('delta'))
                elif kind in ('response.completed', 'response.incomplete'):
                    response = table(event.get('response'))
                    usage = table(response.get('usage'))
                    tier = response.get('service_tier')
                    charged = table(table(response.get('tool_usage')).get('web_search')).get('num_requests')
                    if kind == 'response.incomplete':
                        reason = text(table(response.get('incomplete_details')).get('reason'))
                        finish = STOPPED.get(reason) or reason or 'incomplete'
                    else:
                        finish = 'tool_calls' if parts else 'stop'
                    break
                if chunk['message']['content'] or chunk['message']['thinking'] or 'logprobs' in chunk:
                    yield chunk
        finally:
            lines.close()
        last: dict = {'message': {'content': '', 'thinking': ''}}
        placed = sorted(index for index in parts if isinstance(index, int))
        if parts:
            last['message']['tool_calls'] = whole_calls({index: parts[index] for index in placed})
        if finish is None:
            # Ended early: hand over what arrived and let the caller report the missing end.
            if parts:
                yield last
            return
        kept = [dict({'value': value, 'type': REASONING}, **({'call': placed.index(index)} if index in placed else {}))
                for value, index in carried]
        phases = [span for span in spans.values() if span[1]]
        if any(phase for phase, _length in phases):
            kept.append({'value': json.dumps(phases), 'type': PHASE})
        if kept:
            last['message']['carried'] = kept
        sources = sources_of(cited)
        searches, opened = searches_of(searched, sources)
        if searches:
            last['message']['searches'] = searches
        sources += [page for page in opened if all(source['url'] != page['url'] for source in sources)]
        if sources:
            last['message']['sources'] = sources
        last.update(done=True, done_reason=finish)
        last.update(counts(usage, resent, charged if type(charged) is int else len(searches)))
        last.update(served(tier, asked))
        yield last
