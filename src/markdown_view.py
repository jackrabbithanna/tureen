from gettext import gettext as _
import html
import math
import re
import secrets
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple
from html.parser import HTMLParser
from gi.repository import Gtk, Gdk, Gio, GLib, Graphene, Gsk, Pango, GObject, Adw

from . import citations, math_render
from .diagram_block import DiagramBlock
from .markdown_syntax import FENCE, FENCE_CLOSE, FENCE_OPEN, is_diagram, named_blocks, named_diagram, table_start
from .named_diagrams import Names

try:
    import markdown
except ImportError:
    markdown = None

try:
    import gi
    gi.require_version('GtkSource', '5')
    from gi.repository import GtkSource
except (ImportError, ValueError):
    GtkSource = None

try:
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw
except (ImportError, ValueError):
    Adw = None

# How large each heading is drawn.
HEADING_SIZES = {'h1': 'xx-large', 'h2': 'xx-large', 'h3': 'x-large', 'h4': 'large', 'h5': 'large', 'h6': 'large'}
# The addresses that are a link in every view (WP-318).
WEB = ('https://', 'http://')


class Links(NamedTuple):
    """What a view is told of the links it may make beside those to the web (`MarkdownView.set_links`, WP-469). `reads(address)` says of each other address what becomes of it: '' for a
    link, None for its words alone, and for any other text its words and then that. `opens(address)` is called for one that is pressed. `known` is what `reads` goes by: told again with another, a
    view draws what has such an address anew."""
    reads: Callable[[str], Optional[str]]
    opens: Callable[[str], None]
    known: Any = None


class PangoMarkupParser(HTMLParser):
    """
    A simple HTML parser that converts a subset of HTML into Pango markup.
    Also handles ASCII table rendering for basic HTML tables.
    """
    LIST_INDENT = "    "

    def __init__(self, collect_tables: bool = False, links: Optional[Links] = None) -> None:
        super().__init__()
        self.reads = links.reads if links is not None else None  # what becomes of an address that is not of the web
        self.others = False  # there was one
        # Keep tables as data in self.tables instead of drawing them as text.
        self.collect_tables = collect_tables
        self.tables: List[Dict[str, Any]] = []
        self.output: List[str] = []
        self.tags: List[str] = []

        # List state: one entry per open list, None for bullets or the next
        # number for ordered lists.
        self.lists: List[Optional[int]] = []
        self.item_start: bool = False  # Marker written, no item content yet
        self.quotes = 0  # how many quotations are open
        # One entry per open <a>: what ends it, '' for one written as its words alone.
        self.links: List[str] = []

        # Table state
        self.in_table: bool = False
        self.table_rows: List[List[str]] = []
        self.current_row: List[str] = []
        self.in_cell: bool = False
        self.cell_content: str = "" # Buffer for cell content
        
    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag == 'table':
            self.in_table = True
            self.table_rows = []
            self.table_align: List[float] = []
            self.table_has_header = False
            self.output.append("\n") # Spacing before table
        elif tag == 'tr':
            if self.in_table:
                self.current_row = []
        elif tag in ['td', 'th']:
            if self.in_table:
                self.in_cell = True
                self.cell_content = ""
                if not self.table_rows:
                    self.table_has_header = self.table_has_header or tag == 'th'
                    style = dict(attrs).get('style') or ''
                    self.table_align.append(1.0 if 'right' in style else 0.5 if 'center' in style else 0.0)
            else:
                self.output.append(" | ")
        elif tag in HEADING_SIZES:
            # One in a quotation or an item of a list is drawn as any, its markup written the other way round (`HEADING_MARKUP`).
            size, weight = f"size='{HEADING_SIZES[tag]}'", "weight='bold'"
            self.output.append('\n<span {} {}>'.format(*((weight, size) if self.quotes or self.lists else (size, weight))))
        elif tag in ['b', 'strong']:
            tag_str = "<b>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['i', 'em']:
            tag_str = "<i>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['s', 'del', 'strike']:
            tag_str = "<s>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['code', 'tt']:
            tag_str = "<tt>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag == 'p':
            if self.lists:
                if not self.item_start:
                    # Later paragraphs of an item line up under its text.
                    self._ensure_newline()
                    self.output.append(self.LIST_INDENT * len(self.lists))
            elif not self.in_table and self.output and not self.output[-1].endswith("\n\n"):
                self.output.append("\n")
        elif tag in ['ul', 'ol']:
            if self.lists:
                self._ensure_newline()
            else:
                self.output.append("\n")
            number: Optional[int] = None
            if tag == 'ol':
                try:
                    number = int(dict(attrs).get('start') or 1)
                except ValueError:
                    number = 1
            self.lists.append(number)
            self.item_start = False
        elif tag == 'li':
            self._ensure_newline()
            indent = self.LIST_INDENT * max(len(self.lists) - 1, 0)
            number = self.lists[-1] if self.lists else None
            if number is None:
                self.output.append(f"{indent}• ")
            else:
                self.output.append(f"{indent}{number}. ")
                self.lists[-1] = number + 1
            self.item_start = True
        elif tag == 'a':
            # Only an address of the web is a link (WP-318): the text is a model's, and may be what a site wrote. Any
            # other, a file's, a script's, a data address, mail or a path, is drawn as its words alone, but for those the view was told of (`Links`).
            href = (dict(attrs).get('href') or '').strip()
            linked, after = href.lower().startswith(WEB), ''
            if not linked:
                linked, after = self._read(href)
            self.links.append('</a>' if linked else after)
            if linked:
                self._write(f"<a href='{html.escape(href)}'>")
        elif self.reads is not None and tag.startswith('plan:'):
            # `<plan:3>`, an address between angle brackets by itself (`plan_sections.links`).
            linked, after = self._read(tag)
            self._write(f"<a href='{html.escape(tag)}'>{html.escape(tag)}</a>" if linked else html.escape(tag) + after)
        elif tag == 'br':
            if self.in_table:
                self.cell_content += " "
            else:
                self.output.append("\n")
        elif tag == 'hr':
            self.output.append("\n" + "─" * 20 + "\n")
        elif tag == 'pre':
            self.output.append("\n  ") 
        elif tag == 'blockquote':
            self.output.append("\n  <i>") # Indent and italicize quote
            self.quotes += 1
            
    def handle_endtag(self, tag: str) -> None:
        if tag == 'table':
            self.in_table = False
            if self.collect_tables:
                header = self.table_rows[:1] if self.table_has_header else []
                self.tables.append({'header': header[0] if header else [], 'align': self.table_align,
                                    'rows': self.table_rows[len(header):]})
            else:
                self.render_ascii_table()
            self.output.append("\n")
        elif tag == 'tr':
            if self.in_table:
                self.table_rows.append(self.current_row)
            else:
                self.output.append("\n")
        elif tag in ['td', 'th']:
            if self.in_table:
                self.in_cell = False
                self.current_row.append(self.cell_content.strip())
        elif tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6']:
            self.output.append("</span>\n")
        elif tag in ['b', 'strong']:
            tag_str = "</b>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['i', 'em']:
            tag_str = "</i>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['s', 'del', 'strike']:
            tag_str = "</s>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag in ['code', 'tt']:
            tag_str = "</tt>"
            if self.in_table:
                self.cell_content += tag_str
            else:
                self.output.append(tag_str)
        elif tag == 'p':
            if self.lists:
                self._ensure_newline()
            elif not self.in_table:
                self.output.append("\n")
        elif tag == 'a':
            self._write(self.links.pop() if self.links else '')
        elif tag == 'li':
            self._ensure_newline()
            self.item_start = False
        elif tag in ['ul', 'ol']:
            if self.lists:
                self.lists.pop()
            self.item_start = False
        elif tag == 'blockquote':
            self.output.append("</i>\n")
            self.quotes -= 1
        elif tag == 'pre':
            self.output.append("\n")

    def _read(self, address: str) -> Tuple[bool, str]:
        """Whether an address that is not of the web is a link here, and what stands after its words where it is none."""
        self.others = True
        said = self.reads(address) if self.reads is not None and address else None
        return said == '', html.escape(said or '')

    def _write(self, markup: str) -> None:
        if self.in_table:
            self.cell_content += markup
        elif markup:
            self.output.append(markup)

    def handle_data(self, data: str) -> None:
        if self.in_table and self.in_cell:
            self.cell_content += html.escape(data) 
        elif not self.in_table:
            if self.lists:
                # Line breaks between list tags are HTML formatting, not content.
                if not data.strip() and (self.item_start or not self.output or self.output[-1].endswith("\n")):
                    return
                if self.item_start:
                    data = data.lstrip()
                self.item_start = False
            self.output.append(html.escape(data))

    def _ensure_newline(self) -> None:
        if self.output and not self.output[-1].endswith("\n"):
            self.output.append("\n")

    def render_ascii_table(self) -> None:
        """Renders the collected table rows as an ASCII table using Pango tags for styling."""
        if not self.table_rows:
            return
            
        def visible_len(s: str) -> int:
            """Helper to get visible length (ignoring pango tags)."""
            return len(re.sub(r'<[^>]+>', '', s))

        # Handle multi-line cells: replace <br> with \n and split
        processed_rows = []
        for cells in self.table_rows:
            processed_row = []
            for cell in cells:
                cell_text = re.sub(r'<br\s*/?>', '\n', cell, flags=re.IGNORECASE)
                processed_row.append(cell_text.split('\n'))
            processed_rows.append(processed_row)

        # Calc max widths
        col_widths: Dict[int, int] = {}
        for row in processed_rows:
            for i, cell_lines in enumerate(row):
                max_line_len = max((visible_len(line) for line in cell_lines), default=0)
                col_widths[i] = max(col_widths.get(i, 0), max_line_len)
        
        # Generate lines
        lines: List[str] = []
        for row in processed_rows:
            max_height = max((len(cell_lines) for cell_lines in row), default=1)
            for h in range(max_height):
                line_parts: List[str] = []
                for i, cell_lines in enumerate(row):
                    width = col_widths.get(i, 0)
                    if h < len(cell_lines):
                        cell_line = cell_lines[h]
                    else:
                        cell_line = ""
                    v_len = visible_len(cell_line)
                    padding = width - v_len
                    line_parts.append(cell_line + " " * padding)
                lines.append(" | ".join(line_parts))
            
        table_str = "\n".join(lines)
        self.output.append(f"<tt>{table_str}</tt>")

    def get_markup(self) -> str:
        """Returns the accumulated Pango markup."""
        return "".join(self.output).strip()


MARKDOWN_EXTENSIONS = ['extra', 'fenced_code', 'sane_lists']
# Long responses are rendered as separate segments of about this many characters,
# so that streamed text only re-renders the segment still being written.
SEGMENT_SIZE = 2000
# The most characters of a text drawn over another that may be made anew for the two to count as near (`MarkdownView.near`).
NEAR = 16000
DISPLAY_OPENER = re.compile(r'\\\[|\$\$|\\begin\{')
# A line that may belong to the list, quote or indented block before the blank line above it.
CONTINUATION = re.compile(r'[ \t>:]|[-*+][ \t]|\d+[.)][ \t]')


def segment_ends(text: str, complete: bool = True) -> List[int]:
    """Offsets where text can be cut into segments that render independently.

    A cut is made at the first paragraph break once a segment is long enough. Text
    added after a cut never changes the segments before it, so they can be left
    alone while a response streams in. The last line only counts when it is
    complete, as an unfinished line may still turn into a list item.
    """
    ends: List[int] = []
    lines = text.split('\n')
    start = pos = 0
    fence: Optional[str] = None
    blank = False
    prose: List[str] = []
    for index, line in enumerate(lines):
        if fence:
            close = FENCE_CLOSE.match(line)
            if close and close.group(2)[0] == fence[0] and len(close.group(2)) >= len(fence):
                fence = None
        elif not line.strip():
            blank = True
        else:
            if (blank and pos - start >= SEGMENT_SIZE and (complete or index < len(lines) - 1)
                    and not CONTINUATION.match(line)
                    # An equation that is still open could reach back across the cut.
                    and not DISPLAY_OPENER.search(math_render.DISPLAY_MATH.sub('', '\n'.join(prose)))):
                ends.append(pos)
                start = pos
                prose = []
            blank = False
            opening = FENCE_OPEN.match(line)
            if opening:
                fence = opening.group(2)
            else:
                prose.append(line)
        pos += len(line) + 1
    return ends


def table_data(text: str, links: Optional[Links] = None) -> Optional[Dict[str, Any]]:
    """Parses one Markdown table into a header, column alignments and rows of Pango markup; `others` is there where it has an address that is not of the web."""
    if not markdown:
        return None
    try:
        text, spans = math_render.protect(text)
        parser = PangoMarkupParser(collect_tables=True, links=links)
        parser.feed(markdown.markdown(text, extensions=MARKDOWN_EXTENSIONS))
    except Exception:
        return None
    if len(parser.tables) != 1 or not parser.tables[0]['header'] or parser.get_markup():
        return None
    table = parser.tables[0]
    # A header without rows comes back with one empty row.
    if len(table['rows']) == 1 and not any(table['rows'][0]):
        table['rows'] = []
    table['header'] = [math_render.restore(cell, spans) for cell in table['header']]
    table['rows'] = [[math_render.restore(cell, spans) for cell in row] for row in table['rows']]
    if parser.others:
        table['others'] = True
    return table


# The address of a citation's mark: its place among the marks the view was given. Only `linked_marks` writes a link with it;
# a link of the text's own is drawn only to the web (`PangoMarkupParser`).
MARK_LINK = 'tureen-citation:'


def linked_marks(markup: str, token: 're.Pattern', marks=()) -> str:
    """Markup with the marks `token` finds in it (`citations.drawn`) as small links, each after the link, the code or the
    equation it is found in, which are not a mark's place."""
    made: List[str] = []
    waiting: List[str] = []
    depth = last = 0
    for match in re.finditer(token.pattern + r'|<(/?)(?:a|tt)\b[^>]*>|[\ue002\ue003]', markup):
        made.append(markup[last:match.start()])
        last = match.end()
        if match[1] is not None:
            index = int(match[1])
            url = citations.web_link(marks[index].entries[0]) if index < len(marks) else None
            if url:
                waiting.append(f"<a href='{html.escape(url)}'><b>[{match[2]}]</b></a>")
            else:
                waiting.append(f"<a href='{MARK_LINK}{match[1]}'><small>[{match[2]}]</small></a>")
        else:
            depth += -1 if match[3] or match[0] == '\ue003' else 1
            made.append(match[0])
        if depth <= 0 and waiting:
            made += waiting
            waiting = []
    return ''.join([*made, markup[last:], *waiting])


# Before GTK 4.24 column view rows stay one line tall and cut off wrapped text,
# so cells stay on one line there and wide tables scroll sideways.
WRAP_TABLE_CELLS = Gtk.check_version(4, 24, 0) is None


def font_pixels(widget: Gtk.Widget) -> float:
    """The size of the widget's font in logical pixels."""
    font = widget.get_pango_context().get_font_description()
    size = font.get_size() / Pango.SCALE or 11
    if not font.get_size_is_absolute():
        dpi = widget.get_settings().get_property('gtk-xft-dpi') / 1024
        size *= (dpi if dpi > 0 else 96) / 72
    return size


def snapshot_equation(snapshot: Gtk.Snapshot, texture: Gdk.Texture, bounds: Graphene.Rect, color: Gdk.RGBA) -> None:
    """Draws an equation in the given colour. Its texture is only a mask."""
    snapshot.push_mask(Gsk.MaskMode.ALPHA)
    snapshot.append_texture(texture, bounds)
    snapshot.pop()
    snapshot.append_color(color, bounds)
    snapshot.pop()


class MathLabel(Gtk.Label):
    """A label that draws the inline equations in its markup as images on the text's baseline.
    Equations that cannot be rendered are shown as text."""
    __gtype_name__ = 'TureenMathLabel'
    OBJECT = '￼'  # Stands in the text where an equation is drawn.

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._markup = ''
        self._equations: List[Tuple[int, Tuple[Gdk.Texture, float, float, float]]] = []
        self.connect('notify::scale-factor', lambda *args: self.set_markup(self._markup))
        self.connect('activate-link', MathLabel._pressed)

    def _pressed(self, uri: str) -> bool:
        """A citation's mark opens its popover, in the view the label is in; a link the view was told of is its own to open, and one to the web GTK's."""
        if uri.lower().startswith(WEB):
            return False
        view = self.get_ancestor(MarkdownView)
        if not uri.startswith(MARK_LINK):
            return view is not None and view.open_link(uri)
        if view is not None:
            view.open_mark(uri, self)
        return True

    def _before(self, uri: str) -> str:
        """The text drawn before the link to `uri`."""
        markup = self.get_label()
        return markup_text(markup[:max(markup.find(f"<a href='{uri}'>"), 0)])

    def focus_link(self, uri: str) -> None:
        """Put the keyboard on the link to `uri`, with nothing selected: Enter follows it again."""
        self.grab_focus()
        at = len(self._before(uri)) + 1
        self.select_region(at, at)

    def link_place(self, uri: str) -> Gdk.Rectangle:
        """Where the link to `uri` is drawn, in the label."""
        first = len(self._before(uri).encode('utf-8'))
        left, top = self.get_layout_offsets()
        start, last = (self.get_layout().index_to_pos(index) for index in (first, first + 1))
        place = Gdk.Rectangle()
        place.x, place.y = left + start.x // Pango.SCALE, top + start.y // Pango.SCALE
        place.width = max((last.x + last.width - start.x) // Pango.SCALE, 1) if last.y == start.y else 1
        place.height = start.height // Pango.SCALE
        return place

    def set_markup(self, markup: str) -> None:
        self._markup = markup
        had_equations = bool(self._equations)
        self._equations = []
        if '' not in markup:
            Gtk.Label.set_markup(self, markup)
            if had_equations:
                self.set_attributes(None)
            return
        size, scale = round(font_pixels(self)), self.get_scale_factor()
        images = []

        def convert(tex: str) -> str:
            image = math_render.render(tex, size, scale, True)
            if not image:
                return math_render.inline_markup(tex)
            images.append(image)
            return self.OBJECT

        Gtk.Label.set_markup(self, math_render.expand(markup.replace(self.OBJECT, ''), convert))
        # Each stand-in character is given the size of its equation, so the text makes room for it.
        attributes = Pango.AttrList()
        index = 0
        for image, before in zip(images, self.get_text().split(self.OBJECT)):
            index += len(before.encode())
            texture, width, height, ascent = image
            shape = Pango.Rectangle()
            shape.x, shape.y = 0, -round(ascent * Pango.SCALE)
            shape.width, shape.height = round(width * Pango.SCALE), round(height * Pango.SCALE)
            attribute = Pango.attr_shape_new(shape, shape)
            attribute.start_index, attribute.end_index = index, index + len(self.OBJECT.encode())
            attributes.insert(attribute)
            self._equations.append((index, image))
            index += len(self.OBJECT.encode())
        self.set_attributes(attributes)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        Gtk.Label.do_snapshot(self, snapshot)
        if not self._equations:
            return
        layout = self.get_layout()
        left, top = self.get_layout_offsets()
        baselines = []
        lines = layout.get_iter()
        while True:
            baselines.append(lines.get_baseline())
            if not lines.next_line():
                break
        color = self.get_color()
        for index, (texture, width, height, ascent) in self._equations:
            line = layout.index_to_line_x(index, False)[0]
            x = left + layout.index_to_pos(index).x / Pango.SCALE
            y = top + baselines[line] / Pango.SCALE - ascent
            snapshot_equation(snapshot, texture, Graphene.Rect().init(round(x), round(y), width, height), color)


class TableRow(GObject.Object):
    def __init__(self, cells: List[str]) -> None:
        super().__init__()
        self.cells = cells


class TableBlock(Gtk.Box):
    """A Markdown table shown in a column view that is always as tall as its rows."""
    __gtype_name__ = 'TureenTableBlock'

    def __init__(self, data: Dict[str, Any], raw: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.START)
        self.add_css_class("table-block")
        self.add_css_class("margin-v-6")
        self.header: List[str] = data['header']
        self.align: List[float] = data['align']
        self.raw = raw
        self.others: bool = data.get('others', False)
        self._height_source = 0
        self.store = Gio.ListStore.new(TableRow)
        self.view = Gtk.ColumnView(model=Gtk.NoSelection(model=self.store), reorderable=False,
                                   show_row_separators=True, show_column_separators=True)
        self.columns: List[Gtk.ColumnViewColumn] = []
        for index, title in enumerate(self.header):
            factory = Gtk.SignalListItemFactory()
            factory.connect('setup', self._setup_cell, self.align[index] if index < len(self.align) else 0.0)
            factory.connect('bind', self._bind_cell, index)
            self.columns.append(Gtk.ColumnViewColumn(title=self._title(title), factory=factory, expand=True))
            self.view.append_column(self.columns[-1])
        self.scrolled = Gtk.ScrolledWindow(child=self.view, propagate_natural_width=True, propagate_natural_height=True)
        self.scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        # Rows changing height show up on the vertical adjustment, a new width on the horizontal one.
        self.scrolled.get_vadjustment().connect('changed', self._queue_height)
        self.scrolled.get_hadjustment().connect('changed', self._queue_height)
        # The border is on a separate frame so the scrolled window's height is exactly its request.
        self.append(Gtk.Frame(child=self.scrolled))
        copy_button = Gtk.Button(label=_('Copy Table'), halign=Gtk.Align.END)
        from .widgets.feedback import copy_text
        copy_button.connect('clicked', lambda button: copy_text(button, self.raw))
        self.append(copy_button)
        self.set_rows(data['rows'])

    def _setup_cell(self, factory: Any, item: Any, xalign: float) -> None:
        justify = Gtk.Justification.RIGHT if xalign == 1.0 else Gtk.Justification.CENTER if xalign == 0.5 else Gtk.Justification.LEFT
        item.set_child(MathLabel(use_markup=True, selectable=True, wrap=WRAP_TABLE_CELLS, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                 xalign=xalign, yalign=0, justify=justify))

    def _bind_cell(self, factory: Any, item: Any, index: int) -> None:
        cells = item.get_item().cells
        item.get_child().set_markup(cells[index] if index < len(cells) else "")

    @staticmethod
    def _title(markup: str) -> str:
        """Column titles are plain text."""
        return html.unescape(re.sub(r'<[^>]+>', '', math_render.to_text(markup)))

    def set_header(self, header: List[str]) -> None:
        """Replaces the titles, of as many columns."""
        self.header = header
        for column, markup in zip(self.columns, header):
            column.set_title(self._title(markup))

    def set_rows(self, rows: List[List[str]]) -> None:
        """Replaces the rows, leaving unchanged leading rows in place."""
        old = [self.store.get_item(i).cells for i in range(self.store.get_n_items())]
        start = 0
        while start < min(len(old), len(rows)) and old[start] == rows[start]:
            start += 1
        if start == len(old) == len(rows):
            return
        self.store.splice(start, len(old) - start, [TableRow(row) for row in rows[start:]])
        self._queue_height()

    def _queue_height(self, *args: Any) -> None:
        if not self._height_source:
            self._height_source = GLib.idle_add(self._sync_height)

    def _sync_height(self) -> bool:
        """Column views request a height that ignores how cells wrap at the
        allocated width, so request the height the rows really need."""
        self._height_source = 0
        scrolled = self.scrolled
        if not scrolled.get_mapped() or scrolled.get_height() <= 0:
            return False
        adjustment = scrolled.get_vadjustment()
        if adjustment.get_upper() > adjustment.get_page_size() + 1:
            # Rows are cut off: grow by the missing amount.
            want = scrolled.get_height() + adjustment.get_upper() - adjustment.get_page_size()
        else:
            # Everything fits: shrink to the bottom edge of the last row.
            rows = self.view.get_last_child()
            ok, bounds = rows.compute_bounds(scrolled)
            if not ok:
                return False
            bottom = bounds.get_y()
            below = scrolled.get_height() - (bounds.get_y() + bounds.get_height())
            row = rows.get_first_child()
            while row:
                ok, row_bounds = row.compute_bounds(scrolled)
                if ok:
                    bottom = max(bottom, row_bounds.get_y() + row_bounds.get_height())
                row = row.get_next_sibling()
            want = bottom + max(below, 0)
        want = math.ceil(want)
        if abs(want - scrolled.get_height()) > 1:
            scrolled.set_size_request(-1, want)
        return False


class MathPicture(Gtk.Widget):
    """A rendered equation, drawn in the text colour and sized to match the text."""
    __gtype_name__ = 'TureenMathPicture'

    def __init__(self) -> None:
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self._tex = ''
        self._image: Optional[Tuple[Gdk.Texture, float, float, float]] = None
        self.connect('notify::scale-factor', lambda *args: self.set_tex(self._tex))

    def set_tex(self, tex: str) -> bool:
        """Renders the equation. Returns False if it cannot be rendered."""
        self._tex = tex
        # Display equations read best a little larger than the text around them.
        self._image = math_render.render(tex, round(font_pixels(self) * 1.2), self.get_scale_factor())
        self.queue_resize()
        return self._image is not None

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> Tuple[int, int, int, int]:
        size = 0
        if self._image:
            size = math.ceil(self._image[1 if orientation == Gtk.Orientation.HORIZONTAL else 2])
        return size, size, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        if not self._image:
            return
        texture, width, height, ascent = self._image
        snapshot_equation(snapshot, texture, Graphene.Rect().init(0, 0, width, height), self.get_color())


class MathBlock(Gtk.Box):
    """A display equation, with its TeX source shown instead when it cannot be rendered."""
    __gtype_name__ = 'TureenMathBlock'

    def __init__(self, tex: str) -> None:
        super().__init__(spacing=6)
        self.add_css_class("math-block")
        self.tex: Optional[str] = None
        self.picture = MathPicture()
        self.scrolled = Gtk.ScrolledWindow(child=self.picture, hexpand=True,
                                           propagate_natural_width=True, propagate_natural_height=True)
        self.scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.append(self.scrolled)
        self.source = Gtk.Label(selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, hexpand=True)
        self.source.add_css_class("monospace")
        self.append(self.source)
        copy_button = Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text=_('Copy TeX'), valign=Gtk.Align.CENTER)
        copy_button.add_css_class("flat")
        from .widgets.feedback import copy_text
        copy_button.connect('clicked', lambda button: copy_text(button, self.tex))
        self.append(copy_button)
        self.set_tex(tex)

    def set_tex(self, tex: str) -> None:
        if tex == self.tex:
            return
        self.tex = tex
        rendered = self.picture.set_tex(tex)
        self.scrolled.set_visible(rendered)
        self.source.set_visible(not rendered)
        self.source.set_text(tex)
        self.picture.update_property([Gtk.AccessibleProperty.LABEL], [tex])


# A heading in the markup of a text block (`PangoMarkupParser`), which writes a span with a size for nothing else.
HEADING_MARKUP = re.compile(r"<span (?:size='(xx-large|x-large|large)' weight='bold'|weight='bold' size='(xx-large|x-large|large)')>(.*?)</span>", re.S)
HEADING_LEVELS = {'xx-large': 0, 'x-large': 1, 'large': 2}


def markup_text(markup: str) -> str:
    """The text a label draws of its markup."""
    return html.unescape(re.sub(r'<[^>]+>', '', markup))


class Heading(NamedTuple):
    """A heading as it is drawn: how deep (0 to 2), its words, and where it is, in the text of which label (in bytes); `nested`, that it stands in a quotation or an item of a list."""
    level: int
    words: str
    label: Gtk.Label
    at: int
    nested: bool = False


class MarkdownView(Gtk.Box):
    """
    A GTK widget that renders Markdown by breaking it into blocks of text and code.
    Supports incremental updates and block-level syncing to minimize UI churn.
    """
    __gtype_name__ = 'MarkdownView'

    def __init__(self, text: str = "", wrap_code=False, width_chars: int = -1, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # The smallest width of a block of text, in characters. Without one GTK lays each out at every possible break to find it, a third of the time a long document takes.
        self.width_chars = width_chars
        self.set_orientation(Gtk.Orientation.VERTICAL)
        self.set_spacing(12)
        self.set_hexpand(True)
        self.wrap_code = wrap_code
        self.add_css_class("markdown-view")
        self._text: str = text
        self._tables: Dict[str, Optional[Dict[str, Any]]] = {}
        # The marks of the citations of a reply, and what tells them from the text's own characters (`citations.token`).
        self._marks: List[citations.Mark] = []
        self._token: Optional['re.Pattern'] = None
        self._secret = ''
        self._cited: Any = None  # the popover of the mark pressed last, while it is open
        self.connect('unmap', lambda _view: self.close_mark())
        # While streaming, the leading segments that are finished and their last widget.
        self._settled_text: str = ''
        self._settled_widget: Optional[Gtk.Widget] = None

        # What the names of a session's diagrams are, for a view that is told (`set_names`), and what opens one.
        self._names: Optional[Names] = None
        self._opened: Any = None
        self._of_project = False
        self._links: Optional[Links] = None  # the links it may make beside those to the web, for a view that is told (`set_links`)

        self._theme_handler_id = None
        if Adw:
            sm = Adw.StyleManager.get_default()
            self._theme_handler_id = sm.connect("notify::dark", self._on_theme_changed)
            self.connect("destroy", self._on_destroy)
            
        self.render()

    def _on_destroy(self, widget: Gtk.Widget) -> None:
        if Adw and self._theme_handler_id:
            sm = Adw.StyleManager.get_default()
            sm.disconnect(self._theme_handler_id)

    def _on_theme_changed(self, style_manager: Any, pspec: Any) -> None:
        child = self.get_first_child()
        while child:
            if isinstance(child, DiagramBlock):
                child.restyle()
            child = child.get_next_sibling()

        is_dark = style_manager.get_dark()
        scheme_name = "oblivion" if is_dark else "classic"
        
        if not GtkSource:
            return
            
        sm = GtkSource.StyleSchemeManager.get_default()
        scheme = sm.get_scheme(scheme_name)
        if not scheme:
            return
            
        curr_child = self.get_first_child()
        while curr_child:
            code = curr_child.code if isinstance(curr_child, DiagramBlock) else curr_child
            if code.has_css_class("code-block"):
                scrolled = getattr(code, '_code_scrolled', None)
                if isinstance(scrolled, Gtk.ScrolledWindow):
                    view = scrolled.get_child()
                    if isinstance(view, GtkSource.View):
                        buffer = view.get_buffer()
                        buffer.set_style_scheme(scheme)
            curr_child = curr_child.get_next_sibling()

    def update(self, text: str, streaming: bool = False, marks: Optional[List[citations.Mark]] = None, grown: bool = False) -> None:
        """Updates the view with new markdown text.

        With streaming, text that extends what is already shown only renders the
        segments that are new or unfinished. The result is the same either way,
        apart from a last line that streaming does not yet treat as complete.

        With grown the same is done of a text that is whole as far as it goes, as a long one is given a longer beginning
        at a time, each to the end of a segment.

        `marks` are the citations of a finished reply (`citations.marks`), each drawn as a small numbered link that
        opens what it cites.
        """
        self.close_mark()
        self._marks = list(marks or [])
        if self._marks and not self._secret:
            self._secret = secrets.token_hex(8)
        self._token = citations.token(self._secret) if self._marks else None
        self._text = citations.drawn(text, self._marks, self._secret) if self._marks else text
        self.render(streaming, grown)

    def near(self, text: str) -> bool:
        """Whether `text` can be drawn over what is drawn with little made anew: no more than `NEAR` characters of it are in segments that are not as they were, and where others follow those,
        they have the same kinds of blocks as the ones they take the place of, so that each widget after them keeps its own."""
        was, now = ([each[start:end] for start, end in zip([0, *ends], [*ends, len(each)])] for each, ends in ((each, segment_ends(each)) for each in (self._text, text)))
        begin = next((index for index, (one, two) in enumerate(zip(was, now)) if one != two), min(len(was), len(now)))
        was, now = was[begin:], now[begin:]
        same = next((index for index, (one, two) in enumerate(zip(reversed(was), reversed(now))) if one != two), min(len(was), len(now)))
        was, now = was[:len(was) - same], now[:len(now) - same]
        kinds = [[block['type'] for segment in segments for block in self._parse_blocks(segment.rstrip())] for segments in (was, now)] if same else []
        return sum(map(len, now)) <= NEAR and (not same or kinds[0] == kinds[1])

    def set_names(self, names: Optional[Names], opened: Any = None, of_project: bool = False) -> None:
        """Draw a block that names a diagram of a session (step 20, WP-401) as that diagram: `names` says which version each name
        is (`named_diagrams.read`), and `opened(name, version)` opens it, `opened(name, version, True)` one that is the project's. `of_project`: the text is a plan of a project, which shows the
        project's diagrams alone. A view never told draws the block as code."""
        if names != self._names:
            self._names, self._opened, self._of_project = names, opened, of_project
            if named_blocks(self._text):
                self.render()

    def set_links(self, links: Optional[Links]) -> None:
        """Make links of other addresses than the web's (step 25, WP-469), as `links` says. A view never told draws each as its words alone."""
        if links == self._links:
            return
        self._links, self._tables = links, {}
        child = self.get_first_child()
        while child is not None:
            if isinstance(child, MathLabel) and getattr(child, '_others', False):
                text, child._raw_md = child._raw_md, None
                self._update_text_block(child, text)
            elif isinstance(child, TableBlock) and child.others:
                data = table_data(child.raw, links)
                if data is not None:
                    child.set_header(data['header'])
                    child.set_rows(data['rows'])
            child = child.get_next_sibling()

    def open_link(self, uri: str) -> bool:
        """A link that is not to the web pressed: whether the view was told what opens it."""
        if self._links is None:
            return False
        self._links.opens(uri)
        return True

    def open_mark(self, uri: str, label: 'MathLabel') -> None:
        """Show what the mark pressed in `label` cites, in a popover at the mark."""
        index = uri[len(MARK_LINK):]
        if not index.isdecimal() or int(index) >= len(self._marks):
            return
        from .widgets.citation_popover import CitationPopover
        self.close_mark()
        place, corner = label.link_place(uri), Graphene.Point()
        corner.x, corner.y = place.x, place.y
        found, there = label.compute_point(self, corner)
        if found:
            place.x, place.y = round(there.x), round(there.y)
        self._cited = CitationPopover(self._marks[int(index)].entries)
        self._cited.set_parent(self)
        self._cited.set_pointing_to(place)
        self._cited.connect('closed', self._mark_closed, label, uri)
        self._cited.popup()

    def _mark_closed(self, popover: Any, label: 'MathLabel', uri: str) -> None:
        if popover is self._cited:
            root = self.get_root()
            focus = root.get_focus() if root is not None else None
            if focus is not None and focus.is_ancestor(popover) and label.is_ancestor(self):
                label.focus_link(uri)  # not where a press elsewhere closed it and took the keyboard
            # Once GTK is done with its signal.
            GLib.idle_add(lambda: self.close_mark() if self._cited is popover else None)

    def close_mark(self) -> None:
        """Let go of the popover of a mark: closed, or what it is of is drawn again."""
        popover, self._cited = self._cited, None
        if popover is not None:
            popover.unparent()

    def _unmarked(self, text: str) -> str:
        return self._token.sub('', text) if self._token is not None else text

    def _linked(self, markup: str) -> str:
        return linked_marks(markup, self._token, self._marks) if self._token is not None else markup

    def headings(self) -> List[Heading]:
        """The headings drawn that say something, in order."""
        found: List[Heading] = []
        child = self.get_first_child()
        while child is not None:
            if isinstance(child, MathLabel):
                markup = child.get_label()
                for heading in HEADING_MARKUP.finditer(markup):
                    words = ' '.join(markup_text(heading.group(3)).replace(MathLabel.OBJECT, ' ').split())
                    if words:
                        found.append(Heading(HEADING_LEVELS[heading.group(1) or heading.group(2)], words, child,
                                             len(markup_text(markup[:heading.start()]).encode('utf-8')), heading.group(1) is None))
            child = child.get_next_sibling()
        return found

    def render(self, streaming: bool = False, grown: bool = False) -> None:
        """Parses and renders the current markdown text."""
        text = self._text
        if not (streaming or grown) or not text.startswith(self._settled_text):
            self._settled_text, self._settled_widget = '', None
        offset = len(self._settled_text)
        rest = text[offset:]
        start = 0
        for end in segment_ends(rest, complete=not streaming):
            blocks = self._blocks(rest[start:end].rstrip(), {}, streaming)
            self._settled_widget = self._sync_view(blocks, self._settled_widget, trim=False)
            start = end
        if start:
            self._settled_text = text[:offset + start]
        tables: Dict[str, Optional[Dict[str, Any]]] = {}
        self._sync_view(self._blocks(rest[start:], tables, streaming), self._settled_widget)
        self._tables = tables

    def _blocks(self, text: str, tables: Dict[str, Optional[Dict[str, Any]]], streaming: bool) -> List[Dict[str, Any]]:
        """Parses one segment, recording the tables it parsed in `tables`. A diagram whose fence is open is still being
        written while the text streams, and as it stands once it does not."""
        blocks = self._parse_blocks(text)
        for block in blocks:
            if block['type'] == 'table':
                raw = block['content']
                data = self._tables[raw] if raw in self._tables else table_data(raw, self._links)
                tables[raw] = data
                if data is None:
                    block['type'] = 'text'  # Not a table after all
                elif self._token is not None:
                    block['data'] = dict(data, header=[self._linked(cell) for cell in data['header']],
                                         rows=[[self._linked(cell) for cell in row] for row in data['rows']])
                    block['content'] = self._unmarked(raw)
                else:
                    block['data'] = data
            elif block['type'] != 'text':
                block['content'] = self._unmarked(block['content'])  # no mark's place (`citations.marks`)
                if block['type'] == 'diagram' and 'named' not in block and not streaming:
                    block['closed'] = True
        return blocks

    def _parse_blocks(self, text: str) -> List[Dict[str, Any]]:
        """Parses markdown text into a list of block dictionaries."""
        blocks: List[Dict[str, Any]] = []
        lines = text.split('\n')
        i = 0
        n = len(lines)
        
        while i < n:
            line = lines[i]
            match = FENCE_OPEN.match(line)
            
            if match:
                indent, fence, raw_lang = match.groups()
                lang = raw_lang.strip()
                
                content_start_idx = i + 1
                code_lines = []
                closed = False
                i = content_start_idx
                while i < n:
                    curr_line = lines[i]
                    close_match = FENCE_CLOSE.match(curr_line)
                    if close_match:
                        c_indent, c_fence = close_match.groups()
                        if c_fence[0] == fence[0] and len(c_fence) >= len(fence):
                            i += 1
                            closed = True
                            break
                    
                    code_lines.append(curr_line)
                    i += 1
                
                block = {'type': 'code', 'lang': lang, 'content': "\n".join(code_lines)}
                names = getattr(self, '_names', None)  # none where the parser is used without a view
                named = named_diagram(lang, block['content']) if names is not None else None
                if is_diagram(lang):
                    block.update(type='diagram', closed=closed)
                elif named is not None:
                    block.update(type='diagram', named=named, lang='mermaid' if (names or {}).get(named) is not None else lang)
                blocks.append(block)
                continue
            
            text_buffer = []
            while i < n:
                curr_line = lines[i]
                if FENCE.match(curr_line) or table_start(lines, i):
                    break
                text_buffer.append(curr_line)
                i += 1
            
            if text_buffer:
                for kind, content in math_render.split_display("\n".join(text_buffer)):
                    blocks.append({'type': kind, 'content': content})

            if i < n and table_start(lines, i):
                end = i + 2
                while end < n and lines[end].strip() and '|' in lines[end] and not FENCE.match(lines[end]):
                    end += 1
                blocks.append({'type': 'table', 'content': "\n".join(lines[i:end])})
                i = end
                
        return blocks

    def _sync_view(self, blocks: List[Dict[str, Any]], after: Optional[Gtk.Widget] = None,
                   trim: bool = True) -> Optional[Gtk.Widget]:
        """Syncs the widgets that follow `after` with the parsed blocks, minimizing churn.
        Widgets left over are removed unless `trim` is False. Returns the last block's widget."""
        curr_child = after.get_next_sibling() if after else self.get_first_child()
        prev_child: Optional[Gtk.Widget] = after
        
        for block in blocks:
            match = False
            if curr_child:
                is_code = curr_child.has_css_class("code-block")
                is_text = isinstance(curr_child, Gtk.Label)
                
                if block['type'] == 'code' and is_code and curr_child._lang == block['lang']:
                    self._update_code_block(curr_child, block['lang'], block['content'])
                    match = True
                elif block['type'] == 'text' and is_text:
                    self._update_text_block(curr_child, block['content'])
                    match = True
                elif (block['type'] == 'table' and isinstance(curr_child, TableBlock)
                      and (curr_child.header, curr_child.align) == (block['data']['header'], block['data']['align'])):
                    curr_child.raw, curr_child.others = block['content'], block['data'].get('others', False)
                    curr_child.set_rows(block['data']['rows'])
                    match = True
                elif block['type'] == 'math' and isinstance(curr_child, MathBlock):
                    curr_child.set_tex(block['content'])
                    match = True
                elif (block['type'] == 'diagram' and isinstance(curr_child, DiagramBlock)
                      and (curr_child.code._lang == block['lang'] and curr_child.name if 'named' in block
                           else not curr_child.name)):
                    self._set_diagram(curr_child, block)
                    match = True
            
            if match and curr_child:
                prev_child = curr_child
                curr_child = curr_child.get_next_sibling()
            else:
                if curr_child:
                    next_s = curr_child.get_next_sibling()
                    self.remove(curr_child)
                    curr_child = next_s
                
                new_widget = self._create_widget_for_block(block)
                self.insert_child_after(new_widget, prev_child)
                prev_child = new_widget
                
        while trim and curr_child:
            next_s = curr_child.get_next_sibling()
            self.remove(curr_child)
            curr_child = next_s
        return prev_child

    def _create_widget_for_block(self, block: Dict[str, Any]) -> Gtk.Widget:
        """Creates an appropriate widget for a given block type."""
        if block['type'] == 'text':
             label = MathLabel()
             label.set_wrap(True)
             label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
             label.set_xalign(0)
             label.set_selectable(True)
             label.set_width_chars(self.width_chars)
             self._update_text_block(label, block['content'])
             return label
        elif block['type'] == 'table':
             return TableBlock(block['data'], block['content'])
        elif block['type'] == 'math':
             return MathBlock(block['content'])
        elif block['type'] == 'diagram':
             code = self._create_code_widget(block['lang'], block['content'])
             diagram = DiagramBlock(code, code._toolbar, lambda source: self._update_code_block(code, block['lang'], source))
             self._set_diagram(diagram, block)
             return diagram
        else: # code
             return self._create_code_widget(block['lang'], block['content'])

    def _set_diagram(self, diagram: DiagramBlock, block: Dict[str, Any]) -> None:
        if 'named' in block:
            diagram.set_named(block['named'], block['content'], self._names or {}, self._opened, self._of_project)
        else:
            diagram.set(block['content'], block['closed'])

    def _create_code_widget(self, lang: str, code: str) -> Gtk.Box:
        """Creates a styled code view widget, using GtkSource if available."""
        wrapper = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        wrapper.add_css_class("code-block")
        wrapper.add_css_class("margin-v-6")
        
        if GtkSource:
            buffer = GtkSource.Buffer()
            lm = GtkSource.LanguageManager.get_default()
            language = lm.get_language(lang)
            if language:
                buffer.set_language(language)
            
            sm = GtkSource.StyleSchemeManager.get_default()
            scheme_name = "oblivion"
            if Adw:
                style_manager = Adw.StyleManager.get_default()
                if not style_manager.get_dark():
                    scheme_name = "classic"
                    
            scheme = sm.get_scheme(scheme_name) 
            if scheme:
                buffer.set_style_scheme(scheme)
                
            view = GtkSource.View.new_with_buffer(buffer)
            view.set_show_line_numbers(False)
        else:
            view = Gtk.TextView()
            view.set_monospace(True)
            
        view.set_editable(False)
        view.set_direction(Gtk.TextDirection.LTR)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if self.wrap_code else Gtk.WrapMode.NONE)
        view.set_hexpand(True)
        view.set_top_margin(12)
        view.set_bottom_margin(12)
        view.set_left_margin(12)
        view.set_right_margin(12)
        view.add_css_class("code-view")
        
        view.get_buffer().set_text(code)

        scrolled = Gtk.ScrolledWindow(hexpand=True)
        scrolled.set_child(view)
        scrolled.set_propagate_natural_height(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER if self.wrap_code else Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        
        wrapper.append(scrolled)
        wrapper._code_scrolled = scrolled
        wrapper._raw_code = code
        wrapper._lang = lang
        toolbar = Adw.WrapBox(child_spacing=6, line_spacing=6, halign=Gtk.Align.END)
        copy_button = Gtk.Button(label=_('Copy Code'))
        from .widgets.feedback import copy_text
        copy_button.connect('clicked', lambda button: copy_text(button, wrapper._raw_code))
        toolbar.append(copy_button)
        wrapper.append(toolbar)
        wrapper._toolbar = toolbar
        wrapper._preview = None
        if lang.lower() in ('markdown', 'md'):
            preview = MarkdownView(code, visible=False)
            wrapper._preview = preview
            toggle = Gtk.ToggleButton(label=_('Preview Markdown'))
            def toggled(button):
                preview.set_visible(button.get_active())
                scrolled.set_visible(not button.get_active())
            toggle.connect('toggled', toggled)
            toolbar.append(toggle)
            wrapper.append(preview)
        return wrapper

    def _update_text_block(self, label: Gtk.Label, text: str) -> None:
        """Updates a text block widget with rendered markdown content."""
        if getattr(label, '_raw_md', None) == text:
            return
            
        label._raw_md = text
        label._others = False
        
        if not text.strip():
            label.set_markup("")
            return
        
        try:
            text, spans = math_render.protect(text)
            text = re.sub(r'~~(.*?)~~', r'<s>\1</s>', text)
            if markdown:
                html_text = markdown.markdown(text, extensions=MARKDOWN_EXTENSIONS)
            else:
                html_text = html.escape(text)
            parser = PangoMarkupParser(links=getattr(self, '_links', None))  # none where it is used without a view
            parser.feed(html_text)
            label._others = parser.others
            markup = math_render.restore(parser.get_markup(), spans)
        except Exception:
            markup = html.escape(label._raw_md)
            
        label.set_markup(self._linked(markup))

    def _update_code_block(self, wrapper: Gtk.Box, lang: str, code: str) -> None:
        """Updates an existing code block widget with new content."""
        wrapper._raw_code = code
        if wrapper._preview is not None:
            wrapper._preview.update(code)
        scrolled = wrapper._code_scrolled
        if isinstance(scrolled, Gtk.ScrolledWindow):
            view = scrolled.get_child()
            if isinstance(view, Gtk.TextView):
                buffer = view.get_buffer()
                start, end = buffer.get_bounds()
                current = buffer.get_text(start, end, True)
                if current != code:
                    buffer.set_text(code)
