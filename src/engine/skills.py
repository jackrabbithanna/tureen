"""Tureen's own calls on skills (step 13, WP-296), as the engine makes them in process: listing every skill found outside a
project, giving one whole, and switching one or letting its scripts run; removing one of Tureen's library (WP-306); and,
given a folder, listing and giving the skills of the project there (WP-304).

Each call looks through the places again (`skills.places`): the folders are the skills, and other programs change
them. What the person said of each is the store's (`skill_store`), and `skills.state` puts the two together. Listing and
reading are the Read class and write nothing; `skills/update` writes one row, and no file of a skill. It and
`skills/remove` are any writer's, a command's among them, and not a marked connection's: an agent's own command switches
no skill on and removes none. Each change is told to every listener of `listen_changes` as `notifications/skills/list_changed`.

**A skill is removed from the library alone** (`remove_skill`), to the trash or, where the caller says so, for good
(`skills.trash`): nothing of another program's folder, the system's, a further folder, a project or Tureen's own skills
ever is. The folder a caller gives only says which of the skills the library's walk finds is meant, and is never made a
path. Where the library's real folder is another place's, or one of the two lies in the other, nothing of it is removed;
a link in the library is unlinked and what it leads to stays. The skill is off before its folder goes and its row dropped
after, so that a folder of that name put back is off until it is switched on, whatever happened between. One lock
(`_skills_lock`) keeps an update and a removal apart, or the first could write a row for a folder the second took.

**A project's** (`_project`) are found as a run in that folder finds them (`skills.project`), in the granted folder that
holds it and nowhere else: a caller's `folder` only says which grant and where in it to begin, and a name is looked for
among what that walk found, never made a path. Where no grant holds the folder there is no project; where the grant's
switch is `no`, nothing is looked for. A project's skill has no row and no switch of its own, so `skills/update` refuses
one. Neither reading call asks the person anything or keeps that it looked.

A reason and a warning are given as codes with their facts; `skills.words` has the words."""
import os
import time
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..skills import check, files, offered, places, project, state
from ..skills.reading import DESCRIPTION_MOST, NoSkill, Note, read_with_text
from ..skills.words import place_words
from ..tools import paths
from . import own
from .errors import SkillNotFoundError, SkillRefusedError


def _plain(value: Any) -> Any:
    """A result with every text one JSON's text can carry: a file's name may hold bytes that are no UTF-8."""
    if isinstance(value, str):
        return value.encode('utf-8', 'replace').decode('utf-8')
    if isinstance(value, dict):
        return {_plain(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _note(note: Note) -> dict:
    return {'code': note.code, 'facts': note.facts}


def said_of(rows: Iterable[dict]) -> dict:
    """The store's rows by the key each skill's is found by (`places.Found.key`)."""
    return {(row['place'], row['path'], row['name']): row for row in rows}


def _place(place: places.Place) -> dict:
    """What names a place in a record: its code, and a further folder's path."""
    return {'place': place.code, **({'path': place.path} if place.code == places.FOLDER else {})}


def kept(found: state.State, said: Optional[dict]) -> dict:
    """What is kept of a skill Tureen installed, by its row in the store `said`: where it came from, how much the check
    found, whether its files are still those installed, null where there was no time to look, and what the last check for an
    update found; null for each of a skill put there by hand, and for a second folder of its name, whose row is the other's."""
    if said is None or found.hidden_by == found.found.place:
        said = {}
    before, now = said.get('installed_hash'), found.look.hash if found.look is not None else ''
    return {'source': said.get('source') or None,
            'findings': counted(said['findings']) if said.get('check_version') else None,
            'changedSinceInstall': before != now if before and now else None, 'update': said.get('update_state')}


def counted(findings: Iterable[dict]) -> dict:
    """How many of the check's findings are of each level."""
    levels = [finding['level'] for finding in findings]
    return {'warnings': levels.count(check.WARNING), 'notes': levels.count(check.NOTE)}


def row(found: state.State, said: Optional[dict] = None) -> dict:
    """A skill as a list shows it, its description cut at the standard's length; `said`, its row in the store."""
    skill = found.found.skill
    return {**_place(found.found.place), 'name': skill.name, 'description': skill.description[:DESCRIPTION_MOST],
            'folder': skill.folder, 'on': found.on, 'reserved': found.reserved,
            'hiddenBy': None if found.hidden_by is None else _place(found.hidden_by), 'changed': found.changed,
            'hasScripts': found.has_scripts, 'scriptsAllowed': found.scripts_allowed, 'version': skill.version,
            'license': skill.license, 'warnings': [_note(note) for note in skill.warnings], **kept(found, said)}


def _looked(found: places.Found, reach: project.Reach, hashed: bool, end: Optional[float] = None) -> tuple:
    """(what the files of a project's skill say, its folder's real path): its folder followed once and looked at through
    a descriptor only where it still ends in `reach`. None and no path where it does not, or cannot be looked at, or not
    in time."""
    try:
        top = paths.follow(paths.seen(found.skill.folder), strict=True)
        if not reach.holds(top):
            return None, ''
        fd = paths.open_checked(top, os.O_RDONLY | os.O_DIRECTORY)
        try:
            looked = files.look(f'/proc/self/fd/{fd}', None if hashed else files.SCRIPT_NAMES_MOST, end)
            hash, whole = files.digest(looked, end) if hashed else ('', False)
            return state.Look(files.has_scripts(looked, end), hash, looked.watched, whole, looked), top
        finally:
            os.close(fd)
    except (OSError, ValueError, files.Late):
        return None, ''


def _of_project(found: places.Found, on: bool, look: Optional[state.Look]) -> state.State:
    """A project's skill as a row has it: on where the folder's switch reads the project's; its scripts are files of the
    project, which run as its other commands do."""
    return state.State(found, on, False, None, False, None if look is None else look.scripts, True, look)


class SkillCalls(own.Part):
    """The engine's calls on skills (`Engine` is made of this)."""

    def _skills_found(self) -> places.Everything:
        return offered.everything(self.settings_store, self.skill_store)

    def _skills_not_on(self, names: Iterable[str]) -> dict:
        """What the answer of an import says of the skills its document names: `{skillsNotOn}`, those not on here
        (`skills.offered.not_on`), by one look at the places; `{}` where every one is on, or none is named. Nothing is
        switched on."""
        found = offered.not_on(names, self.settings_store, self.skill_store)
        return {'skillsNotOn': found} if found else {}

    def _skill_named(self, found: places.Everything, params: dict,
                     before: Optional[state.State] = None) -> Optional[state.State]:
        """The skill `params` name by place and name, None for none: no other skill's files are looked at, and not its
        own again where `before` is what this gave."""
        key = (params['place'], params.get('path', ''), params['name'])
        return state.named(found.skills, self.skill_store.rows(), key, before)

    def _project(self, folder: str) -> Any:
        """(the working folder and the grant that holds it, `agent.project_skills.Held`; what its project has, None where
        the grant's switch is `no`), looked for now; None where no granted folder holds `folder`."""
        from ..agent import project_skills
        held = project_skills.Project({'folder': folder}, self.folder_store,
                                      lambda: offered.outside(self.settings_store, self.skill_store)).held()
        if held is None or held.row is None:
            return None
        return held, None if held.row['skills'] == project_skills.NO else project.find(held.working, held.reach)

    def _project_listed(self, folder: str) -> Optional[dict]:
        """`skills/list`'s `project`. The files of its skills are looked at in `state.SECONDS_MOST` at most, all told: of
        one not reached then, whether it has scripts is not known."""
        made = self._project(folder)
        if made is None:
            return None
        held, found = made
        found = project.Project() if found is None else found
        end = time.monotonic() + state.SECONDS_MOST
        on = held.row['skills'] == 'yes'
        return {'state': held.row['skills'], 'grant': held.row['path'],
                'skills': [row(_of_project(each, on, _looked(each, held.reach, False, end)[0])) for each in found.skills],
                'hidden': list(found.hidden), 'reserved': list(found.reserved), 'above': found.above, 'cut': found.cut}

    def _project_skill(self, folder: str, name: str) -> Optional[dict]:
        """`skills/get` of the project's skill `name`; None for none."""
        made = self._project(folder)
        if made is None or made[1] is None:
            return None
        held, found = made
        each = next((each for each in found.skills if each.skill.name == name), None)
        if each is None:
            return None
        look, top = _looked(each, held.reach, True)
        if look is None:
            return None
        skill, text = read_with_text(each.skill.folder, top)
        return None if isinstance(skill, NoSkill) else \
            self._whole(_of_project(each, held.row['skills'] == 'yes', look), skill, text)

    def list_skills(self, params: Any = None) -> dict:
        """`skills/list`: every skill found outside a project, in the order a name is taken from; the folders that hold
        a skill's file and are none, each with its reason; and every place, with what it is and whether its walk was
        cut. With `folder`, `project` too: the skills of the project there, None where no granted folder holds it (see the
        module)."""
        params = own.params('skills/list', self._in(params or {}))
        found, rows = self._skills_found(), self.skill_store.rows()
        said = said_of(rows)
        made = {'skills': [row(each, said.get(each.found.key)) for each in state.states(found.skills, rows)],
                'unread': [{**_place(each.place), 'folder': each.folder.folder, 'reason': _note(each.folder.reason),
                            'warnings': [_note(note) for note in each.folder.warnings]} for each in found.unread],
                'places': [{'place': each.place.code, 'path': each.place.path, 'state': each.state, 'cut': each.cut}
                           for each in found.places],
                **({'project': self._project_listed(params['folder'])} if 'folder' in params else {})}
        return self._out(_plain(made))

    def get_skill(self, params: Any) -> Optional[dict]:
        """`skills/get`: one skill by its place and name (and a further folder's path), with its header's other fields,
        its files and `SKILL.md`'s text; null where there is none. One of place `project` is found by its name in the project
        of `folder` (see the module)."""
        params = own.params('skills/get', self._in(params))
        if params['place'] == places.PROJECT:
            made = self._project_skill(params['folder'], params['name'])
            return self._out(None if made is None else _plain({**made, 'installedAt': None}))
        found = self._skill_named(self._skills_found(), params)
        # Read after its files were hashed: a text newer than the hash is refused by `skills/update`, an older one
        # would be approved unseen.
        skill, text = (None, '') if found is None else read_with_text(found.found.skill.folder)
        if found is None or found.look is None or skill is None or isinstance(skill, NoSkill):
            return self._out(None)
        said = said_of(self.skill_store.rows()).get(found.found.key)
        made = self._whole(found, skill, text, said)
        return self._out(_plain({**made, 'installedAt': said['installed_at'] if said and made['source'] else None}))

    @staticmethod
    def _whole(found: state.State, skill: Any, text: str, said: Optional[dict] = None) -> dict:
        """A skill as `skills/get` gives it, its files looked at and its `SKILL.md` read; `said`, its row in the store,
        by which what the check found is given whole."""
        look, builtin = found.look, found.found.place.code == places.BUILTIN
        assert look is not None and look.files is not None  # a skill asked about by name keeps them
        looked, shown = look.files, row(found, said)
        checked = said is not None and shown['findings'] is not None
        return {**shown, 'findings': said['findings'] if checked and said else None,
                'checkVersion': said['check_version'] if checked and said else None,
                'description': skill.description, 'compatibility': skill.compatibility, 'metadata': skill.metadata,
                'unused': skill.unused, 'file': skill.file, 'size': skill.size,
                'longer': skill.longer, 'bodySize': len(skill.body.encode('utf-8', 'replace')),
                'text': text,
                'files': [{'name': file.name, 'size': file.size} for file in looked.files[:files.FILES_MOST]],
                'fileCount': len(looked.files), 'moreFiles': looked.more,
                'hash': look.hash, 'watched': builtin or look.watched, 'watchedWhole': builtin or look.whole}

    def update_skill(self, params: Any) -> dict:
        """`skills/update`: switch a skill on or off, let its scripts run or not, or both, for its files as they are
        now; `{skill}` as it then is. SkillNotFoundError where there is none; SkillRefusedError, in words, for a name
        kept for Tureen's own skills, for a built-in skill's scripts, for a project's skill, for files that are not those `hash` is of, and
        for scripts of a skill that has none or that cannot be watched."""
        params = own.params('skills/update', self._in(params))
        if params['place'] == places.PROJECT:
            raise SkillRefusedError(_('A project’s skills are switched together, by the switch of their folder: in '
                                      'Preferences, on the Folders page.'), {'reason': 'project'})
        with self._skills_lock:
            made = self._updated(params)
        self._changed(own.SKILLS_CHANGED, {})
        return self._out(made)

    def _updated(self, params: dict) -> dict:
        """`update_skill`'s work: the skill looked at, judged and its row written."""
        everything = self._skills_found()
        found = self._skill_named(everything, params)
        if found is None or found.look is None:
            raise SkillNotFoundError(_('There is no such skill.'), _plain(params))
        on, scripts, place, look = params.get('on'), params.get('scripts'), found.found.place, found.look
        if found.reserved and (on or scripts):
            raise SkillRefusedError(_('Names that begin with tureen- are kept for Tureen’s built-in skills, so this '
                                      'skill cannot be used.'), {'reason': 'reserved'})
        if scripts is not None and place.code == places.BUILTIN:
            raise SkillRefusedError(_('The scripts of a built-in skill may always run.'), {'reason': 'builtin'})
        if params.get('hash', look.hash) != look.hash:
            raise SkillRefusedError(_('This skill’s files have changed since you looked at it. Look at it again before '
                                      'you switch it.'), {'reason': 'changed'})
        if scripts and not look.scripts:
            raise SkillRefusedError(_('This skill has no scripts.'), {'reason': 'noScripts'})
        if scripts and not look.watched:
            raise SkillRefusedError(_('Tureen cannot watch every file of this skill for changes, so its scripts cannot '
                                      'be allowed.'), {'reason': 'notWatched'})
        code, path, name = found.found.key
        self.write(lambda: self.skill_store.say(code, name, path, on=on, scripts=scripts, files=look.hash,
                                                unsaid=places.on_unsaid(place)))
        now = self._skill_named(everything, params, found)
        assert now is not None  # what was found above, with the row just written
        return _plain({'skill': row(now, said_of(self.skill_store.rows()).get(now.found.key))})

    def remove_skill(self, params: Any) -> dict:
        """`skills/remove`: move a skill of the library to the trash, or delete it for good with `delete`, then drop its
        row; `{removed: true}`, and `link: true` where it was a link, which alone went. One whose folder has gone already
        has its row dropped. SkillNotFoundError where the library holds no skill of that name at that folder;
        SkillRefusedError, in words, for any other place, for a library kept in one, for a folder that is not directly in
        the library, and where the folder could not be moved or deleted."""
        params = own.params('skills/remove', self._in(params))
        if params['place'] != places.LIBRARY:
            raise SkillRefusedError(_('Tureen removes skills from its own library alone. This one is kept somewhere '
                                      'else.'), {'reason': 'place'})
        with self._skills_lock:
            link = self._removed(params['name'], params['folder'], params.get('delete', False))
        self._changed(own.SKILLS_CHANGED, {})
        return self._out({'removed': True, **({'link': True} if link else {})})

    def _removed(self, name: str, folder: str, for_good: bool) -> bool:
        """`remove_skill`'s work on the library, whether a link was what went. The skill is off before anything of it goes
        and its row dropped after, so that what stops between the two leaves it off; where nothing went, it is put back
        as it was."""
        from ..skills import trash
        library = self.skill_store.library
        shared = self._library_shared()
        if shared is not None:
            # Translators: {0} is a folder.
            raise SkillRefusedError(_('Tureen’s library is kept in {0}, which other programs use too, so Tureen removes '
                                      'nothing from it.').format(shared), {'reason': 'place'})
        found = places.find([places.Place(places.LIBRARY, library)])
        rows = self.skill_store.rows()
        said = next((row for row in rows if (row['place'], row['name']) == (places.LIBRARY, name)), None)
        named = [each for each in found.skills if _plain(each.skill.name) == name]
        meant = [each for each in named if _plain(each.skill.folder) == folder]
        if len(meant) != 1:
            if meant or said is None or not self._gone(found, folder, name):
                raise SkillNotFoundError(_('There is no such skill.'), {'place': places.LIBRARY, 'name': name})
            self.write(lambda: self.skill_store.forget(places.LIBRARY, name))
            return False
        if said is not None and len(named) > 1:
            # Two folders of a name have one row, which stays as it is where the other's is what it is of.
            whose = state.named(found.skills, rows, meant[0].key)
            said = said if whose is None or whose.found is meant[0] else None
        entry = trash.own_entry(library, meant[0].skill.folder)
        if entry is None:
            raise SkillRefusedError(_('This skill lies in a folder inside Tureen’s library, not in the library itself, so '
                                      'Tureen does not remove it.'), {'reason': 'inside'})
        was_on = said is not None and said['is_on']
        if was_on:
            self.write(lambda: self.skill_store.say(places.LIBRARY, name, on=False))
        try:
            link = self._take_away(library, entry, for_good)
        except trash.NotWhole as exc:
            if said is not None:
                self.write(lambda: self.skill_store.forget(places.LIBRARY, name))
            self._changed(own.SKILLS_CHANGED, {})
            # Translators: {0} is the system's words, {1} a folder.
            raise SkillRefusedError(_('This skill could not be deleted whole: {0}. What is left of it is in {1}.').format(
                exc, _plain(meant[0].skill.folder)), {'reason': 'notDeleted'}) from None
        except SkillRefusedError:
            if said is not None and was_on:
                kept = said
                self.write(lambda: self.skill_store.say(places.LIBRARY, name, on=True, files=kept['hash'],
                                                        at=kept['switched_at']))
                self._changed(own.SKILLS_CHANGED, {})  # a list read meanwhile has it off
            raise
        if said is not None:
            self.write(lambda: self.skill_store.forget(places.LIBRARY, name))
        return link

    def _library_shared(self, there: bool = True) -> Optional[str]:
        """The place, in words, that Tureen's library is kept in with another program or a further folder: their real
        folders are one, or one lies in the other. None where the library is Tureen's alone, a link to a folder of the
        person's own too. A folder that is not there is with none, or, where not `there`, is judged by where it would be."""
        store = self.skill_store
        try:
            library = paths.follow(store.library, strict=there)
        except OSError:
            return None  # none there: nothing to remove
        for place in offered.kept_in(self.settings_store, store):
            if place.code == places.LIBRARY or not os.path.isabs(place.path):
                continue
            try:
                real = paths.follow(place.path, strict=there)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError):
                real = place.path
            if paths.within(library, real) or paths.within(real, library):
                return _plain(place.path if place.code == places.BUILTIN else place_words(_place(place)))
        return None

    def _gone(self, found: places.Everything, folder: str, name: str) -> bool:
        """Whether a skill of the library is there no more: the library was looked through whole, no skill in it has the
        name, and nothing at all is at the folder, whatever the walk made of it."""
        looked, = found.places
        return (looked.state in (places.READ, places.MISSING) and not looked.cut
                and name not in [_plain(each.skill.name) for each in found.skills]
                and folder not in [_plain(each.folder.folder) for each in found.unread]
                and paths.within(folder, _plain(self.skill_store.library)) and not os.path.lexists(folder))

    @staticmethod
    def _take_away(library: str, entry: str, for_good: bool) -> bool:
        """Unlink an entry of the library that is a link, whatever was asked; else move it to the trash, or delete it
        `for_good`. Whether it was a link. SkillRefusedError where nothing went, `trash.NotWhole` where some may have."""
        from ..skills import trash
        try:
            if trash.unlink(library, entry):
                return True
            if for_good:
                trash.delete(library, entry)
            else:
                trash.to_trash(entry)
            return False
        except trash.NoTrash as exc:
            raise SkillRefusedError(_('This skill could not be moved to the trash: {0}').format(exc),
                                    {'reason': 'noTrash'}) from None
        except trash.TooMuch:
            raise SkillRefusedError(_('This skill’s folder holds too much for Tureen to delete. Delete it in your file '
                                      'manager.'), {'reason': 'tooMuch'}) from None
        except (trash.NotOwn, OSError) as exc:
            raise SkillRefusedError(_('This skill could not be deleted: {0}').format(
                getattr(exc, 'strerror', None) or _('Error occurred.')), {'reason': 'notDeleted'}) from None
