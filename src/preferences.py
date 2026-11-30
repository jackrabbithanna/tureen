"""The Preferences dialog: the settings something reads today, and nothing else.

Descriptor-built rows are placed by their descriptors' groups, and only where a descriptor says it is shown.
Values kept as a column of another table have their own row classes, listed in `COLUMN_ROWS`, with the same
apply-at-once behaviour. Every row writes the value for every profile; a per-profile editor is not built yet.
Everything is read and written through the engine's calls (`settings/...`, `hosts/update`) on a worker, and a
change made anywhere comes back as its notice.
"""
import logging
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

from .drafts import Lane
from .engine.errors import EngineError
from .settings_descriptors import GENERAL, Group
from .settings_registry import default_registry
from .widgets.setting_rows import SettingRow

log = logging.getLogger(__name__)

HOSTS = Group('hosts', GENERAL, lambda: _('Hosts'))


class DefaultHostRow:
    """`hosts.is_default`, chosen among the configured hosts. New tabs start with it. The window tells the row of
    a change to the directory's hosts, its own among them."""

    def __init__(self, context):
        self.context = context
        self.hosts = []
        self.closed = False
        self.row = Adw.ComboRow(title=_('Default Host'), subtitle=_('New tabs start with this host.'))
        self._handler = self.row.connect('notify::selected', self._picked)
        self.refresh()

    def refresh(self):
        self.hosts = list(self.context.directory.hosts)
        names = [host['name'] for host in self.hosts] or [_('No hosts configured')]
        # With no host marked, new tabs start with the first, so that is the one shown.
        selected = next((i for i, host in enumerate(self.hosts) if host['default']), 0)
        self.row.handler_block(self._handler)
        try:
            self.row.set_model(Gtk.StringList.new(names))
            self.row.set_selected(selected)
        finally:
            self.row.handler_unblock(self._handler)
        self.row.set_sensitive(bool(self.hosts))

    def _picked(self, *args):
        index = self.row.get_selected()
        if index >= len(self.hosts) or self.hosts[index]['default']:
            return
        directory, host_id = self.context.directory, self.hosts[index]['id']

        def work():
            listing = None
            try:
                self.context.engine.update_host({'id': host_id, 'isDefault': True})
            except EngineError:
                pass  # removed meanwhile: the row shows the hosts as they are now
            except Exception:
                log.exception('The default host could not be set')
            try:
                listing = directory.fetch()
            except Exception:
                log.exception('The hosts could not be read')
            GLib.idle_add(self._written, listing)
        self.context.services.control.submit(work)

    def _written(self, listing):
        if listing is not None:
            self.context.directory.apply(listing)  # tells the window, which tells this row
        if not self.closed:
            self.refresh()
        return False

    def close(self):
        self.closed = True


# The rows for values that are columns of other tables, by the group they are shown in.
COLUMN_ROWS = ((HOSTS, DefaultHostRow),)


class PreferencesDialog(Adw.PreferencesDialog):
    """The settings the window's engine keeps, by the descriptors of `registry` (the application's without)."""
    __gtype_name__ = 'TureenPreferencesDialog'

    def __init__(self, context, registry=None, **kwargs):
        super().__init__(title=_('Preferences'), **kwargs)
        self.context = context
        self.engine = context.engine
        # The settings' reads and writes, one after another in the order asked, as the store's writer kept them.
        self.lane = Lane('TureenSettings')
        self._pages = {}
        self._groups = {}
        self.column_rows = []
        for group, kind in COLUMN_ROWS:
            row = kind(context)
            self._group(group).add(row.row)
            self.column_rows.append(row)
        self.setting_rows = {}
        for descriptor in registry or default_registry():
            if descriptor.shown:
                row = SettingRow(self.engine, self.lane.submit, descriptor)
                self._group(descriptor.group).add(row.row)
                self.setting_rows[descriptor.key] = row
        self.closed = False
        self._unsubscribe = context.directory.connect('settings', self._changed)
        self.connect('closed', self._closed)
        self._load(list(self.setting_rows))

    def _group(self, group):
        if group.id not in self._groups:
            if group.page.id not in self._pages:
                page = Adw.PreferencesPage(name=group.page.id, title=group.page.title(), icon_name=group.page.icon)
                self.add(page)
                self._pages[group.page.id] = page
            widget = Adw.PreferencesGroup(title=group.title())
            self._pages[group.page.id].add(widget)
            self._groups[group.id] = widget
        return self._groups[group.id]

    @property
    def loaded(self):
        """Whether every row has its value."""
        return all(row.loaded for row in self.setting_rows.values())

    def _changed(self, keys):
        self._load([key for key in keys if key in self.setting_rows])

    def _load(self, keys):
        """Read the values of `keys` on a worker, and show them."""
        if not keys:
            return

        def work():
            try:
                values = self.engine.get_settings({'keys': keys})['values']
            except Exception as exc:
                log.exception('The settings could not be read')
                GLib.idle_add(self._failed, keys, str(exc) or _('Error occurred.'))
                return
            GLib.idle_add(self._refresh, values)
        self.lane.submit(work)  # after the writes asked before it, so it never shows an older value

    def _failed(self, keys, message):
        if not self.closed:
            for key in keys:
                self.setting_rows[key].failed(message)
        return False

    def _refresh(self, values):
        if not self.closed:
            for key, found in values.items():
                self.setting_rows[key].refresh(found['value'], found['layer'])
        return False

    def hosts_changed(self):
        """A host was added, edited or removed, or the default host changed, here or elsewhere."""
        if not self.closed:
            for row in self.column_rows:
                row.refresh()

    def _closed(self, *args):
        if self.closed:
            return
        self.closed = True
        self._unsubscribe()
        for row in [*self.setting_rows.values(), *self.column_rows]:
            row.close()
