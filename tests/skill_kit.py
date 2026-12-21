"""Skills written for the tests: a folder named for the skill, with a `SKILL.md` of a header and a body."""
from pathlib import Path
from typing import Mapping, Union

import yaml

# Tureen's own skills (WP-297), in the order a list has them.
BUILT_IN_NAMES = ['tureen-skill-author', 'tureen-sub-agents', 'tureen-tools']


def write_skill(parent, name: str, header: Union[str, Mapping], body: str = '', *, file: str = 'SKILL.md') -> Path:
    """The folder `parent/name`, made, with `file` in it: `---`, the header (YAML text as it is, or a map written
    as YAML), `---` and the body. Gives the folder."""
    folder = Path(parent) / name
    folder.mkdir(parents=True, exist_ok=True)
    text = header if isinstance(header, str) else yaml.safe_dump(dict(header), sort_keys=False, allow_unicode=True)
    (folder / file).write_text('---\n' + text.rstrip('\n') + '\n---\n' + body, encoding='utf-8')
    return folder
