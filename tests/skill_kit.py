"""Skills written for the tests: a folder named for the skill, with a `SKILL.md` of a header and a body."""
from pathlib import Path
from typing import Mapping, Union
from unittest.mock import patch

import yaml

from src.engine import events as ev
from src.skills import places

# Tureen's own skills (WP-297), in the order a list has them.
BUILT_IN_NAMES = ['tureen-diagrams', 'tureen-skill-author', 'tureen-sub-agents', 'tureen-tools']
# Where they are, which the suite's processes do not look (`runner_home.no_builtin_skills`).
BUILT_IN = str(Path(places.__file__).with_name('builtin'))


def built_in(folder: str = BUILT_IN):
    """Tureen's own skills, found in this process while the patch given lasts (or those of another `folder`)."""
    return patch.object(places, 'BUILTIN_FOLDER', folder)


def write_skill(parent, name: str, header: Union[str, Mapping], body: str = '', *, file: str = 'SKILL.md') -> Path:
    """The folder `parent/name`, made, with `file` in it: `---`, the header (YAML text as it is, or a map written
    as YAML), `---` and the body. Gives the folder."""
    folder = Path(parent) / name
    folder.mkdir(parents=True, exist_ok=True)
    text = header if isinstance(header, str) else yaml.safe_dump(dict(header), sort_keys=False, allow_unicode=True)
    (folder / file).write_text('---\n' + text.rstrip('\n') + '\n---\n' + body, encoding='utf-8')
    return folder


def rows_of(events, run_id='run'):
    """The log's `events` as `RunStore.context_details` gives those the tools of skills read."""
    return [{'run_id': run_id, 'stretch_id': run_id, 'sequence': sequence, 'type': event['type'], 'content': None,
             'message_id': event.get('messageId'), 'role': event.get('role'), 'owner': event.get('subagentRunId'),
             'call_id': event.get('toolCallId'), 'name': event.get('name') or event.get('toolCallName'), 'code': None,
             'parent': event.get('parentMessageId'),
             'ours': event.get('value') or (event.get('metadata') or {}).get(ev.TUREEN)}
            for sequence, event in enumerate(events, 1)]


def giving(*names):
    """While the patch given lasts, an agent's run is given the skills `names` by Tureen itself (WP-300,
    `agent.skill_tools.give`) as its first request is due, its list taken."""
    from src.agent import loop, skill_tools
    take = loop.AgentKind._take_skills

    def taking(kind, context, stretch):
        taken = take(kind, context, stretch)
        skill_tools.give(context, kind.skills, names, kind.result_bytes(context, stretch), kind.project(context))
        return taken
    return patch.object(loop.AgentKind, '_take_skills', taking)
