"""Tureen's own calls that bring skills into its library from an archive (step 13, WP-307), as the engine makes them in
process: `skills/unpack`, which unpacks one the client wrote as an artifact, checks each skill in it and holds them as a
preview; `skills/fetch`, which begins the job that brings them from a public repository on GitHub instead; `skills/preview`,
that preview again, or one of its skills whole; `skills/install`, which puts those chosen in the library; and
`skills/discard`.

**The archive is always a zip,** and an artifact: the engine opens no path a client names. A chosen folder is packed by the
client (`skills.packing`). The artifact is let go once it was read, unless something took it. `_import_skills` is all of it
below the call: it holds the preview first, and then asks for an open file of the daemon's own, wherever it came from.

**From GitHub** (`_fetch_skills`, WP-308) the job's work is that file: `skills.github` fetches the files of the skills
an address names, or the repository's archive, into one with no name in the scratch folder, so that it is gone with the
work. Its result is the preview's id alone, since any client reads a job; the preview is of the connection that began
it, and goes where the job does not complete. That connection's closing, and the preview's going, stop the fetch. What
GitHub last said is left of the hour is kept in memory (`_github_hour`), and said with a preview and a failure. Where no
skill is taken the job fails, with why of each. Of a skill that is the only one fetched, the commit that last changed its
folder is asked for too, one question, and kept with it, for a check of what is newer (`engine.skill_updates`); of several it
is asked as the first check is made, since a question each could use up the hour.

**An update** (`skills/fetch`'s `update`, WP-310) is such a fetch from where the library's skill came from, of its branch as it
is now. Its preview is an update's (`_Import.update`): it holds that skill alone, or none.

**Nothing of an archive is written anywhere but in the scratch folder** (`SCRATCH`, beside the database, so that an install
is a rename), until the person installs; and nothing of it is ever run. `skills.unpacking` has the limits, `skills.check`
what is looked at. The folder is this engine's alone, mode 0700: emptied as the engine starts, removed as it stops, a folder
of the system's for a database in memory.

**A preview is its connection's,** as `imports`' are: another is told there is none. It goes, and its folder with it, when it
is discarded, when its last skill is installed, when the unpacking fails, when its connection closes, when the engine stops
and `PREVIEW_SECONDS` after it was made (looked for every `SWEEP_SECONDS`). `MOST_PREVIEWS` are held in all,
`OWNER_MOST` of one connection. One that has closed is given none, however far its call had come (`_import_owners`).

**What is unpacked is bounded in all,** counted as the bytes come out: `UNPACKED_MOST` for one archive, what was unpacked of a
skill refused with it, and `HELD_MOST` for all that is held at once. The skill that would pass either is refused, and
every one after it; those before stand. With less than `ROOM_LEAST` free on the disk no archive is unpacked.

**An install** (`skills.installing`) is into Tureen's own library alone, and into none that is, holds or lies in another
program's folder (`skills.SkillCalls._library_shared`), under the lock the other changes of skills hold. Each skill stands
or falls alone. A name the library has is refused unless the caller says it is to be replaced. A skill's scripts may run only
where the caller says so of the files the preview was made of; the allowance of the skill replaced is never carried over.
What a stop left half done is settled as the engine starts."""
import contextlib
import dataclasses
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from gettext import gettext as _, ngettext
from typing import Any, BinaryIO, Callable, Iterator, Optional

from ..artifact_ids import ArtifactDamaged, ArtifactMissing
from ..hidden_text import hidden_character, visible_line
from ..skill_choice import usable_name
from ..skills import check, files, github, github_address, installing, places, skillsmp, state, trash, unpacking
from ..skills.making import NOT_AS_SHOWN, SESSION
from ..skills.reading import NoSkill, Skill, read_with_text
from ..skills.words import fault_words
from ..tools import paths
from . import own
from .errors import ArtifactNotFoundError, EngineError, SkillNotFoundError, SkillRefusedError
from .skills import _place, _plain, row, said_of

log = logging.getLogger(__name__)

MOST_PREVIEWS = 8
OWNER_MOST = 4
PREVIEW_SECONDS = 60 * 60
SWEEP_SECONDS = 10 * 60
# The most bytes unpacked of one archive, and held of all; and how much of the disk is to be free before one is unpacked.
UNPACKED_MOST = 64 * 1024 * 1024
HELD_MOST = 128 * 1024 * 1024
ROOM_LEAST = 256 * 1024 * 1024
# How long an archive may take to be unpacked and checked, within the call's own deadline (`client.TIMEOUTS`); and how long
# the files of the skills that would be replaced may take to be looked at, for all of one answer.
UNPACK_SECONDS = 60.0
COMPARE_SECONDS = 20.0
# The folder of what was unpacked, beside the database: the engine's own.
SCRATCH = 'skill-imports'
# The most file names a preview gives of each kind of change, and the most paths it says were left out.
NAMES_MOST = 50
LEFT_MOST = unpacking.LEFT_MOST
NAME_MOST = 255
# The most fetches from GitHub at work at once, and the most skills whose reasons a failed one says.
FETCHES_MOST = 2
REASONS_MOST = 10


@dataclass(frozen=True)
class _Unpacked:
    """A skill of a preview: its folder in the scratch folder, its path in the archive (`shown`, as it is said, and
    `called`, by which its name is read), what its files say, what was read of it and what the check found."""
    folder: str
    shown: str
    called: str
    look: state.Look
    skill: Skill
    checked: check.Checked
    size: int
    path: str  # its path in the repository, '' for its top and for a skill of no repository


@dataclass(eq=False)
class _Import:
    """A preview: the skills of one archive, unpacked and held for review."""
    owner: Any
    name: str
    source: dict
    folder: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    skills: dict = field(default_factory=dict)  # name -> _Unpacked
    refused: list = field(default_factory=list)
    left: list = field(default_factory=list)
    more_left: int = 0
    more: int = 0
    out: int = 0  # the bytes unpacked in all
    size: int = 0  # and those its folder holds
    at: float = field(default_factory=time.monotonic)
    busy: int = 0  # the calls at work on it, the last of which removes its folder where it has gone
    gone: bool = False
    # Of a repository's: the folder that was named, as the parts of its path there, which the zip's one top folder stands for.
    root: Optional[tuple] = None
    fetching: Any = None  # what stops the fetch while it is under way: a `Gio.Cancellable`
    update: Optional[tuple] = None  # of an update: the skill's name, and the `source` the one in the library has
    over: Optional[str] = None  # of one an agent wrote (`skill_making`): the hash of the files it may replace, '' for none
    path_commits: dict = field(default_factory=dict)  # a skill's path in the repository -> the commit that last changed it

    def source_of(self, each: _Unpacked) -> dict:
        """What is kept with a skill installed from it."""
        if self.root is None:
            return self.source
        changed = self.path_commits.get(each.path) if each.path else self.source['commit']
        return {**self.source, 'path': each.path, **({'pathCommit': changed} if changed is not None else {})}


class _Stop:
    """What stops an unpacking: its preview gone, or the caller's own `stop`."""

    def __init__(self, preview: _Import, stop: Any):
        self.preview, self.stop = preview, stop

    def is_cancelled(self) -> bool:
        return self.preview.gone or self.stop is not None and self.stop.is_cancelled()


def _said(note: Any) -> dict:
    """A note of what an archive holds as it is told: each name in its facts as a person can be shown it."""
    def shown(value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return [check.shown(str(each)) for each in value]
        return check.shown(value) if isinstance(value, str) else value
    return {'code': note.code, 'facts': _plain({key: shown(value) for key, value in note.facts.items()})}


def _refused(reason: str, words: str, **more) -> SkillRefusedError:
    return SkillRefusedError(words, {'reason': reason, **_plain(more)})


class SkillImportCalls(own.Part):
    """The engine's calls that import skills (`Engine` is made of this). Its state: the previews held."""

    _downloads_folder: Any
    _forget_artifact: Any
    _library_shared: Any
    _skill_named: Any
    start_job: Any
    _skills_found: Any
    _whole: Any
    _from_there: Any
    _is_the_same: Any
    _made_there: Any
    _update_failed: Any
    _updates: Any

    def _init_skill_imports(self) -> None:
        self._skill_imports: dict = {}  # id -> _Import
        self._skill_imports_guard = threading.Lock()
        self._skill_imports_sweeping = False
        self._skill_imports_size = 0  # the bytes on the disk of all that is held
        self._import_owners: dict = {}  # id -> each connection that is open and may hold a preview
        self._scratch: Optional[str] = None  # made when first needed
        self._github_hour: Optional[dict] = None  # what GitHub last said is left: `remaining`, and `reset`, when it ends
        beside = self._downloads_folder()
        self._scratch_root = None if beside is None else os.path.join(os.path.dirname(beside), SCRATCH)
        if self._scratch_root is not None:
            shutil.rmtree(self._scratch_root, ignore_errors=True)  # what a crash left of this engine's
        library = getattr(self.skill_store, 'library', None)
        if library is not None:
            installing.settle(library)

    # Previews.

    def _import_owner(self, owner: Any) -> None:
        """A connection is open, and may hold previews until `_sweep_imports(owner=...)` says it is not."""
        with self._skill_imports_guard:
            self._import_owners[id(owner)] = owner

    def _import_room(self, held: _Import, size: int) -> None:
        """Count bytes that are about to be written for a preview; `unpacking.Refused` past a bound."""
        with self._skill_imports_guard:
            if held.out + size > UNPACKED_MOST:
                raise unpacking.Refused('unpacks_too_large')
            if self._skill_imports_size + size > HELD_MOST:
                raise unpacking.Refused('held_too_large')
            held.out += size
            held.size += size
            self._skill_imports_size += size

    def _import_freed(self, held: _Import, size: int) -> None:
        with self._skill_imports_guard:
            held.size -= size
            self._skill_imports_size -= size

    def _import_removed(self, held: _Import) -> None:
        """Remove the folder of a preview that has gone and that nothing works on."""
        shutil.rmtree(held.folder, ignore_errors=True)
        self._import_freed(held, held.size)

    def _import_scratch(self) -> str:
        """The scratch folder's real path, made where it is not there yet: this engine's alone, and no link."""
        if self._scratch_root is None:
            return paths.follow(tempfile.mkdtemp(prefix='tureen-skills-'), strict=True)
        with contextlib.suppress(FileExistsError):
            os.makedirs(self._scratch_root, mode=0o700)
        fd = os.open(self._scratch_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        return paths.follow(self._scratch_root, strict=True)

    def _hold_import(self, owner: Any, name: str, source: dict) -> _Import:
        self._sweep_imports()
        with self._skill_imports_guard:
            if owner is not None and self._import_owners.get(id(owner)) is not owner:
                raise _refused('stopped', _('The unpacking of this archive was stopped.'))
            if self._stopped or len(self._skill_imports) >= MOST_PREVIEWS or \
                    sum(held.owner is owner for held in self._skill_imports.values()) >= OWNER_MOST:
                raise _refused('tooMany', _('Too many archives of skills are waiting for review. Install or close some, then '
                                            'try again.'))
            if self._scratch is None:
                self._scratch = self._import_scratch()
            made = _Import(owner, name, source, '', busy=1)  # the unpacking that is to come
            made.folder = os.path.join(self._scratch, made.id)
            os.mkdir(made.folder, 0o700)
            self._skill_imports[made.id] = made
            due, self._skill_imports_sweeping = not self._skill_imports_sweeping, True
        if due:
            self.later(SWEEP_SECONDS, self._sweep_imports_due)
        return made

    def _sweep_imports_due(self) -> None:
        self._sweep_imports()
        with self._skill_imports_guard:
            due = self._skill_imports_sweeping = bool(self._skill_imports)
        if due:
            self.later(SWEEP_SECONDS, self._sweep_imports_due)

    @contextlib.contextmanager
    def _import_held(self, import_id: str, owner: Any) -> Iterator[_Import]:
        """The preview of that id `owner` holds, whose folder stays while the caller works on it."""
        with self._skill_imports_guard:
            held = self._skill_imports.get(import_id)
            if held is None or held.owner is not owner or time.monotonic() - held.at > PREVIEW_SECONDS:
                raise SkillNotFoundError(_('These skills are no longer held for review. Choose the archive again.'),
                                         {'id': import_id})
            held.busy += 1
        try:
            yield held
        finally:
            self._import_left(held)

    def _import_left(self, held: _Import) -> None:
        with self._skill_imports_guard:
            held.busy -= 1
            last = held.gone and not held.busy
        if last:
            self._import_removed(held)

    def _drop_imports(self, which: Any) -> int:
        """Let go of the previews `which(preview)` says, each one's folder with it, or as the call at work on it ends."""
        with self._skill_imports_guard:
            dropped = [held for held in self._skill_imports.values() if which(held)]
            for held in dropped:
                held.gone = True
                del self._skill_imports[held.id]
            idle = [held for held in dropped if not held.busy]
            fetching = [held.fetching for held in dropped if held.fetching is not None]
        for cancel in fetching:
            cancel.cancel()
        for held in idle:
            self._import_removed(held)
        return len(dropped)

    def _sweep_imports(self, every: bool = False, owner: Any = None) -> None:
        """Let go of the previews `owner` holds, which has closed and is given no other (every one with `every`), and of those
        held `PREVIEW_SECONDS`."""
        with self._skill_imports_guard:
            self._import_owners.pop(id(owner), None)
        now = time.monotonic()
        self._drop_imports(lambda held: every or owner is not None and held.owner is owner or now - held.at > PREVIEW_SECONDS)

    def _remove_scratch(self) -> None:
        """Remove the scratch folder, once the engine has stopped."""
        with self._skill_imports_guard:
            folder, self._scratch = self._scratch, None
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    # Unpacking.

    def unpack_skills(self, params: Any) -> dict:
        """`skills/unpack`: the skills of an archive written as an artifact, unpacked, checked and held for review; the
        preview (`_import_skills`). ArtifactNotFoundError for no such artifact; SkillRefusedError, in words, for an archive
        that is not taken."""
        return self._unpack_skills(params, None)

    def _unpack_skills(self, params: Any, owner: Any) -> dict:
        params = own.params('skills/unpack', self._in(params))
        artifact = params['artifact']
        end = time.monotonic() + UNPACK_SECONDS
        try:
            known = self.artifact_store.get(artifact) is not None
        except ValueError:  # no id at all
            known = False
        if not known:
            raise ArtifactNotFoundError('There is no such artifact', {'artifactId': artifact})
        try:
            name = os.path.basename(params['name'].rstrip('/'))[:NAME_MOST]
            made = self._import_skills(lambda _held: self._archive_opened(artifact), name,
                                       {'kind': params.get('kind', 'zip'), 'name': name}, owner, end)
        finally:
            self._forget_artifact(artifact)
        return self._out(made)

    def _archive_opened(self, artifact: str) -> BinaryIO:
        try:
            return self.artifact_store.opened(artifact)
        except (KeyError, ArtifactMissing, ArtifactDamaged, OSError):
            raise _refused('notUnpacked', _('This archive cannot be read. Choose it again.')) from None

    def fetch_skills(self, params: Any) -> dict:
        """`skills/fetch`: begin the job that fetches the skills an address on GitHub names and holds them for review; its id.
        The job's result is the preview's (`skills/preview`). `via`, that SkillsMP listed it, is kept with each
        skill installed. With `update`, a skill of the library's name in place of an address, from where that one came from.
        SkillRefusedError, in words, for an address that is not taken and a skill that cannot be updated."""
        return self._fetch_skills(params, None)

    def _fetch_skills(self, params: Any, owner: Any) -> dict:
        params = own.params('skills/fetch', self._in(params))
        source: dict = {'kind': 'github'}
        update = None
        if 'update' in params:
            before = self._from_there(params['update'])
            update, address = (params['update'], before), github_address.kept(before)
            source.update({'via': before['via']} if 'via' in before else {})
        else:
            try:
                address = github_address.parse(params['address'])
            except unpacking.Refused as refused:
                raise self._not_taken(refused.note) from None
        if 'via' in params:
            page = skillsmp.page_of(params['via'].get('page'))
            source['via'] = {'kind': params['via']['kind'], **({'page': page} if page is not None else {})}
        begun: dict = {}  # the job, and the preview it made

        def work(job: Any) -> dict:
            begun['job'] = job
            try:
                made = self._import_skills(lambda held: self._repository_opened(held, address, job), address.repo,
                                           source, owner, None, job.cancel, update=update)
                if not made['skills']:
                    raise self._none_taken(made['refused'])
            except SkillRefusedError as exc:
                self._update_failed(update, exc.data or {})
                raise SkillRefusedError(str(exc), {**(exc.data or {}), **self._hour_said()}) from None
            begun['id'] = made['id']
            return {'id': made['id']}

        def ended() -> None:
            if 'id' in begun and begun['job'].state != 'completed':  # cancelled as it completed
                self._drop_imports(lambda held: held.id == begun['id'])
        # No name of the repository's: any client reads a job.
        return self._out({'jobId': self.start_job('skillFetch', _('Skill from GitHub'), work, limit=FETCHES_MOST,
                                                  ended=ended)})

    def _hour_said(self) -> dict:
        """What is left of GitHub's hour, as a member of what is told; nothing where it is not known or the hour is over."""
        hour = self._github_hour
        return {'github': hour} if hour is not None and hour['reset'] > time.time() else {}

    def _repository_opened(self, held: _Import, address: github_address.Address, job: Any) -> BinaryIO:
        """An open zip of the files of the skills an address names; the preview's `source` and what of them is not taken are
        said in it."""
        def told(hour: dict) -> None:
            self._github_hour = hour
        with self._skill_imports_guard:
            if held.gone:
                raise unpacking.Stopped()
            held.fetching = job.cancel
        file: Any = None
        try:
            job.progress(status=_('Asking GitHub…'))
            with github.Client(job.cancel, told) as client:
                place = self._branch_place(client, held, address)
                held.name, held.root = place.repo, place.path
                held.source.update(owner=place.owner, repo=place.repo, ref=place.ref, refKind=place.kind, commit=place.commit,
                                   at=time.time())
                found = client.look(place, UNPACKED_MOST)
                if found is not None:
                    held.refused += [{'folder': check.shown(path), 'reason': _said(note)} for path, note in found.refused]
                    held.more, held.more_left = found.more, max(0, len(found.left) - LEFT_MOST)
                    held.left = [check.shown(path) for path in found.left[:LEFT_MOST]]
                    if not found.files:
                        raise self._none_taken(held.refused)
                    if len(found.taken) == 1 and found.taken[0]:
                        held.path_commits = self._last_changed(client, place, found.taken[0])
                file = tempfile.TemporaryFile(dir=os.path.dirname(held.folder))
                if found is None:
                    job.progress(status=_('Fetching the whole repository…'))
                    client.archive(place, file)
                else:
                    def fetched(done: int, every: int) -> None:
                        job.progress(done, every, ngettext('Fetching {0} of {1} file…', 'Fetching {0} of {1} files…',
                                                           every).format(done, every))
                    fetched(0, len(found.files))
                    client.files(place, found.files, file, fetched)
            job.progress(status=_('Checking…'))
            return file
        except BaseException:
            if file is not None:
                file.close()
            raise
        finally:
            with self._skill_imports_guard:
                held.fetching = None

    @staticmethod
    def _branch_place(client: github.Client, held: _Import, address: github_address.Address) -> github.Place:
        """What the address names; of an update, on the branch the skill there came from and on no other."""
        if held.update is None:
            return client.place(address)
        ref = held.update[1]['ref']
        gone = unpacking.Refused('github_ref', repository=f'{address.owner}/{address.repo}', ref=ref)
        try:
            place = client.place(address)
        except unpacking.Refused as refused:
            raise (gone if refused.note.code == 'github_rest' else refused) from None
        if place.ref != ref:
            raise gone
        return place

    @staticmethod
    def _last_changed(client: github.Client, place: github.Place, path: str) -> dict:
        """The commit that last changed a skill's folder, by its path; nothing where GitHub does not say, as with its hour
        used up: the skill is brought in all the same, and the first check for an update asks."""
        try:
            commit = client.newest(place.owner, place.repo, place.commit, path)
        except unpacking.Refused:
            return {}
        return {} if commit is None else {path: commit}

    @staticmethod
    def _none_taken(refused: list) -> SkillRefusedError:
        """Why an import from GitHub has no skill to review: the one refused's own reason, or that of each."""
        if len(refused) == 1:
            reason = refused[0]['reason']
            return _refused('archive', fault_words(reason['code'], reason['facts']), **reason, refused=refused)
        named = [_('{0}: {1}').format(each['folder'] or '/', fault_words(each['reason']['code'], each['reason']['facts']))
                 for each in refused[:REASONS_MOST]]
        more = len(refused) - len(named)
        return _refused('archive', '\n'.join([_('None of the skills found can be taken.'), *named,
                                              *([_('and {0} more').format(more)] if more else [])]),
                        code='none_taken', facts={}, refused=refused)

    @staticmethod
    def _not_taken(note: Any) -> SkillRefusedError:
        said = _said(note)
        return _refused('archive', fault_words(said['code'], said['facts']), **said)

    def _import_skills(self, opened: Callable[[_Import], BinaryIO], name: str, source: dict, owner: Any, end: Optional[float],
                       stop: Any = None, update: Optional[tuple] = None) -> dict:
        """The preview of the archive in the file `opened` gives, which is asked once the preview is held, is given it, and may
        say in it what it finds; closed here. `name` is the archive's own, for words and for a skill at its top, `source`
        what is kept with each skill installed from it. No later than `end`, a time of `time.monotonic()`, or
        `UNPACK_SECONDS` after the file is there with None, and until `stop`, asked `is_cancelled()`
        between files, says so; SkillRefusedError then, and for an archive not taken, with nothing left. `update`: it is one
        (`_Import.update`), whose skill has to be in it."""
        try:
            held = self._hold_import(owner, name, source)
            held.update = update
        except OSError as exc:
            raise _refused('notUnpacked', _('This archive could not be unpacked: {0}.').format(exc.strerror)) from None
        try:
            if self._no_room(held.folder):
                raise _refused('noRoom', _('There is too little room on the disk to unpack this archive.'))
            full: Any = None
            with opened(held) as file:
                clock = unpacking.Clock(time.monotonic() + UNPACK_SECONDS if end is None else end, _Stop(held, stop))
                with unpacking.opened(file, clock, lambda size: self._import_room(held, size)) as archive:
                    for index, found in enumerate(archive.skills):
                        full = self._unpack_one(held, archive, found, os.path.join(held.folder, str(index)), clock, full)
                    held.more += archive.more
            clock.check()
            self._is_the_same(held)
            made = self._import_record(held)
            if held.gone:
                raise unpacking.Stopped()
            if not held.skills:  # nothing to look at or install
                self._drop_imports(lambda each: each is held)
            return made
        except BaseException as exc:
            self._drop_imports(lambda each: each is held)
            if isinstance(exc, unpacking.Refused):
                raise self._not_taken(exc.note) from None
            if isinstance(exc, unpacking.Late):
                raise _refused('late', _('This archive took longer than a minute to unpack and look at.')) from None
            if isinstance(exc, unpacking.Stopped):
                raise _refused('stopped', _('The unpacking of this archive was stopped.')) from None
            if isinstance(exc, OSError):
                raise _refused('notUnpacked', _('This archive could not be unpacked: {0}.').format(exc.strerror)) from None
            raise
        finally:
            self._import_left(held)

    @staticmethod
    def _no_room(folder: str) -> bool:
        """Whether the disk has too little room, where it says how much it has."""
        try:
            found = os.statvfs(folder)
        except OSError:
            return False
        return found.f_bavail * found.f_frsize < ROOM_LEAST

    @staticmethod
    def _path(held: _Import, archive: unpacking.Archive, parts: tuple) -> str:
        """A path in the archive as it is said: its own, or in the repository the archive was made of."""
        return '/'.join(parts if held.root is None else (*held.root, *parts[len(archive.base):]))

    @staticmethod
    def _called(found: unpacking.Found, held: _Import, path: str) -> str:
        """The path a skill's folder is read as, by which it is named where its header does not: its own in the archive;
        for one at the top, the archive's name without its ending, where a skill may have it, or else the top folder's. One of
        a repository goes by its path there, or by the repository's name, and never by the archive's folder."""
        if held.root is not None:
            return '/' + (path or held.name)
        if not found.top:
            return '/' + path
        stem = held.name
        if held.source['kind'] == 'zip' and stem.lower().endswith(('.zip', '.skill')):
            stem = stem[:stem.rindex('.')]
        name = next((name for name in (stem, *found.parts[-1:]) if usable_name(name)), stem)
        # What no name may hold is shown by its code: it is no fault of a skill whose header names it.
        return '/' + _plain(''.join(f'U+{ord(character):04X}' if hidden_character(character) else character
                                    for character in name))

    def _unpack_one(self, held: _Import, archive: unpacking.Archive, found: unpacking.Found, into: str,
                    clock: unpacking.Clock, full: Any) -> Any:
        """Unpack and check one skill into the preview, among its `refused` where it is not taken. `full` is the note of the
        bound of all that one before it passed, None for none; what it is for the next is given."""
        before, path = held.size, self._path(held, archive, found.parts)
        top = found.top if held.root is None else not path

        def refuse(note: Any) -> None:
            held.refused.append({'folder': check.shown(path), 'reason': _said(note)})
            shutil.rmtree(into, ignore_errors=True)
            self._import_freed(held, held.size - before)
        if full is not None:
            refuse(full)
            return full
        try:
            left, more = archive.unpack(found, into)
        except unpacking.Refused as refused:
            refuse(refused.note)
            return refused.note if refused.note.code in ('unpacks_too_large', 'held_too_large') else None
        held.more_left += more + max(0, len(held.left) + len(left) - LEFT_MOST)
        held.left += [check.shown(self._path(held, archive, tuple(each.split('/'))))
                      for each in left[:LEFT_MOST - len(held.left)]]
        called = self._called(found, held, path)
        skill, _text = read_with_text(called, into)
        if isinstance(skill, NoSkill):
            return refuse(skill.reason)
        if places.reserved(places.Found(places.Place(places.LIBRARY, ''), skill)):
            return refuse(unpacking.Refused('name_reserved', name=skill.name).note)
        if skill.name in held.skills:
            return refuse(unpacking.Refused('name_twice', name=skill.name).note)
        looked = files.look(into)
        hash, whole = files.digest(looked)
        checked = check.check(into, [skill.name, os.path.basename(called)], skill.unused, clock.end)
        look = state.Look(files.has_scripts(looked), hash, looked.watched, whole, looked)
        held.skills[skill.name] = _Unpacked(into, check.shown(path), called, look, self._read(skill, top), checked,
                                            held.size - before, '' if held.root is None else path)
        return None

    @staticmethod
    def _read(skill: Skill, top: bool) -> Skill:
        """What is kept of a skill read: not its text; and for one at the archive's top, which has no folder of its own, not
        that its name is another than the archive's."""
        return dataclasses.replace(skill, body='', warnings=tuple(
            note for note in skill.warnings if not (top and note.code == 'name_not_folder')))

    # What a preview says.

    def _import_record(self, held: _Import) -> dict:
        found, rows, end = self._skills_found(), self.skill_store.rows(), time.monotonic() + COMPARE_SECONDS
        states = state.settled(found.skills, rows, end)[0]
        made = [self._import_row(each, held.source_of(each), found, rows, states, end) for each in held.skills.values()]
        return _plain({'id': held.id, 'name': held.name, 'skills': made, 'refused': held.refused,
                       'more': held.more, 'left': held.left, 'moreLeft': held.more_left,
                       **({} if held.root is None else self._hour_said()), **({'update': True} if held.update else {})})

    def _stands(self, each: _Unpacked, replaces: Optional[dict]) -> state.State:
        """A skill of a preview as it will be once it is installed: on, unless the one it `replaces` is off."""
        skill = dataclasses.replace(each.skill, folder=each.shown)
        return state.State(places.Found(places.Place(places.LIBRARY, self.skill_store.library), skill),
                           replaces is None or replaces['on'], False, None, False, each.look.scripts, False, each.look)

    def _import_row(self, each: _Unpacked, source: dict, found: places.Everything, rows: list, states: tuple,
                    end: float) -> dict:
        """A skill of a preview, as a row of `skills/list` has it, with what the check found by its level, how much of it
        there is, what it `replaces` in the library, looked at until `end`, and the places whose skill of its name it `hides`,
        by the `states` of all."""
        name, replaces = each.skill.name, self._replaces(each, found, rows, end)
        hides = [_place(other.found.place) for other in states
                 if other.on and other.found.skill.name == name and other.found.place.code != places.LIBRARY]
        looked = each.look.files
        assert looked is not None
        return {**row(self._stands(each, replaces)), 'source': source,
                'findings': {'warnings': each.checked.warnings, 'notes': each.checked.notes},
                'fileCount': len(looked.files), 'size': sum(file.size for file in looked.files),
                'replaces': replaces, 'hides': [place for number, place in enumerate(hides) if place not in hides[:number]]}

    def _replaces(self, each: _Unpacked, found: places.Everything, rows: list, end: float) -> Optional[dict]:
        """What installing a skill would change of the library's skill of its name, and whether that one is on, as its row has
        it: with no row it is off. None where there is none."""
        same = [other for other in found.skills if other.key == (places.LIBRARY, '', each.skill.name)]
        if not same:
            return None
        assert each.look.files is not None
        said = said_of(rows).get(same[0].key)
        on = said is not None and said['is_on']
        changes = None
        try:
            stands = state.named(found.skills, rows, same[0].key, end=end)
            if stands is not None and stands.look is not None and stands.look.files is not None:
                looked, changes = stands.look.files, installing.difference(stands.look.files, each.look.files, end)
        except files.Late:
            pass
        if changes is None or stands is None:
            return {'folder': same[0].skill.folder, 'on': on, 'compared': False, 'changedSinceInstall': None, 'added': [],
                    'removed': [], 'changed': [], 'more': 0}
        return {'folder': stands.found.skill.folder, 'on': on, 'compared': not looked.more,
                'changedSinceInstall': row(stands, said)['changedSinceInstall'],
                **{kind: [check.shown(name) for name in names[:NAMES_MOST]] for kind, names in changes._asdict().items()},
                'more': sum(max(0, len(names) - NAMES_MOST) for names in changes)}

    def preview_skill(self, params: Any) -> dict:
        """`skills/preview`: a preview as `skills/unpack` gives one, or one skill of it by its name, whole, as `skills/get`
        does, with everything the check found, the outside addresses it names and what it replaces. SkillNotFoundError where the
        preview or the skill in it is gone."""
        return self._preview_skill(params, None)

    def _preview_skill(self, params: Any, owner: Any) -> dict:
        params = own.params('skills/preview', self._in(params))
        with self._import_held(params['id'], owner) as held:
            if 'name' not in params:
                return self._out(self._import_record(held))
            each = held.skills.get(params['name'])
            skill, text = (None, '') if each is None else read_with_text(each.called, each.folder)
            if each is None or not isinstance(skill, Skill):
                raise self._not_held(params['name'])
            found, rows = self._skills_found(), self.skill_store.rows()
            end = time.monotonic() + COMPARE_SECONDS
            shown = self._import_row(each, held.source_of(each), found, rows, state.settled(found.skills, rows, end)[0], end)
            findings = [finding.record() for finding in each.checked.findings]
            return self._out(_plain({
                **self._whole(self._stands(each, shown['replaces']), skill, text), **shown, 'description': skill.description,
                'findings': findings, 'moreFindings': each.checked.more, 'checkVersion': check.CHECK_VERSION,
                'addresses': next((finding['facts']['addresses'] for finding in findings if finding['code'] == 'addresses'),
                                  []),
                **self._updates(held, text, shown['replaces'], found, rows)}))

    @staticmethod
    def _not_held(name: str) -> SkillNotFoundError:
        return SkillNotFoundError(_('The archive has no such skill to install, or it was installed already.'), {'name': name})

    def discard_skills(self, params: Any) -> dict:
        """`skills/discard`: let a preview go; whether there was one."""
        return self._discard_skills(params, None)

    def _discard_skills(self, params: Any, owner: Any) -> dict:
        params = own.params('skills/discard', self._in(params))
        return self._out({'discarded': bool(self._drop_imports(
            lambda held: held.id == params['id'] and held.owner is owner))})

    # Installing.

    def install_skills(self, params: Any) -> dict:
        """`skills/install`: put skills of a preview in the library, each on, or as the switch of the one it replaces was;
        `installed`, each as `skills/list` then has it, and `failed`, each with why. SkillNotFoundError where the preview is
        gone; SkillRefusedError where the library is kept in another program's folder."""
        return self._install_skills(params, None)

    def _install_skills(self, params: Any, owner: Any) -> dict:
        params = own.params('skills/install', self._in(params))
        installed: dict = {}
        failed: list = []
        try:
            made, left = self._installed_of(params, owner, installed, failed)
        finally:
            if installed:
                self._changed(own.SKILLS_CHANGED, {})
        return self._out(_plain({'installed': made, 'failed': failed, 'held': left}))

    def _installed_of(self, params: dict, owner: Any, installed: dict, failed: list) -> tuple:
        """`install_skills`' work, what is said of each skill put in `installed` and `failed` as it is known; (the installed
        as they then are, whether the preview has skills left)."""
        with self._import_held(params['id'], owner) as held:
            with self._skills_lock:
                library = self._library_made(held.folder)
                found, rows = self._skills_found(), self.skill_store.rows()
                for wanted in params['skills']:
                    try:
                        installed[wanted['name']] = self._install_one(held, wanted, library, found, rows)
                    except EngineError as exc:
                        failed.append({'name': wanted['name'], 'reason': (exc.data or {}).get('reason', 'notHeld'),
                                       'message': str(exc)})
                now, rows = self._skills_found(), self.skill_store.rows()
                said = said_of(rows)
                made = []
                for name, what in installed.items():
                    key = (places.LIBRARY, '', name)
                    stands = state.named(now.skills, rows, key)
                    made += [] if stands is None else [{'skill': row(stands, said.get(key)), **what}]
            if not held.skills:
                self._drop_imports(lambda each: each is held)
            return made, bool(held.skills)

    def _library_made(self, scratch: str) -> str:
        """The library's real folder, made where there is none; SkillRefusedError, with nothing made, for one that is not
        installed into (`_library_checked`), and where it cannot be made."""
        library = self.skill_store.library
        nearest = self._library_checked(scratch)
        try:
            if nearest != library:
                os.makedirs(library, mode=0o700)
            return paths.follow(library, strict=True)
        except OSError as exc:
            raise self._not_opened(exc) from None

    @staticmethod
    def _not_opened(exc: OSError) -> SkillRefusedError:
        return _refused('notInstalled', _('Tureen’s library of skills could not be opened: {0}.').format(exc.strerror))

    def _library_checked(self, scratch: Optional[str] = None) -> str:
        """The library's folder, or the nearest above it that is there, with nothing made; SkillRefusedError where it is or would
        be another program's too, or, with `scratch`, is on another file system than that."""
        library = self.skill_store.library
        shared = self._library_shared(there=False)
        if shared is not None:
            # Translators: {0} is a folder.
            raise _refused('place', _('Tureen’s library is kept in {0}, which other programs use too, so Tureen installs '
                                      'nothing in it.').format(shared))
        try:
            nearest = library
            while not os.path.lexists(nearest):
                nearest = os.path.dirname(nearest)
            if scratch is not None and self._disk(nearest) != self._disk(scratch):
                raise _refused('place', _('Tureen’s library is on another disk than Tureen’s own data, so Tureen cannot '
                                          'install into it.'))
            return nearest
        except OSError as exc:
            raise self._not_opened(exc) from None

    @staticmethod
    def _disk(folder: str) -> int:
        """The file system a folder is on, its links followed."""
        return os.stat(paths.follow(folder, strict=True)).st_dev

    @staticmethod
    def _entry_replaced(library: str, name: str, found: places.Everything) -> str:
        """The library's one folder of a skill of that name, as an entry of its own; SkillRefusedError for one that is not
        replaced."""
        same = [other for other in found.skills if other.key == (places.LIBRARY, '', name)]
        if len(same) > 1:
            raise _refused('several', _('Tureen’s library has several folders of a skill named {0}. Remove all but one '
                                        'first.').format(name))
        old = trash.own_entry(library, same[0].skill.folder)
        if old is None:
            raise _refused('inside', _('The skill named {0} lies in a folder inside Tureen’s library, not in the library '
                                       'itself, so Tureen does not replace it.').format(name))
        return old

    def _install_one(self, held: _Import, wanted: dict, library: str, found: places.Everything, rows: list) -> dict:
        """Install one skill of a preview; what is said of it beside its row."""
        name, scripts = wanted['name'], wanted.get('scripts', False)
        each = held.skills.get(name)
        if each is None:
            raise self._not_held(name)
        same = [other for other in found.skills if other.key == (places.LIBRARY, '', name)]
        if held.source['kind'] == SESSION:
            there = self._made_there(name, found, rows)
            if held.over != (there['hash'] if there is not None else ''):
                raise _refused('changed', NOT_AS_SHOWN)
        old = None
        if same:
            if not wanted.get('replace', False):
                raise _refused('exists', _('Tureen’s library already has a skill named {0}.').format(name))
            old = self._entry_replaced(library, name, found)
        if files.digest(files.look(each.folder)).hash != each.look.hash:
            raise _refused('changed', _('The unpacked files are not those that were looked at. Choose the archive again.'))
        if scripts and not each.look.scripts:
            raise _refused('noScripts', _('This skill has no scripts.'))
        findings = _plain([finding.record() for finding in each.checked.findings])
        try:
            aside = installing.put(library, each.folder, name, old, lambda: self.write(lambda: self.skill_store.installed(
                name, files=each.look.hash, scripts=scripts, source=_plain(held.source_of(each)), findings=findings,
                check_version=check.CHECK_VERSION, replaced=old is not None)))
        except installing.Taken:
            raise _refused('taken', _('Tureen’s library has something else named {0}.').format(name)) from None
        except (OSError, sqlite3.Error, EngineError) as exc:
            log.warning('A skill could not be installed', exc_info=True)
            raise _refused('notInstalled', _('This skill could not be put in Tureen’s library: {0}').format(
                getattr(exc, 'strerror', None) or _('Error occurred.'))) from None
        del held.skills[name]
        self._import_freed(held, each.size)
        if aside is None:
            return {'replaced': False, 'old': None}
        what, at = installing.let_go(library, aside, name)
        return {'replaced': True, 'old': what, **({} if at is None else {'message': _(
            # Translators: {0} is a folder.
            'The skill that was replaced could not be moved to the trash or deleted. It is still in {0}, and no agent uses '
            'it.').format(visible_line(at))})}
