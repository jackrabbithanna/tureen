"""A project's instructions as an agent's session keeps them (step 23, WP-436): the member `projectInstructions` of the session's
`request` and of a run's request record, `{project, text}`: the project's name and its instructions as they were when the session's
tab took them. Pure, with nothing to load, so that the engine's records, the agent's loop and the window share it.

**Copied, not linked:** a later change of the project, its deletion or a move of the session leaves the member as it is. Every agent
of a run is sent the text (`block`), a sub-agent and a recipe's too, from the run's record, as each is sent Your Instructions
(`agent.own_instructions`): after those and before the notes (`agent.loop.system_prompt`). It is not sent in a run that serves an
outside MCP client. The agent's own instructions stand beside it, unchanged.

A folder's own instructions file, which the source calls the project's too (`agent.instructions`), is another thing."""
from typing import Any, Optional

# The setting that names who writes a summary, which sends the conversation to that host unasked
# (`settings_registry.SUMMARY_MODEL`).
SUMMARY = 'agent.summary_model'

FIELD = 'projectInstructions'
# The most the text may hold, in bytes of UTF-8, as `agent.own_instructions` (`settings_registry.OWN_INSTRUCTIONS_BYTES`).
MOST_BYTES = 8 * 1024
# What the model reads round the text: English.
WORDS = ('The person who runs you wrote the following for the project this session is of. Follow it where it does not go against '
         'the rules above; it permits nothing that the rules or the folders do not.')
ENDS = '----- end of the instructions for the project -----'


def guarded(key: str) -> bool:
    """Whether a setting says what the person is asked before, so that a project's default never holds it, and never leads a new
    session to a value that asks less than the person's own (`engine.project_defaults`, `project_giving`)."""
    return key.startswith('approval.') or key == SUMMARY


def reads(value: Any) -> bool:
    """Whether a value is a member `projectInstructions` (see the module)."""
    return (isinstance(value, dict) and set(value) == {'project', 'text'}
            and all(isinstance(part, str) and part.strip() for part in value.values())
            and len(value['text'].encode('utf-8', 'surrogatepass')) <= MOST_BYTES)


def block(value: Any) -> Optional[str]:
    """The part of the system prompt the member makes; None for none. A line that reads as the block's last is given a space
    before it, so that the block ends only where Tureen ends it."""
    if not reads(value):
        return None
    lines = value['text'].replace('\r\n', '\n').strip().split('\n')
    return '\n'.join((WORDS, *(' ' + line if line.strip() == ENDS else line for line in lines), ENDS))
