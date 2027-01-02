"""Tureen's MCP server, in both its forms: one for each connection the door gives the `mcp` profile
(`EngineService.mcp`), speaking to the engine in process. No widgets.

Each request is served in the form its own shape says, so both may come on one connection, as the specification
lets a server that speaks both (2026-07-28, basic/versioning, "Backward Compatibility"). A request whose `_meta`
carries the second form's fields (`jsonrpc.META_VERSION`, `META_CAPABILITIES`, `META_CLIENT`), and `server/discover`
always, is in the second form (revision 2026-07-28, `jsonrpc.MODERN`), `initialize` among them, a method that revision removed
(-32601); any other request is in the first (revisions 2024-11-05 to 2025-11-25, `jsonrpc.FIRST_FORM`). Both forms' revisions are
those the server supports (`jsonrpc.SUPPORTED`), as `server/discover` and an unsupported revision's error list them.

**The first form** opens with `initialize`, which agrees a revision: the client's when it is served, else the latest.
It keeps the client's name and capabilities and offers tools, and resources to read back. `ping` is answered at any
time; the rest once `initialize` has been answered. `notifications/initialized` is taken and asks nothing of the
server, which sends no request of its own. The connection is one Tureen session (its `Lane`), of origin `mcp`, made by
its first call's run and titled by the client's name (`session_title`), which stays in the record when the
connection ends; `resources/read` gives back an artifact of that session only, any other being not found (-32002).

**The second form** has no opening and nothing is kept of a request for the next: each carries its revision and
capabilities in `_meta`, and a request without them is invalid params (-32602), one of a revision not served
`jsonrpc.UnsupportedProtocolVersionError` (-32022). `server/discover` is answered at once from what the server knows.
Every result says `resultType` `complete` and names the server in `_meta`; those the specification makes cacheable
carry `ttlMs` and `cacheScope` (`CACHE`). A client's calls are grouped by its name (`META_CLIENT`, cleaned as a title
is; none is `UNNAMED`): one Tureen session for each name, for as long as the daemon runs (`Sessions`, which the
engine's service holds and gives every connection), whichever connection a call comes on. `resources/read` gives
back an artifact of any `mcp` session, and no other, which is invalid params. An error code of JSON-RPC's server range
that this revision does not define, such as the engine's own, is sent as an internal error (`modern_error`).

Over HTTP (`mcp.http`) the same `Connection` serves: in the first form one for each protocol session id, in the second
one for each POST over the service's `Sessions`, closed with its answer. A message sent names the client's request it
belongs to (`send`'s `about`), so HTTP can put it on that request's own stream; a line ignores it.

In both, a session is the client's while it stays the activity's: once the user keeps it in the history or deletes
it, the next call starts a new one, titled the same (`Lane.session`), so a session moved out of the activity is never
written by an outside client again; a call running or waiting at that moment ends in the session it began in. The
daemon's log names each client once: the first form's at `initialize`, the second form's at the first request of its
name (`Sessions.named`).

In both, each call is a run in its session, so the `mcp` profile's limits of tool calls and cost count across the
session's calls (`executor.SESSION_LIMITS`), and a handle a call's result names (`text#1`) can be given to a later
call of the same session and of no other. A session holds one unfinished run, so its calls run one after another in
the order they came, on a thread of the session's own; each is answered as it ends, on its own connection, and
`MOST_CALLS` may wait behind the one running.

`tools/list` is the engine's own call (`engine.tools`): every registered tool in MCP's shape, the same for every
connection, those for outside clients alone among them (`registry.CLIENTS`, WP-400), but for those the user switched off for
outside clients (`mcp_server.tools`, read at each request, so a switch reaches the next list and call with no restart), and never another MCP server's tool (`tools.mcp`, step 6)
nor an OS tool (`tools.os`, step 7), nor the search a model's host runs (`tools.host_search`, WP-254), nor an agent's
loop's own (`agent.subagents`, WP-257), which are neither listed nor called. A tool switched off is not listed, and a
call to it is refused as one of a tool not registered is; the executor refuses it too, for a run of the `mcp` profile however it
was started (`executor.outside_off`). `tools/call` is one run of kind `tool` (`tool_run.send_params`) with the `mcp` profile, followed by its
events; its answer goes once the run has ended. The run's result becomes `content` (the text a model reads, the
tool's own text parts, each stored image inline up to `INLINE_MOST` bytes and while the answer's line stays under
`LINE_MOST`, a `resource_link` to it otherwise), `structuredContent` where the tool gave an object, and `isError`.
Since a client may give its model the structured object alone, what the text adds to the object's JSON (the summary
that names a handle stored, or words such as where the user allows models) goes into it too, under `_tureen`, but
for a tool whose output schema has no such member (which the object must fit as it is). As
the specification has it, only a call that cannot be made is a protocol error: one malformed, of a tool not
registered, or from a marked connection (a process Tureen started may list the tools and call none:
`MarkedConnectionError`). A tool's failure, a refusal, a limit, arguments that do not fit the tool's schema, and a run
that ended any other way are results with `isError` and the words a model reads, which are English
(`tools.executor`). An artifact's URI is Tureen's URL of it (`tureen:artifact/<id>`), which comes only in results.

The knowledge library's collections and documents are resources too (`mcp.resources`, WP-363), while `read_document` is
on for outside clients, and never for a marked connection (`_library`): `resources/list` gives the collections the
person shares, read at each request, `resources/templates/list` the two forms of address, and a result of
`search_collection` or a list of `read_document` a `resource_link` to each document (`_links`). A `resources/read` of
one is made as a `tools/call` of `read_document` is, a run in the client's session with its queue, policy, limits and
record; the server alone marks that run's request (`resource`), so that its result is measured as a resource's part and
not as what a model reads. What the client may not see, does not exist, or is not served now is not found, in one
answer; a run that was refused or failed answers the read with an error in its words (`_unread`).

`notifications/cancelled` stops a call of its own connection (`CancelTask`) and its answer is never sent; a call
cancelled while it waits is never started; a cancel of an id unknown or answered is ignored. The next call of a session
starts only once the run before it has ended. A call's `task` (MCP's task-augmented execution) is ignored, as a server
that does not declare that capability must: the call runs as any. A call whose request carried a progress token is
sent `notifications/progress` as its run's events come: a count, and a few words for the step it reached. The
connection's end stops its own calls, and so does a stream of its run's events that ends before the run.

Beside the registry's tools, while the person allows an agent to outside clients (`mcp_server.agents`, WP-359), three of
the server's own start a saved agent's run, wait for it and stop it (`mcp.agent_runs`): they pass by the session's queue,
each run in a session of its own. The second form has them as tasks too (`tasks/get`, `tasks/cancel`, `tasks/update`:
the extension `jsonrpc.TASKS`, which `server/discover` always names).

A call that would ask (WP-136) waits for Tureen's card when a person at a window can be asked (`executor.can_ask`),
and is refused at once otherwise: its run waits for a window's answer until `approval.wait_seconds`, and holds its
session's queue meanwhile. A call with a progress token is told it waits as the question is asked, and again every
`WAITING_SECONDS` while it does, so that a client that counts its time from the last progress keeps waiting; nothing
is shortened, and a client that gives up cancels the call, which stops the run and closes the question.

A client that may be asked by a form (`elicits`: `initialize`'s capabilities in the first form, each request's in the
second) is asked itself instead (WP-137): its call's run says so (`askClient`), has somebody to ask whatever the
window, is told to no window and no notification, and is answered only through `Engine.answer_as_client`, which marks
the answer as the client's user's. The question (`question_words`) is a form with nothing to fill in; accept allows
this one call, decline refuses it, and cancel, an answer that does not fit and no answer by `approval.wait_seconds`
leave it unanswered (`answer_entry`); a limit is refused before anything is asked (`tools.executor`). In the first form
the server sends `elicitation/create` while the call waits (`Requests`: its own ids, each answered once, a late one
ignored), and withdraws it with `notifications/cancelled` when the run moves on without it; a call with a progress
token is told `WAITS_FOR_CLIENT`. In the second form the call is answered with an `InputRequiredResult`, its question in
`inputRequests` under the interrupt's id and a random `requestState` (`Sessions.hold`); the run keeps waiting, and holds
its session's queue, until the client calls the same tool with the same arguments again giving that state back with
its answer (`_resume`): that request then stands for the call, and is answered when the run ends, or asked again. A
state is taken once, by the client name it was given to, and dropped as the run moves on.
"""
import base64
import collections
import json
import logging
import secrets
import threading
import uuid
from gettext import gettext as _
from typing import Callable, Optional

from .. import tool_run
from ..artifact_ids import artifact_url, parse_artifact_url
from ..cli.output import clean
from ..engine import events as ev
from ..engine import records as rec
from ..engine import wire
from ..engine.artifacts import read_whole
from ..engine.errors import (ArtifactNotFoundError, EngineError, InvalidParamsError, InvalidRequestError,
                             MethodNotFoundError, TaskNotCancelableError)
from ..engine.names import MARKED
from ..settings_registry import MCP_TOOLS
from ..tools import policy, shared
from ..tools.registry import AGENTS, COLLECTIONS, HOST, MEMORY, NOTICES, OS, PLANS, SERVERS
from ..tools.types import CARRIED, READ_DOCUMENT
from . import agent_runs, jsonrpc, resources

log = logging.getLogger(__name__)

NAME, TITLE = 'tureen', 'Tureen'
INITIALIZE, PING, LIST, CALL = 'initialize', 'ping', 'tools/list', 'tools/call'
READ, RESOURCES, TEMPLATES = 'resources/read', 'resources/list', 'resources/templates/list'
DISCOVER = 'server/discover'
METHODS = (PING, INITIALIZE, LIST, CALL, READ, RESOURCES, TEMPLATES)
MODERN_METHODS = (DISCOVER, LIST, CALL, READ, RESOURCES, TEMPLATES, *agent_runs.TASK_METHODS)
INITIALIZED = 'notifications/initialized'
CAPABILITIES = {'tools': {'listChanged': False}, 'resources': {}}
# The second form's: with the extension by which an agent's run is a task. The first form has none.
MODERN_CAPABILITIES = {**CAPABILITIES, 'extensions': {jsonrpc.TASKS: {}}}
COMPLETE = 'complete'
# The second form's caching hints (2026-07-28, server/utilities/caching), as (ttlMs, cacheScope), for each result
# that must carry them. What the server is and offers does not change while the daemon runs: an hour, as the
# specification's own example of `server/discover` has it. The tools are the same for every client, but a switch in
# Preferences may take one away (WP-135): a minute. An artifact's bytes never change, but are the user's own: a day,
# and kept to the client that asked. A collection may be taken back, and a document change: the list of collections, and
# a read of either (`LIBRARY_CACHE`), a minute, and private.
LIBRARY_CACHE = (60_000, 'private')
CACHE = {DISCOVER: (3_600_000, 'public'), LIST: (60_000, 'public'), RESOURCES: LIBRARY_CACHE,
         TEMPLATES: (3_600_000, 'public'), READ: (86_400_000, 'private')}
# Calls of one session waiting behind the one running; one more is answered as a limit.
MOST_CALLS = 32
# The most bytes of an image a result carries inline (C14); a larger one is a link the client reads back.
INLINE_MOST = 1024 * 1024
# The longest answer's line a result is made to fit: an image that would take it past is linked, not inlined.
LINE_MOST = wire.ANSWER_LIMIT
# What an image linked is said to be, for the client's model.
LINKED = 'An image the tool stored; read it with resources/read.'
# The first form's revisions whose results have no `resource_link` (2025-06-18 brought it).
WITHOUT_LINKS = ('2025-03-26', '2024-11-05')
# The media types a resource is read back as text, when its bytes are UTF-8.
TEXT_TYPES = ('text/', 'application/json')
# Why the engine ended a stream once its run had ended and its last event was sent (`feed.FINISHED`; feed is not
# imported, as `engine.calls` does not).
FINISHED = 'finished'
# The name a second-form client's calls are grouped by when it gives none (or one that cleans to nothing).
UNNAMED = ''
# The origin of the sessions MCP clients' calls are kept in (`engine.PROFILE_ORIGIN`): the only ones a second-form
# client may read back.
ORIGIN = 'mcp'

# What the client's model reads: protocol text, not translated.
MARKED_WORDS = ('This connection comes from a process Tureen started, such as a command its agent ran; it may list '
                'Tureen’s tools but not call them')
TOO_MANY = 'Too many calls of this connection are waiting ({0}); wait for one to end and call again.'
TOO_MANY_NAMED = 'Too many calls of this client are waiting ({0}); wait for one to end and call again.'
STOPPED = 'The call was stopped before it ended.'
WAITS_FOR_APPROVAL = 'Waiting for approval in Tureen'
WAITS_FOR_ANSWER = 'Waiting for an answer in Tureen'
WAITS_FOR_CLIENT = 'Waiting for approval by the client’s user'
# How often a call that waits for an answer in Tureen is told it still does, when it asked for progress.
WAITING_SECONDS = 15.0

# Elicitation (WP-137; 2025-11-25 and 2026-07-28, client/elicitation): a call that would ask is put to the client's own
# user, when the client can be asked by a form, as a question with nothing to fill in: accepting it is the yes.
ELICIT = 'elicitation/create'
ASKED_SCHEMA: dict = {'type': 'object', 'properties': {}}
# The first form's revisions whose question has no `mode` (2025-06-18 brought elicitation, 2025-11-25 its modes).
OLDER_ELICITATION = ('2025-06-18', '2025-03-26', '2024-11-05')
ACCEPT, DECLINE, CANCEL = 'accept', 'decline', 'cancel'
MISFIT = 'misfit'  # an answer that does not fit, or an error answering the question
# The second form's result of a call that needs the client's answer (2026-07-28, basic/patterns/mrtr).
INPUT_REQUIRED = 'input_required'
STATE_WORDS = ('The requestState is not one this server gave this client for this call, or it was used or has '
               'expired')
GONE_WORDS = 'The question is no longer open in Tureen.'
# A request taken as its connection closed (over HTTP: a session ended, a listener stopped, between its lookup and its
# taking): it starts nothing, since nothing could stop it or see its end.
CLOSED_WORDS = 'The connection has closed'
# A class of risk as the question says it, in English (`rule_words` has the window's and the terminal's, translated).
CLASS_WORDS = {'read': 'reads, and changes nothing', 'write': 'changes files or data',
               'network': 'reaches the network', 'paid': 'uses a paid host, which may cost money',
               'execute': 'runs a program'}
# The most characters of a call's arguments the question shows.
ARGUMENTS_SHOWN = 400


class MarkedConnectionError(EngineError):
    """A marked connection's `tools/call`, in both forms. Its code is Tureen's own, outside JSON-RPC's reserved range
    (-32768 to -32000), where revision 2026-07-28 (basic/index, "Error Codes") asks new codes to be."""
    code, name = -31050, 'MarkedConnectionError'


def client_name(name: str) -> str:
    """A client's name as a session is known and titled by: its control characters and direction marks shown as
    U+FFFD (`cli.output.clean`), its spaces and line breaks run together."""
    return ' '.join(clean(name).split())


def session_title(name: str) -> str:
    """The title of a client's session, from its name as it gave it (`client_name`). The engine cuts it to a
    session title's length."""
    # Translators: the title of the session an outside MCP client's calls are kept in; {0} is the client's name.
    return _('MCP: {0}').format(client_name(name)).strip()


def shown_client(name: str) -> str:
    """A client's name as a question of its agent's run says it."""
    # Translators: an outside MCP client that gives no name, at the head of a sentence: "An unnamed client started …".
    return client_name(name) or _('An unnamed client')


def unnamed_title() -> str:
    # Translators: the title of the session kept for the calls of outside MCP clients that give no name.
    return _('MCP: an unnamed client')


def modern_error(error: EngineError) -> EngineError:
    """`error` as the second form sends it: a code of JSON-RPC's server range that revision 2026-07-28 does not define
    (the engine's own, such as -32004 or -32051) as an internal error, the error as it was in its data."""
    if error.code in jsonrpc.SERVER_RANGE and error.code not in jsonrpc.DEFINED:
        return EngineError(error.message, {'engineError': error.to_error()})
    return error


def elicits(capabilities) -> bool:
    """Whether a client's capabilities say it may be asked by a form (`elicitation`: `form`, or an empty object,
    which the specification reads as `form`); a client that offers URL mode alone may not."""
    found = capabilities.get('elicitation') if isinstance(capabilities, dict) else None
    return isinstance(found, dict) and (not found or isinstance(found.get('form'), dict))


def _shown(text: str, most: int) -> str:
    said = ' '.join(clean(text).split())
    return said if len(said) <= most else said[:most - 1] + '…'


def question_words(name: str, arguments: dict, facts: dict, host: Optional[dict]) -> str:
    """What the client shows its user of a call that asks (the approval interrupt's `facts`, `host` its host's
    record when it names one): the tool, what it does, the address, the model and host, whether it is paid, and the
    arguments with what is put into them for handles, in English, as the terminal puts a question (`cli.approver.question_lines`)."""
    tool = facts.get('tool') or name
    lines = [f'Tureen asks whether this call to its tool {tool} may run, this once.', f'Tool: {tool}']
    risk = facts.get('risk')
    if risk in CLASS_WORDS:
        lines.append(f'What it does: {CLASS_WORDS[risk]}')
    if facts.get('site'):
        local = ' (on this computer or the local network)' if facts.get('alwaysAsk') else ''
        lines.append(f'Address: {_shown(facts["site"], 200)}{local}')
    if facts.get('model'):
        lines.append(f'Model: {_shown(facts["model"], 200)}')
    if facts.get('hostId'):
        named = host.get('name') if host else None
        lines.append(f'Host: {_shown(named or facts["hostId"], 200)}')
    if risk == 'paid' or (host is not None and host.get('paid')):
        lines.append('Paid: yes, it may cost money')
    elif facts.get('hostId'):
        lines.append('Paid: no')
    for entry in facts.get('putIn') or ():  # what is put into the arguments for a handle (WP-451): never where it is kept
        times = f', {entry["count"]} times' if entry['count'] > 1 else ''
        lines.append(f'Puts in {_shown(entry["handle"] + entry.get("path", ""), 200)} ({entry["characters"]:,} character'
                     f'{"" if entry["characters"] == 1 else "s"}){times}')
    if facts.get('putInMore'):
        lines.append(f'Puts in {facts["putInMore"]:,} more text{"" if facts["putInMore"] == 1 else "s"}')
    lines.append(f'Arguments: {_shown(json.dumps(arguments, ensure_ascii=False), ARGUMENTS_SHOWN)}')
    lines.append('Accept to let this one call run; decline to refuse it.')
    return '\n'.join(lines)


def answer_entry(interrupt_id: str, answered) -> dict:
    """The resume entry an answer of the client makes (`answered`, the result of `elicitation/create`, None for an
    error): accepted, the call is allowed once; declined, refused; cancelled, or one that does not fit, the question is
    abandoned, as if walked away from. Its action is kept in the entry's metadata."""
    action = answered.get('action') if isinstance(answered, dict) else None
    content = answered.get('content', {}) if isinstance(answered, dict) else None
    if action not in (ACCEPT, DECLINE, CANCEL) or not isinstance(content, dict):
        action = MISFIT
    said = ev.tureen_metadata(action=action)
    if action == ACCEPT:
        return ev.resume_entry(interrupt_id, payload={'optionId': policy.ALLOW_ONCE}, metadata=said)
    if action == DECLINE:
        return ev.resume_entry(interrupt_id, payload={'optionId': policy.REJECT_ONCE}, metadata=said)
    return ev.resume_entry(interrupt_id, ev.CANCELLED, metadata=said)


def _text(words: str) -> dict:
    return {'type': 'text', 'text': words}


def _structured(found: dict, texts: list) -> dict:
    """The `structuredContent` of a result: the tool's object, and, where its text parts (`texts`) say more than the
    object's JSON, what they add under `CARRIED` (`note`, those words, and `handle`, what the tool stored), since a
    client may give its model the object alone. Not for a tool whose output schema has no room for it (`_carries`)."""
    structured = found['structured']
    shown = json.dumps(structured, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    said = []
    for words in texts:
        if words == shown:
            continue
        said.append(words[:-len(shown) - 1] if words.endswith('\n' + shown) else words)
    note = '\n'.join(words for words in said if words.strip())
    if not note:
        return structured
    added: dict = {'note': note}
    if isinstance(found.get('artifact'), str) and found['artifact']:
        added['handle'] = found['artifact']
    return {**structured, CARRIED: added}


def failed(words: str) -> dict:
    """A `tools/call` result that says the call did not do its work, in `words` a model reads."""
    return {'content': [_text(words)], 'isError': True}


def _line(message: dict) -> bytes:
    """`message` as its line, however long, to measure it by."""
    return jsonrpc.encode(message, wire.ANSWER_LIMIT * 2)


def _said(task: dict) -> str:
    message = task.get('status', {}).get('message') or {}
    return ''.join(part.get('text', '') for part in message.get('parts', ()) if isinstance(part, dict))


def _status(event: dict, name: str) -> Optional[str]:
    """The few words a progress notification says of `event`, or None when it says nothing of it."""
    kind = event.get('type')
    if kind == ev.RUN_STARTED:
        return 'Started'
    if kind == ev.TOOL_CALL_START:
        return f'Calling {name}'
    if kind == ev.TOOL_CALL_RESULT:
        return f'{name} answered'
    return _waits(event)


def _waits(event: dict) -> Optional[str]:
    """What a run that has come to wait for an answer in Tureen is said to do: its stretch ended asking; None for
    any other event."""
    outcome = event.get('outcome') or {} if event.get('type') == ev.RUN_FINISHED else {}
    if outcome.get('type') != 'interrupt':
        return None
    asked = [item.get('reason') for item in outcome.get('interrupts') or () if isinstance(item, dict)]
    return WAITS_FOR_APPROVAL if asked and all(reason == ev.APPROVAL for reason in asked) else WAITS_FOR_ANSWER


def _approval_asked(event: dict) -> Optional[dict]:
    """The one approval a stretch that ended asking puts, or None: what alone is put to an outside client (the
    executor asks a `tool` run nothing else)."""
    outcome = event.get('outcome') or {}
    asked = [item for item in outcome.get('interrupts') or () if isinstance(item, dict)]
    return asked[0] if len(asked) == 1 and asked[0].get('reason') == ev.APPROVAL else None


def is_modern(message) -> bool:
    """Whether a request is in the second form: `server/discover`, or any whose `_meta` holds one of that form's
    fields, `initialize` too (a method that form removed, so not found there)."""
    if message.method == DISCOVER:
        return True
    params = message.params
    meta = params.get('_meta') if isinstance(params, dict) else None
    return (isinstance(meta, dict)
            and any(key in meta for key in (jsonrpc.META_VERSION, jsonrpc.META_CAPABILITIES, jsonrpc.META_CLIENT)))


def client_of(params: dict) -> str:
    """The name a second-form request's client is known by (`UNNAMED` for none), once its `_meta` is found whole:
    InvalidParamsError for a field missing or of the wrong shape, `UnsupportedProtocolVersionError` for a revision
    not served. The revision is looked at before the rest, whose shape a later one may change."""
    meta = params.get('_meta')
    if not isinstance(meta, dict):
        raise InvalidParamsError('_meta is an object with the request\'s protocol version and client capabilities')
    version = meta.get(jsonrpc.META_VERSION)
    if not isinstance(version, str) or not version:
        raise InvalidParamsError(f'_meta["{jsonrpc.META_VERSION}"] is a string')
    if version not in jsonrpc.MODERN:
        raise jsonrpc.UnsupportedProtocolVersionError(version, jsonrpc.SUPPORTED)
    if not isinstance(meta.get(jsonrpc.META_CAPABILITIES), dict):
        raise InvalidParamsError(f'_meta["{jsonrpc.META_CAPABILITIES}"] is an object')
    info = meta.get(jsonrpc.META_CLIENT)
    if info is None:
        return UNNAMED
    if not isinstance(info, dict) or not all(isinstance(info.get(key), str) for key in ('name', 'version')):
        raise InvalidParamsError(f'_meta["{jsonrpc.META_CLIENT}"] is an object with a name and a version')
    return client_name(info['name'])


class Lane:
    """One Tureen session and the calls waiting to run in it, one after another: a first-form connection's own, or
    a second-form client name's, which its connections share. `context_id` is picked at its first call, whose run
    makes the session titled `title`, and picked again when that session has left the activity (`session`);
    `too_many` says, a model reading, that `MOST_CALLS` wait already; `client` is the client's name as a person reads it
    (`shown_client`)."""

    def __init__(self, title: str, too_many: str, client: str = ''):
        self.title, self.too_many, self.client = title, too_many, client or shown_client('')
        self.context_id: Optional[str] = None
        self.lock = threading.Lock()
        self.waiting: collections.deque = collections.deque()  # the calls not yet started, in order
        self.working = False  # a thread is serving the calls

    def session(self, engine) -> str:
        """The session the next call runs in, as that call is about to start (on the session's thread, so no other
        call of the lane is running): the one picked before while it is still the activity's (of origin `mcp`), else a
        new id, whose run makes the session. A session the user kept in the history or deleted is so never written by
        an outside client again."""
        if self.context_id is not None:
            found = engine.get_session({'contextId': self.context_id})
            if found is None or found.get('origin') != ORIGIN:
                self.context_id = None
        if self.context_id is None:
            self.context_id = str(uuid.uuid4())
        return self.context_id

    def work(self):
        """On the session's thread for its calls: each call waiting, in order, each served by its own connection,
        until none waits."""
        while True:
            with self.lock:
                if not self.waiting:
                    self.working = False
                    return
                call = self.waiting.popleft()
            try:
                call.connection._serve(call)
            except Exception:
                log.exception('A tools/call could not be answered')
                call.connection._finish(call, error=EngineError('Internal error'))


class Sessions:
    """The second form's sessions, one for each client name, for as long as the daemon runs. The engine's service
    holds one (`EngineService.mcp_sessions`) and gives it to every MCP connection, so that a name's calls find its
    session whichever connection they come on; nothing of it is stored, and a restart starts new sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lanes: dict = {}  # a client's name -> its Lane
        self._states: dict = {}  # a requestState given -> the call whose run waits for the client's answer
        self._named: set = set()  # the names the daemon's log has named
        # The agents' runs of every client, the first form's too: their limits are the daemon's.
        self.agent_runs = agent_runs.AgentRuns()

    def named(self, name: str) -> bool:
        """Whether a second-form request of the client `name` is the first of that name the daemon has seen: once
        for each name while the daemon runs, as its log names it."""
        with self._lock:
            first = name not in self._named
            self._named.add(name)
            return first

    def lane(self, name: str) -> Lane:
        with self._lock:
            found = self._lanes.get(name)
            if found is None:
                found = self._lanes[name] = Lane(session_title(name) if name != UNNAMED else unnamed_title(),
                                                 TOO_MANY_NAMED, shown_client(name))
            return found

    def hold(self, call: '_Call') -> str:
        """A new `requestState` for a second-form call whose run waits for its client's answer (WP-137): a random
        token, which names the call here and nowhere else, and holds nothing a client could change."""
        state = secrets.token_urlsafe(32)
        with self._lock:
            self._states[state] = call
        return state

    def take(self, state: str, name: str, tool: str, arguments, reading=None) -> Optional['_Call']:
        """The call `state` was given for, once: only for a call of the client `name` to `tool` with `arguments`, or its
        read of the same address (`reading`), as the first was made; None (and nothing taken) for any other, or a state unknown, used or dropped."""
        with self._lock:
            call = self._states.get(state)
            if call is None or (call.client, call.name, call.arguments, call.reading) != (
                    name, tool, arguments, reading):
                return None
            del self._states[state]
            return call

    def drop(self, state: str):
        """`state` may no longer be used: its run moved on or ended."""
        with self._lock:
            self._states.pop(state, None)


class _Call:
    """One `tools/call` being answered, or one read of the library as a resource (`reading`), which is a call of
    `read_document`: its request, the connection it came on and the session it runs in, whether it
    is in the second form, its run once started, what it has seen of the run's events. In the second form a call whose
    run asks its client is answered by the request that retries it (`Connection._resume`), on whichever connection: its
    request, connection and progress token are then that retry's."""

    def __init__(self, request_id, name: str, arguments: dict, token, connection: 'Connection', lane: Lane,
                 modern: bool, asks: bool = False, client: str = UNNAMED,
                 reading: Optional[resources.Reading] = None):
        self.request_id, self.name, self.arguments, self.token = request_id, name, arguments, token
        self.connection, self.lane, self.modern, self.reading = connection, lane, modern, reading
        # Whether the client is asked the run's approval (WP-137), its name in the second form, and where a
        # `requestState` given for the call is held (the daemon's `Sessions`, shared by every connection).
        self.asks, self.client, self.states = asks, client, connection.sessions
        self.lock = threading.Lock()
        self.task_id: Optional[str] = None
        self.cancelled = False
        self.over = threading.Event()  # the stream of its run's events has ended
        self.reason: Optional[str] = None  # why (`FINISHED` once the run has ended)
        self.count = 0  # the progress notifications sent
        self.waiting: Optional[str] = None  # what the run waits for in Tureen, said again while it does
        self.result: Optional[dict] = None  # `RUN_FINISHED.result`
        self.error: Optional[str] = None  # `RUN_ERROR.message`
        self.asked: Optional[dict] = None  # the approval put to the client, while its run waits
        self.asking = None  # first form: the id of the `elicitation/create` waiting for its response
        self.state: Optional[str] = None  # second form: the `requestState` given, not yet used
        self.finished = False  # its last answer was made (`_finish`): a retry can no longer take it


class Connection:
    """The server for one connection whose caller is `caller` (kind and profile `mcp`), answering with `send`: each
    line read is given to `take`, and `close` is called once the connection has ended. `sessions` are the second
    form's, shared by every connection of the daemon (a fresh set when none is given). `leased` and `lasting` say what
    becomes of an agent's run whose client goes (`agent_runs.Desk`): over HTTP (`mcp.http`) it is leased, and a
    second-form POST does not last."""

    def __init__(self, engine, caller, send: Callable[[dict], bool], version: str,
                 sessions: Optional[Sessions] = None, *, leased: bool = False, lasting: bool = True):
        self.engine, self.caller, self._send, self.version = engine, caller, send, version
        self.sessions = sessions if sessions is not None else Sessions()
        self.agreed: Optional[str] = None  # the revision agreed by `initialize`
        self.client: Optional[dict] = None  # its `clientInfo`, as it gave it
        self.client_capabilities: Optional[dict] = None
        self.initialized = False  # `notifications/initialized` came
        self.own: Optional[Lane] = None  # the first form's session, from `initialize`
        self.calls = jsonrpc.Incoming()
        self.requests = jsonrpc.Requests()  # the server's own, to the client: its questions (first form)
        self._closed = threading.Event()
        self.agents = agent_runs.Desk(self, leased, lasting)
        # The engine's holder of an unmarked connection: the starter of the runs it starts, let go as it closes.
        self.holder = None if caller.marked else engine.holder(caller.kind)

    @property
    def context_id(self) -> Optional[str]:
        """The first form's session, from the connection's first call."""
        return self.own.context_id if self.own is not None else None

    def send(self, message: dict, about=None) -> bool:
        """Send a message to the client. `about` is the client's request it belongs to (a call's progress, the
        question put about it, that question withdrawn), for a transport that sends each on its request's own stream
        (HTTP, `mcp.http`); one with a single stream, such as a line's, ignores it."""
        return self._send(message)

    def server_info(self) -> dict:
        return {'name': NAME, 'title': TITLE, 'version': self.version}

    def take(self, line: bytes):
        """A line the client sent: parsed, and answered when it is a request."""
        try:
            message = jsonrpc.parse(line)
        except EngineError as error:
            self.send(jsonrpc.error_response(None, error))
            return
        if message.kind == jsonrpc.RESPONSE:
            if not self.requests.answered(message):
                log.info('An MCP client answered a request not waiting for an answer; ignored')
        elif message.kind == jsonrpc.NOTIFICATION:
            if message.method == INITIALIZED:
                self.initialized = True
            elif message.method == jsonrpc.CANCELLED:
                self.calls.cancel(message.params)
        else:
            modern = is_modern(message)
            try:
                result = self._modern(message) if modern else self._answer(message)
            except EngineError as error:
                self.send(jsonrpc.error_response(message.id, modern_error(error) if modern else error))
            except Exception:
                log.exception('An MCP request could not be answered')
                self.send(jsonrpc.error_response(message.id, EngineError('Internal error')))
            else:
                if result is not None:
                    self.send(jsonrpc.response(message.id, result))

    def _answer(self, message) -> Optional[dict]:
        """The result of a first-form request answered at once; None for a call, or a read of the library, answered when
        its run ends."""
        method = message.method
        if method not in METHODS:
            raise MethodNotFoundError(f'No method {method}')
        params = jsonrpc.params_of(message)
        if method == PING:
            return {}
        if method == INITIALIZE:
            return self._initialize(params)
        if self.agreed is None or self.own is None:
            raise InvalidRequestError('initialize comes first')
        if method == LIST:
            return {'tools': self._tools()}
        if method == RESOURCES:
            return {'resources': self._collections()}
        if method == TEMPLATES:
            return {'resourceTemplates': self._templates()}
        asks = elicits(self.client_capabilities)
        if method == READ:
            return self._read(message.id, params, self.own, False, asks)
        return self._call(message.id, params, self.own, False, asks)

    def _initialize(self, params: dict) -> dict:
        if self.agreed is not None:
            raise InvalidRequestError('The connection is already initialized')
        asked, capabilities, info = params.get('protocolVersion'), params.get('capabilities'), params.get('clientInfo')
        if not isinstance(asked, str) or not asked:
            raise InvalidParamsError('protocolVersion is a string')
        if not isinstance(capabilities, dict):
            raise InvalidParamsError('capabilities is an object')
        if not isinstance(info, dict) or not all(isinstance(info.get(key), str) for key in ('name', 'version')):
            raise InvalidParamsError('clientInfo is an object with a name and a version')
        self.agreed = asked if asked in jsonrpc.FIRST_FORM else jsonrpc.LATEST
        self.client, self.client_capabilities = dict(info), dict(capabilities)
        self.own = Lane(session_title(info['name']), TOO_MANY, shown_client(info['name']))
        log.info('MCP client %s %s, revision %s%s', info['name'], info['version'], self.agreed,
                 f' (it asked for {asked})' if asked != self.agreed else '')
        return {'protocolVersion': self.agreed, 'capabilities': CAPABILITIES, 'serverInfo': self.server_info()}

    def _modern(self, message) -> Optional[dict]:
        """The result of a second-form request answered at once, with the fields that form requires; None for a
        call, answered when its run ends."""
        method = message.method
        params = jsonrpc.params_of(message)
        name = client_of(params)
        if self.sessions.named(name):
            revision = params['_meta'][jsonrpc.META_VERSION]
            if name == UNNAMED:
                log.info('An unnamed MCP client, revision %s (second form)', revision)
            else:
                log.info('MCP client %s %s, revision %s (second form)', name,
                         client_name(params['_meta'][jsonrpc.META_CLIENT]['version']), revision)
        if method not in MODERN_METHODS:
            raise MethodNotFoundError(f'No method {method}')
        if method == DISCOVER:
            result: Optional[dict] = {'supportedVersions': list(jsonrpc.SUPPORTED),
                                      'capabilities': MODERN_CAPABILITIES}
        elif method == LIST:
            result = {'tools': self._tools()}
        elif method == RESOURCES:
            result = {'resources': self._collections()}
        elif method == TEMPLATES:
            result = {'resourceTemplates': self._templates()}
        elif method == READ:
            result = self._read(message.id, params, self.sessions.lane(name), True,
                                elicits(params['_meta'][jsonrpc.META_CAPABILITIES]), name)
        elif method in agent_runs.TASK_METHODS:
            result = self.agents.task(method, params, self.sessions.lane(name))
        elif 'requestState' in params:
            result = self._resume(message.id, params, name, *self._called(message.id, params))
        else:
            result = self._call(message.id, params, self.sessions.lane(name), True,
                                elicits(params['_meta'][jsonrpc.META_CAPABILITIES]), name)
        return None if result is None else self._complete(method, result)

    def _switched_off(self) -> list:
        """The tools the user switched off for outside clients, as stored now."""
        return self.engine.get_settings({'keys': [MCP_TOOLS]})['values'][MCP_TOOLS]['value'] or []

    def _tools(self) -> list:
        """The tools offered: every registered tool but those switched off, and never another MCP server's, an OS tool
        nor one a model's host runs; then those for the agents the person allowed, where there are any."""
        off = self._switched_off()
        return [tool for tool in self.engine.list_tools({'clients': True})['tools']
                if tool['name'] not in off and not self._outside(tool['name'])] + self.agents.tools(off)

    def _outside(self, name: str) -> bool:
        """Whether `name` is an outside MCP server's tool (`tools.mcp`), one of the OS tools (`tools.os`, step 7), or
        one a model's host runs (`tools.host_search`, WP-254), or an agent's loop's own (`agent.subagents`, WP-257),
        or the one that reads what outside servers offer (`tools.resources`, WP-366), or one that
        keeps something in the library (`tools.collections`, WP-370) or sends the person a notification
        (`tools.notify`, WP-372), or keeps or reads its notes (`tools.memory`, WP-374), or reads a project's plans
        (`tools.project_plans`, WP-466), which this server never offers nor calls."""
        registry = self.engine.context.tools if self.engine.context is not None else None
        tool = registry.get(name) if registry is not None else None
        if tool is None or registry is None:
            return False
        own = (OS, HOST, AGENTS, SERVERS, COLLECTIONS, NOTICES, MEMORY, PLANS)
        return tool.server_id is not None or registry.source(name) in own or tool.by_host

    def _carries(self, name) -> bool:
        """Whether the object of the tool `name` may hold `CARRIED`: the tool declares no output schema, or one with that
        member; any other the object must fit as it is."""
        schema = next((tool.get('outputSchema') for tool in self.engine.list_tools({'clients': True})['tools']
                       if tool['name'] == name), None)
        return schema is None or CARRIED in schema.get('properties', {})

    def _complete(self, method: str, result: dict, kind: str = COMPLETE, hint: Optional[tuple] = None) -> dict:
        """A second-form result: `resultType` (`kind`), the server named in `_meta`, and the caching hints where they
        are required (`hint`, else the method's)."""
        made = {**result, 'resultType': kind, '_meta': {jsonrpc.META_SERVER: self.server_info()}}
        hint = hint or CACHE.get(method)
        if hint is not None:
            made['ttlMs'], made['cacheScope'] = hint
        return made

    # A resource.

    def _library(self) -> bool:
        """Whether the library's collections and documents are served as resources now: to an unmarked connection, while
        `read_document`, which reads them, is on for outside clients."""
        registry = self.engine.context.tools if self.engine.context is not None else None
        return (not self.caller.marked and registry is not None and READ_DOCUMENT in registry.names()
                and READ_DOCUMENT not in self._switched_off())

    def _collections(self) -> list:
        """`resources/list`: the collections the person shares, as the setting says now."""
        if not self._library():
            return []
        return resources.listed(shared.collections(self.engine.context, self.engine.settings_store, self.caller.profile))

    def _templates(self) -> list:
        return resources.TEMPLATES if self._library() else []

    def _served(self, asked: resources.Reading) -> bool:
        """Whether what `asked` names is there for this connection to read, now."""
        return self._library() and resources.may_read(self.engine.context, self.engine.settings_store,
                                                      self.caller.profile, asked)

    def _read_library(self, request_id, params: dict, asked: resources.Reading, lane: Lane, modern: bool, asks: bool,
                      client: str) -> Optional[dict]:
        """`resources/read` of a collection or a document: a run of `read_document`, as a `tools/call` of it is, whose
        end answers the read; what is not served is not found, and starts no run."""
        if not self._served(asked):
            raise self._not_found(asked.uri, modern)
        token = self._token(request_id, params)
        if modern and 'requestState' in params:
            return self._resume(request_id, params, client, READ_DOCUMENT, asked.arguments, token, asked)
        refused = self._queue(_Call(request_id, READ_DOCUMENT, asked.arguments, token, self, lane, modern, asks, client,
                                    asked))
        if refused is not None:
            raise self._unread(asked, modern, refused)
        return None

    def _unread(self, asked: resources.Reading, modern: bool, words: str) -> EngineError:
        """What answers a read whose run was refused or failed, in its `words`; not found where what it names is no
        longer served, as a collection taken back meanwhile."""
        if not self._served(asked):
            return self._not_found(asked.uri, modern)
        return EngineError(f'The resource could not be read: {words}', {'uri': asked.uri})

    def _contents(self, call: _Call, asked: resources.Reading, found: dict):
        """Answer a read of the library from its run's result."""
        try:
            made = resources.contents(asked, found, lambda url: read_whole(self.engine, parse_artifact_url(url)))
        except EngineError as error:
            self._finish(call, error=self._unread(asked, call.modern, error.message))
            return
        if made is None:
            self._finish(call, error=self._not_found(asked.uri, call.modern))
        else:
            self._finish(call, {'contents': made})

    def _readable(self, held: dict, modern: bool) -> bool:
        """Whether an artifact may be read back: in the first form one of the connection's own session, in the
        second one of any session of origin `mcp`."""
        if modern:
            return held['sessionId'] is not None and held.get('origin') == ORIGIN
        return self.context_id is not None and held['sessionId'] == self.context_id

    def _read(self, request_id, params: dict, lane: Lane, modern: bool, asks: bool = False,
              client: str = UNNAMED) -> Optional[dict]:
        """`resources/read`: a collection or a document of the library (`_read_library`: None, answered when its run
        ends), or an artifact the form lets the client read (`_readable`), whole. Any other is not found, as each form
        says it (`_not_found`)."""
        uri = params.get('uri')
        if not isinstance(uri, str) or not uri:
            raise InvalidParamsError('uri is a string')
        asked = resources.reading(uri)
        if asked is not None:
            return self._read_library(request_id, params, asked, lane, modern, asks, client)
        try:
            artifact_id = parse_artifact_url(uri)
        except ValueError:
            raise self._not_found(uri, modern) from None
        held = self.engine.artifact_held(artifact_id)
        if held is None or not self._readable(held, modern):
            raise self._not_found(uri, modern)
        try:
            data, media_type = read_whole(self.engine, artifact_id)
        except ArtifactNotFoundError:
            raise self._not_found(uri, modern) from None
        except EngineError as error:
            raise EngineError(f'The resource could not be read: {error.message}', {'uri': uri}) from None
        if media_type.startswith(TEXT_TYPES):
            try:
                return {'contents': [{'uri': uri, 'mimeType': media_type, 'text': data.decode('utf-8')}]}
            except UnicodeDecodeError:
                pass
        return {'contents': [{'uri': uri, 'mimeType': media_type, 'blob': base64.b64encode(data).decode('ascii')}]}

    @staticmethod
    def _not_found(uri: str, modern: bool) -> EngineError:
        """Not found, as each form says it (2026-07-28, server/resources, "Error Handling": -32602)."""
        return InvalidParamsError('Resource not found', {'uri': uri}) if modern else jsonrpc.ResourceNotFoundError(uri)

    # A call.

    def _token(self, request_id, params: dict):
        """The progress token of a request answered when its run ends, or None, once its id is found to be free."""
        if request_id in self.calls:
            raise InvalidRequestError('The id is already in use on this connection')
        try:
            return jsonrpc.progress_token(params)
        except ValueError as malformed:
            raise InvalidParamsError(str(malformed)) from None

    def _called(self, request_id, params: dict) -> tuple:
        """A `tools/call`'s tool, arguments and progress token, once it is found to be one this connection may make."""
        token = self._token(request_id, params)
        if not isinstance(params.get('name'), str) or not params['name']:
            raise InvalidParamsError('tools/call names its tool: name is a string')
        name, arguments = params['name'], params.get('arguments', {})
        if not isinstance(arguments, dict):
            raise InvalidParamsError('arguments is an object')
        if self.caller.marked:
            raise MarkedConnectionError(MARKED_WORDS, {'reason': MARKED})
        return name, arguments, token

    def _call(self, request_id, params: dict, lane: Lane, modern: bool, asks: bool = False,
              client: str = UNNAMED) -> Optional[dict]:
        name, arguments, token = self._called(request_id, params)
        if self.agents.takes(name, lane, self._switched_off()):
            as_task = modern and agent_runs.takes_tasks(params['_meta'][jsonrpc.META_CAPABILITIES])
            return self.agents.call(request_id, name, arguments, token, lane, modern, as_task)
        registry = self.engine.context.tools if self.engine.context is not None else None
        if (registry is None or name not in registry.names() or name in self._switched_off()
                or self._outside(name)):
            raise InvalidParamsError(f'Unknown tool: {name}')
        _arguments, misfit = registry.tool_set([name]).check_arguments(name, arguments)
        if misfit is not None:
            return failed(f'The arguments do not fit {name}: {misfit}')
        refused = self._queue(_Call(request_id, name, arguments, token, self, lane, modern, asks, client))
        return None if refused is None else failed(refused)

    def _queue(self, call: _Call) -> Optional[str]:
        """Put a call behind its session's others, which its run follows; why not, in words, where too many wait."""
        request_id, lane = call.request_id, call.lane
        with lane.lock:
            if len(lane.waiting) >= MOST_CALLS:
                return lane.too_many.format(MOST_CALLS)
            if not self.calls.begin(request_id, lambda: self._stop(call)):
                raise InvalidRequestError('The id is already in use on this connection')
            if self._closed.is_set():  # after `begin`: a close before it is seen here, one after it cancels the call
                self.calls.end(request_id)
                raise InvalidRequestError(CLOSED_WORDS)
            lane.waiting.append(call)
            starting, lane.working = not lane.working, True
        if starting:
            try:
                threading.Thread(target=lane.work, name='TureenMcpCalls', daemon=True).start()
            except RuntimeError:
                with lane.lock:
                    lane.waiting.remove(call)
                    lane.working = False
                self.calls.end(request_id)
                raise
        return None

    def _serve(self, call: _Call):
        """Start the call's run in its session and follow it to its end; the session is made by its first. Returns
        once the run has ended, whatever the call was answered."""
        with call.lock:
            if call.cancelled or call.connection._closed.is_set():
                return  # cancelled while it waited, or its connection closed: never started
        lane = call.lane
        try:
            context_id = lane.session(self.engine)
        except EngineError as error:
            self._finish(call, error=error)
            return
        params = tool_run.send_params(call.name, call.arguments, context_id=context_id, ask_client=call.asks,
                                      resource=call.reading is not None)
        if call.connection._closed.is_set():
            return  # closed while its session was found: nothing would stop the run, nor see its end
        try:
            task = self.engine.send(params, self.caller.profile, self.holder, title=lane.title)
        except EngineError as error:
            self._finish(call, error=error)  # the engine's own error, its code and data kept
            return
        with call.lock:
            call.task_id = task['id']
            cancelled = call.cancelled
        if cancelled:
            self._cancel_run(task['id'])
            return
        if task['status']['state'] == rec.REJECTED:
            self._failed(call, _said(task) or 'The call was refused.')
            return
        try:
            self.engine.subscribe_events({'taskId': task['id']}, lambda item: self._event(call, item),
                                         lambda record: self._ended(call, record))
        except EngineError as error:
            self._cancel_run(task['id'])  # nothing follows it: it is not left to run unseen
            self._finish(call, error=error)
            return
        while not call.over.wait(WAITING_SECONDS):
            self._still_waits(call)
        if call.reason != FINISHED:
            # A stream that ended before its run did (`slow`, `error`, `stopped`, `deleted`, `unclosed`,
            # `unsubscribed`) leaves a run nobody follows: it is stopped first, so that a client told the call failed
            # does not have it run on, and spend, after all, and the next call does not start beside it.
            self._cancel_run(task['id'])
            self._finish(call, error=EngineError(f'The call could not be followed to its end ({call.reason})'))
        elif call.result is not None and call.reading is not None:
            self._contents(call, call.reading, call.result)
        elif call.result is not None:
            self._finish(call, self._result(call, call.result))
        else:
            self._failed(call, STOPPED if call.error is None else call.error)

    def _failed(self, call: _Call, words: str):
        """Answer a call whose run was refused, or did not complete, with why: a `tools/call` with a result that says so,
        a read of the library with an error (`_unread`)."""
        if call.reading is None:
            self._finish(call, failed(words))
        else:
            self._finish(call, error=self._unread(call.reading, call.modern, words))

    def _event(self, call: _Call, item: dict):
        """A run's event, on the engine's thread for this stream, in order: kept when it ends the run, told as
        progress when it says how far it got. A run that comes to ask while its client asks its own user puts the
        question to the client (`_ask_client`); one that moves on closes a question still put (`_moved_on`)."""
        event = item.get('event') or {}
        kind = event.get('type')
        if kind == ev.RUN_FINISHED and 'result' in event:
            call.result = event['result']
        elif kind == ev.RUN_ERROR:
            call.error = event.get('message') or ''
        else:
            if kind == ev.RUN_STARTED:
                self._moved_on(call)
            waits = _waits(event)
            asked = _approval_asked(event) if waits is not None and call.asks else None
            if waits is not None and call.asks:
                # Only an approval is put to the client; any other question is left to expire, and said so.
                waits = WAITS_FOR_CLIENT if asked is not None else WAITS_FOR_ANSWER
            with call.lock:
                call.waiting = waits
            words = waits if waits is not None else _status(event, call.name)
            if words is not None:
                self._progress(call, words)
            if asked is not None:
                self._ask_client(call, asked)
            elif waits is not None and call.asks:
                log.warning('Run %s asks what an outside client is not asked; it is left to expire', call.task_id)

    def _progress(self, call: _Call, words: Optional[str]):
        """Tell a call that asked for progress how far its run got (`words`; None: what it waits for, if it still
        does), the count one more than the last told, in order, on the connection that waits for its answer."""
        with call.lock:
            words = call.waiting if words is None else words
            if call.token is None or words is None or call.cancelled or call.over.is_set():
                return
            call.count += 1
            call.connection.send(jsonrpc.progress(call.token, call.count, words), call.request_id)

    def _still_waits(self, call: _Call):
        """Every `WAITING_SECONDS` of a call's wait: one that waits for an answer is told it still does."""
        self._progress(call, None)

    def _ended(self, call: _Call, record: dict):
        """The run's stream has ended, after its last event: the call's thread answers it (`_serve`)."""
        call.reason = record.get('reason')
        self._moved_on(call)
        call.over.set()

    def _finish(self, call: _Call, result: Optional[dict] = None, error: Optional[EngineError] = None,
                kind: str = COMPLETE):
        """Send the call's answer in its form (`kind` the second form's `resultType`), on the connection that waits
        for it, unless it was cancelled or that connection has ended. Once a final answer is made, a retry can no
        longer take the call."""
        with call.lock:
            connection, request_id = call.connection, call.request_id
            if kind == COMPLETE:
                call.finished = True
            elif call.state is None or call.finished:
                return  # the run moved on meanwhile: its own ending answers the request
            else:
                call.token = None  # the request is answered: nothing more is told under its token
        if not connection.calls.end(request_id) or connection._closed.is_set():
            return
        if error is not None:
            connection.answer_error(request_id, error, call.modern)
        else:
            connection.answer_call(request_id, result, call.modern, kind,
                                   LIBRARY_CACHE if call.reading is not None and kind == COMPLETE else None)

    def answer_error(self, request_id, error: EngineError, modern: bool):
        """Send an error answering a call, in its form."""
        self.send(jsonrpc.error_response(request_id, modern_error(error) if modern else error))

    def answer_call(self, request_id, result: Optional[dict], modern: bool, kind: str = COMPLETE,
                    hint: Optional[tuple] = None):
        """Send a call's result, in its form; `hint`, the second form's caching hint of a read of the library."""
        assert result is not None
        self.send(jsonrpc.response(request_id, self._complete(CALL, result, kind, hint) if modern else result))

    # Asking the client (WP-137).

    def _ask_client(self, call: _Call, item: dict):
        """A run whose client asks its own user has come to ask its one approval (`item`): it is put to the client, in
        the first form as `elicitation/create`, in the second as the call's `InputRequiredResult`, and the run waits
        for the answer until `approval.wait_seconds`. The first form's request is sent under the call's lock, so a
        cancel of the call comes either before it (and nothing is sent) or after the client has it (and nothing more
        is sent)."""
        with call.lock:
            if call.cancelled:
                return
            call.asked = item
        if call.modern:
            self._input_required(call)
            return
        request = self.requests.make(ELICIT, self._elicitation(call, item),
                                     lambda answer: self._elicited(call, item['id'], answer))
        with call.lock:
            if call.cancelled or call.asked is None or self._closed.is_set():
                self.requests.cancel(request['id'])
                return
            call.asking = request['id']
            self.send(request, call.request_id)

    def _elicitation(self, call: _Call, item: dict) -> dict:
        """The params of the question put to the client: a form with nothing to fill in, and the call in words."""
        facts = (item.get('metadata') or {}).get(ev.TUREEN) or {}
        host = None
        if isinstance(facts.get('hostId'), str):
            try:
                host = self.engine.get_host({'id': facts['hostId']})
            except Exception:
                log.info('The host %s of a question could not be read', facts['hostId'], exc_info=True)
        made = {'message': question_words(call.name, call.arguments, facts, host), 'requestedSchema': ASKED_SCHEMA}
        if call.modern or self.agreed not in OLDER_ELICITATION:
            made = {'mode': 'form', **made}  # `mode` came with 2025-11-25; before it every question was a form
        return made

    def _input_required(self, call: _Call):
        """The second form: answer the request that waits with the question and a new `requestState`, which the
        client's retry gives back with its answer (`_resume`); the run goes on waiting."""
        with call.lock:
            item = call.asked
            if item is None or call.over.is_set() or call.finished or call.cancelled:
                return  # the run moved on: its own ending answers the request that waits
            state = call.state = call.states.hold(call)
        self._finish(call, {'inputRequests': {item['id']: {'method': ELICIT, 'params': self._elicitation(call, item)}},
                            'requestState': state}, kind=INPUT_REQUIRED)

    def _resume(self, request_id, params: dict, name: str, tool: str, arguments: dict, token,
                reading: Optional[resources.Reading] = None) -> Optional[dict]:
        """A second-form `tools/call`, or read of the library, that gives back a `requestState`: the call it was given
        for, of this client, to the same tool with the same arguments or of the same address, is now answered by this
        request, and its run by the client's answer in `inputResponses`. A state unknown, used, dropped, or another
        client's or call's is invalid params; a retry with no answer to the question is asked it again, under a new
        state."""
        state = params['requestState']
        if not isinstance(state, str) or not state:
            raise InvalidParamsError('requestState is a string')
        found: list = []  # the call, once taken: what a cancel of this request stops

        def stop():
            if found:
                self._stop(found[0])
        if not self.calls.begin(request_id, stop):
            raise InvalidRequestError('The id is already in use on this connection')
        if self._closed.is_set():  # after `begin`, as `_call`: the state is not taken
            self.calls.end(request_id)
            raise InvalidRequestError(CLOSED_WORDS)
        call = self.sessions.take(state, name, tool, arguments, reading)
        if call is None:
            self.calls.end(request_id)
            raise InvalidParamsError(STATE_WORDS)
        with call.lock:
            if call.finished or call.cancelled or call.over.is_set() or call.asked is None:
                self.calls.end(request_id)
                raise InvalidParamsError(STATE_WORDS)
            found.append(call)
            call.connection, call.request_id, call.token, call.count = self, request_id, token, 0
            call.state, call.waiting, item = None, None, call.asked
        responses = params.get('inputResponses')
        if responses is None or (isinstance(responses, dict) and item['id'] not in responses):
            self._input_required(call)  # nothing answers the question: it is asked again
        else:
            self._client_answers(call, item['id'], responses.get(item['id']) if isinstance(responses, dict) else None)
        return None

    def _elicited(self, call: _Call, interrupt_id: str, answer):
        """The first form: the client's response to the question, taken once (`Requests`); an error is no answer
        that fits."""
        with call.lock:
            if call.asking != answer.id:
                return
            call.asking = None
        self._client_answers(call, interrupt_id, answer.result if answer.error is None else None)

    def _client_answers(self, call: _Call, interrupt_id: str, answered):
        """Answer the run with what the client's user said (`answer_entry`); one that comes once the run no longer
        waits is ignored."""
        with call.lock:
            call.asked = None
            task_id = call.task_id
        try:
            self.engine.answer_as_client(task_id, [answer_entry(interrupt_id, answered)])
        except EngineError as error:
            log.info('An outside client\'s answer to run %s was not taken: %s', task_id, error.message)

    def _moved_on(self, call: _Call):
        """The run no longer waits on what was put to the client (answered, expired, stopped, ended): a state given
        is dropped, and a question still waiting for its response is withdrawn, the client told, unless it gave the
        call up itself."""
        with call.lock:
            asking, call.asking = call.asking, None
            state, call.state = call.state, None
            call.asked = None
            told, about = not call.cancelled, call.request_id
        if state is not None:
            call.states.drop(state)
        if asking is not None and self.requests.cancel(asking) is not None and told and not self._closed.is_set():
            self.send(jsonrpc.cancelled(asking, GONE_WORDS), about)

    def _result(self, call: _Call, found: dict) -> dict:
        """The `tools/call` result of a run that completed, from its result (`tool_run.result_of`), answering
        `call`."""
        content = [_text(found['text'])] if found.get('text') else []
        content += [_text(part['text']) for part in found.get('content') or ()
                    if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str)]
        made: dict = {'content': content, 'isError': False}
        if isinstance(found.get('structured'), dict):
            made['structuredContent'] = _structured(found, [part['text'] for part in content]) \
                if self._carries(found.get('tool')) else found['structured']
        answered = self._complete(CALL, made) if call.modern else made
        size = len(_line(jsonrpc.response(call.request_id, answered)))
        if call.modern or self.agreed not in WITHOUT_LINKS:
            size = self._links(found, made, size)
        self._images(found, made, size)
        return made

    def _links(self, found: dict, made: dict, size: int) -> int:
        """A link to each document a search found passages in, or a list names, put in `made`'s content while the
        library is served to this client and the answer's line, `size` bytes so far, stays within `LINE_MOST`; the
        line's size with them."""
        links = resources.links(found)
        for link in links if links and self._library() else ():
            more = len(_line(link))
            if size + more > LINE_MOST:
                break
            made['content'].append(link)
            size += more
        return size

    def _images(self, found: dict, made: dict, size: int):
        """Each image the tool stored, put in `made`'s content: inline when it holds at most `INLINE_MOST` bytes and
        the answer's line, `size` bytes so far, stays within `LINE_MOST`; otherwise a link to read it back by."""
        urls = found.get('artifactUrls') or ([found['artifactUrl']] if found.get('artifactUrl') else [])
        for url in urls:
            try:
                artifact_id = parse_artifact_url(url)
            except ValueError:
                log.warning('A tool stored something that is not an artifact: %s', url)
                continue
            held = self.engine.artifact_held(artifact_id)
            if held is None or not held['mediaType'].startswith('image/'):
                continue
            image = {'type': 'image', 'data': '', 'mimeType': held['mediaType']}
            more = len(_line(image)) + 4 * -(-held['size'] // 3)  # a comma and the newline counted with the data
            if held['size'] <= INLINE_MOST and size + more <= LINE_MOST:
                try:
                    data, _media_type = read_whole(self.engine, artifact_id)
                except EngineError:
                    log.warning('An image a tool stored could not be read: %s', url, exc_info=True)
                    continue
                image['data'] = base64.b64encode(data).decode('ascii')
            else:
                image = {'type': 'resource_link', 'uri': artifact_url(artifact_id), 'name': held['name'] or artifact_id,
                         'description': LINKED, 'mimeType': held['mediaType'], 'size': held['size']}
                more = len(_line(image))
            made['content'].append(image)
            size += more

    # Stopping.

    def _stop(self, call: _Call):
        """A cancel of the call (or the connection's end): one waiting is never started; the run of one started is
        stopped, on a thread of its own, since the engine's cancel waits for the run to stop."""
        with call.lane.lock:
            if call in call.lane.waiting:
                call.lane.waiting.remove(call)
        with call.lock:
            call.cancelled = True
            task_id = call.task_id
            asking, call.asking = call.asking, None
            state, call.state = call.state, None
        if asking is not None:
            call.connection.requests.cancel(asking)  # withdrawn, and the client told nothing more of it
        if state is not None:
            call.states.drop(state)
        if task_id is not None:
            threading.Thread(target=self._cancel_run, args=(task_id,), name='TureenMcpCancel', daemon=True).start()

    def _cancel_run(self, task_id: str):
        try:
            self.engine.cancel_task({'id': task_id})
        except TaskNotCancelableError:
            pass  # it ended meanwhile
        except EngineError as error:
            log.info('A cancelled call\'s run could not be stopped: %s', error.message)

    def close(self):
        """The connection has ended: every call of its own still waiting or running is stopped, and each agent's run
        it started that is no task, and the holder let go. Another connection's calls in a session it shared go on."""
        self._closed.set()
        self.calls.cancel_all()
        self.agents.close()
        if self.holder is not None:
            self.engine.let_go(self.holder)
