"""Preferences rows built from settings descriptors: one builder for every kind but `model` and `names`.

A row shows what the `tab` profile gets from the global layer (`settings/get`, which its dialog makes for every
row at once) and has a reset button while that layer holds a value. Given `profile`, it shows and writes that
profile's own value instead (`settings/get`, `settings/set` and `settings/clear` with `profile`: the MCP clients
page's rows for `mcp`), with its reset button while the profile's layer holds one. Given `write` and `clear`, a row
writes another
layer's value through them instead (`layer`: a session's own, which the session's panel keeps, `session_guards`), and
has its reset button while that layer holds one. It writes the value for every profile with
`settings/set` and `settings/clear` on its dialog's one ordered worker (`submit`), so they are stored in the order
made: a switch or a choice at once, a text or a nullable number when applied, a number in a spin row once its edit
has settled. A value the descriptor or the store refuses, or a write that fails, is shown on the row, and the
stored value stays as it was. Until its value has come the row cannot be changed; if it cannot be read, the row
says so and can be. A value told while a spin row's edit has not settled leaves the edit as it is.
"""
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

from ..engine.errors import EngineError
from ..settings_descriptors import SettingRefused, validate

# How long a spin row waits after its last change before it writes.
SETTLE_MS = 500
# The range of a spin row whose descriptor gives no bound.
UNBOUNDED = 10 ** 9


class SettingRow:
    """One descriptor's row, bound to the engine's settings. `row` is the widget to add to a group; `submit` runs
    a call on a worker."""

    def __init__(self, engine, submit, descriptor, write=None, clear=None, layer=None, profile=None):
        if descriptor.kind in ('model', 'names'):
            raise ValueError(f'{descriptor.key}: Preferences has no row for a {descriptor.kind} setting yet')
        self.engine, self.submit, self.descriptor, self.profile = engine, submit, descriptor, profile
        self._write_value, self._clear_value = write, clear
        self.layer = layer or ('profile' if profile else 'global')
        self.loaded = False
        self._settle = 0
        self._closed = False
        self.row = self._build()
        self.row.set_title(descriptor.label())
        self.warning = Gtk.Image(icon_name='dialog-warning-symbolic', visible=False, valign=Gtk.Align.CENTER)
        self.warning.add_css_class('error')
        self.reset = Gtk.Button(icon_name='edit-undo-symbolic', tooltip_text=_('Reset to Default'),
                                valign=Gtk.Align.CENTER, visible=False)
        self.reset.add_css_class('flat')
        self.reset.connect('clicked', self._reset)
        self.row.add_suffix(self.warning)
        self.row.add_suffix(self.reset)
        self.row.set_sensitive(False)
        self._show_help()

    @property
    def key(self):
        return self.descriptor.key

    def _build(self):
        descriptor = self.descriptor
        if descriptor.kind == 'switch':
            row = Adw.SwitchRow()
            self._handler = row.connect('notify::active', lambda *args: self._write(row.get_active()))
        elif descriptor.kind == 'choice':
            labels = descriptor.choice_labels() if descriptor.choice_labels else descriptor.choices
            row = Adw.ComboRow(model=Gtk.StringList.new(list(labels)))
            self._handler = row.connect('notify::selected', lambda *args: self._write(self._choice()))
        elif descriptor.kind == 'number' and not descriptor.nullable:
            low = -UNBOUNDED if descriptor.minimum is None else descriptor.minimum
            high = UNBOUNDED if descriptor.maximum is None else descriptor.maximum
            row = Adw.SpinRow.new_with_range(low, high, 1)
            row.set_digits(0 if descriptor.integer else 2)
            self._handler = row.connect('notify::value', self._spun)
        else:
            # Text, and a number that may be emptied: written when applied, never as it is typed.
            row = Adw.EntryRow(show_apply_button=True)
            if descriptor.kind == 'number':
                row.set_input_purpose(Gtk.InputPurpose.NUMBER)
            self._handler = row.connect('apply', lambda *args: self._write(self._entered()))
        return row

    def _choice(self):
        index = self.row.get_selected()
        choices = self.descriptor.choices
        return choices[index] if index < len(choices) else None

    def _entered(self):
        text = self.row.get_text()
        descriptor = self.descriptor
        if descriptor.kind == 'text':
            return None if descriptor.nullable and not text else text
        text = text.strip()
        if not text:
            return None
        try:
            return int(text) if descriptor.integer else float(text)
        except ValueError:
            # Kept as written, for the descriptor to refuse with its own message.
            return text

    def _spun(self, *args):
        if self._settle:
            GLib.source_remove(self._settle)
        self._settle = GLib.timeout_add(SETTLE_MS, self._settled)

    def _settled(self):
        self._settle = 0
        value = self.row.get_value()
        self._write(int(round(value)) if self.descriptor.integer else value)
        return False

    def flush(self):
        """Write a spin row's edit that has not settled yet."""
        if self._settle:
            GLib.source_remove(self._settle)
            self._settled()

    def close(self):
        self.flush()
        self._closed = True

    def _write(self, value):
        try:
            validate(self.descriptor, value, self.layer)
        except SettingRefused as exc:
            self._refused(exc)
            return
        self._show_help()
        if self._write_value is not None:
            self._write_value(value)
            return
        self._call(self.engine.set_setting, {'key': self.key, 'value': value, **self._profile()})

    def _profile(self) -> dict:
        return {'profile': self.profile} if self.profile else {}

    def _call(self, call, params):
        def work():
            refusal = None
            try:
                call(params)
            except EngineError as exc:
                refusal = exc
            except Exception as exc:  # the connection lost, or anything else: shown, never silent
                refusal = str(exc) or _('Error occurred.')
            GLib.idle_add(self._written, refusal)
        self.submit(work)

    def refused(self, refusal):
        """A write made through `write` was refused: said on the row."""
        if not self._closed:
            self._refused(refusal)

    def _written(self, refusal):
        if refusal is not None and not self._closed:
            self._refused(refusal)
        return False

    def _reset(self, *args):
        self._show_help()
        if self._clear_value is not None:
            self._clear_value()
            return
        self._call(self.engine.clear_setting, {'key': self.key, **self._profile()})

    def failed(self, message):
        """The value could not be read: said on the row, which can still be set."""
        if self._closed or self.loaded:
            return
        self.row.set_sensitive(True)
        self._refused(message)

    def _refused(self, refusal):
        self.row.add_css_class('error')
        self.warning.set_tooltip_text(str(refusal))
        self.warning.set_visible(True)
        if isinstance(self.row, Adw.ActionRow):
            self.row.set_subtitle(str(refusal))

    def _show_help(self):
        self.row.remove_css_class('error')
        self.warning.set_visible(False)
        if isinstance(self.row, Adw.ActionRow):
            self.row.set_subtitle(self.descriptor.help())
        else:
            self.row.set_tooltip_text(self.descriptor.help() or None)

    @property
    def error(self):
        """The refusal shown on the row, or None."""
        return self.warning.get_tooltip_text() if self.warning.get_visible() else None

    def refresh(self, value, layer):
        """Show the stored value, as `settings/get` gave it: after a write, here or anywhere else."""
        if self._closed:
            return
        self.loaded = True
        self.row.set_sensitive(True)
        if self._settle:
            # An edit not yet written is the user's latest word: it is written as it settles, then told back.
            self.reset.set_visible(layer == self.layer)
            return
        row = self.row
        row.handler_block(self._handler)
        try:
            if isinstance(row, Adw.SwitchRow):
                row.set_active(bool(value))
            elif isinstance(row, Adw.ComboRow):
                row.set_selected(self.descriptor.choices.index(value))
            elif isinstance(row, Adw.SpinRow):
                row.set_value(value)
            else:
                row.set_text('' if value is None else str(value))
        finally:
            row.handler_unblock(self._handler)
        self._show_help()
        self.reset.set_visible(layer == self.layer)
