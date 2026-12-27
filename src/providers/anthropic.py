"""Anthropic's own API at one address: the Messages API, streamed, for chat; no embeddings, images or decisions.

The model list gives each model's limits and a tree of what it takes, thinking and its efforts among them, so no
table of those is kept here; which models have a fast mode it does not say (`FAST_MODELS`). A model the list does not
describe is read with care: no thinking control, no images, no structured output.
"""
import copy
import json
import re
import threading
import time
from dataclasses import dataclass, replace
from gettext import gettext as _
from urllib.parse import quote

from gi.repository import Soup

from ..keys import CredentialError
from ..records import FAST
from ..sent_files import PDF
from .base import (SEARCHES_LEFT, WEB_SEARCH, Capabilities, Provider, documents_of, forget_refused, function_tools, host_search,
                   keep_refused, passages_of, refused_before, supports)
from .openai import fingerprint, table, text, whole_calls, wire_messages
from .transport import (ANSWER, STATUS, Declined, ProviderError, RequestCancelled, error_text, too_long,
                        validate_url)

URL = 'https://api.anthropic.com'
# model-updates: anthropic-api-version
VERSION = '2026-10-21'  # The API's version, sent as `anthropic-version` on every request.
# The beta that lets a request ask the host to drop a thinking block bound to a history that changed before it.
BINDING_BETA = 'thinking-binding-controls-2026-08-01'
DROP_BLOCK = {'prefix_mismatch_behavior': 'drop_block'}
# The beta that lets a request ask the host to have another of its models answer what the model declines
# (`fallbacks`), and has the model list say which models have such a model (`allowed_fallback_models`, given only with
# it): sent with every list request, and with a request that asks for one.
FALLBACK_BETA = 'server-side-fallback-2026-07-01'
PAGE = 100  # Models asked for in one page of the list.
PAGES = 50  # Pages read at most, so a list that never ends cannot hold a request.
# The betas of a list request and of a look at one model: the fallback's, for the models that have one.
LISTED = (FALLBACK_BETA,)

# Tureen's thinking levels, each offered where the model's tree has its effort; Tureen has no xhigh.
# model-updates: anthropic-thinking
EFFORTS = ('low', 'medium', 'high', 'max')
SUMMARISED = {'type': 'adaptive', 'display': 'summarized'}
BUDGET_LEAST = 1024  # The least `budget_tokens` a model with `enabled` thinking takes.
OUTPUT = 8192  # `max_tokens` for a model whose details give none.

# The models with a fast mode, asked for with `speed: "fast"`, by name without a snapshot's date, as Anthropic's page on
# fast mode named them for the Claude API on 2026-12-26; any other refuses the parameter. One not here is offered no
# Fast.
# model-updates: anthropic-fast
FAST_MODELS = ('claude-fable-5-2', 'claude-mythos-5-2', 'claude-opus-5-5')
SNAPSHOT = re.compile(r'-\d{8}$')
# The statuses of a request over a limit of fast mode's own, or of its capacity. The error does not say which limit it
# was.
FAST_FULL = (429, 529)

# Sampling options the Messages API takes, by the name the application uses. It refuses temperature, Top P and Top
# K at this version, and has no seed.
OPTION_NAMES = {'stop': 'stop_sequences', 'num_predict': 'max_tokens'}
# Keywords of a JSON schema the API refuses in a response format (measured); each is taken out of the copy sent.
# model-updates: anthropic-schema
UNFIT = ('minimum', 'maximum', 'maxItems')
# Where a schema holds schemas of its own: one, a list of them, or a map of names to them.
ONE_SCHEMA = ('items', 'additionalProperties', 'not', 'contains', 'if', 'then', 'else', 'propertyNames')
SCHEMA_LISTS = ('anyOf', 'oneOf', 'allOf', 'prefixItems', 'items')
SCHEMA_MAPS = ('properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas')

# Why a reply stopped, in the words a finish reason uses elsewhere. `pause_turn` comes only with the host's own
# search: the turn is sent again to go on (`PAUSED`), and one paused once too often ends as `end_turn` does.
STOPPED = {'end_turn': 'stop', 'stop_sequence': 'stop', 'pause_turn': 'stop', 'tool_use': 'tool_calls',
           'max_tokens': 'length', 'model_context_window_exceeded': 'length'}
PAUSED = 'pause_turn'
# How many times one reply the host paused is sent again to go on, at most (proposed).
PAUSES = 5
# The blocks of a reply the host wants back unread, whole, at their place in the reply: its thinking, sent only beside
# thinking that is on, and a search it made with what it found (`SEARCHED`), sent whenever what the reply carried is
# (measured: left out, the thinking after them is dropped; a result without its `encrypted_content` is refused).
THOUGHTS = ('thinking', 'redacted_thinking')
SEARCHED = ('server_tool_use', 'web_search_tool_result')
CARRIED = THOUGHTS + SEARCHED
# The host's search as the request's tools name it: the older of the two, which needs no container and no code run
# (measured: about half the tokens of the newer one). Its page fetching is not offered.
# model-updates: anthropic-search-tool
SEARCH_TOOL = 'web_search_20250305'
SEARCH_NAME = 'web_search'
# What a call with no result in the history is answered with, for the model: the API refuses a call left open.
NOT_RUN = 'This call was not run, and has no result.'

# What a call's id may hold, and what a user message with nothing left in it is sent as (the API refuses it empty).
ID_UNFIT = re.compile(r'[^a-zA-Z0-9_-]')
EMPTY_USER = '(empty)'
# A prompt cache's marker, kept five minutes: on the system prompt (on the last tool where there is none) and on the
# history's end, so that each request reads from the cache all that the one before it sent. And the one kept an hour, for
# a turn of an agent's run where the host's switch is on: every marker of a request or none, since the API refuses an
# hour's after a five minutes' one. Written for five minutes it is charged 1.25 times the input's price, for an hour 2
# times, which the host editor's words say.
# model-updates: anthropic-cache-hour
CACHED = {'type': 'ephemeral'}
CACHED_HOUR = {'type': 'ephemeral', 'ttl': '1h'}

# A PDF sent with a message (`documents`), as a `document` block before the message's text and its images. What one
# page is counted as in the context's measure: 1,580 measured for a page of text on Haiku 5.5 (WP-242), kept at 1,600.
# model-updates: anthropic-documents
PAGE_TOKENS = 1600
# The most pages the PDFs of one request may hold, summed over all of them, by the documentation: 600, and 100 where
# the model's context is under `WIDE_CONTEXT` tokens or not known. A PDF with a password is refused where it is
# attached (`sent_files.pdf_pages`).
MOST_PAGES = 600
NARROW_PAGES = 100
WIDE_CONTEXT = 1_000_000
# The most one request may hold, by the documentation: 128 MB, checked over its PDFs' and images' bytes as they are
# sent (base64), since several attached files may pass it.
MOST_REQUEST = 128 * 1000 * 1000

# A reply that says what it cites, of a model whose entry in the list says it can (`citations`): every `document` block of a
# request asks for it or none does, since the API refuses a mixture, and none beside an output format, which it refuses too;
# the passages of a search ask as the documents do. The citations of a text, by their type: the field that counts the documents,
# or the passages, of the whole request.
# model-updates: anthropic-citations
CITING = {'enabled': True}
CITED = {'page_location': 'document_index', 'char_location': 'document_index',
         'search_result_location': 'search_result_index'}

# The model's own entry in the list, kept a while for the requests that read it, from the list, a look at one model
# or a request (`AnthropicProvider._entry`).
SEEN_SECONDS = 300
_seen: dict = {}
_seen_lock = threading.Lock()


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('Anthropic')


def _supported(node, *path):
    """Whether the model tree `node` says `supported: true` at `path`."""
    for name in path:
        node = table(node).get(name)
    return table(node).get('supported') is True


def thinking_types(model):
    """The kinds of thinking a listed model takes, by the API's names; None where the list does not describe it."""
    tree = table(model.get('capabilities'))
    types = table(table(tree.get('thinking')).get('types'))
    if not types:
        return None
    return {name for name in types if _supported(types, name)}


def efforts(model):
    """Tureen's levels a listed model takes as efforts, in order."""
    tree = table(model.get('capabilities'))
    return [name for name in EFFORTS if _supported(tree, 'effort', name)]


def thinking_levels(model):
    """The thinking settings a listed model offers, in `base.THINKING`'s order but for the model's default: Off where
    it can be turned off (`disabled`, or `between_tools`), On, and the efforts where it thinks adaptively; Off and On
    alone where it takes a budget and no effort; none where it does not think or is not described."""
    types = thinking_types(model) or set()
    off = [False] if types & {'disabled', 'between_tools'} else []
    if 'adaptive' in types:
        return off + [True] + efforts(model)
    if 'enabled' in types:
        return ([False] if 'disabled' in types else []) + [True]
    return []


def has_fast(name):
    """Whether a model has a fast mode (`FAST_MODELS`)."""
    return SNAPSHOT.sub('', name) in FAST_MODELS


def describe(model):
    """Details of a listed model, in the shape the other hosted types give: `capabilities` complete, so what is not
    said there is not taken, `supports` for structured output, the thinking levels, Fast where the model has it
    (`speeds`) and the limits the list gives."""
    tree = table(model.get('capabilities'))
    levels = thinking_levels(model)
    result: dict = {'capabilities': ['completion', 'tools'] + (['vision'] if _supported(tree, 'image_input') else [])
                    + (['thinking'] if levels else []),
                    'supports': {'structured_output': _supported(tree, 'structured_outputs')},
                    'thinking_levels': levels}
    if _supported(tree, 'server_tools', 'web_search'):
        result['supports']['web_search'] = True
    if _supported(tree, 'pdf_input'):
        result['supports']['documents'] = True
    if _supported(tree, 'citations'):
        result['supports']['citations'] = True
    if has_fast(text(model.get('id'))):
        result['speeds'] = [FAST]
    for name, key in (('max_input_tokens', 'context_length'), ('max_tokens', 'max_completion_tokens')):
        if type(model.get(name)) is int and model[name] > 0:
            result[key] = model[name]
    return result


def tag(model):
    return {'name': model['id'], 'digest': fingerprint(model['id'], model.get('created_at'))}


def output_cap(options, model):
    """`max_tokens`, which every request sends: the request's `num_predict` where it is a positive number, else the
    model's own most from the list, else `OUTPUT`."""
    asked = (options or {}).get('num_predict')
    if type(asked) is int and asked > 0:
        return asked
    if isinstance(asked, float) and asked >= 1:
        return int(asked)
    most = model.get('max_tokens')
    return most if type(most) is int and most > 0 else OUTPUT


def thinking_field(thinking, model, cap):
    """(the request's `thinking`, its `output_config.effort`) for a thinking setting on a listed model, each None
    where it is left out; refused where the model has no such setting. Thinking is sent whenever the model is
    described: left out, the newest models think all the same."""
    if thinking is not None and (type(thinking) not in (bool, str)
                                 or thinking not in (False, True) + EFFORTS):
        raise ProviderError(_('Invalid thinking setting'))
    types = thinking_types(model)
    if types is None:
        # Not described: nothing is known of how it thinks, so only its default is asked for.
        if thinking is not None:
            raise ProviderError(_('Invalid thinking setting'))
        return None, None
    if thinking is False:
        if 'disabled' in types:
            return {'type': 'disabled'}, None
        if 'between_tools' in types:
            return {'type': 'between_tools'}, None  # Refused beside an effort above high: none is sent.
        raise ProviderError(_('Invalid thinking setting'))
    if 'adaptive' in types:
        if thinking in (None, True):
            return dict(SUMMARISED), None
        if thinking in efforts(model):
            return dict(SUMMARISED), thinking
        raise ProviderError(_('Invalid thinking setting'))
    if 'enabled' in types and thinking is True:
        budget = cap // 2
        if budget < BUDGET_LEAST or budget >= cap:
            return {'type': 'disabled'}, None  # No room for a budget the model takes under this cap.
        return {'type': 'enabled', 'budget_tokens': budget}, None
    if thinking is None:
        return ({'type': 'disabled'}, None) if 'disabled' in types else (None, None)
    raise ProviderError(_('Invalid thinking setting'))


def fit_schema(schema):
    """A copy of a JSON schema the API takes as a response format: `additionalProperties: false` on every object
    that lacks it, at any depth, and the keywords it refuses (`UNFIT`) taken out. Property names are never taken
    for keywords."""
    if not isinstance(schema, dict):
        return copy.deepcopy(schema)
    made = {key: copy.deepcopy(value) for key, value in schema.items() if key not in UNFIT}
    for key in ONE_SCHEMA:
        if isinstance(made.get(key), dict):
            made[key] = fit_schema(made[key])
    for key in SCHEMA_LISTS:
        if isinstance(made.get(key), list):
            made[key] = [fit_schema(item) for item in made[key]]
    for key in SCHEMA_MAPS:
        if isinstance(made.get(key), dict):
            made[key] = {name: fit_schema(item) for name, item in made[key].items()}
    kinds = made.get('type')
    if kinds == 'object' or (isinstance(kinds, list) and 'object' in kinds) or 'properties' in made:
        made.setdefault('additionalProperties', False)
    return made


def image_block(url):
    """An image as a content block, from the data URL `wire_messages` makes of it."""
    head, _comma, data = url.partition(',')
    media = head.removeprefix('data:').split(';', 1)[0] or 'image/png'
    return {'type': 'image', 'source': {'type': 'base64', 'media_type': media, 'data': data}}


def document_block(document, cite=False):
    """A PDF of a message (`documents`: its base64 and its pages) as a content block, its citations asked for where
    `cite`. No title is sent: the name of the person's file stays on the machine."""
    block: dict = {'type': 'document', 'source': {'type': 'base64', 'media_type': PDF, 'data': document['data']}}
    if cite:
        block['citations'] = dict(CITING)
    return block


def passage_block(passage, cite=True):
    """A passage of a search (`passages`: its source, title and text) as a content block, its citations asked for where
    `cite`, as a document's."""
    block: dict = {'type': 'search_result', 'source': passage['source'], 'title': passage['title'],
                   'content': [{'type': 'text', 'text': passage['text']}]}
    if cite:
        block['citations'] = dict(CITING)
    return block


def check_documents(messages, entry):
    """Raise ProviderError, in words, where the PDFs of a request pass a limit (`MOST_PAGES`, `NARROW_PAGES` by the
    model's context in its list `entry`, `MOST_REQUEST` with the images beside them)."""
    documents = documents_of(messages)
    if not documents:
        return
    context = entry.get('max_input_tokens')
    most = MOST_PAGES if type(context) is int and context >= WIDE_CONTEXT else NARROW_PAGES
    pages = sum(document.get('pages') or 1 for document in documents)
    if pages > most:
        raise ProviderError(_('The PDFs of this chat have {0} pages; this model reads at most {1} pages in one request. '
                              'Start a new chat, or send fewer or shorter PDFs.').format(pages, most))
    size = sum(len(document['data']) for document in documents)
    size += sum(len(image) for message in messages for image in message.get('images') or () if isinstance(image, str))
    if size > MOST_REQUEST:
        raise ProviderError(_('The PDFs and images of this chat hold more than {0} MB, the most one request may hold. '
                              'Start a new chat, or send fewer or smaller files.').format(MOST_REQUEST // 1000000))


def content_blocks(content):
    """A message's content as `wire_messages` gives it, as content blocks."""
    if isinstance(content, list):
        return [{'type': 'text', 'text': part['text']} if part.get('type') == 'text'
                else image_block(part['image_url']['url']) for part in content
                if part.get('type') != 'text' or said_something(part['text'])]
    if not isinstance(content, str):
        content = json.dumps(content)
    return [{'type': 'text', 'text': content}] if said_something(content) else []


def said_something(words):
    """Whether text is more than spaces: the API refuses a block of text that is empty or spaces alone."""
    return isinstance(words, str) and bool(words.strip())


def fit_ids(ids):
    """The ids of one reply's calls as the API takes them, in their order: an id of letters, digits, `_` and `-`
    alone, unique in the reply, is sent as it is; in another, each other character becomes `_`, and one then empty or
    already taken in the reply has a suffix that makes it unique. A history made on another host may hold either."""
    sent: list = [None] * len(ids)
    taken: set = set()
    for place, given in enumerate(ids):
        if isinstance(given, str) and given and not ID_UNFIT.search(given) and given not in taken:
            sent[place] = given
            taken.add(given)
    for place, given in enumerate(ids):
        if sent[place] is not None:
            continue
        base = ID_UNFIT.sub('_', given if isinstance(given, str) else '')
        made, count = base, 1
        while not made or made in taken:
            count += 1
            made = f'{base or "call"}_{count}'
        sent[place] = made
        taken.add(made)
    return sent


def carried_blocks(message, carry, thinking=True):
    """The blocks a reply carried, as they came, by their place: (those before its text, {a call's place: those
    before that call}); none where they are not to be sent (`carry`), and no thinking where thinking is off
    (`thinking`): a search's blocks go without it."""
    first: list = []
    by_call: dict = {}
    for part in (message.get('carried') or []) if carry else ():
        try:
            if refused_before(part['value']):
                continue
            block = json.loads(part['value'])
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
            continue
        if not isinstance(block, dict) or block.get('type') not in (CARRIED if thinking else SEARCHED):
            continue
        place = part.get('call')
        (by_call.setdefault(place, []) if type(place) is int else first).append(block)
    return first, by_call


def history(messages, images=None, carry=True, thinking=True, cite=False):
    """(the system prompt, the messages) of a history in Ollama's shape, as the Messages API takes them: the system
    prompt apart; text, images and calls as content blocks; each call's result gathered, in the order of the calls,
    into one user message right after the reply that called, before anything else of the user's, a call with no
    result answered as not run; what a reply carried at its place where `carry`, its thinking only where `thinking`
    (`carried_blocks`). Two user messages in a row stay
    two, and a history may begin with a reply: the API takes both. A history made on another host is made fit: each
    call's id as `fit_ids` makes it, the same in its result; no text of spaces alone; a user message left with
    nothing sent as `EMPTY_USER`. A user message is its PDFs, each asking for citations where `cite`, the passages of a
    search it holds apart (`passages`), its text, then its images. A history that ends with a reply is sent as it is: the API refuses it."""
    system = [message.get('content') for message in messages if message.get('role') == 'system']
    rest = [message for message in messages if message.get('role') != 'system']
    wire = wire_messages(rest, images)  # Ids for calls without one, and each result matched to its call.
    sent: list = []
    for index, (given, item) in enumerate(zip(rest, wire)):
        role = item['role']
        if role == 'tool':
            continue  # Gathered after its reply; one no reply called is not sent, as no host takes it alone.
        if role != 'assistant':
            content = item['content']
            files = [document_block(document, cite) for document in documents_of([given])]
            files += [passage_block(passage, cite) for passage in passages_of([given])]
            if files:
                content = files + content_blocks(content)
            elif not isinstance(content, str):
                content = content_blocks(content)
            sent.append({'role': 'user', 'content': content if content and (
                not isinstance(content, str) or said_something(content)) else EMPTY_USER})
            continue
        first, by_call = carried_blocks(given, carry, thinking)
        blocks = first + content_blocks(item['content'])
        calls = item.get('tool_calls') or []
        ids = fit_ids([call['id'] for call in calls])
        for place, call in enumerate(calls):
            try:
                arguments = json.loads(call['function']['arguments'])
            except (TypeError, ValueError, RecursionError):
                arguments = None
            blocks += by_call.get(place, [])
            blocks.append({'type': 'tool_use', 'id': ids[place], 'name': call['function']['name'],
                           'input': arguments if isinstance(arguments, dict) else {}})
        sent.append({'role': 'assistant', 'content': blocks if blocks else ''})
        if not calls:
            continue
        found: dict = {}
        for later in range(index + 1, len(wire)):
            if wire[later]['role'] == 'assistant':
                break
            if wire[later]['role'] == 'tool' and wire[later].get('tool_call_id') not in found:
                found[wire[later]['tool_call_id']] = wire[later]
        results = []
        for call, sent_id in zip(calls, ids):
            result = found.get(call['id'])
            if result is None:
                results.append({'type': 'tool_result', 'tool_use_id': sent_id, 'content': NOT_RUN,
                                'is_error': True})
                continue
            content = result['content']
            results.append({'type': 'tool_result', 'tool_use_id': sent_id,
                            'content': content if isinstance(content, str) else content_blocks(content)})
        sent.append({'role': 'user', 'content': results})
    return '\n\n'.join(part for part in system if isinstance(part, str) and part), sent


def mark_history(sent, marker=CACHED):
    """The cache marker (`marker`) on the last block of the last message that can take one: never a block a reply
    carried (a thinking block, a search's), nor a text that is empty, which the API refuses; a text sent as a
    string made a block to take it. A PDF and a passage of a search take one, whether they ask for citations or not. None
    where none can."""
    if not sent:
        return
    last = sent[-1]
    if isinstance(last['content'], str):
        if said_something(last['content']):
            last['content'] = [{'type': 'text', 'text': last['content'], 'cache_control': dict(marker)}]
        return
    for block in reversed(last['content']):
        if block.get('type') in CARRIED or (block.get('type') == 'text' and not said_something(block.get('text'))):
            continue
        block['cache_control'] = dict(marker)
        return


def tool_definitions(tools):
    """Tureen's tools as the API takes them, whole; no `strict`, which refuses some of them. The host's search, where
    the tools hold it (`base.host_search`), goes first, by one rule in every request, with the most searches it may
    make (`max_uses`, at least one)."""
    result = []
    found = host_search(tools)
    if found is not None:
        most = found.get('max_uses')
        result.append({'type': SEARCH_TOOL, 'name': SEARCH_NAME,
                       'max_uses': most if type(most) is int and most >= 1 else 1})
    for tool in function_tools(tools):
        function = table(table(tool).get('function'))
        if table(tool).get('type') != 'function' or not function:
            raise ProviderError(_('This server does not accept: {0}.').format(table(tool).get('type')))
        made = {'name': function.get('name')}
        if function.get('description'):
            made['description'] = function['description']
        made['input_schema'] = copy.deepcopy(function.get('parameters') or {'type': 'object', 'properties': {}})
        result.append(made)
    return result


def fallback_models(entry):
    """The models the list says may answer for a model that declines, by its entry; none where it names none."""
    found = entry.get('allowed_fallback_models')
    return [name for name in found if isinstance(name, str) and name] if isinstance(found, list) else []


def json_refused(host):
    return _('{host} takes structured output only with a JSON schema: it has no JSON mode.').format(host=host)


def messages_body(model, entry, messages, options=None, thinking=None, logprobs=False, top_logprobs=None,
                  images=None, format=None, keep_alive=None, tools=None, *, carry=True, fallback=False,
                  speed=None, hour=False):
    """(a streamed Messages API request, its betas) for `model`, whose list entry is `entry`. Where thinking is on,
    `drop_block` is asked for and what a reply carried is sent; never beside thinking that is off, where the API
    refuses the binding and takes every block left out, nor where not `carry`, a request sent again without them. A
    search's blocks are sent whenever `carry`, beside thinking on or off (`history`).
    Two cache markers at most: the system prompt's, or the last tool's where there is no system prompt and it is a
    function (never the host's search), and the history's end (`mark_history`); a marker that moves with each request
    drops no bound block (measured). Where `hour`, each of them is kept an hour.
    Where `fallback` (the host's switch) and the entry names a model that may answer for it, the host is asked to
    let that model answer a request this one declines (`fallbacks: "default"`, by its beta). Fast is asked for with
    `speed`, of a model that has it; at Standard nothing is said of it. Citations are asked for of every PDF where the
    entry says the model cites and there is no `format`, of none otherwise (`CITING`)."""
    refused = sorted(set(options or {}) - set(OPTION_NAMES)) + (['keep_alive'] if keep_alive is not None else [])
    refused += ['logprobs'] if logprobs or top_logprobs is not None else []
    if refused:
        raise ProviderError(_('This server does not accept: {0}.').format(', '.join(refused)))
    check_documents(messages, entry)
    cap = output_cap(options, entry)
    sent_thinking, effort = thinking_field(thinking, entry, cap)
    on = table(sent_thinking).get('type') in ('adaptive', 'enabled')
    cite = format is None and _supported(table(entry.get('capabilities')), 'citations')
    system, sent = history(messages, images, carry, on, cite)
    marker = CACHED_HOUR if hour else CACHED
    data: dict = {'model': model, 'max_tokens': cap, 'stream': True}
    if said_something(system):
        data['system'] = [{'type': 'text', 'text': system, 'cache_control': dict(marker)}]
    mark_history(sent, marker)
    data['messages'] = sent
    betas = []
    if sent_thinking is not None:
        data['thinking'] = sent_thinking
        if on and carry:
            # A block bound to a history that changed before it is dropped, said in the reply, not refused.
            data['thinking'] = dict(sent_thinking, block_binding=dict(DROP_BLOCK))
            betas.append(BINDING_BETA)
    config: dict = {}
    if effort is not None:
        config['effort'] = effort
    if format is not None:
        if format == 'json':
            raise ProviderError(json_refused('Anthropic'))
        if not isinstance(format, dict):
            raise ProviderError(_('Invalid output format'))
        config['format'] = {'type': 'json_schema', 'schema': fit_schema(format)}
    if config:
        data['output_config'] = config
    stop = (options or {}).get('stop')
    if stop:
        data['stop_sequences'] = [stop] if isinstance(stop, str) else copy.deepcopy(stop)
    if tools:
        data['tools'] = tool_definitions(tools)
        if not said_something(system) and data['tools'][-1].get('type') != SEARCH_TOOL:
            data['tools'][-1]['cache_control'] = dict(marker)
    if fallback and fallback_models(entry):
        data['fallbacks'] = 'default'
        betas.append(FALLBACK_BETA)
    if speed == FAST and has_fast(model):
        data['speed'] = FAST
    return data, betas


def holds_carried(data):
    """Whether a request sends any block a reply carried."""
    return any(isinstance(block, dict) and block.get('type') in CARRIED
               for message in data['messages'] if message['role'] == 'assistant'
               and isinstance(message['content'], list) for block in message['content'])


def speed_refused():
    """The words of a request refused because its model has no fast mode, which `FAST_MODELS` said it has."""
    return _('This server does not accept: {0}.').format('speed')


def explain(status, detail):
    """An error of the API in Tureen's words, by its `error.type` (the body has no code), else by its status."""
    kind = table(detail).get('type')
    if kind == 'authentication_error' or (kind is None and status == 401):
        return _('The server rejected the API key, or requires one. Edit this host to check its API key.')
    if kind == 'rate_limit_error' or (kind is None and status == 429):
        return _('The server reported a usage or rate limit. Try again later.')
    if kind in ('overloaded_error', 'api_error') or (kind is None and status in (500, 529)):
        return _('The host is busy or could not answer. Try again later.')
    if kind == 'not_found_error':
        return _('The host has no such model, or this key may not use it: {0}').format(error_text(detail))
    said = error_text(detail)
    return speed_refused() if said and 'does not support the `speed` parameter' in said else said


def decode_event(line):
    """One line of the event stream: an event object, or None for event names, comments and pings. An `error` event
    is the request's failure, in the words its type has as an HTTP error."""
    line = line.strip()
    if not line.startswith(b'data:'):
        return None
    try:
        event = json.loads(line[5:].strip())
    except (ValueError, UnicodeError):
        event = None
    if not isinstance(event, dict):
        raise ProviderError(_('Invalid JSON received from the server'))
    if event.get('type') == 'error':
        raise ProviderError(explain(None, event.get('error')) or _('The response failed.'), kind=ANSWER)
    return event


def served_by_fallback(usage):
    """Whether another model than the one asked answered, by the usage's attempts: one of them is a
    `fallback_message`, on a turn that switched and on one sent straight to the model that answered before."""
    attempts = usage.get('iterations')
    return isinstance(attempts, list) and any(table(attempt).get('type') == 'fallback_message' for attempt in attempts)


def refusal(details):
    """A reply the model declined, in words that name the category the host gave."""
    category = table(details).get('category')
    if isinstance(category, str) and category:
        return _('The model declined to answer (category: {0}).').format(category)
    return _('The model declined to answer.')


def counts(usage, dropped, resent):
    """The last chunk's figures: the prompt as sent (the API's `input_tokens` leaves out what was cached or written to
    a cache), what was read from a cache, what was written to one (`prompt_eval_cache_write_count`), and of it what
    was written for an hour (`prompt_eval_cache_write_hour_count`, where there was any), the output with its
    thinking, the thinking alone (`eval_reasoning_count`), the searches the host made (`web_search_count`, where there
    were any), the blocks the host dropped (`reasoning_dropped_count`) and whether the request was sent again
    without them (`reasoning_resent_count`)."""
    given = [usage.get(name) for name in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')]
    found: dict = {}
    if type(given[0]) is int:
        found['prompt_eval_count'] = sum(value for value in given if type(value) is int)
    figures = (('prompt_eval_cached_count', usage.get('cache_read_input_tokens')),
               ('eval_count', usage.get('output_tokens')),
               ('eval_reasoning_count', table(usage.get('output_tokens_details')).get('thinking_tokens')))
    found.update({key: value for key, value in figures if type(value) is int})
    written = usage.get('cache_creation_input_tokens')
    if type(written) is int and written >= 0:
        found['prompt_eval_cache_write_count'] = written
    kept = table(usage.get('cache_creation')).get('ephemeral_1h_input_tokens')
    if type(kept) is int and kept > 0:
        found['prompt_eval_cache_write_hour_count'] = kept
    searched = table(usage.get('server_tool_use')).get('web_search_requests')
    if type(searched) is int and searched > 0:
        found['web_search_count'] = searched
    if dropped:
        found['reasoning_dropped_count'] = dropped
    if resent:
        found['reasoning_resent_count'] = resent
    return found


# The usage's counts a reply sent again after a pause adds up, by their paths in the usage.
ADDED = (('input_tokens',), ('cache_creation_input_tokens',), ('cache_creation', 'ephemeral_1h_input_tokens'),
         ('cache_read_input_tokens',), ('output_tokens',),
         ('output_tokens_details', 'thinking_tokens'), ('server_tool_use', 'web_search_requests'))


def added(usages):
    """The usage of a reply made of several responses (one paused, then sent again): each count of `ADDED` summed where
    a response gave it; the last response's for anything else."""
    made: dict = copy.deepcopy(usages[-1]) if usages else {}
    for path in ADDED:
        values = []
        for usage in usages:
            node = usage
            for name in path:
                node = table(node).get(name)
            if type(node) is int:
                values.append(node)
        if not values:
            continue
        holder = made
        for name in path[:-1]:
            holder = holder.setdefault(name, {}) if isinstance(holder.get(name, {}), dict) else {}
        holder[path[-1]] = sum(values)
    return made


def search_of(block, results):
    """One search the host made, as the last chunk gives it (`searches`): its query, from its `server_tool_use` block,
    and what it found, from its result block (`results`, None where none came): each result's title and address, or
    the error's code where the search failed."""
    query = table(block.get('input')).get('query')
    made: dict = {'query': query if isinstance(query, str) else '', 'results': []}
    content = results.get('content') if isinstance(results, dict) else None
    if isinstance(content, list):
        made['results'] = [{'title': text(item.get('title')), 'url': text(item.get('url'))} for item in map(table, content)
                           if item.get('type') == 'web_search_result' and text(item.get('url'))]
    elif isinstance(content, dict):
        made['error'] = text(content.get('error_code')) or 'error'
    else:
        made['error'] = 'no_result'
    return made


def source_of(citation):
    """A source a text cites, (its address, its title), or None for a citation that names no address."""
    citation = table(citation)
    url = text(citation.get('url'))
    return (url, text(citation.get('title'))) if url else None


def citation_of(citation):
    """What a text cites of the request's own documents or passages, by its place among them, as the last chunk gives it
    (`citations`): the words quoted, and the `document` with its `pages`, the first and the last, counted from 1, or its
    `characters`; or the `passage`. None for a citation of another type (a web search's: `source_of`), or not whole."""
    citation = table(citation)
    kind = citation.get('type')
    index = citation.get(CITED[kind]) if isinstance(kind, str) and kind in CITED else None
    if type(index) is not int or index < 0:
        return None
    made = {'quoted': text(citation.get('cited_text'))}
    if kind == 'search_result_location':
        return dict(made, passage=index)
    # The API's end of pages is the page after the last.
    names, over = (('start_page_number', 'end_page_number'), 1) if kind == 'page_location' else \
        (('start_char_index', 'end_char_index'), 0)
    first, last = (citation.get(name) for name in names)
    if type(first) is not int or type(last) is not int:
        return dict(made, document=index)
    return dict(made, document=index, **{'pages' if over else 'characters': [first, max(first, last - over)]})


def sources_of(found):
    """The sources a reply cites, each once, in the order first cited: `[{'url', 'title'}]`."""
    seen: dict = {}
    for url, title in found:
        if url not in seen or not seen[url]:
            seen[url] = title
    return [{'url': url, 'title': title} for url, title in seen.items()]


def unpaired(carried, results):
    """What a reply carried, but each `server_tool_use` with no `web_search_tool_result` in the turn (`results`, by
    its search's id): a turn that ended paused, cut short or stopped; the API takes no search without its result."""
    kept = []
    for part in carried:
        if part.get('type') == 'server_tool_use':
            try:
                made = json.loads(part['value'])
            except (KeyError, TypeError, ValueError, RecursionError):
                continue
            if not isinstance(made, dict) or text(made.get('id')) not in results:
                continue
        kept.append(part)
    return kept


def whole_block(block):
    """A block of a reply as it is sent back after a pause: as it came, with what streamed into it, and nothing of
    Tureen's own."""
    return {key: value for key, value in block.items() if key not in ('place', 'partial')}


class _Turn:
    """What a reply holds as it streams, across the responses of one reply the host paused and was sent again."""

    def __init__(self):
        self.calls: dict = {}  # The calls by their place among the reply's calls: id, name and arguments.
        self.carried: list = []  # What the reply carried, each with its call's place where it came before one.
        self.waiting: list = []  # Carried blocks since the last call, or the first text.
        self.wrote = False  # Whether the reply's text began.
        self.usages: list = []  # Each response's usage.
        self.dropped = 0
        self.finish: str | None = None
        self.refused = None
        self.thought = ''
        self.answered = None  # The model that made the message, as the host names it.
        self.switched = False  # A `fallback` block came: another model went on from there.
        self.searched: list = []  # The `server_tool_use` blocks, in order.
        self.results: dict = {}  # Each search's result block, by its search's id.
        self.cited: list = []  # (address, title) of each citation, in order.
        self.blocks: list = []  # The last response's blocks whole, in order: what a pause sends back.
        self.paused = False
        self.length = 0  # Characters of text given so far, whichever response or model wrote them.
        # The blocks of text that cite the request's documents or passages: where each begins and ends in the reply's text,
        # and what it cites (`citation_of`).
        self.places: list = []
        self.speeds: list = []  # Each response's speed, as its first event says it.


@dataclass(frozen=True)
class AnthropicProvider(Provider):
    kind = 'anthropic'
    label = default_name = name_example = 'Anthropic'
    url_example = ''  # The address is fixed.
    key_url = 'https://platform.claude.com/settings/keys'
    fixed_url = URL
    requires_key = True
    is_paid = True
    key_optional = False
    # Sampling is refused at this version of the API, and it has no seed; stop words are sent.
    capabilities = Capabilities(thinking_levels=True, structured_output=True, tools=True, thinking_text=True,
                                carries_reasoning=True, carries_past_summary=False, refusal_fallback=True,
                                cache_hour=True, web_search=True, documents=True, citations=True, page_tokens=PAGE_TOKENS,
                                left_out=('temperature', 'top_p', 'seed'))

    @classmethod
    def check_url(cls, url):
        if url != cls.fixed_url:
            raise ValueError(_('Anthropic requires {0}.').format(cls.fixed_url))

    def _address(self, endpoint):
        if self.url != self.fixed_url:
            raise ProviderError(_('Anthropic requires {0}.').format(self.fixed_url))
        return validate_url(self.url) + '/v1' + endpoint

    def _prepare(self, message, cancellable, betas=()):
        headers = message.get_request_headers()
        headers.replace('anthropic-version', VERSION)
        if betas:
            headers.replace('anthropic-beta', ','.join(betas))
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
        headers.replace('x-api-key', key)
        return key

    def _hooks(self, betas=()):
        return dict(prepare=lambda message, cancellable: self._prepare(message, cancellable, betas),
                    explain=explain)

    def _listed(self, timeout, cancellable):
        """Every model of the list, page after page."""
        models: list = []
        after = None
        for _page in range(PAGES):
            query = f'/models?limit={PAGE}' + (f'&after_id={quote(after, safe="")}' if after else '')
            result = self.transport.request(lambda: self._address(query), None, 'GET', timeout, cancellable,
                                            **self._hooks(LISTED))
            page = result.get('data')
            if not isinstance(page, list):
                raise ProviderError(_('The server did not return a model list.'))
            found = [model for model in page
                     if isinstance(model, dict) and isinstance(model.get('id'), str) and model['id']]
            self._keep((model['id'], model) for model in found)
            models += found
            last = result.get('last_id')
            if result.get('has_more') is not True or not isinstance(last, str) or not last or last == after:
                break
            after = last
        return models

    def _model(self, name, timeout, cancellable):
        """The list's entry for one model."""
        found = self.transport.request(lambda: self._address('/models/' + quote(name, safe='')), None, 'GET',
                                       timeout, cancellable, **self._hooks(LISTED))
        if not isinstance(found.get('id'), str):
            raise ProviderError(_('Selected model is no longer available.'))
        self._keep([(name, found)])
        return found

    def _keep(self, entries):
        """Keep the entries read, (a model's name, its entry), for the requests sent to them (`_entry`)."""
        now = time.monotonic()
        with _seen_lock:
            for name, entry in entries:
                _seen[(self.url, self.host_id, self.credential_id, name)] = (now, entry)

    def _entry(self, name, timeout, cancellable):
        """The list's entry for a model a request is sent to, as the list or a look at the model last read it, read
        again after `SEEN_SECONDS`; where that fails but for a stop, the entry read before, if one was."""
        with _seen_lock:
            seen = _seen.get((self.url, self.host_id, self.credential_id, name))
        if seen is not None and time.monotonic() - seen[0] < SEEN_SECONDS:
            return seen[1]
        try:
            return self._model(name, timeout, cancellable)
        except RequestCancelled:
            raise
        except Exception:
            if seen is None:
                raise
            return seen[1]

    def model_capabilities(self, details):
        # Only where the details are this type's own: never more than the type's record.
        if not isinstance(details, dict) or not isinstance(details.get('supports'), dict):
            return self.capabilities
        thinks = supports(details, 'thinking') is True and bool(details.get('thinking_levels'))
        caps = self.capabilities
        return replace(caps, structured_output=caps.structured_output and supports(details, 'structured_output') is True,
                       thinking_levels=caps.thinking_levels and thinks, thinking_text=caps.thinking_text and thinks,
                       web_search=caps.web_search and supports(details, WEB_SEARCH) is True,
                       documents=caps.documents and supports(details, 'documents') is True,
                       citations=caps.citations and supports(details, 'citations') is True)

    def check(self, wire, host, model, details):
        super().check(wire, host, model, details)
        if wire.format == 'json':
            name = host.get('name') or host.get('hostname', '')
            raise ValueError(json_refused(f'{name} ({model})'))

    def probe(self, cancellable=None):
        return _('Connected\nAvailable models: {0}').format(len(self.list_models(cancellable=cancellable)))

    def list_models(self, timeout=10, cancellable=None):
        return [tag(model) for model in self._listed(timeout, cancellable)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        return []  # The API has no embeddings.

    def show_model(self, name, timeout=10, cancellable=None):
        return describe(self._model(name, timeout, cancellable))

    def request_body(self, model, messages, *settings, entry=None, carry=True, agent_turn=False, **named):
        return messages_body(model, entry if entry is not None else {}, messages, *settings, carry=carry,
                             fallback=self.refusal_fallback, hour=self.cache_hour and agent_turn, **named)

    def _stream(self, data, betas, timeout, cancellable):
        """(the event lines of a request, its first event): an HTTP error is raised before anything streamed."""
        lines = self.transport.stream_lines(lambda: self._address('/messages'), lambda: data, timeout, cancellable,
                                            decode=decode_event, **self._hooks(betas))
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
             keep_alive=None, tools=None, speed=None, agent_turn=False):
        # `agent_turn`: the request is a turn of an agent's run, which may wait long before its next one.
        entry = self._entry(model, min(timeout, 30), cancellable)
        settings = (options, thinking, logprobs, top_logprobs, images, format, keep_alive, tools)
        data, betas = self.request_body(model, messages, *settings, entry=entry, speed=speed, agent_turn=agent_turn)
        asked, carry = 'speed' in data, True
        while True:
            try:
                lines, first = self._stream(data, betas, timeout, cancellable)
                break
            except RequestCancelled:
                raise
            except ProviderError as exc:
                # Sent once more for each of two refusals, in either order.
                # Each at most once, whatever the body sent again still holds: `carry` and `speed` say what was dropped.
                if (carry and exc.kind == STATUS and exc.status == 400 and holds_carried(data)
                        and not too_long(exc, self.kind)
                        and not ('speed' in data and str(exc) == speed_refused())):
                    # A block works only in the account that made it, and a host's key may change in place: a request
                    # refused for what it carried is sent without any.
                    carry = False
                elif speed is not None and exc.kind == STATUS and exc.status in FAST_FULL and 'speed' in data:
                    speed = None  # Fast mode has limits of its own: the request goes at standard speed.
                else:
                    raise
            data, betas = self.request_body(model, messages, *settings, entry=entry, carry=carry, speed=speed,
                                           agent_turn=agent_turn)
        if not carry:
            keep_refused(messages)  # Taken without them: from now on they are not sent, and nothing is sent twice.
        turn = _Turn()
        yield from self._read(lines, first, turn)
        # A turn the host paused (its search took long) is sent again with what it made so far, to go on, as one
        # reply: `PAUSES` times at most, and no more once its searches reached what was left of the run's count of
        # calls when the turn began (the entry's `LEFT`, which is never sent).
        found = host_search(tools)
        left = found.get(SEARCHES_LEFT) if found is not None else None
        for _pause in range(PAUSES):
            if not turn.paused or turn.refused is not None:
                break
            if type(left) is int and len(turn.searched) >= left:
                break
            data = self._going_on(data, turn)
            if data is None:
                break
            turn.paused, turn.finish = False, None
            lines, first = self._stream(data, betas, timeout, cancellable)
            yield from self._read(lines, first, turn)
        yield from self._last(turn, 0 if carry else 1, model, asked)

    @staticmethod
    def _going_on(data, turn):
        """The request that goes on with a paused turn: the one before with the response so far as the assistant's
        message after it, its tools unchanged (measured: a changed `max_uses` is a changed tool list, which drops the
        thinking carried), its speed, one sent again at standard speed going on so, and its cache markers."""
        made = copy.deepcopy(data)
        made['messages'].append({'role': 'assistant', 'content': [whole_block(block) for block in turn.blocks]})
        return made

    def _read(self, lines, first, turn):
        """Tureen's chunks from the events of one response, its state kept on `turn`: text, thinking's summary, and
        what the last chunk is made of (`_last`). A block of text that cites the request's own documents or passages is
        kept with its place in the reply's text, those of a reply's part before a pause or a switch too, since that text
        stays. A response another model answered (`fallback`) keeps the text
        before the switch and has only the calls made after it."""
        blocks: dict = {}  # The response's blocks by their index, as they are made.
        places: dict = {}  # The place of each of its blocks of text, by the same.
        turn.blocks = []
        usage: dict = {}
        try:
            for event in _chain(first, lines):
                if event is None:
                    continue
                kind = event.get('type')
                chunk: dict = {'message': {'content': '', 'thinking': ''}}
                if kind == 'message_start':
                    message = table(event.get('message'))
                    usage.update(table(message.get('usage')))
                    turn.speeds.append(usage.get('speed'))
                    turn.answered = text(message.get('model')) or turn.answered
                    turn.dropped += sum(1 for change in message.get('input_transformations') or []
                                        if table(change).get('type') == 'thinking_dropped')
                elif kind == 'content_block_start':
                    block = copy.deepcopy(table(event.get('content_block')))
                    index = event.get('index')
                    blocks[index] = block
                    turn.blocks.append(block)
                    if block.get('type') == 'fallback':
                        # The model asked declined, and another goes on. Its calls and blocks are not the reply's:
                        # what it said stays, as the host passes it on to the model that answers.
                        turn.switched = True
                        turn.answered = text(table(block.get('to')).get('model')) or turn.answered
                        # The searches made before it were made, and are counted and logged.
                        turn.calls, turn.carried, turn.waiting = {}, [], []
                        turn.cited = []
                    elif block.get('type') == 'tool_use':
                        place = len(turn.calls)
                        given = block.get('input')
                        turn.calls[place] = {'id': text(block.get('id')), 'name': text(block.get('name')),
                                             'arguments': '', 'given': given}
                        block['place'] = place
                        turn.carried += [dict(part, call=place) for part in turn.waiting]
                        turn.waiting = []
                    elif block.get('type') == 'text':
                        places[index] = {'start': turn.length, 'end': turn.length,
                                         'cited': [found for found in map(citation_of, block.get('citations') or ()) if found]}
                        turn.places.append(places[index])
                        turn.cited += [found for found in map(source_of, block.get('citations') or ()) if found]
                        if not turn.wrote:
                            turn.carried += turn.waiting  # Before the reply's text: sent before it.
                            turn.waiting = []
                            turn.wrote = True
                    elif block.get('type') == 'thinking' and turn.thought and not turn.thought.endswith('\n\n'):
                        chunk['message']['thinking'] = '\n\n'  # Each block of a summary is a paragraph of its own.
                elif kind == 'content_block_delta':
                    found = blocks.get(event.get('index'))
                    delta = table(event.get('delta'))
                    step = delta.get('type')
                    if step == 'text_delta':
                        chunk['message']['content'] = text(delta.get('text'))
                        if found is not None:
                            found['text'] = text(found.get('text')) + chunk['message']['content']
                        turn.length += len(chunk['message']['content'])
                        if event.get('index') in places:
                            places[event['index']]['end'] = turn.length
                    elif step == 'citations_delta' and found is not None:
                        citation = delta.get('citation')
                        found.setdefault('citations', []).append(copy.deepcopy(citation))
                        turn.cited += [cited for cited in [source_of(citation)] if cited]
                        if event.get('index') in places:
                            places[event['index']]['cited'] += [cited for cited in [citation_of(citation)] if cited]
                    elif step == 'thinking_delta' and found is not None:
                        found['thinking'] = text(found.get('thinking')) + text(delta.get('thinking'))
                        chunk['message']['thinking'] = text(delta.get('thinking'))
                    elif step == 'signature_delta' and found is not None:
                        found['signature'] = text(found.get('signature')) + text(delta.get('signature'))
                    elif step == 'input_json_delta' and found is not None:
                        found['partial'] = text(found.get('partial')) + text(delta.get('partial_json'))
                        if 'place' in found:
                            turn.calls[found['place']]['arguments'] += text(delta.get('partial_json'))
                elif kind == 'content_block_stop':
                    found = blocks.get(event.get('index'))
                    if found is not None and found.get('type') in ('tool_use', 'server_tool_use') and found.get('partial'):
                        try:
                            given = json.loads(found['partial'])
                        except (ValueError, RecursionError):
                            given = None
                        if isinstance(given, dict):
                            found['input'] = given
                    if found is not None and found.get('type') == 'server_tool_use':
                        turn.searched.append(found)
                    elif found is not None and found.get('type') == 'web_search_tool_result':
                        turn.results[text(found.get('tool_use_id'))] = found
                    if found is not None and found.get('type') in CARRIED:
                        kept = whole_block(found)
                        turn.waiting.append({'value': json.dumps(kept, ensure_ascii=False), 'type': found['type']})
                elif kind == 'message_delta':
                    delta = table(event.get('delta'))
                    usage.update(table(event.get('usage')))
                    reason = delta.get('stop_reason')
                    if reason == 'refusal':
                        turn.refused = refusal(delta.get('stop_details'))
                    elif reason == PAUSED:
                        turn.paused = True
                        turn.finish = STOPPED[PAUSED]
                    elif isinstance(reason, str) and reason:
                        turn.finish = STOPPED.get(reason, reason)
                elif kind == 'message_stop':
                    break
                turn.thought += chunk['message']['thinking']
                if chunk['message']['content'] or chunk['message']['thinking']:
                    yield chunk
        finally:
            lines.close()
            if usage:
                turn.usages.append(usage)

    def _last(self, turn, resent, asked, fast=False):
        """The last chunk of a reply to the model `asked`: the stop reason, the figures, the calls, what the reply
        carried, the searches the host made, the sources its text cites, and what it cites of the request's own documents
        and passages (`citations`: each its `start` and `end` in the reply's text and `citation_of`). A reply another model answered carries
        nothing, and names that model (`answered_by`). Its speed is said where it was `fast` throughout, and as
        standard where Fast was asked for (`fast`) and any response of it was not."""
        if turn.refused is not None:
            raise Declined(turn.refused, kind=ANSWER)
        last: dict = {'message': {'content': '', 'thinking': ''}}
        calls = turn.calls
        if calls:
            for call in calls.values():
                if not call['arguments'] and isinstance(call['given'], dict) and call['given']:
                    call['arguments'] = json.dumps(call['given'])
            last['message']['tool_calls'] = whole_calls(calls)
        if turn.finish is None:
            # Ended early: hand over what arrived and let the caller report the missing end.
            if calls:
                yield last
            return
        carried = turn.carried
        if not turn.wrote or any(part['type'] in SEARCHED for part in turn.waiting):
            # A reply with no text: its blocks last are sent first. Blocks after the text began and before no call
            # that hold a search are carried too, before the text, in the order they came; thinking alone there is
            # not, as before (it has no place the API takes back).
            carried = carried + turn.waiting
        carried = unpaired(carried, turn.results)
        usage = added(turn.usages)
        served = turn.switched or served_by_fallback(usage)
        # None is carried of a reply another model answered: a block's place beside the switch cannot be kept.
        if carried and not served:
            last['message']['carried'] = carried
        if turn.searched:
            last['message']['searches'] = [search_of(block, turn.results.get(text(block.get('id'))))
                                           for block in turn.searched]
        if turn.cited:
            last['message']['sources'] = sources_of(turn.cited)
        cited = [dict(found, start=place['start'], end=place['end']) for place in turn.places for found in place['cited']]
        if cited:
            last['message']['citations'] = cited
        if served and turn.answered and turn.answered != asked:
            last['answered_by'] = turn.answered
        last.update(done=True, done_reason=turn.finish)
        last.update(counts(usage, turn.dropped, resent))
        if turn.speeds and all(speed == FAST for speed in turn.speeds):
            last['speed'] = FAST
        elif fast:
            last['speed'] = 'standard'
        yield last


def _chain(first, lines):
    if first is not None:
        yield first
    yield from lines


def forget_models():
    """Forget the model entries kept for requests (`AnthropicProvider._entry`), and what was refused
    (`base.keep_refused`)."""
    with _seen_lock:
        _seen.clear()
    forget_refused()

