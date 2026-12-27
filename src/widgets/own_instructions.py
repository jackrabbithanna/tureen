"""The group Your Instructions of Preferences (step 17, WP-373): the setting `agent.own_instructions`, the person's own
text for every agent, in a field of several lines.

It is written when applied, as the dialog's other texts are, never as it is typed: **Apply** can be pressed while the
field differs from what is stored. Emptied, or of white space alone, the setting is cleared. Under the field stands how
many of the bytes it may have are used, as an error past them; a text the engine refuses (too long, a character that is
not seen) stays in the field, with why. A change made elsewhere is shown, unless the field holds an edit not applied."""
from gettext import gettext as _
from typing import Optional

from gi.repository import Gtk

from ..settings_registry import OWN_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES
from .mcp_clients import PageRead


class OwnInstructions(PageRead):
    """See the module. `field` is the text's view, `count` the line under it, `apply` its button."""
    setting = OWN_INSTRUCTIONS

    def __init__(self, context) -> None:
        super().__init__(context)
        self.stored: Optional[str] = None  # the text as stored; None until read
        self.field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                  left_margin=6, right_margin=6, sensitive=False)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [_('Your Instructions')])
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
        buffer = self.field.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).replace('\r\n', '\n')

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
