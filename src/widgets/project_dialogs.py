"""The dialogs of a project (step 23, WP-433): its name, description and folders, new or changed (`ProjectDialog`); a
collection to add to it (`CollectionChoice`); and the runs that keep it from being deleted (`UnfinishedRuns`).

**A project grants no folder.** One chosen in the dialog is the project's at once; where it is not granted yet the question of
the agent's folders follows (`agent_folders.Granting`), and the project keeps the folder whatever is answered. So a refusal of
`projects/put` is said in words of the dialog's own where the engine's speak of granting (`folder_words`).

**What a change to its folders does to the commands it allows** is said under them before it is saved (`rule_words.change_words`),
as it would be saved now: the changes made here applied to the folders the project has by then (`folders_after`). The project's
rules are read with the granted folders, before a folder can be chosen or anything saved, and again as they change. **Save reads the
project and its rules once more** where a folder changes, and where what is then to be said is not what is shown (another window
changed them, or they could not be read), says it and writes nothing: the next press does.

A name, a title and a path are shown as plain text, every mark in them visible."""
import unicodedata
from gettext import gettext as _
from typing import Any, Callable, List, Optional, Tuple

from gi.repository import Adw, Gtk, Pango

from ..agent.recipe import MOST_NAME
from ..engine import own
from ..engine import records as rec
from ..engine.errors import EngineError
from ..notifications import plain
from ..rule_words import change_words
from . import other_sessions
from .agent_folders import Granting, ask, failed_words, holder, holds_home, located, select_folder, trust_title
from .timeline import visible_line
from .tool_switches import boxed


def refusal(error: Any) -> dict:
    """The `data` of what the engine refused; {} for any other error."""
    data = error.data if isinstance(error, EngineError) else None
    return data if isinstance(data, dict) else {}


def folder_words(error: Any, path: str) -> str:
    """Why the folder `path` cannot be a project's. The engine's own words where they say nothing of granting it, the folder
    before them where they do not name it."""
    reason, folder = refusal(error).get('reason'), visible_line(path)
    if reason == 'root':
        return _('{folder} is the whole file system, which cannot be a project’s folder. Choose a folder inside it.').format(
            folder=folder)
    if reason == 'own':
        return _('{folder} holds Tureen’s own data or settings, so it cannot be a project’s folder.').format(folder=folder)
    words = visible_line(str(error) or _('Error occurred.'))
    return words if folder in words else f'{folder}\n{words}'


def taken_words(name: str) -> str:
    return _('Another project is named “{name}”.').format(name=visible_line(name))


def home_words() -> str:
    return _('This folder is or holds your whole home folder. The project keeps it as its folder and grants nothing by that.')


def ask_home(widget: Gtk.Widget, path: str, use: Callable[[], None], closed: Callable[[], None],
             cancelled: Optional[Callable[[], None]] = None) -> Adw.AlertDialog:
    """The home folder's second confirmation, `use()` where it is given."""
    return ask(widget, _('Use Your Whole Home Folder?'), visible_line(path) + '\n\n' + home_words(), 'use',
               _('Use All the Same'), use, destructive=True, closed=closed, cancelled=cancelled)


def most_words() -> str:
    return _('A project has at most {most} further folders.').format(most=own.PROJECT_FOLDERS)


def error_label() -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=['error'])


def _heading(words: str, mnemonic: Optional[Gtk.Widget] = None) -> Gtk.Label:
    return Gtk.Label(label=words, xalign=0, css_classes=['heading'], mnemonic_widget=mnemonic)


class ProjectDialog(Adw.Dialog):
    """A new project (`project` None) or one to change, as `projects/list` gives it. What is typed stays through a refusal,
    which is said where it belongs; a change sends only what was changed. `saved(project)` once it is kept."""

    def __init__(self, context: Any, project: Optional[dict], saved: Callable[[dict], None]) -> None:
        super().__init__(title=_('New Project') if project is None else _('Edit Project'), content_width=520)
        self.engine, self.directory = context.engine, context.directory
        self.project, self.saved = project, saved
        self.closed = self.busy = False
        self.folder: Optional[str] = project['folder'] if project else None
        self.further: List[str] = list(project['folders']) if project else []
        self.opened: dict = {}  # a folder chosen here, by its real path -> the path it was chosen at (the Flatpak's portal's)
        self.granted: Optional[list] = None  # as `folders/list` gives them, once read
        self.rules: Optional[list] = None if project is not None else []  # the project's for commands; None until read
        self._now: Optional[dict] = None  # the project as Save read it, until the directory has it anew
        self._reading = self._stale = self._granted_stale = False
        self.trust = 'ask'  # the level a folder is granted at
        self.question: Optional[Adw.AlertDialog] = None  # the home folder's, for tests
        self.select: Callable = select_folder
        self._main = False  # whether the folder being chosen is the main one
        self.removers: dict = {}  # path -> its button

        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_args: self.close())
        self.save_button = Gtk.Button(label=_('Save'), css_classes=['suggested-action'])
        self.save_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(cancel)
        header.pack_end(self.save_button)

        self.name_row = Adw.EntryRow(title=_('Name'), use_markup=False, activates_default=True, max_length=MOST_NAME,
                                     text=project['name'] if project else '')
        self.name_row.connect('changed', lambda *_args: self._name_changed())
        named = boxed(_('Name'))
        named.append(self.name_row)
        self.name_error = error_label()

        self.description = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                        left_margin=6, right_margin=6)
        self.description.update_property([Gtk.AccessibleProperty.LABEL], [_('Description')])
        self.description.get_buffer().set_text(project['description'] if project else '')
        self.description.get_buffer().connect('changed', lambda *_args: self._update())
        self.description_error = error_label()

        self.main_list = boxed(_('Main Folder'))
        self.further_list = boxed(_('Further Folders'))
        self.add_button = Gtk.Button(label=_('Add Folder…'), css_classes=['flat'])
        self.add_button.connect('clicked', lambda *_args: self.choose(False))
        further = _heading(_('Further Folders'))
        further.set_hexpand(True)
        further_head = Gtk.Box(spacing=12)
        further_head.append(further)
        further_head.append(self.add_button)
        self.rules_note = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False)
        self.folders_error = error_label()
        self.notice = error_label()

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                       margin_end=12)
        for part in (named, self.name_error, _heading(_('Description'), self.description),
                     Gtk.ScrolledWindow(child=self.description, height_request=90, css_classes=['card'],
                                        hscrollbar_policy=Gtk.PolicyType.NEVER),
                     self.description_error, _heading(_('Main Folder')), self.main_list, further_head,
                     self.further_list, self.rules_note, self.folders_error, self.notice):
            body.append(part)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=body, propagate_natural_height=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.save_button)
        self.set_focus(self.name_row)

        self.granting = Granting(context, self, lambda: self.granted, lambda *_args: self._read_granted(), self._say_folder,
                                 True, self._show_folders, lambda: (self.trust, None))
        self.granting.chooser = self._choose
        self._disconnect = [self.directory.connect('rules', lambda _ids: self._read_rules()),
                            self.directory.connect('projects', self._projects_read)] if project is not None else []
        self.connect('closed', self._closed)
        self._show_folders()
        self._update()
        self._read_granted()

    def _closed(self, *_args: Any) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self.granting.close()
        if self.question is not None:
            self.question.force_close()

    @staticmethod
    def _say(label: Gtk.Label, words: str) -> None:
        label.set_text(plain(words))
        label.set_visible(bool(words))

    def _say_folder(self, words: str) -> None:
        self._say(self.folders_error, words)

    # The words.

    def name(self) -> str:
        return unicodedata.normalize('NFC', self.name_row.get_text().strip())

    def words(self) -> str:
        buffer = self.description.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()

    def _name_changed(self) -> None:
        self._say(self.name_error, '')
        self._update()

    def _update(self) -> None:
        over = len(self.words()) > own.PROJECT_DESCRIPTION
        self._say(self.description_error, _('{0} of {1} characters used').format(len(self.words()), own.PROJECT_DESCRIPTION)
                  if over else '')
        self.save_button.set_sensitive(bool(self.name()) and not over and not self.busy and self.rules is not None)

    # The folders.

    def _allowed(self) -> list:
        """The project's rules for commands. On a worker."""
        return self.engine.list_rules({'project': self.project['id'], 'kind': 'command'})['rules'] if self.project is not None else []

    def _read_rules(self) -> None:
        """They changed: what is said of them, the rows of the folders left as they are."""
        self._stale = True
        self._read_stale()

    def _projects_read(self) -> None:
        self._now = None
        self._show_effects()

    def _read_granted(self) -> None:
        """The granted folders, and with them the project's rules."""
        self._stale = self._granted_stale = True
        self._read_stale()

    def _read_stale(self) -> None:
        """Read what is due, one read at a time: what is asked for during one is read after it, once."""
        if not self._stale or self._reading or self.closed:
            return
        granted, self._reading, self._stale, self._granted_stale = self._granted_stale, True, False, False

        def work() -> tuple:
            return self.engine.list_folders() if granted else None, self._allowed()

        def done(read: Optional[tuple], error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            found, rules = read or (None, None)
            # One that failed leaves what was read before; with nothing read, Save reads them itself (`act`).
            self.rules = rules if rules is not None else self.rules or []
            if granted:
                if found is None:
                    self._say(self.notice, failed_words())
                self.granted = found['folders'] if found is not None else self.granted or []
                self.trust = found['newTrust'] if found is not None else self.trust
                self._show_folders()
            else:
                self._show_effects()
            self._update()
            self._read_stale()
        self.directory.call(work, done)

    def choose(self, main: bool) -> None:
        """A folder chosen, the main one or one further: the project's at once, then asked about where it is not granted."""
        self._main = main
        self.granting.choose()

    def _choose(self, widget: Gtk.Widget, chosen: Callable[[Optional[str]], None]) -> None:
        def picked(path: Optional[str]) -> None:
            if path is not None and not self.closed:
                real, self.opened[real] = located(path)
                if not self._take(real):
                    path = None  # not the project's: nothing to grant
            chosen(path)
        self.select(widget, picked)

    def _take(self, path: str) -> bool:
        """Have the folder chosen; False where there is no room for it, which is said."""
        if self._main:
            self.folder = path
            self.further = [each for each in self.further if each != path]
        elif path != self.folder and path not in self.further:
            if len(self.further) >= own.PROJECT_FOLDERS:
                self._say_folder(most_words())
                return False
            self.further.append(path)
        self._show_folders()
        return True

    def _remove(self, path: str) -> None:
        if path == self.folder:
            self.folder = None
        self.further = [each for each in self.further if each != path]
        self._say_folder('')
        self._show_folders()

    def _state(self, path: str) -> str:
        if self.granted is None:
            return ''
        held = holder(self.granted, path)
        return _('Not granted') if held is None else trust_title(held['trust'])

    def _row(self, path: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=visible_line(path), use_markup=False, subtitle=self._state(path))
        remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                            css_classes=['flat'])
        remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {name}').format(name=visible_line(path))])
        remove.connect('clicked', lambda *_args: self._remove(path))
        row.add_suffix(remove)
        self.removers[path] = remove
        return row

    def _show_folders(self) -> None:
        self.removers = {}
        for shown in (self.main_list, self.further_list):
            shown.remove_all()
        self.main_row = self._row(self.folder) if self.folder is not None else \
            Adw.ActionRow(title=_('No Folder'), use_markup=False)
        self.main_button = Gtk.Button(icon_name='folder-open-symbolic', tooltip_text=_('Choose Folder…'),
                                      valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.main_button.connect('clicked', lambda *_args: self.choose(True))
        self.main_row.add_suffix(self.main_button)
        self.main_list.append(self.main_row)
        for path in self.further:
            self.further_list.append(self._row(path))
        self.further_list.set_visible(bool(self.further))
        ready = self.granted is not None and not self.granting.busy
        self.main_button.set_sensitive(ready)
        self.add_button.set_sensitive(ready)
        self._show_effects()

    def _show_effects(self) -> None:
        """What saving this now does to the commands the project allows; nothing where it does nothing to them."""
        self._say(self.rules_note, self.effects())

    def effects(self) -> str:
        if self.project is None:
            return ''
        now = self._now or self.directory.project(self.project['id']) or self.project
        return change_words(self.rules or [], *self.folders_after(now, self.folder, self.further), visible_line)

    def folders_after(self, now: dict, folder: Optional[str], further: List[str]) -> Tuple[List[str], List[str]]:
        """The folders the project has, being `now`, and those it would have were these saved: as `fields` and `act` send them, a
        change another window made since the dialog opened kept."""
        was = self.project or now
        main = folder if folder != was['folder'] else now['folder']
        held = [path for path in now['folders'] if path in further or path not in was['folders']]
        added = [path for path in further if path not in was['folders']]
        return ([path for path in (now['folder'], *now['folders']) if path is not None],
                [path for path in (main, *held, *added) if path is not None])

    # Saving.

    def fields(self) -> dict:
        """What `projects/put` is sent: of a project changed here, only what is not as it was; of its further folders,
        which another client may change meanwhile, those added and those taken out here."""
        now: dict = {'name': self.name(), 'description': self.words(), 'folder': self.folder}
        if self.project is None:
            return {**now, 'folders': self.further}
        before = self.project['folders']
        now = {field: value for field, value in now.items() if value != self.project[field]}
        for field, paths in (('addFolders', [path for path in self.further if path not in before]),
                             ('removeFolders', [path for path in before if path not in self.further])):
            if paths:
                now[field] = paths
        return {'id': self.project['id'], **now}

    def act(self, home: bool = False) -> None:
        """Save. `home` once the home folder, or one that holds it, was confirmed; one granted already was then."""
        if self.closed or self.busy or not self.save_button.get_sensitive():
            return
        fields = self.fields()
        if self.project is not None and len(fields) == 1:
            self.close()
            return
        granted = {each['path'] for each in self.granted or ()}
        if home or any(path in granted and holds_home(path) for path in (self.folder, *self.further) if path is not None):
            fields['homeConfirmed'] = True
        if fields.get('folder') is not None:
            fields['folder'] = self.opened.get(fields['folder'], fields['folder'])
        for field in ('folders', 'addFolders'):
            if field in fields:
                fields[field] = [self.opened.get(path, path) for path in fields[field]]
        moves = self.project is not None and bool({'folder', 'addFolders', 'removeFolders'} & set(fields))
        engine, said, folder, further = self.engine, self.effects(), self.folder, list(self.further)

        def work() -> dict:
            if moves:
                # What is said goes by the folders the project has now, not those it had as the dialog opened.
                now = engine.get_project({'id': fields['id']})  # with none, the put says so
                rules = self._allowed()
                if now is not None and change_words(rules, *self.folders_after(now, folder, further), visible_line) != said:
                    return {'now': now, 'rules': rules}
            return engine.put_project(fields)
        for label in (self.name_error, self.folders_error, self.notice):
            self._say(label, '')
        self.busy = True
        self._update()
        self.directory.call(work, self._put)

    def _put(self, result: Optional[dict], error: Any) -> None:
        self.busy = False
        if result is not None and 'project' not in result:  # what it does is not what was said: said first, and nothing written
            if not self.closed:
                self._now, self.rules = result['now'], result['rules']
                self._show_effects()
                self._update()
                self._say(self.notice, _('What this does to the commands the project allows changed meanwhile. Nothing was saved yet: '
                                         'read it above, then save again.'))
            return
        if result is not None:
            if not self.closed:
                self.close()
            self.saved(result['project'])
            return
        if self.closed:
            return
        self._update()
        data = refusal(error)
        if data.get('field') == 'name':
            self._say(self.name_error, taken_words(data['name']) if data.get('reason') == 'taken' else str(error))
            self.name_row.grab_focus()
        elif data.get('field') == 'folders':
            self._say_folder(most_words())  # more than there is room for, with what another client added
        elif data.get('reason') == 'home':
            self.question = ask_home(self, data.get('path') or '', lambda: self.act(True),
                                     lambda: setattr(self, 'question', None))
        elif 'reason' in data:
            path = data.get('path') or ''
            shown = next((real for real, opened in self.opened.items() if opened == path), path)
            self._say_folder(folder_words(error, shown))
        else:
            self._say(self.notice, str(error) or _('Error occurred.'))


class CollectionChoice(Adw.Dialog):
    """The library's collections that are not in the project (`collections`, as the directory holds them): one pressed is
    `chosen(collection_id)`, and the dialog closes."""

    def __init__(self, collections: List[dict], chosen: Callable[[str], None]) -> None:
        super().__init__(title=_('Add Collection'), content_width=400)
        self.chosen = chosen
        self.list = boxed(_('Collections'))
        self.rows: dict = {}
        for collection in collections:
            row = self.rows[collection['id']] = Adw.ActionRow(title=visible_line(collection['name']), use_markup=False,
                                                              activatable=True)
            row.connect('activated', lambda _row, found=collection['id']: self._pressed(found))
            self.list.append(row)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(self.list)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, propagate_natural_height=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)

    def _pressed(self, collection_id: str) -> None:
        self.close()
        self.chosen(collection_id)


def run_state(state: str, paused: bool = False) -> str:
    """An unfinished run's state in words; one that is paused has the state of one that waits, and is told apart by `paused`."""
    if paused:
        return _('Paused')
    return {rec.SUBMITTED: _('Queued'), rec.WORKING: _('Working')}.get(state, _('Waiting'))


class RunsDialog(Adw.AlertDialog):
    """Something was not deleted, for these `runs` are unfinished: each with its session's title, its state and a button of the words `opens`, which opens the session and closes this.
    `instead`: the response of what can be done in its place, its words, and what does it; None for nothing."""

    def __init__(self, heading: str, body: str, runs: List[dict], opens: str, instead: Optional[Tuple[str, str, Callable[[], None]]]) -> None:
        super().__init__(heading=heading, body=body)
        self.add_response('close', _('Close'))
        self.set_default_response('close')
        self.set_close_response('close')
        if instead is not None:
            other, words, does = instead
            self.add_response(other, words)
            self.connect('response', lambda _dialog, response: does() if response == other else None)
        shown = boxed(_('Unfinished Runs'))
        self.rows: dict = {}  # task id -> (its row, its button)
        for run in runs:
            title = other_sessions.shown_title(run['title'])
            row = Adw.ActionRow(title=title, use_markup=False, subtitle=run_state(run['state'], run.get('paused', False)))
            button = Gtk.Button(label=opens, valign=Gtk.Align.CENTER)
            button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [title])
            button.connect('clicked', lambda _button, session=run['contextId']: self._open(session))
            row.add_suffix(button)
            shown.append(row)
            self.rows[run['taskId']] = (row, button)
        self.set_extra_child(Gtk.ScrolledWindow(child=shown, propagate_natural_height=True, max_content_height=240,
                                                hscrollbar_policy=Gtk.PolicyType.NEVER))

    def _open(self, session_id: str) -> None:
        self.force_close()
        other_sessions.open_session(session_id)


class UnfinishedRuns(RunsDialog):
    """A project was not deleted, for these `runs` that began in it are unfinished (`ProjectBusyError`'s). `archive()` for Archive Instead; None where it is archived."""

    def __init__(self, name: str, runs: List[dict], archive: Optional[Callable[[], None]]) -> None:
        super().__init__(_('Project Not Deleted'), _('“{name}” cannot be deleted while runs that began in it are unfinished, wherever their '
                                                     'sessions are now.').format(name=visible_line(name)), runs, _('Open'),
                         ('archive', _('Archive Instead'), archive) if archive is not None else None)


__all__ = ['CollectionChoice', 'ProjectDialog', 'RunsDialog', 'UnfinishedRuns', 'ask_home', 'error_label', 'folder_words', 'home_words', 'refusal',
           'run_state', 'taken_words']
