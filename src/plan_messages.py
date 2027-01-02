"""The message a new agent's tab begins with where it is opened on a project's plan (step 25, WP-472): on the plan, on one task of it, or for the review of one. It is the person's, in their language, and they
change it as they like; nothing is sent before they do. No widgets and no store.

**A task's words stand in it as they are stored,** whole lines of their own, so that the note the agent is given does not say them twice (`agent.project_note`). Of its section the name alone is there, and
nothing of its result: that note gives them, as they are once the run begins."""
from gettext import gettext as _

from .hidden_text import visible_line


def on_plan(plan: dict) -> str:
    # Translators: the beginning of a message to an agent, which the person goes on with; {name} is the name of a plan of a project.
    return _('Work on the project plan “{name}”.').format(name=visible_line(plan['name']))


def to_do(plan: dict, task: dict) -> str:
    """To do one of its tasks, as `projectPlans/get` has both."""
    section = task['section']
    named = section is not None and section['state'] == 'found'
    return '\n\n'.join([
        # Translators: a message to an agent, which the task's own words follow on lines of their own; {name} is the name of a plan of a project.
        f"{_('Do task {number} of the project plan “{name}”:').format(number=task['number'], name=visible_line(plan['name']))}\n{task['text']}",
        # Translators: in a message to an agent, after a task's words: which section of the plan's document says how it is to be done.
        *([_('Its section in the document: “{section}”').format(section=visible_line(section['section']['words']))] if named else [])])


def to_review(plan: dict, task: dict) -> str:
    return '\n\n'.join([
        # Translators: a message to an agent, which the task's own words follow on lines of their own; {name} is the name of a plan of a project.
        f"{_('Review task {number} of the project plan “{name}”:').format(number=task['number'], name=visible_line(plan['name']))}\n{task['text']}",
        # Translators: the end of that message: "its section" and "its result" are the task's.
        _('Look at what was done for it, by its section and its result, and say what is missing. Change nothing of it yourself.')])


__all__ = ['on_plan', 'to_do', 'to_review']
