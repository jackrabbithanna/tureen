"""Grouped history, independent expansion, and keyboard title completion.

Under Drafts and Pinned a section has a group for each project the engine names (`sessions/overview`, step 23, WP-434), and under
these the sessions in no project by their kind. A project's group has a heading that is a row of its own (`ProjectHeading`): pressed,
it folds or opens the group, and its + makes a new session there. A libadwaita section's title can do neither, so all these groups
are rows of one section with no title, in the sidebar only while there is one. A folded group's rows stay in their places, unseen.
What is folded is kept with the window's state (`window_state.Folds`), which two windows on one settings store do not follow in each
other. A row is drawn again only where something it shows has changed, for a sidebar is read at every notice. A search has no such
groups: what it finds is listed by its kind, each row with its project."""
from gettext import gettext as _, ngettext
from collections import deque
import time
from gi.repository import Gtk, Adw, Gio, GLib, Gdk, Pango
from ..history import CATEGORIES, SHOWN, display_chat_title
from ..engine.names import SESSION_WAITING, UNREAD_STATES
from .attention import Count, project_words
from .session_state import RowWords, StateMark, place, reveal


ICONS = dict(drafts='tureen-draft-symbolic', pinned='pin-active-symbolic',
             chat='tureen-chats-symbolic', comparison='tureen-comparison-symbolic',
             conversation='tureen-model-conversation-symbolic', decision='tureen-decision-symbolic',
             image='tureen-image-symbolic', agent='tureen-conductor-symbolic')


# How many further sessions of a project's group Show more reads at a time.
FURTHER = 50


class ProjectHeading:
    """The row over a project's group: an arrow that says whether it is folded, the project's name, how many of its sessions
    here wait, while it is folded or some of them are not among its rows, and +."""

    def __init__(self, pressed, new):
        # Something dragged over it does not press it.
        self.item = Adw.SidebarItem(drag_motion_activate=False)
        self.item.pressed, self.drawn = pressed, None
        self.count = Count(SESSION_WAITING)
        self.add = Gtk.Button(icon_name='list-add-symbolic', tooltip_text=_('New Session in Project'), css_classes=['flat'])
        self.add.connect('clicked', lambda *_args: new())
        self.end = Gtk.Box(spacing=6)
        self.end.append(self.count)
        self.end.append(self.add)
        self.words = RowWords(self.end)
        # The row is the sidebar's to make: bold, so that a heading is told from Show more, which has an arrow too.
        self.end.connect('map', lambda end: end.get_ancestor(Gtk.ListBoxRow).add_css_class('heading'))

    def tell(self, name, folded, waiting, unseen):
        """`unseen`: whether some of those that wait are not among its rows, though it be open."""
        drawn = (name, folded, waiting, unseen)
        if drawn == self.drawn:
            return
        self.drawn = drawn
        self.item.set_title(name)
        self.item.set_tooltip(GLib.markup_escape_text(name))  # markup, and the name is the person's
        self.item.set_icon_name('pan-end-symbolic' if folded else 'pan-down-symbolic')
        self.add.update_property([Gtk.AccessibleProperty.DESCRIPTION], [name])
        waits = ngettext('{n} session waits for you', '{n} sessions wait for you', waiting).format(n=waiting)
        self.count.show_number(waiting)
        self.count.set_tooltip_text(waits)
        self.count.set_visible(waiting > 0 and (folded or unseen))
        if not folded and unseen:
            # Translators: a project's group in a sidebar, some of its sessions listed; {waiting} is "2 sessions wait for you", a
            # message of its own.
            self.words.say(_('Not folded, {waiting}').format(waiting=waits))
        elif not folded:
            # Translators: a project's group in a sidebar, its sessions listed. Read out after the project's name.
            self.words.say(_('Not folded'))
        elif not waiting:
            # Translators: a project's group in a sidebar, its sessions out of sight. Read out after the project's name.
            self.words.say(_('Folded'))
        else:
            # Translators: a project's group in a sidebar; {waiting} is "2 sessions wait for you", a message of its own.
            self.words.say(_('Folded, {waiting}').format(waiting=waits))


class HistorySidebar:
    """The sidebar of one window section, listing that section's drafts and sessions."""

    def __init__(self, window, section):
        self.window, self.sidebar = window, section.sidebar
        self.section_widgets = section
        self.kinds, self.modes = section.kind.kinds, section.kind.modes
        self.categories = ('drafts', 'pinned', *self.kinds)
        self.empty_title = section.empty_title
        self.context = window.context
        self.chat_rows = {}
        self.draft_rows = {}
        self.sections, self.footers = {}, {}
        self.browse_expanded, self.search_expanded = set(), set()
        # The projects' groups: their one section, and by the project's id the heading, how many sessions wait and whether some of
        # them are not among its rows, the row Show more, and how many sessions it was asked to show, where more than the first five.
        self.projects = Adw.SidebarSection()
        self.headings, self.waiting, self.mores, self.further = {}, {}, {}, {}
        self.folded = set()  # the projects folded here, read once a draw
        self.names = None  # the projects' names as they were last drawn
        self.generation = 0
        self.search_source = self.render_source = None
        self.pending = False
        self._inflight = 0
        self._needs_reload = False
        self.due = False  # whether sessions or runs moved while the section was not shown
        self.closed = False
        self._suggestions = []
        self._suggestion_query = ''
        self._dismissed_query = None
        self._preedit = False
        self.placeholder = self.sidebar.get_placeholder()
        self.search = Gtk.SearchEntry(placeholder_text=section.search_placeholder, margin_start=6, margin_end=6)
        self.search.connect('changed', self._query_changed)
        self.search.connect('stop-search', lambda *a: self.search.set_text(''))
        self.search.connect('unrealize', self._unrealize)
        self.search.get_delegate().connect('preedit-changed', lambda widget, text: setattr(self, '_preedit', bool(text)))
        self.sidebar.get_parent().add_top_bar(self.search)
        self.focus = Gtk.EventControllerFocus()
        self.focus.connect('enter', lambda *a: self._show_suggestions())
        self.focus.connect('leave', lambda *a: self.popover.popdown())
        self.search.add_controller(self.focus)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._key_pressed)
        self.search.add_controller(keys)
        self.keys = keys
        self.suggestion_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                           activate_on_single_click=True, focusable=False)
        self.suggestion_list.update_property([Gtk.AccessibleProperty.LABEL], [_('Search suggestions')])
        self.suggestion_list.connect('row-activated', self._complete)
        self.popover = Gtk.Popover(autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM,
            child=Gtk.ScrolledWindow(child=self.suggestion_list, hscrollbar_policy=Gtk.PolicyType.NEVER,
                max_content_height=280, propagate_natural_height=True))
        titles = dict(zip(CATEGORIES, (_('Drafts'), _('Pinned'), _('Recent chats'), _('Recent comparisons'),
                  _('Recent model conversations'), _('Recent decisions'), _('Recent images'), _('Recent agent runs'))))
        attrs = dict(zip(CATEGORIES[2:], ('recent_chats_section', 'recent_comparisons_section',
                 'recent_model_conversations_section', 'recent_decisions_section', 'recent_images_section',
                 'recent_agent_runs_section')))
        if section.name == 'chats':
            # Each section has its own drafts and pinned groups; the window names the chats one.
            attrs.update(drafts='drafts_section', pinned='pinned_section')
        for key in self.categories:
            section = Adw.SidebarSection(title=titles[key])
            self.sidebar.append(section)
            self.sections[key] = section
            if key in attrs:
                setattr(window, attrs[key], section)
            footer = Adw.SidebarItem(title=_('Show more'), icon_name='pan-down-symbolic')
            footer.category_toggle = key
            self.footers[key] = footer

    @property
    def expanded(self):
        return self.search_expanded if self.search.get_text().strip() else self.browse_expanded

    def invalidate(self):
        self.generation += 1
        for name in ('search_source', 'render_source'):
            source = getattr(self, name)
            if source is not None:
                GLib.source_remove(source)
                setattr(self, name, None)

    def _unrealize(self, *args):
        self.invalidate()
        self._needs_reload = False
        self.popover.popdown()
        if self.popover.get_parent():
            self.popover.unparent()

    def _query_changed(self, *args):
        self.invalidate()
        self.pending = True
        self.search_expanded.clear()
        self._dismissed_query = None
        self.popover.popdown()
        self._suggestions = []
        self.search_source = GLib.timeout_add(150, self.reload)

    def toggle(self, key):
        if key in self.expanded:
            self.expanded.remove(key)
        else:
            self.expanded.add(key)
        self._footer_label(key)
        self.reload()

    def _footer_label(self, key):
        self._label(self.footers[key], self.sections[key].get_title(), key in self.expanded)

    @staticmethod
    def _label(footer, group, expanded):
        footer.set_title(_('Show less') if expanded else _('Show more'))
        footer.set_icon_name('pan-up-symbolic' if expanded else 'pan-down-symbolic')
        footer.set_tooltip(GLib.markup_escape_text(group + ' · ' + footer.get_title()))

    # The projects' groups.

    def _name(self, project_id):
        """A project's name, and that it is archived; empty for one made just now, until its notice brings its name."""
        project = self.context.directory.project(project_id) if project_id is not None else None
        return project_words(project) if project is not None else ''

    def _names(self):
        return {project['id']: self._name(project['id']) for project in self.context.directory.projects}

    def fold(self, project_id):
        """The project's heading was pressed: its group is folded, or opened again."""
        folded = project_id not in self.folded
        (self.folded.add if folded else self.folded.discard)(project_id)
        self.window.folds.fold(self.section_widgets.name, project_id, folded,
                               [*self.headings, *(project['id'] for project in self.context.directory.projects)])
        self._tell_heading(project_id)
        for item in self.chat_rows.values():
            if item.group == project_id:
                reveal(item, not folded, item.end)
        if project_id in self.mores:
            self.mores[project_id].set_visible(not folded)
        self.window.on_tab_switched(self.section_widgets)
        if not folded and project_id in self.further:
            self.reload()  # a folded group's further sessions are not read

    def show_more(self, project_id):
        """The last row of a project's group was pressed: a page more of its sessions, or once all are there the first five."""
        if self.mores[project_id].whole:
            self.further.pop(project_id, None)
        else:
            self.further[project_id] = self.further.get(project_id, 0) + FURTHER
        self.reload()

    def _new(self, project_id):
        if self.section_widgets.split_view.get_collapsed():
            self.section_widgets.split_view.set_show_sidebar(False)
        self.window.new_in_project(self.modes[0], project_id)

    def _tell_heading(self, project_id):
        self.headings[project_id].tell(self._name(project_id), project_id in self.folded, *self.waiting[project_id])

    def projects_moved(self):
        """The projects were read again: one may have another name, or be archived or active again. Nothing where all are
        as they were drawn: they are read after each burst of notices while the Projects section is shown."""
        names = self._names()
        if names == self.names:
            return
        self.names = names
        for project_id in self.headings:
            self._tell_heading(project_id)
        for item in (*self.chat_rows.values(), *self.draft_rows.values()):
            self._say_project(item)
        self.moved()

    def _pages(self, engine, project_id, wanted):
        """The first `wanted` sessions of a project's group, and whether there are more, in pages."""
        rows, cursor = [], None
        while len(rows) < wanted:
            page = engine.list_sessions({'projectId': project_id, 'kinds': list(self.kinds), 'pinned': False, 'limit': FURTHER,
                                         **({'cursor': cursor} if cursor is not None else {})})
            rows += page['sessions']
            cursor = page.get('nextCursor')
            if cursor is None:
                break
        return rows, cursor is not None

    def _read(self, engine, asked, further):
        result = engine.sessions_overview(asked)
        for group in result['projects']:
            if group['more'] and group['projectId'] in further:
                group['sessions'], group['more'] = self._pages(engine, group['projectId'], further[group['projectId']])
        # A session that moved between two of these reads is in one place.
        seen = {row['contextId'] for section in result['sections'] if section['name'] != 'drafts' for row in section['items']}
        for group in result['projects']:
            rows, group['sessions'] = group['sessions'], []
            for row in rows:
                if row['contextId'] not in seen:
                    seen.add(row['contextId'])
                    group['sessions'].append(row)
        return result

    def _project_jobs(self, groups, query):
        """What draws the projects' groups, one after the other in their one section."""
        there = {group['projectId'] for group in groups}
        if not query.strip():  # a search has no groups, and leaves each as far expanded as it was
            self.further = {project_id: wanted for project_id, wanted in self.further.items() if project_id in there}
        for project_id in [each for each in self.headings if each not in there]:
            yield lambda project_id=project_id: self._remove_group(project_id)
        if groups:
            yield lambda: self._show_projects(True)
        at = 0
        for group in groups:
            project_id, rows = group['projectId'], group['sessions']
            yield lambda group=group, at=at: self._put_heading(group, at)
            for position, row in enumerate(rows, at + 1):
                yield lambda row=row, position=position, project_id=project_id: self._upsert(row['kind'], row, position, query,
                                                                                            project_id)
            at += len(rows) + 1
            footed = group['more'] or len(rows) > SHOWN
            yield lambda group=group, at=at, footed=footed: self._put_more(group, at, footed)
            at += footed

    def _show_projects(self, shown):
        if shown and self.projects.get_sidebar() is None:
            self.sidebar.insert(self.projects, 2)  # under Drafts and Pinned
        elif not shown and self.projects.get_sidebar() is not None:
            self.sidebar.remove(self.projects)

    def _remove_group(self, project_id):
        self._remove(self.mores, project_id)
        heading = self.headings.pop(project_id)
        self.waiting.pop(project_id)
        heading.item.get_section().remove(heading.item)

    def _put_heading(self, group, position):
        project_id = group['projectId']
        shown = sum(row['state'] == SESSION_WAITING for row in group['sessions'])
        self.waiting[project_id] = group['waiting'], group['waiting'] > shown
        heading = self.headings.get(project_id)
        if heading is None:
            heading = self.headings[project_id] = ProjectHeading(lambda: self.fold(project_id), lambda: self._new(project_id))
        self._tell_heading(project_id)
        if heading.item.get_section() is None or heading.item.get_section_index() != position:
            place(heading.item, self.projects, position, heading.end)

    def _put_more(self, group, position, shown):
        project_id = group['projectId']
        if not shown:
            self._remove(self.mores, project_id)
            return
        more = self.mores.get(project_id)
        if more is None:
            more = self.mores[project_id] = Adw.SidebarItem(drag_motion_activate=False)
            more.pressed = lambda: self.show_more(project_id)
        more.whole = not group['more']
        drawn = self._name(project_id), more.whole
        if getattr(more, 'drawn', None) != drawn:
            more.drawn = drawn
            self._label(more, *drawn)
        more.set_visible(project_id not in self.folded)
        if more.get_section() is None or more.get_section_index() != position:
            place(more, self.projects, position, None)

    def moved(self):
        """Sessions or runs moved (`WindowLink`, once for a burst of notices): read again now where the section is the one shown,
        else as it is shown (`shown`), for four runs at work move often and a sidebar nobody sees costs as much to draw."""
        self.due = True
        if self.window.visible_section() is self.section_widgets:
            self.shown()

    def shown(self):
        """The section is shown: what moved meanwhile is read."""
        if self.due:
            self.reload()

    def reload(self):
        self.due = False
        self.invalidate()
        if self.closed or self.window._allow_close or self.window._shutting_down:
            return False
        if getattr(self.context.services.control, 'closed', False):
            return False  # a reload at the window's teardown, its workers already shut down
        generation = self.generation
        query, expanded = self.search.get_text(), set(self.expanded)
        self.pending = True
        if self._inflight >= 2:
            self._needs_reload = True
            return False
        self._needs_reload = False
        self._inflight += 1
        self.folded = self.window.folds.folded(self.section_widgets.name)
        further = {project_id: wanted for project_id, wanted in self.further.items() if project_id not in self.folded}
        engine = self.window.context.engine
        asked = {'query': query, 'expanded': sorted(expanded), 'kinds': list(self.kinds), 'modes': list(self.modes)}
        def read():
            try:
                result, error = self._read(engine, asked, further), None
            except Exception as exc:
                result, error = None, str(exc)
            GLib.idle_add(deliver, result, error)
        def deliver(result, error):
            self._inflight -= 1
            if self._needs_reload:
                self.reload()
            if generation != self.generation or self.closed or self.window._allow_close or self.window._shutting_down:
                return False
            if error:
                self.pending = False
                from .feedback import toast
                toast(self.window, error)
                return False
            self._apply(result, query, expanded, generation)
            return False
        self.context.services.control.submit(read)
        return False

    def _apply(self, result, query, expanded, generation):
        self.placeholder.set_title(_('No matching conversations') if query.strip() else self.empty_title)
        self._set_suggestions(result['suggestions'], query)
        sections = {section['name']: section for section in result['sections']}
        groups = {key: section['items'] for key, section in sections.items()}
        wanted_chats = {row['contextId'] for key, rows in groups.items() if key != 'drafts' for row in rows}
        wanted_chats |= {row['contextId'] for group in result['projects'] for row in group['sessions']}
        wanted_drafts = {row['id'] for row in groups['drafts']}
        self.names = self._names()
        jobs = deque()
        for id in list(self.chat_rows):
            if id not in wanted_chats:
                jobs.append(lambda id=id: self.remove_chat(id))
        for id in list(self.draft_rows):
            if id not in wanted_drafts:
                jobs.append(lambda id=id: self._remove(self.draft_rows, id))
        for key in self.categories:
            if key == self.kinds[0]:  # after Drafts and Pinned
                jobs.extend(self._project_jobs(result['projects'], query))
            for position, row in enumerate(groups[key]):
                jobs.append(lambda key=key, row=row, position=position: self._upsert(key, row, position, query))
            jobs.append(lambda key=key: self._place_footer(key, bool(groups[key]) and
                (key in expanded or sections[key]['more'])))
        if not result['projects']:  # once the rows that leave the groups are in their places, and the focus with them
            jobs.append(lambda: self._show_projects(False))
        # AdwSidebar virtualizes rows. Batch item/menu construction as well so
        # expanding a large archive does not block streaming or keyboard input.
        def drain():
            if generation != self.generation or self.closed:
                return False
            started = time.monotonic()
            while jobs and time.monotonic() - started < .006:
                jobs.popleft()()
            self.window.on_tab_switched(self.section_widgets)
            if jobs:
                return True
            self.render_source = None
            self.pending = False
            return False
        self.render_source = GLib.idle_add(drain)

    def _place_footer(self, key, visible):
        footer = self.footers[key]
        section = self.sections[key]
        self._footer_label(key)
        if footer.get_section():
            footer.get_section().remove(footer)
        if visible:
            section.append(footer)

    def _say_project(self, item):
        """A row's second line and its tooltip: in Pinned and in a search the session's project, and what the search found."""
        found = item.snippet if item.match_uid else None
        project = self._name(item.project_id) if item.says_project else ''
        item.set_subtitle(' · '.join(each for each in (project, found) if each) or None)
        # A sidebar item's tooltip is markup; a title, a name and a snippet are the user's or a model's words.
        item.set_tooltip(GLib.markup_escape_text('\n'.join(each for each in (item.snippet or item.get_title(), project) if each)))

    def _upsert(self, key, row, position, query, group=None):
        """Put a session's or a draft's row at its place in the group `key`, or in that of the project `group`."""
        rows = self.draft_rows if key == 'drafts' else self.chat_rows
        id = row['id'] if key == 'drafts' else row['contextId']
        item = rows.get(id)
        if item is None:
            item = Adw.SidebarItem(icon_name=ICONS[key])
            rows[id] = item
            if key == 'drafts':
                item.draft_id = id
                item.chat_id = row.get('contextId')
                item.is_pinned = False
                item.mode = row['mode']
            else:
                item.chat_id = id
                item.actions_menu = Gio.Menu()
                item.actions_button = Gtk.MenuButton(icon_name='view-more-symbolic',
                    menu_model=item.actions_menu, tooltip_text=_('Chat actions'), css_classes=['flat'])
                item.mark = StateMark()
                item.words = RowWords(item.mark)
                item.end = Gtk.Box(spacing=6)
                for part in (item.mark, item.actions_button):
                    item.end.append(part)
        state = None
        if key != 'drafts':
            # What came of a run whose tab is in view is read, though the engine may not have been told so yet.
            state = row['state']
            if state in UNREAD_STATES and id == self.window.session_in_view():
                state = None
                self.window.see_session()
        section = self.sections[key] if group is None else self.projects
        hidden, says_project = group in self.folded, bool(query.strip()) or key == 'pinned'
        drawn = (key, group, hidden, says_project and self._name(row['projectId']), state,
                 *(row.get(name) for name in ('title', 'isPinned', 'projectId', 'matchId', 'snippet')))
        placed = item.get_section() == section and item.get_section_index() == position
        if placed and drawn == getattr(item, 'drawn', None) and item.get_visible() != hidden:
            return
        item.drawn = drawn
        if key != 'drafts':
            pinned = row['isPinned']
            if not hasattr(item, 'is_pinned') or pinned != item.is_pinned:
                item.is_pinned = pinned
                self.window._fill_history_menu(item.actions_menu, item)
            item.words.say(item.mark.show_state(state))
        item.project_id = row['projectId']
        item.group = group
        item.match_uid = row.get('matchId')
        item.set_title((row['title'] or _('Draft')) if key == 'drafts' else display_chat_title(row['title']))
        item.snippet, item.says_project = row.get('snippet'), says_project
        self._say_project(item)
        item.set_icon_name(ICONS[key])
        suffix = item.end if key != 'drafts' else None
        if hidden:
            reveal(item, False, suffix)  # before it is placed, so that no row of it is seen
        if not placed:
            place(item, section, position, suffix)
        if not hidden:
            reveal(item, True, suffix)

    @staticmethod
    def _remove(rows, id):
        item = rows.pop(id, None)
        if item and item.get_section():
            item.get_section().remove(item)

    def remove_chat(self, id):
        self._remove(self.chat_rows, id)

    def _set_suggestions(self, suggestions, query):
        self._suggestions, self._suggestion_query = suggestions, query
        self.suggestion_list.remove_all()
        for suggestion in suggestions:
            row = Gtk.ListBoxRow(focusable=False)
            row.title = suggestion['title']
            content = Gtk.Box(spacing=8, margin_start=8, margin_end=8, margin_top=8, margin_bottom=8)
            kind = suggestion['kind']
            content.append(Gtk.Image(icon_name=ICONS['pinned' if suggestion['isPinned'] and kind != 'drafts' else kind]))
            content.append(Gtk.Label(label=row.title, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=24, hexpand=True))
            row.set_child(content)
            row.set_tooltip_text(row.title)
            self.suggestion_list.append(row)
        self.suggestion_list.unselect_all()
        self._show_suggestions()

    def _show_suggestions(self):
        query = self.search.get_text()
        if (self._suggestions and self._suggestion_query == query and self._dismissed_query != query
                and self.search.get_mapped() and self.focus.contains_focus() and not self.window._shutting_down):
            if not self.popover.get_parent():
                self.popover.set_parent(self.search)
            self.popover.set_size_request(max(180, self.search.get_width()), -1)
            self.popover.popup()
        else:
            self.popover.popdown()

    def _complete(self, listbox, row):
        if row is None:
            return
        self.search.set_text(row.title)
        self.search.set_position(-1)
        self._dismissed_query = row.title
        self.popover.popdown()
        self.search.grab_focus()
        self.reload()

    def _key_pressed(self, controller, keyval, keycode, state):
        if self._preedit:
            return False
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK):
            return False
        if keyval == Gdk.KEY_Escape and self.popover.get_visible():
            self._dismissed_query = self.search.get_text()
            self.popover.popdown()
            return True
        if not self._suggestions or self._suggestion_query != self.search.get_text():
            return False
        row = self.suggestion_list.get_selected_row()
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            self._dismissed_query = None
            self._show_suggestions()
            index = row.get_index() if row else (-1 if keyval == Gdk.KEY_Down else len(self._suggestions))
            index = max(0, min(len(self._suggestions) - 1, index + (1 if keyval == Gdk.KEY_Down else -1)))
            self.suggestion_list.select_row(self.suggestion_list.get_row_at_index(index))
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab) and row and self.popover.get_visible():
            self._complete(self.suggestion_list, row)
            return True
        return False
