"""JSON editor and response view, with portal-based import and export."""
from gettext import gettext as _, ngettext
from typing import Any, Optional

from gi.repository import Adw, Gtk, Gio, GLib, Pango
from ..markdown_view import GtkSource
from ..structured import formatted_json, request_format


def code_view(editable=False, *, language='json'):
    if GtkSource:
        buffer = GtkSource.Buffer()
        buffer.set_language(GtkSource.LanguageManager.get_default().get_language(language) if language else None)
        view = GtkSource.View.new_with_buffer(buffer)
        view.set_show_line_numbers(editable)
        view.set_auto_indent(True)
        view.set_tab_width(2)
        manager = Adw.StyleManager.get_default()
        def style(*args):
            name = 'oblivion' if manager.get_dark() else 'classic'
            buffer.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme(name))
        style()
        handler = manager.connect('notify::dark', style)
        view.connect('destroy', lambda *args: manager.disconnect(handler))
    else:
        view = Gtk.TextView(monospace=True)
    view.set_editable(editable)
    # Code and JSON retain their syntax direction inside an Arabic interface.
    # Plain document editors inherit the interface direction.
    if language:
        view.set_direction(Gtk.TextDirection.LTR)
    view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    view.set_hexpand(True)
    view.set_left_margin(12)
    view.set_right_margin(12)
    view.set_top_margin(8)
    view.set_bottom_margin(8)
    return view


def diff_kind(line: str, index: int) -> str:
    """How the `index`-th line of a unified diff of one file is shown: `hunk` for its two headings (its first two lines,
    `---` and `+++`) and a range's (`@@`), `added`, `removed`, or `same`. A removed line that begins `--` or an added
    one that begins `++` is removed or added (`tools.os_write.diff_counts` counts them so)."""
    if (index < 2 and line.startswith(('---', '+++'))) or line.startswith('@@'):
        return 'hunk'
    if line.startswith('+'):
        return 'added'
    if line.startswith('-'):
        return 'removed'
    return 'same'


DIFF_CLASSES = {'added': 'diff-added', 'removed': 'diff-removed', 'hunk': 'dim-label'}


def lines_view(lines, label: str, kinds=None, max_height: int = 360, kind: str = 'text-lines') -> Gtk.Widget:
    """Lines from a run, read-only: a line each, in a fixed-width font, each set as plain text with every character
    that could change how it reads shown as its code point (`timeline.visible`), selectable, scrolled past
    `max_height`; `kinds(line, index)` gives a line's style (`DIFF_CLASSES`). Lines read left to right in any
    interface. `kind` is a style class of its own beside `diff-view`: `unified-diff` for a diff."""
    from .timeline import visible
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=['diff-view', kind])
    box.set_direction(Gtk.TextDirection.LTR)
    for index, line in enumerate(lines):
        made = Gtk.Label(label=visible(line), xalign=0, selectable=True, wrap=True,
                         wrap_mode=Pango.WrapMode.WORD_CHAR, width_chars=20, css_classes=['monospace'])
        made.set_direction(Gtk.TextDirection.LTR)
        found = DIFF_CLASSES.get(kinds(line, index)) if kinds is not None else None
        if found:
            made.add_css_class(found)
        box.append(made)
    scrolled = Gtk.ScrolledWindow(child=box, max_content_height=max_height, propagate_natural_height=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame'])
    scrolled.update_property([Gtk.AccessibleProperty.LABEL], [label])
    return scrolled


def diff_view(text: str, max_height: int = 360) -> Gtk.Widget:
    """A unified diff (`lines_view`): added lines and removed ones coloured by their own style classes (`diff-added`,
    `diff-removed`; the `+` and `-` stay, so the colour is never all that says it), its headings dim (`diff_kind`)."""
    return lines_view(text.split('\n') if text else [], _('Diff'), diff_kind, max_height, 'unified-diff')


# The most characters of a line that a long diff shows.
LINE_CHARS = 4000


class DiffList(Gtk.ListView):
    """A whole file's diff, of any length, drawn as `diff_view` draws one, a line each and only those in view: each set as
    plain text with every character that could change how it reads shown, its sign at its start, and what it is in words for a
    reader of the screen (`line_name`). `show_diff` puts another in its place, the lines that are the same left alone, so that the
    view stays where it is; `hunks` are the places of its ranges' headings, and `mark` chooses one."""

    def __init__(self) -> None:
        super().__init__(css_classes=['diff-view', 'unified-diff'])
        self.lines = Gtk.StringList()
        self.hunks: list = []
        self.marked: Optional[int] = None  # the place of the line marked
        self._bound: dict = {}
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup)
        factory.connect('bind', self._bind)
        factory.connect('unbind', lambda _factory, item: self._bound.pop(item, None))
        self.set_factory(factory)
        self.set_model(Gtk.NoSelection(model=self.lines))
        self.set_direction(Gtk.TextDirection.LTR)
        self.update_property([Gtk.AccessibleProperty.LABEL], [_('Diff')])

    @staticmethod
    def _setup(_factory: Any, item: Any) -> None:
        made = Gtk.Label(xalign=0, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, width_chars=20,
                         css_classes=['monospace'])
        made.set_direction(Gtk.TextDirection.LTR)
        item.set_child(made)
        item.set_activatable(False)

    def _bind(self, _factory: Any, item: Any) -> None:
        line, label = item.get_item().get_string(), item.get_child()
        kind = diff_kind(line, item.get_position())
        label.set_text(shown_line(line))
        for name in DIFF_CLASSES.values():
            label.remove_css_class(name)
        if kind in DIFF_CLASSES:
            label.add_css_class(DIFF_CLASSES[kind])
        item.set_accessible_label(line_name(line, kind))
        self._bound[item] = label
        self._show_mark(item, label)

    def _show_mark(self, item: Any, label: Gtk.Label) -> None:
        if self.marked is not None and item.get_position() == self.marked:
            label.add_css_class('timeline-chosen')
        else:
            label.remove_css_class('timeline-chosen')

    def show_diff(self, text: str) -> None:
        new = text.split('\n') if text else []
        old = self.text()
        same = 0
        while same < min(len(old), len(new)) and old[same] == new[same]:
            same += 1
        after = 0
        while after < min(len(old), len(new)) - same and old[-1 - after] == new[-1 - after]:
            after += 1
        if len(old) != len(new) or same < len(new):
            self.mark(None)
            self.lines.splice(same, len(old) - same - after, new[same:len(new) - after])
            self.hunks = [index for index, line in enumerate(new) if index > 1 and line.startswith('@@')]

    def text(self) -> list:
        """The lines, as the diff has them."""
        return [self.lines.get_string(index) for index in range(self.lines.get_n_items())]

    def mark(self, at: Optional[int]) -> None:
        """Mark the line at a place, brought into view, or none."""
        self.marked = at
        if at is not None:
            self.scroll_to(at, Gtk.ListScrollFlags.NONE, None)
        for item, label in self._bound.items():
            self._show_mark(item, label)

    def drawn(self) -> list:
        """The lines in view, in order, as (text, style class or None, the words a reader of the screen says), for tests."""
        return [(label.get_text(), next((name for name in DIFF_CLASSES.values() if label.has_css_class(name)), None),
                 item.get_accessible_label())
                for item, label in sorted(self._bound.items(), key=lambda pair: pair[0].get_position())]


def shown_line(line: str) -> str:
    """A line of a diff as it is shown: every character visible, and a very long one cut, saying by how much."""
    from .timeline import visible
    more = len(line) - LINE_CHARS
    if more <= 0:
        return visible(line)
    # Translators: at the end of a line of a file's changes that is too long to show whole.
    return visible(line[:LINE_CHARS]) + ngettext('… ({n} more character)', '… ({n} more characters)', more).format(n=more)


def line_name(line: str, kind: str) -> str:
    """What a reader of the screen says of a line of a diff: what it is, in a word, then the line without its sign."""
    if kind == 'hunk':
        return shown_line(line)
    words = {'added': _('Added: {line}'), 'removed': _('Removed: {line}')}.get(kind, _('Unchanged: {line}'))
    return words.format(line=shown_line(line[1:]))


def diff_lines(view: Gtk.Widget) -> list:
    """The lines a `diff_view` shows, as (text, style class or None), for tests and readers."""
    box = view.get_child().get_child() if isinstance(view.get_child(), Gtk.Viewport) else view.get_child()
    found = []
    child = box.get_first_child()
    while child is not None:
        classes = [name for name in ('diff-added', 'diff-removed', 'dim-label') if child.has_css_class(name)]
        found.append((child.get_text(), classes[0] if classes else None))
        child = child.get_next_sibling()
    return found


def editor_frame(view, **kwargs):
    scrolled = Gtk.ScrolledWindow(child=view, hscrollbar_policy=Gtk.PolicyType.NEVER, **kwargs)
    scrolled.add_css_class('editor-frame')
    return scrolled


def buffer_text(view):
    buffer = view.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)


def json_filter():
    filter = Gtk.FileFilter(name=_('JSON files'))
    filter.add_pattern('*.json')
    filter.add_mime_type('application/json')
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(filter)
    return filters


class TextEditor(Adw.Dialog):
    def __init__(self, text, on_apply, *, title, hint, validate=None, import_title=None, apply_label=None):
        super().__init__(title=title, content_width=640, content_height=520)
        self.validate = validate
        self.import_title = import_title
        self._cancel = Gio.Cancellable()
        self.connect('closed', lambda *args: self._cancel.cancel())
        self.on_apply = on_apply
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.header = header
        if import_title:
            import_button = Gtk.Button(label=_('Import…'))
            import_button.connect('clicked', self.import_text)
            header.pack_start(import_button)
        apply = Gtk.Button(label=apply_label or _('Apply'))
        apply.add_css_class('suggested-action')
        apply.connect('clicked', self.apply_text)
        self.apply_button = apply
        header.pack_end(apply)
        toolbar.add_top_bar(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        self.content_box = box
        hint = Gtk.Label(label=hint,
                         wrap=True, xalign=0)
        box.append(hint)
        self.editor = code_view(editable=True)
        self.editor.get_buffer().set_text(text)
        editor_label = Gtk.Label(label=_('Content'), xalign=0, mnemonic_widget=self.editor)
        box.append(editor_label)
        box.append(editor_frame(self.editor, vexpand=True))
        self.error_label = Gtk.Label(wrap=True, xalign=0, selectable=True, visible=False)
        self.error_label.add_css_class('error')
        box.append(self.error_label)
        toolbar.set_content(box)
        self.set_child(toolbar)

    def show_error(self, error):
        self.error_label.set_text(str(error))
        self.error_label.set_visible(True)

    def apply_text(self, *args):
        text = buffer_text(self.editor)
        try:
            if self.validate:
                self.validate(text)
        except (ValueError, RecursionError) as exc:
            self.show_error(exc)
            return
        if self.on_apply(text) is False:
            return
        self.close()

    def import_text(self, *args):
        dialog = Gtk.FileDialog(title=self.import_title, filters=json_filter())
        def selected(dialog, result):
            try:
                file = dialog.open_finish(result)
                file.load_contents_async(self._cancel, loaded)
            except GLib.Error as exc:
                if not self._cancel.is_cancelled() and not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.show_error(exc.message)
        def loaded(file, result):
            try:
                _ok, contents, _etag = file.load_contents_finish(result)
                if not self._cancel.is_cancelled():
                    self.editor.get_buffer().set_text(contents.decode('utf-8-sig'))
                    self.error_label.set_visible(False)
            except (GLib.Error, UnicodeError) as exc:
                if not self._cancel.is_cancelled():
                    self.show_error(exc)
        dialog.open(self.get_root(), self._cancel, selected)

    def export_text(self, title, filename):
        text = buffer_text(self.editor)
        try:
            if self.validate:
                self.validate(text)
        except (ValueError, RecursionError) as exc:
            self.show_error(exc)
            return
        dialog = Gtk.FileDialog(title=title, initial_name=filename, filters=json_filter())
        def selected(dialog, result):
            try:
                file = dialog.save_finish(result)
                file.replace_contents_bytes_async(GLib.Bytes.new(text.encode('utf-8')), None, False,
                                                  Gio.FileCreateFlags.NONE, self._cancel, saved)
            except GLib.Error as exc:
                if not self._cancel.is_cancelled() and not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.show_error(exc)
        def saved(file, result):
            try:
                file.replace_contents_finish(result)
            except GLib.Error as exc:
                if not self._cancel.is_cancelled():
                    self.show_error(exc)
        dialog.save(self.get_root(), self._cancel, selected)


class SchemaEditor(TextEditor):
    def __init__(self, text, on_apply):
        super().__init__(text, on_apply, title=_('JSON Schema'),
                         hint=_('Paste or import a self-contained JSON Schema. Describe the expected JSON in your prompt.'),
                         validate=lambda text: request_format('schema', text), import_title=_('Import JSON Schema'))

    apply_schema = TextEditor.apply_text
    import_schema = TextEditor.import_text


class JsonResponseView(Gtk.Box):
    def __init__(self, has_schema=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        self.has_schema = has_schema
        self.raw = ''
        self.pretty = None
        self._cancel = Gio.Cancellable()
        self.connect('destroy', lambda *args: self._cancel.cancel())
        self.status_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.append(self.status_label)
        self.view = code_view()
        self.append(self.view)
        actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6,
                              row_spacing=6, min_children_per_line=1, max_children_per_line=4)
        self.raw_toggle = Gtk.ToggleButton(label=_('Raw'), sensitive=False)
        self.raw_toggle.connect('toggled', lambda *args: self.render())
        self.copy_json = Gtk.Button(label=_('Copy JSON'), sensitive=False)
        self.copy_json.connect('clicked', lambda *args: self.get_clipboard().set(self.pretty or ''))
        self.save_json = Gtk.Button(label=_('Save JSON…'), sensitive=False)
        self.save_json.connect('clicked', self.export)
        copy_raw = Gtk.Button(label=_('Copy Raw'))
        copy_raw.connect('clicked', lambda *args: self.get_clipboard().set(self.raw))
        for button in (self.raw_toggle, copy_raw, self.copy_json, self.save_json):
            actions.append(button)
        self.append(actions)

    def update(self, text):
        self.raw = text
        self.render()

    def render(self):
        self.view.get_buffer().set_text(self.pretty if self.pretty is not None and not self.raw_toggle.get_active() else self.raw)

    def finish(self, validation):
        validation = validation or {'status': 'incomplete'}
        status = validation.get('status')
        labels = {'valid': _('Matches JSON Schema') if self.has_schema else _('Valid JSON'),
                  'incomplete': _('Incomplete JSON response'),
                  'invalid_json': _('Invalid JSON'), 'schema_mismatch': _('JSON does not match the schema'),
                  'validation_error': _('Schema validation could not finish')}
        label = labels.get(status, _('JSON response'))
        if validation.get('message'):
            label += ': ' + validation.get('path', '') + ' ' + validation['message']
        self.status_label.set_text(label)
        self.pretty = None
        if status != 'incomplete':
            try:
                self.pretty = formatted_json(self.raw)
            except (ValueError, RecursionError):
                pass
        for button in (self.raw_toggle, self.copy_json, self.save_json):
            button.set_sensitive(self.pretty is not None)
        self.render()

    def export(self, *args):
        if self.pretty is None:
            return
        contents = self.pretty.encode('utf-8')
        dialog = Gtk.FileDialog(title=_('Save JSON'), initial_name='response.json', filters=json_filter())
        def error(exc):
            if not self._cancel.is_cancelled():
                alert = Adw.AlertDialog(heading=_('JSON could not be saved'), body=str(exc))
                alert.add_response('close', _('Close'))
                alert.present(self.get_root())
        def selected(dialog, result):
            try:
                file = dialog.save_finish(result)
                file.replace_contents_bytes_async(GLib.Bytes.new(contents), None, False,
                                                  Gio.FileCreateFlags.NONE, self._cancel, saved)
            except GLib.Error as exc:
                if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    error(exc)
        def saved(file, result):
            try:
                file.replace_contents_finish(result)
            except GLib.Error as exc:
                error(exc)
        dialog.save(self.get_root(), self._cancel, selected)
