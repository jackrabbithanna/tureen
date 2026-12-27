"""The person's own instructions (step 17, WP-373): the text of the setting `agent.own_instructions`, sent to every agent
of theirs in every request's system prompt after the project's file and before the agent's own instructions (`block`,
`agent.loop.system_prompt`), under words that say whose it is and that it permits nothing. No widgets.

**Taken once** (`take`), by the run's first agent, before the run's first request, from the settings the run started
with, and kept in its log as one `CUSTOM` event `events.OWN_INSTRUCTIONS` (`kept`): every request of the run, a later
stretch's, a new daemon's and a sub-agent's alike, sends what the event holds. A change in Preferences reaches the next
run. Nothing is asked: it is the person's own text. With none, or one of white space alone, nothing is written and no
request changes.

**Not sent** in a run that serves an outside MCP client (the profile `mcp`, an agent a client started, `startedFor`,
among them). A chat, a compact and a recipe of fixed steps have no such prompt.

A line of the text that reads as the block's last (`ENDS`) is given a space before it, so that the block ends only where
Tureen ends it."""
from typing import Any, Optional

from ..engine import events as ev
from ..engine import records as rec
from ..settings_registry import OWN_INSTRUCTIONS
from . import owner as owners

# What the model reads round the text: English.
WORDS = ('The person who runs you wrote the following for every agent of theirs. Follow it where it does not go against '
         'the rules above; it permits nothing that the rules or the folders do not.')
ENDS = '----- end of the person\'s instructions -----'


def kept(history) -> Optional[dict]:
    """The value of the run's own `events.OWN_INSTRUCTIONS` among the log's events `history`; None where it has none."""
    for event in history:
        if event.get('type') == ev.CUSTOM and event.get('name') == ev.OWN_INSTRUCTIONS and owners.mine(event) \
                and isinstance(event.get('value'), dict):
            return event['value']
    return None


def block(value: Any) -> Optional[str]:
    """The part of the system prompt the text kept as `value` (`kept`) makes; None for none."""
    if not isinstance(value, dict) or not isinstance(value.get('content'), str):
        return None
    return '\n'.join((WORDS, value['content'], ENDS))


def take(context) -> bool:
    """Keep the text in the run's log, where there is one to send and the log has none yet (see the module): whether it
    was kept now."""
    text = (context.settings or {}).get(OWN_INSTRUCTIONS)
    if not isinstance(text, str) or not text.strip() or context.profile == 'mcp' \
            or rec.started_for(context.request) is not None \
            or kept(event for _sequence, event in context.history()) is not None:
        return False
    content = '\n'.join(' ' + line if line.strip() == ENDS else line
                        for line in text.replace('\r\n', '\n').strip().split('\n'))
    with context.holding():
        context.emit(ev.custom(ev.OWN_INSTRUCTIONS, {'content': content}))
    return True


__all__ = ['ENDS', 'WORDS', 'block', 'kept', 'take']
