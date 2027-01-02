"""Sessions, in the side column of the window of a project's plan (step 25, WP-469): who works on it (`WorkerList`), each session with its state, what it is there for and the version of the document it
uses where that is to be said (`task_states.worker_words`), and Show. Those that are not at work are under a line that folds. All of it is `projectPlans/get`'s `workers`."""
from gettext import gettext as _, ngettext
from typing import Callable

from gi.repository import Adw, Gtk

from ..task_states import worker_words
from . import other_sessions
from .kept_rows import KeptRows
from .other_sessions import shown_title
from .plan_comment_list import handed_on
from .project_parts import describe
from .session_state import StateMark
from .writing_in_place import said, words_label


class WorkerRow(Adw.ActionRow):
    def __init__(self, session_id: str) -> None:
        super().__init__(use_markup=False, title_lines=2, subtitle_lines=0)
        self.mark = StateMark()
        self.add_prefix(self.mark)
        self.show_button = Gtk.Button(label=_('Show'), valign=Gtk.Align.CENTER)
        self.show_button.connect('clicked', lambda _button: other_sessions.open_session(session_id))
        self.add_suffix(self.show_button)

    def draw(self, drawn: tuple) -> None:
        title, words, state = drawn
        if (title, words) != (self.get_title(), self.get_subtitle()):
            self.set_title(title)
            self.set_subtitle(words)
            describe(self.show_button, title)
        self.mark.show_state(state)


class WorkerList(Gtk.Box):
    """See the module. `rest()` is what the keyboard's focus goes to where the last row goes."""

    def __init__(self, rest: Callable[[], Gtk.Widget]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        title = Gtk.Label(label=_('Sessions'), xalign=0, margin_start=6, css_classes=['caption-heading'], accessible_role=Gtk.AccessibleRole.HEADING)
        self._rest = rest
        self.at_work = KeptRows(_('Sessions'), WorkerRow, rest)
        self.others = Gtk.Expander(visible=False, margin_start=6)
        self.other_rows = KeptRows(_('Sessions'), WorkerRow, lambda: self.others)
        self.more = words_label('dim-label')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.other_rows)
        box.append(self.more)
        self.others.set_child(box)
        for child in (title, self.at_work, self.others):
            self.append(child)

    def draw(self, plan: dict) -> None:
        groups: dict = {True: [], False: []}
        for worker in plan['workers']:
            groups[worker['taskId'] is not None].append((worker['contextId'], (shown_title(worker['title']), worker_words(plan, worker), worker['state'])))
        more = plan['workersMore']
        count = len(groups[False]) + more
        # Translators: a line that opens to the sessions that are to work on a plan and have no run now; {n} is how many there are.
        self.others.set_label(ngettext('{n} not at work', '{n} not at work', count).format(n=count))
        if not count:
            handed_on(self.others, self._rest())
        self.others.set_visible(bool(count))
        self.at_work.show(groups[True])
        self.other_rows.show(groups[False])
        said(self.more, _('and {n} more').format(n=more) if more else '')
        if not plan['workers']:
            handed_on(self, self._rest())
        self.set_visible(bool(plan['workers']))


__all__ = ['WorkerList', 'WorkerRow']
