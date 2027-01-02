"""Link to a Plan… (step 25, WP-471a): a dialog of the editor of a project plan (`plan_editor`) that puts a link into the text, so that nobody has to know a plan's number or how a heading is named in a link.

**The plans** are all of the project's, by their names, those marked as finished last and said to be; where there are more than `SEARCHED`, with a field that looks for one. Under them stand the headings of the
one chosen, **The Whole Plan** first: of its newest version, read as it is chosen; of the plan that is being written, those of the text as it is now, which a link into it is read with. Of two headings with the
same words each says where it stands (`plan_sections.titles`).

`insert(number, section, words)` is given what was chosen: the plan's number, the name of the section, None for the whole plan, and the words of a link where none are selected. Every name and every heading is
another's text, shown as plain text with nothing in it hidden."""
from gettext import gettext as _
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from gi.repository import Adw, Gtk

from ..plan_sections import titles
from .plan_comment_list import emptied
from .timeline import plain, visible_line
from .writing_in_place import said, words_label

log = logging.getLogger(__name__)

# Of how many plans one is looked for by its name.
SEARCHED = 10

# A section, as it is chosen: its name, None for the whole plan; what its row says; and its heading's own words.
Choices = List[Tuple[Optional[str], str, str]]


class PlanLinkDialog(Adw.Dialog):
    """See the module. `plan` is the one that is written, `own` its headings in the text, each (its level, its words, its name)."""

    def __init__(self, engine: Any, call: Callable, plan: dict, own: List[tuple], insert: Callable[[int, Optional[str], str], None]) -> None:
        super().__init__(title=_('Link to a Plan'), content_width=460, content_height=560)
        self.engine, self.call, self.plan, self.insert = engine, call, plan, insert
        self.closed = False
        self._given: Optional[tuple] = None  # what was chosen, put in as the dialog has closed and the keyboard's focus is the window's again
        self.plans: List[dict] = []  # as they are listed
        self.chosen: Optional[dict] = None
        self.sections: Dict[str, Choices] = {plan['id']: self._choices([{'level': level, 'words': words, 'name': name} for level, words, name in own])}  # by the plan's id, as they were read
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda _button: self.close())
        self.insert_button = Gtk.Button(label=_('Insert'), css_classes=['suggested-action'], sensitive=False)
        self.insert_button.connect('clicked', lambda _button: self._insert())
        header.pack_start(self.cancel_button)
        header.pack_end(self.insert_button)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search Plans'), visible=False)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search Plans')])
        self.search.connect('search-changed', lambda _entry: self._look_for())
        self.listed = self._list(_('Plans'))
        self.listed.connect('row-selected', lambda _box, row: self._choose(row.plan if row is not None else None))
        self.listed.set_filter_func(lambda row: self._meant(row.plan))
        # Translators: under the plans of a project: what of the one chosen a link leads to.
        self.title_of = words_label('caption-heading')
        self.headings = self._list(_('Contents'))
        self.headings.set_activate_on_single_click(False)  # one press chooses it
        self.headings.connect('row-activated', lambda _box, _row: self._insert())
        self.notice = words_label(accessible_role=Gtk.AccessibleRole.STATUS)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        for child in (self.search, self._scrolled(self.listed), self.title_of, self._scrolled(self.headings), self.notice):
            box.append(child)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.insert_button)
        self.connect('closed', lambda *_args: self._closed())
        self.say(_('Loading…'))
        self.call(lambda: self.engine.list_project_plans({'projectId': plan['projectId']})['plans'], self._read)

    @staticmethod
    def _list(name: str) -> Gtk.ListBox:
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, css_classes=['navigation-sidebar'])
        rows.update_property([Gtk.AccessibleProperty.LABEL], [name])
        return rows

    @staticmethod
    def _scrolled(rows: Gtk.ListBox) -> Gtk.Widget:
        return Gtk.ScrolledWindow(child=rows, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame'], min_content_height=96)

    @staticmethod
    def _row(words: str) -> Gtk.ListBoxRow:
        label = words_label()
        said(label, words)
        return Gtk.ListBoxRow(child=label)

    @staticmethod
    def _choices(sections: List[dict]) -> Choices:
        words = {each['name']: each['words'] for each in sections if each['level']}
        return [(name, visible_line(title), words[name]) for name, title in titles(sections)]

    def say(self, words: str) -> None:
        said(self.notice, plain(words))

    def _read(self, plans: Any, error: Any) -> None:
        if self.closed:
            return
        if error is not None:
            log.info('The plans to link to could not be listed: %s', error)
            self.say(str(error) or _('Error occurred.'))
            return
        self.say('')
        self.plans = sorted(plans, key=lambda each: (each['finishedAt'] is not None, each['name'].casefold()))
        self.search.set_visible(len(plans) > SEARCHED)
        for each in self.plans:
            name = visible_line(each['name'])
            # Translators: a plan of a project in a list, one that the person has marked as finished.
            row = self._row(name if each['finishedAt'] is None else _('{name} (finished)').format(name=name))
            row.plan = each
            self.listed.append(row)
        first = self.listed.get_row_at_index(0)
        if first is not None:
            self.listed.select_row(first)
        (self.search if self.search.get_visible() else first or self.cancel_button).grab_focus()

    def _meant(self, plan: dict) -> bool:
        return self.search.get_text().strip().casefold() in visible_line(plan['name']).casefold()

    def _look_for(self) -> None:
        """The plans whose name has what is looked for; the one chosen stays so where it is one of them, else the first is."""
        self.listed.invalidate_filter()
        found = [row for row in (self.listed.get_row_at_index(index) for index in range(len(self.plans))) if self._meant(row.plan)]
        self.say('' if found else _('No plan has this name.'))
        if self.listed.get_selected_row() not in found:
            self.listed.select_row(found[0] if found else None)

    def _choose(self, plan: Optional[dict]) -> None:
        """A plan: its headings are read, where they are not."""
        self.chosen = plan
        if plan is None or plan['id'] in self.sections:
            self._draw()
            return
        self._draw()

        def done(found: Any, error: Any) -> None:
            if self.closed:
                return
            if error is not None:
                log.info('The headings of plan %s could not be read: %s', plan['id'], error)
            else:
                self.sections[plan['id']] = self._choices(found['sections'] if found is not None else [])
            if self.chosen is plan:
                self._draw()
                if error is not None:
                    self.say(str(error) or _('Error occurred.'))
        self.call(lambda: self.engine.project_plan_version({'id': plan['id']}), done)

    def _draw(self) -> None:
        emptied(self.headings, self.listed)
        plan = self.chosen
        said(self.title_of, visible_line(plan['name']) if plan is not None else '')
        self.insert_button.set_sensitive(plan is not None)
        if plan is None:
            return
        # Translators: the first of what a link to a plan can lead to, before its headings.
        for name, title, words in [(None, _('The Whole Plan'), ''), *self.sections.get(plan['id'], [])]:
            row = self._row(title)
            row.section, row.words = name, words
            self.headings.append(row)
        self.headings.select_row(self.headings.get_row_at_index(0))

    def _insert(self) -> None:
        plan, row = self.chosen, self.headings.get_selected_row()
        if plan is None or row is None or self.closed:
            return
        name = visible_line(plan['name'])
        self._given = plan['number'], row.section, name if row.section is None else f'{name}: {visible_line(row.words)}'
        self.close()

    def _closed(self) -> None:
        self.closed = True
        given, self._given = self._given, None
        if given is not None:
            self.insert(*given)


__all__ = ['SEARCHED', 'PlanLinkDialog']
