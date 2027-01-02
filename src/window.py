# window.py
#
# Copyright 2025 Jackrabbithanna
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

from gettext import gettext as _
import logging
import time
from datetime import datetime, timezone
from gi.repository import Adw, Gtk, Gio, GLib, Gdk, GObject
from collections import ChainMap
from . import diagram_block
from .drafts import read_draft, writing
from .engine.errors import InvalidParamsError, SessionNotFoundError
from .history import display_chat_title, is_activity, is_listed
from .host_manager import HostManagerDialog
from .model_manager import ModelManagerDialog
from .preferences import PreferencesDialog
from .settings_descriptors import MEMORY_PAGE

log = logging.getLogger(__name__)
# How long a quit waits for the calls asked of the engine (a read of a server is not waited for), and for the runs
# Stop and Quit stops.
QUIT_SECONDS = 10.0
STOP_SECONDS = 15.0
# How long the desktop has to give the window the width asked for before that is read, in milliseconds.
WIDTH_MS = 500
# What a window may be on the desktop in which its width is not its own.
HELD = (Gdk.ToplevelState.MAXIMIZED | Gdk.ToplevelState.FULLSCREEN | Gdk.ToplevelState.TILED
        | Gdk.ToplevelState.TOP_TILED | Gdk.ToplevelState.RIGHT_TILED | Gdk.ToplevelState.BOTTOM_TILED
        | Gdk.ToplevelState.LEFT_TILED)
# How long the question at Quit waits to hear which runs end with the window.
ENDING_SECONDS = 2.0


def tab_session(session, match_uid=None):
    """A listed session's record (`sessions/get`) as its tab opens it, with the message a search found."""
    return dict(id=session['contextId'], kind=session['kind'], title=session['title'],
                is_pinned=session['isPinned'], settings=session['settings'], match_uid=match_uid,
                project_id=session['projectId'])


def delete_question(title, confirmed):
    """The question a session's delete asks first, the history's and the Activity window's: `confirmed()` once
    Delete is chosen. Its title, or the word for one, names it."""
    dialog = Adw.AlertDialog(heading=_('Delete Conversation?'),
                             body=_('Permanently delete “{0}” and its messages?').format(title or _('Conversation')))
    dialog.add_response('cancel', _('Cancel'))
    dialog.add_response('delete', _('Delete'))
    dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response('cancel')
    dialog.set_close_response('cancel')
    dialog.connect('response', lambda d, choice: confirmed() if choice == 'delete' else None)
    return dialog


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/window.ui')
class TureenWindow(Adw.ApplicationWindow):
    __gtype_name__ = 'TureenWindow'

    header = Gtk.Template.Child()
    section_stack = Gtk.Template.Child()
    narrow = Gtk.Template.Child()

    def __init__(self, context, **kwargs):
        super().__init__(**kwargs)
        content = self.get_content()
        self.set_content(None)
        self.toast_overlay = Adw.ToastOverlay(child=content)
        self.set_content(self.toast_overlay)
        icon_theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        icon_theme.add_resource_path('/io/github/jackrabbithanna/Tureen/icons')
        # The window's engine and what it holds of it (`window_context`): a client of the daemon, which closing
        # the window lets go of.
        self.context = context
        diagram_block.tell(context.engine)
        # What waits for the person and what works, in every section: a button beside the menu.
        from .widgets.attention import Attention
        self.attention = Attention(self.context)
        self.header.pack_end(self.attention)
        self.narrow.add_setter(self.attention, 'narrow', True)
        # Projects is the first title in the header, and a view of its own, with no tabs. Nothing goes to a section by its
        # number: each is shown by its name, so that one put before the others moves nothing.
        from .widgets.projects_view import ICON as PROJECTS_ICON, ProjectsView
        self.projects_view = ProjectsView(self.context)
        self.projects_view.page.new_session = self.new_in_project
        self.projects_view.page.use_in_chat = self.use_in_project
        self.projects_view.page.new_agent = self.new_agent_on_plan
        self.projects_view.page.show_plan = lambda session_id: self.open_session(session_id, 'plan')
        self.projects_view.page.show_rules = self.show_project_rules
        self.section_stack.add_titled_with_icon(self.projects_view, 'projects', _('Projects'), PROJECTS_ICON)
        self.narrow.add_setter(self.projects_view.split, 'collapsed', True)
        # Chats, decisions, images and agents each have a section: its own sidebar and tabs.
        from .widgets.workspace_section import KINDS, WorkspaceSection
        self.sections = {}
        for kind in KINDS:
            section = WorkspaceSection(kind)
            self.sections[kind.name] = section
            self.section_stack.add_titled_with_icon(section.split_view, kind.name, section.title, kind.icon)
            self.narrow.add_setter(section.split_view, 'collapsed', True)
        chats = self.sections['chats']
        self.section_stack.set_visible_child_name(chats.name)  # the first added is shown until then, and Tureen opens on Chats
        # The chats section, by the names the window had before there were several.
        self.tab_view, self.history_sidebar, self.split_view = chats.tab_view, chats.sidebar, chats.split_view
        self._allow_close = False
        self._restore_state()
        from .widgets.knowledge_view import KnowledgeView
        self.knowledge_view = KnowledgeView(self.context)
        self.section_stack.add_titled_with_icon(self.knowledge_view, 'knowledge', _('Knowledge'), 'folder-documents-symbolic')
        self.context.directory.connect('knowledge', self._knowledge_changed)
        self.context.directory.connect('hosts', self.on_hosts_changed)
        self.context.directory.connect('projects', self._projects_changed)
        self.context.directory.connect('storage', self._storage_noticed)
        self._shutting_down = False
        self._seeing = 0  # the idle `see_session` asked for
        self._stop_runs = False
        self._runs_question = None
        # The quit: since when it waits for the calls asked, whether it is certain (nothing more to save), the runs
        # it asked to stop, and the user's Quit Anyway when what is unsaved cannot be saved.
        self._waited_since = 0.0
        self._certain = False
        self._stopped_runs = []
        self._quit_anyway = False
        # A write the engine's store could not make, told by its notice or read as the window attached: every later
        # one waits for Retry, which asks the engine to make them and waits for its answer.
        self._store_error = None
        self._store_retrying = False
        self._store_retries = 0  # how many times Retry has asked the engine: a notice read across one is stale
        # Whether a quit has asked the engine if a write is held: None not yet, False asking, True none is.
        self._store_asked = None
        self._drafts_flushed = False
        self._save_error_dialog = None
        # Writes that failed, made again on Retry: drafts (open tabs' and closed ones'), and the history's calls.
        self._failed_drafts = set()
        self._failed_calls = []
        self.model_managers = []
        self.preferences = None
        # The Skill Manager, while it is open: one at a time.
        self.skill_manager = None
        self._skill_lane = None  # what its imports are read on, kept over its closing (`skill_import.ImportLane`)
        # The Activity window, while it is open: one at a time.
        self.activity = None
        # The windows of projects' plans and diagrams that are open (WP-469), one for each.
        from .widgets.project_windows import ProjectWindows
        self.project_windows = ProjectWindows(self)
        from .widgets.history_sidebar import HistorySidebar
        self._sidebar_menu = Gio.Menu()
        for section in self.sections.values():
            section.history = HistorySidebar(self, section)
            section.sidebar.set_menu_model(self._sidebar_menu)
            section.sidebar.connect('setup-menu', self._setup_sidebar_menu)
            section.sidebar.connect('activated', self.on_history_activated)
            section.tab_view.connect('notify::selected-page', lambda *args, s=section: self.on_tab_switched(s))
            section.tab_view.connect('notify::selected-page', lambda *args: self.see_session())
            section.tab_view.connect('close-page', self._on_close_page)
        # The recipes, under the Agents section's history, and the saved agents above them (WP-272).
        from .widgets.recipe_list import RecipeList
        from .widgets.agent_list import AgentList
        self.recipes = RecipeList(self, self.sections['agents'])
        self.saved_agents = AgentList(self, self.sections['agents'], self.recipes.section)
        # Every section's rows, for the actions on a session wherever it is listed.
        self.chat_rows = ChainMap(*(section.history.chat_rows for section in self.sections.values()))
        self.draft_rows = ChainMap(*(section.history.draft_rows for section in self.sections.values()))
        self.history = chats.history
        self.history_search = self.history.search
        # Moving a session or a draft to a project, from its row's menu and from its tab.
        from .widgets.session_moves import Moves
        self.moves = Moves(self)
        self._setup_actions()
        self.connect('close-request', self.on_close_request)
        self.load_css()
        from .window_link import WindowLink
        from .window_notices import WindowNotices
        # The desktop's notifications of runs that wait or end, told by the link of each run that moves.
        self.notices = WindowNotices(self)
        # Another client's changes to the sessions, and a lost connection to the engine.
        self.link = WindowLink(self)
        # The settings file's imports that wait for a window (step 9, WP-229): offered as the window opens, becomes
        # active, attaches again or is told of one.
        from .widgets.import_confirm import SettingsImports
        self.imports = SettingsImports(self.context, self)
        self.imports.read(offer=True)
        self.load_history_sidebar()
        self.attention.moved()
        self.new_chat_tab()

    def _restore_state(self):
        """Open at the saved size and keep it saved. The sections' sidebars are one to the user: shown or
        hidden together, and only while the window is wide; a narrow window hiding them is not the user's choice."""
        from .widgets.side_pane import PaneState
        from .window_state import PANE_KEYS, WIDTH_KEY, WINDOW_KEYS, Folds, PaneRoom, window_settings
        self.settings = window_settings()
        self.folds = Folds(self.settings)  # the projects' groups folded in the sidebars
        # The side pane of the tabs that have one: what they share, and what the window has widened by for it.
        self.pane_state, self.pane_room = PaneState(), PaneRoom()
        if self.settings is not None:
            # GTK keeps the default size as the size the window has when it is not maximized.
            for key, name in WINDOW_KEYS:
                self.settings.bind(key, self, name, Gio.SettingsBindFlags.DEFAULT)
            self.set_property('default-width', self.settings.get_int(WIDTH_KEY))
            for key, name in PANE_KEYS:
                self.settings.bind(key, self.pane_state, name, Gio.SettingsBindFlags.DEFAULT)
        self._reading_width = self._laid_width = 0
        self._was_free = self._free()
        self.connect('notify::default-width', self._width_moved)
        self.connect('unmap', lambda *args: self._read_width())
        self.pane_state.connect('notify::open', self._pane_moved)
        self.section_stack.connect('notify::visible-child-name', self._pane_moved)
        self.section_stack.connect('notify::visible-child-name', lambda *args: self._section_shown())
        for section in self.sections.values():
            section.tab_view.connect('notify::selected-page', self._pane_moved)
            section.tab_view.connect('notify::n-pages', self._pane_moved)
        for name in ('maximized', 'fullscreened'):
            self.connect(f'notify::{name}', self._state_moved)
        self.connect('realize', self._realized)
        self._sidebar_shown = self.settings.get_boolean('sidebar-shown') if self.settings is not None else True
        for section in self.sections.values():
            # Pinned, so that the split view never shows or hides its sidebar on its own when it collapses.
            section.split_view.set_pin_sidebar(True)
            section.split_view.connect('notify::show-sidebar', self._sidebar_toggled)
            section.split_view.connect('notify::collapsed', lambda *args: self._place_sidebars())
        self._place_sidebars()

    def _place_sidebars(self):
        for section in self.sections.values():
            section.split_view.set_show_sidebar(self._sidebar_shown and not section.split_view.get_collapsed())

    def _sidebar_toggled(self, split_view, pspec):
        # Over a collapsed window the sidebar is an overlay, opened and closed for the moment.
        shown = split_view.get_show_sidebar()
        if split_view.get_collapsed() or shown == self._sidebar_shown:
            return
        self._sidebar_shown = shown
        if self.settings is not None:
            self.settings.set_boolean('sidebar-shown', shown)
        self._place_sidebars()

    # The window's width and the side pane (step 22, WP-412): it widens by the pane's width as the pane comes into view,
    # gives that back as it closes, and stays as wide in another section. `PaneRoom` has the figures.

    def side_pane(self):
        """The side pane of the tab in view, or None where the tab has none."""
        section = self.visible_section()
        page = section.tab_view.get_selected_page() if section is not None else None
        return getattr(page.get_child(), 'side', None) if page else None

    def toggle_side_pane(self):
        side = self.side_pane()
        if side is not None:
            side.toggle()

    def pane_fits(self, side, name):
        """Whether `side`, its pane closed, is of the tab in view and would have the pane beside the run, opened now at a
        panel, with what the window would widen by for it."""
        if side is not self.side_pane() or not side.get_mapped():
            return False
        width = self.get_default_size()[0]
        return side.fits(name, side.get_width() + self.pane_room.grows(width, self.pane_state.width, self._widest(width)))

    def _free(self):
        """Whether the window's width is its own to change: not maximized, tiled or in full screen."""
        surface = self.get_surface()
        return not (self.is_maximized() or self.is_fullscreen()
                    or surface is not None and surface.get_state() & HELD)

    def _gone(self):
        """Whether the window is closed. A window destroyed may outlive that, and still hear of the settings, which are
        by then another's to write."""
        return self._allow_close or all(window is not self for window in Gtk.Window.list_toplevels())

    def _panes_shown(self):
        """Whether a tab, in view or not, has its pane open."""
        return any(getattr(tab, 'side', None) is not None and tab.side.shown for tab in self.tabs())

    def _widest(self, width):
        """How wide the window may become for the pane: as wide as the screen; no wider than it is, `width`, where the
        width is not its own or its sidebar is folded away, which widening would bring back."""
        from .window_state import NARROW
        if not self._free() or width <= Adw.LengthUnit.to_px(Adw.LengthUnit.SP, NARROW, self.get_settings()):
            return width
        surface = self.get_surface()
        monitor = self.get_display().get_monitor_at_surface(surface) if surface is not None else None
        return monitor.get_geometry().width if monitor is not None else GLib.MAXINT

    def _pane_moved(self, *args):
        """The pane opened or closed, a tab or a section shown or a tab closed: the window is widened for a pane that comes
        into view, where its width is its own at that moment (one opened while it is maximized, tiled or in full screen
        does not widen it later); and what that took is given back once the pane is closed, or the last tab that shows
        one is, which leaves the pane open for the next. Closed while the window was not free, it is given back when it
        is again."""
        if self._gone():
            return
        width, height = self.get_default_size()
        if self.pane_state.open and not (self.pane_room.open and not self._panes_shown()):
            side = self.side_pane()
            if self.pane_room.open or side is None or not side.shown:
                return
            asked = self.pane_room.opened(width, self.pane_state.width, self._widest(width))
        elif self.pane_room.open or self.pane_room.owes and self._free():
            asked = self.pane_room.closed(width, self._free())
        else:
            return
        self._hold_sidebars()
        if asked != width:
            if self._reading_width:
                GLib.source_remove(self._reading_width)
            self._reading_width = GLib.timeout_add(WIDTH_MS, self._read_width)
            self.set_default_size(asked, height)
            if not self.get_mapped():
                self._read_width()  # there is nobody to give it another
        self._save_width()

    def _hold_sidebars(self):
        """While the pane is open the sidebars keep the width they have without it, which is a share of the window's; a
        window that is not free has the width it is given, none before it is first laid out (`_laid_out`)."""
        from .widgets.workspace_section import SIDEBAR_WIDTHS
        least, most = SIDEBAR_WIDTHS
        width = self.pane_room.without(self.get_default_size()[0]) if self._free() else self.get_width()
        if self.pane_room.open and width > 0:
            share = Adw.LengthUnit.from_px(Adw.LengthUnit.SP, width, self.get_settings()) \
                * self.split_view.get_sidebar_width_fraction()
            least = most = min(most, max(least, share))
        for section in self.sections.values():
            section.split_view.set_min_sidebar_width(least)
            section.split_view.set_max_sidebar_width(most)

    def _read_width(self):
        """What the desktop gave of the width asked for."""
        if self._reading_width:
            GLib.source_remove(self._reading_width)
            self._reading_width = 0
            self.pane_room.settled(self.get_default_size()[0])
            self._save_width()
        return GLib.SOURCE_REMOVE

    def _width_moved(self, *args):
        """The window resized by hand, and not by what it asked for itself (`_read_width`)."""
        if not self._reading_width and self._free() and not self._gone():
            self.pane_room.resized()
            self._save_width()

    def _save_width(self):
        from .window_state import WIDTH_KEY
        width = self.pane_room.without(self.get_default_size()[0])
        if self.settings is not None and not self._gone() and width != self.settings.get_int(WIDTH_KEY):
            self.settings.set_int(WIDTH_KEY, width)

    def _state_moved(self, *args):
        """Maximized, tiled, in full screen, or none of them any more: read once GTK has taken it in."""
        def moved():
            free = self._free()
            if free != self._was_free:
                self._was_free = free
                self._hold_sidebars()
            self._pane_moved()
            return GLib.SOURCE_REMOVE
        GLib.idle_add(moved)

    def _realized(self, *args):
        surface = self.get_surface()
        surface.connect('notify::state', self._state_moved)
        surface.connect('layout', self._laid_out)

    def _laid_out(self, _surface, width, _height):
        """The window has its width, which one that is not free did not know before: its sidebars are held to it."""
        if width != self._laid_width:
            self._laid_width = width
            if not self._free():
                GLib.idle_add(lambda: self._hold_sidebars() or GLib.SOURCE_REMOVE)

    def tabs(self):
        """The tabs of every section."""
        return [tab for section in self.sections.values() for tab in section.tabs()]

    def section_of(self, tab):
        return next((section for section in self.sections.values() if section.holds(tab)), None)

    def visible_section(self):
        """The section shown, or None while Projects or Knowledge is."""
        return self.sections.get(self.section_stack.get_visible_child_name())

    def select_tab(self, tab):
        section = self.section_of(tab)
        self.section_stack.set_visible_child_name(section.name)
        section.tab_view.set_selected_page(section.tab_view.get_page(tab))

    def on_close_request(self, *args):
        if self._allow_close:
            return False
        self.request_shutdown()
        return True

    def request_shutdown(self):
        """Quit. Runs working carry on in the daemon after the window closes (PM7): asked first, with an offer to
        stop them instead; runs waiting for an answer keep waiting, which the question says. Where the engine is
        in process its runs end with it, as they always did. Asked once: a second Ctrl+Q leaves the question open."""
        if self._shutting_down or self._runs_question is not None:
            return
        working, waiting = self.working_runs(), self.waiting_runs()
        if (working or waiting) and self.context.runs_outlive and self.link.lost is None:
            if working and any(host['provider'] == 'chatgpt' for host in self.context.directory.hosts):
                self._ask_what_ends()
            else:
                self._ask_about_runs(working, waiting, ())
            return
        self._shut_down(False)

    def _ask_what_ends(self):
        """Which runs end with this window, for using a ChatGPT plan, only the daemon knows: asked before the question."""
        self._runs_question = asked = object()
        engine = self.context.engine

        def work():
            try:
                found = engine.ending_plans({}, timeout=ENDING_SECONDS)['taskIds']
            except Exception:
                log.warning('Which runs end with the window could not be asked', exc_info=True)
                found = []
            GLib.idle_add(lambda: done(found) and False)

        def done(found):
            if self._runs_question is not asked or self._shutting_down:
                return
            self._runs_question = None
            working, waiting = self.working_runs(), self.waiting_runs()
            if (working or waiting) and self.link.lost is None:
                self._ask_about_runs(working, waiting, found)
            else:
                self._shut_down(False)  # they ended meanwhile
        try:
            self.context.services.control.submit(work)
        except RuntimeError:
            self._runs_question = None
            self._shut_down(False)  # the workers are shut down: the application is going

    def _ask_about_runs(self, working, waiting, ending):
        from .window_link import ask_about_runs
        self._runs_question = ask_about_runs(self, self._shut_down, len(working), bool(waiting),
                                             len(set(ending).intersection(working)))
        self._runs_question.connect('closed', lambda *args: setattr(self, '_runs_question', None))

    def working_runs(self):
        """The runs this window's tabs show working, by their ids. A tab of single responses has none that stays:
        its session goes as it quits."""
        return [task_id for tab in self.tabs() if getattr(tab, 'mode', 'chat') != 'generate'
                for task_id in tab.working_runs()]

    def waiting_runs(self):
        """The runs this window's tabs show waiting for an answer, which wait on, stored, after the window."""
        return [task_id for tab in self.tabs() if getattr(tab, 'mode', 'chat') != 'generate'
                for task_id in getattr(tab, 'waiting_runs', list)()]

    def _shut_down(self, stop_runs):
        if self._shutting_down:
            return
        self._shutting_down = True
        self._stop_runs = stop_runs
        self._store_asked = None
        self._waited_since = time.monotonic()
        if stop_runs:
            self._stopped_runs = self.working_runs()
            self.link.stop_runs(self._stopped_runs)
        for section in self.sections.values():
            section.history.invalidate()
            section.history.popover.popdown()
            section.set_sensitive(False)
        self.attention.hold()
        self.moves.close()
        self.recipes.close()
        self.saved_agents.close()
        for view in (self.projects_view, self.knowledge_view):
            view.set_sensitive(False)
            view.close_dialogs()
        keep_runs = self.context.runs_outlive and not stop_runs
        for tab in self.tabs():
            tab.prepare_shutdown(keep_runs=keep_runs)
        for window in list(Gtk.Window.list_toplevels()):
            parent = window.get_transient_for()
            while parent is not None and parent is not self:
                parent = parent.get_transient_for()
            if parent is self:
                window.close()
        # Manager dialogs cancel their own requests when closed.
        dialogs = self.get_dialogs()
        for dialog in [dialogs.get_item(i) for i in range(dialogs.get_n_items())]:
            if hasattr(dialog, 'requests'):
                dialog.force_close()
        if self.preferences is not None:
            self.preferences.force_close()
        self.imports.close()
        if self.activity is not None:
            self.activity.close()
        self.project_windows.close()
        # Quick ask goes with the application: it deletes its session as it closes, which the quit waits for.
        quick = self._quick()
        if quick is not None:
            quick.close()
        GLib.timeout_add(50, self._poll_shutdown)

    def _quick(self):
        """The application's quick ask window, while it is open."""
        return getattr(self.get_application(), 'quick', None)

    def _calls_made(self):
        """Whether the calls asked of the engine are made, or the quit has waited for them as long as it waits:
        `STOP_SECONDS` while runs are being stopped, `QUIT_SECONDS` otherwise. Reads of a server are not waited for."""
        if self.context.idle and not any(getattr(tab, 'writing', False) for tab in self.tabs()):
            return True
        return time.monotonic() - self._waited_since >= (STOP_SECONDS if self._stop_runs else QUIT_SECONDS)

    def _poll_shutdown(self):
        if not self._shutting_down:
            return False
        if any(self._holds_quit(tab) for tab in self.tabs()) or self._quick() is not None:
            return True
        if self._save_error_dialog is not None or self.link.retrying or self._store_retrying:
            return True
        if not self._certain and not self._calls_made():
            return True
        if self._store_error is not None and not self._quit_anyway:
            self._on_save_error(self._store_error)
            return True
        if self._store_asked is not True and not self._quit_anyway and self.link.lost is None:
            # A write that failed a moment ago may not have been told yet (its notice comes in its own time): the
            # engine is asked before anything of the quit is done, so the failure is said whichever came first.
            if self._store_asked is None:
                self._ask_store()
            return True
        if not self._drafts_flushed:
            for tab in self.tabs():
                tab.draft.flush()
            self._drafts_flushed = True
        # Each draft's writes are calls, answered once stored: the drafts are saved when their lanes are idle.
        drafts = {tab.draft for tab in self.tabs()} | self._failed_drafts | {*self.project_windows.texts.values()}
        # The settings' lane too: what Preferences wrote as it closed is stored before the engine stops.
        if not all(draft.idle for draft in drafts) or writing():
            return True
        # A write that failed holds the quit as a writer's error does, until Retry makes it; a draft written with no
        # connection is one (it failed as it was asked).
        self._failed_drafts = {draft for draft in drafts if draft.failing}
        if (self._failed_drafts or self._failed_calls) and not self._quit_anyway:
            failed = [draft.error for draft in self._failed_drafts if draft.error is not None]
            self._on_save_error(failed[0] if failed else self._failed_calls[0][2])
            return True
        if not self._certain:
            # The quit is certain: a tab of single responses asks for its session to go, on a worker, and the quit
            # waits for that as for any call.
            self._certain = True
            self._waited_since = time.monotonic()
            for tab in self.tabs():
                if hasattr(tab, 'quit_for_certain'):
                    tab.quit_for_certain()
            return True
        if not self._calls_made():
            return True
        if self._stopped_runs and not self.context.idle:
            log.warning('Quitting before the runs asked to stop were stopped; these may still be working: %s',
                        ', '.join(self._stopped_runs))
        self.notices.close()
        self.link.close()
        self.attention.close()
        self.context.close()
        Gio.Settings.sync()
        self._allow_close = True
        self.close()
        return False

    def _holds_quit(self, tab):
        """Whether the quit waits for this tab: for files it reads, and for its run, unless the run is the
        engine's already and carries on after the window."""
        if tab.chat_input.pending_imports:
            return True
        request = tab.request
        if request is None:
            return False
        return not (self.context.runs_outlive and not self._stop_runs and getattr(request, 'task_id', None))

    def _storage_failed(self, message):
        self._store_error = message
        self._on_save_error(message)

    def _storage_noticed(self, _message=None):
        """The engine's notice that its store could not write, or a connection made again that may have missed one.

        A notice and a Retry's answer come by threads of their own, so a notice may be read after the Retry that
        made its write: shown as it came, it would hold the window and the quit for a failure that is over. So the
        engine is asked what stands now, and the answer is dropped if a Retry was on its way or has been asked
        since, whose own answer says what stands."""
        if self._store_retrying or self._allow_close:
            return
        retries, engine = self._store_retries, self.context.engine

        def work():
            try:
                found = engine.get_notices()
            except Exception:
                return  # no connection: a connection made again asks
            GLib.idle_add(lambda: done(found) and False)

        def done(found):
            failed = found.get('storageFailed')
            if failed and retries == self._store_retries and not self._store_retrying:
                self._storage_failed(failed['message'])
        self.context.services.control.submit(work)

    def _ask_store(self):
        self._store_asked = False
        retries, engine = self._store_retries, self.context.engine

        def work():
            try:
                found = engine.get_notices()
            except Exception:
                found = {}  # no answer: the quit goes on as it would have, and a lost connection is said by its own
            GLib.idle_add(lambda: done(found) and False)

        def done(found):
            failed = found.get('storageFailed')
            if retries != self._store_retries or self._store_retrying:
                self._store_asked = None  # a Retry since: asked again once it is answered
            elif failed:
                self._store_asked = None  # asked again after the Retry this leads to
                self._storage_failed(failed['message'])
            else:
                self._store_asked = True
        try:
            self.context.services.control.submit(work)
        except RuntimeError:
            self._store_asked = True  # the workers are shut down: nothing can be asked

    def _retry_storage(self):
        """Ask the engine to make again what its store could not write (whether or not this window was told it
        failed), and wait for its answer: written, failed again (said), or still writing (asked again)."""
        self._store_error = None
        self._store_retrying = True
        self._store_retries += 1
        self._store_asked = None
        engine = self.context.engine

        def work():
            try:
                found = engine.retry_storage()
            except Exception as exc:
                found = {'written': False, 'message': str(exc) or type(exc).__name__}
            GLib.idle_add(lambda: done(found) and False)

        def done(found):
            self._store_retrying = False
            if found.get('message'):
                self._storage_failed(found['message'])
            elif not found.get('written') and self._shutting_down:
                self._retry_storage()  # still writing: the quit waits on
        self.context.services.control.submit(work)

    def _retry_writes(self):
        self._retry_storage()
        calls, self._failed_calls = self._failed_calls, []
        for call, then, _error in calls:
            self._in_worker(call, then)
        for draft in list(self._failed_drafts):
            draft.retry()

    def _unsaved(self):
        """What quitting now would lose, said plainly."""
        drafts = {draft for draft in self._failed_drafts if draft.failing}
        drafts |= {tab.draft for tab in self.tabs() if tab.draft.dirty or tab.draft.failing}
        lines = [_('Drafts not saved: {0}').format(len(drafts)),
                 _('Changes not stored: {0}').format(len(self._failed_calls) + (self._store_error is not None))]
        return '\n'.join(lines)

    def _on_save_error(self, error):
        if self._save_error_dialog is not None or self._allow_close:
            return
        lost = self.link.lost is not None
        body = _('Your unsaved changes are kept in memory. Retry saving before quitting.') + '\n\n' + str(error)
        if lost:
            body += '\n\n' + _('There is no connection to Tureen’s background service, so it is not known whether '
                                'runs are still working. Retry reconnects first.')
        offer_quit = lost and self._shutting_down and self.link.failed_once
        if offer_quit:
            body += '\n\n' + _('Quitting anyway loses them:') + '\n' + self._unsaved()
        dialog = Adw.AlertDialog(heading=_('Changes could not be saved'), body=body)
        self._save_error_dialog = dialog
        dialog.add_response('keep', _('Keep Open'))
        if offer_quit:
            dialog.add_response('quit', _('Quit Anyway'))
            dialog.set_response_appearance('quit', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.add_response('retry', _('Retry'))
        dialog.set_default_response('retry')
        dialog.set_close_response('keep')

        def response(dialog, choice):
            self._save_error_dialog = None
            if choice == 'retry':
                if self.link.lost is not None:
                    # Attached again once, at most `window_link.RETRY_SECONDS`; the writes are made after it.
                    self.link.attach_once(lambda attached: self._retry_writes() if attached else None)
                else:
                    self._retry_writes()
            elif choice == 'quit':
                self._quit_anyway = True
            elif self._shutting_down:
                self._shutting_down = self._stop_runs = self._certain = False
                self._drafts_flushed = False
                self._stopped_runs = []
                for section in self.sections.values():
                    section.set_sensitive(True)
                for view in (self.projects_view, self.knowledge_view):
                    view.set_sensitive(True)
                # What moved while the quit was under way was not read: a run that came to wait tells it once.
                self.attention.release()
                self.load_history_sidebar()
                for tab in self.tabs():
                    if not tab.closing:
                        if hasattr(tab, 'cancel_shutdown'):
                            tab.cancel_shutdown()
                        tab.on_host_changed()
        dialog.connect('response', response)
        dialog.present(self)

    def _setup_actions(self):
        actions = [('new_tab', lambda *args: self.new_tab()),
                   ('new_comparison', lambda *args: self.new_comparison_tab()),
                   ('new_model_conversation', lambda *args: self.new_model_conversation_tab()),
                   ('new_decision', lambda *args: self.new_decision_tab()),
                   ('new_image', lambda *args: self.new_image_tab()),
                   ('new_agent', lambda *args: self.new_agent_tab()),
                   ('new_chat_tab', lambda *args: self.new_chat_tab()),
                   ('clear_history', self.on_clear_history),
                   ('manage_hosts', self.on_manage_hosts),
                   ('manage_models', self.on_manage_models),
                   ('skill_manager', lambda *args: self.show_skill_manager()),
                   ('preferences', self.show_preferences),
                   ('memory', self.show_memory),
                   ('own_instructions', self.show_own_instructions),
                   ('activity', lambda *args: self.show_activity()),
                   ('close_tab', self.close_selected_tab),
                   ('next_tab', lambda *args: self._in_section(lambda s: s.tab_view.select_next_page())),
                   ('previous_tab', lambda *args: self._in_section(lambda s: s.tab_view.select_previous_page())),
                   ('toggle_sidebar', lambda *args: self._in_section(
                       lambda s: s.split_view.set_show_sidebar(not s.split_view.get_show_sidebar()))),
                   ('toggle_side_pane', lambda *args: self.toggle_side_pane())]
        for name, callback in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda action, param, cb=callback: cb(action, param) if not self._shutting_down else None)
            self.add_action(action)
        for name, callback in [('history_pin', self.pin_chat), ('history_rename', self.rename_chat), ('history_delete', self.delete_chat), ('history_export_json', lambda id: self.export_chat(id, 'json')), ('history_export_md', lambda id: self.export_chat(id, 'markdown')),
                               ('history_move', lambda id: self.moves.choose(self.moves.of_session(id))),
                               ('draft_move', lambda id: self.moves.choose(self.moves.of_draft(id))),
                               ('draft_open', self.open_draft), ('draft_discard', self.discard_draft),
                               ('new_agent_from', lambda agent_id: self.new_agent_tab(agent_id)),
                               ('folder_settings', self.show_folder), ('server_settings', self.show_server),
                               ('server_tools', lambda server_id: self.show_server(server_id, tools=True))]:
            action = Gio.SimpleAction.new(name, GLib.VariantType.new('s'))
            action.connect('activate', lambda a, p, cb=callback: cb(p.get_string()) if not self._shutting_down else None)
            self.add_action(action)
        from .widgets.timeline import SET_CONTEXT_SIZE_TYPE
        action = Gio.SimpleAction.new('context_size', GLib.VariantType.new(SET_CONTEXT_SIZE_TYPE))
        action.connect('activate', lambda a, p: self.show_context_size(*p.unpack()) if not self._shutting_down else None)
        self.add_action(action)

    def _in_section(self, act):
        section = self.visible_section()
        if section is not None:
            act(section)

    def load_css(self):
        # Adw.Application loads style.css from its resource base path at startup.
        # Windows created without it (tests, layout tools) load the stylesheet here.
        if isinstance(self.get_application(), Adw.Application):
            return
        provider = Gtk.CssProvider()
        provider.load_from_resource('/io/github/jackrabbithanna/Tureen/style.css')
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def on_clear_history(self, *args):
        dialog = Adw.AlertDialog(heading=_('Clear chat history'), body=_('Are you sure you want to delete all chat history?'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete history'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        def response(dialog, choice):
            if choice == 'delete' and not self._shutting_down:
                self.clear_history()
        dialog.connect('response', response)
        dialog.present(self)

    def clear_history(self):
        """Delete every saved conversation and close the tabs that show one."""
        for tab in self.tabs():
            # Every tab with a session: chats, comparisons, model conversations, decisions, images and agent runs.
            if tab.strategy.chat_id is not None:
                self.close_tab(tab, delete=True)
        engine = self.context.engine
        # The sessions made by now, and none made after, such as the new chat below. Each is deleted by the engine,
        # which stops its runs first.
        until = datetime.fromtimestamp(time.time(), timezone.utc).isoformat(timespec='microseconds')
        def clear():
            try:
                engine.delete_all_sessions({'until': until.replace('+00:00', 'Z')})
            except Exception:
                log.exception('The history could not be cleared')
            GLib.idle_add(self._history_changed)
        self.context.services.control.submit(clear)
        shown = self.section_stack.get_visible_child_name()
        self.new_chat_tab()
        # The new chat waits in Chats; the section the user was in stays shown.
        self.section_stack.set_visible_child_name(shown)

    def on_manage_hosts(self, *args):
        dialog = HostManagerDialog(self.context)
        dialog.present(self)

    def show_preferences(self, *args):
        """Open Preferences, or return the one already open."""
        if self.preferences is None:
            self.preferences = PreferencesDialog(self.context,
                                                 shortcut=getattr(self.get_application(), 'global_shortcut', None),
                                                 imports=self.imports)
            self.preferences.connect('closed', self._forget_preferences)
            self.preferences.present(self)
        return self.preferences

    def show_memory(self, *args):
        """Preferences at the page of the notes agents keep (a run's head, in the Activity window too)."""
        self.present()
        dialog = self.show_preferences()
        dialog.set_visible_page_name(MEMORY_PAGE.id)
        return dialog

    def show_own_instructions(self, *args):
        """Preferences at Your Instructions (an agent tab's Instructions panel)."""
        self.present()
        dialog = self.show_preferences()
        dialog.show_own_instructions()
        return dialog

    def show_folder(self, folder_id):
        """Preferences at the page of a granted folder (an agent tab's Folder Settings…), or at the list of them where
        it is no longer granted."""
        self.present()
        dialog = self.show_preferences()
        dialog.show_folder(folder_id)
        return dialog

    def show_server(self, server_id, tools=False):
        """Preferences at the page of an outside MCP server (Server Settings… on the step of a start that failed), or at the
        list of them where it was removed; with `tools` (When to Ask… on a question), at its tools."""
        self.present()
        dialog = self.show_preferences()
        dialog.show_server(server_id, **({'tools': True} if tools else {}))
        return dialog

    def show_project_rules(self, project_id):
        """Preferences at a project's approval rules (the project's page)."""
        self.present()
        dialog = self.show_preferences()
        dialog.show_project_rules(project_id)
        return dialog

    def show_skill_manager(self):
        """Open the Skill Manager, or present the one open, its list read again. Returns it."""
        if self.skill_manager is None:
            from .widgets.skill_import import ImportLane
            from .widgets.skill_manager import SkillManager
            if self._skill_lane is None:
                self._skill_lane = ImportLane()
            self.skill_manager = SkillManager(self.context, self._skill_lane)
            self.skill_manager.connect('closed', self._forget_skill_manager)
        self.skill_manager.present(self)
        self.skill_manager.read()
        return self.skill_manager

    def _forget_skill_manager(self, dialog):
        if self.skill_manager is dialog:
            self.skill_manager = None

    def show_activity(self, session_id=None):
        """Open the Activity window, or present the one open; with `session_id`, on that session's page. Returns
        it."""
        if self.activity is None:
            from .activity_window import ActivityWindow
            self.activity = ActivityWindow(self)
        self.activity.present()
        if session_id is not None:
            self.activity.open_session(session_id)
        return self.activity

    def show_plan(self, plan_id, version=None, section=None, task=None):
        """Open the window of a project's plan, or present the one open, at a `version` of its document and the heading named `section`, or at a `task`, by its number. Returns it."""
        return self.project_windows.show_plan(plan_id, version, section, task)

    def show_project_diagram(self, where, name, version=None):
        """The same of a project's diagram: `where` is its `projectId`, or its `id`."""
        return self.project_windows.show_diagram(where, name, version)

    def _forget_preferences(self, dialog):
        if self.preferences is dialog:
            self.preferences = None

    def on_manage_models(self, *args):
        dialog = ModelManagerDialog(self.context)
        self.model_managers.append(dialog)
        dialog.connect('closed', lambda *args: self._forget_manager(dialog))
        dialog.present(self)
        return dialog

    def show_context_size(self, host_id, model, offered=0):
        """Manage Models at `model` on the host `host_id`, its context size's row focused, `offered` typed into it where it
        is not 0 (a refused request's notice, `timeline.RefusedNotice`): the manager open, or a new one. Returns it."""
        self.present()  # pressed in the Activity window, too
        if self.model_managers:
            manager = self.model_managers[-1]
            manager.present(self)
        else:
            manager = self.on_manage_models()
        manager.show_context_size(host_id, model, offered or None)
        return manager

    def _forget_manager(self, dialog):
        if dialog in self.model_managers:
            self.model_managers.remove(dialog)
        return False

    def _knowledge_changed(self):
        for manager in self.model_managers:
            manager.update_unload_buttons()

    def on_hosts_changed(self):
        """The directory's hosts changed: by this window's host manager or Preferences, or by another client. The
        host managers follow the directory themselves."""
        for tab in self.tabs():
            tab.update_hosts()
        for manager in self.model_managers:
            manager.update_hosts()
        if self.preferences is not None:
            self.preferences.hosts_changed()
        self.knowledge_view.refresh()

    def _add_tab(self, tab, project_id=None):
        """Show a tab; a new one in the project `project_id`, which its first message makes its session in."""
        if project_id is not None:
            tab.project.put(project_id)
        from .widgets.workspace_section import section_name
        section = self.sections[section_name(getattr(tab, 'mode', 'chat'))]
        self.section_stack.set_visible_child_name(section.name)
        side = getattr(tab, 'side', None)
        if side is not None:
            self.pane_state.share(side)
            side.connect('notify::shown', self._pane_moved)
        page = section.tab_view.append(tab)
        tab.bind_property('title', page, 'title', GObject.BindingFlags.SYNC_CREATE)
        icons = dict(chat='network-server-symbolic', decision='tureen-decision-symbolic',
                     image='tureen-image-symbolic', agent='tureen-conductor-symbolic')
        page.set_icon(Gio.ThemedIcon.new(icons.get(tab.mode, 'edit-find-symbolic')))
        def request_changed(*args):
            page.set_loading(tab.request is not None)
            for manager in self.model_managers:
                manager.update_unload_buttons()
        tab.connect('request-changed', request_changed)
        tab.draft.failed = self._draft_failed
        tab.connect('chat-updated', self.on_chat_updated)
        section.tab_view.set_selected_page(page)
        return tab

    def new_comparison_tab(self, project_id=None):
        from .widgets.comparison_view import ComparisonTab
        return self._add_tab(ComparisonTab(self.context, self.context.engine), project_id)

    def new_model_conversation_tab(self, project_id=None):
        from .widgets.model_conversation_view import ModelConversationTab
        return self._add_tab(ModelConversationTab(self.context, self.context.engine), project_id)

    def new_decision_tab(self, project_id=None):
        from .widgets.decision_view import DecisionTab
        return self._add_tab(DecisionTab(self.context, self.context.engine), project_id)

    def new_image_tab(self, project_id=None):
        from .widgets.image_view import ImageTab
        return self._add_tab(ImageTab(self.context, self.context.engine), project_id)

    def new_agent_tab(self, agent_id=None, project_id=None):
        """A new Agents tab; with `agent_id`, the saved agent's settings chosen in it (WP-272)."""
        from .widgets.agent_view import AgentTab
        return self._add_tab(AgentTab(self.context, self.context.engine, agent=agent_id), project_id)

    def new_tab(self):
        from .widgets.chat_view import GenerateTab
        return self._add_tab(GenerateTab(self.context, self.context.engine))

    def new_chat_tab(self, project_id=None):
        from .widgets.chat_view import ChatTab
        return self._add_tab(ChatTab(self.context, self.context.engine), project_id)

    def new_in_project(self, mode, project_id):
        """A new tab of this mode in a project: New on its page, New Session in Project in a tab, and + on its heading in a
        sidebar. It takes the project's defaults as it opens, which no other way to a tab does (`widgets.project_defaults`)."""
        tab = {'chat': self.new_chat_tab, 'comparison': self.new_comparison_tab, 'conversation': self.new_model_conversation_tab,
         'decision': self.new_decision_tab, 'image': self.new_image_tab, 'agent': self.new_agent_tab}[mode](
             project_id=project_id)
        tab.project.giving.begin(project_id)
        return tab

    def new_agent_on_plan(self, plan, work, text, task=None, comments=()):
        """A new agent's tab of the project of this `plan` (`projectPlans/get`), as New makes one there, to work on it: for this `work`, as the calls say it (`planWork`), with the `task` of it as the person was shown
        it, and the message `text` written out, where that is made of the person's `comments` on the plan with the ids of those. Nothing is sent. Where a tab opened for the same has not been touched, that one is shown. This window comes to the front."""
        begun = plan['id'], work, text
        tab = next((tab for tab in self.sections['agents'].tabs() if getattr(tab, 'begun_with', None) == begun and tab.untouched()), None)
        if tab is not None:
            tab.carries(comments)
            self.select_tab(tab)
        else:
            tab = self.new_in_project('agent', plan['projectId'])
            tab.begin_on(plan, work, text, task, comments)
        self.present()
        return tab

    def use_in_project(self, project_id, collection):
        """A new chat of a project that answers from this collection alone: Use in Chat on the project's page. It takes the project's
        defaults as any new chat of it does; they hold no sources, so neither waits for the other."""
        from .widgets.knowledge_common import collection_options
        tab = self.new_in_project('chat', project_id)
        tab.editor.use_collections(collection_options(collection))
        tab.chat_input.entry.grab_focus()
        return tab

    def open_project(self, project_id):
        """The Projects section at a project's page."""
        self.section_stack.set_visible_child_name('projects')
        self.projects_view.open_project(project_id)

    def open_chat_tab(self, chat_data):
        for tab in self.tabs():
            if getattr(tab.strategy, 'chat_id', None) == chat_data['id']:
                self.select_tab(tab)
                return tab
        if chat_data.get('kind') == 'comparison':
            from .widgets.comparison_view import ComparisonTab
            return self._add_tab(ComparisonTab(self.context, self.context.engine, saved=chat_data))
        if chat_data.get('kind') == 'conversation':
            from .widgets.model_conversation_view import ModelConversationTab
            return self._add_tab(ModelConversationTab(self.context, self.context.engine, saved=chat_data))
        if chat_data.get('kind') == 'decision':
            from .widgets.decision_view import DecisionTab
            return self._add_tab(DecisionTab(self.context, self.context.engine, saved=chat_data))
        if chat_data.get('kind') == 'image':
            from .widgets.image_view import ImageTab
            return self._add_tab(ImageTab(self.context, self.context.engine, saved=chat_data))
        if chat_data.get('kind') == 'agent':
            from .widgets.agent_view import AgentTab
            return self._add_tab(AgentTab(self.context, self.context.engine, saved=chat_data))
        from .widgets.chat_view import ChatTab
        return self._add_tab(ChatTab(self.context, self.context.engine, saved=chat_data))

    def _history_changed(self):
        self.load_history_sidebar()
        return False

    def load_history_sidebar(self):
        """Reload every section's sidebar."""
        for section in self.sections.values():
            section.history.reload()
        return False

    def sidebars_moved(self):
        """Sessions or runs moved: the sidebar in view is read again, each other as its section is shown."""
        for section in self.sections.values():
            section.history.moved()

    def _projects_changed(self):
        """The projects were read again: the sidebars have their names, and a group for each that is active."""
        if not self._gone():
            for section in self.sections.values():
                section.history.projects_moved()

    def _fill_history_menu(self, menu, item):
        menu.remove_all()
        for label, action in [(_('Unpin Chat') if item.is_pinned else _('Pin Chat'), 'history_pin'),
                              (_('Rename Chat'), 'history_rename'), (_('Move to Project…'), 'history_move'),
                              (_('Export Markdown'), 'history_export_md'),
                              (_('Export JSON'), 'history_export_json'), (_('Delete Chat'), 'history_delete')]:
            entry = Gio.MenuItem.new(label, None)
            entry.set_action_and_target_value('win.' + action, GLib.Variant('s', item.chat_id))
            menu.append_item(entry)

    def _setup_sidebar_menu(self, sidebar, item):
        self._sidebar_menu.remove_all()
        if item is None or hasattr(item, 'category_toggle') or hasattr(item, 'pressed'):
            return
        if hasattr(item, 'recipe_id'):
            self.recipes.menu(item.recipe_id, self._sidebar_menu)
        elif hasattr(item, 'agent_id'):
            self.saved_agents.menu(item.agent_id, self._sidebar_menu)
        elif hasattr(item, 'draft_id'):
            moves = [(_('Move to Project…'), 'draft_move')] if item.mode != 'generate' else []  # whose tab is in no project
            for label, action in [(_('Continue'), 'draft_open'), *moves, (_('Discard Draft'), 'draft_discard')]:
                entry = Gio.MenuItem.new(label, None)
                entry.set_action_and_target_value('win.' + action, GLib.Variant('s', item.draft_id))
                self._sidebar_menu.append_item(entry)
        else:
            self._fill_history_menu(self._sidebar_menu, item)

    def open_draft(self, draft_id):
        self._open_history_item(self.draft_rows.get(draft_id))

    def discard_draft(self, draft_id):
        opened = [tab for tab in self.tabs() if tab.draft.id == draft_id]
        for tab in opened:
            tab.discard_draft()
            # On the tab's own lane: after what its discard saves (a round's typed results), as on the writer before.
            tab.draft.delete(draft_id, then=self.load_history_sidebar)
        if not opened:
            engine = self.context.engine
            self._in_worker(lambda: engine.delete_draft({'id': draft_id}), self.load_history_sidebar)

    def _draft_failed(self, draft, error):
        """A draft's write failed: kept, and said, as a writer's error is; made again without asking when the
        connection was lost, once the window has attached again."""
        self._failed_drafts.add(draft)
        if not self.link.connection_lost(error):
            self._on_save_error(error)

    # A text written for a project's plan that could not be kept (`widgets.plan_keeping`) is held and made again as a draft is.
    text_failed = _draft_failed

    def _in_worker(self, call, then=None):
        """Make a call on a worker, and `then()` on the main loop once it is made. A refusal (the session is gone)
        is logged; any other failure is said as a writer's error is, and the call made again on Retry."""
        def work():
            try:
                call()
            except (SessionNotFoundError, InvalidParamsError):
                log.warning('A call of the history was refused', exc_info=True)
                return
            except Exception as exc:
                GLib.idle_add(lambda exc=exc: failed(exc) and False)
                return
            if then is not None:
                GLib.idle_add(lambda: then() and False)

        def failed(error):
            self._failed_calls.append((call, then, error))
            if not self.link.connection_lost(error):
                self._on_save_error(error)
        self.context.services.control.submit(work)

    def _remove_history_item(self, chat_id):
        for section in self.sections.values():
            section.history.remove_chat(chat_id)

    def _listing(self, item):
        """The section whose sidebar lists this row."""
        return next((section for section in self.sections.values()
                     if item in section.history.chat_rows.values() or item in section.history.draft_rows.values()
                     or item in section.history.footers.values()), self.sections['chats'])

    def on_history_activated(self, sidebar, index):
        self._open_history_item(sidebar.get_item(index))

    def _open_history_item(self, item):
        if item is None:
            return
        if hasattr(item, 'pressed'):  # a project's heading, or the last row of its group
            item.pressed()
            return
        if hasattr(item, 'recipe_id'):
            # A recipe's row runs it, in an Agents tab of its own.
            agents = self.sections['agents']
            if agents.split_view.get_collapsed():
                agents.split_view.set_show_sidebar(False)
            self.recipes.run(item.recipe_id)
            return
        if hasattr(item, 'agent_id'):
            # A saved agent's row opens a new Agents tab with it chosen.
            agents = self.sections['agents']
            if agents.split_view.get_collapsed():
                agents.split_view.set_show_sidebar(False)
            self.new_agent_tab(item.agent_id)
            return
        section = self._listing(item)
        if hasattr(item, 'category_toggle'):
            section.history.toggle(item.category_toggle)
            return
        section.history.popover.popdown()
        if section.split_view.get_collapsed():
            section.split_view.set_show_sidebar(False)
        if hasattr(item, 'draft_id'):
            for tab in self.tabs():
                if tab.draft.id == item.draft_id and not tab.closing:
                    self.select_tab(tab)
                    return
        def read():
            draft = read_draft(self.context.engine, item.draft_id) if hasattr(item, 'draft_id') else None
            chat = self._read_session(item.chat_id, getattr(item, 'match_uid', None)) if item.chat_id else None
            GLib.idle_add(deliver, chat, draft)
        def deliver(chat, draft):
            if self._shutting_down:
                return False
            if chat:
                tab = self.open_chat_tab(chat)
                if draft:
                    tab.restore_draft(draft)
                if getattr(item, 'match_uid', None):
                    tab.show_message(item.match_uid)
            elif draft:
                for tab in self.tabs():
                    if tab.draft.id == draft['id']:
                        self.select_tab(tab)
                        return False
                if draft['mode'] == 'comparison':
                    from .widgets.comparison_view import ComparisonTab
                    self._add_tab(ComparisonTab(self.context, self.context.engine, draft=draft))
                elif draft['mode'] == 'conversation':
                    from .widgets.model_conversation_view import ModelConversationTab
                    self._add_tab(ModelConversationTab(self.context, self.context.engine, draft=draft))
                elif draft['mode'] == 'decision':
                    from .widgets.decision_view import DecisionTab
                    self._add_tab(DecisionTab(self.context, self.context.engine, draft=draft))
                elif draft['mode'] == 'image':
                    from .widgets.image_view import ImageTab
                    self._add_tab(ImageTab(self.context, self.context.engine, draft=draft))
                elif draft['mode'] == 'agent':
                    from .widgets.agent_view import AgentTab
                    self._add_tab(AgentTab(self.context, self.context.engine, draft=draft))
                else:
                    from .widgets.chat_view import ChatTab
                    self._add_tab(ChatTab(self.context, self.context.engine, draft=draft,
                                          mode='generate' if draft['mode'] == 'generate' else 'chat'))
                if draft.get('left') is not None:
                    next(tab for tab in self.tabs() if tab.draft.id == draft['id']).project.giving.opened(draft['left'])
            return False
        self.context.services.control.submit(read)

    def _read_session(self, chat_id, match_uid=None):
        """A listed session as its tab opens it, with the message a search found, or None if there is none. Runs off
        the main thread."""
        session = self.context.engine.get_session({'contextId': chat_id})
        return tab_session(session, match_uid) if is_listed(session) else None

    def open_session(self, chat_id, panel=None):
        """Open a stored session of any kind by its id, or select its tab if it is open: the one way a link, a
        notification's Open and the `open-session` action show a session, and all they can do. A session there is
        none of is said in a toast, and one a command made is shown in the Activity window (`_activity_session`). `panel`: which panel of an agent's side
        pane is shown with it, where its tab has that one."""
        def read():
            GLib.idle_add(deliver, self.context.engine.get_session({'contextId': chat_id}))
        def deliver(session):
            if self._shutting_down:
                return False
            if session is None:
                self.say(_('This session does not exist'))
            elif is_activity(session):
                self._activity_session(session)
            elif is_listed(session):
                side = getattr(self.open_chat_tab(tab_session(session)), 'side', None)
                if panel is not None and side is not None and panel in side.buttons:
                    side.show_panel(panel)
            else:
                self.say(_('This session cannot be opened'))
            return False
        self.context.services.control.submit(read)

    def _activity_session(self, session):
        """A session of the activity record's, a command's: the Activity window opens on it."""
        self.show_activity(session['contextId'])

    def say(self, words):
        """A toast of plain words."""
        self.toast_overlay.add_toast(Adw.Toast(title=words, use_markup=False))

    def open_files(self, files, chat=None):
        """Files the desktop handed over (`Gio.File`, GApplication's `Open`), read and decided off the main loop
        (`open_files`): the images attach to one new chat, or to `chat`, the chat a window that started for them
        shows, as attaching them there by hand does; the documents are asked about, all in one question
        (`_ask_documents`). What is not opened is said in one toast, each file by its name; with no image, no tab is
        opened until the question is answered. Nothing is sent."""
        from . import open_files
        from .image_files import texture

        def read():
            opened = open_files.read_all(files, decode=texture)
            GLib.idle_add(deliver, opened)

        def deliver(opened):
            if self._shutting_down:
                return False
            images = [entry.data for entry in opened if entry.kind == open_files.IMAGE]
            target = chat
            if images:
                target = self._chat_for(chat)
                target.chat_input.attach_pasted(images)
            refused = open_files.refusals(opened)
            if refused:
                self.say(refused)
            documents = [entry for entry in opened if entry.kind in open_files.DOCUMENTS]
            if documents:
                self._ask_documents(documents, target)
            return False
        self.context.services.control.submit(read)

    def _chat_for(self, chat):
        """`chat` if it is still open, else a new chat; selected."""
        tab = chat if chat is not None and chat in self.tabs() and not chat.closing else self.new_chat_tab()
        self.select_tab(tab)
        return tab

    def _ask_documents(self, documents, chat=None):
        """Ask what to do with documents opened (`open_files.Opened`), all in one question: attach the text ones to
        `chat` or a new chat (`_attach_texts`), import them all into a collection by the library's own Add Files,
        which is opened with them in it, or nothing (Cancel)."""
        from . import open_files
        names = ', '.join(entry.name for entry in documents[:3]) + (', …' if len(documents) > 3 else '')
        texts = [entry for entry in documents if entry.kind == open_files.TEXT]
        pdfs = [entry for entry in documents if entry.kind == open_files.PDF]
        heading = _('Open “{0}”?').format(documents[0].name) if len(documents) == 1 else _('Open Documents?')
        words = [] if len(documents) == 1 else [_('{0} documents: {1}').format(len(documents), names)]
        if texts:
            words.append(_('Attach puts the text into a new chat without sending it. Import adds to a collection.'))
        if pdfs:
            words.append(_('A PDF can only be imported into a collection.'))
        dialog = Adw.AlertDialog(heading=heading, body='\n\n'.join(words))
        dialog.add_response('cancel', _('Cancel'))
        if texts:
            dialog.add_response('attach', _('Attach to a New Chat'))
        dialog.add_response('import', _('Import into a Collection…'))
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def response(dialog, choice):
            if self._shutting_down:
                return
            if choice == 'attach':
                self._attach_texts(texts, chat)
                if pdfs:
                    self.say('\n'.join(_('“{0}” is a PDF, which can only be imported; it was not attached.').format(
                        entry.name) for entry in pdfs))
            elif choice == 'import':
                from .widgets.knowledge_import import FileImportDialog
                FileImportDialog(self.context, files=[entry.file for entry in documents]).present(self)
        dialog.connect('response', response)
        dialog.present(self)

    def _attach_texts(self, texts, chat=None):
        """Text files' text into a chat's composer as `tureen chat --file` puts it into a prompt
        (`sent_files.named_text`), a blank line between, after what it holds; the draft is saved as typing saves it.
        Nothing is sent."""
        from .sent_files import named_text
        tab = self._chat_for(chat)
        entry = tab.chat_input.entry
        held = entry.read_draft()
        pieces = [held] if held.strip() else []
        pieces += [named_text(opened.name, opened.data.decode('utf-8')) for opened in texts]
        entry.restore_draft('\n\n'.join(pieces))

    def on_tab_switched(self, section=None):
        """Select, in a section's sidebar, the session its selected tab shows."""
        for section in [section] if section is not None else self.sections.values():
            page = section.tab_view.get_selected_page()
            chat_id = getattr(page.get_child().strategy, 'chat_id', None) if page else None
            item = section.history.chat_rows.get(chat_id)
            # One in a folded group is not seen, and so not chosen.
            section.sidebar.set_selected(item.get_index() if item and item.get_visible() else Gtk.INVALID_LIST_POSITION)

    def session_in_view(self):
        """The session of the tab in view: the one selected in the section shown, whether or not the window has the focus;
        None for none."""
        section = self.visible_section()
        page = section.tab_view.get_selected_page() if section is not None else None
        return getattr(page.get_child().strategy, 'chat_id', None) if page is not None else None

    def _section_shown(self):
        self.see_session()
        section = self.visible_section()
        if section is not None:
            section.history.shown()

    def see_session(self):
        """The tab in view shows its session: what came of its newest run is read (`sessions/seen`, WP-435). Asked as a tab or a
        section is chosen, as a run of the session in view moves, as a tab says what its session is (a first message refused was
        told before the tab knew), as a sidebar leaves out that the session in view is not read, and as the window has attached
        again. Decided once for all that ask, when the main loop is idle: a section is shown before the tab opened in it is
        chosen, and the tab that was chosen there until then is not one the person saw."""
        if not self._seeing and not self._shutting_down:
            self._seeing = GLib.idle_add(self._see_session)

    def _see_session(self):
        self._seeing = 0
        if not self._shutting_down:
            self.mark_seen(self.session_in_view())
        return GLib.SOURCE_REMOVE

    def mark_seen(self, session_id):
        """What came of the session's newest run is read: its tab is in view, or the Activity window shows it."""
        if session_id is None or getattr(self.context.services.control, 'closed', False):
            return
        engine = self.context.engine

        def work():
            try:
                engine.session_seen({'contextId': session_id})
            except Exception:
                log.info('A session was not marked as read', exc_info=True)  # it stays unread, and is asked again
        self.context.services.control.submit(work)

    def on_chat_updated(self, tab, chat_id, title):
        self.update_tab_title(chat_id, title)
        self.see_session()
        section = self.section_of(tab)
        if section is None:
            self.load_history_sidebar()
        else:
            section.history.reload()

    def update_tab_title(self, chat_id, title):
        for tab in self.tabs():
            if getattr(tab.strategy, 'chat_id', None) == chat_id:
                tab.title = display_chat_title(title)

    def export_chat(self, chat_id, format):
        from .export import choose_export
        choose_export(self, self.context.engine, self.context.services.control.submit, chat_id, format)

    def pin_chat(self, chat_id):
        item = self.chat_rows.get(chat_id)
        if item:
            engine, pinned = self.context.engine, not item.is_pinned
            self._in_worker(lambda: engine.update_session({'contextId': chat_id, 'isPinned': pinned}),
                            self.load_history_sidebar)

    def rename_chat(self, chat_id):
        item = self.chat_rows.get(chat_id)
        if not item:
            return
        dialog = Adw.AlertDialog(heading=_('Rename Chat'), body=_('Enter a new title for this chat.'))
        entry = Gtk.Entry(text=item.get_title(), activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')
        def response(dialog, choice):
            title = entry.get_text().strip()
            if choice == 'save' and title and title != item.get_title() and not self._shutting_down:
                def saved():
                    self.update_tab_title(chat_id, title)
                    self.load_history_sidebar()
                engine = self.context.engine
                self._in_worker(lambda: engine.update_session({'contextId': chat_id, 'title': title}), saved)
        dialog.connect('response', response)
        dialog.present(self)

    def delete_chat(self, chat_id):
        item = self.chat_rows.get(chat_id)
        dialog = delete_question(item.get_title() if item else None,
                                 lambda: self._delete_chat_confirmed(chat_id) if not self._shutting_down else None)
        dialog.present(self)
        return dialog

    def _delete_chat_confirmed(self, chat_id):
        for section in self.sections.values():
            section.history.invalidate()
        for tab in self.tabs():
            if getattr(tab.strategy, 'chat_id', None) == chat_id:
                self.close_tab(tab, delete=True)
        self._remove_history_item(chat_id)
        engine = self.context.engine
        def delete():
            # The engine stops the session's runs first; a tab on it closes once its follower ends.
            try:
                engine.delete_session({'contextId': chat_id})
            except Exception:
                log.exception('The session could not be deleted')
            GLib.idle_add(self._history_changed)
        self.context.services.control.submit(delete)

    def close_selected_tab(self, *args):
        section = self.visible_section()
        page = section.tab_view.get_selected_page() if section else None
        if page:
            section.tab_view.close_page(page)

    def close_tab(self, tab, delete=False):
        if delete:
            tab.strategy.deleted = True
        section = self.section_of(tab)
        if not tab.closing and section is not None:
            section.tab_view.close_page(section.tab_view.get_page(tab))

    def _on_close_page(self, view, page):
        tab = page.get_child()
        if self._shutting_down:
            view.close_page_finish(page, False)
            return True
        if tab.closing:
            return True
        def remove():
            view.close_page_finish(page, True)
            self.load_history_sidebar()
        tab.close_session(remove, delete=getattr(tab.strategy, 'deleted', False))
        return True
