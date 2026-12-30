"""The notes agents keep, in a session (step 17, WP-375): what a run was sent of them, opened from its head (`NotesRead`),
and Forget beside a step that saved one (`Forgetting`), in the Agents tab and on the Activity window's page alike
(`agent_view.AgentRows`)."""
from gettext import gettext as _
import logging
from typing import Any, Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..run_words import HERE, OF_FOLDER, OF_PROJECT, notes_by_place, notes_read, notes_read_words
from .timeline import _ours, plain, visible_line

log = logging.getLogger(__name__)

# The window's action that opens Preferences at the notes (`window.show_memory`).
OPEN_MEMORY = 'win.memory'
# How a note a step saved stands now: as it was saved, with other words, or no more.
THERE, CHANGED, GONE = 'there', 'changed', 'gone'


class NotesRead(Adw.Dialog):
    """The notes a run was sent, as its log keeps them (`fields`, the item of `events.NOTES`), so one forgotten since is here
    still; and Open Memory. `text` is what is shown, a label for each part."""

    def __init__(self, fields: dict) -> None:
        found = notes_read(fields.get('value'))
        super().__init__(title=notes_read_words(len(found)), content_width=460, content_height=420)
        self.text: list = []
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                           margin_end=12)
        self._add(_('As this run read them. A note forgotten since is still in this session’s record.'), 'dim-label')
        own = fields['value'].get('folder')
        for place, name, notes in notes_by_place(found):
            self._add(_('For this folder: {folder}').format(folder=visible_line(own)) if place == HERE else
                      _('For the project {project}').format(project=visible_line(name)) if place == OF_PROJECT else
                      _('For the further folder: {folder}').format(folder=visible_line(name)) if place == OF_FOLDER else
                      _('For every folder'), 'heading')
            for note in notes:
                self._add(visible_line(note['words']))
                self._add(plain(note.get('day')), 'dim-label', 'caption')
        self.open = Gtk.Button(label=_('Open Memory'), halign=Gtk.Align.CENTER)
        self.open.connect('clicked', self._open_memory)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.box, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        foot = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)
        foot.append(self.open)
        view.add_bottom_bar(foot)
        self.set_child(view)

    def _open_memory(self, *_args: Any) -> None:
        """The window's page of notes, then this dialog closed, in that order: a button's own action is looked for after
        its handlers, and a dialog that is closing finds none of the window's."""
        self.activate_action(OPEN_MEMORY, None)
        self.close()

    def _add(self, words: str, *classes: str) -> None:
        label = Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                          css_classes=list(classes))
        self.text.append(label)
        self.box.append(label)


class Forgetting:
    """Forget on a step that saved a note, or gave one new words. Made with the window's `engine` and `directory`,
    `call(work, then)` (an engine call on a worker, `then(result, error)` on the main loop), `refresh()`, which draws the rows
    again, and `parent()`, the widget its question is shown over.

    Which notes there are is read (`notes/list`) once a step asks, again for each notice of the notes, and once more for a
    note a step saved that the last read does not have as it was saved: the read may be older than the step. Until that is
    known nothing is offered."""

    def __init__(self, engine, directory, call: Callable, refresh: Callable, parent: Callable) -> None:
        self.engine, self.call, self.refresh, self.parent = engine, call, refresh, parent
        self.words: Optional[dict] = None  # each note's words, by its id; None until read
        self.dialog: Any = None  # the question shown last, for tests
        self.failures: dict = {}  # why a note could not be forgotten, by its id
        self.closed = False
        self._reading = self._again = False
        self._sought: set = set()  # the notes, as saved, a read was made for
        self._directory = directory
        self._disconnect: Optional[Callable[[], None]] = None  # while the notes are followed: from the first read on

    def read(self) -> None:
        if self.closed:
            return
        if self._disconnect is None:
            self._disconnect = self._directory.connect('notes', self.read)
        if self._reading:
            self._again = True
            return
        self._reading = True

        def read(result, error) -> None:
            self._reading = False
            if error is not None:
                log.warning('The notes could not be read: %s', error)
            else:
                self.words = {note['id']: note['words'] for note in result['notes']}
            if self._again:
                self._again = False
                self.read()
            if not self.closed:
                self.refresh()
        self.call(lambda: self.engine.list_notes(), read)

    def step(self, fields: dict) -> Optional[dict]:
        """What a step that saved a note is told: how the note stands (`state`), `forget`, called to forget it, and why it
        could not be; None for any other step, and while it is not known."""
        facts = _ours(fields).get('facts')
        note = facts.get('note') if isinstance(facts, dict) else None
        if not isinstance(note, dict) or not isinstance(note.get('words'), str) or type(note.get('id')) is not int:
            return None
        note_id, words = str(note['id']), note['words']
        now = self.words.get(note_id) if self.words is not None else None
        if now != words:
            if (note_id, words) not in self._sought:
                self._sought.add((note_id, words))
                self.read()
            if self.words is None or self._reading:
                return None
        return {'state': THERE if now == words else GONE if now is None else CHANGED,
                'forget': lambda: self._ask(note_id, words), 'outcome': self.failures.get(note_id)}

    def _ask(self, note_id: str, words: str) -> None:
        from .note_rows import ask_forget
        parent = self.parent()
        self.dialog = ask_forget(parent.get_root() if parent is not None else None, words,
                                 lambda: self._forget(note_id, words))

    def _forget(self, note_id: str, words: str) -> None:
        self.failures.pop(note_id, None)

        def done(_result, error) -> None:
            if error is not None:
                self.failures[note_id] = _('Not forgotten: {0}').format(plain(str(error)))
            self.read()
        self.call(lambda: self.engine.forget_note({'id': note_id, 'before': words}), done)

    def close(self) -> None:
        self.closed = True
        if self._disconnect is not None:
            self._disconnect()


__all__ = ['CHANGED', 'Forgetting', 'GONE', 'NotesRead', 'OPEN_MEMORY', 'THERE']
