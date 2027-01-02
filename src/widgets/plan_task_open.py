"""A task of a project's plan, opened under its row (step 25, WP-469): another wording, its section, its result, what it was done by, and its place in the list (`TaskDetails`). And under the session that works on it, or
did, **Start Agent…** where no run has it and it is not done, and **Start a Review Agent…** where one has it or it is done, each of which opens a new agent's tab (WP-472); in a plan that is finished the second alone. What is pressed is asked of
the list (`plan_tasks.TaskList`), which makes one change after the other.

**From what the person was shown.** A text is saved from the revision and the state the task had as the person began to write it (`was`): one changed by somebody else since is refused by the daemon, and the
field then shows both texts. A change made here by another button meanwhile moves `was` on as far as that change accounts for (`task_states.moved_on`): what an agent did in between is not taken for seen.

**Where a button goes,** the keyboard's focus goes to none that takes something away or saves, since the next press of the key would.

Every text of it is another's, an agent's most of all: shown as it is written, as plain text with nothing hidden."""
from gettext import gettext as _
from typing import Any, Callable, Collection, List, Optional

from gi.repository import Adw, Gtk

from ..task_states import DO_TASK, DONE, INTERRUPTED, REVIEW, TaskState, changed_lines, moved_on
from .plan_comment_list import handed_on
from .project_parts import describe, holds_focus
from .timeline import visible, visible_line
from .versions import Choice
from .writing_in_place import NamedLine, Place, Writing, by_line, said, words_label

# What stands in the choice of a section for the one that is not in the newest version, or can no longer be told apart there.
MISSING = object()
# The shortcuts that move the task of a row, up and down, by which way.
MOVE_KEYS = {-1: '<Alt>Up', 1: '<Alt>Down'}


def start_words() -> str:
    # Translators: a button at a plan of a project or at a task of it: opens a new agent's tab for it, with the message written out.
    return _('Start Agent…')


class TaskDetails(Gtk.Box):
    """See the module. `tasks` is the list, `row` the task's own."""

    def __init__(self, tasks: Any, row: Any) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.tasks, self.row, self.number = tasks, row, row.number
        self.task: dict = row.task
        self._of = _('Task {number}').format(number=self.number)
        self.was: dict = {}  # by what is being written, the task as the person was shown it
        names = tasks.host.session_names
        self.reword = self._button(_('Reword…'), self._reword)
        self.text_form = Writing(_('Task'), self._of, names, self._save_text, lambda: self._close(self.text_form, self.reword))
        # Translators: the section of a plan's document that says how a task is to be done.
        self.section_title = words_label('caption-heading')
        said(self.section_title, _('Section'))
        self.choice = Choice(_('Section'), self._chose)
        self.choice.set_hexpand(True)
        describe(self.choice, self._of)
        # Translators: a button beside the name of a section of a plan: shows it in the document.
        self.go = self._button(_('Go To'), lambda: self.tasks.host.show_section(self.task['section']['name']))
        self.section_line = Gtk.Box(spacing=6)
        self.section_line.append(self.choice)
        self.section_line.append(self.go)
        self.section_note = words_label()
        self.result_title = words_label('caption-heading')
        self.result = words_label(selectable=True)
        self.result_before = words_label('dim-label')
        self.result_by = Place()
        self.edit = self._button('', self._edit)
        self.result_form = Writing(_('Result'), self._of, names, self._save_result, lambda: self._close(self.result_form, self.edit))
        self.session = Place()  # the session that works on it, or did, and of one that is done who marked it
        self.start = self._button(start_words(), lambda: self.tasks.host.start_agent(DO_TASK, self.task))
        # Translators: a button at a task of a plan: opens a new agent's tab that looks at what was done for the task.
        self.review = self._button(_('Start a Review Agent…'), lambda: self.tasks.host.start_agent(REVIEW, self.task))
        self.done = words_label()
        self.had = words_label()
        self.compare = self._button(_('Compare'), lambda: self.tasks.host.compare_section(self.task))
        self.up = self._button(_('Move Up'), lambda: self.row.move(-1))
        self.down = self._button(_('Move Down'), lambda: self.row.move(1))
        # Translators: a button: takes a task out of a plan's list, from where it can be brought back.
        self.out = self._button(_('Take Out'), self._take_out)
        for by, button in ((-1, self.up), (1, self.down)):
            _parsed, key, held = Gtk.accelerator_parse(MOVE_KEYS[by])
            button.set_tooltip_text(Gtk.accelerator_get_label(key, held))
        places = Adw.WrapBox(child_spacing=6, line_spacing=6)
        for button in (self.up, self.down, self.out):
            places.append(button)
        for child in (self.reword, self.text_form, self.section_title, self.section_line, self.section_note, self.result_title, self.result, self.result_before, self.result_by,
                      self.edit, self.result_form, self.session, self.start, self.review, self.done, self.had, self.compare, places):
            self.append(child)

    def _button(self, label: str, pressed: Callable[[], Any]) -> Gtk.Button:
        button = Gtk.Button(label=label, halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
        button.connect('clicked', lambda _button: pressed())
        describe(button, self._of)
        return button

    def _offer(self, button: Gtk.Button, wanted: bool, rest: Gtk.Widget) -> None:
        if not wanted:
            handed_on(button, rest)
        button.set_visible(wanted)

    # What is being written.

    @property
    def writing(self) -> bool:
        return self.field() is not None

    def field(self) -> Optional[Writing]:
        """The field that is open, the first of the two."""
        return next((form for form in (self.text_form, self.result_form) if form.get_visible()), None)

    def has_focus_to_write(self) -> bool:
        """Whether the keyboard's focus is in one of the two fields."""
        return any(holds_focus(form) for form in (self.text_form, self.result_form))

    def moved_on(self, change: dict, after: dict) -> None:
        """A change made in this window was written: what is being written was written knowing it."""
        self.was = {what: moved_on(was, change, after) for what, was in self.was.items()}

    def renamed(self, session_ids: Collection[str]) -> None:
        for place in (self.result_by, self.session, self.text_form.by, self.result_form.by):
            place.renamed(session_ids)

    def _reword(self) -> None:
        self.was.setdefault('text', self.task)
        self.text_form.open(self.task['text'])
        self.reword.set_visible(False)

    def _edit(self) -> None:
        self.was.setdefault('result', self.task)
        self.result_form.open(self.task['result']['text'] if self.task['result'] is not None else '')
        self.edit.set_visible(False)

    def _close(self, form: Writing, rest: Gtk.Widget) -> None:
        """A field closed, with what was written saved or given up; a task taken out meanwhile goes to its own list now."""
        self.was.pop('text' if form is self.text_form else 'result', None)
        rest.set_visible(True)
        handed_on(form, rest)
        form.close()
        self.tasks.redraw()

    def _save_text(self, text: str) -> None:
        self._save('text', self.text_form, self.reword, {'text': text})

    def _save_result(self, text: str) -> None:
        self._save('result', self.result_form, self.edit, {'result': text})

    def _save(self, what: str, form: Writing, rest: Gtk.Widget, fields: dict) -> None:
        def change(_known: dict) -> dict:
            was = self.was[what]
            # One that the person saves all the same after it was taken out is brought back by it.
            return {'number': self.number, 'revision': was['revision'], **({'state': was['state']} if what == 'result' else {}), **fields, **({'out': False} if was['outAt'] is not None else {})}

        def done(task: Optional[dict], error: Any) -> None:
            if error is None:
                self._close(form, rest)
            elif task is None:
                form.say(str(error) or _('Error occurred.'))
            else:
                was, self.was[what] = self.was[what], task
                marked = task['state'] != was['state'] and task['revision'] == was['revision']
                form.over(str(error), '\n'.join(changed_lines(was, task)), task['marked' if marked else 'changed'])
        self.tasks.ask(self.number, change, done, tells=what == 'text', keeps=True)

    # The other changes.

    def _chose(self, name: Any) -> None:
        found = self.tasks.host.newest_sections()
        if name is MISSING or found is None:
            return
        version = found[0]
        self.row.change(lambda: {'section': {'version': version, 'name': name} if name is not None else None})

    def _take_out(self) -> None:
        self.row.change(lambda: {'out': True})

    # What is drawn.

    def draw(self, task: dict, state: TaskState) -> None:
        self.task = task
        self._offer(self.reword, not self.text_form.get_visible(), self.text_form.view)
        self._draw_section(task['section'])
        result = task['result']
        said(self.result_title, _('Result') if result is not None else '')
        said(self.result, visible(result['text']) if result is not None else '')
        said(self.result_before, _('From before the task was reworded or opened again.') if result is not None and result['before'] else '')
        by = {name: result[name] for name in ('at', 'by', 'contextId') if name in result} if result is not None else {}
        self.result_by.show(tuple(sorted(by.items())) or None, lambda: by_line(by, self.tasks.host.session_names), self.choice)
        # Translators: a button: the person writes what came of a task of a plan.
        self.edit.set_label(_('Edit') if result is not None else _('Write a Result'))
        self._offer(self.edit, not self.result_form.get_visible(), self.result_form.view)
        self._draw_done(task, state)
        there, (does, reviews) = task['outAt'] is None, self.tasks.host.offers()
        self._offer(self.start, there and does and state.state in (None, INTERRUPTED), self.row)
        self._offer(self.review, there and reviews and state.state not in (None, INTERRUPTED), self.row)
        # The one that stays is there before the other goes, and takes its focus.
        ways = [(self.up, self.tasks.beside(self.number, -1)), (self.down, self.tasks.beside(self.number, 1))]
        for button, can in sorted(ways, key=lambda way: not way[1]):
            self._offer(button, can, next((other for other, stays in ways if stays), self.row))
        self._offer(self.out, task['outAt'] is None, self.row)

    def _draw_section(self, kept: Optional[dict]) -> None:
        """The choice among the headings of the newest version, those of before the version is read being the task's own alone."""
        found = self.tasks.host.newest_sections()
        here = kept is not None and kept['state'] == 'found'
        chosen: Any = None
        listed: List[tuple] = [(None, _('None'))]
        if kept is not None:
            chosen = kept['name'] if here else MISSING
        if kept is not None and not here:
            listed.append((MISSING, visible_line(kept['section']['words'])))
        if found is not None:
            listed += [(name, visible_line(words)) for name, words in found[1]]
        elif kept is not None and here:
            listed.append((chosen, visible_line(kept['section']['words'])))
        self.choice.offer(listed, chosen)
        documented = self.tasks.plan['newest'] is not None or kept is not None
        self.section_title.set_visible(documented)
        self.section_line.set_visible(documented)
        self._offer(self.go, here, self.choice)
        named = visible_line(kept['section']['words']) if kept is not None else ''
        said(self.section_note, '' if kept is None or here else (
            _('The newest version has no section “{section}”. Choose another one.') if kept['state'] == 'gone' else
            _('The section “{section}” can no longer be told apart from another one. Choose it again.')).format(section=named))

    def _draw_done(self, task: dict, state: TaskState) -> None:
        names, is_done = self.tasks.host.session_names, state.state == DONE
        self.session.show(('marked', *sorted(task['marked'].items())) if is_done else ('session', state.session_id) if state.session_id is not None else None,
                          lambda: by_line(task['marked'], names) if is_done else
                          # Translators: under a task of a plan: the session of the agent that works on it, or did last.
                          NamedLine(lambda title: _('Session: {session}').format(session=title) if title is not None else '', names, state.session_id),
                          self.row)
        by = task['doneBy'] if is_done else None
        changed = by is not None and by['version'] is not None and by['section'] == 'changed'
        said(self.done, '' if by is None or by['version'] is None else ' '.join([
            # Translators: under a task of a plan that is marked done: the version of the plan's document it was done by.
            _('Done by version {n}.').format(n=by['version']), *([_('Its section has changed since.')] if changed else [])]))
        said(self.had, {'part': _('The agent was given only a part of its section.'), 'none': _('The agent was not given its section.')}.get(by['had'], '')
             if by is not None and by['section'] is not None else '')
        self._offer(self.compare, changed and self.tasks.host.keeps_version(by['version'] if by is not None else None), self.row)


__all__ = ['MISSING', 'MOVE_KEYS', 'TaskDetails', 'start_words']
