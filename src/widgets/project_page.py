"""A project's page (step 23, WP-433): its name, description and folders, and under them the parts of what is in it, each a
`Part`: a title and rows, away while it has none.

    name                                   [New] [Edit…] [menu: Add Collection…, Archive or Unarchive, Delete…]
                                           (New: Chat, Decision, Image, Agent, each a tab in the project)
    This project is archived. …            [Unarchive]            (an archived one's)
    description
    folder, its state                      [Grant…]
    > and N further folders                (each as the main one)
    Repository                             [Refresh] (the main folder's: its branch and the files not committed; away with none)
    Defaults                               (what a new session takes, `project_defaults`: the agent and a model for each other
                                            kind, each with [Clear]; the instructions, with [Edit…])
    Needs attention                        (sessions that wait, then those that failed and are not read, each with [Open];
                                            Show more)
    In progress                            (those at work, then the queued, then the paused; Show more)
    Plans                                  [New Plan…] (the project's, with who works on them, and its sessions' own: `plans_part`)
    Diagrams                               (the project's, each with [Open] and [menu: Remove…]: `diagrams_part`; away with none)
    Recent Sessions                        (the others: the pinned, then the last active; Show more. A command's, in each of these parts, is
                                            marked From a command, with the day it is removed on)
    Knowledge                              [Add Collection…], each with [Use in Chat] where a chat can search it, and [Remove]
    Approval Rules                         [Add Never…]          (how many are the project's own, and what they do; pressed,
                                            Preferences at them)
    Spending                               (what the runs that began in it cost, for thirty days and in all)

The parts are `project_parts`', where it is said when the repository is read.

**It follows by reading again** (`refresh`), on a worker and only while it is in view, else as it comes into view: the
project, its sessions, its plans and its diagrams, its sessions' plans and what it cost, its approval rules, the granted folders and which of the project's are there. Its view (`projects_view`)
tells it of the notices of projects, folders, collections, rules, plans and diagrams and of sessions and runs that moved. One read at a time, and one more after it
at most. A row that is as it was is kept, with the keyboard's focus.

**Every change is a call**, whose notice then shows it. What the engine refuses is said in a toast, or for a deletion in
`project_dialogs.UnfinishedRuns`. Archiving stops no run, and nothing is taken out of the library here."""
import logging
import os
import time
from functools import partial
from gettext import gettext as _, ngettext, pgettext
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gio, GLib, Gtk

from .. import flatpak, plan_messages
from ..engine import names, own
from ..engine.errors import ProjectBusyError
from ..history import ACTIVITY_KINDS, COMMAND, HISTORY, LISTED
from ..task_states import DO_TASK
from ..tools.paths import there
from . import other_sessions, project_windows
from .agent_folders import Granting, ask, holder, select_folder
from .diagrams_part import DiagramsPart, remove_words
from .feedback import toast
from .history_sidebar import ICONS
from .knowledge_common import unready_words
from .make_project_plan import MakeProjectPlan
from .plans_part import PlansPart
from .session_state import StateMark
from .project_defaults import InstructionsDialog, default_row, defaults_rows
from .project_dialogs import CollectionChoice, ProjectDialog, UnfinishedRuns
from .project_parts import Part, RepositoryPart, describe, plain_label, spending_part, spending_row, spending_rows
from .project_rules import AddNeverDialog, never_button, replaced_words
from .timeline import visible, visible_line
from .works_on import NewPlanDialog

log = logging.getLogger(__name__)
# How many sessions the page shows at first, and how many more Show more brings.
SESSIONS = 10
# The same of the sessions that need attention, and of those in progress.
STATED = 20
# The parts a session with a state is in, each its states in the order they are shown. A pause is the person's own and waits for
# no answer, so a paused session is in progress, after those that go on by themselves.
ATTENTION = (names.SESSION_WAITING, names.SESSION_FAILED)
PROGRESS = (names.SESSION_WORKING, names.SESSION_QUEUED, names.SESSION_PAUSED)
RECENT = (None, names.SESSION_FINISHED)
# The sessions the page lists: the history's, and a command's, which are in no sidebar (WP-442).
LISTING = {'origin': [HISTORY, COMMAND], 'kinds': [*LISTED, *ACTIVITY_KINDS]}
# How a folder of a project's stands: granted and there, not granted, or not there any more.
GRANTED, NOT_GRANTED, GONE = 'granted', 'not granted', 'gone'


def folder_state(path: str, granted: list) -> str:
    """How the folder `path` stands, among those `folders/list` gave. In the Flatpak one that is not granted may be out of
    sight and there all the same, so it is not said to be gone. On a worker."""
    held = holder(granted, path)
    if held is not None:
        seen = held.get('seen') or held['path']
        return GRANTED if there(os.path.join(seen, os.path.relpath(path, held['path']))) else GONE
    return NOT_GRANTED if flatpak.in_flatpak() or there(path) else GONE


def has_repository(path: Optional[str], granted: list) -> bool:
    """Whether there is a repository at the top of the folder `path`, the git tool would work on it or not, where it can be seen
    from here (`folder_state`). On a worker."""
    if path is None:
        return False
    held = holder(granted, path)
    if held is not None:
        path = os.path.join(held.get('seen') or held['path'], os.path.relpath(path, held['path']))
    return os.path.lexists(os.path.join(path, '.git'))


def listed(engine: Any, project_id: Optional[str], states: tuple, most: int) -> tuple:
    """`most` of the project's sessions in these states, and whether there are more; those of `RECENT` as the engine orders
    them, else by their state in this order. It asks for no more than that, and only where there are more is each state asked for
    by itself, so that those of the first state are not left out for others. On a worker."""
    def read(wanted: tuple, count: int) -> tuple:
        sessions: List[dict] = []
        cursor = None
        while True:
            page = engine.list_sessions({'projectId': project_id, 'states': list(wanted), **LISTING,
                                         'limit': min(own.PAGE_MOST, count - len(sessions)),
                                         **({'cursor': cursor} if cursor else {})})
            sessions += page['sessions']
            cursor = page.get('nextCursor')
            if cursor is None or len(sessions) >= count:
                return sessions, cursor is not None
    found, more = read(states, most)
    if states is RECENT:
        return found, more
    if more:
        found = []
        for state in states:
            if len(found) < most:
                found += read((state,), most - len(found))[0]
    return sorted(found, key=lambda each: states.index(each['state'])), more


class FolderLine(Adw.WrapBox):
    """One of the project's folders: its path and, unless it is granted and there, how it stands, with Grant… for one not
    granted."""

    def __init__(self, path: str, state: Optional[str], grant: Callable[[str], None]) -> None:
        super().__init__(child_spacing=12, line_spacing=4)
        self.path = path
        self.label = plain_label()
        self.label.set_text(visible_line(path))
        self.append(self.label)
        self.state = Gtk.Label(label={NOT_GRANTED: _('Not granted'), GONE: _('Not there any more')}.get(state or '', ''),
                               css_classes=['dim-label'], visible=state in (NOT_GRANTED, GONE))
        self.append(self.state)
        self.button = Gtk.Button(label=_('Grant…'), visible=state == NOT_GRANTED, valign=Gtk.Align.CENTER)
        describe(self.button, visible_line(path))
        self.button.connect('clicked', lambda *_args: grant(path))
        self.append(self.button)


class ProjectPage(Gtk.Box):
    """See the module. `present(dialog)` shows a dialog of it, or takes one that is shown already to close it with the
    window."""

    def __init__(self, context: Any, present: Callable) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18, margin_start=12,
                         margin_end=12)
        self.context, self.present = context, present
        self.engine, self.directory = context.engine, context.directory
        self.project_id: Optional[str] = None
        self.project: Optional[dict] = None  # as `projects/get` gave it last, or as the list has it until then
        self.states: Dict[str, str] = {}  # folder -> `folder_state`
        self.closed = False
        self._granted: Optional[list] = None
        self._trust = 'ask'
        self._stale = self._reading = False
        self._attention: set = set()  # the further folders not in order, as last drawn
        self._folders: Any = None  # what the lines of the folders were drawn of
        self.lines: Dict[str, FolderLine] = {}

        self.name = plain_label('title-1')
        self.name.set_hexpand(True)
        self.name.set_accessible_role(Gtk.AccessibleRole.HEADING)
        # The kinds of session started here, each in a tab of its own section (`new_session(mode, project)`, the window's).
        self.new_session: Callable[[str, str], None] = lambda _mode, _project_id: None
        # A new chat of the project that answers from a collection (`use_in_chat(project, collection)`, the window's).
        self.use_in_chat: Callable[[str, dict], None] = lambda _project_id, _collection: None
        # A session of an agent's opened at its plan (`show_plan(session)`, the window's).
        self.show_plan: Callable[[str], Any] = lambda _session_id: None
        # A new agent's tab on a plan (`new_agent(plan, work, text, task)`, the window's `new_agent_on_plan`).
        self.new_agent: Callable[[dict, dict, str, dict], Any] = lambda _plan, _work, _text, _task: None
        self._starting: Optional[tuple] = None  # the plan and the task of it that are read for one
        # Preferences at the project's approval rules (`show_rules(project)`, the window's).
        self.show_rules: Callable[[str], Any] = lambda _project_id: None
        self._rules: Optional[tuple] = None  # how many of the project's rules allow, and how many refuse; None until read
        new = Gio.Menu()
        for label, mode in ((_('New Chat'), 'chat'), (_('New Decision'), 'decision'), (_('New Image'), 'image'),
                            (_('New Agent'), 'agent')):
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value('project.new', GLib.Variant('s', mode))
            new.append_item(item)
        self.new_button = Gtk.MenuButton(label=pgettext('project', 'New'), menu_model=new, valign=Gtk.Align.CENTER)
        self.edit_button = Gtk.Button(label=_('Edit…'), valign=Gtk.Align.CENTER)
        self.edit_button.connect('clicked', lambda *_args: self.edit())
        self.menu = Gio.Menu()
        self.menu_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'),
                                          menu_model=self.menu, valign=Gtk.Align.CENTER)
        head = Gtk.Box(spacing=6)
        for part in (self.name, self.new_button, self.edit_button, self.menu_button):
            head.append(part)
        group = Gio.SimpleActionGroup()
        self.actions = {}
        for name, act in (('collection', self.add_collection), ('archive', lambda: self.archive(True)),
                          ('unarchive', lambda: self.archive(False)), ('delete', self.delete)):
            action = self.actions[name] = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _action, _value, act=act: act())
            group.add_action(action)
        start = self.actions['new'] = Gio.SimpleAction.new('new', GLib.VariantType.new('s'))
        start.connect('activate', lambda _action, mode: self.new_session(mode.get_string(), self.project_id)
                      if self.project_id is not None else None)
        group.add_action(start)
        self.insert_action_group('project', group)

        self.archived = Adw.WrapBox(child_spacing=12, line_spacing=6, visible=False)
        words = plain_label()
        words.set_text(_('This project is archived. No new session is started in it.'))
        self.archived.append(words)
        self.unarchive_button = Gtk.Button(label=_('Unarchive'), valign=Gtk.Align.CENTER)
        self.unarchive_button.connect('clicked', lambda *_args: self.archive(False))
        self.archived.append(self.unarchive_button)

        self.description = plain_label()
        self.no_folder = plain_label('dim-label')
        self.no_folder.set_text(_('No Folder'))
        self.main = Adw.Bin()
        self.further = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_start=18)
        self.expander = Gtk.Expander(child=self.further)
        folders = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for part in (self.no_folder, self.main, self.expander):
            folders.append(part)

        self.repository = RepositoryPart(self.directory.repository)
        self.defaults = Part(_('Defaults'), rest=self.edit_button)
        about = plain_label('dim-label')
        about.set_text(_('A new session of this project begins with its folders and with these. The agent and the models are set '
                         'in a tab of the project, with Save as Project Defaults in its menu.'))
        self.defaults.insert_child_after(about, self.defaults.get_first_child())
        self.attention = Part(_('Needs attention'), step=STATED, ask=self.refresh, rest=self.edit_button)
        self.progress = Part(_('In progress'), step=STATED, ask=self.refresh, rest=self.edit_button)
        self.plans = PlansPart(other_sessions.SessionNames(self.engine, self.directory.call), self.new_plan, self.make_plan, lambda session_id: self.show_plan(session_id), self.start_agent,
                                self.edit_button)
        self.diagrams = DiagramsPart(self.remove_diagram, self.edit_button)
        self.sessions = Part(_('Recent Sessions'), step=SESSIONS, ask=self.refresh, rest=self.edit_button)
        self.more = self.sessions.more
        self.add_button = Gtk.Button(label=_('Add Collection…'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.add_button.connect('clicked', lambda *_args: self.add_collection())
        self.knowledge = Part(_('Knowledge'), self.add_button, rest=self.edit_button)
        about = plain_label('dim-label')
        about.set_text(_('An agent of this project is told of these. It can search the other collections too.'))
        self.knowledge.insert_child_after(about, self.knowledge.get_first_child())
        self.never_button = never_button()
        self.never_button.connect('clicked', lambda *_args: self.add_never())
        self.approvals = Part(_('Approval Rules'), self.never_button, rest=self.edit_button)
        self.spending = spending_part(self.edit_button)
        for part in (head, self.archived, self.description, folders, self.repository, self.defaults, self.attention, self.progress,
                     self.plans, self.diagrams, self.sessions, self.knowledge, self.approvals, self.spending):
            self.append(part)

        self.granting = Granting(context, self, lambda: self._granted, lambda *_args: self._was_granted(),
                                 lambda words: self.say(words) if words else None, True, self._draw_folders,
                                 lambda: (self._trust, None))
        self.connect('map', lambda *_args: self._came_into_view())
        self.connect('unmap', lambda *_args: self.repository.leave())

    def _came_into_view(self) -> None:
        self.repository.opened()
        self._read_stale()

    def _was_granted(self) -> None:
        """A folder was granted by the question here: the git tool may work on it now."""
        self.repository.due = True
        self.refresh()

    def close(self) -> None:
        self.closed = True
        self.repository.leave()
        self.granting.close()

    def say(self, words: Any) -> None:
        if not self.closed and self.get_root() is not None:
            toast(self, str(words) or _('Error occurred.'))

    # Reading.

    def show(self, project: Optional[dict]) -> None:
        """Be the page of `project`, a row of `projects/list`; None for none."""
        project_id = project['id'] if project else None
        if project_id != self.project_id:
            self.project_id, self.project = project_id, project
            self._attention, self._folders, self.states, self._rules = set(), None, {}, None
            self.expander.set_expanded(False)
            for part in (self.defaults, self.attention, self.progress, self.plans, self.diagrams, self.sessions, self.knowledge,
                         self.approvals, self.spending):
                part.clear()
            self.repository.stands(None)
            self._draw()
        self.refresh()

    def still(self) -> bool:
        return not self._reading and not self._stale

    def refresh(self) -> None:
        self._stale = self.project_id is not None
        if self.get_mapped():
            self._read_stale()

    def _read_stale(self) -> None:
        if not self._stale or self._reading or self.closed:
            return
        self._stale, self._reading = False, True
        project_id, engine = self.project_id, self.engine
        wanted = [part.wanted for part in (self.attention, self.progress, self.sessions)]

        def work() -> Optional[tuple]:
            project = engine.get_project({'id': project_id})
            if project is None:
                return None

            parts: List[tuple] = []  # the sessions of each part, and whether it has more
            seen: set = set()  # one that moved between two reads is in one part all the same
            for states, most in zip((ATTENTION, PROGRESS, RECENT), wanted):
                sessions, more = listed(engine, project_id, states, most)
                parts.append(([each for each in sessions if each['contextId'] not in seen], more))
                seen |= {each['contextId'] for each in sessions}
            folders = engine.list_folders()
            stand = {path: folder_state(path, folders['folders'])
                      for path in (project['folder'], *project['folders']) if path is not None}
            effects = [rule['effect'] for rule in engine.list_rules({'project': project_id})['rules']]
            return (project, parts, folders, stand, (effects.count('allow'), effects.count('deny')),
                    engine.project_overview({'id': project_id}), engine.list_project_plans({'projectId': project_id, 'overview': True})['plans'],
                    engine.list_project_diagrams({'projectId': project_id})['diagrams'], has_repository(project['folder'], folders['folders']))

        def done(found: Optional[tuple], error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            if project_id != self.project_id:
                self._stale = self.project_id is not None
            elif error is not None:
                log.info('The project could not be read: %s', error)
            elif found is not None and project_id is not None:  # None: deleted meanwhile, which its notice tells the view
                self.project, parts, folders, self.states, self._rules, overview, plans, diagrams, repository = found
                self._granted, self._trust = folders['folders'], folders['newTrust']
                self._draw()
                self._draw_sessions(parts)
                self.plans.show(project_id, plans, overview.get('plans') or [], self.project['archivedAt'] is not None)
                self.diagrams.show(diagrams)
                self.spending.show(spending_rows(overview.get('spending')), spending_row)
                self.repository.stands((project_id, self.project['folder']) if repository else None)
            if self.get_mapped():
                self._read_stale()
        try:
            self.directory.call(work, done)
        except RuntimeError:  # the workers were shut down as the application quit
            self._reading = False

    # Drawing.

    def _draw(self) -> None:
        project = self.project
        if project is None:
            return
        self.name.set_text(visible_line(project['name']))
        self.description.set_text(visible(project['description']))
        self.description.set_visible(bool(project['description']))
        self.archived.set_visible(project['archivedAt'] is not None)
        self.new_button.set_sensitive(project['archivedAt'] is None)
        self.actions['new'].set_enabled(project['archivedAt'] is None)
        addable = bool(self._addable())
        self.actions['collection'].set_enabled(addable)
        self.add_button.set_visible(addable)
        self.menu.remove_all()
        if addable:
            self.menu.append(_('Add Collection…'), 'project.collection')
        if project['archivedAt'] is None:
            self.menu.append(_('Archive'), 'project.archive')
        else:
            self.menu.append(_('Unarchive'), 'project.unarchive')
        self.menu.append(_('Delete…'), 'project.delete')
        self._draw_folders()
        if 'defaults' in project:  # not read yet else
            self.defaults.show(defaults_rows(project, self.directory.host),
                               partial(default_row, self._clear_default, self.edit_instructions))
        held = [self.directory.collection(each) for each in project.get('collectionIds', ())]
        self.knowledge.show([(each['id'], (each['id'], each['name'], unready_words(each), project['archivedAt'] is None))
                             for each in held if each is not None],
                            self._collection_row)
        self.never_button.set_visible(project['archivedAt'] is None)  # an archived one takes no new rule from the person
        self.approvals.show([('rules', self._rules)] if self._rules is not None else [], self._rules_row)

    def _draw_folders(self) -> None:
        project = self.project
        if project is None:
            return
        ready = self._granted is not None and not self.granting.busy
        drawn = (project['folder'], list(project['folders']), dict(self.states))
        if drawn != self._folders:
            self._folders = drawn
            self.lines = {path: FolderLine(path, self.states.get(path), self.grant)
                          for path in (project['folder'], *project['folders']) if path is not None}
            self.no_folder.set_visible(not self.lines)
            self.main.set_child(self.lines.get(project['folder']))
            self.main.set_visible(project['folder'] is not None)
            while (child := self.further.get_first_child()) is not None:
                self.further.remove(child)
            for path in project['folders']:
                self.further.append(self.lines[path])
            count = len(project['folders'])
            self.expander.set_visible(bool(count))
            self.expander.set_label((ngettext('and {n} further folder', 'and {n} further folders', count)
                                     if project['folder'] is not None
                                     else ngettext('{n} further folder', '{n} further folders', count)).format(n=count))
            # Opened where a folder in it asks for a look that was in order before; closed again by hand, it stays closed.
            attention = {path for path in project['folders'] if self.states.get(path) in (NOT_GRANTED, GONE)}
            if attention - self._attention:
                self.expander.set_expanded(True)
            self._attention = attention
        for line in self.lines.values():
            line.button.set_sensitive(ready)

    def _draw_sessions(self, parts: List[tuple]) -> None:
        for part, (sessions, more) in zip((self.attention, self.progress, self.sessions), parts):
            part.show([(each['contextId'], (each['contextId'], each['title'], each['kind'], each['isPinned'], each['state'],
                                            command_words(each)))
                       for each in sessions], partial(self._session_row, offered=part is self.attention), more)

    @staticmethod
    def _session_row(data: tuple, offered: bool = False) -> Gtk.Widget:
        """A session's row, which opens it; with `offered`, by a button too."""
        session_id, title, kind, pinned, state, command = data
        row = Adw.ActionRow(title=other_sessions.shown_title(title), use_markup=False, activatable=True, title_lines=1, subtitle=command)
        row.add_prefix(Gtk.Image(icon_name=ICONS.get(kind, ICONS['chat'])))
        if pinned:
            mark = Gtk.Image(icon_name=ICONS['pinned'], tooltip_text=_('Pinned'))
            mark.update_property([Gtk.AccessibleProperty.LABEL], [_('Pinned')])
            row.add_suffix(mark)
        if state is not None:
            shown = StateMark(state)
            row.add_suffix(shown)
            describe(row, shown.get_tooltip_text() or '')
        if offered:
            button = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER)
            describe(button, row.get_title())
            button.connect('clicked', lambda *_args: other_sessions.open_session(session_id))
            row.add_suffix(button)
        row.connect('activated', lambda *_args: other_sessions.open_session(session_id))
        return row

    def _collection_row(self, data: tuple) -> Gtk.Widget:
        """A collection's row. A chat can be begun with it, but in an archived project, where it can be searched, as on the Knowledge
        page; else the row says why not."""
        collection_id, name, unready, active = data
        row = Adw.ActionRow(title=visible_line(name), use_markup=False, subtitle=unready)
        if not unready and active:
            use = Gtk.Button(label=_('Use in Chat'), valign=Gtk.Align.CENTER, css_classes=['flat'])
            describe(use, visible_line(name))
            use.connect('clicked', lambda *_args: self._use(collection_id))
            row.add_suffix(use)
        remove = Gtk.Button(label=_('Remove'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {name}').format(name=visible_line(name))])
        remove.connect('clicked', lambda *_args: self._change_collections(remove=collection_id))
        row.add_suffix(remove)
        return row

    def _rules_row(self, counts: tuple) -> Gtk.Widget:
        """How many approval rules the project has of its own; with any, it leads to them in Preferences."""
        count = sum(counts)
        row = Adw.ActionRow(title=rules_words(*counts), use_markup=False, activatable=bool(count))
        if count:
            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
            row.connect('activated', lambda *_args: self.show_rules(self.project_id) if self.project_id is not None else None)
        return row

    # What a person does.

    def new_plan(self) -> None:
        """New Plan…: an empty plan of the project, by its name, whose window opens."""
        project_id, engine = self.project_id, self.engine

        def make(name: str, done: Callable[[str], None]) -> None:
            def made(answer: Any, error: Any) -> None:
                closed = dialog.closed
                done('' if error is None else str(error) or _('Error occurred.'))
                if error is None and not closed:
                    project_windows.open_plan(answer['plan']['id'])
            self.directory.call(engine.put_project_plan, made, {'projectId': project_id, 'name': name})
        if project_id is not None:
            dialog = NewPlanDialog(make)
            self.present(dialog)

    def start_agent(self, plan_id: str, number: int) -> None:
        """Start Agent… at a task: a new agent's tab for it, the plan read for that, since the list says neither the task's revision nor its section. Pressed again meanwhile it does nothing."""
        if self._starting is not None:
            return
        asked = self._starting = plan_id, number

        def done(plan: Any, error: Any) -> None:
            if self._starting != asked or self.closed:
                return
            self._starting = None
            task = next((task for key in ('tasks', 'tasksOut') for task in plan[key] if task['number'] == number), None) if error is None else None
            if error is not None:
                self.say(error)
            elif task is not None:
                self.new_agent(plan, {'for': DO_TASK, 'task': number}, plan_messages.to_do(plan, task), task)
        self.directory.call(lambda: self.engine.get_project_plan({'id': plan_id}), done)

    def make_plan(self, session_id: str) -> None:
        """Make Project Plan: a session's own plan copied to the project."""
        self.present(MakeProjectPlan(self.engine, self.directory.call, session_id))

    def remove_diagram(self, diagram: dict) -> None:
        """Remove… of a diagram of the project: asked first, with the plans that show it."""
        self.present(ask(self, _('Remove Diagram?'), remove_words(diagram), 'remove', _('Remove'), partial(self._remove_diagram, diagram['id']), destructive=True), shown=True)

    def _remove_diagram(self, diagram_id: str) -> None:
        self.directory.call(self.engine.remove_project_diagram, lambda _found, error: self._refused(error), {'id': diagram_id})

    def add_never(self) -> None:
        """Add Never…: what the project is to refuse. The line follows by the rules' notice."""
        project = self.project
        if project is not None:
            self.present(AddNeverDialog(self.context, project, lambda result: self.say(replaced_words(project['name']))
                                        if result['replaced'] else None))

    def _use(self, collection_id: str) -> None:
        collection = self.directory.collection(collection_id)
        if collection is not None and self.project_id is not None:
            self.use_in_chat(self.project_id, collection)

    def _refused(self, error: Any) -> None:
        if error is not None:
            self.say(error)

    def edit(self) -> None:
        if self.project is not None:
            self.present(ProjectDialog(self.context, self.project, lambda _project: self.refresh()))

    def _clear_default(self, cleared: dict) -> None:
        self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                            {'id': self.project_id, 'defaults': cleared})

    def edit_instructions(self) -> None:
        if self.project is not None:
            self.present(InstructionsDialog(self.context, self.project, self.refresh))

    def archive(self, archived: bool) -> None:
        if self.project_id is not None:
            self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                                {'id': self.project_id, 'archived': archived})

    def grant(self, path: str) -> None:
        """Ask about granting the folder, by the question that a chosen one is asked about with. The Flatpak reaches a folder
        only once it is chosen in the desktop's dialog, which is then shown first."""
        self.granting.chooser = select_folder if flatpak.in_flatpak() else lambda _widget, chosen: chosen(path)
        self.granting.choose()

    def _addable(self) -> List[dict]:
        held = (self.project or {}).get('collectionIds')
        if held is None:
            return []  # not read yet
        return [each for each in self.directory.collections if each['id'] not in held]

    def add_collection(self) -> None:
        if self._addable():
            self.present(CollectionChoice(self._addable(), lambda found: self._change_collections(add=found)))

    def _change_collections(self, add: Optional[str] = None, remove: Optional[str] = None) -> None:
        """Put one in the project or take one out of it; the others are left as they are by then."""
        self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                            {'id': self.project_id, **({'addCollectionIds': [add]} if add is not None else {}),
                             **({'removeCollectionIds': [remove]} if remove is not None else {})})

    def delete(self) -> None:
        """Asked first, with what stays; then tried, and refused by the engine while a run that began in it is unfinished."""
        project_id = self.project_id

        def read(found: Optional[dict], error: Any) -> None:
            if not self.is_sensitive():
                return  # the window is closing, and closed its dialogs
            if self.closed or found is None or project_id != self.project_id:
                self._refused(error)
                return
            self.present(ask(self, _('Delete Project?'), delete_words(found), 'delete', _('Delete'),
                             partial(self._delete, found), destructive=True), shown=True)
        self.directory.call(self.engine.get_project, read, {'id': project_id})

    def _delete(self, project: dict) -> None:
        def done(_found: Any, error: Any) -> None:
            if not self.is_sensitive():
                return
            if isinstance(error, ProjectBusyError) and not self.closed:
                archive = None if project['archivedAt'] is not None else partial(self._archive_instead, project['id'])
                self.present(UnfinishedRuns(project['name'], error.data['runs'], archive))
            else:
                self._refused(error)
        self.directory.call(self.engine.delete_project, done, {'id': project['id']})

    def _archive_instead(self, project_id: str) -> None:
        self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                            {'id': project_id, 'archived': True})


def command_words(session: dict) -> str:
    """What the row of a command's session says of it, and the day it is removed on, where it is; nothing for another's. A `tool` run is
    a command's whichever origin it has: a saved one is the history's, and in no sidebar all the same."""
    if session['origin'] != COMMAND and session['kind'] not in ACTIVITY_KINDS:
        return ''
    said = [_('From a command')]
    if session.get('removedAt') is not None:
        said.append(_('Removed on {date}').format(
            date=time.strftime('%Y-%m-%d', time.localtime(own.seconds(session['removedAt'])))))
    return ' · '.join(said)


def rules_words(allow: int, never: int) -> str:
    """The line of a project's own approval rules."""
    if not allow + never:
        return _('No approval rule of its own')
    return ngettext('{n} approval rule: {allow} allow, {never} never', '{n} approval rules: {allow} allow, {never} never',
                    allow + never).format(n=allow + never, allow=allow, never=never)


def delete_words(project: dict) -> str:
    """What a deletion takes and what it leaves: a count is said only where it is given and more than nothing."""
    words = [_('“{name}” is deleted for good. Nothing in its folders is touched.').format(name=visible_line(project['name']))]
    counts = project.get('counts', {})
    for name, said in (
            ('sessions', lambda n: ngettext('{n} session stays, in no project.', '{n} sessions stay, in no project.', n)),
            ('drafts', lambda n: ngettext('{n} draft stays, in no project.', '{n} drafts stay, in no project.', n)),
            ('collections', lambda n: ngettext('{n} collection stays in the library.',
                                               '{n} collections stay in the library.', n)),
            ('notes', lambda n: ngettext('Its {n} note is deleted with it.', 'Its {n} notes are deleted with it.', n)),
            ('rules', lambda n: ngettext('Its {n} approval rule is deleted with it.', 'Its {n} approval rules are deleted with it.', n)),
            ('plans', lambda n: ngettext('Its {n} plan is deleted with it.', 'Its {n} plans are deleted with it.', n)),
            ('diagrams', lambda n: ngettext('Its {n} diagram is deleted with it.', 'Its {n} diagrams are deleted with it.', n))):
        count = counts.get(name, 0)
        if count:
            words.append(said(count).format(n=count))
    return '\n'.join(words)


__all__ = ['FolderLine', 'Part', 'ProjectPage', 'delete_words', 'folder_state', 'has_repository', 'rules_words']
