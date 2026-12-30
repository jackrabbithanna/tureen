"""Preferences rows built from settings descriptors: one builder for every kind; a setting that names a model has a
role's picker (`ModelSettingRow`), which needs the window's `Directory` too.

A row shows what the `tab` profile gets from the global layer (`settings/get`, which its dialog makes for every
row at once) and has a reset button while that layer holds a value. Given `profile`, it shows and writes that
profile's own value instead (`settings/get`, `settings/set` and `settings/clear` with `profile`: the MCP clients
page's rows for `mcp`), with its reset button while the profile's layer holds one. Given `write` and `clear`, a row
writes another
layer's value through them instead (`layer`: a session's own, which the session's panel keeps, `session_guards`), and
has its reset button while that layer holds one. It writes the value for every profile with
`settings/set` and `settings/clear` on its dialog's one ordered worker (`submit`), so they are stored in the order
made: a switch or a choice at once, a text, a list of names or of whole numbers (separated by commas, a list of
numbers written sorted) or a nullable number when applied, or when the row is left with an edit that was not (one that
need not be whole written with a dot or a comma before its decimals, and shown with a dot, a whole one without its `.0`),
a number in a spin row once its edit has settled. Left is the keyboard focus gone elsewhere in the window or with the
row's page, not the window put behind another; `close`, by the row's owner, writes a waiting edit too, and drops one the
descriptor refuses. A value the descriptor or the store refuses, or a write that fails, is shown on the row, and the
stored value stays as it was. Until its value has come the row cannot be changed; if it cannot be read, the row
says so and can be. A value told while an edit waits to be written leaves the edit as it is.

A limit's row (`settings_registry.LIMIT_KEYS`) says the setting's default with its help (`default_words`, step 14,
WP-328): the default of the profile it is for, or the descriptor's word for an empty one. A recipe's row does not: with
nothing in it the recipe names no limit.

Given `question`, `question(key, value)` gives (heading, body, answer) for a value to ask about before it is written,
or None: the row then shows its stored value and cannot be changed until the question, with Cancel its default, is
answered; the value is written only on that answer (the Folders page turning `agent.contain` or `agent.hide_home` off).

A nullable setting whose descriptor names its empty state (`Descriptor.empty`: "Automatic" for the agent's reply
length) shows that word, dim, at the row's end while the field is empty and so is the value stored: emptied, it is
back once that is written and told.

Given `check`, a value is checked by it in place of the descriptor (`settings_descriptors.validate`): it raises
`SettingRefused` in words of its own (a model's context size, `agent.context.check_size`).

`offer(value)` types a value into a row that is applied, once its own has come, for the person to apply or change; the
row writes nothing of itself, nor as it is left (the context size a host named as it refused a request).

A row may also be made unavailable from outside (`set_available`): it cannot be changed then, and keeps its value
(Preferences' `FOLLOWS`: `search.message_text` while `search.enabled` is off).

`UnstoppedNotes` are the warnings of one place's rows for the limits that may be unlimited (step 14, WP-325): a row of
words to put under each, shown while somebody emptied its limit and nothing that would stop what it counts is set there
(`settings_policy.unstopped`).
"""
import re
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

from ..engine.errors import EngineError
from ..project_models import COMPACT
from ..settings_descriptors import SettingRefused, validate
from ..settings_policy import unstopped, unstopped_words
from ..settings_registry import LIMIT_KEYS
from .role_picker import RolePicker

# How long a spin row waits after its last change before it writes.
SETTLE_MS = 500
# The range of a spin row whose descriptor gives no bound.
UNBOUNDED = 10 ** 9
# No value, where None is one.
NOTHING = object()


def default_words(descriptor, profile=None) -> str:
    """A limit's default in words, to stand after its help, the number as its row shows it; '' where the help gives the
    figure itself, in whatever way its language groups digits."""
    value = descriptor.profile_defaults.get(profile, descriptor.default)
    if value is None:
        return _('Default: {value}.').format(value=descriptor.empty() if descriptor.empty else _('None'))
    if descriptor.kind == 'switch':
        return _('Default: {value}.').format(value=_('On') if value else _('Off'))
    figures = re.findall(r'\d+', re.sub(r'(?<=\d)[.,\s](?=\d{3}(?!\d))', '', descriptor.help()))
    return '' if str(value) in figures else _('Default: {value}.').format(value=value)


class FocusLeft:
    """Calls `left()` as the keyboard's focus leaves `widget` (`inside`, whether it is there), until `stop`. The focus
    followed is that of the window the widget is in, rather than a controller's of its own: that one also tells of the window
    put behind another, in the middle of an edit."""

    def __init__(self, widget, left):
        self.inside = False
        self._widget, self._left = widget, left
        self._watched = None  # the window whose focus is followed, and the handler
        self._stopped = False
        widget.connect('notify::root', self._rooted)

    def _rooted(self, *args):
        self._unwatch()
        root = self._widget.get_root()
        if isinstance(root, Gtk.Window) and not self._stopped:
            self._watched = root, root.connect('notify::focus-widget', self._focused)
        self._focused()

    def _unwatch(self):
        if self._watched is not None:
            window, handler = self._watched
            window.disconnect(handler)
            self._watched = None

    def _focused(self, *args):
        focus = self._watched[0].get_focus() if self._watched is not None else None
        inside = focus is not None and (focus is self._widget or focus.is_ancestor(self._widget))
        left, self.inside = self.inside and not inside, inside
        if left:
            self._left()

    def stop(self):
        self._stopped = True
        self._unwatch()


class SettingRow:
    """One descriptor's row, bound to the engine's settings. `row` is the widget to add to a group; `submit` runs
    a call on a worker."""

    def __init__(self, engine, submit, descriptor, write=None, clear=None, layer=None, profile=None, question=None,
                 check=None):
        if descriptor.kind == 'model' and not isinstance(self, ModelSettingRow):
            raise ValueError(f'{descriptor.key}: no row for a {descriptor.kind} setting but ModelSettingRow')
        self.engine, self.submit, self.descriptor, self.profile = engine, submit, descriptor, profile
        self._write_value, self._clear_value = write, clear
        self.layer = layer or ('profile' if profile else 'global')
        self.loaded = False
        self._question = question
        self._check = check or (lambda value: validate(descriptor, value, self.layer))
        self.question = None  # the question shown now, for tests
        self._stored = None  # the value last told
        # Of a row whose field is written when applied or left: the value last shown in it, the one last asked to be
        # written and not told since, and one offered and not changed since.
        self._shown = self._sent = self._offer = NOTHING
        self._settle = 0
        self._offering = False  # to be focused once its value has come, `_offered` typed into it (`offer`)
        self._offered = None
        self._mapping = 0  # the handler that waits for the row to be on screen for it
        self._closed = False
        self.available = True  # see `set_available`
        self._ready = False  # whether the row may be changed, as far as its own state goes
        self.row = self._build()
        self.row.set_title(descriptor.label())
        self.warning = Gtk.Image(icon_name='dialog-warning-symbolic', visible=False, valign=Gtk.Align.CENTER)
        self.warning.add_css_class('error')
        self.reset = Gtk.Button(icon_name='edit-undo-symbolic', tooltip_text=_('Reset to Default'),
                                valign=Gtk.Align.CENTER, visible=False)
        self.reset.add_css_class('flat')
        self.reset.connect('clicked', self._reset)
        # The descriptor's word for an empty value, dim at the row's end while its field is empty, once the value has
        # come and while no error shows; None for a descriptor with no such word.
        self.empty = None
        if descriptor.empty is not None and isinstance(self.row, Adw.EntryRow):
            self.empty = Gtk.Label(label=descriptor.empty(), valign=Gtk.Align.CENTER, visible=False)
            self.empty.add_css_class('dim-label')
            self.row.add_suffix(self.empty)
        if isinstance(self.row, Adw.EntryRow):
            self._shown = self._entered()
            self.row.connect('changed', self._typed)
            self._focus = FocusLeft(self.row, self._left)
        self.row.add_suffix(self.warning)
        self.row.add_suffix(self.reset)
        self._sensitive(False)
        self._show_help()

    @property
    def key(self):
        return self.descriptor.key

    def _build(self):
        descriptor = self.descriptor
        if descriptor.kind == 'switch':
            row = Adw.SwitchRow()
            self._handler = row.connect('notify::active', lambda *args: self._chosen(row.get_active()))
        elif descriptor.kind == 'choice':
            labels = descriptor.choice_labels() if descriptor.choice_labels else descriptor.choices
            row = Adw.ComboRow(model=Gtk.StringList.new(list(labels)))
            self._handler = row.connect('notify::selected', lambda *args: self._chosen(self._choice()))
        elif descriptor.kind == 'number' and not descriptor.nullable:
            low = -UNBOUNDED if descriptor.minimum is None else descriptor.minimum
            high = UNBOUNDED if descriptor.maximum is None else descriptor.maximum
            row = Adw.SpinRow.new_with_range(low, high, 1)
            row.set_digits(0 if descriptor.integer else 2)
            self._handler = row.connect('notify::value', self._spun)
        else:
            # Text, names, numbers, and a number that may be emptied: written when applied or left, never as it is typed.
            row = Adw.EntryRow(show_apply_button=True)
            if descriptor.kind == 'number':
                row.set_input_purpose(Gtk.InputPurpose.NUMBER)
            self._handler = row.connect('apply', lambda *args: self._write(self._entered()))
        return row

    def _emptied(self):
        if self.empty is not None:
            self.empty.set_visible(self.loaded and not self.warning.get_visible() and not self.row.get_text()
                                   and self._stored in (None, '', []))

    def _typed(self, *args):
        self._offer = NOTHING
        self._emptied()

    def _left(self):
        if self._waiting():
            self._write(self._entered())

    def _waiting(self):
        """Whether the field holds an edit neither applied nor written."""
        if self._closed or not isinstance(self.row, Adw.EntryRow):
            return False
        value = self._entered()
        return value != (self._shown if self._sent is NOTHING else self._sent) and value != self._offer

    def _chosen(self, value):
        """A switch or a choice changed: written at once, or after its question (see the module)."""
        asked = self._question(self.key, value) if self._question is not None and self.loaded else None
        if asked is None:
            self._write(value)
            return
        heading, body, answer = asked
        # The stored value shown again once this change has been told, not from within it.
        GLib.idle_add(lambda: self._closed or self._show_value(self._stored) or False)
        self._sensitive(False)
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('change', answer)
        dialog.set_response_appearance('change', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def answered(_dialog, response):
            self.question = None
            if self._closed:
                return
            self._sensitive(True)
            if response == 'change':
                self._write(value)
        dialog.connect('response', answered)
        self.question = dialog
        dialog.present(self.row)

    def _sensitive(self, ready):
        self._ready = ready
        self.row.set_sensitive(ready and self.available)

    def set_available(self, available):
        """Whether the row may be changed, as another row says; its value is kept and shown either way."""
        self.available = available
        self._sensitive(self._ready)

    def _choice(self):
        index = self.row.get_selected()
        choices = self.descriptor.choices
        return choices[index] if index < len(choices) else None

    def _entered(self, text=None):
        """The value of the field's text, or of `text`."""
        text = self.row.get_text() if text is None else text
        descriptor = self.descriptor
        if descriptor.kind == 'text':
            return None if descriptor.nullable and not text else text
        if descriptor.kind == 'names':
            return list(dict.fromkeys(name.strip() for name in text.split(',') if name.strip()))
        if descriptor.kind == 'numbers':
            # A piece that is not a whole number is kept as written, for the descriptor to refuse with its message.
            items = list(dict.fromkeys(int(piece) if piece.isascii() and piece.isdigit() else piece
                                       for piece in (part.strip() for part in text.split(',')) if piece))
            return sorted(items) if all(isinstance(item, int) for item in items) else items
        text = text.strip()
        if not text:
            return None
        try:
            if descriptor.integer:
                return int(text)
            # A number that need not be whole is written with a dot or with a comma, as many languages write it; a
            # whole one is kept whole (12, not 12.0).
            value = float(text.replace(',', '.', 1) if text.count(',') == 1 and '.' not in text else text)
            return int(value) if value.is_integer() else value
        except (ValueError, OverflowError):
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

    def flush(self, quiet=False):
        """Write a spin row's edit that has not settled yet, or a field's not applied; `quiet`, with no word of one
        refused."""
        if self._settle:
            GLib.source_remove(self._settle)
            self._settled()
        elif self._waiting():
            self._write(self._entered(), quiet)

    def close(self, discard=False):
        """The row is done with: an edit that waits is written, or dropped with `discard`."""
        if discard and self._settle:
            GLib.source_remove(self._settle)
            self._settle = 0
        elif not discard:
            self.flush(quiet=True)
        self._closed = True
        if isinstance(self.row, Adw.EntryRow):
            self._focus.stop()
        if self.question is not None:
            self.question.force_close()

    def _write(self, value, quiet=False):
        try:
            self._check(value)
        except SettingRefused as exc:
            if not quiet:
                self._refused(exc)
            return
        self._sent = value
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
        if isinstance(self.row, Adw.EntryRow):
            self._sent = self._entered()  # what was typed gives way to the value told next
        self._show_help()
        if self._clear_value is not None:
            self._clear_value()
            return
        self._call(self.engine.clear_setting, {'key': self.key, **self._profile()})

    def failed(self, message):
        """The value could not be read: said on the row, which can still be set."""
        if self._closed or self.loaded:
            return
        self._sensitive(True)
        self._refused(message)

    def _refused(self, refusal):
        self.row.add_css_class('error')
        self.warning.set_tooltip_text(str(refusal))
        self.warning.set_visible(True)
        self._emptied()
        if isinstance(self.row, Adw.ActionRow):
            self.row.set_subtitle(str(refusal))

    def help(self):
        """The descriptor's help, with a limit's default after it (see the module)."""
        said = self.descriptor.help()
        if self.key in LIMIT_KEYS and self.layer != 'recipe':
            said = ' '.join(part for part in (said, default_words(self.descriptor, self.profile)) if part)
        return said

    def _show_help(self):
        self.row.remove_css_class('error')
        self.warning.set_visible(False)
        self._emptied()
        if isinstance(self.row, Adw.ActionRow):
            self.row.set_subtitle(self.help())
        else:
            self.row.set_tooltip_text(self.help() or None)

    @property
    def error(self):
        """The refusal shown on the row, or None."""
        return self.warning.get_tooltip_text() if self.warning.get_visible() else None

    def refresh(self, value, layer):
        """Show the stored value, as `settings/get` gave it: after a write, here or anywhere else."""
        if self._closed:
            return
        # An edit refused, and left so, gives way to another value; any other that waits is the user's latest word.
        waiting = self._waiting() and (self._focus.inside or self.error is None or value == self._stored)
        self.loaded = True
        self._stored = value
        self._sent = NOTHING
        self._sensitive(self.question is None)
        if self._settle:
            # An edit not yet written is the user's latest word: it is written as it settles, then told back.
            self.reset.set_visible(layer == self.layer)
            return
        if waiting:
            self._shown = self._entered(self._text(value))
            if self._waiting():
                self._emptied()
                self.reset.set_visible(layer == self.layer)
                return
        self._show_value(value)
        self._show_help()
        self.reset.set_visible(layer == self.layer)
        if self._offering:
            self._type_offered()

    def offer(self, value):
        """Focus the row, with `value` typed into it where one is given: not written until the person applies it."""
        self._offering, self._offered = True, value
        if self.loaded:
            self._type_offered()

    def _type_offered(self, *args):
        """Focus the row and type what is offered, once the row is on screen: a dialog that is still opening gives the
        focus to its first row as it is shown. Typed after the focus, as the row then shows its button to apply it."""
        if self._closed or not self._offering:
            return False
        if not self.row.get_mapped():
            if not self._mapping:
                self._mapping = self.row.connect('map', lambda *_a: GLib.idle_add(self._type_offered))
            return False
        if self._mapping:
            self.row.disconnect(self._mapping)
            self._mapping = 0
        value, self._offering, self._offered = self._offered, False, None
        self.row.grab_focus()
        if value is not None:
            self.row.set_text(str(value))
            self.row.set_position(-1)
            self._offer = self._entered()
        return False

    def _show_value(self, value):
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
                row.set_text(self._text(value))
                self._shown = self._entered()
                # Written as the row was left, the button to apply it is still there: it goes as it is made anew.
                row.set_show_apply_button(False)
                row.set_show_apply_button(True)
        finally:
            row.handler_unblock(self._handler)

    def _text(self, value):
        """`value` as the field shows it."""
        if self.descriptor.kind in ('names', 'numbers'):
            return ', '.join(str(item) for item in value or ())
        if isinstance(value, float) and value.is_integer() and abs(value) < 2 ** 53:
            return str(int(value))  # a whole number written as a float, shown as written: 12, not 12.0
        return '' if value is None else str(value)


class ModelSettingRow(SettingRow):
    """The row of a setting that names a model (step 15, WP-340): a role's picker (`picker`, `RolePicker`) of the chat
    models its owner says may be used (`set_allowed`), the descriptor's word for an empty value first. A choice is written
    at once; the empty one chosen in a session is written there as its own, so that it holds over what lies below it, and
    elsewhere it takes the value away. `look`, a tab's `host_look.HostLook`, before a host that has changed is asked its models."""

    def __init__(self, directory, engine, submit, descriptor, look=None, **given):
        self.directory, self.look = directory, look
        super().__init__(engine, submit, descriptor, **given)

    def _build(self):
        row = Adw.ActionRow(use_markup=False)
        label = self.descriptor.label()
        # One above the other: side by side, with the word for an empty value, they ask for more than a narrow page has.
        self.picker = RolePicker(self.directory, 'chat', label,
                                 self.descriptor.empty() if self.descriptor.empty else _('None'), narrow=True)
        self.picker.look, self.picker.place = self.look, {'leads': COMPACT}
        self.picker.set_valign(Gtk.Align.CENTER)
        self.picker.connect('changed', lambda picker: self._picked(picker.selection()))
        row.add_suffix(self.picker)
        return row

    def set_allowed(self, entries):
        """Offer only what `entries` allow (`role_picker.allows`)."""
        self.picker.set_allowed(entries)

    def _picked(self, chosen):
        if chosen is None and self.layer != 'session':
            self._reset()
        else:
            self._write({'hostId': chosen[0], 'model': chosen[1]} if chosen is not None else None)

    def _show_value(self, value):
        self.picker.select((value['hostId'], value['model']) if isinstance(value, dict) else None)

    def close(self, discard=False):
        super().close(discard)
        self.picker.dispose_picker()


class UnstoppedNotes:
    """See the module. `note(key)` makes a limit's warning, for its owner to place under the limit's row; `told(values)`
    gives what is now stored, `{'value', 'layer'}` by key, whichever were read. `profile` is the place's, where it is one's own."""

    def __init__(self, profile=None):
        self.profile = profile
        self.notes: dict = {}  # a limit's key -> its Adw.PreferencesRow
        self._values: dict = {}

    def note(self, key):
        words = Gtk.Label(label=unstopped_words(key, self.profile), wrap=True, xalign=0, margin_top=9, margin_bottom=9,
                          margin_start=12, margin_end=12, css_classes=['caption', 'warning'])
        self.notes[key] = Adw.PreferencesRow(child=words, visible=False, activatable=False, selectable=False,
                                             focusable=False)
        return self.notes[key]

    def told(self, values):
        self._values.update(values)
        for key, note in self.notes.items():
            note.set_visible(unstopped(key, self._values, self.profile))
