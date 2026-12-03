"""An agent's run: one model, the orchestrator, asked again and again with Tureen's tools until it answers. The
system prompt and the kind; no widgets. What a client sends to start one is `agent.request`'s.

One stretch is conductor.md's loop. A later stretch first takes up what the executor left waiting
(`Executor.resume`); then, for as long as the model calls tools: the messages are built from the log (`chat_run`'s
context: nothing is kept between stretches, an approval's answer included), the model is asked with the run's tools
switched on, and its calls go to the executor as one round (`Executor.run_calls`), which checks them: a call that cannot be
read, names no tool or does not fit one is settled with an error the model reads. The run completes when a reply
calls nothing, waits when the executor or the turn limit asks, and fails when a request fails twice running.

The run's tools, its preset and the editable part of its system prompt are fixed as it starts, in its own record
(`AgentKind.fill`): the request's, else the session's settings', else the preset's (`presets`). The model is offered
the tools switched on; every other registered tool is in the executor's set switched off, so a call to one is refused
in words the model reads (`policy.SWITCHED_OFF`), whatever it was offered, and a name no tool has is unknown.

A turn is one request of the model, with the round of calls its reply made, and a step of the run (`turn N`). Every
request is one: asking again after a failed request, after a reply of reasoning alone, and the nudge after an empty
one each make a new turn, checked against the limit before it is sent. The turns are counted from the steps in the
log, so the count holds across stretches and a restart. A turn whose round waited on a question goes on in the next
stretch under the same step's name, so a turn's step may be in two stretches (one in each, never empty). At
`limits.max_turns` the executor asks to allow more, as it does for tool calls (`Executor.turn_limit`); with nobody to
ask, or no answer, the run completes with the limit named.

What the next request is to do is read from the log, so a question between two requests changes nothing: how many
requests in a row have failed (a failed reply's end), and what the last reply that did not fail asks of the next (its
end's `again`: `reasoned`, asked again once, or `empty`, nudged once). A reply of this run that ended failed is never
sent back to the model, though it is kept in the log.

Small models (architecture.md, "Small local models"): a reply of reasoning alone is asked again once, and one with
nothing at all is nudged once, told to use a tool or answer, before either is a failure.

Between turns, after a round's results and before the next request, is the run's safe point. There the messages sent
to the working run are taken (`RunContext.steering`: the engine writes each into the log as the user's, so the next
request holds it), a pause asked is taken (the stretch ends with a `tureen:paused` interrupt, and an answer carries the
run on from the log; one that walks away stops it), and the log is read for a loop that is stuck (`agent.stuck`): such
a run completes as one at a limit nobody raised does, its last reply its answer, with `stuck` naming the rule. The
messages are taken before every end the kind writes, so one taken is in the log; one that came while the answer was
said is answered by another turn instead.
"""
from gettext import gettext as _
import time
from typing import Optional

from gi.repository import Gio

from ..chat_run import (COMPLETE, FAILED, NOTE, Spent, agui_tools, ask_model, asking, chat_title, check_target, close,
                        context_of, encoder, exported_runs, prepare, reply_figures, round_end, said_nothing,
                        transcript)
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.run import Fail, Paused, RunKind
from ..providers import ProviderError, RequestCancelled
from ..records import WireOptions
from ..settings_registry import DEFAULT_AGENT_PROMPT
from ..settings_store import ORCHESTRATOR
from ..tools import target as targets
from ..tools.executor import spent_by
from ..tools.types import Caller
from . import presets
from . import stuck as stuck_loops
from .request import KIND, request_message, request_record, send_params

# The name of a turn's step, and its number in it.
TURN = 'turn'
# What a model reads after a reply with nothing in it (conductor.md, "How a turn ends").
NUDGE = 'Your last reply was empty. Use a tool, or answer.'
# How many requests in a row may fail before the run does.
TRIES = 2
# What a reply's end says the next request is to do (`again`): ask again after reasoning alone, or nudge.
AGAIN, REASONED, EMPTY = 'again', 'reasoned', 'empty'


# The system prompt: the part Tureen writes, which a person cannot change, then theirs.

RULES = """You work through tools.
- Call a tool by its name, with its arguments as a JSON object that fits its parameters.
- A call that cannot be read, names no tool you have, or has arguments that do not fit comes back as an error. Read \
the error and correct the call; do not send the same call again.
- A call may be refused, or wait for the user's approval. A refusal says why; do not try to get around it.
- When you are done, answer in plain text and call no tool.

What a tool makes is kept under a handle its result names, such as text#1 or image#2. To use it in a later call, \
write {{text#1}} inside a text argument, and the text is put in its place, or give {"ref": "image#2"} as an \
argument's value to pass the file itself. A path reaches into a result: {{decision#3.answers.age_fit.answer}}."""


def _model(host: Optional[str], model: Optional[str]) -> str:
    if host is None:
        return 'any model on any host'
    if model is None:
        return f'any model on {host}'
    return f'{model} on {host}'


def system_prompt(editable: str, roles: list, allowed: list) -> str:
    """The orchestrator's system prompt: the rules of tools and handles, the roles with the model each is bound to,
    the models a call may name, then `editable`. `roles` are (name, kind, (host, model) or None); `allowed` are
    (host or None, model or None), None for any. Words a model reads: English."""
    lines = [RULES, '', 'Roles: a tool that asks a model takes a role, and uses the model bound to it.']
    for name, kind, bound in roles:
        lines.append(f'- {name} ({kind}): ' + (_model(*bound) if bound else 'bound to no model'))
    lines += ['', 'A tool also takes a model by name, as {"model": {"host": ..., "name": ...}}. You may name '
              + (', '.join(_model(host, model) for host, model in allowed) if allowed else 'no model') + '.']
    if editable.strip():
        lines += ['', editable.strip()]
    return '\n'.join(lines)


def turn_of(name) -> int:
    """The number of a turn's step from its name, 0 for a step that is no turn's."""
    head, _space, number = str(name or '').partition(' ')
    return int(number) if head == TURN and number.isdigit() else 0


def turns(context) -> int:
    """How many turns the run has made: the last turn's number among its steps."""
    return max((turn_of(event.get('stepName')) for _s, event in context.history()
                if event['type'] == ev.STEP_STARTED and not event.get('subagentRunId')), default=0)


def _ours(item: dict) -> dict:
    return (item.get('metadata') or {}).get(ev.TUREEN) or {}


def replies(context) -> list:
    """The run's replies in the order they began, each as (message id, Tureen's metadata on its end: `status`,
    `again`, ...)."""
    started, ended = [], {}
    for _s, event in context.history():
        if event.get('subagentRunId'):
            continue
        if event['type'] == ev.TEXT_MESSAGE_START and event.get('role') != 'user':
            started.append(event['messageId'])
        elif event['type'] == ev.TEXT_MESSAGE_END:
            ended[event['messageId']] = _ours(event)
    return [(message_id, ended.get(message_id, {})) for message_id in started]


def state(context) -> tuple:
    """What the next request is to do, from the log: (how many requests in a row have failed, what the last reply
    that did not fail asks of the next (`again`), the ids of the run's replies that failed)."""
    found = replies(context)
    failed = 0
    for _id, ours in reversed(found):
        if ours.get('status') != FAILED:
            break
        failed += 1
    again = next((ours.get(AGAIN) for _id, ours in reversed(found) if ours.get('status') != FAILED), None)
    return failed, again, {message_id for message_id, ours in found if ours.get('status') == FAILED}


def _said_last(context) -> str:
    """The text of the run's last reply that did not fail and said something: a reply that only called tools is
    passed over for the one before it. Empty when no reply of the run said anything."""
    dropped = state(context)[2]
    found = ''
    for item in rd.find_all(context.tree(), rd.MESSAGE):
        if item['fields'].get('role') != 'user' and item['id'].rpartition(rd.MESSAGE + ':')[2] not in dropped:
            text = item['fields'].get('text')
            if isinstance(text, str) and text.strip():
                found = text
    return found


def _waits_on_calls(context) -> bool:
    """Whether the stretch before ended on a question about calls of a round: an approval, or a limit with calls
    waiting on it (the turn limit's has none)."""
    return any(item.get('toolCallId') or _ours(item).get('calls') for item in context.asked())


def _abandoned(context) -> bool:
    """Whether the answer that opened this stretch walked away from a pause: the run is then stopped."""
    paused = {item['id'] for item in context.asked() if item.get('reason') == ev.PAUSED}
    return any(entry.get('interruptId') in paused and entry.get('status') == ev.CANCELLED for entry in context.resume)


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of an agent's session: its title; the preset, the tools switched on and the editable part
    of the system prompt its last run used; and each run whose host was asked as its messages: the task and every
    message sent while it worked, each reply with its calls, and each call's result. `runs` are the session's runs as
    `read_session` gives them."""
    encoded = encoder(read_artifact)
    messages: list = []
    record: dict = {}
    for tree in exported_runs(runs):
        record = tree['fields'].get('request') or {}
        target = record.get('target')
        model = {'model': target['model']} if isinstance(target, dict) and target.get('model') else {}
        messages += transcript(tree, encoded, lambda text, thinking, metadata, model=model: dict(
            role='assistant', **model, content=text, thinking_content=thinking, response_metadata=metadata))
    found = presets.preset(record.get('preset'))
    system = record.get('system')
    if system is None:
        resolved = (record.get('settings') or {}).get(found.prompt)
        system = resolved.get('value') if isinstance(resolved, dict) else None
    return dict(id=session['id'], title=session['title'], kind=KIND, created_at=session['created_at'],
                updated_at=session['updated_at'], preset=found.name, tools=presets.names(record.get('tools')) or [],
                system=system if isinstance(system, str) else None, messages=messages)


class _Answer:
    """A turn's reply that called nothing: the run's answer, unless a message came meanwhile."""

    def __init__(self, text):
        self.text = text


class _Stretch:
    """What one stretch knows as it goes: the model, the host's name, what was spent, and whether the host has
    been asked in the run yet (`first`) and since when."""

    def __init__(self, context, target, connection, host_name, sees, tools, wire, spent):
        self.target, self.connection, self.host_name, self.tools, self.wire = target, connection, host_name, tools, wire
        self.model = target['model']
        self.caller = Caller(target['hostId'], self.model, sees)
        self.sees = sees
        self.spent = spent
        self.first = context.first
        self.asked_at: Optional[float] = None


class AgentKind(RunKind):
    """An agent's run: the orchestrator, named by the record's `target` or bound to the role `orchestrator`,
    asked with the run's tools until it answers (see the module). A message sent while it works is taken, and a
    pause, at the safe point between turns.

    Constructed with the application's context, for its hosts, providers, model claims, settings, tools and
    executor."""
    name = KIND
    steerable = True
    pausable = True

    def __init__(self, context):
        self.app = context
        db = context.storage.db
        self.settings = db.settings

    def check(self, record):
        if 'preset' in record and record['preset'] not in presets.PRESETS:
            raise rec.InvalidRequest(f"preset: {record['preset']!r} is not a preset", ('preset',))
        names = record.get('tools') or []
        if len(set(names)) != len(names):
            raise rec.InvalidRequest('tools: a tool is named more than once', ('tools',))

    def fill(self, record, session):
        """The run's preset, tools and system prompt, fixed as it starts: the request's; else, in an agent's session
        of the same preset, the session's settings' (`presets.requested`); else the preset's, its default tools (the
        system prompt is then left out, and the preset's setting is read from the run's settings)."""
        given = presets.requested(session['settings']) if session is not None and session['kind'] == KIND else {}
        name = record.get('preset') or given.get('preset') or presets.CONDUCTOR
        if given.get('preset', presets.CONDUCTOR) != name:
            given = {}
        filled = {**record, 'preset': name}
        if 'tools' not in filled:
            filled['tools'] = given['tools'] if 'tools' in given else presets.default_tools(presets.preset(name),
                                                                                           self.app.tools)
        if 'system' not in filled and 'system' in given:
            filled['system'] = given['system']
        return filled

    def refuse(self, record, settings):
        registered = set(self.app.tools.names())
        for name in record.get('tools') or []:
            if name not in registered:
                return _('There is no tool named {0}.').format(name)
        return None

    def tools(self, record):
        """The tools the run offers the model: those its record switches on."""
        return agui_tools(self._tool_set(record).wire_tools()) or None

    def title(self, record, message):
        return chat_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def _tool_set(self, record):
        """The run's set: the tools its record switches on that are registered now, and every other registered tool
        switched off. A name no longer registered is left out, and a call to it is settled as unknown."""
        registry = self.app.tools
        registered = registry.names()
        on = [name for name in presets.run_tools(record, registry) if name in registered]
        return registry.tool_set(on, off=[name for name in registered if name not in on])

    def run(self, context):
        """One stretch; what was sent to the run meanwhile is taken before it ends, so that it is in the log."""
        if _abandoned(context):
            return context.cancelled()
        outcome = self._stretch(context)
        context.steering()
        return outcome

    def _stretch(self, context):
        """The model is counted in use from here until the stretch ends, however it ends."""
        found = self._target(context)
        if isinstance(found, Fail):
            return found
        claim = None
        try:
            host = self.app.storage.get_host(found['hostId'])
            if host is not None:
                try:
                    claim = self.app.services.models.claim(self.app.connection(host), found['model'])
                except ValueError:
                    claim = None  # an address that is no address: the checks say so
            return self._run(context, found)
        finally:
            if claim is not None:
                claim.release()

    def _target(self, context):
        """The orchestrator: the record's target, or the role's binding as the run may use it; or the failure."""
        record = context.request
        if 'target' in record:
            return record['target']
        storage = self.app.storage
        try:
            host_id, model = targets.target({}, 'chat', ORCHESTRATOR, storage.get_all_hosts, self.settings,
                                            lambda name: self.app.executor.role(context, name))
        except targets.NoTarget:
            if self.app.executor.binding(context, ORCHESTRATOR) is not None:
                said = _('The model bound to the role orchestrator is not allowed here. Bind an allowed one, or name a '
                         'host and a model.')
            else:
                said = _('No model is bound to the role orchestrator. Bind one, or name a host and a model.')
            return context.fail(said, metadata=ev.tureen_metadata(asked=False) if context.first else None)
        host = storage.get_host(host_id) or {}
        return rec.target(host_id, model, host.get('name'), host.get('hostname'))

    def _wire(self, context, tools):
        record = context.request
        prompt = presets.preset(record.get('preset')).prompt
        editable = record['system'] if 'system' in record else context.settings.get(prompt, DEFAULT_AGENT_PROMPT)
        system = system_prompt(editable if isinstance(editable, str) else '', self._roles(context),
                               self._allowed(context))
        return WireOptions(system=system, thinking=record.get('thinking'), tools=tools.wire_tools() or None)

    def _host_names(self):
        return {host['id']: host.get('name') or host['id'] for host in self.app.storage.get_all_hosts()}

    def _roles(self, context):
        names = self._host_names()
        made = []
        rows = self.settings.roles()
        bindings = self.app.executor.roles(context, [row['name'] for row in rows])
        for row in rows:
            bound = bindings[row['name']]
            made.append((row['name'], row['kind'], (names.get(bound[0], bound[0]), bound[1]) if bound else None))
        return made

    def _allowed(self, context):
        names = self._host_names()
        return [(names.get(host_id, host_id) if host_id else None, model)
                for host_id, model in self.app.executor.allowed(context)]

    def _run(self, context, target):
        app = self.app
        tools = self._tool_set(context.request)
        if context.first:
            context.spent(None, ev.tureen_metadata(asked=False))  # a stop before the host is asked says so
        wire = self._wire(context, tools)
        turn = turns(context)
        spent = Spent()
        if not context.first:
            # What the executor left waiting is taken up first, before the host is asked anything: calls of a round
            # in the step of the turn whose round it is, the turn limit's question in none.
            if _waits_on_calls(context):
                with context.step(f'{TURN} {max(turn, 1)}'):
                    outcome = self._resumed(context, tools, target, spent)
            else:
                outcome = self._resumed(context, tools, target, spent)
            if outcome is not None:
                return outcome
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        attached = context.first and any('url' in part for part in (context.message or {}).get('parts', []))
        not_asked = ev.tureen_metadata(asked=False) if context.first else None
        try:
            host, connection, sees = check_target(app, target, wire, attached, cancel)
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled', metadata=not_asked)
        except (ValueError, ProviderError) as exc:
            return context.fail(str(exc) or _('Error occurred.'), metadata=not_asked)
        stretch = _Stretch(context, target, connection, host.get('name') or target['hostId'], sees, tools, wire, spent)
        while True:
            # The safe point: a pause asked is taken, and what was sent to the run, before the log is read.
            try:
                context.safe_point()
            except Paused:
                context.steering()
                raise
            context.steering()
            history = context.history()
            rule = stuck_loops.stuck(history)
            if rule is not None:
                with context.keeping():
                    return close(context, _said_last(context), stretch.spent, stuck=rule, note=stuck_loops.note(rule))
            limited = app.executor.turn_limit(context, turn)
            if limited is not None:
                if limited.ask is not None:
                    return limited.ask
                with context.keeping():
                    return close(context, _said_last(context), stretch.spent, limit=limited.limit,
                                 note=_('Limit reached'))
            turn += 1
            with context.step(f'{TURN} {turn}'):
                outcome = self._turn(context, stretch, cancel, stuck_loops.warning_due(history))
            if isinstance(outcome, _Answer):
                # Said with no call: the answer, unless a message came as it was said; then another turn has it.
                if context.steering():
                    continue
                with context.keeping():
                    return close(context, outcome.text, stretch.spent)
            if outcome is not None:
                return outcome

    def _resumed(self, context, tools, target, spent):
        waited = self.app.executor.resume(context, tools, caller=Caller(target['hostId'], target['model'], None))
        return None if waited is None else self._after(context, waited, spent, _said_last)

    def _turn(self, context, stretch, cancel, warn):
        """One turn: one request of the model, and the round of calls its reply made; the run's outcome, an `_Answer`,
        or None for the next turn. What it is to do after a failed request, a reply of reasoning alone or an empty one
        is read from the log (`state`); `warn` is the call a stuck loop's warning is for (`stuck.warning_due`), sent
        with the request and marked on its reply's end."""
        app = self.app
        failed, again, dropped = state(context)
        details = context.context_details()
        if dropped:
            details = dict(details, messages=[row for row in details['messages'] if row['uid'] not in dropped])
        said = context_of(details, context.task_id)[0]
        if warn is not None:
            said.append({'role': 'user', 'content': stuck_loops.WARNING, NOTE: True})
        if again == EMPTY:
            said.append({'role': 'user', 'content': NUDGE, NOTE: True})
        prepared = prepare(app, context, said, stretch.wire, None, stretch.sees, stretch.first)
        if not isinstance(prepared, tuple):
            return prepared
        messages, base = prepared
        stretch.asked_at = stretch.asked_at or time.monotonic()
        asking(context, stretch.spent, stretch.asked_at, base)
        stretch.first = False
        given = ask_model(app, context, stretch.connection, stretch.model, messages, stretch.wire, cancel, base)
        if isinstance(given, Fail):
            # Its figures are what `asking` told: what the stretch spent before, and how long the host was asked.
            return given if failed + 1 >= TRIES else None
        if not isinstance(given, tuple):
            return given
        reply, piece, done = given
        metrics, usage, figures = reply_figures(stretch.connection.kind, stretch.model, reply, done)
        # What it cost is the stretch's at once, before its reply's end: a stop that comes now keeps it.
        stretch.spent.replied(usage, figures)
        context.spent(stretch.spent.usage(), stretch.spent.metadata())
        with context.holding():
            reply.write(*piece)
            unsaid, reasoned, failure = said_nothing(reply, done, again == REASONED, stretch.host_name)
            # Nothing at all, not cut short at its length: nudged once before it is a failure.
            empty = unsaid and not reasoned and not reply.thought and done.get('done_reason') != 'length'
            nudge = empty and again != EMPTY
            if nudge:
                failure = None
            elif empty and failure is None:
                failure = _('The model gave no answer and called no tool, even when told to.')
            mark = None if failure else REASONED if reasoned else EMPTY if nudge else None
            reply.end(FAILED if failure else COMPLETE, error=failure, metrics=metrics or None,
                      doneReason=done.get('done_reason'), **{AGAIN: mark, stuck_loops.WARNED: warn})
        if failure:
            return context.fail(failure, 'empty', usage=stretch.spent.usage(), metadata=stretch.spent.metadata())
        if mark is not None:
            return None
        if not reply.calls:
            return _Answer(reply.text)
        made = app.executor.run_calls(context, stretch.tools, reply.calls, parent=reply.message.id,
                                      caller=stretch.caller)
        return self._after(context, made, stretch.spent, lambda _context: reply.text)

    @staticmethod
    def _after(context, made, spent, said):
        """What follows the executor's round `made` (`chat_run.round_end`): the stretch ends to ask, the run ends
        (an approval nobody answered, a limit nobody raised) with `said(context)` as its answer, or None: the model
        is asked again."""
        asked, ending = round_end(context, made, spent, spent_by)
        if asked is not None:
            return asked
        if ending is None:
            return None
        with context.keeping():
            return close(context, said(context), spent, **ending)


__all__ = ['AgentKind', 'KIND', 'NUDGE', 'RULES', 'TURN', 'replies', 'request_message', 'request_record', 'send_params',
           'snapshot', 'state', 'system_prompt', 'turn_of', 'turns']
