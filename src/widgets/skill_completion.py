"""`/NAME` completed as it is typed at the head of a message: a skill's in an agent's (step 13, WP-304), and in an agent's
and a chat's a prompt of an outside MCP server (step 17, WP-368). The agent tab and a chat each make one for their own
message field: every other field that is a `Composer` is as it was.

While the message begins with `/` and the cursor is in its first word, a list at the cursor offers the skills whose names
hold what follows the slash (`names(typed)`, each a name and a description). Its keys are asked for first by the field's
own handler (`Composer.keys_first`): Up and Down move the mark, Enter and Tab take the one marked, Escape closes the list
until the word changes, with the message as typed. Any other key, any key with a modifier, and every key while the list is
closed or an input method composes, is the field's own.

A skill taken, the first word is `/NAME ` and the cursor is after it. The name stays in the message: the engine takes it off
as the run starts (`agent.by_name`).

**A server's prompt** (`prompts`, a `server_prompts.ServerPrompts`) stands after the skills as `server:prompt`, and is taken
from the list alone: a name typed and sent is never one. Its text comes in place of the first word and the rest of the message
stays; nothing is sent. One with arguments is asked for by its form (`prompt_dialog`); for one with none the list says that the
server is awaited, and Escape, Cancel or another first word gives it up, with the message as it was. Why it could not be taken
is said there too."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gdk, Graphene, Gtk, Pango

from ..hidden_text import visible_line
from ..skill_choice import NAME_MOST, usable_name
from .server_prompts import ServerPrompts

MODIFIERS = (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
             | Gdk.ModifierType.SUPER_MASK)
TAKES = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab)
# How wide the list is, in pixels at the least and in characters of a description at the most.
WIDTH, CHARACTERS = 420, 60
# How tall it is at most: the skills offered at once, and it scrolls past them where there are prompts too.
HEIGHT = 420
# The longest name looked for where there are prompts: a server's, the colon, and a prompt's.
TYPED_MOST = 240


class SkillCompletion:
    """See the module. `need()` is called as a name begins to be typed, so that the names are read; `refresh()` is for
    whoever reads them, once they are. A field with no skills gives neither, and `prompts` alone."""

    def __init__(self, composer: Any, names: Callable[[str], List[tuple]] = lambda _typed: [],
                 need: Callable[[], Any] = lambda: None, prompts: Optional[ServerPrompts] = None) -> None:
        self.composer, self.view = composer, composer.view
        self.names, self.need, self.prompts = names, need, prompts
        self.offers: List[str] = []
        self._prompts: List[Optional[dict]] = []  # of each offer, the prompt it is, or None for a skill
        self.dialog: Any = None  # a prompt's form, while it is open
        self._awaited: Optional[tuple] = None  # (the first word a prompt was taken for, what gives it up)
        self._said: Optional[str] = None  # the word whose prompt could not be taken, while the list says why
        self._dismissed: Optional[str] = None  # the word the list was closed on
        self._taking = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, activate_on_single_click=True, focusable=False,
                                css_classes=['navigation-sidebar'])
        self.list.connect('row-activated', lambda _list, row: self.take(row.get_index()))
        self.popover = Gtk.Popover(autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM,
                                   halign=Gtk.Align.START)
        self.popover.set_size_request(WIDTH, -1)
        self.spinner = Adw.Spinner(valign=Gtk.Align.CENTER)
        self.words = Gtk.Label(xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                               max_width_chars=CHARACTERS)
        # Never given the keyboard, which stays the message's: Escape does what it does.
        self.give_up_button = Gtk.Button(focusable=False, focus_on_click=False, valign=Gtk.Align.CENTER)
        self.give_up_button.connect('clicked', lambda _button: self._dismiss())
        self.wait = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=False)
        for child in (self.spinner, self.words, self.give_up_button):
            self.wait.append(child)
        self.scroller = Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           propagate_natural_height=True, max_content_height=HEIGHT)
        shown = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        shown.append(self.scroller)
        shown.append(self.wait)
        self.popover.set_child(shown)
        if prompts is not None:
            prompts.changed = self.refresh
        composer.keys_first = self.key
        buffer = self.view.get_buffer()
        buffer.connect('changed', lambda *_args: self.refresh())
        buffer.connect('notify::cursor-position', lambda *_args: self.refresh())
        focus = Gtk.EventControllerFocus()
        focus.connect('leave', lambda *_args: self.close() if self._awaited is None else None)
        self.view.add_controller(focus)
        composer.connect('unrealize', self._unrealized)

    @property
    def open(self) -> bool:
        return self.popover.get_visible()

    def _word_end(self) -> Gtk.TextIter:
        """Where the message's first word ends, or past where a name could."""
        end = self.view.get_buffer().get_start_iter()
        most = TYPED_MOST if self._has_prompts else NAME_MOST + 2
        while not end.is_end() and not end.get_char().isspace() and end.get_offset() < most:
            end.forward_char()
        return end

    @property
    def _has_prompts(self) -> bool:
        return self.prompts is not None and self.prompts.here

    def _first_word(self) -> str:
        buffer = self.view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), self._word_end(), True)

    def typed(self) -> Optional[str]:
        """What follows the slash of the message's first word, while the cursor is in it and a skill may have such a
        name, or, where there are servers to ask, a prompt; else None."""
        buffer = self.view.get_buffer()
        start = buffer.get_start_iter()
        if start.get_char() != '/' or buffer.get_has_selection():
            return None
        end = self._word_end()
        if not 0 < buffer.get_property('cursor-position') <= end.get_offset():
            return None
        start.forward_char()
        typed = buffer.get_text(start, end, True)
        return typed if not typed or usable_name(typed) or self._has_prompts else None

    def refresh(self) -> None:
        """Offer the names again for the message as it now is, or close the list."""
        if self._taking:
            return
        if self._awaited is not None:
            if self._first_word() == self._awaited[0]:
                return
            self.close()
        typed = self.typed() if self.view.is_focus() else None
        if typed is None:
            self._dismissed = None
            if self.prompts is not None:
                self.prompts.wanted = False
            self.close()
            return
        self.need()
        if self.prompts is not None:
            self.prompts.need()
        if typed in (self._dismissed, self._said):
            return
        self._dismissed = None
        found = [(name, description, None) for name, description in self.names(typed)
                 ] if not typed or usable_name(typed) else []
        prompts = self.prompts.names(typed) if self.prompts is not None else []
        kinds = _('Skills') if not prompts else _('Skills and Prompts') if found else _('Prompts')
        found += prompts
        if not found:
            self.close()
            return
        marked = self.list.get_selected_row()
        before = self.offers[marked.get_index()] if self.open and self.offers and marked is not None else None
        self.offers, self._prompts = [name for name, *_rest in found], [prompt for *_rest, prompt in found]
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [kinds])
        self._show(waits=False)
        self.list.remove_all()
        for name, description, _prompt in found:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for text, classes in ((name, []), (description, ['dim-label', 'caption'])):
                box.append(Gtk.Label(label=visible_line(text), xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                     max_width_chars=CHARACTERS, css_classes=classes))
            self.list.append(Gtk.ListBoxRow(child=box, focusable=False))
        self._mark(self.offers.index(before) if before in self.offers else 0)
        self._place()

    def _place(self) -> None:
        """The list shown at the cursor."""
        if self.popover.get_parent() is None:
            self.popover.set_parent(self.composer)
        buffer = self.view.get_buffer()
        found = self.view.get_iter_location(buffer.get_iter_at_mark(buffer.get_insert()))
        x, y = self.view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, found.x, found.y)
        inside, point = self.view.compute_point(self.composer, Graphene.Point().init(x, y))
        if inside:
            place = Gdk.Rectangle()
            place.x, place.y, place.width, place.height = int(point.x), int(point.y), 1, max(found.height, 1)
            self.popover.set_pointing_to(place)
        self.popover.popup()

    def _mark(self, index: int) -> None:
        row = self.list.get_row_at_index(index)
        self.list.select_row(row)
        if index:
            self.scroller.get_child().scroll_to(row, None)
        else:
            self.scroller.get_vadjustment().set_value(0)

    def _show(self, waits: bool, words: str = '') -> None:
        """What stands at the cursor: the list; or, in place of it, that a server is awaited, or why nothing came of it."""
        self.scroller.set_visible(not waits and not words)
        self.wait.set_visible(waits or bool(words))
        self.spinner.set_visible(waits)
        self.words.set_text(words or _('Waiting for the server'))
        self.give_up_button.set_label(_('Cancel') if waits else _('Close'))
        self._said = None

    def close(self) -> None:
        """Close the list; a prompt awaited is given up."""
        awaited, self._awaited = self._awaited, None
        if awaited is not None:
            awaited[1]()
        self.offers, self._prompts, self._said = [], [], None
        self.popover.popdown()

    def _dismiss(self) -> None:
        """Close the list until the word changes, the message as it is."""
        word = self._first_word()
        self._dismissed = word[1:] if word.startswith('/') else None
        self.close()

    def key(self, keyval: int, state: Gdk.ModifierType) -> bool:
        """Whether a key pressed in the field was the list's (see the module)."""
        if self.wait.get_visible() and self.open and not state & MODIFIERS:
            if keyval == Gdk.KEY_Escape or self._said is not None and keyval in TAKES:
                self._dismiss()
                return True
            return keyval in TAKES  # pressed twice, it would send the word
        if not self.open or not self.offers or state & MODIFIERS:
            return False
        marked = self.list.get_selected_row()
        index = marked.get_index() if marked is not None else 0
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            self._mark(min(index + 1, len(self.offers) - 1))
        elif keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            self._mark(max(index - 1, 0))
        elif keyval in TAKES:
            self.take(index)
        elif keyval == Gdk.KEY_Escape:
            self._dismiss()
        else:
            return False
        return True

    def take(self, index: int) -> None:
        """The skill at `index` put in the message: its first word `/NAME `, the cursor after it. A prompt is asked for."""
        prompt = self._prompts[index]
        if prompt is not None:
            self._take_prompt(prompt)
            return
        name, buffer = self.offers[index], self.view.get_buffer()
        self._taking = True
        try:
            buffer.begin_user_action()
            start, end = buffer.get_start_iter(), self._word_end()
            if end.get_char() == ' ':
                end.forward_char()
            buffer.delete(start, end)
            buffer.insert(buffer.get_start_iter(), f'/{name} ')
            buffer.place_cursor(buffer.get_iter_at_offset(len(name) + 2))
            buffer.end_user_action()
        finally:
            self._taking = False
        self.close()
        self.view.grab_focus()

    def _take_prompt(self, prompt: dict) -> None:
        """Ask for what `prompt` puts in the message, by its form where it has arguments."""
        assert self.prompts is not None
        word, prompts = self._first_word(), self.prompts

        def put(found: dict) -> None:
            self._put(word, found['text'])
            prompts.attach(prompt, found)
        if prompt['arguments']:
            from .prompt_dialog import PromptDialog
            self._dismiss()
            dialog = self.dialog = PromptDialog(prompts, prompt, put)

            def closed(*_args) -> None:
                self.dialog = None
                self.view.grab_focus()
            dialog.connect('closed', closed)
            dialog.present(self.composer)
            return

        def answered(found: Any, words: str) -> None:
            self._awaited = None
            if words:
                self._show(waits=False, words=words)
                self._said = word[1:]
                return
            self.close()
            put(found)
        self.offers, self._prompts = [], []
        self._show(waits=True)
        self._awaited = (word, prompts.get(prompt, {}, answered))

    def _put(self, word: str, text: str) -> None:
        """`text` in the message in place of its first `word`, the cursor after it, as one thing to undo; before what is there
        where the message begins with another word by now."""
        buffer = self.view.get_buffer()
        self._taking = True
        try:
            buffer.begin_user_action()
            if self._first_word() == word:
                buffer.delete(buffer.get_start_iter(), self._word_end())
            buffer.insert(buffer.get_start_iter(), text)
            buffer.place_cursor(buffer.get_iter_at_offset(len(text)))
            buffer.end_user_action()
        finally:
            self._taking = False
        self._dismissed = self.typed()  # a text that is one word with a slash before it opens no list
        self.view.grab_focus()

    def shut(self) -> None:
        """The tab is going: a prompt awaited is given up, and a form that is open closes."""
        self.close()
        if self.dialog is not None:
            self.dialog.force_close()
        if self.prompts is not None:
            self.prompts.close()

    def _unrealized(self, *_args) -> None:
        self.close()
        if self.popover.get_parent() is not None:
            self.popover.unparent()
