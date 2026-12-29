"""The groups Your Instructions and Instructions for Agents of Preferences: the setting `agent.own_instructions`, the
person's own text for every agent, in a field of several lines (`OwnInstructions`, step 17, WP-373), and the four texts an
agent is given that a person may change (`AgentWords`, step 22, WP-431), for every agent, each in a section folded until it
is opened (`given_words.WordsRow`).

A text is written when applied, never as it is typed or left: **Apply** can be pressed while the
field differs from what is stored. Emptied, or of white space alone, the setting is cleared. Under the field stands how
many of the bytes it may have are used, as an error past them; a text the engine refuses (too long, a character that is
not seen) stays in the field, with why. A change made elsewhere is shown, unless the field holds an edit not applied."""
from gettext import gettext as _
from typing import Optional

from gi.repository import GLib, Gtk

from ..settings_registry import (OWN_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES, PLANNING_INSTRUCTIONS, default_registry,
                                 words_of)
from .given_words import SECTIONS, WordsRow, field_text
from .mcp_clients import PageRead


class OwnInstructions(PageRead):
    """See the module. `field` is the text's view, `count` the line under it, `apply` its button."""
    setting = OWN_INSTRUCTIONS

    def __init__(self, context) -> None:
        super().__init__(context)
        self.stored: Optional[str] = None  # the text as stored; None until read
        self._wanted = False  # to be brought into view with the focus, once read and on screen (`show_field`)
        self.field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                  left_margin=6, right_margin=6, sensitive=False)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [_('Your Instructions')])
        # After the dialog, still opening, gave the focus to its first row.
        self.field.connect('map', lambda *_args: GLib.idle_add(self._focus))
        self.field.get_buffer().connect('changed', lambda *_args: self._changed())
        self.count = Gtk.Label(xalign=0, hexpand=True, css_classes=['dim-label', 'caption'])
        self.apply = Gtk.Button(label=_('Apply'), sensitive=False, valign=Gtk.Align.CENTER)
        self.apply.connect('clicked', lambda *_args: self._apply())
        foot = Gtk.Box(spacing=12)
        foot.append(self.count)
        foot.append(self.apply)
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (Gtk.ScrolledWindow(child=self.field, height_request=120, css_classes=['card'],
                                          hscrollbar_policy=Gtk.PolicyType.NEVER), foot, self.notice):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('settings', self._settings)]
        self._changed()
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.stored is not None

    def text(self) -> str:
        return field_text(self.field)

    def show_field(self) -> None:
        """Bring the field into view, with the keyboard's focus."""
        self._wanted = True
        GLib.idle_add(self._focus)

    def _focus(self) -> bool:
        if self._wanted and self.loaded and not self.closed and self.field.get_mapped():
            self._wanted = False
            self.field.grab_focus()
        return False

    def _read(self):
        return self.engine.get_settings({'keys': [OWN_INSTRUCTIONS]})['values'][OWN_INSTRUCTIONS]['value'] or ''

    def _settings(self, keys) -> None:
        if OWN_INSTRUCTIONS in (keys or ()):
            self.refresh()

    def _show(self, stored) -> None:
        edited = self.stored is not None and self.text() != self.stored
        self.stored = stored
        if not edited:
            self.field.get_buffer().set_text(stored)
        self.field.set_sensitive(True)
        self._changed()
        self._focus()

    def _changed(self) -> None:
        text = self.text()
        used = len(text.encode('utf-8'))
        self.count.set_text(_('{0} of {1} bytes used').format(f'{used:,}', f'{OWN_INSTRUCTIONS_BYTES:,}'))
        self.count.set_css_classes(['error' if used > OWN_INSTRUCTIONS_BYTES else 'dim-label', 'caption'])
        self.apply.set_sensitive(self.stored is not None and text != self.stored)

    def _apply(self) -> None:
        engine, text = self.engine, self.text()
        if text.strip():
            self._write(lambda: engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': text}))
        else:
            self.field.get_buffer().set_text('')
            self._write(lambda: engine.clear_setting({'key': OWN_INSTRUCTIONS}))


class AgentWords(PageRead):
    """See the module. `rows` are the four sections by their settings' keys, each with its `apply`."""
    setting = PLANNING_INSTRUCTIONS

    def __init__(self, context) -> None:
        super().__init__(context)
        registry = default_registry()
        self.rows = {key: WordsRow(registry.get(key), _('Your own')) for key in SECTIONS}
        self.apply = {}
        for key, words in self.rows.items():
            button = self.apply[key] = Gtk.Button(label=_('Apply'), sensitive=False, valign=Gtk.Align.CENTER)
            button.connect('clicked', lambda _button, key=key: self._apply(key))
            words.foot.append(button)
            words.field.get_buffer().connect('changed', lambda *_args, key=key: self._changed(key))
        self.group_rows = [*(words.row for words in self.rows.values()), self.notice]
        self._disconnect = [self.directory.connect('settings', self._settings)]
        self.refresh()

    @property
    def loaded(self) -> bool:
        return all(words.stored is not None for words in self.rows.values())

    def _settings(self, keys) -> None:
        if any(key in self.rows for key in keys or ()):
            self.refresh()

    def _read(self):
        return self.engine.get_settings({'keys': list(self.rows)})['values']

    def _show(self, found) -> None:
        self._say('')
        for key, words in self.rows.items():
            own = found[key]['value'] if found[key]['layer'] != 'default' else ''
            words.show(own, words_of({}, key), False, keep=self._edited(key))
            self._changed(key)

    def _edited(self, key: str) -> bool:
        words = self.rows[key]
        return words.stored is not None and words.text() != words.stored

    def _changed(self, key: str) -> None:
        self.apply[key].set_sensitive(self._edited(key))

    def _apply(self, key: str) -> None:
        engine, words = self.engine, self.rows[key]
        text = words.value()
        if text:
            self._write(lambda: engine.set_setting({'key': key, 'value': text}), words.say)
        else:
            words.field.get_buffer().set_text('')
            self._write(lambda: engine.clear_setting({'key': key}), words.say)
