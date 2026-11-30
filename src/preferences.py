"""The Preferences dialog: the settings something reads today, and nothing else.

Descriptor-built rows are placed by their descriptors' groups, and only where a descriptor says it is shown.
Values kept as a column of another table have their own row classes, listed in `COLUMN_ROWS`, with the same
apply-at-once behaviour. Every row writes the value for every profile; a per-profile editor is not built yet.
"""
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

from .settings_descriptors import GENERAL, Group
from .widgets.setting_rows import SettingRow

HOSTS = Group('hosts', GENERAL, lambda: _('Hosts'))


class DefaultHostRow:
    """`hosts.is_default`, chosen among the configured hosts. New tabs start with it. The window tells the row of
    a change made in the host manager, and the row tells the window of its own."""

    def __init__(self, storage, hosts_changed):
        self.storage, self.hosts_changed = storage, hosts_changed
        self.hosts = []
        self.closed = False
        self.row = Adw.ComboRow(title=_('Default Host'), subtitle=_('New tabs start with this host.'))
        self._handler = self.row.connect('notify::selected', self._picked)
        self.refresh()

    def refresh(self):
        self.hosts = self.storage.get_all_hosts()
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
        self.storage.submit(self.storage.set_default_host, self.hosts[index]['id'], on_done=self._written)

    def _written(self):
        if not self.closed:
            self.refresh()
        self.hosts_changed()

    def close(self):
        self.closed = True


# The rows for values that are columns of other tables, by the group they are shown in.
COLUMN_ROWS = ((HOSTS, DefaultHostRow),)


class PreferencesDialog(Adw.PreferencesDialog):
    """The settings of the window's storage. `hosts_changed` is called after the default host changes here."""
    __gtype_name__ = 'TureenPreferencesDialog'

    def __init__(self, storage, hosts_changed=lambda: None, **kwargs):
        super().__init__(title=_('Preferences'), **kwargs)
        self.storage = storage
        self._pages = {}
        self._groups = {}
        self.column_rows = []
        for group, kind in COLUMN_ROWS:
            row = kind(storage, hosts_changed)
            self._group(group).add(row.row)
            self.column_rows.append(row)
        self.setting_rows = {}
        for descriptor in storage.settings.registry:
            if descriptor.shown:
                row = SettingRow(storage, descriptor)
                self._group(descriptor.group).add(row.row)
                self.setting_rows[descriptor.key] = row
        self.closed = False
        self._unsubscribe = storage.settings.subscribe(self._changed)
        self.connect('closed', self._closed)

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

    def _changed(self, change):
        # On the thread that wrote it.
        if change.table == 'settings' and change.key in self.setting_rows:
            GLib.idle_add(self._refresh, change.key)

    def _refresh(self, key):
        if not self.closed:
            self.setting_rows[key].refresh()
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
