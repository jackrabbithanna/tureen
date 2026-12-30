"""The settings file in the window (step 9, WP-229): its export and its import from Preferences' General page, and
the confirmation of what an import leaves waiting.

**Export** asks where to save (`Gtk.FileDialog.save`, offering `FILE_NAME`), then on a worker makes
`settings/export`, reads the artifact it answers as a chat's export is read (`artifacts.read_whole`, which lets it
go) and writes the file as a chat's export writes one; then says where it wrote, and that no key or other secret is
in the file. Cancelled, nothing happens; a write that fails is said in its own words.

**Import** asks for a file (`Gtk.FileDialog.open`, JSON files or all files) and reads it on a worker, at most one
byte more than a settings file may hold: a larger one is refused here, in the engine's words, before any call. Then it
is written as an artifact (`artifacts.write_whole`) and `settings/import` is made with its base name. A file the
engine refuses is said in its words, which name the field, in an alert; so is a lost connection. Changes left
waiting open the confirmation at once; with none waiting, what was set is said, or that the file changes nothing.

**The confirmation** (`ImportConfirm`): one import at a time, under the file's name; first what the import set
(`Applied`), then each change that waits, in words (`import_words`), grouped by kind in the order the engine applies
them, each with a switch, off to begin with; a change that cannot be imported here has none and says why. Apply
Selected (while a switch is on) makes `settings/confirmImport` on a worker, the dialog working meanwhile, and then says
what came of it: how many were applied, each refused with why, each that had come to be so meanwhile. Dismiss
dismisses the import (`accept: []`). Closing the dialog otherwise leaves the import waiting, offered again.

**When it is offered** (`SettingsImports`, one for each window, and one of its own for a Preferences dialog made with
no window): right after the window's own import; on `notifications/settings/import_waiting` (a command's import, while
the window is open), on the window becoming active and on its attaching to the daemon again, by a toast whose Review…
opens it: once for each import a window was told of, and never for its own. Preferences' row says how many imports
wait and its Review… opens the oldest; one that ends by Apply Selected or Dismiss opens the next, oldest first."""
import logging
from gettext import gettext as _, ngettext
from typing import Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk

from ..engine.artifacts import read_whole, write_whole
from ..engine.connection import ConnectionClosed
from ..engine.errors import ImportNotFoundError
from ..import_words import (MOST_BYTES, applied_words, details, grouped, kind_title, nothing_words, no_secret_words,
                            project_rules_words, title, too_large_words)
from ..settings_registry import default_registry
from .json_view import json_filter
from .timeline import plain, visible_line

log = logging.getLogger(__name__)

# The name an export is offered under (`cli.settings.FILE_NAME`), and the media type of the file.
FILE_NAME = 'tureen-settings.json'
MEDIA_TYPE = 'application/json'


class TooLarge(Exception):
    """A file larger than a settings file may be: refused here, before any call."""


def failure_words(error) -> str:
    """Why a call gave no answer: a lost connection in the window's words, anything else in its own."""
    if isinstance(error, ConnectionClosed):
        return _('The connection to Tureen’s background service was lost before it answered.')
    if isinstance(error, GLib.Error):
        return error.message or _('Error occurred.')
    return str(error) or _('Error occurred.')


def imports_words(count: int) -> str:
    """How many imports wait, as Preferences' row and a notice of several say it."""
    return ngettext('{count} import waits for confirmation', '{count} imports wait for confirmation',
                    count).format(count=count)


def _read(file: Gio.File) -> bytes:
    """A file's bytes, at most one more than a settings file holds, so that a larger one is said to be."""
    most = MOST_BYTES + 1
    stream, pieces, size = file.read(None), [], 0
    try:
        while size < most:
            piece = stream.read_bytes(most - size, None).get_data() or b''
            if not piece:
                break
            pieces.append(piece)
            size += len(piece)
    finally:
        stream.close(None)
    return b''.join(pieces)


class SettingsImports:
    """See the module. `window`, when given, is the one the notice is shown in and whose becoming active reads the
    imports again; without, nothing is offered but by Preferences' row. `waiting` is what `settings/imports` gave
    last, oldest first."""

    def __init__(self, context, window=None) -> None:
        self.context, self.engine, self.directory = context, context.engine, context.directory
        self.window = window
        self.registry = default_registry()
        self.waiting: list = []
        self.offered: set = set()  # the imports the notice was shown for, or the confirmation opened on
        self.view: Optional['ImportConfirm'] = None
        self.toast: Optional[Adw.Toast] = None
        self.alert: Optional[Adw.AlertDialog] = None
        self.closed = False
        # While the window's own import is made: a notice meanwhile is read once it is answered, its own then known.
        self.importing = False
        self._noticed_meanwhile = False
        self._reading = self._again = self._offer = False
        self._then: list = []
        self._listeners: list = []
        self._disconnect = [self.directory.connect('imports', self._noticed)]
        if window is not None:
            handler = window.connect('notify::is-active', self._activated)
            self._disconnect.append(lambda: window.disconnect(handler))
            window.connect('destroy', lambda *_args: self.close())

    def connect(self, callback: Callable[[list], None]) -> Callable[[], None]:
        """Call `callback(waiting)` each time the imports that wait are read. Returns the disconnecter."""
        self._listeners.append(callback)

        def disconnect():
            if callback in self._listeners:
                self._listeners.remove(callback)
        return disconnect

    # Reading the imports that wait, and the notice.

    def read(self, offer: bool = False, then: Optional[Callable[[], None]] = None) -> None:
        """`settings/imports` on a worker, one read at a time; the listeners told, then the notice offered where
        `offer`, then `then()`."""
        if self.closed:
            return
        self._offer = self._offer or offer
        if then is not None:
            self._then.append(then)
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.directory.call(self.engine.waiting_imports, self._read)

    def _read(self, found, error) -> None:
        self._reading = False
        if self.closed:
            return
        if self._again:
            self.read()
            return
        offer, self._offer = self._offer, False
        then, self._then = self._then, []
        if found is not None:
            self.waiting = sorted(found.get('imports') or [], key=lambda entry: entry.get('at') or '')
            for callback in list(self._listeners):
                callback(self.waiting)
        elif error is not None:
            log.info('The imports that wait could not be read (%s)', type(error).__name__)
        if offer:
            self.offer()
        for callback in then:
            callback()

    def _noticed(self, _params) -> None:
        if self.importing:
            self._noticed_meanwhile = True
            return
        self.read(offer=True)

    def _activated(self, *_args) -> None:
        if self.window is not None and self.window.is_active():
            self.read(offer=True)

    def attached(self) -> None:
        """The window attached to the daemon again: what waits there is offered."""
        self.read(offer=True)

    def offer(self) -> None:
        """The notice, for each import that waits and has not been offered in this window: a toast, never a dialog
        over what the person is doing; Review… opens the confirmation. None while one is open."""
        if self.window is None or self.view is not None or self.closed:
            return
        new = [entry for entry in self.waiting if entry['importId'] not in self.offered]
        if not new:
            return
        self.offered.update(entry['importId'] for entry in new)
        if len(new) == 1:
            count = len(new[0].get('waiting') or ())
            words = ngettext('{filename}: {count} change waits for confirmation',
                             '{filename}: {count} changes wait for confirmation', count).format(
                filename=visible_line(new[0]['filename']), count=count)
        else:
            words = imports_words(len(new))
        if self.toast is not None:
            self.toast.dismiss()
        self.toast = Adw.Toast(title=words, button_label=_('Review…'), use_markup=False)
        self.toast.connect('button-clicked', lambda *_args: self.review())
        self.window.toast_overlay.add_toast(self.toast)

    # The confirmation.

    def review(self, parent: Optional[Gtk.Widget] = None) -> None:
        """Open the confirmation of the oldest import that waits, read again first."""
        if self.closed:
            return
        if self.view is not None:
            self.view.present(parent or self.window)
            return
        def oldest() -> None:
            if self.waiting:
                self.show(self.waiting[0], parent)
        self.read(then=oldest)

    def show(self, entry: dict, parent: Optional[Gtk.Widget] = None) -> Optional['ImportConfirm']:
        """The confirmation of one import (`{importId, filename, applied, waiting}`); the one open, if any."""
        if self.closed:
            return None
        if self.view is None:
            self.offered.add(entry['importId'])
            self.view = ImportConfirm(self, entry, parent)
            if self.toast is not None:
                self.toast.dismiss()
        self.view.present(parent or self.window)
        return self.view

    def view_closed(self, view: 'ImportConfirm') -> None:
        """A confirmation closed: the imports read again; after one ended by Apply Selected or Dismiss, the next
        oldest is opened."""
        if self.view is not view:
            return
        self.view = None
        parent = view.parent

        def next_one():
            if view.concluded and self.waiting and self.view is None:
                self.show(self.waiting[0], parent)
            else:
                self.offer()
        self.read(then=next_one)

    # Export and import.

    @staticmethod
    def _window_of(widget: Optional[Gtk.Widget]) -> Optional[Gtk.Window]:
        root = widget.get_root() if widget is not None else None
        return root if isinstance(root, Gtk.Window) else None

    def export(self, parent: Optional[Gtk.Widget], said: Callable[[str, bool], None]) -> None:
        """Ask where to save the settings file and write it there (see the module); `said(words, failed)`."""
        dialog = Gtk.FileDialog(title=_('Export Settings'), initial_name=FILE_NAME)
        engine = self.engine

        def chosen(dialog, result):
            try:
                file = dialog.save_finish(result)
            except GLib.Error:
                return
            if file is None or self.closed:
                return

            def write():
                made = engine.export_settings()
                data, _media_type = read_whole(engine, made['artifactId'])
                file.replace_contents(data, None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None)
                return file.get_path() or file.get_uri(), made['projectRules']

            def written(found, error):
                if self.closed:
                    return
                if error is not None:
                    said(failure_words(error), True)
                    return
                path, left = found
                said('\n'.join(line for line in (_('Written: {0}').format(visible_line(path)), no_secret_words(),
                                                 project_rules_words(left)) if line), False)
            self.directory.call(write, written)
        dialog.save(self._window_of(parent), None, chosen)

    def choose_import(self, parent: Optional[Gtk.Widget], said: Callable[[str, bool], None]) -> None:
        """Ask for a settings file and import it (see the module); `said(words, failed)` for what is said in place."""
        dialog = Gtk.FileDialog(title=_('Import Settings'))
        filters = json_filter()
        everything = Gtk.FileFilter(name=_('All files'))
        everything.add_pattern('*')
        filters.append(everything)
        dialog.set_filters(filters)

        def chosen(dialog, result):
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return
            if file is None or self.closed:
                return
            self.import_file(file, parent, said)
        dialog.open(self._window_of(parent), None, chosen)

    def import_file(self, file: Gio.File, parent: Optional[Gtk.Widget], said: Callable[[str, bool], None]) -> None:
        """Read `file`, then import it, on a worker."""
        engine, name = self.engine, file.get_basename() or FILE_NAME

        def work():
            try:
                data = _read(file)
            except GLib.Error as exc:
                raise OSError(_('{0} could not be read: {1}').format(name, exc.message)) from None
            if len(data) > MOST_BYTES:
                raise TooLarge(too_large_words(name))
            artifact = write_whole(engine, data, MEDIA_TYPE)['artifactId']
            return engine.import_settings({'artifactId': artifact, 'filename': name})

        def done(found, error):
            self.importing = False
            meanwhile, self._noticed_meanwhile = self._noticed_meanwhile, False
            if self.closed:
                return
            if error is not None:
                self.refused(failure_words(error), parent)
            elif found.get('importId'):
                self.offered.add(found['importId'])
                self.show({'importId': found['importId'], 'filename': name, 'applied': found.get('applied') or [],
                           'waiting': found.get('waiting') or []}, parent)
            else:
                applied = found.get('applied') or []
                said(ngettext('{filename}: {count} setting applied.', '{filename}: {count} settings applied.',
                              len(applied)).format(filename=visible_line(name), count=len(applied))
                     if applied else nothing_words(), False)
            if meanwhile:
                self.read(offer=True)
            else:
                self.read()
        self.importing = True
        self.directory.call(work, done)

    def refused(self, words: str, parent: Optional[Gtk.Widget]) -> None:
        """A file not imported, in the engine's words, which name the field: an alert."""
        alert = Adw.AlertDialog(heading=_('Settings File Not Imported'), body=plain(words))
        alert.add_response('close', _('Close'))
        alert.set_close_response('close')
        self.alert = alert
        alert.present(parent or self.window)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self._listeners = []
        if self.view is not None:
            self.view.dialog.force_close()


class ImportConfirm:
    """The confirmation of one import (see the module). `entry` is `{importId, filename, applied, waiting}`, as
    `settings/imports` and `settings/import` give it; `parent`, the widget it is presented over."""

    def __init__(self, owner: SettingsImports, entry: dict, parent: Optional[Gtk.Widget] = None) -> None:
        self.owner, self.entry, self.parent = owner, entry, parent
        self.import_id = entry['importId']
        self.concluded = False  # applied or dismissed: the import no longer waits
        self.working = False
        self.switches: dict = {}  # a change's id -> its switch
        self.rows: dict = {}  # a change's id -> its row
        self.result: Optional[dict] = None  # what `settings/confirmImport` answered
        registry = owner.registry
        directory = owner.directory

        def tool_title(name):
            found = directory.tool(name)
            return found['title'] if found else name
        # Every title and detail line is one line as shown (`visible_line`: a newline, a return or a tab in a value
        # shown as its code point), so that a value from the file cannot look like another field or change.
        self.titles = {change['id']: visible_line(title(change, registry, tool_title))
                       for change in entry.get('waiting') or ()}
        self.dialog = Adw.Dialog(title=_('Import Settings'), content_width=600, content_height=680)
        self.page = Adw.PreferencesPage()
        # A group's title is markup: the file's name, from a file or a command's import, is escaped.
        head = Adw.PreferencesGroup(title=GLib.markup_escape_text(visible_line(entry['filename'])),
                                    description=_('Switch on each change to apply. Dismiss applies none of them.'))
        self.notice = Gtk.Label(wrap=True, xalign=0, visible=False, selectable=True)
        head.add(self.notice)
        self.page.add(head)
        applied = entry.get('applied') or []
        self.applied_group = None
        if applied:
            self.applied_group = Adw.PreferencesGroup(title=_('Applied'))
            for found in applied:
                self.applied_group.add(Adw.ActionRow(title=visible_line(applied_words(found, registry)),
                                                     use_markup=False,
                                                     title_lines=0))
            self.page.add(self.applied_group)
        self.groups: dict = {}
        for kind, changes in grouped(entry.get('waiting') or ()):
            group = Adw.PreferencesGroup(title=kind_title(kind))
            for change in changes:
                group.add(self._row(change, registry, tool_title))
            self.groups[kind] = group
            self.page.add(group)
        self.dismiss_button = Gtk.Button(label=_('Dismiss'))
        self.dismiss_button.connect('clicked', lambda _button: self.dismiss())
        self.apply_button = Gtk.Button(label=_('Apply Selected'), css_classes=['suggested-action'], sensitive=False)
        self.apply_button.connect('clicked', lambda _button: self.apply())
        self.close_button = Gtk.Button(label=_('Close'), visible=False)
        self.close_button.connect('clicked', lambda _button: self.dialog.close())
        self.spinner = Adw.Spinner(visible=False)
        header = Adw.HeaderBar()
        header.pack_start(self.dismiss_button)
        header.pack_end(self.apply_button)
        header.pack_end(self.close_button)
        header.pack_end(self.spinner)
        self.toolbar = Adw.ToolbarView(content=self.page)
        self.toolbar.add_top_bar(header)
        self.dialog.set_child(self.toolbar)
        self.dialog.connect('closed', lambda *_args: owner.view_closed(self))

    def _row(self, change: dict, registry, tool_title) -> Adw.ActionRow:
        lines = details(change, registry, tool_title)
        row = Adw.ActionRow(title=self.titles[change['id']], use_markup=False, title_lines=0, subtitle_lines=0)
        if lines:
            row.set_subtitle('\n'.join(visible_line(line) for line in lines))
        if change.get('importable', True):
            switch = Gtk.Switch(active=False, valign=Gtk.Align.CENTER)
            switch.update_property([Gtk.AccessibleProperty.LABEL], [self.titles[change['id']]])
            switch.connect('notify::active', lambda *_args: self._switched())
            row.add_suffix(switch)
            row.set_activatable_widget(switch)
            self.switches[change['id']] = switch
        self.rows[change['id']] = row
        return row

    def present(self, parent: Optional[Gtk.Widget]) -> None:
        self.dialog.present(parent)

    def selected(self) -> list:
        """The ids of the changes switched on, in the order listed."""
        return [change_id for change_id, switch in self.switches.items() if switch.get_active()]

    def _switched(self) -> None:
        self.apply_button.set_sensitive(bool(self.selected()) and not self.working and not self.concluded)

    def _say(self, words: str, failed: bool = False) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_css_classes(['error'] if failed else ['dim-label'])
        self.notice.set_visible(bool(words))

    def _busy(self, working: bool) -> None:
        self.working = working
        self.spinner.set_visible(working)
        self.dismiss_button.set_sensitive(not working)
        for switch in self.switches.values():
            switch.set_sensitive(not working)
        self._switched()

    def apply(self) -> None:
        """Apply the changes switched on, on a worker (see the module)."""
        accept = self.selected()
        if self.working or self.concluded or not accept:
            return
        self._busy(True)
        self._say(_('Applying…'))
        self.owner.directory.call(self.owner.engine.confirm_import, self._applied,
                                  {'importId': self.import_id, 'accept': accept})

    def dismiss(self) -> None:
        """Dismiss the import, nothing of it applied."""
        if self.working or self.concluded:
            return
        self._busy(True)
        self.owner.directory.call(self.owner.engine.confirm_import, self._dismissed,
                                  {'importId': self.import_id, 'accept': []})

    def _failed(self, error) -> None:
        """A confirmation that gave no answer: an import that no longer waits ends this one; a lost connection
        leaves it as it was, to be tried again."""
        self._busy(False)
        self._say(failure_words(error), True)
        if isinstance(error, ImportNotFoundError):
            self._ended()

    def _dismissed(self, _found, error) -> None:
        if error is not None:
            self._failed(error)
            return
        self.concluded = True
        self.dialog.force_close()

    def _applied(self, found, error) -> None:
        if error is not None:
            self._failed(error)
            return
        self.result = found
        self._busy(False)
        self._ended()
        page = Adw.PreferencesPage()
        applied, refused = found.get('applied') or [], found.get('refused') or []
        unchanged = found.get('unchanged') or []
        done = Adw.PreferencesGroup(title=ngettext('{count} change applied', '{count} changes applied',
                                                   len(applied)).format(count=len(applied)))
        for change_id in applied:
            done.add(Adw.ActionRow(title=self._title(change_id), use_markup=False, title_lines=0))
        page.add(done)
        if refused:
            group = Adw.PreferencesGroup(title=_('Not Applied'))
            for item in refused:
                group.add(Adw.ActionRow(title=self._title(item['id']),
                                        subtitle=visible_line(item.get('reason') or ''), use_markup=False,
                                        title_lines=0, subtitle_lines=0))
            page.add(group)
        if unchanged:
            group = Adw.PreferencesGroup(title=_('Already So Here'))
            for change_id in unchanged:
                group.add(Adw.ActionRow(title=self._title(change_id), use_markup=False, title_lines=0))
            page.add(group)
        self.result_page = page
        self.toolbar.set_content(page)

    def _title(self, change_id: str) -> str:
        """A change's title as listed, or its id as the answer gives it, on one line."""
        return self.titles.get(change_id) or visible_line(change_id)

    def _ended(self) -> None:
        """The import no longer waits: only Close is left."""
        self.concluded = True
        self.dismiss_button.set_visible(False)
        self.apply_button.set_visible(False)
        self.close_button.set_visible(True)
        for switch in self.switches.values():
            switch.set_sensitive(False)
        if self.notice.get_text() == _('Applying…'):
            self._say('')
