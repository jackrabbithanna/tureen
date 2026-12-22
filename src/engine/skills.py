"""Tureen's own calls on skills outside a project (step 13, WP-296), as the engine makes them in process: listing every
skill found, giving one whole, and switching one or letting its scripts run.

Each call looks through the places again (`skills.places`): the folders are the skills, and other programs change
them. What the person said of each is the store's (`skill_store`), and `skills.state` puts the two together. Listing and
reading are the Read class and write nothing; `skills/update` writes one row, and no file of a skill. It is any
writer's, a command's among them, and not a marked connection's: an agent's own command switches no skill on. Each
change is told to every listener of `listen_changes` as `notifications/skills/list_changed`.

A reason and a warning are given as codes with their facts; `skills.words` has the words."""
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..skills import files, offered, places, state
from ..skills.reading import DESCRIPTION_MOST, NoSkill, Note, read_with_text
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


def _place(place: places.Place) -> dict:
    """What names a place in a record: its code, and a further folder's path."""
    return {'place': place.code, **({'path': place.path} if place.code == places.FOLDER else {})}


def row(found: state.State) -> dict:
    """A skill as a list shows it, its description cut at the standard's length."""
    skill = found.found.skill
    return {**_place(found.found.place), 'name': skill.name, 'description': skill.description[:DESCRIPTION_MOST],
            'folder': skill.folder, 'on': found.on, 'reserved': found.reserved,
            'hiddenBy': None if found.hidden_by is None else _place(found.hidden_by), 'changed': found.changed,
            'hasScripts': found.has_scripts, 'scriptsAllowed': found.scripts_allowed, 'version': skill.version,
            'license': skill.license, 'warnings': [_note(note) for note in skill.warnings]}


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

    def list_skills(self, params: Any = None) -> dict:
        """`skills/list`: every skill found outside a project, in the order a name is taken from; the folders that hold
        a skill's file and are none, each with its reason; and every place, with what it is and whether its walk was
        cut."""
        own.params('skills/list', self._in(params or {}))
        found = self._skills_found()
        made = {'skills': [row(each) for each in state.states(found.skills, self.skill_store.rows())],
                'unread': [{**_place(each.place), 'folder': each.folder.folder, 'reason': _note(each.folder.reason),
                            'warnings': [_note(note) for note in each.folder.warnings]} for each in found.unread],
                'places': [{'place': each.place.code, 'path': each.place.path, 'state': each.state, 'cut': each.cut}
                           for each in found.places]}
        return self._out(_plain(made))

    def get_skill(self, params: Any) -> Optional[dict]:
        """`skills/get`: one skill by its place and name (and a further folder's path), with its header's other fields,
        its files and `SKILL.md`'s text; null where there is none."""
        params = own.params('skills/get', self._in(params))
        found = self._skill_named(self._skills_found(), params)
        # Read after its files were hashed: a text newer than the hash is refused by `skills/update`, an older one
        # would be approved unseen.
        skill, text = (None, '') if found is None else read_with_text(found.found.skill.folder)
        if found is None or found.look is None or skill is None or isinstance(skill, NoSkill):
            return self._out(None)
        look, looked, builtin = found.look, found.look.files, found.found.place.code == places.BUILTIN
        assert looked is not None  # a skill asked about by name keeps them
        made = {**row(found), 'description': skill.description, 'compatibility': skill.compatibility,
                'metadata': skill.metadata, 'unused': skill.unused, 'file': skill.file, 'size': skill.size,
                'longer': skill.longer, 'bodySize': len(skill.body.encode('utf-8', 'replace')),
                'text': text,
                'files': [{'name': file.name, 'size': file.size} for file in looked.files[:files.FILES_MOST]],
                'fileCount': len(looked.files), 'moreFiles': looked.more,
                'hash': look.hash, 'watched': builtin or look.watched, 'watchedWhole': builtin or look.whole}
        return self._out(_plain(made))

    def update_skill(self, params: Any) -> dict:
        """`skills/update`: switch a skill on or off, let its scripts run or not, or both, for its files as they are
        now; `{skill}` as it then is. SkillNotFoundError where there is none; SkillRefusedError, in words, for a name
        kept for Tureen's own skills, for a built-in skill's scripts, for files that are not those `hash` is of, and
        for scripts of a skill that has none or that cannot be watched."""
        params = own.params('skills/update', self._in(params))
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
        self._changed(own.SKILLS_CHANGED, {})
        now = self._skill_named(everything, params, found)
        assert now is not None  # what was found above, with the row just written
        return self._out(_plain({'skill': row(now)}))
