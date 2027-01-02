"""**Make Project Plan** (step 25, WP-470): a session's own plan is copied to the project the session is in, asked for on the project's page, in the Plan panel and in the session's plan window. One
dialog for the three (`MakeProjectPlan`): the name, filled with the document's title or else the session's; what is copied, in words; that the session works on the project's plan from its next run on, and
that neither plan follows the other's later changes.

**All of it is copied at once, or nothing** (`projectPlans/copySession`). Where the project has a diagram of a name the document shows, the daemon refuses, and the dialog asks of each such name
(`TakenDiagram`): **Use the Project's**, or another name. Nothing is chosen beforehand, and Create is off until each has its answer: a second press of it does nothing the person has not read. A refusal
that is about the name or about one of the diagrams is said there, until that is changed, and what was typed stays.

Once it is made, the plan's window opens. What is copied is read as the dialog is shown, and is the newest as it is made.

Names and titles are others' text: shown with nothing in them hidden and no markup."""
from gettext import gettext as _, ngettext, pgettext
from typing import Any, Callable, Dict, NamedTuple, Optional
import unicodedata

from gi.repository import Adw, Gtk

from ..agent.recipe import MOST_NAME
from ..history import display_chat_title
from ..markdown_syntax import named_blocks
from ..run_words import plan_steps, plan_title
from . import project_windows
from .plans_part import make_words
from .project_dialogs import refusal
from .project_parts import describe
from .timeline import plain, visible_line
from .tool_switches import boxed
from .works_on import PlanNameDialog
from .writing_in_place import said, words_label


class Found(NamedTuple):
    """What a session's plan has: a `name` for the copy, whether there is a `document`, how many `steps`, and how many of the session's `diagrams` the document shows."""
    name: str
    document: bool
    steps: int
    diagrams: int


def name_of(text: str) -> str:
    """A text as a plan's name may be: on one line, of no more than a name's characters."""
    return unicodedata.normalize('NFC', ' '.join(text.split()))[:MOST_NAME].strip()


def read(engine: Any, session_id: str) -> Optional[Found]:
    """What there is to copy; None where the session is gone. On a worker."""
    session = {'contextId': session_id}
    row = engine.get_session(session)
    if row is None:
        return None
    text = (engine.session_plan_document(session).get('document') or {}).get('text') or ''
    shown = {block.source for block in named_blocks(text)}
    drawn = {each['name'] for each in engine.session_diagrams(session)['diagrams']} if shown else set()
    return Found(name_of(plan_title(text)) or name_of(display_chat_title(row.get('title') or '')), bool(text.strip()), len(plan_steps(engine.session_plan(session).get('plan'))), len(shown & drawn))


def copied_words(found: Found) -> str:
    parts = [*([_('the document’s newest version')] if found.document else []),
             *([ngettext('{n} step as a task', '{n} steps as tasks', found.steps).format(n=found.steps)] if found.steps else []),
             *([ngettext('{n} diagram', '{n} diagrams', found.diagrams).format(n=found.diagrams)] if found.diagrams else [])]
    # Translators: before a session's own plan is copied to its project: {what} lists what there is of it, as in "the document's newest version, 7 steps as tasks, 2 diagrams".
    return _('This is copied to the project: {what}.').format(what=', '.join(parts))


class TakenDiagram(Gtk.Box):
    """What becomes of one of the session's diagrams whose `name` the project has. `changed()` is called as the person chooses or writes."""

    def __init__(self, name: str, changed: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, accessible_role=Gtk.AccessibleRole.GROUP)
        self.name, self._changed = name, changed
        self.head = words_label()
        said(self.head, _('The project already has a diagram named “{name}”.').format(name=visible_line(name)))
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.head.get_text()])
        # Translators: one of two answers, where a plan is copied to a project that has a diagram of the same name: the plan shows the project's diagram.
        use = pgettext('diagram', 'Use the Project’s')
        self.project = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self.other = Gtk.CheckButton(valign=Gtk.Align.CENTER, group=self.project)
        self.project_row = Adw.ActionRow(title=use, use_markup=False, subtitle_lines=0, subtitle=_('The plan then shows that one, and this session’s is not copied.'),
                                         activatable_widget=self.project)
        self.project_row.add_prefix(self.project)
        self.entry = Adw.EntryRow(title=_('Another Name'), use_markup=False, activates_default=True)
        self.entry.add_prefix(self.other)
        for check, label in ((self.project, use), (self.other, _('Another Name'))):
            check.update_property([Gtk.AccessibleProperty.LABEL], [label])
            describe(check, self.head.get_text())
            check.connect('toggled', lambda _check: self._moved())
        describe(self.entry, self.head.get_text())
        self.entry.connect('changed', lambda _entry: self._written())
        rows = boxed(self.head.get_text())
        rows.append(self.project_row)
        rows.append(self.entry)
        self.refused = words_label('error', accessible_role=Gtk.AccessibleRole.STATUS)
        for child in (self.head, rows, self.refused):
            self.append(child)

    def _moved(self) -> None:
        said(self.refused, '')
        self._changed()

    def _written(self) -> None:
        if self.entry.get_text().strip():
            self.other.set_active(True)
        self._moved()

    def answered(self) -> bool:
        return self.project.get_active() or self.other.get_active() and bool(self.entry.get_text().strip())

    def choice(self) -> Optional[str]:
        """The other name, None for the project's own."""
        return None if self.project.get_active() else self.entry.get_text().strip()

    def refuse(self, words: str, there: Optional[bool]) -> None:
        """Nothing was made, for what was chosen here. `there`: whether the project has a diagram of this name, None where the refusal does not say. Where it has none any more, its own cannot be used
        and the name is free, so it is to be chosen anew."""
        if there is not None:
            if not there:
                for check in (self.project, self.other):
                    check.set_active(False)
            self.head.set_visible(there)
            self.project_row.set_sensitive(there)
        said(self.refused, plain(words))


class MakeProjectPlan(PlanNameDialog):
    """See the module. `call(work, done)` has a call of the engine made on a worker, and `done(result, error)` on the main loop."""

    def __init__(self, engine: Any, call: Callable[[Callable[[], Any], Callable[[Any, Any], None]], Any], session_id: str) -> None:
        super().__init__(make_words(), _('Create'), self._copy)
        self.engine, self._call, self.session_id = engine, call, session_id
        self.found: Optional[Found] = None  # once it is read
        self.taken: Dict[str, TakenDiagram] = {}
        self._refusal: dict = {}  # what the last refusal is about
        self.what = words_label()
        self.after = words_label('dim-label')
        self.diagrams = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, visible=False)
        for child in (self.what, self.diagrams, self.after):
            self.body.append(child)
        call(lambda: read(engine, session_id), self._was_read)

    def _was_read(self, found: Optional[Found], error: Any) -> None:
        if self.closed:
            return
        if error is not None or found is None:
            self.say(str(error or '') or _('Conversation no longer exists.'))
            return
        if not found.document and not found.steps:
            self.say(_('This session has no plan.'))
            return
        self.found = found
        said(self.what, copied_words(found))
        said(self.after, _('From its next run on, this session works on the project’s plan. Its own plan stays as it is. Neither follows the other’s later changes.'))
        if not self.name_row.get_text():
            self.name_row.set_text(found.name)
            self.name_row.select_region(0, -1)
        self.update()

    def update(self) -> None:
        if self.found is not None:  # till then, and for good where there is nothing to copy, no name changes what is said
            super().update()

    def ready(self) -> bool:
        return self.found is not None and super().ready() and all(each.answered() for each in self.taken.values())

    def _copy(self, name: str, done: Callable[[str], None]) -> None:
        diagrams = {each.name: each.choice() for each in self.taken.values()}
        given = {'contextId': self.session_id, 'name': name, **({'diagrams': diagrams} if diagrams else {})}

        def made(answer: Any, error: Any) -> None:
            closed = self.closed
            self._refusal = refusal(error)
            done('' if error is None else str(error) or _('Error occurred.'))
            if error is None and not closed:
                project_windows.open_plan(answer['plan']['id'])
        self._call(lambda: self.engine.copy_session_plan(given), made)

    def refused(self, words: str) -> None:
        reason, names = self._refusal.get('reason'), self._refusal.get('names') or ()
        about = self.taken.get(self._refusal.get('diagram') or '')
        rest: Gtk.Widget = self.name_row
        if about is not None:
            about.refuse(words, False if reason == 'diagramGone' else True if reason == 'diagramNameTaken' and self._refusal.get('name') == about.name else None)
            words, rest = '', about.entry
        for name in names:
            if name not in self.taken:
                self.taken[name] = TakenDiagram(name, self.update)
                self.diagrams.append(self.taken[name])
        self.diagrams.set_visible(bool(self.taken))
        if names:
            rest = self.taken[names[0]].entry
        super().refused(words)
        rest.grab_focus()


__all__ = ['Found', 'MakeProjectPlan', 'TakenDiagram', 'copied_words', 'name_of', 'read']
