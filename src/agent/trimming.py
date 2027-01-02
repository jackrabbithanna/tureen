"""Old tool results trimmed before a summary is made (step 15, WP-341): large results in the older part of an agent's
request, whose content is stored under a handle, are sent from then on as a short line that names the tool, the handle and
how to read it again. No model is asked, and where that makes enough room no summary is made. No widgets.

**When** (`agent.loop.AgentKind._trim`): before a summary Autocompact would make, one for a request that does not fit, and
one after a host's refusal; an agent's run alone, a sub-agent's too. Not before a compact the person asks for, not between
runs, not in a chat, and not in a run that has neither `read_result` nor `project_plans`.

**Which** (`find`): a tool's result in the part a summary would take in (`agent.summary.cut`), of at least `LEAST` tokens as
the request's measure counts it, whose artifact `read_result` can read now. A result with no handle, an image, a skill's
text and one trimmed before are left.

**What is sent in its place** (`shortened`): what the artifact holds goes, `WORDS` stand where it was, and every line the
artifact does not hold stays: how a command ended, what was hidden from it, a page's title and address, what a server gave
beside its text. So nothing is lost that cannot be read again. Where those lines leave more than one part in `SHARE` of the
result, as where an outside tool's artifact is its structured value and not its text, the result is sent whole. The first
line of a call that did not end well always stays.

**What was read of a project's plan** (step 25, WP-466, `PlansRead`) is stored under no handle, since `project_plans` gives it again: such a result goes where the run has that tool, whether or not it has
`read_result`, and is of the project the run began in. The least worth it follows the model (`least_read`), whose reads may all be under `LEAST`. What was read of one plan in one version goes together,
oldest first: the first of them has a line that names each section, with the call that reads one again (`PLAN_WORDS`), and each other a few words (`PLAN_LEFT`), since every call sent needs a result
of its own. They go where what is left is at most one part in `PLAN_SHARE` of them all. What the tools that change a plan answered is left. What went counts as seen no longer: its facts are not in the
request (`chat_run.context_of`). The lines stand as they are in every later request of a run that can read that plan again; in one of another project, or that is told of no plans, neither the
plan's number nor the call would be true, and each is sent as `PLAN_GONE` (`of_plans_elsewhere`). What was read of a diagram of the project (WP-468) goes in the same way, its pages together, where the run
has the tool that reads it (`DIAGRAM_WORDS`), and is sent as `PLAN_GONE` to a run that has it not.

**The record** is a `CUSTOM` event named `events.TRIMMED`, one for each time. Its `value`:

- `reason`: what a summary was due for (`agent.summary.FULL`, `REFUSED`, `AUTO`);
- `results`, each trimmed one: `callId`; `name`, its tool; `handle`, or for what was read of a plan `read`, what that was in words; `tokens` and `left`, what it took and what it takes now;
  and `content`, the words every later request sends in its place (`chat_run.context_of`), which so never change but for a plan that is another project's;
- `tokens`: `results` and `lines`, the sums of those; `before` and `after`, the whole request's.

It has no `text`, and so is never taken for a summary."""
import json
import math
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from .. import called
from ..artifact_ids import artifact_url
from ..chat_run import trimmed_results
from ..engine import events as ev
from ..tools.tureen import READ_MOST
from ..tools.project_plans import diagram_call, reading_call
from ..tools.types import DRAW_PROJECT_DIAGRAM, PLAN_GIVEN, PLAN_READ, PROJECT_PLANS, ToolContext, how_to_read
from . import context as contexts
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
# What stands for the first of several old reads of one plan, or for the only one: the plan's number and its version, what was read, and the calls that read it again; and what stands for each other.
PLAN_WORDS = '[To make room, Tureen left out here what project_plans gave of plan {0}{1}: {2}. To read {3} again: {4}]'
PLAN_LEFT = '[Left out to make room. project_plans gives it again.]'
# The same of a diagram of the project: its name, its version and the call.
DIAGRAM_WORDS = '[To make room, Tureen left out here what draw_project_diagram gave of diagram {0}, version {1}. To read it again: {2}]'
DIAGRAM_LEFT = '[Left out to make room. draw_project_diagram gives it again.]'
# What stands for either in a run that cannot read that plan again.
PLAN_GONE = "[What was read here of a project's plan was left out to make room.]"
# They are trimmed only where what is sent in their place is at most one part in this many of them all, and the line names this many of them.
PLAN_SHARE = 2
READS_NAMED = 12
# A line cut from a longer one is looked for inside the artifact where it has this many characters, for this many lines.
PIECE, PIECES = 40, 64
# The tools whose reads are kept under no handle.
_READERS = (PROJECT_PLANS, DRAW_PROJECT_DIAGRAM)


class PlansRead(NamedTuple):
    """What of a project's plans may be trimmed: what was read of those of the project `project_id`, and with `diagrams` of its diagrams, in results of at least `least` tokens."""
    project_id: str
    least: int
    diagrams: bool = False


def least_read(result_bytes: int) -> int:
    """The fewest tokens of a read of a plan worth trimming, for a model that reads `result_bytes` of one result: half of that, and `LEAST` at most."""
    return min(LEAST, result_bytes // contexts.RESULT_BYTES_PER_TOKEN // 2)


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
         owner=None, stored: bool = True, plans: Optional[PlansRead] = None) -> list:
    """The results to trim of the request `whole`, as the record holds them (`results`), oldest first: `details`, `found`,
    `task_id` and `share` are what the summary would be cut by (`agent.summary.older_part`). `stored`: whether the run can read
    a stored result again; `plans`, what of a project's plans goes too, None for nothing. Nothing is read or measured
    where there is none of either."""
    names: dict = {}
    held: dict = {}
    reads: Dict[str, tuple] = {}  # a call that read of a plan: the plan's id and its version, and how it is read again
    done: set = set()
    for event in details['events']:
        if not owners.mine(event, owner):
            continue
        if event['type'] == ev.TOOL_CALL_START:
            names[event['call_id']] = called.of_kept(event['name'], (event.get('ours') or {}).get('call'))
        elif event['type'] == ev.TOOL_CALL_RESULT and isinstance((event.get('ours') or {}).get('artifact'), str):
            if stored:
                held[event['call_id']] = event['ours']
        elif event['type'] == ev.TOOL_CALL_RESULT and plans is not None:
            read = _read_of(event.get('ours') or {}, plans)
            if read is not None:
                reads[event['call_id']] = read
        elif event['type'] == ev.CUSTOM and event.get('name') == ev.TRIMMED:
            done.update(call_id for call_id, _content in trimmed_results(event.get('ours')))
    held = {call_id: ours for call_id, ours in held.items()
            if call_id not in done and names.get(call_id) not in (None, *presets.SKILL_TOOLS)}
    reads = {call_id: read for call_id, read in reads.items() if call_id not in done and names.get(call_id) == (PROJECT_PLANS if 'diagram' not in read[2] else DRAW_PROJECT_DIAGRAM)}
    if not held and not reads:
        return []
    made = summaries.cut(summaries.without(details, found, owner=owner), found, task_id,
                         summaries.keep(whole.limit, whole.output, whole.fixed, share), whole.scale, whole.notes,
                         whole.given, whole.pages, owner=owner)
    calls = {row['uid']: row['tool_call_id'] for row in details['messages'] if row['role'] == 'tool'}
    results = []
    together: Dict[tuple, list] = {}  # of each plan and version, its results worth trimming, oldest first
    order: Dict[str, int] = {}
    for item in made.older if made is not None else ():
        call_id = calls.get(item.uid) if item.message['role'] == 'tool' else None
        if call_id is None or call_id not in held and call_id not in reads:
            continue
        order[call_id] = len(order)
        tokens = summaries._size(item.message, whole.scale)
        if call_id in reads:
            if plans is not None and tokens >= plans.least:
                plan, version, read = reads[call_id]
                together.setdefault((plan, version), []).append((call_id, item.message, tokens, read))
            continue
        if tokens < LEAST:
            continue
        content = shortened(context, names[call_id], held[call_id], item.message['content'], tokens)
        now = summaries._size(dict(item.message, content=content), whole.scale) if content is not None else tokens
        if content is not None and now * SHARE <= tokens:
            results.append({'callId': call_id, 'name': names[call_id], 'handle': held[call_id]['artifact'],
                            'tokens': tokens, 'left': now, 'content': content})
    for (_plan, version), found_there in together.items():
        results += _plan_results(version, found_there, whole.scale)
    return sorted(results, key=lambda each: order[each['callId']])


def _read_of(ours: dict, plans: PlansRead) -> Optional[tuple]:
    """(the plan's id, its version, `types.PLAN_READ`) of a result that gave something of a plan of the project `plans` names, or of a diagram of it, by its name there in place of the plan's id; None
    for any other, and for one whose facts lack a part, as those of an older build do."""
    facts = ours.get('facts')
    if not isinstance(facts, dict):
        return None
    given, read = facts.get(PLAN_GIVEN), facts.get(PLAN_READ)
    if ours.get('ending') != ev.ENDED_OK or not isinstance(given, dict) or not isinstance(read, dict) or given.get('project') != plans.project_id:
        return None
    if isinstance(read.get('diagram'), str):
        return (given.get('plan'), given.get('version'), read) if plans.diagrams else None
    if given.get('plan') is None or not isinstance(read.get('what'), str) or not isinstance(read.get('call'), dict) or read.get('number') is None:
        return None
    return given['plan'], given.get('version'), read


def _plan_results(version: Optional[int], found: List[Tuple[str, dict, int, dict]], scale: float) -> list:
    """The results to trim that gave something of one plan, or of one diagram, in one `version`, oldest first, each its call's id, its message, its tokens and how it is read again; none where too little is
    won."""
    results: List[dict] = []
    for place, (call_id, message, tokens, read) in enumerate(found):
        diagram = read.get('diagram')
        if diagram is not None:
            content = DIAGRAM_LEFT if place else DIAGRAM_WORDS.format(diagram, version, diagram_call(diagram))
        else:
            content = PLAN_LEFT if place else plan_line(version, [each[3] for each in found])
        results.append({'callId': call_id, 'name': PROJECT_PLANS if diagram is None else DRAW_PROJECT_DIAGRAM,
                        'read': f'{read["what"]} of plan {read["number"]}' if diagram is None else f'diagram {diagram}', 'tokens': tokens,
                        'left': summaries._size(dict(message, content=content), scale), 'content': content})
    return results if sum(each['left'] for each in results) * PLAN_SHARE <= sum(each['tokens'] for each in results) else []


def of_plans_elsewhere(details, project: Callable[[], Optional[str]], diagrams: Callable[[], bool]) -> dict:
    """`details` with `PLAN_GONE` in place of the line of each trimmed read of a plan or a diagram that is not of the project `project()`, which is None where the run that is sent them is told of no
    plans; and of each of a diagram where that run has not the tool that reads one, `diagrams()`, as one that reviews a task has not. Each is asked for only where such a read was trimmed."""
    def trimmed(event) -> bool:
        return event['type'] == ev.CUSTOM and event.get('name') == ev.TRIMMED and isinstance(event.get('ours'), dict)
    went = {each.get('callId'): each['name'] for event in details['events'] if trimmed(event) for each in event['ours'].get('results') or () if each.get('name') in _READERS}
    if not went:
        return details
    here = project()
    read = {name for name in set(went.values()) if here is not None and (name != DRAW_PROJECT_DIAGRAM or diagrams())}
    ours = {event['call_id'] for event in details['events'] if event['type'] == ev.TOOL_CALL_RESULT and went.get(event['call_id']) in read
            and (((event.get('ours') or {}).get('facts') or {}).get(PLAN_GIVEN) or {}).get('project') == here}
    if went.keys() == ours:
        return details

    def sent(each: dict) -> dict:
        return dict(each, content=PLAN_GONE) if each.get('name') in _READERS and each.get('callId') not in ours else each
    return dict(details, events=[dict(event, ours={**event['ours'], 'results': [sent(each) for each in event['ours'].get('results') or ()]}) if trimmed(event) else event
                                 for event in details['events']])


def plan_line(version: Optional[int], reads: List[dict]) -> str:
    """The one line that stands for the `reads` (`types.PLAN_READ`) of one plan in one version: each thing once, and a call for the first of each kind."""
    whats = list(dict.fromkeys(read['what'] for read in reads))
    more = [f'{len(whats) - READS_NAMED} more'] if len(whats) > READS_NAMED else []
    named = [*whats[:READS_NAMED], *more]
    said = named[0] if len(named) == 1 else f'{", ".join(named[:-1])} and {named[-1]}'
    calls: Dict[tuple, dict] = {}
    for read in reads:
        calls.setdefault(tuple(sorted(read['call'])), read['call'])
    return PLAN_WORDS.format(reads[0]['number'], f', version {version}' if version is not None else '', said, 'it' if len(whats) == 1 else 'one',
                             ' or '.join(reading_call(**call) for call in calls.values()))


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


__all__ = ['LEAST', 'PLAN_LEFT', 'PLAN_SHARE', 'PLAN_WORDS', 'PlansRead', 'SHARE', 'WORDS', 'find', 'least_read', 'left', 'plan_line', 'shortened', 'value']
