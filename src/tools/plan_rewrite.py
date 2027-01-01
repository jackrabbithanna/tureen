"""When a document of a project's plan, or a section of one, is too long for a model to rewrite whole (step 25, WP-466), and what the model is told then. Pure: no store.

**Two limits, and the smaller one holds** (`most_rewritten`). A rewrite needs the text twice in the model's context, read and written, so it may take half of what the context has room for
beside the instructions and the tools. And it is written in one reply, with a quarter of the reply's cap, the one the request is sent with, left for the rest. Where both are known, the text as read has what the
instructions, the tools and the cap leave of the context, since no request is sent without room for the cap (`context.Fullness.over`) and the text as written goes into that; this and three quarters of the cap are
together never looser than the half. Where one of the two is not known the other
holds; where neither is, nothing is too long, and a rewrite goes by what was seen alone.

**How they reach a tool:** the agent's loop works the figure out for the request a reply answered (`agent.loop._Stretch.caller`, in `Caller.rewrites`), where the run may change plans at all, and the executor
hands it to each call (`ToolContext.rewrites`), as it is checked and as it runs. It is kept on each question the round asks (`executor.REWRITES_KEY`), so that a call answered after a restart goes by the same.
For the session's own plan document it goes in a member of its own (`rewrites_own`, WP-477), which `agent.own_plan` alone reads: an agent that may write that one and change no plan of its
project, as a review or a sub-agent, is told of none of those that it is too long.

**A text is counted as the call would hold it,** with the marks and escapes of its JSON (`held`), by the estimate every request is measured by.

The words are the same wherever a model is told: by `project_plans`, in a refusal, and in the note a run is given as it begins. English, and not translated."""
import json
from typing import Any, Optional

from ..context import estimate_tokens

TOO_LONG = ('This document is too long for you to rewrite whole. Do not read all of it. Read the section you need by its heading, and change that section, or one '
            'passage of it.')
SECTION_TOO_LONG = ('This section is too long for you to rewrite whole. Do not read all of it. Read the smaller section you need by its heading, and change that '
                    'section, or one passage of it.')
# Of one with no smaller ones in it.
SECTION_ALONE = ('This section is too long for you to rewrite whole, and there is no smaller one in it. Do not read all of it. Look for the place with find, and change one '
                 'passage there with old_text and new_text.')


def most_rewritten(limit: Optional[int], fixed: int, output: Optional[int]) -> Optional[int]:
    """The most tokens a text may take that a model rewrites whole: `limit` is its context, None where not known, `fixed` what its instructions and its tools take of it, and `output` the cap
    its replies are sent with, None or 0 for none. None where neither is known."""
    room = max(0, limit - fixed) if limit else None
    if not output:
        return None if room is None else room // 2
    written = output * 3 // 4
    return written if room is None else min(written, max(0, room - output))


def held(text: str, **arguments: Any) -> int:
    """The tokens of a call that writes `text`, with its other `arguments`."""
    return estimate_tokens(json.dumps({**arguments, 'content': text}, ensure_ascii=False))


def too_long(text: str, most: Optional[int], **arguments: Any) -> bool:
    """Whether a text that is there is too long to be rewritten by a call with these `arguments`, by an agent that may rewrite `most` tokens (`most_rewritten`); never where that is not
    known, nor of no text."""
    return most is not None and bool(text.strip()) and held(text, **arguments) > most


__all__ = ['SECTION_ALONE', 'SECTION_TOO_LONG', 'TOO_LONG', 'held', 'most_rewritten', 'too_long']
