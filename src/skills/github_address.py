"""The address of a skill on GitHub as a person gives it, read (step 13, WP-308): whose repository, and what was said of the
branch, tag or commit and of the folder. Pure: nothing is asked, and nothing here says that any of it is there.

**Taken** (`parse`): `OWNER/REPO` and `OWNER/REPO@REF`; and the addresses of GitHub's own pages, `http` read as `https`, one
that begins with the name of a site and no scheme (`github.com/…`) read as `https` too, a query, a fragment and a last slash
aside: `github.com/OWNER/REPO`, with or without `.git` or `www.`; `…/tree/REF/PATH`; `…/blob/REF/PATH/SKILL.md`, which is
the file's folder; and that file's own address on `raw.githubusercontent.com`. Where the ref ends and the path begins cannot
be told from an address, as a branch's name may hold a slash: both are `rest`, and GitHub is asked (`skills.github`). One
that writes a ref whole (`refs/heads/main`, as GitHub's own raw addresses do) says of which `kind` it is.

**Refused** (`unpacking.Refused`, whose codes `skills.words` has the words of): what is fetched another way, another host, a
gist, any other page, a folder after `OWNER/REPO` with no address, and a name that is not of GitHub's form."""
import re
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import unquote, urlsplit

from ..hidden_text import hidden_character
from .reading import FILE, LOWER_FILE
from .unpacking import Refused

WEB = ('github.com', 'www.github.com')
RAW = 'raw.githubusercontent.com'
GISTS = ('gist.github.com', 'gist.githubusercontent.com')
BRANCH, TAG, COMMIT = 'branch', 'tag', 'commit'

ADDRESS_MOST = 2000
_NAME = re.compile('[A-Za-z0-9._-]{1,100}')
_PORTS = {'http': 80, 'https': 443}
_OTHER_WAYS = ('ssh', 'git', 'git+ssh')
# What no ref of git's may hold.
_NO_REF = re.compile(r'[ ~^:?*\[\\]|@\{')
_KINDS = {'refs/heads': BRANCH, 'refs/tags': TAG}


@dataclass(frozen=True)
class Address:
    """`ref`: the branch, tag or commit where it was given alone. `rest`: the parts of a page's address after `tree` or `blob`,
    a ref's and then a folder's; `kind`, what the ref is, where the address says so."""
    owner: str
    repo: str
    ref: Optional[str] = None
    rest: tuple = ()
    kind: Optional[str] = None


def parse(given: str) -> Address:
    """What an address says; `Refused` for one that is not taken (see the module)."""
    text = given.strip()
    if not text or len(text) > ADDRESS_MOST or any(map(_hidden, text)):
        raise Refused('github_form')
    if text.startswith('git@'):
        raise Refused('github_ssh')
    scheme, found, _after = text.partition('://')
    if not found:
        site, slash, _path = text.partition('/')
        return _page('https://' + text) if slash and site.lower() in (*WEB, RAW) else _short(text)
    if scheme.lower() in _OTHER_WAYS:
        raise Refused('github_ssh')
    return _page(text)


def _hidden(character: str) -> bool:
    return character < ' ' or hidden_character(character)


def kept(source: Mapping) -> Address:
    """Where a skill came from, by its `source` in the store: its folder on its branch, as that is now."""
    return Address(source['owner'], source['repo'], rest=(*source['ref'].split('/'), *filter(None, source['path'].split('/'))),
                   kind=BRANCH)


def named(owner: str, repo: str) -> tuple:
    """The two names, checked."""
    if not all(_NAME.fullmatch(name) and name not in ('.', '..') for name in (owner, repo)):
        raise Refused('github_form')
    return owner, repo


def _short(text: str) -> Address:
    names, at, ref = text.rstrip('/').partition('@')
    parts = names.split('/')
    if len(parts) > 2 or parts[0].lower() in (*WEB, RAW):
        raise Refused('github_path')
    if len(parts) < 2:
        raise Refused('github_form')
    if at and (not ref or _NO_REF.search(ref) or not _plain(ref.split('/'))):
        raise Refused('github_form')
    owner, repo = named(parts[0], parts[1].removesuffix('.git'))
    return Address(owner, repo, ref or None)


def _plain(parts: list) -> bool:
    """Whether these can be the parts of a path in an address that goes nowhere else."""
    return not any(part in ('', '.', '..') or '\\' in part or any(map(_hidden, part)) for part in parts)


def _page(text: str) -> Address:
    try:
        split = urlsplit(text)
        host, port = (split.hostname or '').rstrip('.'), split.port
        parts = [part for part in unquote(split.path, errors='strict').split('/') if part]
    except ValueError:
        raise Refused('github_form') from None
    scheme = split.scheme.lower()
    if scheme not in _PORTS or not host or '@' in split.netloc or port not in (None, _PORTS[scheme]):
        raise Refused('github_form')
    if host in GISTS:
        raise Refused('github_gist')
    if host not in (*WEB, RAW):
        raise Refused('github_host', host=host)
    if len(parts) < 2 or not _plain(parts):
        raise Refused('github_form')
    owner, repo = named(parts[0], parts[1].removesuffix('.git'))
    if host != RAW:
        if len(parts) == 2:
            return Address(owner, repo)
        page, rest = parts[2], parts[3:]
        if page not in ('tree', 'blob') or not rest:
            raise Refused('github_page')
    else:
        page, rest = 'blob', parts[2:]
    kind = _KINDS.get('/'.join(rest[:2]))
    if kind is not None:
        rest = rest[2:]
    if page == 'blob':
        if len(rest) < 2 or rest[-1] not in (FILE, LOWER_FILE):
            raise Refused('github_page')
        rest = rest[:-1]
    if not rest:
        raise Refused('github_page')
    return Address(owner, repo, rest=tuple(rest), kind=kind)
