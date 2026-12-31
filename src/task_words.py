"""What a person reads where a task of a project's plan changed under a run that works on it (step 25, WP-465): as the run begins (`engine.plan_work`), and as they
answer what it asks (`widgets.task_question`, and a terminal). No widgets and no store.

A task is as `engine.plan_work.told` gives it: `{number, done, out, reworded, was, now}`, `was` and `now` `{text, section}`. Its words and its section's are an outside
party's: they are put in as they are, for a widget that shows plain text."""
from gettext import gettext as _
from typing import List

from .hidden_text import visible, visible_line


def what(task: dict) -> str:
    """What became of the task, in a sentence."""
    if task['out']:
        words = _('Task {number} of the plan was taken out.')
    elif task['done']:
        words = _('Task {number} of the plan was marked done.')
    elif task['was']['text'] != task['now']['text']:
        words = _('Task {number} of the plan was reworded.')
    else:
        words = _('Task {number} of the plan was given another section.')
    return words.format(number=task['number'])


def _named(section) -> str:
    return visible_line(section) if section is not None else _('None')


def lines(task: dict) -> List[str]:
    """What became of the task, and then its words, both texts where they are not the same, and likewise its sections."""
    was, now = task['was'], task['now']
    if was['text'] != now['text']:
        found = [_('It was: {text}').format(text=visible(was['text'])), _('It is now: {text}').format(text=visible(now['text']))]
    else:
        found = [_('It reads: {text}').format(text=visible(now['text']))]
    if was['section'] != now['section']:
        found += [_('Its section was: {section}').format(section=_named(was['section'])), _('Its section is now: {section}').format(section=_named(now['section']))]
    return [what(task), *found]


def begins(task: dict) -> str:
    """The question of a run whose task changed while it waited in the queue."""
    return '\n'.join([*lines(task), _('This run waited meanwhile and has not begun. Is it to go on with the task as it is now?')])


def not_begun(task: dict) -> str:
    """Why such a run ended: its task is done, or was taken out."""
    return f"{what(task)} {_('This run waited meanwhile, so it did not begin, and no model was asked.')}"


def plan_finished() -> str:
    return f"{_('The plan was marked as finished.')} {_('This run waited meanwhile, so it did not begin, and no model was asked.')}"


def stopped(task: dict, answered: bool) -> str:
    """Why it ended after that question: the person said Stop, or nobody `answered` it."""
    return f"{what(task)} {_('You stopped this run before it began, and no model was asked.') if answered else _('Nobody said whether this run is to go on, so it did not begin, and no model was asked.')}"


def body(tasks: List[dict]) -> str:
    """What is said of each task before a call that waits is run."""
    return '\n\n'.join('\n'.join(lines(task)) for task in tasks)


def refused(tasks: List[dict]) -> str:
    """Why an answer that would run such a call was not taken."""
    return '\n\n'.join([body(tasks), _('What waits for an answer was asked for before that, so nothing was run yet. It can be answered in Tureen’s window.')])


__all__ = ['begins', 'body', 'lines', 'not_begun', 'plan_finished', 'refused', 'stopped', 'what']
