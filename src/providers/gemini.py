"""Google's Gemini API at one address: the Interactions API, streamed with nothing stored, for chat; embeddings by
`batchEmbedContents`; images by the Interactions API, not streamed and with nothing stored; decisions by the
Decisions API, which stores nothing and takes no `store`.

The model list gives each model's limits and its methods, but not the thinking levels it takes: those are a table
here, measured, matched by the model's name. Every chat model of the list thinks (measured, 2026-12-13), so nothing is
looked up before a chat; a model the table does not have is offered thinking on alone.
"""
import copy
import json
import math
from html.parser import HTMLParser
from dataclasses import dataclass, replace
from gettext import gettext as _
from urllib.parse import quote

from gi.repository import Soup

from ..keys import CredentialError
from ..sent_files import PDF
from . import imaging, systemone
from .base import (WEB_SEARCH, Capabilities, Provider, check_vectors, embedding_inputs, forget_refused,
                   function_tools, host_search, keep_refused, mark_refused, named, refused_before, supports)
from .openai import fingerprint, image_url, table, text, whole_calls, wire_messages
from .transport import (ANSWER, STATUS, ProviderError, RequestCancelled, error_code, error_text, too_long,
                        validate_url)

# model-updates: gemini-api
URL = 'https://generativelanguage.googleapis.com'
PAGE = 1000  # Models asked for in one page of the list.
PAGES = 50  # Pages read at most, so a list that never ends cannot hold a request.

# Words in a listed model's name that say it makes images, though its methods are a chat model's (measured, WP-242).
# model-updates: gemini-kinds
IMAGE_WORDS = ('image', 'banana')
# Words in a listed model's name that say it is no chat model, though its methods are a chat model's: image models
# (listed apart, `is_imager`), speech, music, transcription, robotics, agents, research, answers, worlds, embeddings
# and decisions (measured, WP-242). A live model is told by `bidiGenerateContent`.
NOT_CHAT = IMAGE_WORDS + ('tts', 'lyria', 'transcribe', 'omni', 'robotics', 'computer-use', 'antigravity',
            'deep-research', 'aqa', 'genie', 'embedding', 'decision')

# The thinking levels each model takes, by the start of its name: the longest that matches wins, so a dated or
# `-preview` name of a family is found. Each level was sent to each model on 2026-12-13 (WP-242); one a model does
# not take is refused.
NEON = ('low', 'medium', 'high', 'xhigh')
CARBON = ('low', 'medium', 'high')
FLASH = ('minimal', 'low', 'medium', 'high')
# model-updates: gemini-levels
LEVELS = {'gemini-4-neon': NEON, 'gemini-4-hydrogen': NEON,
          'gemini-4-carbon': CARBON, 'gemini-3.8-flash': CARBON, 'gemini-3.7-flash': CARBON,
          'gemini-3.1-pro': CARBON,
          'gemini-3.6-flash': FLASH, 'gemini-3.5-flash': FLASH, 'gemini-3.1-flash-lite': FLASH,
          'gemini-3-flash': FLASH,
          'gemma-4': ('minimal', 'high')}
# Tureen's thinking settings, each as the level it sends: Off as the least, Max as the most. On and the model's
# default send none.
SENT = {False: 'minimal', 'low': 'low', 'medium': 'medium', 'high': 'high', 'max': 'xhigh'}
SETTINGS = (False, True, 'low', 'medium', 'high', 'max')

# Sampling options the API takes, by the name the application uses, each in `generation_config`.
OPTION_NAMES = {'temperature': 'temperature', 'top_p': 'top_p', 'seed': 'seed', 'stop': 'stop_sequences',
                'num_predict': 'max_output_tokens'}

# Why a reply ended, in the words a finish reason uses elsewhere; `failed` and `cancelled` are failures.
STOPPED = {'completed': 'stop', 'requires_action': 'tool_calls', 'incomplete': 'length'}
FAILED = ('failed', 'cancelled')

# A step of a reply the host wants back unread, whole, at its place in the reply.
THOUGHT = 'thought'
# The host's search as the request's tools name it (every chat model takes it, measured on 2026-12-17), its steps in a
# reply, and its count in the usage. Nothing of a search goes back (measured: every way is taken, and what it read is
# not counted): its steps are read for the log and the sources, and dropped.
# model-updates: gemini-search
SEARCH_TOOL = 'google_search'
SEARCH_CALL, SEARCH_RESULT = 'google_search_call', 'google_search_result'
# Where a search suggestion of Google's leads: an anchor of its block to any other address is not one. Google's terms
# want a grounded answer shown with them: they are kept with the reply and shown as links, never sent back.
SUGGESTED = 'https://www.google.com/search?'
# The longest block of search suggestions read; a longer one gives none, not parsed (Google's are a few thousand).
SUGGESTIONS_MOST = 200_000
# A signature the API takes in place of a thought's own (measured, WP-242): for a call of the turn still open that
# has no thought before it, which the API refuses.
SKIP = 'skip_thought_signature_validator'
# A call and its result written as text, for the model, where a request was refused for a thought it sent.
CALLED = 'I called the tool {name} with the arguments {arguments}.'
RETURNED = 'The tool {name} returned: {result}'
RETURNED_NOTHING = 'The tool {name} returned no text.'

# Whether an embedding model takes an image, by the start of its name as the levels are found: the list does not say.
# Any other model is not known.
# model-updates: gemini-embeddings
EMBEDS_IMAGES = {'gemini-embedding-2': True, 'gemini-embedding-001': False}
# The size of a vector where a collection asks for none (proposed): the models' own, 3,072, is 12 KiB a piece.
EMBEDDING_SIZE = 768
BATCH = 100  # Inputs in one `batchEmbedContents` at most (measured: 101 refused).
UNIT = 1e-4  # How far from 1 a vector's length may be and be left as it is.
# What the API says of an image sent to an embedding model that reads only text (measured on `gemini-embedding-001`).
EMPTY_TEXT = 'The text content is empty.'

# The sizes (`resolution`, sent as `image_size`) and backgrounds each image model takes, by the start of its name as
# the levels are found: the list gives none. A model with no sizes makes one size of its own; one not in the table is
# offered `UNKNOWN_IMAGE`, the least every model takes.
# model-updates: gemini-image-models
IMAGE_MODELS = {
    'gemini-3.1-flash-lite-image': (('1K',), ()),  # Measured on 2026-12-13 (WP-242): 512, 2K and 4K refused.
    'gemini-3.1-flash-image': (('512', '1K', '2K', '4K'), ()),  # Measured on 2026-12-13, with its -preview.
    'gemini-nano-banana-2.1': (('1K', '2K', '4K'), ()),  # Measured on 2026-12-13.
    'gemini-3-pro-image': (('1K', '2K', '4K'), ()),  # Measured on 2026-12-13, with its -preview.
    # Not asked: the rate limit counts it as gemini-3-pro-image, and its description is that model's (2026-12-13).
    'nano-banana-pro-preview': (('1K', '2K', '4K'), ()),
    # From the documentation, not asked (2026-12-13): the one model with a background.
    'gemini-nano-banana-3': (('512', '1K', '2K', '4K', '8K'), ('transparent', 'opaque')),
    'gemini-2.5-flash-image': ((), ()),  # Measured on 2026-12-13: it took any size and made its own.
}
UNKNOWN_IMAGE = (('1K',), ())
# The aspect ratios every image model takes (measured on 2026-12-13), and its output formats: WebP is refused.
RATIOS = ('1:1', '2:3', '3:2', '3:4', '4:3', '4:5', '5:4', '9:16', '16:9', '21:9', '1:8', '8:1', '1:4', '4:1')
IMAGE_FORMATS = ('png', 'jpeg')
# The most reference images one request takes, by the documentation: how many a model takes could not be measured.
IMAGE_REFERENCES = 14
# Tureen's image settings, each as the field of `response_format` it is sent as, in that order.
IMAGE_FIELDS = {'aspect_ratio': 'aspect_ratio', 'resolution': 'image_size', 'output_format': 'mime_type',
                'background': 'background'}
# How long an image request waits for its answer where its caller names no other: the largest sizes take 300 seconds
# or more by the documentation.
IMAGE_WAIT = 600

# A PDF sent with a message (`documents`), as a `document` part before the message's text, to every chat model the
# type lists (measured on all 18 served, the Gemma models too, WP-253's brief). What one page is counted as in the
# context's measure: 520 measured on every Gemini model (1,102 on the Gemma models, which are left at this figure).
# model-updates: gemini-documents
PAGE_TOKENS = 520
# The most pages one PDF may hold, and the most bytes, by the documentation (the bytes by its page's summary, not
# confirmed word for word, and taken as decimal megabytes).
DOCUMENT_PAGES = 1000
DOCUMENT_BYTES = 50 * 1000 * 1000

# The question types the Decisions API takes, by System One's names, which are its own (measured, WP-242): no box.
# model-updates: gemini-decisions
DECISION_TYPES = ('noul', 'choice', 'score')
# The most questions one decision takes, by the documentation: not measured.
DECISION_QUESTIONS = 1000

# An error's reasons and codes, as the API gives them (`explain`).
KEY_REASONS = ('API_KEY_INVALID',)
RATE_CODES = ('rate_limit_exceeded', 'quota_exceeded', 'too_many_requests')
# A safety block's codes by the documentation, the last four an image's.
SAFETY_CODES = ('safety', 'recitation', 'language', 'prohibited_content', 'spii', 'blocklist', 'content_blocked',
                'image_safety', 'image_prohibited_content', 'image_recitation', 'image_other')

# The fixed word as a carried value: kept with the refused parts (`base.mark_refused`) once a request that held it
# alone was refused and then taken without it, so the open turn is written as text at once from then on.
WORD = json.dumps({'type': THOUGHT, 'signature': SKIP})


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('Google Gemini')


def bare(name):
    """A listed model's name without `models/`."""
    return name.removeprefix('models/')


def by_name(found, name):
    """A table's value for a model, by the start of its name: the longest that matches, and only at a `-`; else None."""
    keys = [key for key in found if name == key or name.startswith(key + '-')]
    return found[max(keys, key=len)] if keys else None


def levels_of(name):
    """The thinking levels a model takes, by the table, or None where the table does not have it."""
    return by_name(LEVELS, name)


def images_of(name):
    """Whether an embedding model takes an image: True, False, or None where the table does not have it."""
    return by_name(EMBEDS_IMAGES, name)


def thinking_levels(name):
    """The thinking settings a model offers, in `base.THINKING`'s order but for the model's default: by the table;
    On alone for a model it does not have, as every chat model thinks."""
    levels = levels_of(name)
    if levels is None:
        return [True]
    return [setting for setting in SETTINGS if setting is True or SENT[setting] in levels]


def chat_methods(model):
    """Whether a listed model has a chat model's methods, and no live model's."""
    methods = model.get('supportedGenerationMethods')
    return isinstance(methods, list) and 'generateContent' in methods and 'bidiGenerateContent' not in methods


def is_chat(model):
    """Whether a listed model is one this type lists: a chat model by its methods, and not by its name another kind."""
    return chat_methods(model) and not any(word in bare(model['name']) for word in NOT_CHAT)


def is_imager(model):
    """Whether a listed model makes images: a chat model's methods, no embedding method, and a name with a word of an
    image model's and of no other kind's, so no model is both this and a chat or an embedding model."""
    name = bare(model['name'])
    return (chat_methods(model) and not is_embedder(model) and any(word in name for word in IMAGE_WORDS)
            and not any(word in name for word in NOT_CHAT if word not in IMAGE_WORDS))


def is_embedder(model):
    """Whether a listed model embeds, by its methods."""
    methods = model.get('supportedGenerationMethods')
    return isinstance(methods, list) and 'embedContent' in methods


def describe_embedding(model):
    """Details of a listed embedding model, in the shape the other hosted types give: `vision` where the table says
    it takes an image, and its limit, which the host cuts a longer input to without a word."""
    result: dict = {'capabilities': ['embedding', 'vision'] if images_of(bare(model['name'])) else ['embedding']}
    if type(model.get('inputTokenLimit')) is int and model['inputTokenLimit'] > 0:
        result['context_length'] = model['inputTokenLimit']
    return result


def embedding_part(item):
    """One input of an embedding request as a content's one part: a text, or an image with its type from its bytes."""
    if isinstance(item, dict):
        found = image_part(image_url(item['image']))
        return {'inline_data': {'mime_type': found['mime_type'], 'data': found['data']}}
    return {'text': item}


def image_settings(name):
    """The image settings a model takes, by the table, as specs `image_generation.parameters_from_schema` reads."""
    sizes, backgrounds = by_name(IMAGE_MODELS, name) or UNKNOWN_IMAGE
    settings: dict = {'aspect_ratio': {'type': 'enum', 'values': list(RATIOS)}}
    if sizes:
        settings['resolution'] = {'type': 'enum', 'values': list(sizes)}
    settings['output_format'] = {'type': 'enum', 'values': list(IMAGE_FORMATS)}
    if backgrounds:
        settings['background'] = {'type': 'enum', 'values': list(backgrounds)}
    settings['input_references'] = {'type': 'range', 'min': 0, 'max': IMAGE_REFERENCES}
    return settings


def describe_image(model):
    """Details of a listed image model, in the shape the other hosted types give."""
    return {'capabilities': imaging.capabilities(True), 'image_parameters': image_settings(bare(model['name']))}


def image_body(model, prompt, options, references=None):
    """An image request: the references, each with its type from its bytes, then the prompt, as one user's input, and
    the settings chosen as `response_format`. A setting the model does not take is refused before sending."""
    offered = tuple(name for name in image_settings(model) if name != 'input_references')
    options = imaging.chosen(options, offered)
    content = [image_part(image_url(image)) for image in references or ()] + [{'type': 'text', 'text': prompt}]
    form: dict = {'type': 'image'}
    for name, field in IMAGE_FIELDS.items():
        if name in options:
            form[field] = f'image/{options[name]}' if name == 'output_format' else copy.deepcopy(options[name])
    return {'model': model, 'store': False, 'input': [{'type': 'user_input', 'content': content}],
            'response_format': form}


def image_answer(raw):
    """An image request's reply in the chat shape `image_generation.parse_result` reads: each image of its output as a
    data URL of the data and type as they came, the text beside them as the reply's text, its model, and its usage,
    the thoughts counted as output as a chat counts them. Nothing else is kept: no step is carried."""
    images, words = [], []
    for step in raw.get('steps') if isinstance(raw.get('steps'), list) else []:
        content = table(step).get('content') if table(step).get('type') == 'model_output' else None
        for part in content if isinstance(content, list) else []:
            part = table(part)
            if part.get('type') == 'image' and isinstance(part.get('data'), str) and part['data']:
                kind = part.get('mime_type') if isinstance(part.get('mime_type'), str) else ''
                images.append({'image_url': {'url': f'data:{kind};base64,{part["data"]}'}})
            elif part.get('type') == 'text' and isinstance(part.get('text'), str):
                words.append(part['text'])
    answer: dict = {'choices': [{'message': {'content': ''.join(words), 'images': images}}]}
    if isinstance(raw.get('model'), str) and raw['model']:
        answer['model'] = raw['model']
    found = counts(table(raw.get('usage')), 0)
    usage = {name: found[key] for key, name in (('prompt_eval_count', 'input_tokens'), ('eval_count', 'output_tokens'))
             if key in found}
    if usage:
        answer['usage'] = usage
    return answer


def is_decider(model):
    """Whether a listed model decides, by its methods."""
    methods = model.get('supportedGenerationMethods')
    return isinstance(methods, list) and 'createDecision' in methods


def describe_decision(model):
    """Details of a listed decision model, in the shape the other hosted types give: it takes an image (measured,
    WP-242), and its limit as the list gives it."""
    result: dict = {'capabilities': systemone.capabilities(True)}
    if type(model.get('inputTokenLimit')) is int and model['inputTokenLimit'] > 0:
        result['context_length'] = model['inputTokenLimit']
    return result


def as_text(value):
    """Text for a field that takes only text: a description given as JSON is sent as JSON text."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def decision_question(name, question):
    """One question of Tureen's canonical form as the Decisions API takes it: its type and instructions, a choice's
    options each with its description (empty where it has none) and a score's levels in order. A noul's meanings of
    true and false go into its instructions, as for OpenAI's: no place for them was measured. A question without
    instructions asks what its name says. A type the API has no name for is refused before sending."""
    kind = question.get('type')
    if kind not in DECISION_TYPES:
        raise ProviderError(_('This server does not accept: {0}.').format(f'{kind} questions'))
    instructions, criteria = question.get('instructions'), question.get('criteria')
    prompt = name if instructions is None else as_text(instructions)
    made: dict = {'type': kind}
    if kind == 'noul':
        if isinstance(criteria, dict):
            meaning = '\n'.join(f'{key}: {as_text(value)}' for key, value in criteria.items() if value is not None)
            prompt = '\n\n'.join(part for part in (prompt, meaning) if part)
    elif kind == 'choice' and isinstance(criteria, dict):
        made['criteria'] = {option: '' if meaning is None else as_text(meaning) for option, meaning in criteria.items()}
    elif kind == 'score' and isinstance(criteria, list):
        made['criteria'] = [as_text(level) for level in criteria]
    made['instructions'] = prompt
    return {key: made[key] for key in ('type', 'instructions', 'criteria') if key in made}


def decision_body(model, state, questions, images=None):
    """A decision: the state as text (JSON as its text), then each image with its type from its bytes, as the input;
    the questions by name. No `store`: the API refuses it, and keeps nothing (measured, WP-242)."""
    content = [] if state in (None, '') else [{'type': 'text', 'text': as_text(state)}]
    content += [image_part(image_url(image)) for image in images or ()]
    return {'model': model, 'input': content,
            'questions': {name: decision_question(name, question) for name, question in questions.items()}}


def decision_answer(raw):
    """A decision's reply in System One's shape, the one `decision.parse_result` reads: its answers by question name as
    they came, which are already that shape, and the usage with its totals as `input_tokens` and `output_tokens`. An
    answer missing or of the wrong kind is left for the reading to name."""
    answers = raw.get('answers') if isinstance(raw, dict) else None
    if not isinstance(answers, dict):
        raise ProviderError(_('The response has no answers.'))
    result = {key: copy.deepcopy(value) for key, value in raw.items() if key != 'usage'}
    usage = raw.get('usage')
    if isinstance(usage, dict):
        made = {key: copy.deepcopy(value) for key, value in usage.items()
                if key not in ('total_input_tokens', 'total_output_tokens')}
        for key, name in (('total_input_tokens', 'input_tokens'), ('total_output_tokens', 'output_tokens')):
            if type(usage.get(key)) is int:
                made[name] = usage[key]
        result['usage'] = made
    return result


def unit(vector):
    """A vector of length 1: as it is where it is one already, else divided by its length."""
    length = math.sqrt(math.fsum(number * number for number in vector))
    return vector if abs(length - 1) <= UNIT else [number / length for number in vector]


# model-updates: gemini-capabilities
def describe(model):
    """Details of a listed model, in the shape the other hosted types give: what it takes, one by one (`supports`),
    images said only for a Gemini model and silent for any other; the thinking levels, as every chat model thinks;
    the limits the list gives."""
    name = bare(model['name'])
    said: dict = {'tools': True, 'structured_output': True, 'thinking': True, WEB_SEARCH: True, 'documents': True}
    if name.startswith('gemini-'):
        said['vision'] = True
    result: dict = {'supports': said, 'thinking_levels': thinking_levels(name)}
    for field, key in (('inputTokenLimit', 'context_length'), ('outputTokenLimit', 'max_completion_tokens')):
        if type(model.get(field)) is int and model[field] > 0:
            result[key] = model[field]
    return result


def tag(model):
    name = bare(model['name'])
    return {'name': name, 'digest': fingerprint(name, model.get('version'))}


def thinking_level(thinking, name):
    """The `thinking_level` a thinking setting sends to a model, None for none; refused where the model offers no
    such setting."""
    if thinking is not None and (type(thinking) not in (bool, str) or thinking not in SETTINGS):
        raise ProviderError(_('Invalid thinking setting'))
    if thinking is None:
        return None
    if thinking not in thinking_levels(name):
        raise ProviderError(_('Invalid thinking setting'))
    return None if thinking is True else SENT[thinking]


def generation_config(options, thinking, name):
    """`generation_config` for a request: the sampling options, the cap where it is a positive number (it holds the
    thoughts and the answer), the thinking level, and the thoughts' summaries, which every chat model takes."""
    options = options or {}
    config: dict = {}
    for option in ('temperature', 'top_p', 'seed'):
        if option in options:
            config[option] = copy.deepcopy(options[option])
    stop = options.get('stop')
    if stop:
        config['stop_sequences'] = [stop] if isinstance(stop, str) else copy.deepcopy(stop)
    asked = options.get('num_predict')
    if type(asked) is int and asked > 0:
        config['max_output_tokens'] = asked
    elif isinstance(asked, float) and asked >= 1:
        config['max_output_tokens'] = int(asked)
    level = thinking_level(thinking, name)
    if level is not None:
        config['thinking_level'] = level
    config['thinking_summaries'] = 'auto'
    return config


def image_part(url):
    """An image as a part of a step's content, from the data URL `wire_messages` makes of it."""
    head, _comma, data = url.partition(',')
    media = head.removeprefix('data:').split(';', 1)[0] or 'image/png'
    return {'type': 'image', 'data': data, 'mime_type': media}


def document_part(document):
    """A PDF of a message (`documents`: its base64 and its pages) as a part of a step's content."""
    return {'type': 'document', 'data': document['data'], 'mime_type': PDF}


def check_documents(messages):
    """Raise ProviderError, in words, where a PDF of a request passes a limit (`DOCUMENT_PAGES`, `DOCUMENT_BYTES`)."""
    for message in messages:
        for document in message.get('documents') or ():
            pages = document.get('pages') or 1
            if pages > DOCUMENT_PAGES:
                raise ProviderError(_('A PDF of this chat has {0} pages; this model reads at most {1} pages of one '
                                      'PDF.').format(pages, DOCUMENT_PAGES))
            if len(document['data']) * 3 // 4 > DOCUMENT_BYTES:
                raise ProviderError(_('A PDF of this chat holds more than {0} MB, the most this model reads of one '
                                      'PDF.').format(DOCUMENT_BYTES // 1000000))


def parts(content):
    """A message's content as `wire_messages` gives it, as the parts of a step's content; text of nothing left out."""
    if isinstance(content, list):
        return [{'type': 'text', 'text': part['text']} if part.get('type') == 'text'
                else image_part(part['image_url']['url']) for part in content
                if part.get('type') != 'text' or part.get('text')]
    if not isinstance(content, str):
        content = json.dumps(content)
    return [{'type': 'text', 'text': content}] if content else []


def said(content):
    """The text of a reply's content as `wire_messages` gives it."""
    if isinstance(content, list):
        return ''.join(part.get('text') or '' for part in content if part.get('type') == 'text')
    return text(content)


def clean_summary(summary):
    """A thought's summary with no text of nothing, which the API refuses; None where nothing is left."""
    if not isinstance(summary, list):
        return None
    kept = [copy.deepcopy(item) for item in summary
            if not (table(item).get('type') == 'text' and not table(item).get('text'))]
    return kept or None


def thought_step(step):
    """A carried thought as it is sent back: None where it is no thought, or has no signature, which the API does not
    count as one; its summary with no text of nothing."""
    if not isinstance(step, dict) or step.get('type') != THOUGHT:
        return None
    if not isinstance(step.get('signature'), str) or not step['signature']:
        return None
    made = {key: value for key, value in step.items() if key != 'summary'}
    summary = clean_summary(step.get('summary'))
    if summary:
        made['summary'] = summary
    return made


def carried_steps(message):
    """The thoughts a reply carried, as they came, by their place: (those before its text, {a call's place: those
    before that call}). A part refused before, one that is no thought, or one with no signature is left out."""
    first: list = []
    by_call: dict = {}
    for part in message.get('carried') or ():
        try:
            if refused_before(part['value']):
                continue
            step = thought_step(json.loads(part['value']))
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
            continue
        if step is None:
            continue
        place = part.get('call')
        (by_call.setdefault(place, []) if type(place) is int else first).append(step)
    return first, by_call


def turns(messages, images=None):
    """(the system instruction, the history as turns) of a history in Ollama's shape: each a user's content
    (`user`), or a reply: what it carried before its text (`thoughts`), its text, and its calls, each with what it
    carried before it, its step and its result's, or None where the history has none. A result no call asked for is
    not sent, as no host takes it alone; a user's message with nothing left in it is left out. An id a reply's calls
    repeat, which the API refuses, is made unique in the reply (`unique_ids`), each result of it going to its calls in
    order."""
    system = [message.get('content') for message in messages if message.get('role') == 'system']
    rest = [message for message in messages if message.get('role') != 'system']
    wire = wire_messages(rest, images)  # Ids for calls without one, and each result matched to its call.
    made: list = []
    for index, (given, item) in enumerate(zip(rest, wire)):
        role = item['role']
        if role == 'tool':
            continue  # Sent right after its reply's calls.
        if role != 'assistant':
            content = [document_part(document) for document in given.get('documents') or ()] + parts(item['content'])
            if content:
                made.append({'user': content})
            continue
        first, by_call = carried_steps(given)
        found: dict = {}  # The results after the reply, by their call's id, in order.
        for later in range(index + 1, len(wire)):
            if wire[later]['role'] == 'assistant':
                break
            if wire[later]['role'] == 'tool':
                found.setdefault(wire[later].get('tool_call_id'), []).append(wire[later])
        given_calls = item.get('tool_calls') or []
        calls = []
        for place, (call, id) in enumerate(zip(given_calls, unique_ids([call['id'] for call in given_calls]))):
            try:
                arguments = json.loads(call['function']['arguments'])
            except (TypeError, ValueError, RecursionError):
                arguments = None
            name = call['function']['name']
            step = {'type': 'function_call', 'id': id, 'name': name,
                    'arguments': arguments if isinstance(arguments, dict) else {}}
            waiting = found.get(call['id'])
            result = waiting.pop(0) if waiting else None
            if result is not None:
                content = result['content']
                result = {'type': 'function_result', 'name': name, 'call_id': id,
                          'result': content if isinstance(content, str) else parts(content)}
            calls.append({'thoughts': by_call.get(place, []), 'step': step, 'result': result})
        made.append({'thoughts': first, 'text': said(item['content']), 'calls': calls})
    return '\n\n'.join(part for part in system if isinstance(part, str) and part), made


def unique_ids(ids):
    """A reply's call ids, each sent as it is but one the reply already used, which is given a suffix that makes it
    unique in the reply."""
    used = set()
    made = []
    for id in ids:
        unique, number = id, 2
        while unique in used or (unique != id and unique in ids):
            unique, number = f'{id}_{number}', number + 1
        used.add(unique)
        made.append(unique)
    return made


def output(words):
    return {'type': 'model_output', 'content': [{'type': 'text', 'text': words}]}


def written_result(result):
    """A call's result written as text for the model, with the images it holds."""
    found = result['result']
    images = [] if isinstance(found, str) else [part for part in found if part.get('type') == 'image']
    words = found if isinstance(found, str) else '\n\n'.join(part['text'] for part in found
                                                             if part.get('type') == 'text')
    line = (RETURNED.format(name=result['name'], result=words) if words
            else RETURNED_NOTHING.format(name=result['name']))
    return [{'type': 'text', 'text': line}] + images


def steps_of(made, written=False):
    """The `input` of a request: the turns as steps, in order, each reply's results right after its calls. The open
    turn is every reply after the last user's message: a call there needs a thought before it, so a reply of it that
    calls and has none before its first call is given one with the fixed word (`SKIP`). Where `written`, no thought
    is sent, and each call and result of the open turn is written as text: the calls in the reply's text, the results
    as a user's message after it."""
    last = max((place for place, turn in enumerate(made) if 'user' in turn), default=-1)
    steps: list = []
    for place, turn in enumerate(made):
        if 'user' in turn:
            steps.append({'type': 'user_input', 'content': turn['user']})
            continue
        if written and place > last:
            lines = [turn['text']] if turn['text'] else []
            lines += [CALLED.format(name=call['step']['name'], arguments=json.dumps(call['step']['arguments'],
                                                                                    ensure_ascii=False))
                      for call in turn['calls']]
            if lines:
                steps.append(output('\n\n'.join(lines)))
            results = [part for call in turn['calls'] if call['result'] is not None
                       for part in written_result(call['result'])]
            if results:
                steps.append({'type': 'user_input', 'content': results})
            continue
        own = [] if written else copy.deepcopy(turn['thoughts'])
        if turn['text']:
            own.append(output(turn['text']))
        for call in turn['calls']:
            own += [] if written else copy.deepcopy(call['thoughts'])
            own.append(call['step'])
        if place > last and turn['calls']:
            at = next(index for index, step in enumerate(own) if step['type'] == 'function_call')
            if not any(step['type'] == THOUGHT for step in own[:at]):
                own.insert(at, {'type': THOUGHT, 'signature': SKIP})
        steps += own
        steps += [call['result'] for call in turn['calls'] if call['result'] is not None]
    return steps


def tool_definitions(tools):
    """Tureen's tools as the API takes them, whole: where it refuses one, its words name the field. The host's search,
    where the tools hold it (`base.host_search`), goes first, by one rule in every request; it takes no limit."""
    result: list = [{'type': SEARCH_TOOL}] if host_search(tools) is not None else []
    for tool in function_tools(tools):
        function = table(table(tool).get('function'))
        if table(tool).get('type') != 'function' or not function:
            raise ProviderError(_('This server does not accept: {0}.').format(table(tool).get('type')))
        made: dict = {'type': 'function', 'name': function.get('name')}
        if function.get('description'):
            made['description'] = function['description']
        made['parameters'] = copy.deepcopy(function.get('parameters') or {'type': 'object', 'properties': {}})
        result.append(made)
    return result


def interaction_body(model, messages, options=None, thinking=None, logprobs=False, top_logprobs=None, images=None,
                     format=None, keep_alive=None, tools=None, *, written=False):
    """A streamed Interactions API request for `model`, with nothing stored and the whole history as steps. Where
    `written`, or where the fixed word would be sent once it was refused (`word_refused`), a request with no thought
    and the open turn's calls and results as text."""
    refused = sorted(set(options or {}) - set(OPTION_NAMES)) + (['keep_alive'] if keep_alive is not None else [])
    refused += ['logprobs'] if logprobs or top_logprobs is not None else []
    if refused:
        raise ProviderError(_('This server does not accept: {0}.').format(', '.join(refused)))
    check_documents(messages)
    config = generation_config(options, thinking, model)
    system, made = turns(messages, images)
    data: dict = {'model': model, 'store': False, 'stream': True}
    if system:
        data['system_instruction'] = system
    data['input'] = steps_of(made, written)
    if not written and holds_word(data) and word_refused():
        data['input'] = steps_of(made, True)
    if tools:
        data['tools'] = tool_definitions(tools)
    if config:
        data['generation_config'] = config
    if format is not None:
        if format == 'json':
            data['response_format'] = {'type': 'text', 'mime_type': 'application/json'}
        elif isinstance(format, dict):
            data['response_format'] = {'type': 'text', 'mime_type': 'application/json',
                                       'schema': copy.deepcopy(format)}
        else:
            raise ProviderError(_('Invalid output format'))
    return data


def holds_thought(data):
    """Whether a request sends a thought: one a reply carried, or the fixed word."""
    return any(step.get('type') == THOUGHT for step in data['input'])


def holds_word(data):
    """Whether a request sends the fixed word."""
    return any(step.get('type') == THOUGHT and step.get('signature') == SKIP for step in data['input'])


def holds_only_word(data):
    """Whether every thought a request sends is the fixed word."""
    return holds_word(data) and all(step.get('signature') == SKIP for step in data['input']
                                    if step.get('type') == THOUGHT)


def word_refused():
    """Whether a request that held the fixed word alone was refused and then taken without it."""
    return refused_before(WORD)


def key_refused(exc):
    """Whether an error is the key's, which no second sending mends."""
    return exc.status in (401, 403) or str(exc) == key_words()


def key_words():
    """The words of a key the API does not take."""
    return _('The server rejected the API key, or requires one. Edit this host to check its API key.')


def explain(status, detail):
    """An error of the API in Tureen's words, by its reason, its code or its status; else the API's own words. Read
    from either shape, `{"error": {"message", "code"}}` and the older endpoints' `{"error": {"code": 400, "message",
    "status"}}`, which the wrong key's list holds."""
    found = table(detail)
    code = found.get('code') if isinstance(found.get('code'), str) else None
    details = found.get('details')
    reasons = {table(item).get('reason') for item in details} if isinstance(details, list) else set()
    if reasons & set(KEY_REASONS) or status in (401, 403):
        return key_words()
    if code in SAFETY_CODES:
        return _('The host blocked this request or its reply ({0}).').format(code)
    if code in RATE_CODES or status == 429:
        return _('The server reported a usage or rate limit. Try again later.')
    if status in (500, 503):
        return _('The host is busy or could not answer. Try again later.')
    message = found.get('message') if isinstance(detail, dict) else detail
    if code == 'not_found' or status == 404:
        if not isinstance(message, str) or not message:
            return None  # The status's own words, as the other types give them.
        return _('The host has no such model, or this key may not use it: {0}').format(message)
    return error_text(detail)


def explain_embedding(status, detail):
    """An embedding request's error as `explain` gives it, but for an image sent to a model that reads only text,
    which the API refuses as text that is empty: an embedding request's texts never are."""
    if status == 400 and table(detail).get('message') == EMPTY_TEXT:
        return _('This model does not accept images.')
    return explain(status, detail)


def decode_event(line):
    """One line of the event stream: an event object, or None for event names, comments and its end. An `error`
    event is the request's failure, in the words its code has as an HTTP error."""
    line = line.strip()
    if not line.startswith(b'data:'):
        return None
    payload = line[5:].strip()
    if payload == b'[DONE]':
        return None
    try:
        event = json.loads(payload)
    except (ValueError, UnicodeError):
        event = None
    if not isinstance(event, dict):
        raise ProviderError(_('Invalid JSON received from the server'))
    if event.get('event_type') in ('error', None) and event.get('error'):
        error = event['error']
        raise ProviderError(explain(None, error) or _('The response failed.'), kind=ANSWER, code=error_code(error))
    return event


def counts(usage, resent):
    """The last chunk's figures: the prompt (what was cached is within it), what was read from a cache, the output
    with its thoughts (the API's output count leaves them out, and they are charged as output), the thoughts alone
    (`eval_reasoning_count`), the searches the host made (`web_search_count`, where there were any), and whether the
    request was sent again without what it carried (`reasoning_resent_count`)."""
    found: dict = {}
    for key, name in (('prompt_eval_count', 'total_input_tokens'), ('prompt_eval_cached_count', 'total_cached_tokens'),
                      ('eval_reasoning_count', 'total_thought_tokens')):
        if type(usage.get(name)) is int:
            found[key] = usage[name]
    made, thought = usage.get('total_output_tokens'), usage.get('total_thought_tokens')
    if type(made) is int:
        found['eval_count'] = made + (thought if type(thought) is int else 0)
    searched = sum(item['count'] for item in map(table, usage.get('grounding_tool_count') or ())
                   if item.get('type') == SEARCH_TOOL and type(item.get('count')) is int)
    if searched > 0:
        found['web_search_count'] = searched
    if resent:
        found['reasoning_resent_count'] = resent
    return found


@dataclass(frozen=True)
class GeminiProvider(Provider):
    kind = 'gemini'
    label = default_name = name_example = 'Google Gemini'
    url_example = ''  # The address is fixed.
    key_url = 'https://aistudio.google.com/apikey'
    fixed_url = URL
    requires_key = True
    is_paid = True
    key_optional = False
    # Temperature, Top P, the seed, stop words and the cap are taken; Top K, Min P and log probabilities are not.
    capabilities = Capabilities(embeddings=True, thinking_levels=True, structured_output=True, tools=True,
                                thinking_text=True, image_embeddings=True, image_generation=True,
                                image_references=True, carries_reasoning=True, carries_past_summary=True,
                                decisions=True, decision_images=True, decision_question_limit=DECISION_QUESTIONS,
                                web_search=True, documents=True, page_tokens=PAGE_TOKENS)

    @classmethod
    def check_url(cls, url):
        if url != cls.fixed_url:
            raise ValueError(_('Google Gemini requires {0}.').format(cls.fixed_url))

    def _address(self, endpoint):
        if self.url != self.fixed_url:
            raise ProviderError(_('Google Gemini requires {0}.').format(self.fixed_url))
        return validate_url(self.url) + '/v1beta' + endpoint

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
        message.get_request_headers().replace('x-goog-api-key', key)
        return key

    def _hooks(self):
        return dict(prepare=self._prepare, explain=explain)

    def _listed(self, timeout, cancellable):
        """Every model of the list, page after page."""
        models: list = []
        token = None
        for _page in range(PAGES):
            query = f'/models?pageSize={PAGE}' + (f'&pageToken={quote(token, safe="")}' if token else '')
            result = self.transport.request(lambda: self._address(query), None, 'GET', timeout, cancellable,
                                            **self._hooks())
            page = result.get('models', [])  # An empty list is left out of the answer.
            if not isinstance(page, list):
                raise ProviderError(_('The server did not return a model list.'))
            models += [model for model in page
                       if isinstance(model, dict) and isinstance(model.get('name'), str) and bare(model['name'])]
            following = result.get('nextPageToken')
            if not isinstance(following, str) or not following or following == token:
                break
            token = following
        return models

    def _model(self, name, timeout, cancellable):
        """The list's entry for one model."""
        found = self.transport.request(lambda: self._address('/models/' + quote(name, safe='')), None, 'GET',
                                       timeout, cancellable, **self._hooks())
        if not isinstance(found.get('name'), str):
            raise ProviderError(_('Selected model is no longer available.'))
        return found

    def model_capabilities(self, details):
        # Only where the details are this type's own: never more than the type's record.
        if not isinstance(details, dict) or not isinstance(details.get('supports'), dict):
            return self.capabilities
        thinking = supports(details, 'thinking') is True and bool(details.get('thinking_levels'))
        caps = self.capabilities
        return replace(caps, thinking_levels=caps.thinking_levels and thinking,
                       thinking_text=caps.thinking_text and thinking,
                       web_search=caps.web_search and supports(details, WEB_SEARCH) is True,
                       documents=caps.documents and supports(details, 'documents') is True)

    def probe(self, cancellable=None):
        return _('Connected\nAvailable models: {0}').format(len(self.list_models(cancellable=cancellable)))

    def list_models(self, timeout=10, cancellable=None):
        return [tag(model) for model in self._listed(timeout, cancellable) if is_chat(model)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **describe_embedding(model)) for model in self._listed(timeout, cancellable)
                if is_embedder(model)]

    def model_tag(self, name, timeout=10, cancellable=None):
        listed = self._listed(timeout, cancellable)
        return named([tag(model) for model in listed if is_chat(model) or is_embedder(model)], name)

    def embeds_images(self, name, timeout=10, cancellable=None):
        # By the table: the list does not say which model takes an image.
        return images_of(name)

    def list_image_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **describe_image(model)) for model in self._listed(timeout, cancellable)
                if is_imager(model)]

    def list_decision_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **describe_decision(model)) for model in self._listed(timeout, cancellable)
                if is_decider(model)]

    def decide(self, model, state, questions, images=None, keep_alive=None, timeout=120, cancellable=None):
        """Ask a decision model the named `questions` about `state` (`decision_body`), not streamed and with nothing
        stored; returns the answer in System One's shape (`decision_answer`)."""
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        data = decision_body(model, state, questions, images)
        raw = self.transport.request(lambda: self._address('/decisions'), data, 'POST', timeout, cancellable,
                                     **self._hooks())
        return decision_answer(raw)

    def show_model(self, name, timeout=10, cancellable=None):
        model = self._model(name, timeout, cancellable)
        if is_embedder(model):
            return describe_embedding(model)
        if is_decider(model):
            return describe_decision(model)
        return describe_image(model) if is_imager(model) else describe(model)

    def generate_image(self, model, prompt, options, references=None, timeout=IMAGE_WAIT, cancellable=None):
        """Ask an image model for one image of `prompt` (`image_body`), not streamed and with nothing stored; returns
        the reply as `image_answer` gives it, for `image_generation.parse_result`. It waits `IMAGE_WAIT` where the
        caller names no other wait."""
        data = image_body(model, prompt, options, references)
        raw = self.transport.request(lambda: self._address('/interactions'), data, 'POST', timeout, cancellable,
                                     **self._hooks())
        return image_answer(raw)

    def embed(self, model, input, dimensions=None, keep_alive=None, timeout=300, cancellable=None):
        """Return validated embeddings under `embeddings`, in the order of the inputs, each of length 1, with the
        tokens counted (`prompt_eval_count`) where the host says.

        At most `BATCH` inputs go in one request, so a longer list is sent as several in order. The size is what was
        asked, else `EMBEDDING_SIZE`. No task is sent: the format's words before the text say it. The host cuts an
        input longer than the model's limit short without a word; the caller checks the length first.
        """
        items = embedding_inputs(input, dimensions)
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        if images_of(model) is False and any(isinstance(item, dict) for item in items):
            raise ProviderError(_('This model does not accept images.'))
        size = EMBEDDING_SIZE if dimensions is None else dimensions
        endpoint = '/models/' + quote(model, safe='') + ':batchEmbedContents'
        vectors: list = []
        used = None
        for start in range(0, len(items), BATCH):
            batch = items[start:start + BATCH]
            data = {'requests': [{'model': 'models/' + model, 'content': {'parts': [embedding_part(item)]},
                                  'outputDimensionality': size} for item in batch]}
            result = self.transport.request(lambda: self._address(endpoint), data, 'POST', timeout, cancellable,
                                            **dict(self._hooks(), explain=explain_embedding))
            rows = result.get('embeddings')
            found = [table(row).get('values') for row in rows] if isinstance(rows, list) else []
            check_vectors(found, len(batch), size)  # No list is a list too short: a batch is never empty.
            vectors += [unit(vector) for vector in found]
            count = table(result.get('usageMetadata')).get('promptTokenCount')
            if type(count) is int:
                used = (used or 0) + count
        return {'embeddings': vectors} if used is None else {'embeddings': vectors, 'prompt_eval_count': used}

    def request_body(self, model, messages, *settings, written=False, **named):
        return interaction_body(model, messages, *settings, written=written, **named)

    def _stream(self, data, timeout, cancellable):
        """(the event lines of a request, its first event): an HTTP error is raised before anything streamed."""
        lines = self.transport.stream_lines(lambda: self._address('/interactions'), lambda: data, timeout,
                                            cancellable, decode=decode_event, **self._hooks())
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
             keep_alive=None, tools=None):
        settings = (options, thinking, logprobs, top_logprobs, images, format, keep_alive, tools)
        data = self.request_body(model, messages, *settings)
        resent = 0
        try:
            lines, first = self._stream(data, timeout, cancellable)
        except RequestCancelled:
            raise
        except ProviderError as exc:
            # A thought works only in the account that made it, a host's key may change in place, and the fixed
            # word may one day be refused: a request refused for a thought it sent is sent once more in a shape that
            # always holds, with no thought and the open turn's calls and results as text. A wrong key is no such
            # refusal, though it comes as 400 too.
            if (exc.kind != STATUS or exc.status != 400 or not holds_thought(data) or too_long(exc, self.kind)
                    or key_refused(exc)):
                raise
            word_alone = holds_only_word(data)
            data = self.request_body(model, messages, *settings, written=True)
            resent = 1
            lines, first = self._stream(data, timeout, cancellable)
            keep_refused(messages)  # Taken without them: from now on they are not sent, and nothing is sent twice.
            if word_alone:
                mark_refused(WORD)  # The word itself: from now on the open turn is written as text at once.
        yield from self._read(lines, first, resent)

    def _read(self, lines, first, resent):
        """Tureen's chunks from the events of a reply: text, the thoughts' summaries, calls whole at the end of
        their steps, and a last chunk with the status, the figures, the calls, what the reply carried, the searches the
        host made and the sources its text cites. A search's steps are not carried."""
        steps: dict = {}  # The reply's steps by their index, as they are made.
        calls: dict = {}  # The calls by their place among the reply's calls: id, name and arguments.
        carried: list = []  # What the reply carried, each with its call's place where it came before one.
        waiting: list = []  # Thoughts since the last call, or the first text.
        wrote = False  # Whether the reply's text began.
        interaction: dict = {}
        status = None
        thought = ''
        searches: list = []  # Each search: its queries and whether it failed.
        cited: list = []  # (address, title) of each citation, in order.
        suggested: list = []  # Google's search suggestions, (address, words), in order.
        try:
            for event in _chain(first, lines):
                if event is None:
                    continue
                kind = event.get('event_type')
                chunk: dict = {'message': {'content': '', 'thinking': ''}}
                if kind == 'step.start':
                    given = table(event.get('step'))
                    step = given.get('type')
                    if step == THOUGHT:
                        summary = given.get('summary')
                        steps[event.get('index')] = {'type': THOUGHT, 'signature': text(given.get('signature')),
                                                     'summary': copy.deepcopy(summary) if isinstance(summary, list)
                                                     else []}
                        if thought and not thought.endswith('\n\n'):
                            chunk['message']['thinking'] = '\n\n'  # Each thought is a paragraph of its own.
                    elif step == 'function_call':
                        place = len(calls)
                        calls[place] = {'id': text(given.get('id')), 'name': text(given.get('name')),
                                        'arguments': '', 'given': given.get('arguments')}
                        steps[event.get('index')] = {'type': step, 'place': place}
                        carried += [dict(part, call=place) for part in waiting]
                        waiting = []
                    elif step == SEARCH_CALL:
                        search = {'queries': given.get('arguments'), 'failed': False}
                        searches.append(search)
                        steps[event.get('index')] = {'type': step, 'search': search}
                    elif step == SEARCH_RESULT:
                        steps[event.get('index')] = {'type': step, 'search': searches[-1] if searches else {}}
                        if given.get('is_error') is True and searches:
                            searches[-1]['failed'] = True
                        suggested += suggested_in(given)
                    elif step == 'model_output':
                        steps[event.get('index')] = {'type': step}
                        if not wrote:
                            carried += waiting  # Before the reply's text: sent before it.
                            waiting = []
                            wrote = True
                elif kind == 'step.delta':
                    found = table(steps.get(event.get('index')))
                    delta = table(event.get('delta'))
                    step = delta.get('type')
                    if step == 'text' and found.get('type') == 'model_output':
                        chunk['message']['content'] = text(delta.get('text'))
                    elif step == 'thought_summary' and found.get('type') == THOUGHT:
                        content = table(delta.get('content'))
                        summary = found['summary']
                        if (content.get('type') == 'text' and summary and table(summary[-1]).get('type') == 'text'
                                and isinstance(summary[-1].get('text'), str)):
                            summary[-1]['text'] += text(content.get('text'))  # One text, as a whole reply gives it.
                        elif content:
                            summary.append(copy.deepcopy(content))
                        chunk['message']['thinking'] = text(content.get('text'))
                    elif step == 'thought_signature' and found.get('type') == THOUGHT:
                        found['signature'] += text(delta.get('signature'))
                    elif step == 'arguments_delta' and found.get('type') == 'function_call':
                        calls[found['place']]['arguments'] += text(delta.get('arguments'))
                    elif step == SEARCH_CALL and found.get('type') == SEARCH_CALL and delta.get('arguments'):
                        found['search']['queries'] = delta['arguments']
                    elif step == SEARCH_RESULT and found.get('type') == SEARCH_RESULT:
                        if delta.get('is_error') is True:
                            found['search']['failed'] = True
                        suggested += suggested_in(delta)
                    elif step == 'text_annotation_delta' and found.get('type') == 'model_output':
                        cited += [(text(item.get('url')), text(item.get('title')))
                                  for item in map(table, delta.get('annotations') or ())
                                  if item.get('type') == 'url_citation' and text(item.get('url'))]
                elif kind == 'step.stop':
                    found = table(steps.get(event.get('index')))
                    # A thought with no signature, a reply cut as it thought, is not carried: nothing takes it back.
                    if found.get('type') == THOUGHT and found['signature']:
                        made = {'type': THOUGHT, 'signature': found['signature']}
                        summary = clean_summary(found['summary'])  # A text of nothing is refused when sent back.
                        if summary:
                            made['summary'] = summary
                        waiting.append({'value': json.dumps(made, ensure_ascii=False), 'type': THOUGHT})
                elif kind == 'interaction.status_update':
                    if event.get('status') in FAILED:
                        status = event['status']
                elif kind == 'interaction.completed':
                    interaction = table(event.get('interaction'))
                    status = interaction.get('status') if isinstance(interaction.get('status'), str) else status
                    break
                thought += chunk['message']['thinking']
                if chunk['message']['content'] or chunk['message']['thinking']:
                    yield chunk
        finally:
            lines.close()
        if status in FAILED:
            raise ProviderError(explain(None, interaction.get('error')) or _('The response failed.'), kind=ANSWER)
        last: dict = {'message': {'content': '', 'thinking': ''}}
        if calls:
            for call in calls.values():
                if not call['arguments'] and isinstance(call['given'], dict) and call['given']:
                    call['arguments'] = json.dumps(call['given'])
            last['message']['tool_calls'] = whole_calls(calls)
        if status is None:
            # Ended early: hand over what arrived and let the caller report the missing end.
            if calls:
                yield last
            return
        if not wrote:
            carried += waiting  # A reply with no text: its thoughts last are sent first.
        # A thought after the text began and before no call is not carried: it has no place the API takes back.
        if carried:
            last['message']['carried'] = carried
        sources = sources_of(cited)
        if searches:
            last['message']['searches'] = searches_of(searches, sources)
        if sources:
            last['message']['sources'] = sources
        kept: dict = {}
        for url, words in suggested:
            kept.setdefault(url, words)
        if kept:
            last['message']['suggestions'] = [{'url': url, 'title': words} for url, words in kept.items()]
        last.update(done=True, done_reason=STOPPED.get(status, status))
        last.update(counts(table(interaction.get('usage')), resent))
        yield last


def searches_of(steps, sources):
    """The searches the host made, as the last chunk gives them (`searches`): one for each query of each search step
    (`google_search_call`), in order, a step with none one search of no query. The host lists nothing a search found:
    the sources the reply cites go with the first search that did not fail, once (`results`); every other search, and
    that one where the reply cites none, has `results` None, which says the host does not say what it found
    (`tools.host_search.unsaid`); a step that failed fails each of its queries."""
    made: list = []
    given = False
    for step in steps:
        queries = table(step.get('queries')).get('queries')
        queries = [item for item in queries if isinstance(item, str)] if isinstance(queries, list) else []
        for query in queries or ['']:
            if step.get('failed'):
                made.append({'query': query, 'results': [], 'error': 'error'})
                continue
            found = [dict(source) for source in sources] if sources and not given else None
            given = True
            made.append({'query': query, 'results': found})
    return made


class _Chips(HTMLParser):
    """The anchors of a block of Google's search suggestions that lead to its search (`SUGGESTED`): (address, words)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list = []
        self._open = None  # the address of the anchor being read, and its words so far

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            self._open = (href, []) if href.startswith(SUGGESTED) else None

    def handle_data(self, data):
        if self._open is not None:
            self._open[1].append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self._open is not None:
            words = ' '.join(''.join(self._open[1]).split())
            if words:
                self.found.append((self._open[0], words))
            self._open = None


def suggestions(block):
    """Google's search suggestions in a search result's block of HTML (`search_suggestions`): each anchor to its
    search, its address and words, read with the standard library's parser and nothing rendered; none from a block
    that is not text or does not parse."""
    if not isinstance(block, str) or not block or len(block) > SUGGESTIONS_MOST:
        return []  # none, or too long to read
    reader = _Chips()
    try:
        reader.feed(block)
        reader.close()
    except Exception:
        return []
    return reader.found


def suggested_in(result):
    """The search suggestions of a search's result step, or of a delta of it: each of its `result` list's blocks of
    HTML read (`suggestions`)."""
    found = result.get('result')
    return [chip for item in found if isinstance(item, dict) for chip in suggestions(item.get('search_suggestions'))] \
        if isinstance(found, list) else []


def sources_of(found):
    """The sources a reply cites, each once by address, in the order first cited: `[{'url', 'title'}]`. The address is
    a redirect of the host's, and the title the site's name (measured)."""
    seen: dict = {}
    for url, title in found:
        if url not in seen or not seen[url]:
            seen[url] = title
    return [{'url': url, 'title': title} for url, title in seen.items()]


def _chain(first, lines):
    if first is not None:
        yield first
    yield from lines


def forget_models():
    """Forget what was refused (`base.keep_refused`), the fixed word with it."""
    forget_refused()
