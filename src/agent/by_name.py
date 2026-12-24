"""A skill loaded for one run by its name at the head of the message that starts it, `/NAME the task` (step 13, WP-304).
The engine takes it off as an agent's run starts (`agent.loop.AgentKind.begin`), so that a window, a command and any other
client have it alike. No widgets.

**The form:** the message's text begins, at its very first character, with `/`, a name of the form of a skill's
(`skill_choice.usable_name`), then white space or its end. Any other message costs no look: one that
begins with no slash, or with a space before it, `/usr/bin is full`, a name with a comma or a colon after it.

**The name** is exactly that of a skill that is on outside a project and hidden by none, one of Tureen's own among them
(`skills.offered`), or of one of the project the run works in (`skills.project`), where the folder's switch reads those or
is still to be asked. What the session chooses of skills is not asked: the person's word for this run goes first. No such
skill: the message is sent as it was typed, and nothing is said.

**Taken off** (`begun`), the message is what follows the name, white space before it left out, and the name is the first of
the record's `loadSkills` (`skill_choice`), which Tureen loads before the run's first request. A name alone leaves `USE`.

**The look** is one walk of the places, and of the project where they have none of the name, `SECONDS` in all; past that, and
where it fails, the message is sent as it was typed. It asks nobody and writes nothing."""
import logging
import re
import time
from typing import Any, Optional

from .. import skill_choice
from ..engine.run import Begun
from ..skills import offered, project
from . import presets
from .project_skills import NO, Project

log = logging.getLogger(__name__)

SECONDS = 5.0
# The task of a message that names a skill and says no more, in English: a model reads it.
USE = 'Use the {0} skill.'
_HEAD = re.compile(rf'/(\S{{1,{skill_choice.NAME_MOST}}})(?=\s|\Z)')


def head(text: str) -> Optional[str]:
    """The name a message's text begins with, by its form alone; None for a text that begins with none."""
    found = _HEAD.match(text)
    return found[1] if found is not None and skill_choice.usable_name(found[1]) else None


def named(name: str, settings: Any, store: Any, of: Optional[Project]) -> bool:
    """Whether a skill `name` is on outside a project, or is one of the project `of` a run may read (see the module)."""
    end = time.monotonic() + SECONDS
    skills = [each for each in offered.everything(settings, store, end).skills if each.skill.name == name]
    there = bool(skills) and bool(offered.offered(skills, store.rows(), end=end).skills)
    if not there and of is not None and time.monotonic() <= end:
        held = of.held()
        if held is not None and (held.row is None or held.row['skills'] != NO):
            there = any(each.skill.name == name for each in project.find(held.working, held.reach, end).skills)
    return there and time.monotonic() <= end


def begun(record: dict, message: dict, settings: Any, store: Any, executor: Any) -> Begun:
    """What the run of `record` starts with: `message` without the name at its head, and that name among the record's
    `loadSkills`; both as they are where it names no skill. `executor` gives the run's project."""
    parts = message.get('parts') or []
    at = next((index for index, part in enumerate(parts) if isinstance(part.get('text'), str)), None)
    text = parts[at]['text'] if at is not None else ''
    name = head(text)
    if name is None:
        return Begun(record, message)
    try:
        there = named(name, settings, store, executor.project_of(record) if presets.works_in_folders(record) else None)
    except Exception:
        log.exception('Whether a message names a skill could not be told: it is sent as it was typed')
        there = False
    if not there:
        return Begun(record, message)
    rest = text[len(name) + 1:].lstrip() or USE.format(name)
    loads = [name, *(other for other in skill_choice.loads(record) if other != name)]
    return Begun({**record, 'loadSkills': loads},
                 {**message, 'parts': [{**part, 'text': rest} if index == at else part for index, part in enumerate(parts)]})


__all__ = ['SECONDS', 'USE', 'begun', 'head', 'named']
