"""Old tool results trimmed before a summary is made (step 15, WP-341): large results in the older part of an agent's
request, whose content is stored under a handle, are sent from then on as a short line that names the tool, the handle and
how to read it again. No model is asked, and where that makes enough room no summary is made. No widgets.

**When** (`agent.loop.AgentKind._trim`): before a summary Autocompact would make, one for a request that does not fit, and
one after a host's refusal; an agent's run alone, a sub-agent's too. Not before a compact the person asks for, not between
runs, not in a chat, and not in a run that has no `read_result`.

**Which** (`find`): a tool's result in the part a summary would take in (`agent.summary.cut`), of at least `LEAST` tokens as
the request's measure counts it, whose artifact `read_result` can read now. A result with no handle, an image, a skill's
text and one trimmed before are left.

**What is sent in its place** (`shortened`): what the artifact holds goes, `WORDS` stand where it was, and every line the
artifact does not hold stays: how a command ended, what was hidden from it, a page's title and address, what a server gave
beside its text. So nothing is lost that cannot be read again. Where those lines leave more than one part in `SHARE` of the
result, as where an outside tool's artifact is its structured value and not its text, the result is sent whole. The first
line of a call that did not end well always stays.

**The record** is a `CUSTOM` event named `events.TRIMMED`, one for each time. Its `value`:

- `reason`: what a summary was due for (`agent.summary.FULL`, `REFUSED`, `AUTO`);
- `results`, each trimmed one: `callId`; `name`, its tool; `handle`; `tokens` and `left`, what it took and what it takes now;
  and `content`, the words every later request sends in its place (`chat_run.context_of`), which so never change;
- `tokens`: `results` and `lines`, the sums of those; `before` and `after`, the whole request's.

It has no `text`, and so is never taken for a summary."""
import json
import math
from typing import Any, Optional

from .. import called
from ..artifact_ids import artifact_url
from ..chat_run import trimmed_results
from ..engine import events as ev
from ..tools.tureen import READ_MOST
from ..tools.types import ToolContext, how_to_read
from . import owner as owners
from . import presets
from . import summary as summaries

# The fewest tokens of a result worth trimming: a short line is about fifty, and to read the result again costs a call.
LEAST = 1024
# A result is trimmed only where what is sent in its place is at most one part in this many of it.
SHARE = 4
# What stands where the content of a trimmed result was: its tool, its tokens, its handle and how to read it.
# model-updates: trimmed-result
WORDS = '[To make room, Tureen left out here what {0} gave, about {1} tokens. It is kept as {2}. {3}]'
# A line cut from a longer one is looked for inside the artifact where it has this many characters, for this many lines.
PIECE, PIECES = 40, 64


def left(details, found: Optional[summaries.Summary], owner=None) -> Optional[int]:
    """The tokens the request of the agent `owner` came down to with the newest trimming since the latest summary `found`,
    whichever run of the session made it; None for none."""
    after = None
    for event in details['events']:
        if found is not None and (event['run_id'], event['sequence']) == (found.task_id, found.sequence):
            after = None
        elif event['type'] == ev.CUSTOM and event.get('name') == ev.TRIMMED and owners.mine(event, owner):
            told = ((event.get('ours') or {}).get('tokens') or {}).get('after')
            after = told if type(told) is int else after
    return after


def find(context, details, found: Optional[summaries.Summary], task_id: str, whole: summaries.Whole, share: int,
         owner=None) -> list:
    """The results to trim of the request `whole`, as the record holds them (`results`), oldest first: `details`, `found`,
    `task_id` and `share` are what the summary would be cut by (`agent.summary.older_part`). Nothing is read or measured
    where no result has a handle."""
    names: dict = {}
    held: dict = {}
    done: set = set()
    for event in details['events']:
        if not owners.mine(event, owner):
            continue
        if event['type'] == ev.TOOL_CALL_START:
            names[event['call_id']] = called.of_kept(event['name'], (event.get('ours') or {}).get('call'))
        elif event['type'] == ev.TOOL_CALL_RESULT and isinstance((event.get('ours') or {}).get('artifact'), str):
            held[event['call_id']] = event['ours']
        elif event['type'] == ev.CUSTOM and event.get('name') == ev.TRIMMED:
            done.update(call_id for call_id, _content in trimmed_results(event.get('ours')))
    held = {call_id: ours for call_id, ours in held.items()
            if call_id not in done and names.get(call_id) not in (None, *presets.SKILL_TOOLS)}
    if not held:
        return []
    made = summaries.cut(summaries.without(details, found, owner=owner), found, task_id,
                         summaries.keep(whole.limit, whole.output, whole.fixed, share), whole.scale, whole.notes,
                         whole.given, whole.pages, owner=owner)
    calls = {row['uid']: row['tool_call_id'] for row in details['messages'] if row['role'] == 'tool'}
    results = []
    for item in made.older if made is not None else ():
        call_id = calls.get(item.uid) if item.message['role'] == 'tool' else None
        if call_id not in held:
            continue
        tokens = summaries._size(item.message, whole.scale)
        if tokens < LEAST:
            continue
        content = shortened(context, names[call_id], held[call_id], item.message['content'], tokens)
        now = summaries._size(dict(item.message, content=content), whole.scale) if content is not None else tokens
        if content is not None and now * SHARE <= tokens:
            results.append({'callId': call_id, 'name': names[call_id], 'handle': held[call_id]['artifact'],
                            'tokens': tokens, 'left': now, 'content': content})
    return results


def value(reason: str, results: list, before: int) -> dict:
    """The record of `results` (`find`) trimmed from a request of `before` tokens (see the module)."""
    was, now = sum(each['tokens'] for each in results), sum(each['left'] for each in results)
    return {'reason': reason, 'results': results,
            'tokens': {'results': was, 'lines': now, 'before': before, 'after': max(0, before - was + now)}}


def shortened(context, name: str, ours: dict, content: str, tokens: int) -> Optional[str]:
    """What is sent in place of `content`, the result of `tokens` tokens of the tool `name` whose metadata is `ours`: the
    lines its artifact does not hold, and `WORDS` where the first it holds was. None where the artifact cannot be read by
    `read_result`, or holds none of it."""
    stored = _stored(context, ours)
    if stored is None:
        return None
    parts = _parts(stored)
    known = {line.strip() for part in parts for line in part.splitlines()}
    lines, marked, pieces, bytes_left = [], False, PIECES, math.ceil(len(content.encode('utf-8')) / SHARE)
    for number, line in enumerate(content.splitlines()):
        said = line.strip()
        if not said:
            continue
        holds = said in known
        if not holds and pieces and len(said) >= PIECE:
            pieces -= 1
            holds = any(said in part for part in parts)
        if holds and (number or ours.get('ending') == ev.ENDED_OK):
            if not marked:
                lines.append(WORDS.format(name, tokens, ours['artifact'],
                                          how_to_read(ours['artifact'], ToolContext(reads_results=True))))
                marked = True
            continue
        bytes_left -= len(line.encode('utf-8'))
        if bytes_left < 0:
            return None  # too much of it is nowhere else
        lines.append(line)
    return '\n'.join(lines) if marked else None


def _stored(context, ours: dict) -> Any:
    """The text (a string) or the JSON (in a list of one) of the artifact a result's metadata names, as `read_result` would
    read it now; None where it would not."""
    row = context.artifact_named(ours['artifact'])
    if row is None or artifact_url(row['id']) != ours.get('artifactUrl') or (row.get('size') or 0) > READ_MOST:
        return None
    media = str(row.get('media_type') or '').split(';')[0].strip().lower()
    if not media.startswith('text/') and media != 'application/json':
        return None
    try:
        data = context.read_artifact(row['id'])[0]
        return [json.loads(data.decode('utf-8'))] if media == 'application/json' else data.decode('utf-8', 'replace')
    except (KeyError, OSError, ValueError, RecursionError):
        return None


def _parts(stored: Any) -> list:
    """The texts a result's lines are looked for in: a stored text, and a stored JSON, or a text that is JSON, as the
    executor writes it after a summary and as each string in it."""
    parts = [stored] if isinstance(stored, str) else []
    if isinstance(stored, str):
        try:
            stored = [json.loads(stored)] if stored.lstrip()[:1] in ('{', '[') else []
        except (ValueError, RecursionError):
            stored = []
    waiting = list(stored)
    if waiting:
        parts.append(json.dumps(waiting[0], ensure_ascii=False, separators=(',', ':')))
    while waiting:
        each = waiting.pop()
        if isinstance(each, str):
            parts.append(each)
        elif isinstance(each, (dict, list)):
            waiting.extend(each.values() if isinstance(each, dict) else each)
    return parts


__all__ = ['LEAST', 'SHARE', 'WORDS', 'find', 'left', 'shortened', 'value']
