"""Tureen's own calls on the notes agents keep between sessions (`notes_store`, step 17, WP-375), as the engine makes them in
process: the person's own list of them, and the person's adding, correcting, moving and forgetting.

They are the person's alone: a window that is not marked may make each (`calls.OWN_ACCESS`), and the person's terminal the
list; no command an agent runs, and no MCP client. An agent reads and keeps notes by its own tools, those of its own folder
(`tools.memory`), and nothing here is a way round them.

Every word kept goes through `tools.memory.words_of`, as an agent's does, and a refusal is said in the person's language. A
change and a forgetting act only while the note still reads as it was shown (`before`; `shown` for many at once). A note is
kept for a folder that is granted now, or for every folder (`folder` None); one whose folder's grant was taken away stays,
and may be corrected, moved or forgotten.

Whoever changes a note, an agent's tool among them, every window is told (`names.NOTES_CHANGED`, `NoteDatabase.changed`)."""
from gettext import gettext as _
from typing import Any, Optional

from ..notes_store import CHARACTERS, MOST, PERSON, TooMany
from ..tools import memory
from . import own
from . import records as rec
from .errors import invalid


def note(row: dict) -> dict:
    """A note's record from its row (`NoteDatabase.every`)."""
    return {'id': str(row['id']), 'words': row['words'], 'folder': row['folder'], 'author': row['author'],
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


def _full(folder: Optional[str]):
    return invalid((_('There are {most} notes for {folder} already, the most there may be. Forget one first.') if folder else
                    _('There are {most} notes for every folder already, the most there may be. Forget one first.')).format(
        most=MOST, folder=folder), ('folder',))


class NoteCalls(own.Part):
    """The engine's calls on notes (`Engine` is made of this)."""
    note_store: Any

    def _notes_changed(self) -> None:
        self._changed(own.NOTES_CHANGED, {})

    def _granted(self) -> set:
        return {grant.path for grant in self.folder_store.grants()}

    def list_notes(self, params: Any = None) -> dict:
        """`notes/list`: every note, the newest first; those of one `folder`, or `everywhere`, alone, and those that hold
        every word of `query`. And what there is whatever was asked for: each folder that has notes, by its path, with how
        many and whether it is granted now, and how many are for every folder."""
        params = own.params('notes/list', self._in(params or {}))
        rows = self.note_store.every()
        granted = self._granted()
        counts: dict = {}
        for row in rows:
            counts[row['folder']] = counts.get(row['folder'], 0) + 1
        everywhere = counts.pop(None, 0)
        if 'folder' in params or 'everywhere' in params:
            rows = [row for row in rows if row['folder'] == params.get('folder')]
        return self._out({'notes': [note(row) for row in memory.holding(rows, params.get('query', ''))],
                          'folders': [{'folder': path, 'count': counts[path], 'granted': path in granted}
                                      for path in sorted(counts)],
                          'everywhere': everywhere})

    def add_note(self, params: Any) -> dict:
        """`notes/add`: a note of the person's, for a granted folder, or for every folder."""
        params = own.params('notes/add', self._in(params))
        words, folder = _words(params['words']), params.get('folder')
        self._may_hold(folder)
        try:
            row = self.write(lambda: self.note_store.add(words, folder, PERSON))
        except TooMany:
            raise _full(folder) from None
        return self._out({'note': note(row)})

    def _may_hold(self, folder: Optional[str]) -> None:
        if folder is not None and folder not in self._granted():
            raise invalid(_('{path} is not a granted folder.').format(path=folder), ('folder',))

    def change_note(self, params: Any) -> dict:
        """`notes/change`: new `words` for a note, or another place, or both, where it still reads as `before`: whether it was
        done, and the note as it is now, None for one that is gone."""
        params = own.params('notes/change', self._in(params))
        note_id, before = int(params['id']), params['before']
        found = self.note_store.get(note_id)
        words = _words(params['words']) if 'words' in params else before
        row = None
        if found is not None and found['words'] == before:
            folder = params.get('folder', found['folder'])
            if folder != found['folder']:
                self._may_hold(folder)
            try:
                row = self.write(lambda: self.note_store.correct(note_id, before, words, folder))
            except TooMany:
                raise _full(folder) from None
        now = next((each for each in self.note_store.every() if each['id'] == note_id), None)
        return self._out({'changed': row is not None, 'note': None if now is None else note(now)})

    def forget_note(self, params: Any) -> dict:
        """`notes/forget`: delete a note that still reads as `before`; whether it was."""
        params = own.params('notes/forget', self._in(params))
        note_id, before = int(params['id']), params['before']
        return self._out({'forgotten': self.write(lambda: self.note_store.forget(note_id, before))})

    def forget_all_notes(self, params: Any) -> dict:
        """`notes/forgetAll`: delete every note of a `folder`, those for every folder (`everywhere`) or `all`: how many. Given
        `shown`, those alone that were shown and still read so: one saved or changed since is not forgotten unseen."""
        params = own.params('notes/forgetAll', self._in(params))
        shown = [(int(each['id']), each['before']) for each in params['shown']] if 'shown' in params else None
        return self._out({'forgotten': self.write(lambda: self.note_store.forget_all(
            params.get('folder'), 'all' in params, shown))})
