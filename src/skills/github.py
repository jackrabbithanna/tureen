"""A skill's files from a public repository on GitHub (step 13, WP-308): what an address (`skills.github_address`) names turned
into a commit, and that commit's files written into one zip, which `engine.skill_imports` then takes as it takes any. The
daemon alone loads this: the window has no HTTP client. Nothing fetched is run, and no path is made of a name GitHub gave: the
zip is a file the caller opened.

**Three names are ever connected to** (`NAMES`), checked before every request and at each redirect, which is followed by hand,
`REDIRECTS_MOST` at most, over HTTPS alone; one to any other name ends the import. A name is looked up once, every address
of it has to be a public one, and those alone are connected to, with no proxy and against the system's certificates
(`tools.web`'s `resolve` and `pinned`).

**What is sent:** the request, `Host`, `Connection`, `User-Agent: Tureen`, and to the API two headers more (`_ASKED`). No key,
no cookie, no referrer, nothing of the person or the computer. No answer is asked for or taken compressed, so its bytes are
counted as they come.

**What is asked** (`Client.place`, `Client.look`): the repository, where no branch was given, for its default one; else the
branches, then the tags, that begin with the ref's first part, of which the longest the address begins with is the ref; the
ref's commit; and the commit's list of files. All of it, sizes and links too, is judged from that list before a byte of a file
is asked for; then the skills' files alone are fetched (`Client.files`), `AT_ONCE` at a time. The whole archive is fetched
(`Client.archive`) only where GitHub cut the list short and no folder was named. In a named folder whose repository's list is
cut or larger than `ANSWER_MOST`, the folder is found one level at a time, a question each, and then listed.

**Bounds:** `REQUEST_SECONDS` for a request, `SECONDS` for them all and `ARCHIVE_SECONDS` with an archive, whose own request has
to begin to be answered within the first; `ANSWER_MOST`, `files`' and `unpacking`'s sizes.

What ends it is `unpacking.Refused`, a code and its facts for `skills.words`, or `unpacking.Stopped`. No answer of GitHub's is
given as it is.

**Of GitHub's interface,** the addresses and headers are the table below. It was written from knowledge of the documented
interface and proved against the tests' own server alone. Taken for granted beyond it: a list of matching refs is
whole in one answer; `git/trees/` takes a folder's own sha as it does a commit's, and without `recursive` gives one level; a
commit's short sha is answered as a ref is."""
import json
import os
import re
import stat
import threading
import time
import zipfile
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Iterable, List, Optional
from urllib.parse import quote, urljoin, urlsplit

from ..tools.types import ToolError
from ..tools.web import local_address, pinned, resolve
from ..web_import import REDIRECTS
from . import packing
from .files import BYTES_MOST, FILES_MOST
from .github_address import BRANCH, COMMIT, TAG, Address, named
from .unpacking import (ARCHIVE_MOST, DEEPEST, FILE_MOST, Clock, Found, Late, Refused, Stopped, find, left_out, name_fault)

from gi.repository import Gio, GLib, Soup  # Soup 3, as `web_import` requires it

API, ARCHIVES, FILES = 'api.github.com', 'codeload.github.com', 'raw.githubusercontent.com'
NAMES = frozenset((API, ARCHIVES, FILES))
# Each address, its parts filled in quoted.
REPOSITORY = f'https://{API}/repos/{{0}}/{{1}}'
COMMIT_OF = REPOSITORY + '/commits/{2}'
MATCHING = REPOSITORY + '/git/matching-refs/{2}/{3}'
TREE = REPOSITORY + '/git/trees/{2}'
WHOLE = '?recursive=1'
FILE_AT = f'https://{FILES}/{{0}}/{{1}}/{{2}}/{{3}}'
ARCHIVE_AT = f'https://{ARCHIVES}/{{0}}/{{1}}/zip/{{2}}'
USER_AGENT = 'Tureen'
JSON, SHA = 'application/vnd.github+json', 'application/vnd.github.sha'
_ASKED = {'X-GitHub-Api-Version': '2022-11-28'}  # and `Accept`
LEFT, ENDS, PAUSE = 'x-ratelimit-remaining', 'x-ratelimit-reset', 'retry-after'

REDIRECTS_MOST = 5
REQUEST_SECONDS = 30.0
SECONDS = 120.0
ARCHIVE_SECONDS = 300.0
ANSWER_MOST = 4 * 1024 * 1024
AT_ONCE = 4
# The most folders named where an address's own holds no skill.
NAMED_MOST = 10

_PIECE = 64 * 1024
_SHA = re.compile('[0-9a-f]{40}')
_SHORT = re.compile('[0-9a-f]{7,40}')
_LINK = '120000'
_SPACES = ((BRANCH, 'heads'), (TAG, 'tags'))
# The one folder everything lies in, in the zip made here and in a list looked through, as GitHub's own archive has one.
_TOP = 'repository'

# Set by every entry point of the tests, in each process of theirs: then nothing is connected to but what a test put in
# place of GitHub (`REACH`).
TESTS = 'TUREEN_TESTS'


class NoReach(RuntimeError):
    """A test asked for GitHub itself."""


class Reach:
    """How the three names are reached: looked up, connected to, and their certificates checked. The tests alone make another,
    whose every address is their own server's."""
    port = 443
    trust: Any = None  # the system's

    def lookup(self, name: str) -> tuple:
        return resolve(name)

    def dial(self, address: str) -> str:
        return address


REACH: Optional[Reach] = None


def reach() -> Reach:
    """How GitHub is reached; `NoReach` in a process of the tests where none was put in its place."""
    if REACH is not None:
        return REACH
    if os.environ.get(TESTS):
        raise NoReach('A test reaches GitHub at a server of its own alone (tests/github_kit.py)')
    return Reach()


@dataclass(frozen=True)
class Place:
    """What an address names: the repository as GitHub names it now, the ref as given and of which kind it is, its commit,
    and the folder's path, as its parts."""
    owner: str
    repo: str
    ref: str
    kind: str
    commit: str
    path: tuple


@dataclass(frozen=True)
class Listed:
    """An entry of a list of files that is no folder, or one of a level where `folder` says so: the parts of its path below
    what was listed."""
    parts: tuple
    mode: str
    size: int
    sha: str
    folder: bool = False
    submodule: bool = False

    def is_dir(self) -> bool:
        return self.folder


@dataclass(frozen=True)
class Wanted:
    """A file to fetch: its path below the place's folder, its size and whether it may be executed."""
    parts: tuple
    size: int
    runs: bool


@dataclass
class Looked:
    """What was found of a place's skills in its list of files: the files of those that are taken; those refused, each with
    its path in the repository and why; what is passed over in those taken; and how many more skills there are than are
    offered."""
    files: List[Wanted]
    refused: List[tuple]
    left: List[str]
    more: int


@dataclass(frozen=True)
class _Answer:
    status: int
    name: str
    headers: dict
    body: bytes


class _Clock(Clock):
    """An import's time, whose end is GitHub's to have been too slow for."""

    def check(self) -> None:
        try:
            super().check()
        except Late:
            raise Refused('github_late') from None


class _Request:
    """The time a request may take, and what stops it: `cancel`, once `stop` is cancelled or its time is over (`late`)."""

    def __init__(self, stop: Gio.Cancellable, seconds: float):
        self.cancel, self.late = Gio.Cancellable(), False
        self._stop = stop
        self._handler = stop.connect(lambda *_args: self.cancel.cancel())
        self._timer: Any = None
        self.within(seconds)

    def within(self, seconds: float) -> None:
        """It has this long from now."""
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(max(0.0, seconds), self._over)
        self._timer.daemon = True
        self._timer.start()

    def _over(self) -> None:
        self.late = True
        self.cancel.cancel()

    def close(self) -> None:
        self._timer.cancel()
        if self._handler:
            self._stop.disconnect(self._handler)


class _Line:
    """One thread's connections, one session a name: a session is its thread's."""

    def __init__(self, client: 'Client'):
        self._client, self._sessions = client, {}  # type: ignore[var-annotated]

    def session(self, name: str) -> Any:
        if name not in self._sessions:
            port, trust, addresses = self._client.addresses(name)
            options: dict = dict(remote_connectable=pinned(name, port, addresses), proxy_resolver=None,
                                 timeout=int(REQUEST_SECONDS), user_agent=USER_AGENT)
            if trust is not None:
                options['tls_database'] = trust
            made = Soup.Session(**options)
            made.remove_feature_by_type(Soup.ContentDecoder)
            self._sessions[name] = made
        return self._sessions[name]

    def close(self) -> None:
        for session in self._sessions.values():
            session.abort()


def _known(url: str) -> str:
    """The name an address is on; `Refused` where it is none that is fetched from."""
    try:
        split = urlsplit(url)
        name, port = split.hostname or '', split.port
    except ValueError:
        name = ''
    if name and name not in NAMES:
        raise Refused('github_elsewhere', host=name)
    if not name or split.scheme != 'https' or '@' in split.netloc or port not in (None, 443):
        raise Refused('github_unclear', name='GitHub')
    return name


def _quoted(parts: Iterable[str]) -> str:
    return '/'.join(quote(part, safe='') for part in parts)


def _number(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, str) and re.fullmatch('[0-9]{1,12}', value) else None


class Client:
    """One import's requests, until `cancel` is cancelled or its time is over; to be closed. `told({'remaining', 'reset'})` is
    called with what GitHub says is left of the hour, after each question."""

    def __init__(self, cancel: Gio.Cancellable, told: Callable[[dict], Any] = lambda _hour: None):
        self._reach = reach()  # first: with none, nothing is made
        self._told = told
        self._began = time.monotonic()
        self._end = self._began + SECONDS
        self._stop = Gio.Cancellable()
        self._cancel = cancel
        self._handler = cancel.connect(lambda *_args: self._stop.cancel())
        self._addresses: dict = {}
        self._line = _Line(self)
        self._moved = False  # GitHub sent a question on: the repository has another name now
        self.clock = _Clock(self._end, self._stop)

    def __enter__(self) -> 'Client':
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._line.close()
        if self._handler:
            self._cancel.disconnect(self._handler)

    # Requests.

    def addresses(self, name: str) -> tuple:
        """(the port, the certificates trusted, the addresses a name is connected to at), looked up once."""
        if name not in self._addresses:
            try:
                found = self._reach.lookup(name)
            except ToolError:
                raise Refused('github_unreached', name=name) from None
            if any(map(local_address, found)):
                raise Refused('github_local', name=name)
            self._addresses[name] = tuple(map(self._reach.dial, found))
        return self._reach.port, self._reach.trust, self._addresses[name]

    def _get(self, line: _Line, url: str, most: int, accept: Optional[str] = None,
             into: Optional[Callable[[bytes], Any]] = None) -> Optional[_Answer]:
        """The answer to an address, redirects followed; None for one longer than `most` bytes. With `into`, a good answer's
        bytes go to it as they come, for as long as the import may take."""
        for _hop in range(REDIRECTS_MOST + 1):
            name = _known(url)
            found = self._one(line, name, url, most, accept, into)
            if not isinstance(found, str):
                return found
            url = found
        raise Refused('github_unclear', name='GitHub')

    def _one(self, line: _Line, name: str, url: str, most: int, accept: Optional[str],
             into: Optional[Callable[[bytes], Any]]) -> Any:
        """As `_get`, for one request; the address it was sent on to, where it was."""
        if self._stop.is_cancelled():
            raise Stopped()
        session = line.session(name)
        message = Soup.Message.new('GET', url)
        if message is None:
            raise Refused('github_unclear', name=name)
        message.set_flags(Soup.MessageFlags.NO_REDIRECT)
        if name == API:
            for header, value in {'Accept': accept or JSON, **_ASKED}.items():
                message.get_request_headers().replace(header, value)
        request = _Request(self._stop, min(REQUEST_SECONDS, self._end - time.monotonic()))
        stream, read = None, False
        try:
            stream = session.send(message, request.cancel)
            status, given = int(message.get_status()), message.get_response_headers()
            headers = {each: given.get_one(each) for each in (LEFT, ENDS, PAUSE)}
            if name == API:
                self._hour(headers)
            if status in REDIRECTS:
                self._moved = self._moved or name == API
                return urljoin(url, given.get_one('Location') or 'x:')
            good = status == 200
            if into is not None and good:
                request.within(self._end - time.monotonic())
            pieces: list = []
            size = 0
            while piece := stream.read_bytes(_PIECE, request.cancel).get_data():
                size += len(piece)
                if size > most:
                    if not good:
                        break  # what it says beside a refusal is not read
                    return None
                if good:
                    pieces.append(piece) if into is None else into(piece)
            read = size <= most
            return _Answer(status, name, headers, b''.join(pieces))
        except GLib.Error as exc:
            raise self._fault(exc, name, request) from None
        finally:
            request.close()
            if stream is not None:
                if not read:
                    request.cancel.cancel()  # else closing it could wait for the rest
                try:
                    stream.close(request.cancel)
                except GLib.Error:
                    pass

    def _fault(self, exc: GLib.Error, name: str, request: _Request) -> Exception:
        if self._stop.is_cancelled():
            return Stopped()
        if time.monotonic() >= self._end:
            return Refused('github_late')
        if request.late or exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            return Refused('github_slow', name=name)
        if exc.domain == GLib.quark_to_string(Gio.tls_error_quark()):
            return Refused('github_certificate', name=name)
        return Refused('github_unreached', name=name)

    def _hour(self, headers: dict) -> None:
        left, ends = _number(headers[LEFT]), _number(headers[ENDS])
        if left is not None and ends is not None:
            self._told({'remaining': left, 'reset': ends})

    @staticmethod
    def _refusal(answer: _Answer) -> Refused:
        """What an answer that is none of those looked for says."""
        if answer.status in (403, 429):
            if answer.headers[LEFT] == '0':
                return Refused('github_hour', reset=_number(answer.headers[ENDS]))
            seconds = _number(answer.headers[PAUSE])
            if seconds is not None:
                return Refused('github_pause', seconds=seconds)
        return Refused('github_answered', name=answer.name, status=answer.status)

    def _asked(self, url: str, accept: Optional[str] = None, none: tuple = (404,)) -> Any:
        """A question's answer, read as JSON, or as text where that was asked for; None for a status of `none`."""
        answer = self._get(self._line, url, ANSWER_MOST, accept)
        if answer is None:
            raise Refused('github_too_many')
        if answer.status in none:
            return None
        if answer.status != 200:
            raise self._refusal(answer)
        try:
            text = answer.body.decode('utf-8')
            return text.strip() if accept == SHA else json.loads(text)
        except (ValueError, RecursionError):
            raise Refused('github_unclear', name=API) from None

    # From an address to a commit.

    def place(self, address: Address) -> Place:
        """The commit an address names, and the folder; `Refused` where GitHub has no such thing."""
        owner, repo = address.owner, address.repo
        default = None
        rest: tuple = ()
        if address.ref is not None:
            ref, kind = address.ref, self._kind(address)
        elif address.rest:
            ref, kind, rest = self._divided(address)
        else:
            owner, repo, default = self._repository(address)
            ref, kind = default, BRANCH
        sha = self._asked(COMMIT_OF.format(quote(owner), quote(repo), _quoted(ref.split('/'))), SHA, (404, 422))
        if sha is None or kind == COMMIT and not sha.startswith(ref.lower()):
            if default is None:
                self._repository(address)  # it is that which is missing, where it is
            raise Refused('github_ref', repository=f'{owner}/{repo}', ref=ref)
        if not _SHA.fullmatch(sha):
            raise Refused('github_unclear', name=API)
        if self._moved and default is None:  # its files are asked for by the name it has now
            owner, repo, _default = self._repository(address)
        return Place(owner, repo, ref, kind, sha, rest)

    @staticmethod
    def _missing(address: Address) -> Refused:
        return Refused('github_repository', repository=f'{address.owner}/{address.repo}')

    def _repository(self, address: Address) -> tuple:
        """(the owner, the name, the default branch) of a repository as it is now."""
        found = self._asked(REPOSITORY.format(quote(address.owner), quote(address.repo)))
        if found is None:
            raise self._missing(address)
        try:
            if found['private']:
                raise self._missing(address)
            owner, _slash, repo = found['full_name'].partition('/')
            branch = found['default_branch']
            if not isinstance(branch, str) or not branch or {'', '.', '..'} & set(branch.split('/')):
                raise ValueError
            return (*named(owner, repo), branch)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Refused('github_unclear', name=API) from None
        except Refused as refused:
            if refused.note.code == 'github_form':  # a name no repository has
                raise Refused('github_unclear', name=API) from None
            raise

    def _refs(self, address: Address, space: str, first: str) -> list:
        """The names of the branches or tags that begin with `first`."""
        found = self._asked(MATCHING.format(quote(address.owner), quote(address.repo), space, _quoted(first.split('/'))))
        if found is None:
            raise self._missing(address)
        start = f'refs/{space}/'
        try:
            return [each['ref'][len(start):] for each in found if each['ref'].startswith(start)]
        except (KeyError, TypeError, AttributeError):
            raise Refused('github_unclear', name=API) from None

    def _kind(self, address: Address) -> str:
        """Of which kind a ref given alone is: a branch before a tag, as `github.com/…/tree/` has it."""
        ref = address.ref or ''
        if not _SHA.fullmatch(ref.lower()):
            for kind, space in _SPACES:
                if ref in self._refs(address, space, ref):
                    return kind
            if not _SHORT.fullmatch(ref.lower()):
                raise Refused('github_ref', repository=f'{address.owner}/{address.repo}', ref=ref)
        return COMMIT

    def _divided(self, address: Address) -> tuple:
        """(the ref, its kind, the folder's path) of an address's `rest`."""
        rest = address.rest
        if address.kind is None and _SHA.fullmatch(rest[0].lower()):
            return rest[0], COMMIT, rest[1:]
        for kind, space in _SPACES:
            if address.kind in (None, kind):
                refs = {tuple(name.split('/')) for name in self._refs(address, space, rest[0])}
                for length in range(len(rest), 0, -1):
                    if rest[:length] in refs:
                        return '/'.join(rest[:length]), kind, rest[length:]
        raise Refused('github_rest', repository=f'{address.owner}/{address.repo}', rest='/'.join(rest))

    # What the commit holds.

    def _listed(self, place: Place, sha: str, whole: bool = True) -> tuple:
        """(what a commit or a folder of it holds, all of it with `whole` and else one level; whether GitHub cut that
        short)."""
        found = self._asked(TREE.format(quote(place.owner), quote(place.repo), sha) + (WHOLE if whole else ''))
        try:
            cut, made = found['truncated'], []
            for each in found['tree']:
                self.clock.check()
                kind, size, parts = each['type'], each.get('size', 0), tuple(each['path'].split('/'))
                if not isinstance(size, int) or size < 0 or not _SHA.fullmatch(each['sha']) or {'', '.', '..'} & set(parts):
                    raise ValueError
                if kind != 'tree' or not whole:
                    made.append(Listed(parts, str(each['mode']), size, each['sha'], kind == 'tree', kind == 'commit'))
            return made, bool(cut)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Refused('github_unclear', name=API) from None

    def look(self, place: Place, most: int) -> Optional[Looked]:
        """The place's skills by the commit's list of files, each held to a skill's limits and all to `most` bytes, before
        any file is asked for; None where GitHub cut the list short and the archive has to say. `Refused` where there is no
        skill."""
        everything: Optional[list] = None
        try:
            everything, cut = self._listed(place, place.commit)
        except Refused as refused:
            if refused.note.code != 'github_too_many' or not place.path:
                raise
            cut = True
        deep = len(place.path)
        if cut and not place.path:
            return None
        if cut:
            files, everything = self._folder(place), None
        else:
            assert everything is not None
            files = [Listed(each.parts[deep:], each.mode, each.size, each.sha, submodule=each.submodule) for each in everything
                     if each.parts[:deep] == place.path and len(each.parts) > deep]
        skills, more = self._find(files)
        if not skills:
            raise self._no_skill(place, everything)
        return self._judged(place, skills, more, most)

    def _find(self, files: list) -> tuple:
        return find((((_TOP, *each.parts), each) for each in files), self.clock)

    def _no_skill(self, place: Place, everything: Optional[list]) -> Refused:
        if not place.path:
            return Refused('github_no_skill')
        skills, more = ((), 0) if everything is None else self._find(everything)
        there = ['/'.join(each.parts[1:]) or '/' for each in skills]
        return Refused('github_path_no_skill', path='/'.join(place.path), folders=there[:NAMED_MOST],
                       more=max(0, len(there) - NAMED_MOST) + more)

    def _folder(self, place: Place) -> list:
        """What the place's folder holds, found from the top one level at a time."""
        if len(place.path) > DEEPEST:
            raise self._no_skill(place, None)
        sha = place.commit
        for part in place.path:
            entries, _cut = self._listed(place, sha, whole=False)
            found = next((each for each in entries if each.parts == (part,) and each.folder), None)
            if found is None:
                raise self._no_skill(place, None)
            sha = found.sha
        files, cut = self._listed(place, sha)
        if cut:
            raise Refused('github_too_many')
        return files

    def _judged(self, place: Place, skills: Iterable[Found], more: int, most: int) -> Looked:
        made, total = Looked([], [], [], more), 0
        full = False
        for skill in skills:
            below = skill.parts[1:]
            path = '/'.join((*place.path, *below))
            try:
                if full:
                    raise Refused('unpacks_too_large')
                files, left = self._fits(skill)
                size = sum(each.size for _parts, each in files)
                full = total + size > most
                if full:
                    raise Refused('unpacks_too_large')
            except Refused as refused:
                made.refused.append((path, refused.note))
                continue
            total += size
            made.files += [Wanted((*below, *parts), each.size, each.mode.endswith('755')) for parts, each in files]
            made.left += ['/'.join(filter(None, (path, *parts))) for parts in left]
        return made

    def _fits(self, skill: Found) -> tuple:
        """(a skill's files, each with the parts of its path in it; what is passed over); `Refused` past a skill's limits, in
        the order and the words an archive's are."""
        files: list = []
        left: dict = {}
        total = 0
        for entry in skill.entries:
            self.clock.check()
            name, listed, passed = '/'.join(entry.parts), entry.info, left_out(entry.parts)
            if passed is not None:
                left[entry.parts[:passed]] = True
                continue
            whole = '/'.join((*skill.parts[1:], *entry.parts))
            fault = name_fault(whole)
            if fault is not None:
                raise Refused(fault, name=whole)
            if listed.submodule:
                raise Refused('submodule', file=name)
            if listed.mode == _LINK:
                raise Refused('link', file=name)
            files.append((entry.parts, listed))
            total += listed.size
            for past, code in ((len(files) > FILES_MOST, 'too_many_files'), (listed.size > FILE_MOST, 'file_too_large'),
                               (total > BYTES_MOST, 'skill_too_large')):
                if past:
                    raise Refused(code, file=name, most=FILES_MOST)
        return files, list(left)

    # Its files.

    def files(self, place: Place, wanted: List[Wanted], into: BinaryIO, told: Callable[[int, int], Any]) -> None:
        """Fetch these at the place's commit and write them as one zip into the open file `into`, everything in one folder;
        `told(done, all)` after each."""
        waiting, guard, done = iter(wanted), threading.Lock(), 0
        failed: list = []
        with zipfile.ZipFile(into, 'w') as writer:
            def one(line: _Line, file: Wanted) -> None:
                nonlocal done
                name = '/'.join(file.parts)
                answer = self._get(line, FILE_AT.format(quote(place.owner), quote(place.repo), place.commit,
                                                        _quoted((*place.path, *file.parts))), file.size)
                if answer is not None and answer.status != 200:
                    raise self._refusal(answer)
                if answer is None or len(answer.body) != file.size:
                    raise Refused('github_size', file=name)
                with guard:
                    writer.writestr(packing.entry_of(f'{_TOP}/{name}', stat.S_IFREG | (0o755 if file.runs else 0o644)),
                                    answer.body)
                    done += 1
                    told(done, len(wanted))

            def work() -> None:
                line = _Line(self)
                try:
                    while not self._stop.is_cancelled():
                        with guard:
                            file = next(waiting, None)
                        if file is None:
                            return
                        one(line, file)
                except BaseException as exc:
                    failed.append(exc)
                    self._stop.cancel()  # the others' too
                finally:
                    line.close()
            threads = [threading.Thread(target=work, name='TureenGitHub', daemon=True)
                       for _number in range(min(AT_ONCE, len(wanted)))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        if failed:
            raise failed[0]
        if self._stop.is_cancelled():
            raise Stopped()

    def archive(self, place: Place, into: BinaryIO) -> None:
        """Fetch the whole repository at the place's commit, a zip, into the open file `into`."""
        self._end = self.clock.end = self._began + ARCHIVE_SECONDS
        answer = self._get(self._line, ARCHIVE_AT.format(quote(place.owner), quote(place.repo), place.commit), ARCHIVE_MOST,
                           into=into.write)
        if answer is None:
            raise Refused('archive_too_large')
        if answer.status != 200:
            raise self._refusal(answer)
