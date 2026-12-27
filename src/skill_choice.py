"""What a request, a session, a saved agent and a recipe may say of skills (step 13, WP-303): the member `skills` of an
agent's request record, and a skill's name. Pure, with nothing to load, so that the engine's records, the documents'
checks, the commands and the window share it.

**The member** is one object, the same in a request, a session's `request` and a saved agent's document, both of its
fields optional: `on`, false for a run with no skills at all; and `choices`, `{NAME: "off" | "choose" | "always"}`, at
most `MOST`. Absent, or `{}`, skills are on and nothing is chosen.

- `off`: the skill is not offered to the run;
- `choose`: its model may load it, as with no choice;
- `always`: Tureen loads it for the run's first agent before its first request.

**It only filters and marks what a run is offered** (`skills.offered`): a name is looked for among the skills that are
on in the library, or that the project's folder gives, and switches nothing on. So a name is checked for its form
alone.

**A granted folder keeps the wider layer** (WP-305, `agent_folders`' `skill_choices`): `{NAME: "off" | "always"}` (`KEPT`),
which a run that works in the folder goes by where its own member says nothing of the skill (`choice`, `always`). It has
no `on`, and `choose` is what a folder that says nothing gives. What a folder would keep of a tab's states is `laid`.

**A run's own loads** (`loadSkills`, WP-304) are a member of its own beside it: the names of the skills Tureen loads for
this run alone, whatever `choices` says of them, `MOST_LOADS` of a client's at most and one more, first, that the engine
takes off the head of the message (`agent.by_name`). No session, saved agent or recipe keeps it, and no sub-agent is
given it."""
from typing import Any, Mapping, Optional

NAME_MOST = 64
# The most names one member may choose for.
MOST = 500
OFF, CHOOSE, ALWAYS = CHOICES = 'off', 'choose', 'always'
# What a granted folder keeps of a skill.
KEPT = OFF, ALWAYS
# The most names a client may load for one run.
MOST_LOADS = 8
FIELDS = ('on', 'choices')


def usable_name(value: Any) -> bool:
    """Whether a value has the form of a skill's name: 1 to 64 letters, digits, hyphens, underscores and dots, not
    beginning with a dot."""
    return (isinstance(value, str) and 0 < len(value) <= NAME_MOST and not value.startswith('.')
            and all(character.isalnum() or character in '-_.' for character in value))


def reads(value: Any) -> bool:
    """Whether a value is a member `skills` (see the module)."""
    if not isinstance(value, dict) or any(key not in FIELDS for key in value) or \
            not isinstance(value.get('on', True), bool):
        return False
    chosen = value.get('choices', {})
    return isinstance(chosen, dict) and len(chosen) <= MOST and all(
        usable_name(name) and isinstance(choice, str) and choice in CHOICES for name, choice in chosen.items())


def reads_memory(value: Any) -> bool:
    """Whether a value is a member `memory` (step 17, WP-374; `agent.notes`), which stands beside `skills` wherever that
    does: `{}` or `{"on": ...}`, `on` false for runs with none of the notes kept between sessions."""
    return isinstance(value, dict) and set(value) <= {'on'} and isinstance(value.get('on', True), bool)


def reads_loads(value: Any) -> bool:
    """Whether a value is a run's `loadSkills` (see the module): names, each once. The engine's own is counted in."""
    return (isinstance(value, list) and len(value) <= MOST_LOADS + 1 and all(map(usable_name, value))
            and len(set(value)) == len(value))


def loads(record: Mapping) -> list:
    """The names Tureen loads for the run of a request record alone; none for one that names none."""
    return list(record.get('loadSkills') or ())


def is_on(value: Any) -> bool:
    """Whether a run whose member is `value` (None for none) has skills at all."""
    return not isinstance(value, dict) or value.get('on') is not False


def choices(value: Any) -> dict:
    """What a member chooses for skills, by name; none where there is no member."""
    found = value.get('choices') if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


def choice(name: str, *layers: Optional[Mapping]) -> str:
    """What the skill `name`, on in the library, is to a run: the last of `layers` that names it says, the widest given
    first; `CHOOSE` where none does."""
    said = CHOOSE
    for layer in layers:
        said = (layer or {}).get(name, said)
    return said


def always(value: Any, folder: Optional[Mapping] = None) -> list:
    """The names loaded for a run whose member is `value`: the member's in its order, then those its `folder` always loads
    that the member says nothing of; none where skills are off."""
    said = choices(value)
    names = [*said, *(name for name in folder or () if name not in said)]
    return [name for name in names if choice(name, folder, said) == ALWAYS] if is_on(value) else []


def laid(folder: Optional[Mapping], value: Any) -> dict:
    """What a granted folder that keeps `folder` would keep of what is chosen over it by the member `value`: each skill's
    state as a run would have it, those at `choose` left out."""
    said = choices(value)
    states = {name: choice(name, folder, said) for name in (*(folder or ()), *said)}
    return {name: state for name, state in states.items() if state in KEPT}


def wanted(value: Any) -> list:
    """The names a member offers or loads, which a computer without them runs without; none where skills are off."""
    return [name for name, chosen in choices(value).items() if chosen != OFF] if is_on(value) else []
