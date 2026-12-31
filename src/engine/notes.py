"""Tureen's own calls on the notes agents keep between sessions (`notes_store`, step 17, WP-375), as the engine makes them in
process: the person's own list of them, and the person's adding, correcting, moving and forgetting.

They are the person's alone: a window that is not marked may make each (`calls.OWN_ACCESS`), and the person's terminal the
list; no command an agent runs, and no MCP client. An agent reads and keeps notes by its own tools, those of its own folder
(`tools.memory`), and nothing here is a way round them.

Every word kept goes through `tools.memory.words_of`, as an agent's does, and a refusal is said in the person's language. A
change and a forgetting act only while the note still reads as it was shown (`before`; `shown` for many at once). A note is
kept for a folder that is granted now, for a project that is not archived (step 23, WP-438), or for every folder, which has neither
`folder` nor `projectId`; one whose folder's grant was taken away or whose project was archived stays,
and may be corrected, moved or forgotten. A project's deletion takes its notes with it, and tells of that too.

Whoever changes a note, an agent's tool among them, every window is told (`names.NOTES_CHANGED`, `NoteDatabase.changed`)."""
from gettext import gettext as _
from typing import Any, Callable

from ..notes_store import CHARACTERS, EVERYWHERE, MOST, PERSON, NoProject, Place, TooMany, in_folder, in_project, place_of
from ..project_store import ProjectError, ProjectGone
from ..tools import memory
from . import own
from . import records as rec
from .errors import invalid
from .projects import refused as project_refused


def note(row: dict) -> dict:
    """A note's record from its row (`NoteDatabase.every`)."""
    return {'id': str(row['id']), 'words': row['words'], 'folder': row['folder'], 'projectId': row['project_id'], 'author': row['author'],
            'agent': row['agent'], 'contextId': row['session_id'], 'runId': row['run_id'],
            'sessionThere': bool(row.get('is_open')), 'made': rec.timestamp(row['made_at']),
            'changed': rec.timestamp(row['changed_at'])}


def _words(text: str) -> str:
    """The words as they are kept; InvalidParamsError, in the person's language, for words a note may not have."""
    try:
        return memory.words_of(text)
    except memory.WordsRefused as refused:
        said = {'hidden': _('The note holds a hidden character, U+{code}. Remove it.').format(code=refused.about),
                'empty': _('The note is empty.')}.get(refused.reason) or _(
            'The note has {count} characters, and a note may have {most}.').format(count=refused.about, most=CHARACTERS)
        raise invalid(said, ('words',)) from None


def _place(params: dict) -> Place:
    """The place a call names: a project by `projectId`, a folder by `folder`, and everywhere where it names neither."""
    if params.get('projectId') is not None:
        return in_project(params['projectId'])
    return in_folder(params['folder']) if params.get('folder') is not None else EVERYWHERE


class NoteCalls(own.Part):
    """The engine's calls on notes (`Engine` is made of this)."""
    note_store: Any
    project_store: Any

    def _notes_changed(self) -> None:
        self._changed(own.NOTES_CHANGED, {})

    def _granted(self) -> set:
        return {grant.path for grant in self.folder_store.grants()}

    def list_notes(self, params: Any = None) -> dict:
        """`notes/list`: every note, the newest first; those of one `folder`, one project (`projectId`), or `everywhere`, alone, and
        those that hold every word of `query`. And what there is whatever was asked for: each folder that has notes, by its path,
        with how many and whether it is granted now; each project that has, the active by name and then the archived, with how many;
        and how many are for every folder."""
        params = own.params('notes/list', self._in(params or {}))
        rows = self.note_store.every()
        granted = self._granted()
        counts: dict = {}
        for row in rows:
            counts[place_of(row)] = counts.get(place_of(row), 0) + 1
        folders = {place.folder: count for place, count in counts.items() if place.folder is not None}
        projects = {row['project_id']: {'projectId': row['project_id'], 'name': row['project'], 'archived': row['archived'],
                                        'count': counts[place_of(row)]} for row in rows if row['project_id'] is not None}
        if 'folder' in params or 'projectId' in params or 'everywhere' in params:
            rows = [row for row in rows if place_of(row) == _place(params)]
        return self._out({'notes': [note(row) for row in memory.holding(rows, params.get('query', ''))],
                          'folders': [{'folder': path, 'count': folders[path], 'granted': path in granted}
                                      for path in sorted(folders)],
                          'projects': sorted(projects.values(), key=lambda each: (each['archived'], each['name'].casefold())),
                          'everywhere': counts.get(EVERYWHERE, 0)})

    def add_note(self, params: Any) -> dict:
        """`notes/add`: a note of the person's, for a granted folder, for an active project, or for every folder."""
        params = own.params('notes/add', self._in(params))
        words, place = _words(params['words']), _place(params)
        self._may_hold(place)
        return self._out({'note': note(self._kept(lambda: self.note_store.add(words, place, PERSON), place))})

    def _may_hold(self, place: Place) -> None:
        """That a note may be put there: a folder granted, a project there is and not archived."""
        if place.folder is not None and place.folder not in self._granted():
            raise invalid(_('{path} is not a granted folder.').format(path=place.folder), ('folder',))
        if place.project_id is not None:
            try:
                self.project_store.check_open(place.project_id)
            except ProjectError as exc:
                raise project_refused(exc) from None

    def _kept(self, work: Callable[[], Any], place: Place) -> Any:
        """What `work` wrote on the writer; the refusal in words where the place is full, or its project was deleted meanwhile."""
        try:
            return self.write(work)
        except NoProject:
            raise project_refused(ProjectGone(str(place.project_id))) from None
        except TooMany:
            raise self._full(place) from None

    def _full(self, place: Place) -> Exception:
        if place.project_id is not None:
            project = self.project_store.get(place.project_id)
            return invalid(_('There are {most} notes for the project {project} already, the most there may be. Forget one first.').format(
                most=MOST, project=project['name'] if project is not None else ''), ('projectId',))
        return invalid((_('There are {most} notes for {folder} already, the most there may be. Forget one first.') if place.folder else
                        _('There are {most} notes for every folder already, the most there may be. Forget one first.')).format(
            most=MOST, folder=place.folder), ('folder',))

    def change_note(self, params: Any) -> dict:
        """`notes/change`: new `words` for a note, or another place, or both, where it still reads as `before`: whether it was
        done, and the note as it is now, None for one that is gone. A place is a `folder`, null for everywhere, or a project
        (`projectId`), never both."""
        params = own.params('notes/change', self._in(params))
        note_id, before = int(params['id']), params['before']
        found = self.note_store.get(note_id)
        words = _words(params['words']) if 'words' in params else before
        row = None
        if found is not None and found['words'] == before:
            place = _place(params) if 'folder' in params or 'projectId' in params else None
            if place is not None and place != place_of(found):
                self._may_hold(place)
            row = self._kept(lambda: self.note_store.correct(note_id, before, words, place),
                             place if place is not None else place_of(found))
        now = next((each for each in self.note_store.every() if each['id'] == note_id), None)
        return self._out({'changed': row is not None, 'note': None if now is None else note(now)})

    def forget_note(self, params: Any) -> dict:
        """`notes/forget`: delete a note that still reads as `before`; whether it was."""
        params = own.params('notes/forget', self._in(params))
        note_id, before = int(params['id']), params['before']
        return self._out({'forgotten': self.write(lambda: self.note_store.forget(note_id, before))})

    def forget_all_notes(self, params: Any) -> dict:
        """`notes/forgetAll`: delete every note of a `folder`, of a project (`projectId`), those for every folder (`everywhere`) or
        `all`: how many. Given `shown`, those alone that were shown and still read so: one saved or changed since is not forgotten unseen."""
        params = own.params('notes/forgetAll', self._in(params))
        shown = [(int(each['id']), each['before']) for each in params['shown']] if 'shown' in params else None
        store = self.note_store
        return self._out({'forgotten': self.write(lambda: store.forget_everything(shown) if 'all' in params
                                                  else store.forget_all(_place(params), shown))})
