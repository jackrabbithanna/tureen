"""The form for a server's prompt that has arguments (step 17, WP-368): a field for each, those the server requires marked, and
**Insert**, which asks the server for the prompt once they are filled and gives what it put in for the message.

As a value is typed, and after a pause in it, the server is asked what it may be; what it suggests stands in a list under the
field. The wait for the prompt shows here, and Cancel, Escape and closing give it up. Every word of the server is set as
plain text."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from ..hidden_text import visible_line
from ..notifications import plain
from .server_prompts import label_of

# The pause in typing after which the server is asked for suggestions, in milliseconds.
PAUSE = 300


def _label(words: str, *classes: str, **given: Any) -> Gtk.Label:
    return Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **given)


class _Field:
    """One argument: its entry, and the list of what the server suggests for it."""

    def __init__(self, argument: dict) -> None:
        self.name, self.required = argument['name'], argument['isRequired']
        self.entry = Gtk.Entry(hexpand=True, activates_default=True)
        self.entry.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                                   [visible_line(self.name), plain(argument['description'])])
        self.entry.update_property([Gtk.AccessibleProperty.REQUIRED], [self.required])
        self.values: list = []
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'], visible=False)
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_('Suggestions')])
        head = Gtk.Box(spacing=6)
        head.append(Gtk.Label(label=visible_line(self.name), xalign=0, mnemonic_widget=self.entry,
                              ellipsize=Pango.EllipsizeMode.END))
        if self.required:
            head.append(Gtk.Label(label=_('Required'), css_classes=['dim-label', 'caption']))
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.box.append(head)
        if argument['description']:
            self.box.append(_label(plain(argument['description']), 'dim-label', 'caption'))
        self.box.append(self.entry)
        self.box.append(self.list)

    def suggest(self, values: list) -> None:
        self.values = [value for value in values if value != self.entry.get_text()]
        self.list.remove_all()
        for value in self.values:
            self.list.append(Gtk.ListBoxRow(child=Gtk.Label(
                label=visible_line(value), xalign=0, ellipsize=Pango.EllipsizeMode.END, margin_top=6, margin_bottom=6,
                margin_start=12, margin_end=12)))
        self.list.set_visible(bool(self.values))


class PromptDialog(Adw.Dialog):
    """See the module. `prompts` is the tab's `ServerPrompts`; `done(found)` is called with what the server gave, once the
    dialog is closed."""

    def __init__(self, prompts: Any, prompt: dict, done: Callable[[dict], None]) -> None:
        super().__init__(title=visible_line(label_of(prompt)), content_width=480)
        self.prompts, self.prompt, self.done = prompts, prompt, done
        self._stop: Optional[Callable[[], None]] = None  # gives the prompt up, while it is awaited
        self._stop_suggesting: Optional[Callable[[], None]] = None
        self._pause = 0
        self._filling = False
        self.fields = [_Field(argument) for argument in prompt['arguments']]
        self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=6, margin_bottom=6,
                            margin_start=12, margin_end=12)
        if prompt['description']:
            self.form.append(_label(plain(prompt['description'])))
        for field in self.fields:
            self.form.append(field.box)
            field.entry.connect('changed', lambda _entry, field=field: self._typed(field))
            field.list.connect('row-activated', lambda _list, row, field=field: self._choose(field, row.get_index()))
        self.said = _label('', 'error', visible=False, selectable=True, margin_start=12, margin_end=12)
        self.spinner = Adw.Spinner(visible=False)
        self.spinner.update_property([Gtk.AccessibleProperty.LABEL], [_('Waiting for the server')])
        self.cancel = Gtk.Button(label=_('Cancel'))
        self.cancel.connect('clicked', lambda _button: self.close())
        self.insert = Gtk.Button(label=_('Insert'), css_classes=['suggested-action'])
        self.insert.connect('clicked', lambda _button: self._insert())
        foot = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_bottom=12)
        for child in (self.cancel, Gtk.Box(hexpand=True), self.spinner, self.insert):
            foot.append(child)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (Gtk.ScrolledWindow(child=self.form, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
                                         propagate_natural_height=True), self.said, foot):
            box.append(child)
        toolbar = Adw.ToolbarView(content=box)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self.set_default_widget(self.insert)
        self.set_focus(self.fields[0].entry)
        self.connect('closed', lambda *_args: self._give_up())
        self._show()

    def _show(self) -> None:
        """What can be pressed as the form is: Insert once what is required is filled and nothing is awaited."""
        waiting = self._stop is not None
        self.spinner.set_visible(waiting)
        self.form.set_sensitive(not waiting)
        self.insert.set_sensitive(not waiting and all(field.entry.get_text().strip() for field in self.fields
                                                      if field.required))

    # Suggestions, one question at a time.

    def _quiet(self) -> None:
        """No suggestion is asked for or awaited any more."""
        if self._pause:
            GLib.source_remove(self._pause)
            self._pause = 0
        stop, self._stop_suggesting = self._stop_suggesting, None
        if stop is not None:
            stop()

    def _typed(self, field: _Field) -> None:
        self._show()
        self._quiet()
        field.suggest([])
        if self._filling or not field.entry.get_text():
            return

        def paused() -> bool:
            self._pause = 0
            self._stop_suggesting = self.prompts.suggest(self.prompt, field.name, field.entry.get_text(), answered)
            return False

        def answered(values: list) -> None:
            self._stop_suggesting = None
            field.suggest(values)
        self._pause = GLib.timeout_add(PAUSE, paused)

    def _choose(self, field: _Field, index: int) -> None:
        self._filling = True
        try:
            field.entry.set_text(field.values[index])
        finally:
            self._filling = False
        field.entry.grab_focus()
        field.entry.set_position(-1)

    # The prompt.

    def _insert(self) -> None:
        if self._stop is not None:
            return
        self._quiet()
        self.said.set_visible(False)
        given = {field.name: field.entry.get_text() for field in self.fields if field.entry.get_text()}

        def answered(found: Any, words: str) -> None:
            self._stop = None
            if words:
                self.said.set_text(words)
                self.said.set_visible(True)
                self._show()
                self.insert.grab_focus()
                return
            self.close()
            self.done(found)
        self._stop = self.prompts.get(self.prompt, given, answered)
        self.cancel.grab_focus()  # from the form, which takes nothing while the server is awaited
        self._show()

    def _give_up(self) -> None:
        self._quiet()
        stop, self._stop = self._stop, None
        if stop is not None:
            stop()
