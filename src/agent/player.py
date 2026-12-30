"""A recipe's run (WP-114): the kind `recipe`, which plays a recipe (`agent.recipe`) stored or carried with its
request; no widgets. What a client sends is `agent.request.recipe_params`.

The record names a stored recipe by its id or its name, or carries a document, and gives the variables' values. As
the run starts (`fill`, `begin`) the daemon makes them the run's own, so that a recipe changed or deleted while the
run waits changes nothing of it: a stored recipe's document is copied in, and the document is checked for the run's
profile (`recipe.check`) before anything runs, the stored one again; every variable's value is filled in, its default
where none was given; what ran is named (`recipe`: its id when stored, its name, its format, and its `updatedAt` as
its version); the tools are the session's (or the default), narrowed by the recipe's own; thinking is off. A
recipe that may not run is rejected in words: one not found, one whose check finds something, a value that does not
fit, and, as its settings are resolved with the recipe as their recipe layer (`recipe.layer`), a setting looser than
the layers below it give, a session's own lower limits among them. Its roles and allowed models are that layer too,
for every call the run makes (`executor.recipe_layer`). Its session is an agent's.

**A recipe that works in a folder** (`recipe.works_in_folder`: it names a file tool, or its `preset` is `agent`) is a
prompt whose run has a working folder: its tools are the session's (else the default), the file tools among them,
narrowed by the recipe's as any; the system prompt holds the folder's rules, then the recipe's `system` in place of the
editable part; containment, the folders' trust levels, the approvals and the command rules are an agent's, untouched.
Its folders are the request's alone, given when it is run and never by the recipe: `folder`, `allowedFolders` and,
from a command, `runGrants`, checked as an agent's are (`engine.folders.FolderCalls._run_grants`), and the run is
refused in an agent's own words without a working folder a granted folder holds (`loop.AgentKind.refuse`). A recipe
that works in no folder is given none: a request that names one is refused, and its run has no file tool. The record
keeps no preset.

A file variable's value is `attachment#k`: the k-th file sent with the request, counted from 1 in the message's
order. In the steps form it is put in as that file's handle, `{"ref": "attachment#k"}`, which the executor reads
(`executor.attachments_named`); in text, as that ref's JSON. In the prompt form the files go with the task, as a
chat's attachments do, and a placeholder of one reads as its file's name (or its handle, when it has none).

**Fixed steps,** in order, one at a time, with no model: each step is a step of the run (`step N: <tool's title>`) and
one call. Its arguments are filled in one pass (`recipe.fill`): its variables, and the handles in text of what the
steps before it made, so that nothing put in is read again; a whole value that is one placeholder keeps its value's
type. A recipe's handles count what its own steps stored (`text#1` is the first text this run's steps stored, whatever
the session held before, as a fresh session's handles would); the load check only bounds them, by the steps whose tool
makes that kind, and the run decides: a handle to nothing a step stored fails its step, naming it. A `{"ref": …}` too
is put in as the session's handle of that result. The arguments are checked against the tool's schema, then the call goes to the executor as a model's would (`Executor.write_calls` and
`settle`), marked `filled` so that its text is not read for handles again: the same policy, approvals, limits, roles
and risk; it is not the user's typed call. A step whose tool is not among the run's tools fails the run before any
step runs; a step that cannot be filled or does not fit, and a call that did not end `ok` (refused, rejected, not
answered, an error), fail it there, naming the step. A limit nobody raised completes the run at it, as the loop's do,
its answer the last step's that ran; raised, the step that reached it carries on. The steps carry on across a question and a restart: the calls the log holds say
how far the run got. A pause is taken between steps; a message to the run is refused.

**A prompt,** filled (`recipe.fill`, no handles), is the task of the agent's loop (`loop.AgentKind`, run as it is),
under the recipe's layer and its tools, with its system prompt filled in place of the editable part.

**The answer** is the loop's, or the last step's text result: the text its artifact holds as `{{handle}}` gives it,
else what a model reads of it. With `result`, the answer of a plain ending is checked against the schema
(`structured.validate_response`): one that does not fit fails the run, the answer kept on the failure (`answer`,
`validation`); one that fits completes it with `resultChecked: true`. A run that ends with no final answer (at a limit,
stuck, its context full, an approval unanswered) is not checked: it completes with `resultChecked: false`.

**The check** (WP-231): a recipe that works in a folder with a `check` (`recipe.check_of`) runs its command once the
model has answered and the answer fits `result` where there is one: one call of `shell`, which the player writes as the
answer's and marks `check` (`Executor.write_calls(check=True)`), in a step of its own (`check N`), and the executor
settles as it settles the model's own calls: the same policy, rules, containment, question (whose card says it is the
recipe's check), log and limits; a typed call it never is, and `--yes` never answers a command. Exit status 0
completes the run. A command that ran and ended otherwise is given back to the model as a turn, the user's words after
its answer (`chat_run.context_of`), at most `tries` times; the loop goes on, and at its next answer the result and the
check come again. One more failure fails the run with the code `CHECK`, the command, its status and the output the
tool gave in its words. A check refused, declined, not answered or that could not run or finish fails the run with
`CHECK` at once and is never given back: the model cannot fix a refusal.

A run with a check never completes unless its last check passed. Every ending that would complete it without an
answer of its own (`AgentKind._completing`: a limit nobody raised or one finished on its question, the limit of the
calls, stuck, its context full, a question unanswered with `refuse`) runs the check once first, through the same path
(the same asking, card and mark, its own step), for the answer the run would complete with, the ending kept on the call
(`closing`) for the stretch that takes its answer up. Exit status 0: the run completes as that ending completes it.
Anything else fails it with `CHECK`, its usual words and that the model was not asked to fix the work: no turn is given
past such an ending. A limit reached at the check itself fails the run with `CHECK` too. An ending that is a failure
(with `fail`, `limit`) stays one; a result that does not fit fails with `RESULT` first; a stopped run runs nothing.

**With nobody to ask** (`whenUnattended`): a call the policy refused for want of somebody to ask (`nobody`), or whose
question was closed at once with nobody there to be told (its resume entry `unattended`, `engine`), is refused and the
run carries on (`refuse`): the loop's model reads the refusal, and a steps recipe ends failed at that step, a refused
step being a failed one; or the run fails at once (`fail`), saying so. A limit nobody can raise (`nobody_raises`) ends
the run completed at it with `refuse`, and failed (code `limit`) with `fail`.

The record is written again with every stretch, so what a client sends is bounded before anything is stored: `values`
at `MOST_VALUES` as JSON, `document` at a recipe's own most (`recipe.MOST_BYTES`).

What the player reads of the log for itself (its checks, its last reply, its steps, what they stored, the answer) is
the run's own agent's (`agent.owner.mine`, owner None); a prompt's loop reads its own agent's (`owner.of`), which is a
sub-agent's where a recipe runs as one (step 10, WP-261, `RecipeLoop`).
"""
from gettext import gettext as _
import json
import re
from typing import Any, Optional

from ..artifact_ids import URL_PREFIX, parse_artifact_url
from ..chat_run import CHECK_RAN, Spent, chat_title, close
from ..engine import events as ev
from ..engine import names
from ..engine import records as rec
from ..engine.project_models import named_model
from ..engine.run import Begun, Finish, RunKind
from ..settings_policy import MAX_MINUTES
from ..structured import validate_response
from ..tool_run import code_of
from ..tools import handles, starting
from ..tools.executor import ATTACHMENT, can_ask, lookup, released, spent_by
from ..tools.types import Caller
from . import owner as owners
from . import presets
from . import recipe as recipes
from .loop import AgentKind, _said_last, abandoned, kept_caller
from .request import KIND as AGENT, RECIPE

KIND = RECIPE
# The name of a step's step: `step N: <title>`.
STEP = 'step'
# What only the daemon writes into a recipe's record (and `preset`, which it wrote before).
FILLED = ('recipe', 'tools', 'thinking', 'system', 'recipeLayer', 'namesAttachments', 'preset')
# The folders a request gives the run of a recipe that works in a folder (an agent's own,
# `agent.request.request_record`).
FOLDERS = ('folder', 'allowedFolders', 'runGrants')
# The most the variables' values may hold, as JSON: the record is written again with every stretch.
MOST_VALUES = 64 * 1024
# The `RUN_ERROR.code` of an answer that does not fit the recipe's `result`.
RESULT = 'result'
# The `RUN_ERROR.code` of a run whose recipe's check failed past its tries, or did not run (WP-231); the name of the
# step its call is made in (`check N`, N counting its runs); the mark its call carries (`Executor.write_calls`). The
# one failure given back to the model is a `shell` result whose command ran and did not end with exit status 0
# (`chat_run.CHECK_RAN`).
CHECK = 'check'
CHECK_STEP = 'check'
CHECK_MARK = 'check'
UNATTENDED = 'unattended'
FILE = re.compile(r'attachment#([1-9][0-9]{0,8})')


def step_name(number: int, title: str) -> str:
    """The name of a recipe's step in the run's log: `step 2: Generate text`."""
    return f'{STEP} {number}: {title}'


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def _files(message: dict) -> list:
    """The parts of a message its file variables may name, in order: bytes sent with it, or an artifact named."""
    return [part for part in message.get('parts', [])
            if 'raw' in part or (isinstance(part.get('url'), str) and part['url'].startswith(URL_PREFIX))]


def unattended(context, settled) -> bool:
    """Whether a call was refused for want of somebody to ask: by the policy (`nobody`), or as a question the engine
    closed at once with nobody there to be told (an entry of this stretch's answers marked `unattended`)."""
    if settled.code == names.NOBODY:
        return True
    return settled.code == names.UNANSWERED and any(_ours(entry).get(UNATTENDED) for entry in context.resume)


def nobody_raises(context) -> bool:
    """Whether nobody could raise a limit the run reached: nobody can be asked (`executor.can_ask`), or its
    question was closed at once with nobody there to be told (an entry of this stretch's answers marked
    `unattended`). Not when a person chose to finish there."""
    return (not can_ask(context)
            or any(_ours(entry).get(UNATTENDED) for entry in context.resume))


def _json_bytes(value) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False).encode('utf-8'))
    except (TypeError, ValueError, RecursionError):
        return 0  # what JSON cannot hold is the record's check's to refuse


def _unfit(context, text: str, checked: dict, spent: Spent):
    """The run's failure on an answer that does not fit the recipe's `result`: the answer and what was found kept,
    and kept however a stop races it."""
    reason = str(checked.get('message') or checked.get('status') or '')
    if checked.get('path'):
        reason = f"{checked['path']}: {reason}"
    with context.keeping():
        return context.fail(_('The answer does not fit the recipe’s result: {0}').format(reason), RESULT,
                            usage=spent.usage(), metadata=spent.metadata(answer=text, validation=checked))


def _check_calls(context) -> list:
    """The ids of the calls of the recipe's check of the agent of `context` (`agent.owner`), in the order they were
    written."""
    owner = owners.of(context)
    return [event['toolCallId'] for _s, event in context.history()
            if event['type'] == ev.TOOL_CALL_START and owners.mine(event, owner)
            and _ours(event).get(CHECK_MARK) is True]


def _check_waits(context) -> Optional[str]:
    """The id of the recipe's check's call the stretch before ended asking about (its approval, or a limit of the
    calls it waits on); None when that question was about no check."""
    ids = set(_check_calls(context))
    for item in context.asked():
        for call_id in (item.get('toolCallId'), *(_ours(item).get('calls') or ())):
            if call_id in ids:
                return call_id
    return None


def _last_check(context) -> tuple:
    """The run's last call of its check: (its start, its result), each None where there is none."""
    ids = _check_calls(context)
    if not ids:
        return None, None
    start = result = None
    for _s, event in context.history():
        if event.get('toolCallId') == ids[-1]:
            if event['type'] == ev.TOOL_CALL_START:
                start = event
            elif event['type'] == ev.TOOL_CALL_RESULT:
                result = event
    return start, result


def _check_passed(context) -> bool:
    """Whether the run's last check ran and ended with exit status 0."""
    _start, result = _last_check(context)
    return result is not None and _ours(result).get('ending') == ev.ENDED_OK


def _closing_of(context) -> Optional[dict]:
    """What the run completes with should its last check pass, where that check was run as the run would otherwise
    have completed (`_PromptLoop._completing`): `{answer, figures}`; None for a check after an answer."""
    start, _result = _last_check(context)
    found = _ours(start).get('closing') if start is not None else None
    return found if isinstance(found, dict) else None


def _last_reply(context) -> Optional[str]:
    """The message id of the last reply of the model of the agent of `context`, which a check run at an ending is
    written as."""
    owner = owners.of(context)
    found = None
    for _s, event in context.history():
        if event['type'] == ev.TEXT_MESSAGE_START and event.get('role', 'assistant') == 'assistant' \
                and owners.mine(event, owner):
            found = event.get('messageId')
    return found


def _ended_words(figures: Any) -> str:
    """Why a check run at an ending was not given back to the model: the run reached a limit, or could not go on
    (stuck, its context full, a question unanswered)."""
    if isinstance(figures, dict) and figures.get('limit') is not None:
        return _('The run had reached a limit, so the model was not asked to fix the work.')
    return _('The run could not go on, so the model was not asked to fix the work.')


def _failed_checks(context) -> int:
    """How many of the run's checks ran and did not end with exit status 0 (`CHECK_RAN`): each one before the last
    was given back to the model."""
    ids = set(_check_calls(context))
    return sum(1 for _s, event in context.history()
               if event['type'] == ev.TOOL_CALL_RESULT and event.get('toolCallId') in ids
               and _ours(event).get('ending') == ev.ENDED_ERROR and _ours(event).get('code') == CHECK_RAN)


def _status_words(facts: dict) -> str:
    """A command's exit status as the closing of a failed check says it: its exit code, or the signal that ended
    it."""
    code, signal = facts.get('exitCode'), facts.get('signal')
    if type(code) is int:
        return str(code)
    if type(signal) is int:
        return _('signal {0}').format(signal)
    return _('unknown')


def checked_figure(document: dict) -> dict:
    """The figure a plain ending of a recipe with a `result` adds: its answer was checked (`resultChecked`)."""
    return {'resultChecked': True} if 'result' in document else {}


def unchecked(document: dict, outcome):
    """`outcome` with `resultChecked: false` among Tureen's figures where the run completed with no final answer
    (at a limit, stuck, its context full, an approval unanswered) and the recipe has a `result`, which was not
    checked then."""
    if not isinstance(outcome, Finish) or 'result' not in document:
        return outcome
    metadata = dict(outcome.metadata or {})
    ours = dict(metadata.get(ev.TUREEN) or {})
    if 'resultChecked' not in ours:
        ours['resultChecked'] = False
        metadata[ev.TUREEN] = ours
        outcome.metadata = metadata
    return outcome


def _fits(document: dict, text: str) -> Optional[dict]:
    """What the check of `text` against the recipe's `result` found, when it does not fit; None when it does, or the
    recipe asks for none."""
    if 'result' not in document:
        return None
    try:
        checked = validate_response(text, document['result'], 'complete')
    except Exception as exc:  # a schema that cannot be read: checked when the recipe was
        checked = {'status': 'validation_error', 'message': str(exc)}
    return None if checked is None or checked.get('status') == 'valid' else checked


class _PromptLoop(AgentKind):
    """The agent's loop as a prompt recipe runs it: its answer checked against the recipe's `result`, and a call
    nobody could be asked about refused, the run carrying on, or failing it at once (`whenUnattended`). A recipe's run
    never has the tools of sub-agents (WP-257); a recipe runs as a sub-agent through `RecipeLoop` (WP-261)."""
    offers_agents = False

    def offers_skills(self, record):
        """Whether the run's recipe names a skill (WP-303): one that names none is offered none, and no place is looked
        through for it. Nothing of its session's is read."""
        return bool(self.skills_named(record))

    def skills_named(self, record):
        return record['document'].get('skills') or []

    def _round_ended(self, context, made, ending, spent):
        document = context.request['document']
        fail = recipes.when_unattended(document) == 'fail'
        if ending is not None and ending.get('limit') is not None and fail and nobody_raises(context):
            return self._limit_failed(context, ending['limit'], spent)
        found = [settled for settled in made.settled if unattended(context, settled)]
        if not found:
            return ending
        if fail:
            name = found[0].name
            tool = self.tool_set(context.request, context.profile).get(name)
            return context.fail(_('A call to {0} needed an answer and nobody could give one, and the recipe says to '
                                  'fail then.').format((tool.title if tool is not None else '') or name),
                                names.NOBODY, usage=spent.usage(), metadata=spent.metadata())
        unanswered = [settled for settled in made.settled if settled.code == names.UNANSWERED and not settled.permit]
        if ending is not None and ending.get('limit') is None and all(unattended(context, one) for one in unanswered):
            return None  # refused, as an approval closed for want of anybody: the model reads it and goes on
        return ending

    def _limited(self, context, limit, spent):
        # The time limit fails the run in its own words whatever the recipe says (`AgentKind._limited`).
        if limit.get('key') != MAX_MINUTES and recipes.when_unattended(context.request['document']) == 'fail' and nobody_raises(context):
            return self._limit_failed(context, limit, spent)
        return super()._limited(context, limit, spent)

    @staticmethod
    def _limit_failed(context, limit, spent):
        return context.fail(_('The run reached the limit {0}, nobody could raise it, and the recipe says to fail '
                              'then.').format(limit.get('key')), names.LIMIT, usage=spent.usage(),
                            metadata=spent.metadata(limit=limit))

    def _answered(self, context, answer, stretch):
        """The answer checked against the recipe's `result` first, an answer that does not fit failing the run as
        before; then, for a recipe with a check, its command run (`_check`)."""
        document = context.request['document']
        checked = _fits(document, answer.text)
        if checked is not None:
            return _unfit(context, answer.text, checked, stretch.spent)
        check = recipes.check_of(document)
        if check is not None:
            return self._check(context, answer.text, answer.message_id, stretch.spent, stretch.caller,
                               check['command'])
        with context.keeping():
            return close(context, answer.text, stretch.spent, **checked_figure(document))

    # The recipe's check (WP-231).

    def _completing(self, context, text, spent, **figures):
        """An ending that would complete the run without an answer of its own (see the module): with a check whose
        last run did not pass, the check runs once first, for `text`, its ending kept on the call (`_checked`
        completes the run with it only if it passes); else as the loop completes it."""
        check = recipes.check_of(context.request['document'])
        if check is None or _check_passed(context):
            return super()._completing(context, text, spent, **figures)
        target = self._target(context)
        caller = kept_caller(context, target) if isinstance(target, dict) else None
        closing = {'answer': text, 'figures': {key: value for key, value in figures.items() if value is not None}}
        return self._check(context, text, _last_reply(context), spent, caller, check['command'], closing)

    def _check(self, context, text, parent, spent, caller, command: str, closing: Optional[dict] = None):
        """The recipe's check: one call of `shell` with its `command`, written as the reply's whose answer `text` is
        (`parent`) and marked `check`, in a step of its own (`check N`), settled by the executor as the model's own
        call of it would be: the same policy, rules, containment, question, log and limits, and the model that made
        the answer as its caller. `closing`: the ending the run would have completed with (`_completing`), kept on
        the call. Then `_checked`."""
        tools = self.tool_set(context.request, context.profile)
        executor = self.app.executor
        with context.step(f'{CHECK_STEP} {len(_check_calls(context)) + 1}'):
            written = executor.write_calls(context, [{'function': {'name': recipes.SHELL,
                                                                   'arguments': {'command': command}}}],
                                           parent=parent, tools=tools, check=True, closing=closing)
            made = executor.settle(context, tools, written, caller=caller)
        return self._checked(context, made, spent, text)

    def _waiting(self, context, tools, target, spent, wire, turn):
        """A check that waited on a question (its approval, or a limit of the calls), taken up in its own step, then
        `_checked`; whatever else waited, as the loop takes it up."""
        waiting = _check_waits(context)
        if waiting is None:
            return super()._waiting(context, tools, target, spent, wire, turn)
        owner = owners.of(context)
        with context.step(f'{CHECK_STEP} {len(_check_calls(context))}'):
            made = self.app.executor.resume(context, self.tool_set(context.request, context.profile),
                                            caller=Caller(target['hostId'], target['model'], None), owner=owner)
        if made is None:
            return None
        return self._checked(context, made, spent, _said_last(context, owner=owner))

    def _checked(self, context, made, spent, text):
        """What the check's round `made` comes to. It ended `ok` (exit status 0): the run completes with the answer,
        or, for a check run at an ending (`closing`, `_completing`), as that ending completes it. Its command ran and
        did not end with 0, after an answer: while the model has been told of fewer such failures than the recipe's
        `tries`, None, and the model is asked again, its request holding the failure as the user's words after its
        answer (`chat_run.context_of`, `recipe.fix_note`); past them, the run fails with the code `CHECK`, the
        command, its status and the output the tool gave in the closing's words. At an ending no turn is given: the
        run fails with `CHECK` at once, saying the model was not asked to fix the work. Anything else fails the run
        with `CHECK` at once, never taken as passed and never given back to the model, which cannot fix a refusal:
        refused by the policy (blocked, denied, nobody to ask whatever `whenUnattended` says), declined on its card,
        not answered, switched off or unknown, a command that could not start, ran out of time or was stopped. A
        question ends the stretch to wait. A limit of the calls reached at the check, nobody raising it or finished
        on its question, fails the run with `CHECK` (with `fail` and nobody to raise it, as the recipe's limits fail):
        the check did not pass, so the run does not complete."""
        spent.ran(spent_by(made))
        context.spent(spent.usage(), spent.metadata())
        if made.ask is not None:
            return made.ask
        closing = _closing_of(context)
        text = closing['answer'] if closing is not None and isinstance(closing.get('answer'), str) else text
        if made.limit is not None:
            if recipes.when_unattended(context.request['document']) == 'fail' and nobody_raises(context):
                return self._limit_failed(context, made.limit, spent)
            return context.fail(_('The run reached the limit {0} before its recipe’s check could run, so the run '
                                  'failed.').format(made.limit.get('key')), CHECK, usage=spent.usage(),
                                metadata=spent.metadata(answer=text, limit=made.limit))
        document = context.request['document']
        check = recipes.check_of(document)
        if check is None or not made.settled:  # neither can be: the record's document was checked as the run began
            return context.fail(_('The recipe’s check did not run, so the run failed: {reason}').format(
                reason=_('Error occurred.')), CHECK, usage=spent.usage(), metadata=spent.metadata(answer=text))
        settled = made.settled[-1]
        if settled.ending == ev.ENDED_OK:
            figures = closing.get('figures') if closing is not None else None
            with context.keeping():
                return close(context, text, spent, **(figures if isinstance(figures, dict) else
                                                      checked_figure(document)))
        ended = (' ' + _ended_words(closing['figures'])) if closing is not None else ''
        if settled.ending == ev.ENDED_ERROR and settled.code == CHECK_RAN:
            if closing is None and _failed_checks(context) <= check['tries']:
                return None
            facts = (settled.metadata or {}).get('facts') or {}
            return context.fail(_('The recipe’s check failed: {command} ended with exit status {status}.').format(
                command=check['command'], status=_status_words(facts)) + ended + '\n\n' + settled.content, CHECK,
                usage=spent.usage(), metadata=spent.metadata(answer=text))
        return context.fail(_('The recipe’s check did not run, so the run failed: {reason}').format(
            reason=settled.content) + ended, CHECK, usage=spent.usage(), metadata=spent.metadata(answer=text))


class RecipeLoop(_PromptLoop):
    """A prompt recipe run as a sub-agent of an agent's run (step 10, WP-261, `agent.subagents`): the prompt's loop on
    the sub-agent's context, whose record its spawn made as a recipe's run's (`Agents._record`), each stretch's ending
    marked as a recipe's run alone marks it (`unchecked`). It is offered no skill, whatever the recipe names (WP-303):
    its spawn's result says so."""

    def offers_skills(self, record):
        return False

    def _stretch(self, context):
        return unchecked(context.request['document'], super()._stretch(context))


class RecipeKind(RunKind):
    """A recipe's run: its steps played, or its prompt run by the agent's loop (see the module). Constructed with the
    application's context, for its tools and executor, and its engine's recipes and settings."""
    name = KIND
    session_kind = AGENT
    steerable = True  # the prompt form's loop takes a message; a steps recipe's run refuses one (`steers`)
    pausable = True

    def released(self, task_id: str) -> None:
        released(task_id)  # a server's question it held (WP-159)

    def __init__(self, context):
        self.app = context
        self.loop = _PromptLoop(context)

    # The request.

    def check(self, record):
        for key, most in (('values', MOST_VALUES), ('document', recipes.MOST_BYTES)):
            if key in record and _json_bytes(record[key]) > most:
                raise rec.InvalidRequest(f'{key}: more than {most // 1024} KiB as JSON', (key,))
        named = [key for key in ('recipeId', 'recipeName', 'document') if key in record]
        if len(named) != 1:
            raise rec.InvalidRequest('recipeId: a recipe\'s run names a stored recipe by its recipeId or its '
                                     'recipeName, or carries its document: exactly one of the three',
                                     (named[1] if len(named) > 1 else 'recipeId',))
        for key in FILLED:
            if key in record:
                raise rec.InvalidRequest(f'{key}: the daemon fills in the {key} a recipe\'s run starts with', (key,))

    def fill(self, record, session):
        """A stored recipe's document and what names it, read as the run starts; and the tools of the session it
        starts in (an agent's session: its own, whatever preset it names, but the loop's own: the plan and the tools of
        sub-agents, which no recipe's run has), else the one default, without the loop's own too: Tureen's tools alone
        for a recipe that works in no folder; the file tools left out where the run has no working folder. `begin`
        narrows them to the recipe's."""
        store = self.app.engine.recipe_store
        found = (store.get(record['recipeId']) if 'recipeId' in record
                 else store.named(record['recipeName']) if 'recipeName' in record else None)
        filled = dict(record)
        if found is not None:
            filled['document'] = found['document']
            filled['recipe'] = {'id': found['id'], 'name': found['name'], 'format': found['format'],
                                'updatedAt': rec.timestamp(found['updated_at'])}
        given = presets.requested(session['settings']) if session is not None and session['kind'] == AGENT else {}
        tools = [name for name in given['tools'] if name not in presets.LOOP_TOOLS] if 'tools' in given else \
            presets.default_tools(presets.PRESETS[presets.AGENT], self.app.tools, containment=self.loop._mode())
        filled['tools'] = presets.file_tools_left_out(tools, self.app.tools, presets.works_in_folders(filled))
        filled.update(self.loop.hour_hosts())
        return filled

    def begin(self, record, message, profile):
        document = record.get('document')
        if document is None:
            named = record.get('recipeId') or record.get('recipeName') or ''
            return Begun(record, message, refusal=_('There is no recipe {0}.').format(recipes.shown(named)))
        found = recipes.check(document, self.app.tools, self.app.engine.settings_store, profile)
        if found:
            return Begun(record, message, refusal=_('This recipe cannot run: {0}').format(found[0]['message']))
        if not recipes.works_in_folder(document) and any(key in record for key in FOLDERS):
            return Begun(record, message, refusal=_('This recipe works in no folder, so its run is given none. Only a '
                                                    'recipe with tools for files and commands works in one.'))
        try:
            values = recipes.values(document, record.get('values') or {})
        except recipes.RecipeError as exc:
            return Begun(record, message, refusal=str(exc))
        files = _files(message)
        for variable in document.get('variables', []):
            if variable['type'] != 'file':
                continue
            value = values[variable['name']]
            number = FILE.fullmatch(value) if isinstance(value, str) else None
            if number is None or int(number.group(1)) > len(files):
                field = f"variables.{variable['name']}"
                return Begun(record, message, refusal=_('{field}: name one of the files sent with the run, as '
                                                        'attachment#1 for the first.').format(field=field))
        made = {**record, 'values': values, 'thinking': False,
                'recipe': record.get('recipe') or {'name': document['name'], 'format': document['format']}}
        if 'tools' in document:
            made['tools'] = [name for name in record.get('tools') or () if name in document['tools']]
        layer = recipes.layer(document)
        if layer:
            made['recipeLayer'] = layer
        if recipes.form(document) == recipes.STEPS:
            made['namesAttachments'] = True
        text = document['name']
        if recipes.form(document) == recipes.PROMPT:
            shown = {**values, **{variable['name']: self._file_name(values[variable['name']], files)
                                  for variable in document.get('variables', []) if variable['type'] == 'file'}}
            text = recipes.fill(document['prompt'], shown)
            if 'system' in document:
                made['system'] = recipes.fill(document['system'], shown)
        parts = [rec.text_part(text), *(part for part in message['parts'] if 'text' not in part)]
        return Begun(made, {**message, 'parts': parts}, layer or None)

    @staticmethod
    def _file_name(value: str, files: list) -> str:
        """A file variable as a prompt reads it: its file's name, else its handle."""
        name = files[int(value.split('#')[1]) - 1].get('filename')
        return name if isinstance(name, str) and name.strip() else value

    def refuse(self, record, settings):
        """The run of a recipe that works in a folder, refused as an agent's is (`loop.AgentKind.refuse`, in its
        words): with no working folder, or one no granted folder holds and none granted for the run alone. None for
        one that works in none."""
        if not recipes.works_in_folder(record.get('document')):
            return None
        if not presets.works_in_folders(record):
            return self.loop._unfoldered(record)
        return self.loop.refuse(record, settings)

    def steers(self, record):
        document = record.get('document')
        return isinstance(document, dict) and recipes.form(document) == recipes.PROMPT

    def compacts(self, record):
        return self.steers(record)  # fixed steps make no request of a run's own

    def tools(self, record):
        document = record.get('document')
        if isinstance(document, dict) and recipes.form(document) == recipes.PROMPT:
            return self.loop.tools(record)
        return None

    def left_out(self, record, events):
        return self.loop.left_out(record, events)

    def title(self, record, message):
        named = record.get('recipe') or {}
        return chat_title(named['name']) if isinstance(named.get('name'), str) else None

    # The run.

    def run(self, context):
        document = context.request['document']
        if recipes.form(document) == recipes.PROMPT:
            return unchecked(document, self.loop.run(context))
        if abandoned(context):
            return context.cancelled()
        # The run's set as the loop has it: the tools its record switches on, every other one switched off.
        return unchecked(document, _Steps(self.app, context, self.loop.tool_set(context.request, context.profile)).run())


class _Steps:
    """One stretch of a steps recipe's run, with the run's tools."""

    def __init__(self, app, context, tools):
        self.app, self.context, self.tools, self.executor = app, context, tools, app.executor
        self.document = context.request['document']
        self.steps = self.document['steps']
        self.spent = Spent()

    def title(self, number: int) -> str:
        name = self.steps[number - 1]['tool']
        tool = self.tools.get(name)
        return (tool.title if tool is not None else '') or name

    def written(self) -> int:
        """How many steps have their call in the log: the calls the run wrote, one a step."""
        return sum(1 for _s, event in self.context.history()
                   if event['type'] == ev.TOOL_CALL_START and owners.mine(event)
                   and _ours(event).get('origin') != ev.ENGINE)

    def run(self):
        context = self.context
        question = starting.answered(context)
        if context.first:
            on = self.tools.names()
            for number, step in enumerate(self.steps, 1):
                if step['tool'] not in on:
                    return context.fail(_('Step {0} ({1}) cannot run: its tool is not among the tools this run may '
                                          'use.').format(number, recipes.shown(step['tool'])), names.REFUSED)
        if context.first or question is not None:
            # The outside servers its steps' tools need, started before the first step, as an agent's run starts
            # them before its host is asked (`tools.starting`); a step of a tool left out fails at its call.
            tools, started = starting.start(self.app, context, self.tools, question)
            if started is not None:
                return started
            self.tools = tools
        else:
            self.tools = starting.without(self.tools, starting.left_out(context))
            number = self.written()
            if number and any(item.get('reason') != ev.PAUSED for item in context.asked()):
                # The step whose call waited on the executor: its answer taken up in the same step, opened again.
                with context.step(step_name(number, self.title(number))):
                    made = self.executor.resume(context, self.tools)
                    outcome = self.settled(made, number) if made is not None else None
                if outcome is not None:
                    return outcome
        while True:
            number = self.written() + 1
            if number > len(self.steps):
                break
            context.safe_point()  # a pause asked is taken between steps, and a stop
            with context.step(step_name(number, self.title(number))):
                outcome = self.step(number)
            if outcome is not None:
                return outcome
        text = self.answer()
        checked = _fits(self.document, text)
        if checked is not None:
            return _unfit(context, text, checked, self.spent)
        with context.keeping():
            return close(context, text, self.spent, **checked_figure(self.document))

    def failed(self, number: int, reason: str, code: str):
        return self.context.fail(_('Step {0} ({1}) failed: {2}').format(number, self.title(number), reason), code,
                                 usage=self.spent.usage(), metadata=self.spent.metadata(step=number))

    def step(self, number: int):
        """Fill the step's arguments, check them, and hand its call to the executor; the run's outcome, or None for
        the next step."""
        step = self.steps[number - 1]
        name = step['tool']
        values = dict(self.context.request['values'])
        for variable in self.document.get('variables', []):
            if variable['type'] == 'file':
                values[variable['name']] = {'ref': values[variable['name']]}
        made = self.made()
        found = lookup(self.context)

        def nothing(handle: str) -> handles.HandleError:
            return handles.HandleError(_('{field}: {handle} names no result of a step before this one.').format(
                field=f'steps[{number}].args', handle=recipes.shown(handle)))

        def resolve(text: str) -> Any:
            handle = handles.HANDLE.match(text)
            assert handle is not None
            artifact = found(self.session_handle(handle.group(0), made))
            if artifact is None:
                raise nothing(handle.group(0))
            return handles.text_of(artifact, text[handle.end():])
        try:
            arguments = self.refs(recipes.fill(step.get('args', {}), values, resolve), made, nothing)
        except (recipes.RecipeError, handles.HandleError) as exc:
            return self.failed(number, str(exc), names.INVALID)
        _repaired, error = self.tools.check_arguments(name, arguments)
        if error is not None:
            return self.failed(number, error, names.INVALID)
        named = named_model(name, arguments, self.app.engine.asking.host_id)
        if named is not None:
            self.context.keeps([named])  # one its step names by a result was not known as the run was sent
        written = self.executor.write_calls(self.context, [{'function': {'name': name, 'arguments': arguments}}],
                                            filled=True, tools=self.tools)
        return self.settled(self.executor.settle(self.context, self.tools, written), number)

    def made(self) -> dict:
        """What the run's steps stored so far, by kind, in order: the session's handle of each (`image#7`)."""
        found: dict = {}
        for _s, event in self.context.history():
            if event['type'] != ev.TOOL_CALL_RESULT or not owners.mine(event):
                continue
            urls = _ours(event).get('artifactUrls')  # what the call stored, in order; not one it named
            for url in urls if isinstance(urls, list) else ():
                try:
                    handle = self.context.handle(parse_artifact_url(url))
                except (KeyError, ValueError, TypeError):
                    continue
                if isinstance(handle, str):
                    found.setdefault(handle.split('#', 1)[0], []).append(handle)
        return found

    @staticmethod
    def session_handle(handle: str, made: dict) -> str:
        """The session's handle of what a recipe's handle names (`text#1`, the first text its steps stored); an
        attachment's as it is; '' for what no step before made."""
        kind, number = handle.split('#', 1)
        if kind == ATTACHMENT:
            return handle
        kept = made.get(kind, [])
        return kept[int(number) - 1] if len(number) <= 9 and 1 <= int(number) <= len(kept) else ''

    def refs(self, value: Any, made: dict, nothing) -> Any:
        """`value` with each `{"ref": handle}` naming the session's handle of what it names; `nothing(handle)`, the
        error raised for one that names nothing."""
        if handles.is_ref(value):
            named = self.session_handle(value['ref'], made)
            if not named:
                raise nothing(value['ref'])
            return {'ref': named}
        if isinstance(value, dict):
            return {key: self.refs(inner, made, nothing) for key, inner in value.items()}
        if isinstance(value, list):
            return [self.refs(inner, made, nothing) for inner in value]
        return value

    def settled(self, made, number: int):
        """What the step's round `made` comes to: the stretch ends to ask, the run ends (a limit nobody raised, a call
        that did not end `ok`), or None for the next step."""
        context = self.context
        self.spent.ran(spent_by(made))
        context.spent(self.spent.usage(), self.spent.metadata())
        if made.ask is not None:
            return made.ask
        settled = made.settled[-1]
        if made.limit is not None:
            if recipes.when_unattended(self.document) == 'fail' and nobody_raises(context):
                return context.fail(_('Step {0} ({1}) reached the limit {2}, nobody could raise it, and the recipe says '
                                      'to fail then.').format(number, self.title(number), made.limit.get('key')),
                                    names.LIMIT, usage=self.spent.usage(),
                                    metadata=self.spent.metadata(step=number, limit=made.limit))
            with context.keeping():
                return close(context, self.answer(), self.spent, limit=made.limit, note=_('Limit reached'))
        if settled.ending == ev.ENDED_OK:
            return None
        if unattended(context, settled) and recipes.when_unattended(self.document) == 'fail':
            return context.fail(_('Step {0} ({1}) needed an answer and nobody could give one, and the recipe says to '
                                  'fail then.').format(number, self.title(number)), names.NOBODY,
                                usage=self.spent.usage(), metadata=self.spent.metadata(step=number))
        return self.failed(number, settled.content, code_of(settled))

    def answer(self) -> str:
        """The last step's text result that ended `ok`: what its artifact holds as `{{handle}}` puts it into text,
        else what a model reads of it; '' when none did."""
        last = None
        for _s, event in self.context.history():
            if (event['type'] == ev.TOOL_CALL_RESULT and owners.mine(event)
                    and _ours(event).get('ending') == ev.ENDED_OK):
                last = event
        if last is None:
            return ''
        handle = _ours(last).get('artifact')
        if isinstance(handle, str):
            artifact = lookup(self.context)(handle)
            if artifact is not None:
                try:
                    return handles.text_of(artifact)
                except handles.HandleError:
                    pass
        content = last.get('content')
        return content if isinstance(content, str) else ''


__all__ = ['CHECK', 'CHECK_STEP', 'KIND', 'MOST_VALUES', 'RecipeKind', 'RecipeLoop', 'STEP', 'nobody_raises',
           'step_name', 'unattended']
