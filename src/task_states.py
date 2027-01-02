"""What a task of a project's plan is shown as, and who works on the plan, in words (step 25, WP-469): for the plan's window and for the project's page, which say the same of the same facts, those
`projectPlans/get` gives, or `projectPlans/list` with `overview`, and nothing else; and what is there now of a task that somebody else changed (`changed_lines`). No widgets and no store. A session's title is another's text and is
given back as it is, apart from the sentences: whoever shows it cleans it."""
from gettext import gettext as _, ngettext
from typing import Dict, List, NamedTuple, Optional, Set

from .engine import names
from .hidden_text import visible, visible_line
from .run_words import session_state_words

# What a task is beside the states of the run that holds it (`names.SESSION_STATES`): in progress with no run that holds it, and marked done.
INTERRUPTED, DONE = 'interrupted', 'done'
# What a worker does (`engine.own.PLAN_PURPOSES`) that is for one task of the plan.
DO_TASK, REVIEW = 'task', 'review'
# What of a task its revision is of, and what its state (`project_task_store`).
OF_REVISION, OF_STATE = ('revision', 'text', 'section', 'outAt'), ('state', 'status', 'result', 'doneBy', 'marked')


class TaskState(NamedTuple):
    """`state`, one of `names.SESSION_STATES`, `INTERRUPTED` or `DONE`, None for a task that is free, and its `words`; of one interrupted how the run that held it `ended`, a sentence, '' where that
    is not known; the session it is by (`session_id`), and its `title` where the plan says it; and the `version` the agent at work on it uses, where that is to be said (`versions_used`)."""
    state: Optional[str] = None
    words: str = ''
    ended: str = ''
    session_id: Optional[str] = None
    title: Optional[str] = None
    version: Optional[int] = None


def versions_used(plan: dict) -> Dict[str, int]:
    """By the run, the version of the document each agent at work on the plan uses: none of them where all use the newest. One that was given no version is not among them."""
    used = {worker['taskId']: worker['version'] for worker in plan['workers'] if worker['taskId'] is not None and worker['version'] is not None}
    newest = plan['newest']['version'] if plan['newest'] is not None else None
    return used if any(version != newest for version in used.values()) else {}


def task_state(plan: dict, task: dict) -> TaskState:
    """What `task`, one of `plan`, is shown as: marked done before anything else; then as the run that holds it stands."""
    holder = task['holder']
    if task['status'] == 'done':
        session = task['marked'].get('contextId') if task['marked']['by'] == 'agent' else None
        return TaskState(DONE, _('Done'), '', session, _title(plan, session))
    if holder is not None:
        return TaskState(holder['state'], session_state_words(holder['state']), '', holder['contextId'], holder['title'], versions_used(plan).get(holder['taskId']))
    if task['status'] == 'in_progress':
        # Translators: of a task of a plan: an agent began it, and its run ended without marking it done.
        return TaskState(INTERRUPTED, _('Interrupted'), ended_words(task.get('last')), task['contextId'], _title(plan, task['contextId']))
    return TaskState()


def _title(plan: dict, session_id: Optional[str]) -> Optional[str]:
    return next((worker['title'] for worker in plan['workers'] if worker['contextId'] == session_id), None)


def ended_words(last: Optional[dict]) -> str:
    """How the run that held an interrupted task last ended; '' where that is not known."""
    # Translators: these three say how the run ended that worked on a task of a plan.
    return {'failed': _('Its run failed.'), 'stopped': _('Its run was stopped.'), 'finished': _('Its run ended and did not mark it.')}.get(last['state'] if last is not None else '', '')


def status_words(status: str) -> str:
    # Translators: these three say how a task of a plan is marked, where somebody else marked it.
    return {'done': _('It is marked done now.'), 'in_progress': _('It is marked in progress now.')}.get(status) or _('It is marked as still to do.')


def changed_lines(was: dict, now: dict) -> List[str]:
    """What is there now of a task that was changed since a person was shown it as it `was`: of its words and its section both, of its mark and its result what it is now; and where all of
    them are the same, its words."""
    sections = [None if each['section'] is None else each['section']['section']['words'] for each in (was, now)]
    result = now['result']['text'] if now['result'] is not None else None
    lines = [
        *_reworded((was['text'], sections[0]), (now['text'], sections[1])),
        *([status_words(now['status'])] if was['status'] != now['status'] else []),
        *([_('Its result is now: {text}').format(text=visible(result)) if result is not None else _('It has no result now.')]
          if result != (was['result']['text'] if was['result'] is not None else None) else [])]
    return lines or [_('It reads: {text}').format(text=visible(now['text']))]


def _reworded(was: tuple, now: tuple) -> List[str]:
    """What was and what is now of a task's words and of its section, `(text, section)` each, where they are not the same."""
    return [
        *([_('It was: {text}').format(text=visible(was[0])), _('It is now: {text}').format(text=visible(now[0]))] if was[0] != now[0] else []),
        *([_('Its section was: {section}').format(section=_section(was[1])), _('Its section is now: {section}').format(section=_section(now[1]))] if was[1] != now[1] else [])]


def words_of(task: dict) -> dict:
    """A task's words and its section, `{text, section}`, as a send that is refused says those it was for (`was`): the section by its heading's words behind those above it, None for none."""
    section = task['section']['section'] if task['section'] is not None else None
    return {'text': task['text'], 'section': ' > '.join([*section['above'], section['words']]) if section is not None else None}


def reworded_lines(was: Optional[dict], task: dict) -> List[str]:
    """What became of a task's words and its section since a message was written for them as they `was` (`words_of`), None where that is not known; none where they are as they were."""
    now = words_of(task)
    return [_('It reads: {text}').format(text=visible(now['text']))] if was is None else _reworded((was['text'], was['section']), (now['text'], now['section']))


def _section(words: Optional[str]) -> str:
    return visible_line(words) if words is not None else _('None')


def moved_on(was: dict, change: dict, after: dict) -> dict:
    """The task as a person was shown it, as it `was`, once a `change` of theirs was written and answered with the task as it is `after`: moved on as far as that change accounts for, since the answer
    holds what others did meanwhile too. The revision of every change that is written was looked at, and the state of one that names it alone. So the words and the section are those of the answer
    where the change went from the revision the person was shown, and the mark and the result where it went from that state."""
    names = [*(OF_REVISION if was['revision'] == change['revision'] else ()), *(OF_STATE if was['state'] == change.get('state') else ())]
    return {**was, **{name: after[name] for name in names}}


def using_words(version: Optional[int]) -> str:
    # Translators: beside an agent at work on a plan: the version of the plan's document it goes by; {n} is its number.
    return _('Using v{n}').format(n=version) if version is not None else ''


def work_words(worker: dict) -> str:
    """What one of a plan's `workers` is there for."""
    if worker['task'] is None or worker['for'] not in (DO_TASK, REVIEW):
        # Translators: these three say what a session of an agent does for a plan, after its state, as in "Working · does task 5".
        return _('works on the plan')
    return (_('reviews task {number}') if worker['for'] == REVIEW else _('does task {number}')).format(number=worker['task'])


def worker_words(plan: dict, worker: dict) -> str:
    """One of a plan's `workers` beside its title: its state, what it is there for, and the version it uses where that is to be said."""
    version = versions_used(plan).get(worker['taskId']) if worker['taskId'] is not None else None
    return ' · '.join(part for part in (session_state_words(worker['state']), work_words(worker), using_words(version)) if part)


def at_work_words(plan: dict) -> str:
    """How many agents work on a plan, and how many of its wait for the person; '' where none does."""
    at_work = [worker['state'] for worker in plan['workers'] if worker['taskId'] is not None]
    working, waiting = at_work.count(names.SESSION_WORKING), at_work.count(names.SESSION_WAITING)
    # Translators: these two stand over a plan, as in "2 agents working · 1 waiting for you".
    return ' · '.join([*([ngettext('{n} agent working', '{n} agents working', working).format(n=working)] if working else []),
                       *([ngettext('{n} waiting for you', '{n} waiting for you', waiting).format(n=waiting)] if waiting else [])])


def document_words(plan: dict) -> str:
    """Where a plan's document stands, in few words: its newest version, and the approved one where that is another; '' for a plan that has none. One that was cleared has only what was approved."""
    newest = plan['newest']['version'] if plan['newest'] is not None and plan['newest']['size'] else None
    approved = plan['approved']['version'] if plan['approved'] is not None else None
    # Translators: these two are beside the name of a plan, as in "v5 Draft · v4 Approved": {n} is the number of a version of its document, which the person approved or did not.
    return ' · '.join([*([_('v{n} Draft').format(n=newest)] if newest is not None and newest != approved else []), *([_('v{n} Approved').format(n=approved)] if approved is not None else [])])


def done_words(plan: dict) -> str:
    """How many tasks of a plan are done; '' for one that has none."""
    counts = plan['taskCounts']
    return _('{done} of {count} done').format(done=counts['done'], count=counts['count']) if counts['count'] else ''


def without_task(plan: dict) -> List[dict]:
    """Those of a plan's `workers` at work or in the queue that hold no task of it."""
    holding = {task['holder']['taskId'] for task in plan['tasks'] if task['holder'] is not None}
    return [worker for worker in plan['workers'] if worker['taskId'] is not None and worker['taskId'] not in holding]


def not_beginning(plan: dict) -> Set[str]:
    """The runs in the queue that do not begin once the plan is marked as finished: those that are there to do a task of it (`plan_work_store.begin`), which they hold from the moment they are made. Any
    other begins."""
    holding = {task['holder']['taskId'] for key in ('tasks', 'tasksOut') for task in plan[key] if task['holder'] is not None}
    return {worker['taskId'] for worker in plan['workers'] if worker['taskId'] in holding and worker['for'] == DO_TASK and worker['state'] == names.SESSION_QUEUED}


__all__ = ['DONE', 'INTERRUPTED', 'TaskState', 'at_work_words', 'changed_lines', 'document_words', 'done_words', 'ended_words', 'moved_on', 'not_beginning', 'reworded_lines', 'status_words', 'task_state', 'using_words', 'versions_used', 'without_task',
           'words_of', 'work_words', 'worker_words']
