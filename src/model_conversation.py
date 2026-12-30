"""A model-to-model conversation as a run of the engine: two participants answer in turn, each turn a step of
the run. The checks a tab and the run make, the request a tab or a call fills in, the kind, and a run read back
from its events; no widgets.

Each participant sees the conversation from its side: its own system prompt; the opening prompt, if it opens;
its own turns as the assistant's and the other's as the user's; and what the person sent the working run, as
the user's. A turn whose answer failed is kept, and left out of what is sent; the run then waits, and an answer
retries it. A pause is taken between turns. A stretch is begun again from the log: nothing is held in memory.
"""
from gettext import gettext as _
import copy
import time
import uuid
from dataclasses import replace
from typing import Optional

import jsonschema
from gi.repository import Gio

from .agent.context import near_share
from .chat_run import cut_reasoning, cut_reasoning_words, window_of, with_sizes
from .context import estimate_context
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import Paused, RunKind, Stopped
from .project_models import NotAgreed
from .providers import ProviderError, RequestCancelled, carried_for, public_url, validate_url
from .records import METRIC_KEYS, ModelTarget, RequestSettings, ViewState, WireOptions

# The participants' names in the log when the record gives none, in their order.
NAMES = ('A', 'B')
# The answer a failed turn waits for.
RETRY = 'retry'
# What a call that starts a conversation takes: the record's own fields and the opening prompt.
# conductor.md names no such tool yet (it lists `converse` under "Later").
_PARTICIPANT = {
    'type': 'object',
    'properties': {'hostId': {'type': 'string', 'minLength': 1}, 'model': {'type': 'string', 'minLength': 1},
                   'name': {'type': 'string', 'minLength': 1}, 'system': {'type': 'string'},
                   'thinking': {'type': ['boolean', 'string']}, 'options': {'type': 'object'},
                   'keepAlive': {'type': ['integer', 'string']}, 'logprobs': {'type': 'boolean'},
                   'topLogprobs': {'type': 'integer', 'minimum': 0, 'maximum': 20}},
    'required': ['hostId', 'model'], 'additionalProperties': False}
CONVERSE = {
    'type': 'object',
    'properties': {'prompt': {'type': 'string', 'minLength': 1},
                   'participants': {'type': 'array', 'minItems': 2, 'maxItems': 2, 'items': _PARTICIPANT},
                   'rounds': {'type': 'integer', 'minimum': 1, 'maximum': 100}},
    'required': ['prompt', 'participants', 'rounds'],
    'additionalProperties': False,
}


def label(participant):
    """A participant as the person reads it: Model A or Model B."""
    return _('Model A') if participant == 0 else _('Model B')


# The checks.

def validate_participants(context, participants, cancel, led=None):
    """Resolve two RequestSettings to their hosts; return them with their connections. ValueError (ProviderError
    for a host's address that is not one, or a host that cannot say) says what has to change first. `led` is as
    `comparison.check_targets` has it.

    Asks each host for its models, so it is called off the main loop; RequestCancelled once `cancel` is."""
    if len(participants) != 2:
        raise ValueError(_('Choose two participants.'))
    resolved, connections = [], []
    for settings in participants:
        if cancel.is_cancelled():
            raise RequestCancelled()
        target, wire = settings.target, settings.wire
        host = context.storage.get_host(target.host_id) if target else None
        if host is None or not target.model:
            raise ValueError(_('Select an available model before sending.'))
        refused = led(host, target.model) if led is not None else None
        if refused is not None:
            raise NotAgreed(refused)
        destination = validate_url(host['hostname'])
        # As the window was given the address: without a user or password in it.
        if target.url and public_url(target.url) != public_url(destination):
            raise ValueError(_('A participant’s server address changed. Restore the host or use Run Again.'))
        connection = context.connection(host)
        models = dict(context.services.catalog.models(connection, cancel))
        if target.model not in models:
            raise ValueError(_('Selected model is no longer available.'))
        details = models[target.model]
        if details is None:
            try:
                details = context.services.catalog.details(connection, target.model, cancel)
            except RequestCancelled:
                raise
            except ProviderError:
                details = None
        caps = (details or {}).get('capabilities')
        if caps is not None:
            if 'embedding' in caps and 'completion' not in caps:
                raise ValueError(_('Embedding models cannot join a conversation.'))
            if 'decision' in caps and 'completion' not in caps:
                raise ValueError(_('Decision models cannot generate text.'))
            if wire.thinking not in (None, False) and 'thinking' not in caps:
                raise ValueError(_('A participant does not support the selected thinking option.'))
        family = (details or {}).get('details', {}).get('family', '').replace('-', '').lower()
        if family == 'gptoss' and wire.thinking not in (None, 'low', 'medium', 'high'):
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        levels = (details or {}).get('thinking_levels')
        if levels is not None and wire.thinking is not None and wire.thinking not in levels:
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        connection.check(replace(wire, format=None, tools=None), host, target.model, details)
        resolved.append(replace(settings, endpoint='chat',
                                target=replace(target, url=destination, host_name=host.get('name')),
                                wire=replace(wire, format=None, tools=None)))
        connections.append(connection)
    return resolved, connections


def check_prompt(prompt, rounds):
    """What the tab checks before it asks any host: ValueError saying what is missing."""
    if not prompt.strip() or type(rounds) is not int or not 1 <= rounds <= 100:
        raise ValueError(_('Enter an opening prompt and choose 1–100 rounds.'))


# The request.

def participant_record(settings, name=None):
    """One participant of a record: its target and what it is sent, from a RequestSettings; no format, tools or
    sources, which a conversation never sends."""
    wire = settings.wire
    fields = {'target': rec.target(settings.target.host_id, settings.target.model), 'name': name,
              'system': wire.system or None, 'thinking': wire.thinking,
              'options': copy.deepcopy(wire.options) or None, 'keepAlive': wire.keep_alive,
              'logprobs': True if wire.logprobs else None,
              'topLogprobs': wire.top_logprobs if wire.logprobs else None}
    return {key: value for key, value in fields.items() if value is not None}


def request_record(participants, rounds, editor=None):
    """The request record of a conversation of `rounds` rounds between two RequestSettings; `editor` is what the
    tab's set-up held (its draft), for Run Again."""
    return rec.request_record('conversation', participants=[participant_record(p) for p in participants],
                              rounds=rounds, editor=copy.deepcopy(editor) if editor else None)


def participants_of(record):
    """The record's participants as RequestSettings, with no host resolved."""
    made = []
    for participant in record.get('participants') or []:
        target = participant['target']
        wire = WireOptions(options=copy.deepcopy(participant.get('options') or {}), system=participant.get('system'),
                           thinking=participant.get('thinking'), keep_alive=participant.get('keepAlive'),
                           logprobs=bool(participant.get('logprobs')), top_logprobs=participant.get('topLogprobs'))
        made.append(RequestSettings(ModelTarget(target['hostId'], None, target['model']), wire, ViewState()))
    return made


def names_of(record):
    return [participant.get('name') or NAMES[index] for index, participant in
            enumerate(record.get('participants') or [])]


def request_message(prompt, context_id=None, message_id=None, draft=None, project_id=None):
    """The message that opens a conversation; `draft` is the (id, revision) of the draft it was written in,
    `project_id` the project the session it makes is put in."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(prompt)], context_id=context_id,
                       metadata=rec.start_metadata(draft, project_id=project_id))


def send_params(participants, rounds, prompt, context_id=None, draft=None, editor=None, project_id=None):
    """`SendMessage` params that start a conversation in the session `context_id`, or in a new one; the run
    consumes the draft (id, revision) `draft` names."""
    return rec.send_params(request_message(prompt, context_id, draft=draft, project_id=project_id),
                           request_record(participants, rounds, editor))


def steer_params(task_id, context_id, text):
    """`SendMessage` params that tell a working conversation something: both participants are given it, as the
    user's, from the next turn."""
    return rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)],
                                       context_id=context_id, task_id=task_id))


def request_from_arguments(arguments, context_id=None):
    """The `SendMessage` params a call starts a conversation with: `prompt`, `rounds`, and two `participants`
    (`hostId`, `model`, and what each is sent). Arguments the schema or the record refuses raise
    `records.InvalidRequest`; participants the hosts refuse are refused when the run asks them."""
    try:
        jsonschema.validate(arguments, CONVERSE)
    except jsonschema.ValidationError as exc:
        raise rec.InvalidRequest(f'converse: {exc.message}', tuple(exc.absolute_path)) from None
    participants = []
    for given in arguments['participants']:
        participant = {key: copy.deepcopy(value) for key, value in given.items() if key not in ('hostId', 'model')}
        participants.append({'target': rec.target(given['hostId'], given['model']), **participant})
    record = rec.check_request({'kind': 'conversation', 'participants': participants, 'rounds': arguments['rounds']})
    ConversationKind.check_record(record)
    return rec.send_params(request_message(arguments['prompt'], context_id), record)


# What has been said, and what each participant is sent.

def _node(node):
    """(kind, fields, children, id) of a reader's item, or of a tree of plain values a reader gives: what is read
    here reads either, and copies neither."""
    if isinstance(node, dict):
        return node['kind'], node['fields'], node['children'], node['id']
    return node.kind, node.fields, node.children, node.id


def _walk(node):
    """Every item inside `node`, in order, each before what it holds."""
    stack = list(reversed(_node(node)[2]))
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(_node(item)[2]))


def _ours(fields):
    return (fields.get('metadata') or {}).get(ev.TUREEN) or {}


def continues(node):
    """The run a conversation run continues, by its record (`continues`); None for one that began afresh."""
    return (_node(node)[1].get('request') or {}).get('continues')


def said_of(tree):
    """What a run's tree says was said, in order: the opening prompt and what the person sent it
    (`{'role': 'user', 'text', 'opening'}`), and each turn's answer (`{'role': 'turn', 'turn', 'participant',
    'attempt', 'status', 'text', 'usage'}`; `status` None for one left open, stopped or cut off).

    A run that continues an earlier one began with a message asking it to go on, which is not said to anyone:
    it is left out, and nothing in it opens the conversation."""
    said: list = []
    continued = skip = bool(continues(tree))
    for item in _walk(tree):
        kind, fields, _children, _id = _node(item)
        if kind != rd.MESSAGE:
            continue
        if fields['role'] == 'user':
            if skip:
                skip = False
                continue
            said.append({'role': 'user', 'text': fields.get('text') or '', 'opening': not said and not continued})
            continue
        ours = _ours(fields)
        if 'turn' not in ours:
            continue
        said.append({'role': 'turn', 'turn': ours['turn'], 'participant': ours.get('participant', ours['turn'] % 2),
                     'attempt': ours.get('attempt', 1), 'status': ours.get('status'), 'text': fields.get('text') or '',
                     'usage': ours.get('usage')})
    return said


def conversation_messages(said, participant, system=None, carried=None):
    """The chat messages `participant` (0 or 1) is sent for its next turn: its system prompt; the opening prompt
    if it is the first participant; each completed turn, its own as the assistant's and the other's as the
    user's; what the person sent, as the user's. Failed and unfinished turns are left out. Its own turns take with
    them what they carried for its provider (`carried`: {(turn, attempt): parts}, `carried_of`), for
    `providers.carried_for` to decide what is sent."""
    messages = [{'role': 'system', 'content': system}] if system else []
    for entry in said:
        if entry['role'] == 'user':
            if not entry['opening'] or participant == 0:
                messages.append({'role': 'user', 'content': entry['text']})
        elif entry['status'] == 'complete':
            own = entry['participant'] == participant
            message = {'role': 'assistant' if own else 'user', 'content': entry['text']}
            parts = (carried or {}).get((entry['turn'], entry['attempt'])) if own else None
            if parts:
                message['carried'] = copy.deepcopy(parts)
            messages.append(message)
    return messages


def carried_of(history):
    """What the run's own turns carried for their provider, from its log (`history`, (sequence, event) in order):
    {(turn, attempt): [parts as `chat_run.context_of` gives them]}. An earlier conversation's turns, read back from
    its tree, carry nothing: what they carried is left out."""
    turns: dict = {}
    found: dict = {}
    for _sequence, event in history:
        if event.get('subagentRunId'):
            continue
        if event['type'] == ev.TEXT_MESSAGE_START:
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            if 'turn' in ours:
                turns[event['messageId']] = (ours['turn'], ours.get('attempt', 1))
        elif event['type'] == ev.REASONING_ENCRYPTED_VALUE and event['entityId'] in turns:
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            part = {'value': event['encryptedValue'], 'provider': ours.get('provider'), 'hostId': ours.get('hostId'),
                    'model': ours.get('model'), 'summarised': False}
            if isinstance(ours.get('encryptedValueType'), str):
                part['type'] = ours['encryptedValueType']
            found.setdefault(turns[event['entityId']], []).append(part)
    return found


def next_turn(said):
    """The turn to answer next (from 0), and its attempt: one more than the attempts it had."""
    complete = [entry for entry in said if entry['role'] == 'turn' and entry['status'] == 'complete']
    turn = len(complete)
    attempts = [entry['attempt'] for entry in said if entry['role'] == 'turn' and entry['turn'] == turn]
    return turn, max(attempts, default=0) + 1


def total_usage(usages):
    """Token usages (one entry each, or None) summed for each provider and model, in the order first seen; None
    with none."""
    return ev.add_usage(*([usage] for usage in usages if usage))


def _usage(provider, model, metrics):
    """A turn's token usage, from the counts its host gave on its last chunk; None without them."""
    counted = [metrics.get(name) for name in ('prompt_eval_count', 'eval_count', 'prompt_eval_cached_count',
                                              'prompt_eval_cache_write_count')]
    counted = [value if type(value) is int and value >= 0 else None for value in counted]
    if counted[0] is None and counted[1] is None:
        return None
    cached, written = (value if value is not None and counted[0] is not None and value <= counted[0] else None
                       for value in counted[2:])
    # The two parts are disjoint: a written count that does not fit beside the cached one is left out.
    if written is not None and (cached or 0) + written > counted[0]:
        written = None
    return ev.token_usage(provider, model, counted[0], counted[1], cached_input_tokens=cached,
                          cache_write_input_tokens=written)


def _piece(chunk):
    """What one chunk of a chat stream adds: (content, thinking, logprobs, what it carries for its provider: the parts
    of `carried` that go with no call, as a turn that calls is no answer); a chunk saying an error raises."""
    if 'error' in chunk:
        raise ProviderError(str(chunk['error']))
    message = chunk.get('message') or {}
    content = message.get('content') or chunk.get('response', '')
    thinking = message.get('thinking') or chunk.get('thinking', '')
    logprobs = chunk.get('logprobs') or message.get('logprobs')
    carried = message.get('carried')
    return content, thinking, logprobs, [copy.deepcopy(part) for part in (carried if isinstance(carried, list) else ())
                                         if isinstance(part, dict)
                                         and isinstance(part.get('value'), str) and part.get('call') is None]


# The run.

class _Turn:
    """One answer being written: what it has open, its text, and its times. What it carries for its provider is
    written on its answer as it ends, with who made it (`maker`: the host's id, its type, the model), where the host
    gave the answer whole (`whole`, its stream ended); an answer that failed as it streamed writes none."""

    def __init__(self, context, number, participant, attempt, name):
        self.context, self.number, self.participant, self.attempt, self.name = context, number, participant, attempt, name
        self.maker = None
        self.carried: list = []
        self.whole = False
        self.step = f'turn-{number + 1}'
        self.message = self.reasoning = None
        self.text = ''
        self.thought = ''
        self.calls: list = []  # the host's calls on its last chunk: a turn that made any gave no usable answer
        self.logprobs: list = []
        self.started = time.monotonic()
        self.first = None

    def write(self, content, thinking, logprobs, carried=()):
        """One chunk's text and reasoning: reasoning opens with the first thinking and closes with the answer."""
        context = self.context
        self.carried.extend(carried)
        if (content or thinking) and self.first is None:
            self.first = time.monotonic() - self.started
        if thinking:
            self.reasoning = self.reasoning or context.reasoning()
            self.reasoning.write(thinking)
            self.thought += thinking
        if content:
            if self.reasoning is not None:
                self.reasoning.end()
                self.reasoning = None
            self._open().write(content)
            self.text += content
        if logprobs:
            self.logprobs.extend(logprobs if isinstance(logprobs, list) else [logprobs])

    def _open(self):
        if self.message is None:
            self.message = self.context.text(name=self.name, metadata=ev.tureen_metadata(
                participant=self.participant, turn=self.number, attempt=self.attempt))
        return self.message

    def end(self, status, **metadata):
        """Close what is open, the message with how the turn ended, and the step."""
        if self.reasoning is not None:
            self.reasoning.end()
            self.reasoning = None
        message = self._open()
        if self.maker is not None and self.carried and self.whole:
            message.flush()
            host_id, kind, model = self.maker
            for part in self.carried:
                kind_of = part.get('type') if isinstance(part.get('type'), str) else None
                self.context.emit(ev.reasoning_encrypted_value('message', message.id, part['value'],
                                                               metadata=ev.carried_metadata(kind, host_id, model,
                                                                                            kind_of)))
        message.end(metadata=ev.tureen_metadata(
            participant=self.participant, turn=self.number, attempt=self.attempt, status=status,
            firstTokenSeconds=self.first, elapsedSeconds=time.monotonic() - self.started,
            logprobs=self.logprobs or None, **metadata))
        self.context.emit(ev.step_finished(self.step))


class ConversationKind(RunKind):
    """Two participants answering in turn for `rounds` rounds, each turn a step `turn-N` holding the answer, its
    reasoning, and how it ended. Between turns the run takes what the person sent it and may pause. A turn that
    fails, or a host that cannot be reached when the run carries on, ends the stretch asking to retry; a stop
    keeps what was said.

    A run whose message names an earlier conversation of its session in `referenceTaskIds` continues it: what
    was said there (and in what that one continued) is read back, and the turns go on from the next one not
    answered. Each stretch tells what its own turns used.

    Constructed with the application's context, for its hosts, providers, model claims and catalogue."""
    name = 'conversation'

    def __init__(self, context):
        self.app = context

    @staticmethod
    def check_record(record):
        for index, participant in enumerate(record['participants']):
            for key in ('tools', 'format', 'knowledge'):
                if key in participant:
                    raise rec.InvalidRequest(f'participants/{index}/{key}: a conversation sends no {key}',
                                             ('participants', index, key))

    def check(self, record):
        self.check_record(record)

    def run(self, context):
        record = context.request
        # An answer that abandons the question (a pause's, a retry's) ends the conversation, as a stop would.
        if any(entry.get('status') == ev.CANCELLED for entry in context.resume):
            return context.cancelled()
        try:
            said = earlier_said(context)
        except KeyError:
            return context.fail(_('Conversation no longer exists.'))
        said += said_of(context.tree())
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        try:
            participants, connections = validate_participants(self.app, participants_of(record), cancel, context.led)
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled')
        except (ValueError, ProviderError) as exc:
            error = str(exc) or _('Error occurred.')
            # A model that is not what the run was sent for is asked about as the conversation is continued, never here.
            if context.first and not record.get('continues') or isinstance(exc, NotAgreed):
                return context.fail(error)
            # Once the conversation has begun, a host that cannot be had now is asked again, as a failed turn is.
            return self._retry(context, said, error)
        # Each participant with the context size its model was given, and the context its estimates warn against.
        sized = [self._sized(context, settings, connection, cancel) for settings, connection in zip(participants, connections)]
        names = names_of(record)
        usages: list = []  # what this stretch's turns used
        while True:
            self._steered(context, said)
            number, attempt = next_turn(said)
            if number >= 2 * record['rounds']:
                return context.finish(usage=total_usage(usages))
            try:
                context.safe_point()
            except Paused:
                self._steered(context, said)
                raise
            participant = number % 2
            turn = _Turn(context, number, participant, attempt, names[participant])
            settings, window = sized[participant]
            entry, error = self._turn(context, turn, said, settings, connections[participant], cancel, usages,
                                      window)
            said.append(entry)
            usages.append(entry['usage'])
            if error is not None:
                return self._retry(context, said, error)

    def _sized(self, context, settings, connection, cancel) -> tuple:
        model = settings.target.model
        details = self.app.services.catalog.cached_details(connection, model)
        wire, sizes = with_sizes(self.app, connection, model, details, settings.wire, context.settings, cancel)
        return replace(settings, wire=wire), window_of(connection, details, wire, sizes)

    @staticmethod
    def _steered(context, said):
        """Take what the person sent the run: written into the log here, and said to both from the next turn."""
        for message in context.steering():
            said.append({'role': 'user', 'opening': False,
                         'text': ''.join(part.get('text', '') for part in message['parts'])})

    def _retry(self, context, said, error):
        self._steered(context, said)
        retry = ev.permission_option(RETRY, _('Retry turn'), ev.ALLOW_ONCE)
        return context.ask([context.interrupt(ev.PAUSED, error, options=[retry], expires=False)])

    def _turn(self, context, turn, said, settings, connection, cancel, usages, window):
        """Ask one participant and write its answer under the turn's step. Returns what was said, and the error
        a failed turn ended with. A stop ends here at once, the engine closing what is open with the text so far;
        what an answer whose last chunk came cost is the run's before its end is written, and the answer is
        written whole, whichever stop comes with it."""
        wire, model = settings.wire, settings.target.model
        turn.maker = (connection.host_id, connection.kind, model)
        messages = carried_for(conversation_messages(said, turn.participant, wire.system, carried_of(context.history())),
                               connection.capabilities, connection.host_id, connection.kind, model)
        estimate = estimate_context(messages, wire, capacity=window.limit, source=window.source,
                                    near=near_share(context.settings))
        context.emit(ev.step_started(turn.step))
        done = None
        try:
            if cancel.is_cancelled():
                raise RequestCancelled()
            with self.app.services.models.using(connection, model):
                for chunk in connection.chat(model=model, messages=copy.deepcopy(messages), cancellable=cancel,
                                             **wire.provider_args()):
                    # A chunk is taken before a stop is looked at: one that comes with the last keeps the answer.
                    piece = _piece(chunk)
                    if chunk.get('done'):
                        done = chunk
                        break
                    turn.write(*piece)
                    if cancel.is_cancelled():
                        raise RequestCancelled()
                else:
                    raise ProviderError(_('Response ended before completion.'))
        except RequestCancelled:
            context.check()
            raise Stopped() from None
        except Stopped:
            raise
        except Exception as exc:
            error = str(exc) or _('Error occurred.')
            turn.end('failed', error=error, contextEstimate=estimate)
            return dict(role='turn', turn=turn.number, participant=turn.participant, attempt=turn.attempt,
                        status='failed', text=turn.text, usage=None), error
        metrics = {key: done[key] for key in METRIC_KEYS if key in done and key != 'done_reason'}
        usage = _usage(connection.kind, model, metrics)
        # What it cost is the stretch's at once, before the hold is taken: a stop that comes first, or one that
        # waits for the hold, keeps it.
        context.spent(total_usage([*usages, usage]))
        turn.whole = True
        with context.holding():
            turn.write(*piece)
            turn.calls = (done.get('message') or {}).get('tool_calls') or []
            refused: Optional[str] = None
            # Reasoning alone, cut off at its length, fails as any turn with no answer, its words saying why.
            cutting = cut_reasoning(turn, done)
            if cutting is not None:
                refused = cut_reasoning_words((wire.options or {}).get('num_predict'), cutting)
            elif not turn.text.strip() or turn.calls:
                refused = _('The model returned no usable text answer. Retry this turn.')
            turn.end('failed' if refused else 'complete', error=refused, metrics=metrics or None, usage=usage,
                     doneReason=done.get('done_reason'), contextEstimate=estimate)
        return dict(role='turn', turn=turn.number, participant=turn.participant, attempt=turn.attempt,
                    status='failed' if refused else 'complete', text=turn.text, usage=usage), refused


def earlier_said(context):
    """What was said in the conversations a run continues, oldest first: the run its record `continues` (which
    its message names in `referenceTaskIds`), the one that one continues, and so on. KeyError for one that is
    not an ended conversation of the session."""
    chain: list = []
    seen = {context.task_id}
    earlier = context.request.get('continues')
    if earlier is not None and earlier not in context.references():
        raise KeyError(earlier)
    while earlier is not None:
        found = context.referenced(earlier)
        if found['kind'] != 'conversation' or found['taskId'] in seen or found['state'] not in ENDED:
            raise KeyError(earlier)
        seen.add(found['taskId'])
        chain.insert(0, found['tree'])
        earlier = (found['request'] or {}).get('continues')
    said: list = []
    for tree in chain:
        said += said_of(tree)
    return said


# What a conversation that ended may be continued from.
ENDED = (rec.COMPLETED, rec.CANCELED, rec.FAILED)


def continue_params(record, task_id, context_id, text):
    """`SendMessage` params that continue the ended conversation `task_id` in its session: a new run with its
    record, which `continues` it, and a message naming it in `referenceTaskIds`; `text` is what the person is
    shown it asked (said to no model)."""
    kept = {key: copy.deepcopy(value) for key, value in record.items() if key in ('participants', 'rounds', 'editor')}
    return rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id,
                                       reference_task_ids=[task_id]),
                           rec.request_record('conversation', continues=task_id, **kept))


# A run, read back from its events.

STATUS = {rd.FINISHED_STATE: 'complete', rd.CANCELLED: 'stopped', rd.FAILED: 'failed', rd.REJECTED: 'failed',
          rd.WAITING: 'paused'}


def began(node):
    """Whether a run began: a stretch of it started. One refused before it began did not: it is no part of the
    conversation."""
    return any(_node(child)[1].get('runId') for child in _node(node)[2])


def _status(fields):
    status = STATUS.get(fields['state'], 'running')
    if (status == 'failed' and fields.get('code') == 'interrupted') or fields.get('truncated'):
        status = 'interrupted'
    return status


def _asked(node):
    """The interrupt a run waits on, if it does: its item's fields."""
    asked = [fields for kind, fields, _c, _i in map(_node, _walk(node)) if kind == rd.INTERRUPT and fields['state'] == rd.OPEN]
    return asked[-1] if asked else None


def status_of(chain):
    """What a conversation's controls need, read from its runs in order (reader items or trees: the first that
    began, then each that continued it) and copying no turn: `id` the last run's, its `status`, whether it waits
    to `retry` a turn and on which `interrupt`, `next_turn` and its `attempt`, `rounds`, the last run's `record`,
    `prompt` the opening prompt, `usage` what every run used, and whether it may be `continued`."""
    last = _node(chain[-1])[1]
    record = last.get('request') or {}
    said: list = []
    for node in chain:
        said += said_of(node)
    number, attempt = next_turn(said)
    status = _status(last)
    asked = _asked(chain[-1]) if status == 'paused' else None
    rounds = record.get('rounds', 0)
    opening = next((entry['text'] for entry in said if entry['role'] == 'user' and entry['opening']), '')
    return dict(id=last['taskId'], status=status, retry=bool(asked and asked.get('options')),
                interrupt=asked['interruptId'] if asked else None,
                reason=asked.get('message') if asked else None, next_turn=number, attempt=attempt, rounds=rounds,
                record=record, prompt=opening, usage=ev.add_usage(*(_node(node)[1].get('usage') for node in chain)),
                error=last.get('error') if status in ('failed', 'interrupted') else None,
                continued=status in ('stopped', 'failed', 'interrupted') and number < 2 * rounds)


def _turn_of(step):
    """One turn as the view and export show it, from its step's item."""
    message = rd.find(step, rd.MESSAGE, role='assistant')
    fields = (message or {}).get('fields', {})
    ours = _ours(fields)
    name = step['fields'].get('name') or ''
    number = ours.get('turn', int(name.rpartition('-')[2]) - 1 if name.rpartition('-')[2].isdigit() else 0)
    status = ours.get('status') or ('running' if fields.get('open') or step['fields'].get('open') else 'stopped')
    return dict(turn=number, participant=ours.get('participant', number % 2), attempt=ours.get('attempt', 1),
                status=status, name=fields.get('name'), text=fields.get('text', ''),
                thinking=''.join(found['fields'].get('text', '') for found in rd.find_all(step, rd.REASONING)),
                error=ours.get('error'), metrics=copy.deepcopy(ours.get('metrics')), usage=copy.deepcopy(ours.get('usage')),
                first_token_seconds=ours.get('firstTokenSeconds'), elapsed_seconds=ours.get('elapsedSeconds'),
                done_reason=ours.get('doneReason'), context_estimate=copy.deepcopy(ours.get('contextEstimate')),
                logprobs=copy.deepcopy(ours.get('logprobs') or []),
                message_id=message['id'].rpartition(rd.MESSAGE + ':')[2] if message else None)


def _said_in_order(tree):
    """What a run's tree holds, in the order it was said: ('user', id, text) for what the person said (the
    message a continuing run began with left out) and ('turn', the turn) for each answer."""
    made: list = []
    skip = bool(continues(tree))
    for stretch in tree['children']:
        for item in stretch['children']:
            if item['kind'] == rd.MESSAGE and item['fields']['role'] == 'user':
                if skip:
                    skip = False
                    continue
                made.append(('user', item['id'].rpartition(rd.MESSAGE + ':')[2], item['fields'].get('text', '')))
            elif item['kind'] == rd.STEP:
                made.append(('turn', _turn_of(item)))
    return made


def run_from_tree(tree, position=0):
    """A conversation run as its view and its export show it, from a reader's tree of the run. One that continued
    an earlier one (`continues`) began with a message asking it to go on, which is none of what it says.

    `status` is running, paused (waiting; `retry` when for a failed turn), complete, stopped, failed or
    interrupted; `turns` each answer in order, failed ones included; `messages` the ids of what the person sent
    (the opening prompt first, unless `continued`); `next_turn` the turn the run answers next, of those it
    holds."""
    fields = tree['fields']
    record = fields.get('request') or {}
    status = _status(fields)
    continued = bool(continues(tree))
    said = _said_in_order(tree)
    turns = [one[1] for one in said if one[0] == 'turn']
    users = [(one[1], one[2]) for one in said if one[0] == 'user']
    number, attempt = next_turn(said_of(tree))
    asked = _asked(tree) if status == 'paused' else None
    opening = users[0][1] if users and not continued else ''
    return dict(id=fields['taskId'], position=position, status=status, continues=continues(tree),
                retry=bool(asked and asked.get('options')), prompt=opening,
                record=copy.deepcopy(record), rounds=record.get('rounds', 0), names=names_of(record),
                participants=participants_of(record), turns=turns, next_turn=number, attempt=attempt,
                steered=[text for _uid, text in (users if continued else users[1:])],
                messages=[uid for uid, _text in users],
                usage=copy.deepcopy(fields.get('usage') or []),
                error=fields.get('error') if status in ('failed', 'interrupted') else None,
                interrupt=asked['interruptId'] if asked else None)


def snapshot(session, runs, read_artifact=None, host_name=lambda host_id: None):
    """What export writes of a conversation session: its title, the last run's rounds, participants and status,
    what its runs used added up, and everything said in the order it was said: each opening prompt, what the
    person sent the runs, and each turn, failed attempts and cut turns included. A run that continues an earlier
    one goes on from it; one refused before it began is none of it. `runs` are the session's runs as
    `read_session` gives them."""
    messages, made = [], []
    trees = [reader.tree() for reader in rd.SessionReader.fold(runs)]
    for position, tree in enumerate(tree for tree in trees if began(tree)):
        run = run_from_tree(tree, position)
        made.append(run)
        for entry in _said_in_order(tree):
            if entry[0] == 'user':
                messages.append(dict(uid=entry[1], role='user', content=entry[2]))
                continue
            turn = entry[1]
            settings = run['participants'][turn['participant']]
            target = replace(settings.target, host_name=host_name(settings.target.host_id))
            metadata = {'status': turn['status']}
            for key in ('error', 'metrics', 'first_token_seconds', 'elapsed_seconds', 'done_reason', 'context_estimate'):
                if turn[key] is not None:
                    metadata[key] = copy.deepcopy(turn[key])
            messages.append(dict(uid=turn['message_id'], role='assistant', model=target.model, content=turn['text'],
                                 thinking_content=turn['thinking'], turn=turn['turn'], participant=turn['participant'],
                                 attempt=turn['attempt'], api_details=replace(settings, target=target).api_details(),
                                 response_metadata=metadata))
    last = made[-1] if made else None
    participants = []
    for settings in (last['participants'] if last else []):
        stored = settings.to_stored(sparse=True)
        stored['host'] = host_name(settings.target.host_id) or settings.target.host_id
        participants.append(stored)
    return dict(id=session['id'], title=session['title'], kind='conversation', created_at=session['created_at'],
                updated_at=session['updated_at'], system=None,
                options=dict(rounds=last['rounds'] if last else 0, participants=participants),
                run=dict(status=last['status'] if last else 'complete',
                         usage=ev.add_usage(*(run['usage'] for run in made)) or []),
                messages=messages,
                conversations=[dict(id=run['id'], position=run['position'], status=run['status'], error=run['error'],
                           usage=run['usage']) for run in made])
