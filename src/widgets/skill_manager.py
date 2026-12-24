"""The Skill Manager (step 13, WP-306): the dialog the window's menu opens, which lists every skill outside a project and
switches it, shows one whole, and removes one of Tureen's library.

**The list** is `skills/list`, read on a worker as the dialog is presented, on the engine's notice of skills, on a change
of the setting `skills.folders`, and by Refresh, since a folder put or taken away by hand tells nobody. One read at a
time, another after it where one was asked meanwhile, so the last asked is what is drawn, and nothing once the dialog is
closed. The groups are the places in the order a name is taken from, with every skill of each, one that is off, hidden or
reserved among them: its name, its description on one line, its marks in words (`skills.words.marks`) and a switch. The
row opens the skill's page. At most `MOST` rows are drawn, the field finding among all by name and description. A row
drawn before is used again, and where a read brings the same skills in the same places nothing moves, so that the keyboard
stays where it is.

**Under the groups** are the folders that hold no skill Tureen can read, each with its reason, and the places that are not
there or were not looked through whole; then the further folders' setting, by the row Preferences has for its kind
(`setting_rows`), which Preferences itself does not show.

**A skill's page** (`SkillPage`) is `SkillView` under what the manager alone has: the switch; whether its scripts may run,
which is asked first and sent with the hash of the files as the page shows them, so that files changed since are refused
and read again; a read that brings another hash while they may not run says so, and closes that question; and, for a skill of
the library alone, Open Folder and Remove, which the engine does (`skills/remove`); and, for one from GitHub, what is known of
an update.

**Updates** (WP-310, `skill_update`) are looked for as the person asks, by Check for Updates in the header's menu More or on a
skill's page, and at no other time. The check waits for the import on its way and an import for the check, as both are the one
thread's (`ImportLane`); its words are a line over the list, with Cancel, and what it found a toast and the rows' marks. Update,
on the page of a skill that has one, begins an import of it. The dialog's closing ends either.

**Add** brings skills into the library from GitHub, a zip or a folder (`skill_import`), one import at a time: its three
entries are not enabled while one is chosen, on its way or under review, nor until the worker of one let go of has ended, in
this dialog or in one before it (`ImportLane`, the window's). The fourth opens the search of SkillsMP (`skillsmp_page`), a page
over the list, whose results are imported from GitHub over it (`install_found`) and which an import goes back to. What was
installed is found and scrolled to once the list is read again and shows.

Names, descriptions and paths are another's text: no markup, every hidden
character shown by its code point."""
import time
from gettext import gettext as _, ngettext
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..drafts import Lane
from ..hidden_text import visible, visible_line
from ..settings_registry import SKILL_FOLDERS, default_registry
from ..skills.words import (check_words, doubled, kept_marks, marks, note_words, place_state_words, place_words, source_words,
                            update_words)
from .feedback import ViewRequests
from .setting_rows import SettingRow
from .skill_import import (GitHubImport, ImportLane, SkillImport, choose_folder, choose_zip, fact, finding_rows,
                           label, said)
from .skill_update import UpdateCheck, UpdateImport
from .skill_view import BETWEEN, SkillView, naming
from .skillsmp_page import SkillsMPPage
from .tool_switches import boxed

LIBRARY, BUILTIN = 'library', 'builtin'
# The most rows of skills drawn, and the most of the folders that hold none.
MOST = 200


def key(skill: dict) -> tuple:
    """What tells a row of `skills/list` from another: two folders of one place may have one name."""
    return skill['place'], skill.get('path', ''), skill['folder']


def switchable(skill: dict) -> bool:
    """Whether a skill has a switch of its own: not one whose name is kept for Tureen's own, nor a second folder of its
    name in its place, whose name the switch of the first goes by."""
    return not skill['reserved'] and not doubled(skill)


def open_folder(window: Optional[Gtk.Window], path: str, failed: Callable[[str], Any]) -> None:
    """Open a folder in the desktop's file manager; `failed(words)` where it could not be. The tests put a function of
    their own in its place."""
    def opened(launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as exc:
            if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                failed(exc.message)
    Gtk.FileLauncher(file=Gio.File.new_for_path(path)).launch(window, None, opened)


class ManagedRow(Adw.PreferencesRow):
    """A skill in the list. `turned(row, on)` is called as the person turns its switch."""

    def __init__(self, skill: dict, turned: Callable[['ManagedRow', bool], Any]) -> None:
        super().__init__(activatable=True, use_markup=False)
        self.skill = skill
        self.busy = self.focused = self.setting = False
        self.name = label('', 'title', ellipsize=Pango.EllipsizeMode.END, lines=1)
        self.description = label('', 'subtitle', ellipsize=Pango.EllipsizeMode.END, lines=1)
        self.marks = label('', 'subtitle')
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True, css_classes=['title'])
        for line in (self.name, self.description, self.marks):
            words.append(line)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch.connect('notify::active', lambda *_args: None if self.setting else
                            turned(self, self.switch.get_active()))
        whole = Gtk.Box(spacing=12, css_classes=['header'])
        for child in (words, self.switch, Gtk.Image(icon_name='go-next-symbolic')):
            whole.append(child)
        self.set_child(whole)
        self.show_skill(skill)

    def show_skill(self, skill: dict) -> None:
        self.skill = skill
        name, marked = visible_line(skill['name']), visible_line(BETWEEN.join([*marks(skill), *kept_marks(skill)]))
        self.set_title(name)
        self.name.set_text(name)
        self.description.set_text(visible_line(skill['description']))
        self.marks.set_text(marked)
        self.marks.set_visible(bool(marked))
        self.switch.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.switch.set_sensitive(switchable(skill))
        self.setting = True
        try:
            self.switch.set_active(skill['on'])
        finally:
            self.setting = False

    def wait(self, busy: bool) -> None:
        """Not to be used while its change is on its way; the keyboard is given back where it was the switch's."""
        if busy:
            self.focused = self.switch.is_focus()
        self.busy = busy
        self.set_sensitive(not busy)
        root = self.get_root()
        if not busy and self.focused and root is not None and root.get_focus() is None:
            self.switch.grab_focus()


class SkillPage(Adw.NavigationPage):
    """One skill's page (see the module). `skill` is its row of `skills/list`, `others` the rows of its name elsewhere."""

    def __init__(self, manager: 'SkillManager', skill: dict, others: List[dict]) -> None:
        super().__init__(title=visible_line(skill['name']))
        self.manager, self.skill = manager, skill
        self.closed = self.busy = self.gone = self.setting = False
        self.seen: Optional[str] = None  # the hash of the files last shown
        self.asking: Optional[Adw.AlertDialog] = None  # the question about its scripts, once asked
        # What the person is to know before anything else: a second folder of a name, or files changed since they looked.
        self.second = label(visible=False)
        self.words = label('', 'error', visible=False)
        self.switch = Adw.SwitchRow(title=_('Use This Skill'), title_lines=2, subtitle_lines=0,
                                    subtitle=_('Off, no run is offered it.'))
        self.switch.connect('notify::active', lambda *_args: None if self.setting else self._switched())
        self.scripts = Adw.SwitchRow(title=_('Scripts May Run'), title_lines=2, subtitle_lines=0,
                                     subtitle=_('A run that has loaded this skill may run its scripts. A change to its '
                                                'files switches this off.'))
        self.scripts.connect('notify::active', lambda *_args: None if self.setting else self._scripts_switched())
        self.controls = boxed(self.get_title())
        self.controls.append(self.switch)
        self.controls.append(self.scripts)
        self.open_button = Gtk.Button(label=_('Open Folder'))
        self.open_button.connect('clicked', lambda *_args: open_folder(
            self.manager.window(), self.skill['folder'], lambda words: self.manager.toast(said(words))))
        self.remove_button = Gtk.Button(label=_('Remove…'), css_classes=['destructive-action'])
        self.remove_button.connect('clicked', lambda *_args: self._ask_remove())
        self.buttons = Gtk.Box(spacing=12, visible=skill['place'] == LIBRARY)
        self.buttons.append(self.open_button)
        self.buttons.append(self.remove_button)
        self.origin = boxed(_('Installed from'))
        self.origin.set_visible(False)
        self._origin: Optional[tuple] = None  # what it says
        self.check_button = Gtk.Button(label=_('Check for Updates'))
        self.check_button.connect('clicked', lambda *_args: self.manager.check_updates(self.skill['name']))
        self.update_button = Gtk.Button(label=_('Update…'), css_classes=['suggested-action'])
        self.update_button.connect('clicked', lambda *_args: self.manager.update_skill(self.skill['name']))
        self.updating = Gtk.Box(spacing=12, visible=False)
        self.updating.append(self.check_button)
        self.updating.append(self.update_button)
        self.view = SkillView(manager.engine, manager.call, naming(skill), others, shown=self._read)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                          margin_start=12, margin_end=12)
        for child in (self.second, self.words, self.controls, self.buttons, self.origin, self.updating, self.view):
            content.append(child)
        page = Adw.ToolbarView()
        page.add_top_bar(Adw.HeaderBar())
        page.set_content(Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.set_child(page)
        self._show()

    def close(self) -> None:
        self.closed = True
        self.view.close()

    # What it shows.

    def listed(self, skill: Optional[dict], others: List[dict]) -> None:
        """The list was read again: the skill's row in it, None where it is there no more; the skill is read again too."""
        self.gone = skill is None
        if skill is not None:
            self.skill = skill
        self.view.others = others
        self._show()
        self.view.load(quietly=True)

    def _whole(self) -> Optional[dict]:
        """The skill as the page shows it whole, where that is this folder's."""
        found = self.view.skill
        return found if found is not None and found['folder'] == self.skill['folder'] else None

    def _read(self) -> None:
        whole = self._whole()
        if whole is not None:
            self.skill = whole
            if self.seen not in (None, whole['hash']) and whole['hasScripts'] and not whole['scriptsAllowed']:
                self._say(_('Its files changed since this page was read. Look at it again, then decide.'))
                question = self.manager.question
                if question is self.asking and question is not None:
                    question.force_close()  # it was about the files as they were
            self.seen = whole['hash']
            self._show_origin(whole)
        self._show()

    def _show_origin(self, whole: dict) -> None:
        """Where a skill Tureen installed came from, when, and what the check found then; nothing for any other."""
        said_of = (whole['source'], whole['installedAt'], whole['findings'], whole['update'])
        if said_of == self._origin:
            return
        self._origin = said_of
        self.origin.remove_all()
        source, at, findings, _update = said_of
        if source is not None:
            self.origin.append(fact(_('Comes from') if source['kind'] == 'session' else _('Installed from'), source_words(source, short=True)))
            self.origin.append(fact(_('Updates'), update_words(whole)))
            if at is not None:
                self.origin.append(fact(_('Installed on'), time.strftime('%Y-%m-%d %H:%M', time.localtime(at))))
        if findings is not None:
            self.found = Adw.ExpanderRow(title=_('Found when it was installed'), subtitle=_('Checked as it was installed.'))
            for row in (fact(check_words()), *finding_rows(findings)):
                self.found.add_row(row)
            self.origin.append(self.found)
        self.origin.set_visible(source is not None or findings is not None)

    def _show(self) -> None:
        skill, shown = self.skill, self.view.skill
        second = doubled(skill) or shown is not None and shown['folder'] != skill['folder']
        if second:
            # Translators: {0} is a folder.
            self.second.set_text(_('{0} is another folder of this name in the same place, and is not used. The skill '
                                   'below is the one that is.').format(visible_line(skill['folder'])))
        self.second.set_visible(second)
        self.scripts.set_visible(bool(skill['hasScripts']) and skill['place'] != BUILTIN and not second)
        self.setting = True
        try:
            self.switch.set_active(skill['on'])
            self.scripts.set_active(skill['scriptsAllowed'])
        finally:
            self.setting = False
        self.switch.set_sensitive(not (self.busy or self.gone or second) and switchable(skill))
        self.scripts.set_sensitive(not (self.busy or self.gone) and switchable(skill)
                                   and self._whole() is not None)
        self.buttons.set_sensitive(not self.busy)
        self.offer_updating()

    def offer_updating(self) -> None:
        """Check for Updates for a skill from a branch on GitHub, and Update where one was found, while nothing is on its way."""
        whole = self._whole()
        source = whole['source'] if whole is not None else None
        found = source is not None and source.get('refKind') == 'branch' and not self.gone
        self.updating.set_visible(found)
        self.update_button.set_visible(found and whole is not None and (whole['update'] or {}).get('state') == 'update')
        self.updating.set_sensitive(not self.busy and self.manager.can_import())

    def _wait(self, busy: bool) -> None:
        self.busy = busy
        self._show()

    def _say(self, words: str) -> None:
        self.words.set_text(words)
        self.words.set_visible(bool(words))

    # The switches.

    def _switched(self) -> None:
        self._update({'on': self.switch.get_active()})

    def _scripts_switched(self) -> None:
        whole = self._whole()
        if not self.scripts.get_active() or whole is None:
            self._update({'scripts': False})
            return
        # The hash of what the person has before them now, whatever is read while the question stands.
        given = {'scripts': True, 'hash': whole['hash']}
        self.asking = self.manager.ask(
            _('Let the scripts of {0} run?').format(visible_line(self.skill['name'])),
            _('A run that has loaded this skill may then run its scripts. Each command is still asked about or contained '
              'as the run’s other commands are. A change to the skill’s files switches this off again.'),
            _('Let Them Run'), lambda: self._update(given), self._show, Adw.ResponseAppearance.SUGGESTED)

    def _update(self, change: dict) -> None:
        self._say('')

        def done(made: Optional[dict], error: Any) -> None:
            if self.closed:
                if error is not None:
                    self.manager.toast(said(error))
                return
            if made is not None and key(made) == key(self.skill):
                self.skill = made
            self._wait(False)
            if reason(error) == 'changed':
                self._say(_('Its files changed since this page was read. Look at it again, then decide.'))
            elif error is not None:
                self.manager.toast(said(error))
            self.view.load(quietly=True)
        self.manager.update(self.skill, change, done)
        # The switch stays as it was turned until the answer.
        self.busy = True
        for control in (self.switch, self.scripts, self.buttons):
            control.set_sensitive(False)

    # Removing.

    def _ask_remove(self) -> None:
        name = visible_line(self.skill['name'])
        self.manager.ask(_('Move {0} to the trash?').format(name),
                         # Translators: {0} is a folder.
                         _('The folder {0} leaves Tureen’s library, and no run is offered the skill.').format(
                             visible_line(self.skill['folder'])),
                         _('Move to Trash'), lambda: self._remove(False))

    def _remove(self, for_good: bool) -> None:
        if self.closed:
            return
        engine, name = self.manager.engine, visible_line(self.skill['name'])
        asked = {'place': self.skill['place'], 'name': self.skill['name'], 'folder': self.skill['folder'],
                 **({'delete': True} if for_good else {})}
        self._say('')
        self._wait(True)

        def done(made: Optional[dict], error: Any) -> None:
            if not self.closed:
                self._wait(False)
            if made is not None:
                # Translators: {0} is the name of a skill.
                self.manager.toast(_('The link {0} was removed. The folder it led to is as it was.').format(name)
                                   if made.get('link') else _('{0} was removed.').format(name))
                self.manager.leave(self)
            elif reason(error) == 'noTrash' and not for_good and not self.closed:
                self.manager.ask(_('{0} could not be moved to the trash. Delete it for good?').format(name),
                                 _('The folder {0} is deleted with all it holds. This cannot be undone.').format(
                                     visible_line(asked['folder'])),
                                 _('Delete'), lambda: self._remove(True))
                return
            else:
                self.manager.toast(said(error))
            self.manager.read()
        self.manager.call(lambda: engine.remove_skill(asked), done)


def reason(error: Any) -> Optional[str]:
    """Why the engine refused a skill's change (`SkillRefusedError`), None for anything else."""
    data = getattr(error, 'data', None)
    return data.get('reason') if isinstance(data, dict) else None


class SkillManager(Adw.Dialog):
    """See the module. `context` and `lane` are the window's."""
    __gtype_name__ = 'TureenSkillManager'

    def __init__(self, context: Any, lane: ImportLane) -> None:
        super().__init__(title=_('Skill Manager'), content_width=760, content_height=640)
        self.requests = ViewRequests(self)
        self.engine, self.directory = context.engine, context.directory
        self.found: Optional[dict] = None  # `skills/list`'s last result; None until read
        self.reading = self._again = False
        self.lane = lane
        self.importing: Optional[SkillImport] = None
        self.searching: Optional[SkillsMPPage] = None
        self.checking: Optional[UpdateCheck] = None
        self.choosing = False  # the desktop's dialog is asked for a file
        self._reveal: Optional[str] = None  # the skill just installed, to be scrolled to once the list shows
        self.typed = ''
        self.page: Optional[SkillPage] = None
        self.question: Optional[Adw.AlertDialog] = None
        self.rows: Dict[tuple, ManagedRow] = {}  # those drawn, by `key`
        self._made: Dict[tuple, ManagedRow] = {}  # and those drawn before
        self._shape: Optional[list] = None  # which rows are drawn under which headings
        self._drawn: List[tuple] = []  # the groups drawn, each with the list of its rows
        self._faults: List[tuple] = []  # what is said under them
        self._add_actions()
        self.navigation = Adw.NavigationView()
        self.navigation.add(self._list_page())
        self.navigation.connect('popped', lambda _view, page: self._left(page))
        self.toasts = Adw.ToastOverlay(child=self.navigation)
        self.set_child(self.toasts)
        self.list_page.connect('shown', lambda *_args: self._show_new())
        self._disconnect = [lane.connect(self.offer_adding), self.directory.connect('skills', self.read),
                            self.directory.connect('settings', self._set)]
        self.connect('closed', lambda *_args: self._closed())
        self._read_setting()

    # Its parts.

    def _add_actions(self) -> None:
        """Add's entries, each enabled by what builds it, and More's."""
        group = Gio.SimpleActionGroup()
        self.adding: Dict[str, Gio.SimpleAction] = {}
        for name in ('add-github', 'add-zip', 'add-folder', 'search-skillsmp'):
            self.adding[name] = Gio.SimpleAction(name=name, enabled=False)
            group.add_action(self.adding[name])
        self.adding['add-github'].connect('activate', lambda *_args: self.begin(GitHubImport(self)))
        self.adding['add-zip'].connect('activate', lambda *_args: choose_zip(self))
        self.adding['add-folder'].connect('activate', lambda *_args: choose_folder(self))
        self.adding['search-skillsmp'].connect('activate', lambda *_args: self.search_skillsmp())
        self.check_action = Gio.SimpleAction(name='check-updates', enabled=False)
        self.check_action.connect('activate', lambda *_args: self.check_updates())
        self.refresh_action = Gio.SimpleAction(name='refresh')
        self.refresh_action.connect('activate', lambda *_args: self.read())
        group.add_action(self.check_action)
        group.add_action(self.refresh_action)
        self.offer_adding()
        self.insert_action_group('skills', group)

    def _list_page(self) -> Adw.NavigationPage:
        menu = Gio.Menu()
        for entry, name in ((_('From GitHub…'), 'add-github'), (_('From a Zip…'), 'add-zip'),
                            (_('From a Folder…'), 'add-folder'), (_('Search SkillsMP…'), 'search-skillsmp')):
            menu.append(entry, 'skills.' + name)
        self.add_button = Gtk.MenuButton(icon_name='list-add-symbolic', tooltip_text=_('Add'), menu_model=menu)
        more = Gio.Menu()
        more.append(_('Check for Updates'), 'skills.check-updates')
        more.append(_('Refresh'), 'skills.refresh')
        self.more_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'), menu_model=more)
        header = Adw.HeaderBar()
        header.pack_start(self.add_button)
        header.pack_end(self.more_button)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search skills'), hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search skills')])
        self.search.connect('search-changed', lambda entry: self.filter(entry.get_text()))
        self.loading = Gtk.Label(label=_('Loading…'), visible=False, css_classes=['dim-label'])
        finding = Gtk.Box(spacing=12)
        finding.append(self.search)
        finding.append(self.loading)
        self.check_line = Gtk.Box(spacing=12, visible=False)
        self.check_words = label('', hexpand=True)
        self.check_cancel = Gtk.Button(label=_('Cancel'), valign=Gtk.Align.CENTER)
        self.check_cancel.connect('clicked', lambda *_args: self.checking.cancel() if self.checking is not None else None)
        for part in (Adw.Spinner(valign=Gtk.Align.CENTER), self.check_words, self.check_cancel):
            self.check_line.append(part)
        self.failed = Gtk.Box(spacing=12, visible=False)
        self.failed_words = label('', 'error', hexpand=True)
        self.try_again = Gtk.Button(label=_('Try Again'), valign=Gtk.Align.CENTER)
        self.try_again.connect('clicked', lambda *_args: self.read())
        self.failed.append(self.failed_words)
        self.failed.append(self.try_again)
        self.nothing = label('', 'dim-label', visible=False)
        self.groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.more = label('', 'dim-label', visible=False)
        self.faults = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.faults.append(label(_('Not Read'), 'heading'))
        self.fault_list = boxed(_('Not Read'))
        self.faults.append(self.fault_list)
        self.more_faults = label('', 'dim-label', visible=False)
        self.faults.append(self.more_faults)
        # The further folders, written as Preferences writes a setting: on a lane of its own, in the order made.
        self.settings = Lane('TureenSettings')
        descriptor = default_registry().get(SKILL_FOLDERS)
        self.folders = SettingRow(self.engine, self.settings.submit, descriptor)
        further = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        further.append(label(_('Further Folders'), 'heading'))
        further.append(label(descriptor.help(), 'dim-label'))
        listed = boxed(_('Further Folders'))
        listed.append(self.folders.row)
        further.append(listed)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=12,
                          margin_start=12, margin_end=12)
        for child in (finding, self.check_line, self.failed, self.nothing, self.groups, self.more, self.faults, further):
            content.append(child)
        page = Adw.ToolbarView()
        page.add_top_bar(header)
        self.scroller = Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER)
        page.set_content(self.scroller)
        self.list_page = Adw.NavigationPage(title=_('Skill Manager'), tag='list', child=page)
        return self.list_page

    def window(self) -> Optional[Gtk.Window]:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def toast(self, words: str) -> None:
        if not self.requests.closed:
            self.toasts.add_toast(Adw.Toast(title=words, use_markup=False))

    def ask(self, heading: str, body: str, answer: str, then: Callable[[], Any],
            declined: Callable[[], Any] = lambda: None,
            appearance: Adw.ResponseAppearance = Adw.ResponseAppearance.DESTRUCTIVE) -> Adw.AlertDialog:
        """A question of two answers, Cancel its default: `then()` on the other one, `declined()` on Cancel. Returns it."""
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('go', answer)
        dialog.set_response_appearance('go', appearance)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def answered(_dialog, response):
            self.question = None
            if not self.requests.closed:
                (then if response == 'go' else declined)()
        dialog.connect('response', answered)
        self.question = dialog
        dialog.present(self)
        return dialog

    def tell(self, heading: str, body: str) -> None:
        """Say something too long for a toast."""
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response('close', _('Close'))

        def answered(*_args: Any) -> None:
            self.question = None
        dialog.connect('response', answered)
        self.question = dialog
        dialog.present(self)

    def _closed(self) -> None:
        for disconnect in self._disconnect:
            disconnect()
        self.folders.close()
        if self.page is not None:
            self.page.close()
        if self.importing is not None:
            self.importing.end()
        if self.searching is not None:
            self.searching.close()
        if self.checking is not None:
            self.checking.cancel()
        if self.question is not None:
            self.question.force_close()

    # Bringing skills in.

    def can_import(self) -> bool:
        return self.importing is None and not self.choosing and not self.lane.busy

    def offer_adding(self) -> None:
        for name in ('add-github', 'add-zip', 'add-folder'):
            self.adding[name].set_enabled(self.can_import())
        self.adding['search-skillsmp'].set_enabled(self.importing is None and not self.choosing and self.searching is None)
        if self.searching is not None:
            self.searching.offer()
        self.check_action.set_enabled(self.can_import())
        if self.page is not None:
            self.page.offer_updating()

    def check_updates(self, name: Optional[str] = None) -> None:
        """Ask GitHub whether the library's skills from there have an update, or the one of this name."""
        if self.can_import():
            self.checking = UpdateCheck(self, name)
            self.check_words.set_text('')
            self.check_cancel.set_sensitive(True)
            self.check_line.set_visible(True)
            self.offer_adding()

    def check_over(self) -> None:
        self.checking = None
        self.check_line.set_visible(False)

    def update_skill(self, name: str) -> None:
        """Fetch a skill of the library again from its branch and show what taking it would change."""
        if self.can_import():
            self.begin(UpdateImport(self, name))

    def search_skillsmp(self) -> None:
        """Show the search of SkillsMP over the list. Nothing is sent until the person searches."""
        self._clear()
        self.searching = SkillsMPPage(self)
        self.navigation.push(self.searching)
        self.offer_adding()

    def install_found(self, result: dict) -> None:
        """Fetch a result of SkillsMP's from GitHub, over the search; its review is any import's."""
        if self.can_import():
            via = {'kind': 'skillsmp', **({'page': result['page']} if 'page' in result else {})}
            bringing = GitHubImport(self, result['address'], via)
            self.begin(bringing)
            bringing.fetch(result['address'])

    def bring_in(self, name: str, kind: str, read: Callable[[Gio.Cancellable], tuple]) -> None:
        """Begin the import of what was chosen, over the list."""
        self.begin(SkillImport(self, name, kind, read))

    def begin(self, bringing: SkillImport) -> None:
        """Show an import's first page over the list; until it ends no other begins."""
        self._clear()
        self.importing = bringing
        self.navigation.push(bringing.page)
        self.offer_adding()

    def put_over(self, page: Adw.NavigationPage) -> None:
        """Show an import's page over the list, or the search it was begun from, in place of the one there."""
        self.navigation.replace([self.list_page, *([self.searching] if self.searching is not None else []), page])

    def go_back(self) -> None:
        """Show the page an import was begun over."""
        self.navigation.pop_to_page(self.searching if self.searching is not None else self.list_page)

    def import_over(self, bringing: SkillImport) -> None:
        if self.importing is bringing:
            self.importing = None
            self.offer_adding()

    def installed(self, made: List[dict]) -> None:
        """Say which skills were installed (`skills/install`) and what became of those replaced, and read the list again, to
        the first of them."""
        if not made:
            return
        name, count = visible_line(made[0]['skill']['name']), len(made)
        off = sum(not each['skill']['on'] for each in made)  # each as the one it replaced
        if count == 1:
            # Translators: {0} is the name of a skill.
            self.toast((_('{0} was installed. It is off, as the one it replaced was.') if off else
                        _('{0} was installed.')).format(name))
        else:
            words = ngettext('{0} skill was installed.', '{0} skills were installed.', count).format(count)
            self.toast(words if not off else words + ' ' + ngettext(
                '{0} of them is off, as the one it replaced was.', '{0} of them are off, as those they replaced were.',
                off).format(off))
        deleted = [visible_line(each['skill']['name']) for each in made if each['old'] == 'deleted']
        if deleted:
            # Translators: {0} is the name of a skill.
            self.toast(_('The old {0} could not be moved to the trash and was deleted.').format(deleted[0])
                       if len(deleted) == 1 else ngettext(
                           '{0} replaced skill could not be moved to the trash and was deleted.',
                           '{0} replaced skills could not be moved to the trash and were deleted.',
                           len(deleted)).format(len(deleted)))
        still = [visible(each['message']) for each in made if each.get('message')]
        if still:
            self.tell(_('Not everything was moved to the trash'), '\n\n'.join(still))
        self._reveal = made[0]['skill']['name']
        self.search.set_text('')
        self.filter('')
        self.read()

    def _show_new(self) -> None:
        """Scroll to the skill just installed, once, where the list shows and has been read; where it is not among the rows
        drawn it is forgotten."""
        if self._reveal is None or self.reading or self.navigation.get_visible_page() is not self.list_page:
            return
        name, self._reveal = self._reveal, None
        row = next((row for each, row in self.rows.items() if each[0] == LIBRARY and row.skill['name'] == name), None)
        if row is not None:
            self._scroll_to(row)

    def _scroll_to(self, row: ManagedRow) -> None:
        """Scroll to a row and give it the keyboard, once it is laid out; not where the list shows no longer."""
        def laid(_row: Gtk.Widget, _clock: Any) -> bool:
            if row.get_root() is None or self.navigation.get_visible_page() is not self.list_page:
                return False
            if not row.get_height():
                return True
            self.scroller.get_child().scroll_to(row, None)
            row.grab_focus()
            return False
        row.add_tick_callback(laid)

    # The engine.

    def call(self, work: Callable[[], Any], then: Callable[[Any, Any], Any]) -> None:
        """Make a call on a worker, then `then(result, error)` on the main loop, unless the dialog closed meanwhile."""
        self.directory.call(work, lambda result, error: None if self.requests.closed else then(result, error))

    def read(self) -> None:
        """Read the list again."""
        if self.requests.closed:
            return
        if self.reading:
            self._again = True
            return
        self.reading, self._again = True, False
        self.loading.set_visible(True)
        engine = self.engine

        def done(found: Optional[dict], error: Any) -> None:
            self.reading = False
            if self._again:
                self.read()
                return
            self.loading.set_visible(False)
            self.failed.set_visible(error is not None)
            if found is None:
                self.failed_words.set_text(said(error))
                return
            self.found = found
            self.draw()
            self._show_new()
            page = self.page
            if page is not None:
                page.listed(next((skill for skill in found['skills'] if key(skill) == key(page.skill)), None),
                            self._others(page.skill))
        self.call(lambda: engine.list_skills(), done)

    def update(self, skill: dict, change: dict, then: Callable[[Optional[dict], Any], Any]) -> None:
        """Make a change of a skill (`skills/update`), then `then(its row, error)`. The list is read again where it was
        refused, or was made to another folder of the skill's name."""
        engine, given = self.engine, {**naming(skill), **change}

        def done(made: Optional[dict], error: Any) -> None:
            if self.reading:
                self._again = True  # what is being read may be from before it
            row = made['skill'] if made is not None else None
            if row is not None:
                if change.get('on') and row['hasScripts'] and not row['scriptsAllowed']:
                    self.toast(_('It has scripts, and they may not run.'))
                self._keep(row)
                if row['folder'] != skill['folder']:  # one of its name came before it since the list was read
                    # Translators: {0} is the name of a skill.
                    self.toast(_('Another folder named {0} is the one in use, and it was switched.').format(
                        visible_line(skill['name'])))
            if row is None or row['folder'] != skill['folder']:
                self.read()
            then(row, error)
        self.call(lambda: engine.update_skill(given), done)

    def _keep(self, skill: dict) -> None:
        """Show a skill as a call gave it; what it changes of others comes with the notice's read."""
        if self.found is not None:
            self.found = {**self.found, 'skills': [skill if key(row) == key(skill) else row
                                                   for row in self.found['skills']]}
        row = self.rows.get(key(skill))
        if row is not None:
            row.show_skill(skill)

    def _turned(self, row: ManagedRow, on: bool) -> None:
        def done(made: Optional[dict], error: Any) -> None:
            row.wait(False)
            if made is None or key(made) != key(row.skill):
                row.show_skill(row.skill)
            if error is not None:
                self.toast(said(error))
        row.wait(True)
        self.update(row.skill, {'on': on}, done)

    # The further folders.

    def _set(self, keys: Any) -> None:
        if SKILL_FOLDERS in keys:
            self._read_setting()
            self.read()

    def _read_setting(self) -> None:
        engine = self.engine

        def work():
            try:
                found = engine.get_settings({'keys': [SKILL_FOLDERS]})['values'][SKILL_FOLDERS]
                self.requests.deliver(self.folders.refresh, found['value'], found['layer'])
            except Exception as exc:
                self.requests.deliver(self.folders.failed, said(exc))
        self.settings.submit(work)

    # Drawing.

    def filter(self, words: str) -> None:
        """Show the rows whose name or description holds `words`, case aside."""
        words = words.strip().casefold()
        if words != self.typed:
            self.typed = words
            self.draw()

    def _holds(self, skill: dict) -> bool:
        return self.typed in skill['name'].casefold() or self.typed in skill['description'].casefold()

    def draw(self) -> None:
        """Draw what was read and the field holds."""
        if self.found is None:
            return
        held = [skill for skill in self.found['skills'] if self._holds(skill)]
        shown: Dict[tuple, dict] = {}
        for skill in held:
            if len(shown) == MOST:
                break
            shown.setdefault(key(skill), skill)
        by_place: Dict[tuple, list] = {}
        for each, skill in shown.items():
            by_place.setdefault(each[:2], []).append(each)
            row = self._made.get(each)
            if row is None:
                self._made[each] = ManagedRow(skill, self._turned)
            elif not row.busy:
                row.show_skill(skill)
        shape = list(by_place.items())
        if shape != self._shape:
            self._lay(shape, shown)
        self.nothing.set_text(_('No skill holds these words.') if self.typed else _('No skill was found.'))
        self.nothing.set_visible(not shown)
        # Translators: at the end of a list of skills too long to draw; {0} is how many are not drawn.
        self.more.set_text(_('{0} more. Find one by its name.').format(len(held) - len(shown)))
        self.more.set_visible(len(held) > len(shown))
        self._draw_faults()

    def _lay(self, shape: list, shown: Dict[tuple, dict]) -> None:
        """Put the rows under their headings anew; the keyboard goes back to the row that had it."""
        had = next(((row, held) for row in self.rows.values() for held in (row.switch, row) if held.is_focus()), None)
        for group, listed in self._drawn:
            listed.remove_all()  # a row belongs to one list at a time
            self.groups.remove(group)
        self._shape, self._drawn, self.rows = shape, [], {}
        for _place, keys in shape:
            heading = visible_line(place_words(shown[keys[0]]))
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            group.append(label(heading, 'heading'))
            listed = boxed(heading)
            listed.connect('row-activated', self._activated)
            for each in keys:
                self.rows[each] = self._made[each]
                listed.append(self._made[each])
            group.append(listed)
            self.groups.append(group)
            self._drawn.append((group, listed))
        if len(self._made) > 2 * MOST:
            self._made = dict(self.rows)
        if had is not None and had[0] in self.rows.values():
            had[1].grab_focus()

    def _draw_faults(self) -> None:
        """The folders that hold no skill and the places not read, or not whole, each with why."""
        found = self.found or {'unread': (), 'places': ()}
        faults = [(folder['folder'], note_words(SimpleNamespace(**folder['reason']))) for folder in found['unread']]
        for place in found['places']:
            words = place_words(place)
            title = _('{0} ({1})').format(words, place['path']) if place['place'] == LIBRARY else words
            if place['state'] != 'read':
                faults.append((title, place_state_words(place['state'])))
            elif place['cut']:
                faults.append((title, _('Not all of {0} was looked through, as it holds too much or took too long: a skill '
                                        'there may be missing from this list.').format(words)))
        if faults == self._faults:
            return
        self._faults = faults
        self.fault_list.remove_all()
        for title, words in faults[:MOST]:
            self.fault_list.append(fact(title, words))
        self.more_faults.set_text(_('and {0} more').format(len(faults) - MOST))
        self.more_faults.set_visible(len(faults) > MOST)
        self.faults.set_visible(bool(faults))

    # One skill.

    def _others(self, skill: dict) -> List[dict]:
        """The other rows of a skill's name."""
        return [row for row in (self.found or {'skills': ()})['skills']
                if row['name'] == skill['name'] and row['folder'] != skill['folder']]

    def _activated(self, _list: Gtk.ListBox, row: ManagedRow) -> None:
        if self.page is None and self.importing is None and self.searching is None:  # else a page is on its way over the list
            self.open_skill(row.skill)

    def open_skill(self, skill: dict) -> SkillPage:
        """Show a skill's page over the list, in place of the page there is."""
        self._clear()
        self.page = SkillPage(self, skill, self._others(skill))
        self.navigation.push(self.page)
        return self.page

    def _clear(self) -> None:
        """Take the page there is from over the list."""
        if self.page is not None:
            self.page.close()
            self.page = None
            self.navigation.replace_with_tags(['list'])

    def leave(self, page: SkillPage) -> None:
        if self.page is page:
            self.navigation.pop_to_tag('list')

    def _left(self, page: Adw.NavigationPage) -> None:
        if page is self.page:
            self.page.close()
            self.page = None
        elif page is self.searching:
            self.searching.close()
            self.searching = None
            self.offer_adding()
        elif self.importing is not None:
            self.importing.left_page(page)
