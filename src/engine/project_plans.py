"""Tureen's own calls on the plans of a project (step 25, WP-465), as the engine makes them in process: listing and reading them,
making, renaming, finishing and deleting one, its versions read, written and restored, the person's approval of one, its tasks changed, and a
session's plan made a project's (`project_plan_store` and `project_task_store`, where the rules are, and `plan_sections`). Nothing here is a
session's own plan (`sessions/planDocument`), but where that is copied. The named diagrams a plan shows are `project_diagrams`'.

**Who may:** the list, a plan and a version are read by the window and by a command the person typed, of every project; and by a program that Tureen started only where it
works for a run that is given the plans itself, and then those of the project that run began in (`_plans_refusal`, the one place that says it, and where a run's log is to ask it too).
It is told less of a plan than a person is: neither the list of who works on it nor the person's comments, nor that a text of theirs is not saved (`_whole_plan`). Each task says whose it
is all the same, its holder, its session and who marked it, as `project_plans` tells an agent.
All the others are the window's alone, and it alone is told of a change (`calls`). What the calls write is the person's.

**A text** is cleaned as a session's plan document is (`agent.plan.cleaned`) and written with the number of the version it was made from: where
another has been written since, nothing is, and the refusal says which and whose, so that no text is lost. A text that is there already is no conflict.

**A text that is not saved** is what the person writes in the window's editor, kept for them alone (`project_text_store`): no agent and no note says anything of
it, and the windows are told only as one comes to be or goes.

**The person's comments** on a plan are kept with it until an agent has read them (`project_comment_store`). They are sent as a message of theirs to a run at work, as `SendMessage` takes it there
(`projectPlans/sendComments`; `takesMessage` says which run would): on their way until that is in the run's log (`Engine.message_read`), and not sent again where the run ends before, or comes to
wait and drops it (`Engine.message_dropped`). No agent is told
of a comment in another way: no note and no tool says anything of them, and `projectPlans/get`, which gives them to a person, neither gives them to a program an agent started nor looks at them for it.

**A task** is changed from the revision and the state the window showed, and a refusal gives the task as it is now and who made it so, so that both texts can be
shown. Its words and its result are cleaned as a step's of a session's plan are.

**A section for every agent** is added by the name it has in a kept version, which the window lists (`projectPlans/version`), and taken
out as it is kept. Whether the newest version has it still is worked out as the plan is read.

Each change is told to the windows as `notifications/projectPlans/list_changed`, with the project's id and the plans': also where a session begins to
work on one or no longer does, for another task too (`sessions/update`), or is deleted; where a run that works on one or holds a task of it is made, begins, waits, goes on and ends
(`Engine.plan_work_changed`), and where such a run was given a newer version of the document than it had (`Engine.plan_version_given`); where the run that comments were sent to ended, whatever it
works on; and where they went with their project.
With a plan are named those it leads to or that lead to it, where that, its name or whether it is finished changed: the plans `linksTo` and `linkedFrom` are read of. That a
session was made, renamed or read is the sessions' notice. Which plans are to be told of beside the changed one is asked apart from the change (`_also_told`), so that a fault there fails none."""
from gettext import gettext as _
import logging
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .. import quick_model
from ..agent import context as contexts
from ..agent import plan as steps
from ..agent.plan import cleaned
from ..agent.preview import known_context
from ..diagram_store import NAME_MOST
from ..hidden_text import visible_line
from ..plan_sections import FOUND, Sections
from ..plan_work_store import Next, WorkChanged
from ..project_comment_store import MOST_COMMENTS, CommentOnItsWay, CommentsMoved, CommentTooLong, NoSuchVersion, TooManyComments
from ..project_diagram_store import MOST_DIAGRAMS, DiagramsTaken, NewNameTaken, NoDiagramName, NotInProject, TooManyDiagrams
from ..project_giving import begins_with
from ..project_plan_store import MOST_PLANS, PERSON, DiagramsChanged, NoProject, NothingToCopy, OtherApproved, PlanBusy, TooManyPlans, VersionEmpty, VersionGone
from ..project_store import REVIEW, NoPlan, NotForTask, PlanFinished, PlanGone, ProjectError, ProjectGone, Work
from ..project_task_store import (DONE, IN_PROGRESS, MOST_TASKS, PENDING, BadChange, TaskChanged, TaskDone, TaskGone, TaskHeld, TaskMarked, TaskOut,
                                  TooManyTasks, WordsRefused, one)
from ..project_text_store import MOST_TEXT_BYTES, TextChanged, TextTooLarge
from ..run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge, SessionGone
from ..settings_descriptors import MalformedSettings, SettingRefused
from ..settings_registry import DEFAULT_MODEL, MAX_RESULT, RESULT_SHARE
from ..store_common import NameTaken
from . import own
from . import records as rec
from .errors import ClientNotPermittedError, EngineError, ProjectPlanBusyError, ProjectPlanNotFoundError, ProjectPlanRefusedError, ProjectRefusedError, SessionNotFoundError, invalid
from .names import PLANS_ELSEWHERE, PLANS_NOT_GIVEN, PLANS_UNTOLD
from .projects import check_words, refused as project_refused, unfinished_runs

log = logging.getLogger(__name__)
# Of how many models the context that an earlier run learned is kept between two reads (`ProjectPlanCalls._learned_context`).
LEARNED_MODELS = 32

# What a program that Tureen started is told where it may not read plans, by why (`ProjectPlanCalls._plans_refusal`). None says anything of a plan.
NO_PLANS = {
    PLANS_UNTOLD: 'This command was started by Tureen, and it cannot be told for which agent, so it may read no plans.',
    PLANS_NOT_GIVEN: 'This command was started by an agent that is not given the plans of a project, so it may read none.',
    PLANS_ELSEWHERE: 'This command was started by an agent of another project, and may read the plans of its own project alone.'}

# What a step's status of a session's plan is as a task's.
STATUS = {steps.PENDING: PENDING, steps.IN_PROGRESS: IN_PROGRESS, steps.COMPLETED: DONE}


def work_given(value: Optional[dict]) -> Work:
    """What the work on a plan is for as a call gives it (`planWork`), null being the plan as a whole. Whether it may change files is said of a review alone, and left out it may not."""
    if not value:
        return Work()
    if 'mayChangeFiles' in value and value['for'] != REVIEW:
        raise invalid('planWork: mayChangeFiles is said only of a review of a task (for: review)', ('planWork', 'mayChangeFiles'))
    return Work(value['for'], value.get('task'), value.get('mayChangeFiles', False))


class NewerVersion(Exception):
    """The newest version is another than the one a text was made from: `newest`, its row."""

    def __init__(self, newest: dict):
        super().__init__(newest['version'])
        self.newest = newest


def _when(value: Optional[float]) -> Optional[str]:
    return None if value is None else rec.timestamp(value)


def _from(found: dict) -> dict:
    """The session and the run something is from, those there are."""
    return {name: found[key] for name, key in (('contextId', 'session_id'), ('taskId', 'run_id')) if found[key] is not None}


def _by(found: dict) -> dict:
    return {'at': rec.timestamp(found['at']), 'by': found['by'], **_from(found)}


def version_row(found: dict) -> dict:
    """A version, without its text."""
    return {'version': found['version'], 'at': rec.timestamp(found['at']), 'size': found['size'], 'author': found['author'],
            'seen': found['seen'], 'links': found['links'],
            **({'fileName': found['file_name']} if found['file_name'] is not None else {}), **_from(found)}


def text_row(found: dict) -> dict:
    """The text of a plan that is not saved, as `ProjectTextDatabase.get` gives it."""
    return {'text': found['text'], 'from': found['made_from'], 'revision': found['revision'], 'at': rec.timestamp(found['at'])}


def task_row(found: dict) -> dict:
    """A task of a plan, as `ProjectTaskDatabase.tasks` gives it."""
    result = found['result']
    return {**{key: found[key] for key in ('number', 'text', 'revision', 'status', 'state', 'section')}, 'doneBy': found['done'],
            'result': None if result is None else {**{key: result[key] for key in ('text', 'revision', 'before')}, **_by(result)},
            'changed': _by(found['changed']), 'outAt': _when(found['out_at']), **_held(found)}


def next_row(found: dict) -> dict:
    """One of a plan's next tasks, as `ProjectTaskDatabase.next_of` gives it."""
    return {**{key: found[key] for key in ('number', 'text', 'status')}, **_held(found)}


def _held(found: dict) -> dict:
    """Who marked a task, the session that took it last, the run that holds it, and how the last one ended."""
    holder, last = found['holder'], found.get('last')
    return {'marked': _by(found['marked']), 'contextId': found['session_id'],
            'holder': None if holder is None else {**_from(holder), 'title': holder['title'], 'state': holder['state']},
            **({'last': None if last is None else {'taskId': last['run_id'], 'state': last['state']}} if 'last' in found else {})}


def _kinds(since: dict) -> dict:
    """What changed of the tasks since an approval, how many or which (`project_task_store.since`, `changed_since`), by the names a call has."""
    return {'added': since['added'], 'takenOut': since['out'], 'reworded': since['reworded'], 'otherSection': since['elsewhere']}


def approval(found: dict) -> dict:
    """The person's approval of a version, and how many tasks changed since."""
    return {**found, 'at': rec.timestamp(found['at']), 'since': _kinds(found['since'])}


def comment_row(found: dict) -> dict:
    """A comment of the person's that no agent read, as `ProjectCommentDatabase.all` gives it."""
    sent = found['sent']
    return {**{name: found[name] for name in ('id', 'version', 'quote', 'heading', 'text', 'diagram', 'named')}, 'at': rec.timestamp(found['at']),
            'sentTo': None if sent is None else {'taskId': sent['run_id'], 'contextId': sent['session_id'], 'title': sent['title'], 'onItsWay': sent['on_its_way']}}


def worker_row(found: dict, takes_message: bool) -> dict:
    """A session that works on a plan, as `PlanWorkDatabase.workers` gives it, and whether its run takes a message now."""
    return {'contextId': found['session_id'], 'title': found['title'], 'state': found['state'], 'for': found['purpose'], 'task': found['task'],
            'taskId': found['run_id'], 'version': found['version'], 'takesMessage': takes_message}


def row(found: dict) -> dict:
    """A plan as a list shows it."""
    newest, approved = found['newest'], found['approved']
    return {'id': found['id'], 'projectId': found['project_id'], 'number': found['number'], 'name': found['name'],
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at']),
            'finishedAt': _when(found['finished_at']),
            'newest': None if newest is None else {**newest, 'at': rec.timestamp(newest['at'])},
            'approved': None if approved is None else approval(approved), 'taskCounts': found['tasks'], 'sessions': found['sessions']}


def _task_refused(exc: Exception) -> Optional[EngineError]:
    """What the store refused of a task, as a call says it; None for what is of none."""
    if isinstance(exc, BadChange):
        return invalid(str(exc), ('changes',))
    if isinstance(exc, TaskGone):
        return ProjectPlanRefusedError(_('This plan has no task {number}.').format(number=exc.number), {'reason': 'taskGone', 'number': exc.number})
    if isinstance(exc, NotForTask):
        return invalid("planWork: only an agent's session works on one task of a plan", ('planWork',))
    if isinstance(exc, NoPlan):
        return invalid('planWork: there is no plan to work on', ('planWork',))
    if isinstance(exc, PlanFinished):
        return ProjectPlanRefusedError(_('The plan {name} is marked as finished, so no agent takes a task of it.').format(name=exc.name),
                                       {'reason': 'finished', 'id': exc.id, 'name': exc.name})
    if isinstance(exc, TaskHeld):
        holder = exc.task['holder']
        return ProjectPlanRefusedError(_('Another agent is at work on task {number}, in {title}.').format(number=exc.task['number'], title=visible_line(holder['title'])),
                                       {'reason': 'taskHeld', 'task': task_row(exc.task)})
    if isinstance(exc, TaskDone):
        return ProjectPlanRefusedError(_('Task {number} is marked done.').format(number=exc.task['number']), {'reason': 'taskDone', 'task': task_row(exc.task)})
    if isinstance(exc, (TaskChanged, TaskOut, TaskMarked)):
        number, out = exc.task['number'], exc.task['out_at'] is not None
        words, reason = (
            (_('Task {number} was taken out, so nothing was saved.'), 'taskOut') if out else
            (_('Task {number} was marked or given a result since, so nothing was saved.'), 'taskMarked') if isinstance(exc, TaskMarked) else
            (_('Task {number} was changed since, so nothing was saved.'), 'taskChanged'))
        return ProjectPlanRefusedError(words.format(number=number), {'reason': reason, 'task': task_row(exc.task)})
    if isinstance(exc, TooManyTasks):
        return ProjectPlanRefusedError(_('A plan may have at most {most} tasks that are not taken out, so nothing was saved.').format(most=MOST_TASKS),
                                       {'reason': 'manyTasks', 'most': MOST_TASKS})
    if isinstance(exc, WordsRefused):
        words = (_('A task must have a text.') if not exc.size else
                 _('This task has {size} characters, and a task may have at most {most}, so nothing was saved.') if exc.field == 'text' else
                 _('This result has {size} characters, and a result may have at most {most}, so nothing was saved.'))
        return ProjectPlanRefusedError(words.format(size=exc.size, most=exc.most), {
            'field': exc.field, 'reason': 'long' if exc.size else 'empty', 'number': exc.number, 'size': exc.size, 'most': exc.most})
    return None


def not_started(exc: Exception) -> EngineError:
    """What the store refused of a run that was to be made, which is not: `refused`, but in words that say nothing was sent, with both texts where the task was reworded
    since what the message was written for (`data.was`, null where that is not known, and `data.task`)."""
    if isinstance(exc, TaskOut):
        found = ProjectPlanRefusedError(_('Task {number} was taken out, so nothing was sent.').format(number=exc.task['number']),
                                        {'reason': 'taskOut', 'task': task_row(exc.task)})
    elif isinstance(exc, TaskChanged):
        found = ProjectPlanRefusedError(_('Task {number} was changed since, so nothing was sent.').format(number=exc.task['number']),
                                        {'reason': 'taskChanged', 'task': task_row(exc.task)})
    elif isinstance(exc, (PlanGone, WorkChanged)):  # it was sent for a task, and its session, or its draft, works on no plan now, or on none of its tasks
        words = _('What this tab works on was changed meanwhile, so nothing was sent.')
        return ProjectPlanRefusedError(words, {'reason': 'workChanged'}) if isinstance(exc, WorkChanged) else ProjectPlanNotFoundError(words, {'id': exc.id} if exc.id is not None else {})
    else:
        return refused(exc)
    return ProjectPlanRefusedError(found.message, {**found.data, 'was': exc.was})


def next_work(found: Next) -> dict:
    """What the next run of a session is for, as `sessions/get` says it (`plan_work_store.next_of`): `for`, and of a review `mayChangeFiles` as `planWork` does; the `task` the session
    works on, as it is now, and what the session's last run for it went by (`was`, `{text, section}`, null where there was none); `done`, that this is done, so that the run is for the plan; and why the run would not be made (`refused`), in words."""
    work, exc = found.work, found.refused
    made: dict = {'for': work.purpose, **({'mayChangeFiles': True} if work.may_change else {}), **({'task': task_row(found.task), 'was': found.was} if found.task is not None else {}),
                  **({'done': True} if found.done else {})}
    if exc is not None:
        made['refused'] = _('Task {number} of the plan was taken out.').format(number=exc.task['number']) if isinstance(exc, TaskOut) else refused(exc).message
    return made


def _diagram_refused(exc: Exception) -> Optional[EngineError]:
    """What the store refused of the diagrams a plan shows as it is approved, or a session's plan brings, as a call says it; None for what is of none."""
    if isinstance(exc, DiagramsChanged):
        return ProjectPlanRefusedError(_('A diagram that this plan shows was drawn again or removed since you looked at it, so nothing was approved. Look at it '
                                         'again.'), {'reason': 'diagramsChanged', 'diagrams': exc.diagrams})
    if isinstance(exc, DiagramsTaken):
        return ProjectPlanRefusedError(_('This project already has diagrams named {names}, so nothing was saved. Give each another name, or use the one of the '
                                         'project.').format(names=', '.join(exc.names)), {'reason': 'diagramsTaken', 'names': exc.names})
    if isinstance(exc, NewNameTaken):
        return ProjectPlanRefusedError(_('The name {name} is used for another diagram, so nothing was saved.').format(name=exc.new),
                                       {'reason': 'diagramNameTaken', 'diagram': exc.name, 'name': exc.new})
    if isinstance(exc, NoDiagramName):
        return ProjectPlanRefusedError(_('The name of a diagram has only lower-case letters, digits and hyphens, begins with a letter and is at most {most} '
                                         'characters long, so nothing was saved.').format(most=NAME_MOST), {
                                           'reason': 'diagramName', 'most': NAME_MOST, **({'diagram': exc.name} if exc.name is not None else {})})
    if isinstance(exc, NotInProject):
        return ProjectPlanRefusedError(_('This project has no diagram named {name}, so nothing was saved.').format(name=exc.name),
                                       {'reason': 'diagramGone', 'diagram': exc.name})
    if isinstance(exc, TooManyDiagrams):
        return ProjectPlanRefusedError(_('This project would have more than {most} diagrams, which is the most it may have, so nothing was saved. Remove one '
                                         'first.').format(most=MOST_DIAGRAMS), {'reason': 'manyDiagrams', 'most': MOST_DIAGRAMS})
    return None


def refused(exc: Exception) -> EngineError:
    """What the store refused, as a call says it."""
    if isinstance(exc, NameTaken):
        return ProjectPlanRefusedError(_('Another plan of this project is named {name}.').format(name=exc.name),
                                       {'field': 'name', 'reason': 'taken', 'name': exc.name})
    if isinstance(exc, TooManyPlans):
        return ProjectPlanRefusedError(_('This project has {most} plans that are not finished, which is the most it may have. Mark one as '
                                         'finished or delete one first.').format(most=MOST_PLANS), {'reason': 'many', 'most': MOST_PLANS})
    if isinstance(exc, DocumentTooLarge):
        return ProjectPlanRefusedError(
            _('This plan would be {size} bytes long, and a plan may have at most {most}, so nothing was saved. Move some of its sections to a '
              'plan of their own, and link to that from this one, as plan:N with its number.').format(size=exc.size, most=MOST_DOCUMENT_BYTES),
            {'field': 'text', 'reason': 'long', 'size': exc.size, 'most': MOST_DOCUMENT_BYTES})
    if isinstance(exc, NewerVersion):
        newest = version_row(exc.newest)
        return ProjectPlanRefusedError(_('Version {version} of this plan was written since, so nothing was saved.').format(version=newest['version']),
                                       {'reason': 'newer', 'newest': newest})
    if isinstance(exc, TextChanged):
        words = _('This text was written on in another window since, so it was not discarded.') if exc.giving_up else _('This text was written on in another window since, so nothing was kept.')
        return ProjectPlanRefusedError(words, {'reason': 'textChanged', 'text': text_row(exc.found)})
    if isinstance(exc, TextTooLarge):
        return ProjectPlanRefusedError(_('This text is {size} bytes long, and a text that is not saved is kept up to {most} bytes, so it was not kept.').format(
            size=exc.size, most=MOST_TEXT_BYTES), {'field': 'text', 'reason': 'long', 'size': exc.size, 'most': MOST_TEXT_BYTES})
    if isinstance(exc, TooManyComments):
        return ProjectPlanRefusedError(_('A plan may have at most {most} comments that no agent has read, so nothing was saved. Send or remove some first.').format(
            most=MOST_COMMENTS), {'reason': 'manyComments', 'most': MOST_COMMENTS})
    if isinstance(exc, CommentOnItsWay):
        return ProjectPlanRefusedError(_('This comment is on its way to an agent, so it can be neither changed nor removed.'), {'reason': 'commentOnItsWay'})
    if isinstance(exc, CommentsMoved):
        return ProjectPlanRefusedError(_('The comments have changed since, so none was sent. Look at them again.'), {'reason': 'commentsMoved'})
    if isinstance(exc, CommentTooLong) and exc.field == 'text':
        return ProjectPlanRefusedError(_('This comment has {size} characters, and a comment may have at most {most}, so nothing was saved.').format(
            size=exc.size, most=exc.most), {'field': 'text', 'reason': 'long', 'size': exc.size, 'most': exc.most})
    if isinstance(exc, CommentTooLong):
        return invalid(f'{exc.field}: {exc.size} characters, where a comment may have at most {exc.most}', (exc.field,))
    if isinstance(exc, NoSuchVersion):
        return invalid(f'version: the plan has no version {exc.version}', ('version',))
    if isinstance(exc, VersionGone):
        return ProjectPlanRefusedError(_('This version is no longer kept.'), {'reason': 'versionGone', 'version': exc.version})
    if isinstance(exc, OtherApproved):
        return ProjectPlanRefusedError(_('Version {version} of this plan was approved since, so no approval was taken back.').format(version=exc.version),
                                       {'reason': 'otherApproved', 'version': exc.version})
    if isinstance(exc, VersionEmpty):
        return ProjectPlanRefusedError(_('The plan was cleared in this version, so it has no text.'),
                                       {'reason': 'versionEmpty', 'version': exc.version})
    if isinstance(exc, PlanBusy):
        return ProjectPlanBusyError(_('Runs that work on this plan are not finished, so it cannot be deleted yet. You can mark it as finished '
                                      'instead.'), {'id': exc.id, 'runs': unfinished_runs(exc.runs)})
    if isinstance(exc, SessionGone):
        return SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': str(exc)})
    if isinstance(exc, NoProject):
        return ProjectPlanRefusedError(_('This session is in no project, so its plan cannot become a project plan.'), {'reason': 'noProject'})
    if isinstance(exc, NothingToCopy):
        return ProjectPlanRefusedError(_('This session has no plan.'), {'reason': 'noPlan'})
    of_part = _task_refused(exc) or _diagram_refused(exc)
    if of_part is not None:
        return of_part
    if isinstance(exc, ProjectError):
        return project_refused(exc)
    raise exc


# What the store and the calls refuse with.
REFUSALS = (ProjectError, NameTaken, DocumentTooLarge, NewerVersion, SessionGone)


class ProjectPlanCalls(own.Part):
    """The engine's calls on the plans of a project (`Engine` is made of this)."""
    _sessions_changed: Callable[[list], None]
    _diagrams_changed: Callable[[str, List[str]], None]
    _takes_message: Callable[..., bool]
    _give_message: Callable[..., None]

    def _init_project_plans(self) -> None:
        self._learned: Dict[Tuple[str, str], Optional[int]] = {}  # by (the host's id, the model), None for not known
        self._agents_ended = 0

    def _plans_refusal(self, caller: Any, project_id: Optional[str]) -> Optional[ClientNotPermittedError]:
        """Why `caller` (the server's) may not read the plans of the project `project_id`, or None when it may. Asked before any plan is looked for, so that no refusal tells of one.

        Who is not marked may, and in process, where there is no caller, the window's own engine. One that is marked, a program Tureen started, may read what the run it works for
        (`Caller.run`, which the server found by its parents) is given: the plans of the project that run began in, wherever its session is now, where the agent that had the program
        started is given them itself (`Caller.given_plans`, by `presets.given_plans`: none of a recipe's run or of one with **Project Plans** off, and no sub-agent without the tool
        that reads them). Where no run is known, its agent is given none, or the plans are another project's, or `project_id` is None, it may not; the reason is the first of these
        that holds (`NO_PLANS`)."""
        if caller is None or not caller.marked:
            return None
        run = self.run_store.get_run(caller.run) if caller.run is not None else None
        began_in = self.project_store.of_run(run['id']) if run is not None and caller.given_plans else None
        if began_in is not None and began_in['id'] == project_id:
            return None
        reason = PLANS_UNTOLD if run is None else PLANS_NOT_GIVEN if began_in is None else PLANS_ELSEWHERE
        return ClientNotPermittedError(NO_PLANS[reason], {'reason': reason})

    def _plans_kept_back(self, caller: Any) -> Optional[Callable[[str], bool]]:
        """For one call or stream of `caller` (the server's): None where nothing of a run's log is kept from it, as from the person's own window and terminal; else a function that says whether
        the plan tools' calls in the log of a run are (`plan_work.KeptBack`), by that run's id. They are where it may not read the plans of the project **that** run began in, wherever its
        session is now (`_plans_refusal`); of a run in no project too, and in one deleted since. Each project is asked of once."""
        if caller is None or not caller.marked:
            return None
        kept: Dict[Optional[str], bool] = {}

        def of_run(run_id: str) -> bool:
            project_id = (self.project_store.of_run(run_id) or {}).get('id')
            if project_id not in kept:
                kept[project_id] = self._plans_refusal(caller, project_id) is not None
            return kept[project_id]
        return of_run

    def _check_plans(self, caller: Any, project_id: str) -> None:
        refusal = self._plans_refusal(caller, project_id)
        if refusal is not None:
            raise refusal

    def _check_plan(self, caller: Any, plan_id: str) -> None:
        """The same of a plan asked for by its id alone, which says no project. Whether the caller may read any is asked first; then a plan there is not is refused as
        it is to anyone, and one of another project as that project is."""
        refusal = self._plans_refusal(caller, None)
        if refusal is None:
            return
        if refusal.data['reason'] != PLANS_ELSEWHERE:
            raise refusal
        found = self.project_plan_store.get(plan_id)
        if found is None:
            raise refused(PlanGone(plan_id))
        self._check_plans(caller, found['project_id'])

    def _plans_changed(self, project_id: str, plan_ids: List[str]) -> None:
        """Tell the windows that these plans of the project changed; nothing for none."""
        if plan_ids:
            self._changed(own.PROJECT_PLANS_CHANGED, {'projectId': project_id, 'planIds': plan_ids})

    def _tell_plans(self, plans: Iterable[Tuple[str, str]]) -> None:
        """Tell the windows that these changed, each (its project's id, its own)."""
        for project_id, plan_id in plans:
            self._plans_changed(project_id, [plan_id])

    def _also_told(self, ask: Callable[..., list], *given: Any) -> list:
        """The plans to be told of beside a change, as the store gives them (`ask(*given)`); none where that fails, which is logged: the change is made all the same, and told."""
        try:
            return ask(*given)
        except Exception:
            log.exception('Which plans are to be told of beside a change could not be read')
            return []

    def _write_plan(self, job: Callable[[], Any]) -> Any:
        try:
            return self.write(job)
        except REFUSALS as exc:
            raise refused(exc) from None

    def _worker_rows(self, found: List[dict], holder) -> List[dict]:
        return [worker_row(each, each['run_id'] is not None and self._takes_message(each['run_id'], each['run_state'], holder)) for each in found]

    def _comments(self, plan_id: str) -> List[dict]:
        """The plan's comments that no agent read. The rows of those one did go here where they did not as it read them, as the daemon stopped there."""
        found, read = self.project_comment_store.all(plan_id)
        if read:
            try:
                self.write(lambda: self.project_comment_store.drop_read([plan_id]))
            except Exception:  # the store's own error too: the plan is read all the same
                log.exception('The comments of the plan %s that were read could not be taken away', plan_id)
        return [comment_row(each) for each in found]

    def _comments_read(self, message_id: str) -> None:
        """The message is in its run's log: the comments that went in it go, and the windows are told."""
        plans = self.project_comment_store.went_in(message_id)
        if plans:
            try:
                self.write(lambda: self.project_comment_store.drop_read([plan_id for _project, plan_id in plans]))
            finally:
                self._tell_plans(plans)

    def message_dropped(self, message_id: str, until: Optional[float] = None) -> None:
        """A run was sent this message and no agent will read it: the comments on a plan that went in it are not sent, and the windows are told. What the store raises is raised; `until` is as
        `Engine.write` has it. Never from inside a transaction."""
        plans = self.project_comment_store.went_in(message_id)
        if plans:
            self.write(lambda: self.project_comment_store.unmark(message_id), until)
            self._tell_plans(plans)

    def _comments_left(self) -> None:
        """As the engine starts: what went to a run that waits and that it did not read is not sent. A run that waits has dropped it, and the process ended before that was kept."""
        try:
            for message_id in self.project_comment_store.dropped():
                self.message_dropped(message_id)
        except Exception:
            log.exception('The comments that runs waiting for an answer did not read could not be taken back')

    def _whole_plan(self, plan_id: str, holder=None, to_person: bool = True) -> dict:
        """A plan as `projectPlans/get` gives it to this connection; the plan's own refusal where it is gone. Not `to_person`, without `own.PLAN_FOR_A_PERSON`, none of which is then
        read, and so nothing is written."""
        with self.connections.connection() as conn:
            conn.execute('BEGIN')  # one state of the plan, of its newest text and of its tasks
            store = self.project_plan_store
            found = store.get(plan_id)
            if found is None:
                raise refused(PlanGone(plan_id))
            newest = store.version(plan_id) if found['marked'] else None
            tasks, out = self.project_task_store.both(plan_id)
            workers, more = self.plan_work_store.workers([plan_id])[plan_id] if to_person else ([], 0)
            unsaved = self.project_text_store.about(plan_id) if to_person else None
            changed = self.project_task_store.changed_since(plan_id, found['approved']['tasks']) if found['approved'] is not None else None
        marks = []
        if found['marked']:
            sections = Sections(newest['text'] if newest is not None else '')
            for kept in found['marked']:
                state, section = sections.find(kept)
                marks.append({'section': kept, 'state': state,
                              **({'name': section.name, 'tokens': section.tokens} if section is not None and state == FOUND else {})})
        made = row(found)
        if changed is not None:
            made['approved']['changed'] = _kinds(changed)
        made.update({'everyAgent': marks, 'linksTo': found['links_to'], 'linkedFrom': found['linked_from'],
                     'versions': [version_row(each) for each in found['versions']], 'tasks': [task_row(each) for each in tasks],
                     'tasksOut': [task_row(each) for each in out]})
        if not to_person:
            return made
        return {**made, 'workers': self._worker_rows(workers, holder), 'workersMore': more,
                'noteShare': self._note_share(found['project_id']),
                'unsaved': None if unsaved is None else {'from': unsaved['made_from'], 'at': rec.timestamp(unsaved['at'])},
                'comments': self._comments(plan_id)}

    def _note_share(self, project_id: str) -> Optional[int]:
        """About how many tokens the note of a plan may take for the model a new agent of the project begins with, by the settings it begins with (`agent.context.result_tokens`, which a
        run's note goes by too): the model of the project's default, or the setting's. None where no such model is set, or its context is not known: its host is not asked."""
        project, app = self.project_store.get(project_id), self.context
        if project is None or app is None:
            return None
        target, settings = begins_with(self, project['defaults'].get('agent'))
        if target is None or self.storage.get_host(target['hostId']) is None:
            host, model = quick_model.choice({DEFAULT_MODEL.key: self.settings_store.resolve(DEFAULT_MODEL.key, 'agent').value}, self.storage.get_all_hosts())
            target = {'hostId': host['id'], 'model': model} if host and model else None
        if target is None:
            return None
        known = known_context(app, target) or self._learned_context(target['hostId'], target['model'])  # where its host says it only once the model is loaded
        if known is None:
            return None
        begins = {'overrides': {key: settings[key] for key in (RESULT_SHARE, MAX_RESULT) if key in settings}}
        try:
            share, most = (self.settings_store.resolve(key, 'agent', session=begins).value for key in (RESULT_SHARE, MAX_RESULT))
        except (MalformedSettings, SettingRefused):  # kept by another version: a run with it is refused, and a plan is read all the same
            return None
        return contexts.result_tokens(share, most, known)

    def _learned_context(self, host_id: str, model: str) -> Optional[int]:
        """`RunStore.learned_context`, which goes through the logs of many runs, kept until an agent's run ends (`_agent_ended`): a plan is read at each change of it."""
        key = host_id, model
        with self._lock:
            if key in self._learned:
                return self._learned[key]
            ended = self._agents_ended
        found = self.run_store.learned_context(host_id, model)
        with self._lock:
            if ended == self._agents_ended:  # else a run that ended meanwhile may say another
                while len(self._learned) >= LEARNED_MODELS:
                    del self._learned[next(iter(self._learned))]
                self._learned[key] = found
        return found

    def _agent_ended(self) -> None:
        """An agent's run ended, and may have learned a context."""
        with self._lock:
            self._learned.clear()
            self._agents_ended += 1

    def list_project_plans(self, params: Any, holder=None, caller=None) -> dict:
        """`projectPlans/list`: the plans of the project `projectId`, those that are not finished first, by their numbers, without a text: each its
        `id`, `number`, `name`, when it was made, changed and finished (`finishedAt`, null for not), the `newest` version's `{version, at, size}`, null for
        none, the approval (`approved`: `{version, at, diagrams, tasks, since}`, null for none, `since` how many tasks were `added`, `takenOut`, `reworded` or given
        an `otherSection` since), how many tasks there are and are done (`taskCounts`, those taken out left out), and how many `sessions` work on it.

        With `overview` each that is not finished has besides what the project's page shows of it: the `workers` at work on it, as `projectPlans/get` has them, and no others; `next`, its next tasks,
        `own.PLAN_NEXT` at most and none that is done, those a run holds first, then those in progress that no run holds, then those still to do, each by its place, with the `number`, `text`,
        `status`, `contextId`, `marked`, `holder` and `last` it has there; and how many more are not done (`tasksMore`). No document is read for it, and no run's log where no agent is at work.

        With `task`, the `number` of a task of the plan `planId`, that `task` too, as `projectPlans/get` has it, one that was taken out as well: for a tab with no session, whose first run is to
        do it or review it. Null where the project has no such plan, or that no such task.

        A program an agent started (`caller`, the server's, is marked) is refused the plans it may not read (`_plans_refusal`), and is given no `workers`."""
        params = own.params('projectPlans/list', self._in(params))
        project_id, to_person = params['projectId'], caller is None or not caller.marked
        self._check_plans(caller, project_id)
        with self.connections.connection() as conn:
            conn.execute('BEGIN')  # one state of the plans, of their tasks and of the runs
            if self.project_store.get(project_id) is None:
                raise project_refused(ProjectGone(project_id))
            plans = self.project_plan_store.plans(project_id)
            shown = [found['id'] for found in plans if found['finished_at'] is None] if params.get('overview') else []
            workers = self.plan_work_store.workers(shown, at_work_alone=True) if shown and to_person else {}
            tasks = self.project_task_store.next_of(shown, own.PLAN_NEXT) if shown else {}
            asked = params.get('task')
            named = self._plan_task(conn, asked) if asked is not None and any(found['id'] == asked['planId'] for found in plans) else None
        made = {plan_id: {**({'workers': self._worker_rows(workers[plan_id][0], holder)} if to_person else {}),
                          'next': [next_row(each) for each in tasks[plan_id][0]], 'tasksMore': tasks[plan_id][1]} for plan_id in shown}
        return self._out({'plans': [{**row(found), **made.get(found['id'], {})} for found in plans], **({'task': named} if asked is not None else {})})

    @staticmethod
    def _plan_task(conn: Any, asked: dict) -> Optional[dict]:
        try:
            return task_row(one(conn, asked['planId'], asked['number']))
        except TaskGone:
            return None

    def get_project_plan(self, params: Any, holder=None, caller=None) -> dict:
        """`projectPlans/get`: a plan as the list has it, with its `versions` kept, newest first and without their texts; its sections for every agent
        (`everyAgent`), each as it is kept (`section`) and its `state` in the newest version, `found` with its `name` and `tokens` there, `gone`, or `lost`
        where it can no longer be told apart; and the plans its newest version links to and those that lead to it (`linksTo`, `linkedFrom`);
        and its `tasks` in their places, and those taken out (`tasksOut`), each as `project_task_store` has it: from which `revision` and `state` it is changed, its
        `section` and whether the newest version has it, its `result`, what it was done by (`doneBy`), who `marked` and who `changed` it last, the session that took it last
        (`contextId`), the run at work on it (`holder`, null for none, with its session's `title` and `state`), and, of one in progress that no run holds, how the run that held it last
        ended (`last`, its `state` `failed`, `stopped` or `finished`, null where there is none).

        And who works on it, `workers` and how many more there are (`workersMore`): each session that is to, or whose run that is not finished does or holds a task of it, with its `title`
        and `state`, what it is `for` and which `task`, by that run (`taskId`), or else, and while it is compacted, by the session, and the highest `version` the run was given, read or wrote, and whether that run takes a message now
        (`takesMessage`, as `SendMessage` of this window's would: not one that waits, is paused or queued, a compact, a recipe's fixed steps or one that uses a ChatGPT plan by another window); those at work first, all of them. Of an approval also which tasks `changed` since, by their numbers, as `since` counts them. And `noteShare`, about how many tokens the note an agent is given of the plan
        may take for the model the project begins with, null where that is not known. And `unsaved`, that the person's text for the document is kept and not saved (`projectPlans/text`): `{from, at}`, null for none. And
        `comments`, those of the person's that no agent read, the oldest first (`projectPlans/changeComments`): of one that was sent, `sentTo` which run (`taskId`), its session and the `title` of that,
        null where the run was deleted, and whether it is `onItsWay` there (`projectPlans/sendComments`), or the run ended and did not read it.
        ProjectPlanNotFoundError where there is none. A program an agent started (`caller` is marked) is refused one it may not read (`_plans_refusal`), and is given a plan
        without what is a person's to know of it (`own.PLAN_FOR_A_PERSON`)."""
        plan_id = own.params('projectPlans/get', self._in(params))['id']
        self._check_plan(caller, plan_id)
        return self._out(self._whole_plan(plan_id, holder, to_person=caller is None or not caller.marked))

    def put_project_plan(self, params: Any, holder=None) -> dict:
        """`projectPlans/put`: make a plan of the project `projectId`, by `name`; or change the one of `id`: its `name`, whether it is `finished`, and its
        sections for every agent: those to take out, as `projectPlans/get` gave them (`removeEveryAgent`), and then those to add, by their `names` in a
        `version` (`addEveryAgent`). `{plan, created}`. ProjectPlanRefusedError, in words, for a name that does not fit or that another plan of
        the project has, a finished one too, and for more plans that are not finished than a project may have; nothing is then kept."""
        params = own.params('projectPlans/put', self._in(params))
        self._check_name(params)
        store, plan_id = self.project_plan_store, params.get('id')
        if plan_id is None:
            made = self._write_plan(lambda: store.make(params['projectId'], params['name']))
        else:
            made = plan_id
            added = self._sections_named(plan_id, params['addEveryAgent']) if 'addEveryAgent' in params else lambda _marks: []
            self._write_plan(lambda: store.change(plan_id, params.get('name'), params.get('finished'), added, params.get('removeEveryAgent', ())))
        plan = self._whole_plan(made, holder)
        # One that is made may have been linked to by its number before.
        self._plans_changed(plan['projectId'], [made, *(self._also_told(store.linked, made) if plan_id is None or {'name', 'finished'} & set(params) else ())])
        return self._out({'plan': plan, 'created': plan_id is None})

    @staticmethod
    def _check_name(params: dict) -> None:
        try:
            check_words(params)
        except ProjectRefusedError as exc:
            raise ProjectPlanRefusedError(exc.message, exc.data) from None

    def _sections_named(self, plan_id: str, given: dict) -> Callable[[List[dict]], List[dict]]:
        """What gives, for the marks there are, those to add to them (`ProjectPlanDatabase.change`): the sections of a version by their names in it, each as
        it is kept, without those that a mark stands for already."""
        found = self.project_plan_store.version(plan_id, given['version'])
        if found is None:
            raise refused(PlanGone(plan_id) if self.project_plan_store.get(plan_id) is None else VersionGone(given['version']))
        sections, chosen = Sections(found['text']), []
        for name in given['names']:
            section = sections.named(name)
            if section is None:
                raise invalid(f'addEveryAgent: version {given["version"]} has no section {name!r}', ('addEveryAgent', 'names'))
            chosen.append(section)

        def added(marks: List[dict]) -> List[dict]:
            marked = [sections.find(each)[1] for each in marks]  # one may be kept in another form, from before another section was alike
            return [sections.keep(section) for section in chosen if section not in marked]
        return added

    def delete_project_plan(self, params: Any) -> dict:
        """`projectPlans/delete`: delete a plan with its versions; whether there was one. The sessions that worked on it work on none and are told as changed,
        and the links to it stay as words. ProjectPlanBusyError, `data.runs` naming them, while runs that work on it or hold one of its tasks are not finished."""
        plan_id, store = own.params('projectPlans/delete', self._in(params))['id'], self.project_plan_store
        linked = self._also_told(store.linked, plan_id)
        found, sessions, deleted = self._write_plan(lambda: (store.get(plan_id), store.sessions_on(plan_id), store.delete(plan_id)))
        if deleted:
            self._plans_changed(found['project_id'], [plan_id, *linked])
            if sessions:
                self._sessions_changed(sessions)
        return self._out({'deleted': deleted})

    def project_plan_version(self, params: Any, caller=None) -> Optional[dict]:
        """`projectPlans/version`: a version of a plan, the newest without `version`: its `text`, and the list of its `sections` in their order (`plan_sections`),
        each its heading's `level`, `words` and `name`, and about how many `tokens` it has with the smaller ones in it; what stands before the first heading is
        one of level 0 with no name. Null where that version is not kept, or the plan has none. A program an agent started (`caller` is marked) is refused one of a plan it may not read."""
        params = own.params('projectPlans/version', self._in(params))
        self._check_plan(caller, params['id'])
        store = self.project_plan_store
        found = store.version(params['id'], params.get('version'))
        if found is None:
            if store.get(params['id']) is None:
                raise refused(PlanGone(params['id']))
            return self._out(None)
        return self._out({**version_row(found), 'text': found['text'], 'sections': [
            {'level': each.level, 'words': each.words, 'name': each.name, 'tokens': each.tokens} for each in Sections(found['text']).all]})

    def write_plan_version(self, params: Any) -> dict:
        """`projectPlans/write`: write the person's `text` as the plan's next version, made `from` the version of that number, null for none. `{version, written, tasksLeft}`: that
        version, or the newest with nothing written where it has the same text, and the tasks whose section the text no longer has and the version before it had. ProjectPlanRefusedError, in words: `data.reason` `newer`, with the `newest`
        version, where another was written since; and `long`, with both figures. `keptText` is the revision of the
        text that was not saved (`projectPlans/text`) and is this one: it is taken away in the same transaction, also where nothing is written; one kept since by another window stays."""
        params = own.params('projectPlans/write', self._in(params))
        plan_id, text, made_from = params['id'], cleaned(params['text']), params['from']

        def make(newest: Optional[dict]) -> str:
            number = newest['version'] if newest is not None else None
            if made_from is not None and made_from > (number or 0):
                raise invalid(f'from: the plan has no version {made_from}', ('from',))
            if newest is not None and number != made_from and newest['text'] != text:
                raise NewerVersion(newest)
            return text
        kept = params.get('keptText')
        return self._version_written(plan_id, lambda: self.project_plan_store.write(
            plan_id, make, PERSON, keep=self.plan_work_store.in_use(plan_id), kept_text=kept), kept is not None)

    def project_plan_text(self, params: Any) -> Optional[dict]:
        """`projectPlans/text`: the `text` of a plan's document that the person is writing and has not saved, the version it was begun `from` (null where the plan had
        none), its `revision` and when it was kept (`at`); null for none."""
        plan_id = own.params('projectPlans/text', self._in(params))['id']
        found = self.project_text_store.get(plan_id)
        if found is None and self.project_plan_store.named(plan_id) is None:
            raise refused(PlanGone(plan_id))
        return self._out(None if found is None else text_row(found))

    def keep_plan_text(self, params: Any) -> dict:
        """`projectPlans/keepText`: keep the person's `text`, begun `from` that version, in place of the one of this `revision`, null where the window knows of none; or give that one up
        (`text` null). The `revision` it has now, null for one given up. ProjectPlanRefusedError, in words: `data.reason` `textChanged`, with the `text` that is there as
        `projectPlans/text` gives it, where another window kept one since; and `long`, with both figures."""
        params = own.params('projectPlans/keepText', self._in(params))
        plan_id, store = params['id'], self.project_plan_store
        text = None if params['text'] is None else cleaned(params['text'])
        (revision, told), project_id = self._write_plan(
            lambda: (self.project_text_store.keep(plan_id, text, params['from'], params['revision']), store.project_of(plan_id)))
        if told:
            self._plans_changed(project_id, [plan_id])
        return self._out({'revision': revision})

    def change_plan_comments(self, params: Any) -> dict:
        """`projectPlans/changeComments`: the person's comments on the plan that no agent read: those to `add`, those to `change`, each whole and by the `id` it has now, and those to `remove`, by
        theirs, all in one transaction or none: the `comments` there are then, the oldest first. A comment's `id` is another with each change: of one that was changed, sent or removed since a new
        one is made, and one to remove that is there no longer is passed over. One that is there word for word is not added again. ProjectPlanRefusedError, in words, for a text that is too long,
        for more comments than a plan may have, and for one to change or remove that is on its way to an agent."""
        params = own.params('projectPlans/changeComments', self._in(params))
        plan_id, store = params['id'], self.project_comment_store

        def whole(each: dict) -> dict:
            return {**each, **{name: cleaned(each[name]).strip() for name in ('quote', 'heading', 'text')}, 'named': each['diagram'] and each['named']}
        add, change = ([whole(each) for each in params.get(name, ())] for name in ('add', 'change'))
        (comments, changed), project_id = self._write_plan(lambda: (store.change(plan_id, add, change, params.get('remove', ())), self.project_plan_store.project_of(plan_id)))
        if changed:
            self._plans_changed(project_id, [plan_id])
        return self._out({'comments': [comment_row(each) for each in comments]})

    def send_plan_comments(self, params: Any, holder=None) -> dict:
        """`projectPlans/sendComments`: send these `comments`, by the `id` each has now, in one message, whose `text` the window made of them, to the run `taskId`, as a message of this window's to a run
        that works (`SendMessage`). They are on their way until it is in the run's log, and then no comments of the plan's any more; where the run ends before, they are there as before. The `comments` there
        are then, as `projectPlans/get` has them. ProjectPlanRefusedError, in words, with nothing sent, where one of them is no longer there or is on its way already; and the refusal of the
        message where the run takes none, with none of them on its way."""
        params = own.params('projectPlans/sendComments', self._in(params))
        plan_id, store, message_id = params['id'], self.project_comment_store, str(uuid.uuid4())
        sent = rec.read_send(rec.send_params(rec.message(message_id, rec.ROLE_USER, [rec.text_part(params['text'])], task_id=params['taskId'])))

        def mark() -> str:
            project_id = self.project_plan_store.project_of(plan_id)
            store.mark(plan_id, params['comments'], params['taskId'], message_id)
            return project_id
        project_id = self._write_plan(mark)
        try:
            self._give_message(sent, holder)
        except Exception:
            try:
                self.write(lambda: store.unmark(message_id))
            except Exception:  # the store's own error too: what is raised is why the message did not go
                log.exception('The comments that did not go to the run %s are not sent, which could not be kept', params['taskId'])
            self._plans_changed(project_id, [plan_id])  # who read them meanwhile has them on their way
            raise
        self._plans_changed(project_id, [plan_id])
        return self._out({'comments': self._comments(plan_id)})

    def restore_plan_version(self, params: Any) -> dict:
        """`projectPlans/restore`: write the text of a kept `version` again as the newest, the person's own; as `projectPlans/write` answers. ProjectPlanRefusedError
        where it is not kept or has no text."""
        params = own.params('projectPlans/restore', self._in(params))
        plan_id = params['id']
        return self._version_written(plan_id, lambda: self.project_plan_store.restore(plan_id, params['version'], keep=self.plan_work_store.in_use(plan_id)))

    def _version_written(self, plan_id: str, job: Callable[[], tuple], of_kept: bool = False) -> dict:
        """The answer of a write, of a text that was kept where `of_kept`: the windows are told that it is no longer there, also where nothing was written."""
        store = self.project_plan_store
        (version, written, left), project_id = self._write_plan(lambda: (job(), store.project_of(plan_id)))
        if written or of_kept:
            self._plans_changed(project_id, [plan_id, *(self._also_told(store.links_changed, plan_id, version['version']) if written else ())])
        return self._out({'version': None if version is None else version_row(version), 'written': written, 'tasksLeft': left})

    def approve_plan_version(self, params: Any) -> dict:
        """`projectPlans/approve`: keep the person's approval of a `version`, with the revision of each task there is, in place of the one there was; the plan, as the list has it. `diagrams`
        is the version of each of the project's diagrams the text shows, by name, as the person was shown them, left out for none: the newest, or what the approval of this same version names. ProjectPlanRefusedError where
        the version is not kept or has no text, and with `data.reason` `diagramsChanged`, and the `diagrams` that are there now, where one of them is another or is gone."""
        params = own.params('projectPlans/approve', self._in(params))
        return self._approval(params['id'], lambda: self.project_plan_store.approve(params['id'], params['version'], params.get('diagrams', {})))

    def take_back_plan_version(self, params: Any) -> dict:
        """`projectPlans/takeBack`: take the approval back, also where there is none; the plan, as the list has it. `version` is the one the person was shown as approved:
        ProjectPlanRefusedError, with `data.reason` `otherApproved` and the `version` that is, where another one is approved by now, and nothing is taken back."""
        params = own.params('projectPlans/takeBack', self._in(params))
        return self._approval(params['id'], lambda: self.project_plan_store.take_back(params['id'], params.get('version')))

    def change_plan_tasks(self, params: Any) -> dict:
        """`projectPlans/changeTasks`: the person's `changes` of the tasks of a plan, all of them or none (`ProjectTaskDatabase.change`, which says their form):
        `{tasks, written}`, the tasks named and made, in their order, as they are now, with the run at work on each. ProjectPlanRefusedError, in words, with `data.reason` and, for
        a task that was changed, marked or taken out since, that `task` as it is now."""
        params = own.params('projectPlans/changeTasks', self._in(params))
        plan_id, store = params['id'], self.project_plan_store
        changes = [{**change, **{name: cleaned(change[name].strip()) for name in ('text', 'result') if name in change}} for change in params['changes']]
        (tasks, written), project_id = self._write_plan(lambda: (self.project_task_store.change(plan_id, changes), store.project_of(plan_id)))
        if written:
            self._plans_changed(project_id, [plan_id])
        return self._out({'tasks': [task_row(each) for each in tasks], 'written': written})

    def copy_session_plan(self, params: Any, holder=None) -> dict:
        """`projectPlans/copySession`: make a plan, under a `name`, of the one a session has, in the project the session is in: its plan document is the first
        version, its steps the tasks, the session's named diagrams which the document shows are the project's, and the session works on the plan from then on, its own staying as it is. All of it, or nothing
        (`ProjectPlanDatabase.copy`). The `plan`. `diagrams` says, by the name of a diagram that the project has one of, what becomes of the session's: another name, which the plan's text then has, or null for
        the project's own, which the plan then shows. ProjectPlanRefusedError, in words, as for a plan that is made, written and given tasks, and for a session in no project or with no plan; and with
        `data.reason` `diagramsTaken` and all their `names` where the project has diagrams of names that nothing was said of, `diagramNameTaken`, `diagramName`, `diagramGone` and `manyDiagrams`."""
        params = own.params('projectPlans/copySession', self._in(params))
        self._check_name(params)
        context_id, runs, drawn = params['contextId'], self.run_store, self.diagram_store

        def read() -> tuple:
            plan = steps.session_plan(runs.newest_activity(context_id, steps.TYPE)).plan
            return runs.plan_document(context_id), [(step['step'], STATUS[step['status']]) for step in (plan or {'plan': []})['plan']]
        plan_id, before, diagrams = self._write_plan(lambda: self.project_plan_store.copy(
            context_id, params['name'], read, lambda names: drawn.among(context_id, names), params.get('diagrams', {})))
        plan = self._whole_plan(plan_id, holder)
        self._plans_changed(plan['projectId'], [*([before] if before is not None else []), plan_id, *self._also_told(self.project_plan_store.linked, plan_id)])
        self._diagrams_changed(plan['projectId'], diagrams)
        self._sessions_changed([context_id])
        return self._out({'plan': plan})

    def _approval(self, plan_id: str, job: Callable[[], Any]) -> dict:
        _done, found = self._write_plan(lambda: (job(), self.project_plan_store.get(plan_id)))
        self._plans_changed(found['project_id'], [plan_id])
        return self._out({'plan': row(found)})


__all__ = ['ProjectPlanCalls', 'comment_row', 'refused', 'row', 'task_row', 'text_row', 'version_row']
