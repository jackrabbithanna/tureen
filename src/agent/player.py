"""A recipe's run (WP-114): the kind `recipe`, which plays a recipe (`agent.recipe`) stored or carried with its
request; no widgets. What a client sends is `agent.request.recipe_params`.

The record names a stored recipe by its id or its name, or carries a document, and gives the variables' values. As
the run starts (`fill`, `begin`) the daemon makes them the run's own, so that a recipe changed or deleted while the
run waits changes nothing of it: a stored recipe's document is copied in, and the document is checked for the run's
profile (`recipe.check`) before anything runs, the stored one again; every variable's value is filled in, its default
where none was given; what ran is named (`recipe`: its id when stored, its name, its format, and its `updatedAt` as
its version); the tools are the session's (or its preset's), narrowed by the recipe's own; thinking is off. A
recipe that may not run is rejected in words: one not found, one whose check finds something, a value that does not
fit, and, as its settings are resolved with the recipe as their recipe layer (`recipe.layer`), a setting looser than
the layers below it give, a session's own lower limits among them. Its roles and allowed models are that layer too,
for every call the run makes (`executor.recipe_layer`). Its session is an agent's.

**A recipe for the New Agent** (its `preset` `agent`, step 9, WP-230) is a prompt whose run has the New Agent's
preset, written into the record as the run starts (`preset`): its tools are the New Agent's (a New Agent session's
own, else the preset's default), the OS tools among them, narrowed by the recipe's as any; the system prompt holds the
folder's rules, then the recipe's `system` in place of the editable part; containment, the folders' trust levels,
the approvals and the command rules are the New Agent's, untouched. Its folders are the request's alone, given when
it is run and never by the recipe: `folder`, `allowedFolders` and, from a command, `runGrants`, checked as an agent's
are (`engine.folders.FolderCalls._run_grants`), and the run is refused in the New Agent's own words without a
working folder a granted folder holds (`loop.AgentKind.refuse`). A Conductor's recipe is given no folder: a request
that names one is refused.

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

**With nobody to ask** (`whenUnattended`): a call the policy refused for want of somebody to ask (`nobody`), or whose
question was closed at once with nobody there to be told (its resume entry `unattended`, `engine`), is refused and the
run carries on (`refuse`): the loop's model reads the refusal, and a steps recipe ends failed at that step, a refused
step being a failed one; or the run fails at once (`fail`), saying so. A limit nobody can raise (`nobody_raises`) ends
the run completed at it with `refuse`, and failed (code `limit`) with `fail`.

The record is written again with every stretch, so what a client sends is bounded before anything is stored: `values`
at `MOST_VALUES` as JSON, `document` at a recipe's own most (`recipe.MOST_BYTES`).
"""
from gettext import gettext as _
import json
import re
from typing import Any, Optional

from ..artifact_ids import URL_PREFIX, parse_artifact_url
from ..chat_run import Spent, chat_title, close
from ..engine import events as ev
from ..engine import names
from ..engine import records as rec
from ..engine.run import Begun, Finish, RunKind
from ..structured import validate_response
from ..tool_run import code_of
from ..tools import handles, starting
from ..tools.executor import ATTACHMENT, can_ask, lookup, released, spent_by
from . import presets
from . import recipe as recipes
from .loop import AgentKind, abandoned
from .request import KIND as AGENT, RECIPE

KIND = RECIPE
# The name of a step's step: `step N: <title>`.
STEP = 'step'
# What only the daemon writes into a recipe's record.
FILLED = ('recipe', 'tools', 'thinking', 'system', 'recipeLayer', 'namesAttachments', 'preset')
# The folders a request gives a recipe for the New Agent's run (an agent's own, `agent.request.request_record`).
FOLDERS = ('folder', 'allowedFolders', 'runGrants')
# The most the variables' values may hold, as JSON: the record is written again with every stretch.
MOST_VALUES = 64 * 1024
# The `RUN_ERROR.code` of an answer that does not fit the recipe's `result`.
RESULT = 'result'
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
    nobody could be asked about refused, the run carrying on, or failing it at once (`whenUnattended`)."""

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
            tool = self.tool_set(context.request).get(name)
            return context.fail(_('A call to {0} needed an answer and nobody could give one, and the recipe says to '
                                  'fail then.').format((tool.title if tool is not None else '') or name),
                                names.NOBODY, usage=spent.usage(), metadata=spent.metadata())
        unanswered = [settled for settled in made.settled if settled.code == names.UNANSWERED]
        if ending is not None and ending.get('limit') is None and all(unattended(context, one) for one in unanswered):
            return None  # refused, as an approval closed for want of anybody: the model reads it and goes on
        return ending

    def _limited(self, context, limit, spent):
        if recipes.when_unattended(context.request['document']) == 'fail' and nobody_raises(context):
            return self._limit_failed(context, limit, spent)
        return super()._limited(context, limit, spent)

    @staticmethod
    def _limit_failed(context, limit, spent):
        return context.fail(_('The run reached the limit {0}, nobody could raise it, and the recipe says to fail '
                              'then.').format(limit.get('key')), names.LIMIT, usage=spent.usage(),
                            metadata=spent.metadata(limit=limit))

    def _answered(self, context, text, spent):
        document = context.request['document']
        checked = _fits(document, text)
        if checked is not None:
            return _unfit(context, text, checked, spent)
        with context.keeping():
            return close(context, text, spent, **checked_figure(document))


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
        starts in (an agent's session of the recipe's preset: its own, else the preset's), which `begin` narrows to
        the recipe's."""
        store = self.app.engine.recipe_store
        found = (store.get(record['recipeId']) if 'recipeId' in record
                 else store.named(record['recipeName']) if 'recipeName' in record else None)
        filled = dict(record)
        if found is not None:
            filled['document'] = found['document']
            filled['recipe'] = {'id': found['id'], 'name': found['name'], 'format': found['format'],
                                'updatedAt': rec.timestamp(found['updated_at'])}
        name = recipes.preset_of(filled.get('document'))
        given = presets.requested(session['settings']) if session is not None and session['kind'] == AGENT else {}
        if given.get('preset', presets.CONDUCTOR) != name:
            given = {}  # as the loop's: another preset's session gives its own tools to its own runs
        filled['tools'] = given['tools'] if 'tools' in given else presets.default_tools(
            presets.preset(name), self.app.tools, containment=self.loop._mode())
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
            return Begun(record, message, refusal=_('This recipe is a Conductor’s and works in no folder, so its run '
                                                    'is given none. Only a recipe for the New Agent works in one.'))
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
        if recipes.works_in_folder(document):
            made['preset'] = presets.AGENT  # the New Agent's tools, prompt and folders (`loop.AgentKind`)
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
        """A recipe for the New Agent's run, refused as a New Agent's is (`loop.AgentKind.refuse`, in its words): with
        no working folder, or one no granted folder holds and none granted for the run alone. None for a
        Conductor's."""
        if record.get('preset') == presets.AGENT:
            return self.loop.refuse(record, settings)
        return None

    def steers(self, record):
        document = record.get('document')
        return isinstance(document, dict) and recipes.form(document) == recipes.PROMPT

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
        return unchecked(document, _Steps(self.app, context, self.loop.tool_set(context.request)).run())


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
                   if event['type'] == ev.TOOL_CALL_START and not event.get('subagentRunId')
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
        written = self.executor.write_calls(self.context, [{'function': {'name': name, 'arguments': arguments}}],
                                            filled=True, tools=self.tools)
        return self.settled(self.executor.settle(self.context, self.tools, written), number)

    def made(self) -> dict:
        """What the run's steps stored so far, by kind, in order: the session's handle of each (`image#7`)."""
        found: dict = {}
        for _s, event in self.context.history():
            if event['type'] != ev.TOOL_CALL_RESULT or event.get('subagentRunId'):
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
            if (event['type'] == ev.TOOL_CALL_RESULT and not event.get('subagentRunId')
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


__all__ = ['KIND', 'MOST_VALUES', 'RecipeKind', 'STEP', 'nobody_raises', 'step_name', 'unattended']
