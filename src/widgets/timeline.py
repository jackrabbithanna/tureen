"""The timeline: a session's runs as one list, the newest part first, filled backwards, keeping its place.

A `Gtk.ListView` over a `Gio.ListStore` of `Row`s, fed by the reader's changes (`engine/reader.py`). The shared
view of chat, model-to-model conversation and, later, agent runs; the tab that owns it talks to the engine.

A row is one thing drawn in a stretch: a message, a reasoning block, a tool call, an interrupt, an activity;
a step or a subagent is a header row with its items as the rows after it, one level in; a `user` message that is
the run's own words and not the person's (one telling an agent that its sub-agent ended, a sub-agent's task and what
its parent sent it, WP-262) is a small note of its own kind (`RUN_WORDS`), never the person's bubble; an agent's plan
(an activity of the type `plan`, WP-265) is one row of its own kind (`PLAN`) at the head of its agent's work, after its
first message (`_place_plans`), drawn again in place as the plan changes, and a plan cleared has none until one is
written after it; a stretch that was
stopped, failed or cut off ends with a row saying so, and a run the reader could not read with one more; and a run of
which the owner says what files it changed (`set_changes`, WP-377) ends with a row of that (`CHANGES`).
A long reply is one row, but a step or a subagent is never one giant row of everything in it.

`Added` inserts a subtree's rows with one splice; `Changed` replaces a row's fields and emits the row's
`changed`, which its widget draws at the next frame, once however many pieces came; nothing is rebuilt.

For the owner (WP-33, WP-35):

- `Timeline(renderers=None, labels=None, row_widgets=None, hide=None)`. `renderers` maps a tool's name to a
  function of the call's fields giving the widget shown as its result; `renderers` may be changed later. Empty by
  default: results are shown as text.
- `row_widgets` maps a row kind to the `RowWidget` subclass that draws it in place of the timeline's own (a
  type's look for its replies, or its own card for a question); each class is pooled apart.
- `hide`: a function of a row saying whether it is left out of the view (a run the type does not show, a row
  another row draws). The rows stay in the model, in their places; the view shows the others. Asked as a row is
  put in; `refilter()` asks again for every row, when what it reads has changed.
- `open(engine, session_id)`: the newest `PAGE` runs, then older ones in pieces of `PIECE` on a worker thread
  until the session is complete, each put in at the top at a frame without the view moving. A run of any
  page that has not ended is followed. `engine` needs `read_session` (and `get_run`, to place a run asked for),
  and `subscribe_events` to follow.
- `follow(task_id)`: a run followed live at its own place. One in a page loaded, or still to come, is followed
  once its page is in, from what the loader's thread read of it; a new run is added at the end.
- `close()`: stops the loader and every follower at once; no subscription or source is left, and the loader's
  thread ends by itself after the read or the run it is in. Taking the timeline out of its window for good
  (its window destroyed, or removed and not put back by the next idle) does the same.
- The person's moves win: a wheel, a key, a press in the view (the scrollbar, a pan) or any move up from where
  going to the end left the view stops going there, and away from the end stops following.
- A run that ended without finishing (stopped, failed, cut off, or not readable) tells its rows (`ended`), and
  what was left open in it draws as stopped. A long tool result shows its start, the rest when opened.
- `apply(changes)`: the reader's changes, for an owner that feeds a `SessionReader` itself.
- `labels`: a function of a row giving what its type says of it, or None: `heading` in place of a reply's name,
  a step's or an interrupt card's title; `footer` under a reply (its figures, how it ended); `more`, a
  `(title, text)` shown collapsed under a reply. Called as the row is drawn, on the main loop, from the row's
  fields and what the owner holds; it reads no store. None by default; may be changed later, and `relabel()`
  draws the rows on screen again when what it reads has changed. `refused`, the requests refused as too long that the
  row says (`too_long.Refusal`, a list), each drawn as `RefusedNotice`, whose button is the window's action
  `SET_CONTEXT_SIZE`; a reply's row with no such label says its own.
- Signals: `answer(task_id, interrupt_id, payload)` from an interrupt's buttons; `stop(task_id)`; `loaded()`
  once every page is in; `run-changed(task_id)` once for each run a batch of changes did more to than add text
  (a run, stretch, step or interrupt added or changed, a message, reasoning or tool call added, a message opened
  or ended, a tool call's state changed), for an owner's controls; and for a run whose following was cut off
  (its connection lost), which `followed(task_id)` no longer says is followed live; `plan-changed(task_id)` once
  for each run an agent's plan of was written or changed in a batch, for an owner that shows the plan elsewhere.
  The timeline never calls the engine except to read and follow. `open-changes(task_id)`, from a run's line of the files
  it changed. `open-stored(handle, artifact_id)`, from a line of what was put into a call (`PutIn`).
  `open-server(server_id)`, from the step of an outside server's start that failed.
- `set_changes(task_id, words)`: the line of the files a run changed, its last row; '' takes it away. Kept for a run not
  in yet, until its page is.
- The rows of an approval's card, large and small, are `approval_card.py`'s, given as `row_widgets`.
- `following`, `complete`, `rows()` (those shown), `row_widget(row_id)`, `go_to_end()`, `show_row(row_id)` (a
  search hit), and `stats` (timings and counts).
"""
from gettext import gettext as _
import json
import logging
import threading
import time
import weakref
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango

from ..artifact_ids import URL_PREFIX, parse_artifact_url
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.errors import EngineError
from ..engine.reader import Added, Changed, Follower, SessionReader
from ..markdown_view import MarkdownView
from ..notifications import UNSAFE_CODES, plain
from .. import citations, run_words, too_long
from .compact_undo import UndoButton
from .feedback import copy_text
from .json_view import code_view

log = logging.getLogger(__name__)

# What `visible` shows each character of `UNSAFE_CODES` as, and the line and paragraph separators too: its code point,
# so that what is shown can be told from what is there.
_SHOWN = {code: f'⟨U+{code:04X}⟩' for code in (*UNSAFE_CODES, 0x2028, 0x2029)}


def visible(text: Any) -> str:
    """Text from a run that a card or a step shows as what will run or what changed (a command, a path, a diff, a
    git message, an output): every control character but the newline and the tab, every bidirectional override or
    isolate and every direction mark shown visibly, as its code point (`⟨U+202E⟩`), never dropped. A tab stays a tab;
    a carriage return before a newline is taken out with it."""
    return str(text if text is not None else '').replace('\r\n', '\n').translate(_SHOWN)


# What `visible_line` shows besides: the newline, the carriage return and the tab, as their code points.
_SHOWN_LINE = {**_SHOWN, **{code: f'⟨U+{code:04X}⟩' for code in (0x09, 0x0A, 0x0D)}}


def visible_line(text: Any) -> str:
    """`visible` for what is one line (a path, a name, a command's words) shown in a heading, a row or a sentence: the
    newline, the carriage return and the tab shown as their code points too, so that one value cannot look like two."""
    return str(text if text is not None else '').translate(_SHOWN_LINE)

PAGE = 30          # runs in the first page: what the view opens with
PIECE = 500        # runs in each later piece
END_FRAMES = 30    # frames that going to the end may take before it gives up
SLACK = 20         # pixels from the end that still count as at the end
INDENT = 24        # pixels for each level of a step or a subagent
# The narrowest a wrapping label says it can be, in characters. Without it GTK lays each label out at every
# possible break to find its smallest width, which was most of the cost of measuring a row (D16).
WIDTH_CHARS = 20
# A tool result or a note longer than this shows its start, and the whole only when opened.
RESULT_CHARS = 2000
RESULT_LINES = 30
# A call's arguments as its card shows them while it asks: each value cut at so many characters, the whole at so
# many lines and characters; the whole text behind an arrow.
ARGUMENT_CHARS = 200
ARGUMENTS_LINES = 8
ARGUMENTS_CHARS = 800

# Row kinds.
USER, ASSISTANT, REASONING, TOOL, STEP, SUBAGENT = 'user', 'assistant', 'reasoning', 'tool', 'step', 'subagent'
INTERRUPT, NOTE, ENDING, FAULT = 'interrupt', 'note', 'ending', 'fault'
RUN_WORDS = 'run-words'
PLAN = 'plan'
CHANGES = 'changes'
_ROW_OF = {rd.REASONING: REASONING, rd.TOOL_CALL: TOOL, rd.STEP: STEP, rd.SUBAGENT: SUBAGENT,
           rd.INTERRUPT: INTERRUPT, rd.ACTIVITY: NOTE, rd.CUSTOM: NOTE}
_GROUPS = (rd.STEP, rd.SUBAGENT)
# The activities the Plan panel shows something of: a version of the plan document, and of a diagram it may show by its name, the session's or its project's.
_PLAN_SHOWS = (run_words.PLAN_DOCUMENT, run_words.NAMED_DIAGRAM, run_words.PROJECT_DIAGRAM)
# What a run is changed by, beyond its text: what `run-changed` is emitted for. Of a message, a reasoning block
# and a tool call, their coming, and a message's opening or ending, a call's state.
_MARKED = frozenset((rd.RUN, rd.STRETCH, rd.STEP, rd.INTERRUPT, rd.SUBAGENT))
_ARRIVING = frozenset((rd.MESSAGE, rd.REASONING, rd.TOOL_CALL))
# Keys that move the view up, and keys that move it down.
_UP_KEYS = frozenset((Gdk.KEY_Page_Up, Gdk.KEY_KP_Page_Up, Gdk.KEY_Up, Gdk.KEY_KP_Up, Gdk.KEY_Home, Gdk.KEY_KP_Home))
_DOWN_KEYS = frozenset((Gdk.KEY_Page_Down, Gdk.KEY_KP_Page_Down, Gdk.KEY_Down, Gdk.KEY_KP_Down, Gdk.KEY_End,
                        Gdk.KEY_KP_End))


class Row(GObject.Object):
    """One row: its id, kind, run, depth and fields; `changed` when the fields are replaced.

    `ui` keeps what the person did to the row (an expander opened), so a recycled widget shows it again."""
    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, row_id: str, kind: str, task_id: Optional[str], fields: dict, depth: int = 0):
        super().__init__()
        self.id, self.kind, self.task_id, self.fields, self.depth = row_id, kind, task_id, fields, depth
        self.ui: dict = {}

    def update(self, fields: dict):
        self.fields.update(fields)
        self.emit('changed')


class _Node:
    """The timeline's copy of one reader item, enough to place rows: its own row, a row after it that another item
    puts there (an agent's plan, under its first message), its children, a closing row, and a run's line of the files it
    changed."""
    __slots__ = ('id', 'kind', 'parent', 'children', 'fields', 'row', 'after', 'tail', 'foot', 'task_id', 'depth')

    def __init__(self, item_id: Optional[str], kind: Optional[str], parent: Optional['_Node'], fields: dict,
                 task_id: Optional[str] = None, depth: int = 0) -> None:
        self.id, self.kind, self.parent, self.fields = item_id, kind, parent, fields
        self.children: list = []
        self.row: Optional[Row] = None
        self.after: Optional[Row] = None
        self.tail: Optional[Row] = None
        self.foot: Optional[Row] = None
        self.task_id, self.depth = task_id, depth


def _first(node) -> Optional[Row]:
    if node.row is not None:
        return node.row
    if node.after is not None:
        return node.after
    for child in node.children:
        found = _first(child)
        if found is not None:
            return found
    return node.tail or node.foot


def _rows_of(node, out=None) -> list:
    out = [] if out is None else out
    if node.row is not None:
        out.append(node.row)
    if node.after is not None:
        out.append(node.after)
    for child in node.children:
        _rows_of(child, out)
    if node.tail is not None:
        out.append(node.tail)
    if node.foot is not None:
        out.append(node.foot)
    return out


def _ending_fields(stretch, run) -> Optional[dict]:
    """What the row closing a stretch shows, or None when the stretch needs none."""
    fields = stretch.fields
    if fields.get('truncated'):
        reason = 'truncated'
    elif fields.get('state') == rd.CANCELLED:
        reason = 'cancelled'
    elif fields.get('state') == rd.FAILED:
        reason = 'failed'
    elif fields.get('state') == rd.REJECTED:
        reason = 'rejected'  # refused before it started: the refusal is its error
    else:
        return None
    return {'reason': reason, 'error': fields.get('error'), 'code': fields.get('code'),
            'taskState': run.fields.get('taskState') if run is not None else None}


def _refused(run_fields: dict) -> dict:
    """The row closing a run refused before it began: it has no stretch, so the run carries the ending."""
    return {'reason': 'rejected', 'error': run_fields.get('error'), 'code': None,
            'taskState': run_fields.get('taskState')}


def _label(**kwargs) -> Gtk.Label:
    """A wrapping, selectable label that does not make GTK find its smallest width the slow way."""
    label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                      width_chars=WIDTH_CHARS, **kwargs)
    return label


def _caption(text='', *classes) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=WIDTH_CHARS)
    for name in classes:
        label.add_css_class(name)
    return label


def _link(item: dict) -> Gtk.Widget:
    """A source as a link that opens in the browser: its title (its address where it has none), the address in its
    tooltip; an address that is not http or https is shown as text alone."""
    url, title = item['url'], item.get('title') or item['url']
    if not url.lower().startswith(('https://', 'http://')):
        return _label(label=plain(title), css_classes=['caption'])
    button = Gtk.LinkButton(uri=url, label=plain(title), halign=Gtk.Align.START, tooltip_text=url)
    child = button.get_child()
    if isinstance(child, Gtk.Label):
        child.set_wrap(True)
        child.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        child.set_xalign(0)
    return button


def links(heading: str, items: list) -> Optional[Gtk.Widget]:
    """A heading over each of `items` (`[{'url', 'title'}]`) as a link (`_link`); None for none."""
    if not items:
        return None
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.append(_label(label=heading, css_classes=['caption-heading']))
    for item in items:
        box.append(_link(item))
    return box


def _found(value: Any) -> list:
    return [item for item in value if isinstance(item, dict) and isinstance(item.get('url'), str) and item['url']] \
        if isinstance(value, list) else []


class WebFound(Gtk.Box):
    """What a reply's host found as it searched the web (WP-254), from the reply's end: the sources its text cites,
    then the host's search suggestions (Google's), each as a link that opens in the browser, under a label of its
    own. Kept with the reply, so shown again when the chat or the session is opened."""

    def __init__(self, ours: dict) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.key = (json.dumps(ours.get('webSources'), sort_keys=True),
                    json.dumps(ours.get('searchSuggestions'), sort_keys=True))
        for widget in (links(_('Web sources'), _found(ours.get('webSources'))),
                       links(_('Search suggestions from Google'), _found(ours.get('searchSuggestions')))):
            if widget is not None:
                self.append(widget)


def _ours(fields: dict) -> dict:
    """Tureen's own metadata on a record's fields; empty where there is none."""
    found = (fields.get('metadata') or {}).get(ev.TUREEN)
    return found if isinstance(found, dict) else {}


def web_found(ours: dict) -> Optional[WebFound]:
    """The links of what a reply's host found as it searched (`WebFound`), or None where it found nothing."""
    if not _found(ours.get('webSources')) and not _found(ours.get('searchSuggestions')):
        return None
    return WebFound(ours)


# The window's action that opens Manage Models at a model's context size: (the host's id, the model, the size to put in
# its entry, 0 for none), as `window.show_context_size` takes them.
SET_CONTEXT_SIZE, SET_CONTEXT_SIZE_TYPE = 'win.context_size', '(ssx)'
# The window's action that opens Preferences at an outside MCP server's page, by its id (`window.show_server`).
SERVER_SETTINGS = 'win.server_settings'
# The same at its tools, each with its When to Ask (WP-461).
SERVER_TOOLS = 'win.server_tools'


class RefusedNotice(Gtk.Box):
    """A request its host refused as too long for the model's context (WP-324): what happened; the host's own words, cut
    and as plain text, where nothing beside it shows them (`words`); the size of context Tureen went by and where it
    came from; and a button that opens the model's own setting for it, with the size the host named typed in where it
    named one. No such button where the host or the model that was asked is not known. A chat adds Compact and Try Again
    beside it (`offer_compact`, WP-338)."""

    def __init__(self, refused: too_long.Refusal, words: bool = False) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, accessible_role=Gtk.AccessibleRole.GROUP)
        happened = too_long.happened_words()
        self.update_property([Gtk.AccessibleProperty.LABEL], [happened])
        self.append(_label(label=happened, css_classes=['caption-heading']))
        if words and refused.words:
            self.append(_label(label=plain(too_long.cut_words(refused.words))))
        self.append(_label(label=too_long.size_words(refused), css_classes=['dim-label']))
        self.button: Optional[Gtk.Button] = None
        self.compact: Optional[Gtk.Button] = None
        self.actions = Adw.WrapBox(child_spacing=6, line_spacing=6, visible=False)
        self.append(self.actions)
        if refused.host_id is not None and refused.model is not None:
            self.button = Gtk.Button(label=_('Set Context Size…'), halign=Gtk.Align.START,
                                     action_name=SET_CONTEXT_SIZE, action_target=GLib.Variant(
                                         SET_CONTEXT_SIZE_TYPE, (refused.host_id, refused.model, refused.offered or 0)))
            self.actions.append(self.button)
            self.actions.set_visible(True)

    def offer_compact(self, may: Optional[bool], pressed: Callable[[], None]) -> None:
        """Compact and Try Again, which calls `pressed` and may be pressed now or not (`may`); None takes it away."""
        if self.compact is None:
            if may is None:
                return
            self.compact = Gtk.Button(label=_('Compact and Try Again'), halign=Gtk.Align.START)
            self.compact.connect('clicked', lambda _button: pressed())
            self.actions.append(self.compact)
        self.compact.set_visible(may is not None)
        self.compact.set_sensitive(bool(may))
        self.actions.set_visible(self.button is not None or may is not None)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + '…'


def arguments_text(arguments: Any) -> tuple:
    """A call's arguments (the JSON text it was written with) as a card shows them: (short, whole, cut). `short` is
    a `key: value` line for each argument, each value cut, the whole cut at some lines and characters with "…";
    `whole` is all of it, pretty JSON, or the text as written when it is not JSON; `cut` says whether `short`
    leaves any of it out. Both cleaned (`plain`)."""
    text = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    try:
        value = json.loads(text) if text.strip() else {}
    except ValueError:
        whole = plain(text)
        return _cut(whole, ARGUMENTS_CHARS), whole, len(whole) > ARGUMENTS_CHARS
    whole = plain(json.dumps(value, ensure_ascii=False, indent=2))
    items = [(f'{key}: ', item) for key, item in value.items()] if isinstance(value, dict) else [('', value)]
    lines = [name + (item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)) for name, item in items]
    kept = [_cut(line, len(name) + ARGUMENT_CHARS) for line, (name, _item) in zip(lines, items)][:ARGUMENTS_LINES]
    joined = '\n'.join(kept) + ('\n…' if len(lines) > ARGUMENTS_LINES else '')
    short = plain(_cut(joined, ARGUMENTS_CHARS))
    return short, whole, short != plain('\n'.join(lines))


def _tighten(view: Gtk.Widget):
    """Give each text label a markdown view made the same smallest width as the timeline's own."""
    child = view.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label) and child.get_width_chars() != WIDTH_CHARS:
            child.set_width_chars(WIDTH_CHARS)
        child = child.get_next_sibling()


def _clear(box: Gtk.Box):
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


def _artifact_chip(artifact_id: str, kind: Optional[str] = None) -> Gtk.Widget:
    """A placeholder naming an artifact; the types show the real thing."""
    chip = Gtk.Box(spacing=6, css_classes=['timeline-chip'], tooltip_text=artifact_id)
    chip.append(Gtk.Image(icon_name='mail-attachment-symbolic'))
    chip.append(Gtk.Label(label=_('Attachment {0}').format(kind or artifact_id[:8])))
    chip.update_property([Gtk.AccessibleProperty.LABEL], [_('Attachment {0}').format(artifact_id)])
    return chip


def _shortened(text: str) -> str:
    """The start of a text: at most `RESULT_LINES` lines of at most `RESULT_CHARS` characters in all."""
    short = text[:RESULT_CHARS]
    lines = short.split('\n', RESULT_LINES)
    return '\n'.join(lines[:RESULT_LINES]) if len(lines) > RESULT_LINES else short


class LongText(Gtk.Box):
    """A long text's start, with the whole behind "Show more", made the first time it is opened."""

    def __init__(self, text: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.text = text
        self.preview = _label(label=_shortened(text) + '…')
        self.expander = Gtk.Expander(label=_('Show more'))
        self.expander.connect('notify::expanded', self._toggled)
        self.view: Optional[Gtk.TextView] = None
        self.append(self.preview)
        self.append(self.expander)

    def _toggled(self, expander: Gtk.Expander, _spec: Any) -> None:
        opened = expander.get_expanded()
        expander.set_label(_('Show less') if opened else _('Show more'))
        self.preview.set_visible(not opened)
        if opened and self.view is None:
            self.view = code_view(language=None)
            self.view.get_buffer().set_text(self.text)
            expander.set_child(Gtk.ScrolledWindow(child=self.view, max_content_height=400,
                                                  propagate_natural_height=True,
                                                  hscrollbar_policy=Gtk.PolicyType.NEVER))


def _text(text: str) -> Gtk.Widget:
    """A label, or for a long text its start and the whole behind an expander."""
    return LongText(text) if _shortened(text) != text else _label(label=text)


def _bounded_json(value: Any, limit: int) -> str:
    """At most `limit` characters of a value as JSON, without writing out all of a big value first."""
    if isinstance(value, str):
        value = value[:limit]
    out, size = [], 0
    for chunk in json.JSONEncoder(ensure_ascii=False, indent=1).iterencode(value):
        out.append(chunk)
        size += len(chunk)
        if size >= limit:
            break
    return ''.join(out)[:limit]


def _parts(content: Any) -> List[Gtk.Widget]:
    """Text and artifact parts as widgets: the text as labels, each artifact as a chip."""
    if isinstance(content, str):
        return [_text(content)] if content else []
    widgets: List[Gtk.Widget] = []
    for part in content or []:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'text':
            widgets.append(_text(part.get('text', '')))
            continue
        value = (part.get('source') or {}).get('value') or ''
        found = value[len(URL_PREFIX):] if value.startswith(URL_PREFIX) else value
        widgets.append(_artifact_chip(found, part.get('type')))
    return widgets


def default_result(fields: dict) -> Gtk.Widget:
    """A tool's result as text and artifact chips: what a call shows with no renderer for its tool."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    for widget in _parts(fields.get('result')):
        box.append(widget)
    return box


class RowWidget(Gtk.Box):
    """What draws one kind of row. Bound to a row, it draws it at most once a frame, at the next frame after
    the row changed (at once when it is not shown); unbound, it holds no handler of the row's."""
    KIND = ''

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._timeline = weakref.ref(timeline)
        self.row: Optional[Row] = None
        self.note: Optional[Gtk.Label] = None  # a footnote under the row (`footnote`), made when first needed
        self.refused: Optional[Gtk.Box] = None  # the notices of requests refused as too long (`show_refused`)
        self._refused: list = []
        self.updates = 0  # every draw: on bind, on map and at a frame
        self.ticks = 0    # the draws at a frame, for the row's changes
        self._handler = 0
        self._tick = 0
        self._dirty = False
        self.connect('map', self._mapped)
        timeline.stats['built'][self.KIND] = timeline.stats['built'].get(self.KIND, 0) + 1

    @property
    def timeline(self) -> Optional['Timeline']:
        return self._timeline()

    def bind(self, row: Row):
        self.row = row
        self._handler = row.connect('changed', self._changed)
        self.set_margin_start(INDENT * row.depth)
        if row.depth:
            self.add_css_class('timeline-nested')
        else:
            self.remove_css_class('timeline-nested')
        self.refresh()

    def unbind(self):
        if self.row is not None and self._handler:
            self.row.disconnect(self._handler)
        if self._tick:
            self.remove_tick_callback(self._tick)
        self.row, self._handler, self._tick, self._dirty = None, 0, 0, False

    def _changed(self, _row):
        if self._tick:
            return
        if self.get_mapped():
            self._tick = self.add_tick_callback(self._on_tick)
        else:
            self._dirty = True

    def _on_tick(self, _widget, _clock):
        self._tick = 0
        if self.row is not None:
            self.ticks += 1
            self.refresh()
        return GLib.SOURCE_REMOVE

    def _mapped(self, _widget):
        if self._dirty and self.row is not None:
            self._dirty = False
            self.refresh()

    def footnote(self, text: Optional[str]) -> None:
        """A line under everything the row shows (an owner's note on what ended the turn), or none."""
        if self.note is None:
            if not text:
                return
            self.note = _label(css_classes=['dim-label'])
            self.append(self.note)
        last = self.get_last_child()
        if last is not self.note:
            self.reorder_child_after(self.note, last)
        self.note.set_text(plain(text))
        self.note.set_visible(bool(text))

    def show_refused(self, found: Optional[list], words: bool = False) -> None:
        """The notices (`RefusedNotice`) of the requests refused as too long that the row says (`too_long.Refusal`), under
        everything it shows, or none; `words` where the row does not show the host's own."""
        found = found or []
        if self.refused is None:
            if not found:
                return
            self.refused = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.append(self.refused)
        last = self.get_last_child()
        if last is not self.refused:
            self.reorder_child_after(self.refused, last)
        if found != self._refused:
            self._refused = found
            _clear(self.refused)
            for refused in found:
                self.refused.append(RefusedNotice(refused, words))
        self.refused.set_visible(bool(found))

    def open_stored(self, name: str, artifact_id: str) -> None:
        """Ask the owner to show a stored text (`open-stored`)."""
        timeline = self.timeline
        if timeline is not None:
            timeline.emit('open-stored', name, artifact_id)

    def said(self) -> dict:
        """What the owner's `labels` say of the row; empty without them."""
        timeline = self.timeline
        labels = timeline.labels if timeline is not None else None
        return (labels(self.row) or {}) if labels is not None and self.row is not None else {}

    def refresh(self):
        self.updates += 1
        timeline = self.timeline
        if timeline is not None:
            timeline.stats['updates'] += 1
        self.draw(self.row.fields)

    def draw(self, fields: dict):
        raise NotImplementedError


class UserRow(RowWidget):
    KIND = USER

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.set_halign(Gtk.Align.END)
        self.bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['user-bubble'])
        self.attachments = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                       max_children_per_line=4, visible=False)
        self.label = _label()
        self.bubble.append(self.attachments)
        self.bubble.append(self.label)
        self.append(self.bubble)
        self._shown = None

    def draw(self, fields):
        self.label.set_text(fields.get('text') or '')
        self.label.set_visible(bool(fields.get('text')))
        artifacts = tuple(fields.get('artifacts') or ())
        if artifacts != self._shown:
            self._shown = artifacts
            self.attachments.remove_all()
            kinds = {}
            for part in fields.get('parts') or []:
                value = (part.get('source') or {}).get('value', '') if isinstance(part, dict) else ''
                kinds[value[len(URL_PREFIX):]] = part.get('type')
            for found in artifacts:
                self.attachments.append(_artifact_chip(found, kinds.get(found)))
            self.attachments.set_visible(bool(artifacts))


class AssistantRow(RowWidget):
    """A reply, rendered as the chat view renders replies: `MarkdownView`, which while the message is open
    renders again only the segment still being written."""
    KIND = ASSISTANT

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['bot-bubble'],
                              hexpand=True)
        self.header = _caption('', 'caption-heading')
        self.view = MarkdownView()
        self.footer = _label(css_classes=['dim-label', 'caption'], visible=False)
        self.more_text = _label()
        self.more = Gtk.Expander(child=self.more_text, visible=False)
        self.more.connect('notify::expanded', self._toggled)
        self.copy = Gtk.Button(label=_('Copy Answer'), halign=Gtk.Align.END)
        self.copy.connect('clicked', lambda button: copy_text(button, self.row.fields.get('text', '') if self.row else ''))
        # What the host found as it searched the web, kept with the reply (`WebFound`).
        self.found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        for widget in (self.header, self.view, self.footer, self.found, self.more, self.copy):
            self.bubble.append(widget)
        self.append(self.bubble)
        self._text: Optional[tuple] = None

    def draw(self, fields):
        said = self.said()
        name = said.get('heading') or fields.get('name')
        self.header.set_text(name or '')
        self.header.set_visible(bool(name))
        footer = said.get('footer') or ''
        self.footer.set_text(footer)
        self.footer.set_visible(bool(footer))
        title, text = said.get('more') or ('', '')
        self.more.set_label(title)
        self.more_text.set_text(text)
        self.more.set_expanded(bool(self.row.ui.get('more')))
        self.more.set_visible(bool(text))
        found = web_found(_ours(fields))
        current = self.found.get_first_child()
        if (found.key if found else None) != (current.key if isinstance(current, WebFound) else None):
            if current is not None:
                self.found.remove(current)
            if found is not None:
                self.found.append(found)
        self.found.set_visible(found is not None)
        streaming = bool(fields.get('open')) and not fields.get('ended')
        cited = None if streaming else _ours(fields).get(citations.CITATIONS)
        shown = (self.row.id, fields.get('text') or '', streaming, cited)
        if shown != self._text:
            self._text = shown
            # What it cites is marked once it is complete; Copy Answer copies the text without the marks.
            self.view.update(shown[1], streaming=streaming, marks=citations.marks(shown[1], cited))
            _tighten(self.view)
        self.copy.set_visible(not shown[2] and bool(shown[1]))
        own = too_long.refusal(_ours(fields)) if 'refused' not in said else None
        self.show_refused([own] if own is not None else said.get('refused'), words=True)

    def _toggled(self, expander, _spec):
        if self.row is not None:
            self.row.ui['more'] = expander.get_expanded()


class ReasoningRow(RowWidget):
    """A model's thinking, collapsed unless the person opened it."""
    KIND = REASONING

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.label = _label(css_classes=['thinking-text'])
        self.expander = Gtk.Expander(child=self.label)
        self.expander.connect('notify::expanded', self._toggled)
        self.append(self.expander)

    def _toggled(self, expander, _spec):
        if self.row is not None:
            self.row.ui['expanded'] = expander.get_expanded()

    def draw(self, fields):
        self.expander.set_label(_('Thinking...') if fields.get('open') and not fields.get('ended') else _('Thinking'))
        self.expander.set_expanded(self.row.ui.get('expanded', False))
        self.label.set_text(fields.get('text') or '')


def _ended_word(reason: Optional[str]) -> str:
    """What something left open says once its run ended without finishing it: stopped, or interrupted."""
    return _('Stopped') if reason == 'cancelled' else _('Interrupted')


def _call_state(state: Optional[str], ended: Optional[str] = None) -> str:
    if ended and state in (rd.CALL_OPEN, rd.CALL_ENDED):
        return _ended_word(ended)
    if ended and state in (rd.CALL_PENDING, rd.CALL_APPROVAL):
        return _('Skipped')
    return {rd.CALL_OPEN: _('Running'), rd.CALL_ENDED: _('Running'),
            rd.CALL_PENDING: _('Awaiting manual tool results'), rd.CALL_APPROVAL: _('Waiting for approval'),
            rd.CALL_ANSWERED: _('Done')}.get(state or '', state or '')


# A tool's progress (`tools.executor.PROGRESS`), which a command's carries its latest output in (`output`).
PROGRESS = 'progress'
# The most an output's view is tall before it scrolls.
OUTPUT_HEIGHT = 240


def progress_output(fields: dict) -> Optional[str]:
    """The latest output a command's progress (an activity) carries, or None for any other row's fields."""
    content = fields.get('content')
    if fields.get('activityType') != PROGRESS or not isinstance(content, dict):
        return None
    output = content.get('output')
    return output if isinstance(output, str) else None


def reply_so_far(fields: dict) -> Optional[dict]:
    """What a progress (an activity) says of the reply a call is reading from a model (WP-371): `thinking`, with the
    `seconds` since the call began while the model has only reasoned, and `output`, the end of its text so far. None for
    any other row's fields, a command's output among them. It is drawn in its call's card (`OutputRow.show_reply`)."""
    content = fields.get('content')
    if fields.get('activityType') != PROGRESS or not isinstance(content, dict):
        return None
    return content if isinstance(content.get('thinking'), bool) else None


class OutputRow(RowWidget):
    """A row that may show an output as it comes: a command's, in a row of its own (`NoteRow`), or the reply a call is
    reading from a model, in the call's card (`show_reply`). Each takes the place of the one before, as plain text in a
    fixed-width font; the view follows the end unless the person scrolled it up."""

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.output: Optional[Gtk.TextView] = None  # the output's view, made when one is first drawn
        self.output_window: Optional[Gtk.ScrolledWindow] = None
        self._output_text: Optional[str] = None
        self._moving = False
        self._settling = False  # new output is being laid out: the view's own moves are not the person's
        self._settle = 0
        self.reply: Optional[Gtk.Box] = None  # the reply so far, made when one is first drawn
        self.reply_title: Optional[Gtk.Label] = None

    def show_reply(self, fields: dict, card: Gtk.Box, after: Gtk.Widget) -> None:
        """The reply the call is reading, in its card after the widget `after`: that the model is thinking, and for how
        long, until it has written something, then the end of what it wrote. The call's result takes its place; a call
        that was stopped keeps what was last shown of the text."""
        answered = fields.get('state') == rd.CALL_ANSWERED
        # A stopped call has a result, which says only that it was stopped.
        found = fields.get('reply') if not answered or fields.get('ending') == ev.ENDED_CANCELLED else None
        output = found.get('output') if found else None
        thinking = bool(found and found['thinking'] and not answered and not fields.get('ended'))
        if self.reply is None:
            if output is None and not thinking:
                return
            self.reply = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.reply_title = _caption('', 'caption-heading')
            self.reply.append(self.reply_title)
            card.insert_child_after(self.reply, after)
        assert self.reply_title is not None
        self.reply.set_visible(output is not None or thinking)
        if thinking and found:
            self.reply_title.set_text(' · '.join((_('Thinking...'), f"{found.get('seconds') or 0}s")))
        else:
            self.reply_title.set_text(_('Output so far'))
        self._show_output(output, self.reply)

    def _make_output(self, box: Gtk.Box) -> Gtk.TextView:
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        view.set_direction(Gtk.TextDirection.LTR)
        view.update_property([Gtk.AccessibleProperty.LABEL], [_('Output')])
        self.output = view
        self.output_window = Gtk.ScrolledWindow(child=view, max_content_height=OUTPUT_HEIGHT,
                                                propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                css_classes=['editor-frame'])
        adjustment = self.output_window.get_vadjustment()
        adjustment.connect('value-changed', self._output_moved)
        adjustment.connect('changed', self._output_grew)
        box.append(self.output_window)
        return view

    def output_follows(self) -> bool:
        """Whether the output's view follows its end: until the person scrolls it up, and again once they scroll it
        back to the end."""
        return self.row is not None and self.row.ui.get('output_up') is not True

    def _output_moved(self, adjustment: Gtk.Adjustment) -> None:
        # While new text is laid out the view moves itself: only a move made when it has settled is the person's.
        if self._moving or self._settling or self.row is None:
            return
        at_end = adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - SLACK
        self.row.ui['output_up'] = not at_end

    def _output_grew(self, adjustment: Gtk.Adjustment) -> None:
        if self.output_follows():
            self._to_end(adjustment)

    def _to_end(self, adjustment: Gtk.Adjustment) -> None:
        self._moving = True
        try:
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        finally:
            self._moving = False

    def _show_output(self, output: Optional[str], box: Optional[Gtk.Box] = None) -> None:
        """Show the latest output in place of the one before, its view put in `box` (the row itself by default) as it is
        made; None hides it."""
        if output is None:
            if self.output_window is not None:
                self.output_window.set_visible(False)
            self._output_text = None
            return
        view = self.output or self._make_output(box or self)
        assert self.output_window is not None
        self.output_window.set_visible(True)
        if output != self._output_text:
            self._output_text = output
            self._settling = True
            view.get_buffer().set_text(visible(output))  # plain text, nothing in it markup, every mark shown
            if self.output_follows():
                self._to_end(self.output_window.get_vadjustment())
            if not self._settle:
                self._settle = GLib.idle_add(self._output_settled, priority=GLib.PRIORITY_LOW)

    def _output_settled(self) -> bool:
        """The new text is laid out (this runs after GTK's own work on it): the view is at its end where it follows,
        and from here a move is the person's again."""
        self._settle = 0
        self._settling = False
        if self.output_window is not None and self.output_follows():
            self._to_end(self.output_window.get_vadjustment())
        return GLib.SOURCE_REMOVE


class PutIn(Gtk.Box):
    """What was put into a call's text for its handles (`run_words.put_in`, WP-451), a line for each: on a question's card
    and on a call's. Pressed, a line opens the stored text (`opens(name, artifact_id)`, the row's owner's, by the
    timeline's `open-stored`); one that names none is only read. Hidden where nothing was put in."""

    def __init__(self, opens: Callable[[str, str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self._opens = opens
        self.lines: List[Gtk.Button] = []  # those in use first; one no longer needed is hidden, and kept
        self._shown: list = []

    def _pressed(self, index: int) -> None:
        if index < len(self._shown):
            name, artifact_id = self._shown[index]
            if artifact_id is not None:
                self._opens(name, artifact_id)

    def _line(self) -> Gtk.Button:
        index = len(self.lines)
        label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, width_chars=WIDTH_CHARS)
        button = Gtk.Button(child=label, css_classes=['flat', 'timeline-put-in'])
        button.connect('clicked', lambda *_args: self._pressed(index))
        self.append(button)
        self.lines.append(button)
        return button

    def draw(self, facts: Any) -> None:
        """The lines of a question's facts or a result's metadata; of None, none."""
        found = run_words.put_in(facts)
        entries = facts.get('putIn') if found else []
        self._shown = []
        for index, (words, url) in enumerate(found):
            button = self.lines[index] if index < len(self.lines) else self._line()
            try:
                artifact_id = parse_artifact_url(url) if url else None
            except ValueError:
                artifact_id = None
            name = plain(entries[index].get('handle')) if artifact_id is not None else ''
            self._shown.append((name, artifact_id))
            button.get_child().set_text(plain(words))  # a handle's path is a model's words: never markup
            button.set_can_target(artifact_id is not None)
            button.set_focusable(artifact_id is not None)
            button.set_visible(True)
        for button in self.lines[len(found):]:
            button.set_visible(False)
        self.set_visible(bool(found))

    def texts(self) -> list:
        """The lines shown, as they read."""
        return [button.get_child().get_text() for button in self.lines[:len(self._shown)]]


class ToolRow(OutputRow):
    """A tool call: its name and state, what was put into its text for handles (`PutIn`), its arguments collapsed (filled in
    while open), then its result; until that comes, the reply it is reading from a model (`show_reply`)."""
    KIND = TOOL

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                       accessible_role=Gtk.AccessibleRole.GROUP)
        self.card = card
        top = Gtk.Box(spacing=12)
        self.name = _caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = _caption('', 'dim-label')
        self.state.set_hexpand(False)
        top.append(self.name)
        top.append(self.state)
        self.arguments = Gtk.Expander(label=_('Arguments'))
        self.arguments.connect('notify::expanded', self._toggled)
        self.code = None
        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.put_in = PutIn(self.open_stored)
        for widget in (top, self.put_in, self.arguments, self.result):
            card.append(widget)
        self.append(card)
        self._result_key = None

    def _toggled(self, expander, _spec):
        if self.row is None:
            return
        self.row.ui['expanded'] = expander.get_expanded()
        if expander.get_expanded():
            self._show_arguments(self.row.fields)

    def _show_arguments(self, fields):
        if self.code is None:  # made the first time it is opened: most never are
            self.code = code_view()
            self.arguments.set_child(Gtk.ScrolledWindow(child=self.code, max_content_height=240,
                                                        propagate_natural_height=True,
                                                        hscrollbar_policy=Gtk.PolicyType.NEVER))
        buffer = self.code.get_buffer()
        text = fields.get('arguments') or ''
        if buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True) != text:
            buffer.set_text(text)

    def _render(self, name: str) -> Callable[[dict], Gtk.Widget]:
        timeline = self.timeline
        found = timeline.renderers.get(name) if timeline is not None else None
        return found or default_result

    def _server_asks(self, fields) -> bool:
        """Whether the question the call waits on is its outside server's (WP-159), not an approval."""
        timeline = self.timeline
        asked = timeline._nodes.get(fields['interrupt']) if timeline is not None and fields.get('interrupt') else None
        return asked is not None and asked.fields.get('reason') == ev.ELICITATION

    def draw(self, fields):
        name = fields.get('name') or ''
        self.name.set_text(name)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [name])
        word = _call_state(fields.get('state'), fields.get('ended'))
        if fields.get('state') == rd.CALL_APPROVAL and not fields.get('ended') and self._server_asks(fields):
            word = _('Waiting for an answer')  # its server's question, not an approval
        self.state.set_text(word)
        expanded = self.row.ui.get('expanded', False)
        self.arguments.set_expanded(expanded)
        if expanded:
            self._show_arguments(fields)
        self.put_in.draw(_ours(fields))
        self.show_reply(fields, self.card, self.arguments)
        key = (self.row.id, fields.get('resultId'), fields.get('state'))
        if key != self._result_key:
            self._result_key = key
            _clear(self.result)
            if fields.get('state') == rd.CALL_ANSWERED:
                self.result.append(_caption(_('Result'), 'caption-heading'))
                self.result.append(self._render(name)(fields))
            self.result.set_visible(fields.get('state') == rd.CALL_ANSWERED)


def mark(button: Gtk.Button, chosen: bool) -> None:
    """Mark an option's button as the one chosen, to be sent with the rest, or not: a look and a pressed state, the
    button where it was."""
    if chosen:
        button.add_css_class('timeline-chosen')
    else:
        button.remove_css_class('timeline-chosen')
    # GTK reads a tristate as an int: the enum itself would be a GValue of the enum's type, which it cannot read.
    pressed = Gtk.AccessibleTristate.TRUE if chosen else Gtk.AccessibleTristate.FALSE
    button.update_state([Gtk.AccessibleState.PRESSED], [GObject.Value(GObject.TYPE_INT, int(pressed))])


class StepRow(RowWidget):
    """The heading of a step; what was written in it follows, one level in."""
    KIND = STEP

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        top = Gtk.Box(spacing=12)
        self.name = _caption('', 'caption-heading')
        self.name.set_hexpand(True)
        self.state = _caption('', 'dim-label')
        top.append(self.name)
        top.append(self.state)
        self.append(top)

    def draw(self, fields):
        self.name.set_text(self.said().get('heading') or fields.get('name') or '')
        open_ = fields.get('open')
        self.state.set_text((_ended_word(fields['ended']) if fields.get('ended') else _('Running')) if open_ else '')


def is_plan(fields: dict) -> bool:
    """Whether an item's fields are an agent's plan (WP-265, `run_words.PLAN`): an activity of that type."""
    return fields.get('activityType') == run_words.PLAN


def _plan_anchor(run: Optional['_Node'], owner: Optional[str]) -> Optional['_Node']:
    """The item an agent's plan is drawn after: the first message of the person's role of the agent `owner` in the
    run, the person's for its first agent, a sub-agent's task; None for none."""
    stack = list(reversed(run.children)) if run is not None else []
    while stack:
        node = stack.pop()
        if node.kind == rd.MESSAGE and node.fields.get('role') == 'user' and (node.fields.get('owner') or None) == owner:
            return node
        stack.extend(reversed(node.children))
    return None


def _message_kind(fields: dict) -> str:
    """The row a message is: a reply; the person's message; or the run's words (`RUN_WORDS`): a `user` message the
    run wrote, that tells its agent a sub-agent ended (`run_words.told`) or that is a sub-agent's (`owner`: its task,
    what its parent sent it)."""
    if fields.get('role') != 'user':
        return ASSISTANT
    return RUN_WORDS if fields.get('owner') or run_words.told(fields) else USER


class RunWordsRow(RowWidget):
    """A message of the run's own words to an agent (`_message_kind`), drawn as a small note: the owner's `words`
    (`labels`), else that a sub-agent ended, or the text sent to a sub-agent."""
    KIND = RUN_WORDS

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.words = _label(css_classes=['dim-label', 'caption'])
        self.append(self.words)

    def draw(self, fields):
        said = self.said().get('words')
        ended = run_words.told(fields)
        self.words.set_text(plain(said if said else run_words.told_words(ended) if ended else
                                  fields.get('text') or ''))


def _subagent_state(state: Optional[str], ended: Optional[str] = None) -> str:
    if ended and state in (rd.ACTIVE, rd.UNANNOUNCED):
        return _ended_word(ended)
    return {rd.ACTIVE: _('Running'), rd.UNANNOUNCED: _('Running'), rd.DONE: _('Done'), rd.FAILED: _('Failed'),
            rd.SUSPENDED: _('Paused')}.get(state or '', state or '')


def server_start(fields: dict) -> Optional[dict]:
    """What an outside MCP server's start for a run keeps (`tools.starting.START`: its server's id and name, its
    seconds, whether it is required), on its subagent or on the question after it ran out of time; else None.
    An interrupt's fields hold Tureen's block as their metadata, a subagent's the event's whole."""
    metadata = fields.get('metadata') or {}
    found = (metadata.get(ev.TUREEN) or {}).get('serverStart') if isinstance(metadata.get(ev.TUREEN), dict) \
        else metadata.get('serverStart')
    return found if isinstance(found, dict) else None


def open_server(widget: Gtk.Widget, server_id: str, tools: bool = False) -> None:
    """An outside MCP server's settings in Preferences, by the window's action (`window.show_server`): what a timeline's
    owner does at `open-server`; with `tools`, at its tools (a question's When to Ask…)."""
    widget.activate_action(SERVER_TOOLS if tools else SERVER_SETTINGS, GLib.Variant('s', server_id))


def server_asked(fields: dict) -> Optional[dict]:
    """What a subagent of a run keeps of an outside server's question that was put to nobody (WP-159,
    `tools.questions.KEY`): declined at once, or answered by the agent's model; else None."""
    found = ((fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('elicitation')
    return found if isinstance(found, dict) else None


def server_asked_words(fields: dict) -> str:
    """How such a question was answered, in words: by the model, with what it sent; or declined (its error says
    why)."""
    given = fields.get('result')
    result: dict = given if isinstance(given, dict) else {}
    if fields.get('error'):
        return _('Declined')
    if result.get('action') == 'accept':
        return _('Answered by the model: {0}').format(plain(json.dumps(result.get('content'), ensure_ascii=False)))
    if result.get('action'):
        return _('Answered by the model: {0}').format(_('declined'))
    return ''


class SubagentRow(RowWidget):
    """The heading of a subagent, with its state; its items follow, one level in. An outside server's start for a run
    (`server_start`) is said as one, with the time it may take and, while it runs, Cancel, which the timeline's
    `stop-subagent` signal carries; one that failed has Server Settings…, by the timeline's `open-server`. An outside
    server's question put to nobody (`server_asked`) is said as the server's, with its words (cleaned, as outside text) and
    how it was answered. The owner's `labels` may say its
    `heading` (a sub-agent's name and model), its `state`, a `line` under it (its turns), and `stop`: Stop shown while it
    works, carried by the same signal."""
    KIND = SUBAGENT

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        top = Gtk.Box(spacing=12, accessible_role=Gtk.AccessibleRole.GROUP)
        self.top = top
        self.name = _caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = _caption('', 'dim-label')
        self.cancel = Gtk.Button(label=_('Cancel'), visible=False, valign=Gtk.Align.CENTER)
        self.cancel.connect('clicked', lambda *args: self._cancel())
        top.append(self.name)
        top.append(self.state)
        top.append(self.cancel)
        self.time = _label(css_classes=['dim-label'], visible=False)
        self.words = _label(visible=False)  # an outside server's question's words, as outside text
        self.error = _label(css_classes=['error'])
        self.settings = Gtk.Button(label=_('Server Settings…'), visible=False, halign=Gtk.Align.START, can_shrink=True)
        self.settings.connect('clicked', lambda *args: self._open_server())
        self.append(top)
        self.append(self.words)
        self.append(self.time)
        self.append(self.error)
        self.append(self.settings)

    def _open_server(self) -> None:
        timeline, start = self.timeline, server_start(self.row.fields) if self.row is not None else None
        if timeline is not None and start is not None and isinstance(start.get('serverId'), str):
            timeline.emit('open-server', start['serverId'])

    def _cancel(self):
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None and row.fields.get('subagentRunId'):
            self.cancel.set_sensitive(False)  # at once: one press asks; the row is drawn again as it ends
            timeline.emit('stop-subagent', row.task_id or '', row.fields['subagentRunId'])

    def draw(self, fields):
        start = server_start(fields)
        said = self.said()
        name = plain(said.get('heading') or fields.get('name') or fields.get('subagentRunId') or '')
        if start is not None:
            name = _('Starting the MCP server {0}').format(plain(start.get('server') or name))
        question = server_asked(fields)
        if question is not None:
            name = _('Question from the MCP server {0}').format(plain(question.get('server') or name))
        self.name.set_text(name)
        self.top.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.state.set_text(said.get('state') or _subagent_state(fields.get('state'), fields.get('ended')))
        running = start is not None and fields.get('state') in (rd.ACTIVE, rd.UNANNOUNCED) and not fields.get('ended')
        seconds = start.get('seconds') if start is not None else None
        self.time.set_text(_('It may take up to {0} seconds.').format(f'{seconds:g}')
                           if running and isinstance(seconds, (int, float)) else
                           server_asked_words(fields) if question is not None else said.get('line') or '')
        stop = bool(said.get('stop'))  # the owner's to say: a heading may stand for items of later stretches
        self.cancel.set_label(_('Stop') if stop else _('Cancel'))
        running = running or stop
        # The owner's words of the failure, of the agent's last item, where it says them.
        error = said['error'] if 'error' in said else fields.get('error')
        self.time.set_visible(bool(self.time.get_text()))
        words = plain(question.get('words') or '') if question is not None else ''
        self.words.set_text(_('The server’s words: {0}').format(words) if words else '')
        self.words.set_visible(bool(words))
        if running and not self.cancel.get_visible():
            self.cancel.set_sensitive(True)
        self.cancel.set_visible(running)
        self.error.set_text(plain(error or ''))
        self.error.set_visible(bool(error))
        failed = start is not None and fields.get('state') == rd.FAILED and isinstance(start.get('serverId'), str)
        self.settings.set_visible(failed)
        if start is not None and failed:
            # Translators: what the button "Server Settings…" is called where the server has to be named, as by a screen reader.
            words = _('Settings of the MCP server {0}').format(plain(start.get('server') or ''))
            self.settings.update_property([Gtk.AccessibleProperty.LABEL], [words])

    def bind(self, row: Row):
        # A row's button is fresh as it is bound: a press on another row's (a pooled widget's) is not this one's.
        self.cancel.set_sensitive(True)
        super().bind(row)


def _question_payload(schema, text):
    """The payload a typed answer makes, for the schema a question gives."""
    if isinstance(schema, dict) and schema.get('type') == 'object':
        properties = schema.get('properties') or {}
        name = next(iter(schema.get('required') or []), None) or next(iter(properties), None)
        if name is not None:
            return {name: text}
    return text


class InterruptRow(RowWidget):
    """An approval, a question, a limit or a pause: what was asked, and buttons that answer through the
    timeline's `answer` and `stop` signals; once answered, how, with no buttons."""
    KIND = INTERRUPT

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                       accessible_role=Gtk.AccessibleRole.GROUP)
        self.card = card
        self.title = _caption('', 'heading')
        self.message = _label()
        self.answered = _label(css_classes=['dim-label'])
        self.entry = Gtk.Entry(hexpand=True)
        self.entry.connect('activate', lambda *args: self._reply())
        self.entry.connect('changed', self._typed)
        self._drawing = False
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=6, homogeneous=False)
        for widget in (self.title, self.message, self.answered, self.entry, self.actions):
            card.append(widget)
        self.append(card)
        self.buttons: List[Gtk.Button] = []
        self._shown = None

    def _typed(self, entry: Gtk.Entry) -> None:
        # What the person typed is the row's, so it is there again when the card is drawn again.
        if not self._drawing and self.row is not None:
            self.row.ui['draft'] = entry.get_text()

    def _send(self, payload):
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('answer', row.task_id or '', row.fields.get('interruptId') or '', payload)

    def _stop(self):
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('stop', row.task_id or '')

    def _reply(self):
        if self.row is not None and self.row.fields.get('state') == rd.OPEN:
            self._send(_question_payload(self.row.fields.get('responseSchema'), self.entry.get_text()))

    def _button(self, label, action, *classes):
        button = Gtk.Button(label=label, css_classes=list(classes))
        button.connect('clicked', lambda *args: action())
        self.actions.append(button)
        self.buttons.append(button)

    def draw(self, fields):
        reason = fields.get('reason')
        title = self.said().get('heading') or {ev.APPROVAL: _('Approval needed'), ev.QUESTION: _('Question'),
                                               ev.LIMIT: _('Limit reached'), ev.PAUSED: _('Paused')}.get(reason, reason or '')
        title = plain(title)
        self.title.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.message.set_text(plain(fields.get('message')))
        self.message.set_visible(bool(fields.get('message')))
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        options = fields.get('options') or []
        if not waiting:
            self.row.ui.pop('draft', None)
        key = (self.row.id, waiting, json.dumps(options))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons = []
            self._drawing = True
            self.entry.set_text(self.row.ui.get('draft', ''))
            self._drawing = False
            self.entry.update_property([Gtk.AccessibleProperty.LABEL], [plain(fields.get('message')) or title])
            if waiting:
                if options:
                    for option in options:
                        destructive = str(option.get('kind', '')).startswith('reject')
                        self._button(plain(option.get('name') or option.get('optionId')),
                                     lambda option=option: self._send({'optionId': option.get('optionId')}),
                                     'destructive-action' if destructive else 'suggested-action')
                elif reason == ev.QUESTION:
                    self._button(_('Send Message'), self._reply, 'suggested-action')
                else:
                    self._button(_('Continue'), lambda: self._send(None), 'suggested-action')
                if not ev.asks_to_begin({'metadata': {ev.TUREEN: fields.get('metadata') or {}}}):  # that question has its own Stop (`engine.plan_work`)
                    self._button(_('Stop'), self._stop)
        self.entry.set_visible(waiting and reason == ev.QUESTION and not options)
        self.actions.set_visible(waiting)
        self.answered.set_visible(not waiting)
        if not waiting:
            self.answered.set_text(answered_words(fields, options))


def answered_words(fields: dict, options: list) -> str:
    """How a question that no longer waits ended, in words: the option chosen, by its name among `options` (the
    question's own), with the person's message; the answer given; or not answered (expired, walked away from, or
    its run ended first). What came from another client is cleaned (`plain`)."""
    if fields.get('state') != ev.RESOLVED:
        return _('Not answered')
    payload = fields.get('payload')
    if isinstance(payload, dict) and 'optionId' in payload:
        chosen = next((option.get('name') for option in options or () if isinstance(option, dict)
                       and option.get('optionId') == payload['optionId']), payload['optionId'])
        said = payload.get('message')
        return plain(_('Answered: {0}').format(str(chosen) + (f' ({said})' if said else '')))
    if payload is None:
        return _('Answered: {0}').format(_('Continue'))
    if isinstance(payload, dict) and payload.get('action') in ('accept', 'decline', 'cancel'):
        from .server_question import answered_words as server_words
        return server_words(fields)
    return plain(_('Answered: {0}').format(payload if isinstance(payload, str)
                                           else json.dumps(payload, ensure_ascii=False)))


class NoteRow(OutputRow):
    """An activity or a custom event: its type and its content, shortened. A summary of an agent's earlier work says
    how much it summarised, and opens to its text; the messages it summarised are still drawn above it. A command's
    progress shows its output as it comes (`progress_output`), each snapshot in place of the one before, in a
    fixed-width font, set as plain text; the view follows the end unless the person scrolled it up. The warning of
    uncommitted changes (C10) says its words, and so does the note that the run read its project's instructions file
    (WP-264), never the file's text, and the note that the orchestrator's model takes over at a plan's approval
    (WP-289), what came of a compact asked for that wrote no summary (WP-337), and how many old tool results were trimmed
    (WP-341). Under a compact made between runs that was undone (WP-342) a line says so (`said['undone']`), and under one
    that can be, Undo (`said['undo']`). A version of the plan document (WP-330) is one line, its number and its title, with
    Open, which asks the owner for the plan's window at that version (`open-plan`, WP-332), and a dim sentence where it took the place of one the agent had not
    read whole (WP-477); and so is one of a named diagram (`open-diagram`, WP-401), of a plan of the project or of its tasks (`open-project-plan`) and of a diagram of it (`open-project-diagram`, WP-469). That the run was sent notes of
    earlier sessions (WP-375) is one button that says how many, which asks the owner to show them (`open-notes`)."""
    KIND = NOTE

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.title = _caption('', 'caption-heading')
        self.content = _label(css_classes=['dim-label'], lines=6, ellipsize=Pango.EllipsizeMode.END)
        self.summary = _label()
        self.expander = Gtk.Expander(label=_('Show the summary'), child=self.summary, visible=False)
        self.expander.connect('notify::expanded', self._toggled)
        # The row's line, with Open where it says a version of the plan document.
        self.version: Optional[int] = None
        self.diagram: Optional[tuple] = None  # the same of a version of a named diagram: (its name, the version)
        self.of_project: Optional[tuple] = None  # the same of what is the project's: the signal that opens it, and what that says
        self.open = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER, visible=False)
        self.open.connect('clicked', self._open)
        self.title.set_hexpand(True)
        line = Gtk.Box(spacing=12)
        line.append(self.title)
        line.append(self.open)
        self.append(line)
        # What the run was sent of the notes kept from earlier sessions: how many, pressed to see them.
        self.notes = Gtk.Button(halign=Gtk.Align.START, visible=False, css_classes=['flat'])
        self.notes.connect('clicked', self._open_notes)
        self.append(self.notes)
        self.append(self.content)
        self.append(self.expander)
        self.undone = _label(visible=False)
        self.undo = UndoButton(self)
        self.append(self.undone)
        self.append(self.undo)

    def _open(self, _button: Gtk.Button) -> None:
        timeline = self.timeline
        if timeline is not None and self.of_project is not None:
            timeline.emit(*self.of_project)
        elif timeline is not None and self.diagram is not None:
            timeline.emit('open-diagram', *self.diagram)
        elif timeline is not None and self.version is not None:
            timeline.emit('open-plan', self.version)

    def _open_notes(self, _button: Gtk.Button) -> None:
        timeline = self.timeline
        if timeline is not None and self.row is not None:
            timeline.emit('open-notes', self.row.fields)

    def _toggled(self, expander: Gtk.Expander, _spec: Any) -> None:
        if self.row is not None:
            self.row.ui['expanded'] = expander.get_expanded()

    def draw(self, fields):
        value = fields.get('value')
        read = run_words.notes_read(value) if fields.get('name') == ev.NOTES else []
        self.notes.set_visible(bool(read))
        self.title.set_visible(not read)
        if read:
            self.notes.set_label(run_words.notes_read_words(len(read)))
        said = self.said() if fields.get('name') == ev.SUMMARY else {}
        self.undone.set_text(said.get('undone') or '')
        self.undone.set_visible(bool(said.get('undone')))
        self.undo.offer(said.get('undo'))
        self.version = run_words.plan_version_written(fields)
        self.diagram = run_words.diagram_version_written(fields)
        plan, drawn = run_words.project_plan_written(fields), run_words.project_diagram_written(fields)
        self.of_project = ('open-project-plan', plan[0], plan[1] or 0) if plan is not None else ('open-project-diagram', *drawn) if drawn is not None else None
        self.open.set_visible(any(each is not None for each in (self.version, self.diagram, self.of_project)))
        output = progress_output(fields)
        self._show_output(output)
        if output is not None:
            # A command's output as it comes: the view in place of the content as text.
            self.expander.set_visible(False)
            self.title.set_text(_('Output so far'))
            self.content.set_visible(False)
            return
        if read:
            self.expander.set_visible(False)
            self.content.set_visible(False)
            return
        self.content.set_visible(True)
        if fields.get('name') == ev.UNCOMMITTED and isinstance(value, dict) and isinstance(value.get('text'), str):
            # The warning of uncommitted changes as a run starts (C10, step 7, WP-182), in the user's language.
            self.expander.set_visible(False)
            self.title.set_text(_('Uncommitted Changes'))
            self.content.set_text(visible(value['text']))
            return
        if fields.get('name') == ev.INSTRUCTIONS and isinstance(value, dict) and isinstance(value.get('text'), str):
            # That the run read its project's instructions file (WP-264): the note's words alone, never the file's.
            self.expander.set_visible(False)
            self.title.set_text(_('Project Instructions'))
            self.content.set_text(visible(value['text']))
            return
        if fields.get('name') in (ev.SKILLS, ev.SKILLS_GIVEN) and isinstance(value, dict) \
                and isinstance(value.get('text'), str):
            # How many skills the run was offered (WP-298), and which Tureen loaded for it (WP-300): the note's words
            # alone, no skill's.
            self.expander.set_visible(False)
            self.title.set_text(_('Skills'))
            self.content.set_text(visible(value['text']))
            return
        if fields.get('name') == ev.SUMMARY and isinstance(value, dict):
            self.title.set_text(_('Earlier work compacted'))
            self.content.set_text(run_words.summary_words(value))
            self.summary.set_text(plain(value.get('text')))
            self.expander.set_expanded(self.row.ui.get('expanded', False))
            self.expander.set_visible(True)
            return
        if fields.get('name') == ev.COMPACT and isinstance(value, dict) and isinstance(value.get('text'), str):
            # What came of a compact the person asked for that wrote no summary (WP-337): its words.
            self.expander.set_visible(False)
            self.title.set_text(_('Compact'))
            self.content.set_text(visible(value['text']))
            return
        self.expander.set_visible(False)
        trimmed = run_words.trimmed_words(fields)
        if trimmed is not None:
            # Old tool results the run sends in short from here on (WP-341): how many and how much, never their content.
            self.title.set_text(_('Old tool results trimmed'))
            self.content.set_text(trimmed)
            return
        short = run_words.plan_short_words(fields)
        if short is not None:
            # That the agent was not given all of the session's plan as the run began (WP-477).
            self.title.set_text(_('Plan'))
            self.content.set_text(short)
            return
        took_over = run_words.took_over_words(fields)
        if took_over is not None:
            # The orchestrator's model taking over from the planner's at the plan's approval (WP-289).
            self.title.set_text(_('Model Changed'))
            self.content.set_text(visible(took_over))
            return
        written = run_words.plan_written_words(fields) or run_words.diagram_written_words(fields) or run_words.project_plan_words(fields)
        if written is not None:
            # A version of the session's plan document (WP-330), or of a named diagram (WP-401): its number and title, never
            # its text; or an agent's change of a plan of its project (WP-466).
            self.expander.set_visible(False)
            self.title.set_text(visible(written))
            unread = run_words.plan_unread_words(fields)
            self.content.set_text(unread)
            self.content.set_visible(bool(unread))
            return
        if fields.get('name') == ev.EDIT_FORMAT and isinstance(value, dict) and isinstance(value.get('text'), str):
            # The suggestion of the other edit format (step 7, WP-181): its words, already in the user's language.
            self.title.set_text(_('Edit Format'))
            self.content.set_text(value['text'])
            return
        self.title.set_text(fields.get('activityType') or fields.get('name') or '')
        self.content.set_text(_bounded_json(fields.get('content', fields.get('value')), RESULT_CHARS))


# A step's mark in an agent's plan, by its status (WP-265).
_PLAN_MARKS = {run_words.COMPLETED: '✓', run_words.IN_PROGRESS: '▶', run_words.PENDING: '○'}


class PlanDrawing(Gtk.Box):
    """An agent's plan as it stands, the one drawing of the timeline's row (`PlanRow`) and the agent tab's Plan panel
    (`plan_page`): a heading (`Plan`, or a sub-agent's name) with how many steps are done; a note under it where one
    is set (a sub-agent's state); the explanation where there is one; then each step on a line, its mark for its
    status (said to a reader of the screen in words, `run_words.plan_status_words`) and its text, cleaned as text
    from a run. `draw` draws it again in place; a plan with no steps is its heading alone."""

    def __init__(self, heading: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.top = Gtk.Box(spacing=12, accessible_role=Gtk.AccessibleRole.GROUP)
        self.heading = _caption('', 'caption-heading')
        self.heading.set_hexpand(True)
        self.heading.set_width_chars(8)  # beside the count in the side pane at its narrowest
        self.count = _caption('', 'dim-label')
        self.top.append(self.heading)
        self.top.append(self.count)
        self.note = _caption('', 'dim-label')
        self.note.set_visible(False)
        self.explanation = _label(css_classes=['dim-label'])
        self.steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.lines: list = []  # (the line, its mark, its text), made as needed and kept
        self.heard: list = []  # what a reader of the screen is told of each step's mark, as drawn
        for child in (self.top, self.note, self.explanation, self.steps):
            self.append(child)
        self.set_heading(heading)

    def set_heading(self, heading: str) -> None:
        self.heading.set_text(heading)
        self.top.update_property([Gtk.AccessibleProperty.LABEL], [heading])

    def set_note(self, words: str) -> None:
        self.note.set_text(words)
        self.note.set_visible(bool(words))

    def _line(self, index: int) -> tuple:
        while len(self.lines) <= index:
            line = Gtk.Box(spacing=8)
            mark = Gtk.Label(xalign=0.5, width_chars=2, valign=Gtk.Align.START)
            text = _label()
            text.set_hexpand(True)
            line.append(mark)
            line.append(text)
            self.steps.append(line)
            self.lines.append((line, mark, text))
        return self.lines[index]

    def draw(self, content) -> None:
        """Draw the plan whose activity's content is `content` (`{steps, explanation?}`)."""
        steps = run_words.plan_steps(content)
        self.count.set_text(run_words.plan_done_words(content) if steps else '')
        explanation = content.get('explanation') if isinstance(content, dict) else None
        self.explanation.set_text(plain(explanation) if isinstance(explanation, str) and steps else '')
        self.explanation.set_visible(bool(self.explanation.get_text()))
        self.heard = [run_words.plan_status_words(status) for _text, status in steps]
        for index, (text, status) in enumerate(steps):
            line, mark, words = self._line(index)
            mark.set_text(_PLAN_MARKS.get(status, _PLAN_MARKS[run_words.PENDING]))
            mark.update_property([Gtk.AccessibleProperty.LABEL], [self.heard[index]])
            words.set_text(plain(text))
            if status == run_words.COMPLETED:
                words.add_css_class('dim-label')
            else:
                words.remove_css_class('dim-label')
            line.set_visible(True)
        for line, _mark, _words in self.lines[len(steps):]:
            line.set_visible(False)

    def shown(self) -> list:
        """The steps drawn, each (its mark, what a reader of the screen hears of the mark, its text): for a test."""
        return [(mark.get_text(), heard, words.get_text())
                for (line, mark, words), heard in zip(self.lines, self.heard) if line.get_visible()]


class PlanRow(RowWidget):
    """An agent's plan as it stands (WP-265, `agent.plan`), at the head of its agent's work (`_place_plans`), drawn
    by `PlanDrawing` under the heading `Plan`, again in place as the plan changes. A plan cleared (no steps, WP-282)
    has no row: the timeline takes it away, and puts it back, drawn whole, when a plan is written after it."""
    KIND = PLAN

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.drawing = PlanDrawing(_('Plan'))
        self.append(self.drawing)

    def draw(self, fields):
        self.drawing.draw(fields.get('content'))

    def shown(self) -> list:
        return self.drawing.shown()


class EndingRow(RowWidget):
    """How a stretch ended when it did not simply finish: stopped, failed with its error and code, or cut off
    with the state the engine gave; a run refused before it began, with the refusal; or a run the reader could
    not read. Under it, the words of the run's plan with steps left where the owner's `labels` give them (`plan`), and
    the notice of a request refused as too long that no other row says (`refused`)."""
    KIND = ENDING

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.title = _caption('', 'heading')
        self.detail = _label(css_classes=['dim-label'])
        self.append(self.title)
        self.append(self.detail)

    def draw(self, fields):
        details = []
        if self.row.kind == FAULT:
            title = _('This run could not be read.')
            details.append(fields.get('fault') or '')
        elif fields.get('reason') == 'truncated':
            title = _('The engine stopped before this run ended.')
            if fields.get('taskState'):
                details.append(_('State: {0}').format(fields['taskState']))
        elif fields.get('reason') == 'cancelled':
            title = _('Stopped')
        else:
            title = _('Failed')
            details.append(fields.get('error') or '')
            if fields.get('code'):
                details.append(_('Code: {0}').format(fields['code']))
        # The run's plan with steps left at its end, where the owner's labels say it (WP-286): after the ending.
        details.append(self.said().get('plan') or '')
        self.title.set_text(title)
        if fields.get('reason') in ('failed', 'rejected') or self.row.kind == FAULT:
            self.title.add_css_class('error')
        else:
            self.title.remove_css_class('error')
        text = '\n'.join(part for part in details if part)
        self.detail.set_text(text)
        self.detail.set_visible(bool(text))
        self.show_refused(self.said().get('refused'))


class ChangesRow(RowWidget):
    """The last row of a run that changed files (WP-377): how many and by how many lines, in the owner's words
    (`Timeline.set_changes`), and Show Changes, which asks the owner for the changes' window at the run (`open-changes`)."""
    KIND = CHANGES

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.words = _label(css_classes=['dim-label'], hexpand=True)
        self.show_button = Gtk.Button(label=_('Show Changes'), valign=Gtk.Align.CENTER)
        self.show_button.connect('clicked', self._open)
        line = Gtk.Box(spacing=12)
        line.append(self.words)
        line.append(self.show_button)
        self.append(line)

    def _open(self, _button: Gtk.Button) -> None:
        timeline = self.timeline
        if timeline is not None and self.row is not None:
            timeline.emit('open-changes', self.row.task_id)

    def draw(self, fields):
        self.words.set_text(fields.get('words') or '')


WIDGETS = {cls.KIND: cls for cls in (UserRow, AssistantRow, ReasoningRow, ToolRow, StepRow, SubagentRow,
                                     InterruptRow, NoteRow, EndingRow, RunWordsRow, PlanRow, ChangesRow)}
WIDGETS[FAULT] = EndingRow


class _Slot(Gtk.Box):
    """A list item's child: holds the widget of the kind of the row bound to it, swapped through a pool."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin_start=12, margin_end=12, margin_top=6,
                         margin_bottom=6)
        self.widget: Optional[RowWidget] = None


class _Piece:
    """A page read and folded by a loader: its runs' readers, states and ordinals, or `failed`."""
    __slots__ = ('loader', 'readers', 'before', 'states', 'ordinals', 'read', 'fold', 'failed')

    def __init__(self, loader: '_Loader', readers: list, before: Optional[int], states: dict, ordinals: dict,
                 read: float = 0.0, fold: float = 0.0, failed: bool = False) -> None:
        self.loader, self.readers, self.before, self.states, self.ordinals = loader, readers, before, states, ordinals
        self.read, self.fold, self.failed = read, fold, failed


class _Loader:
    """Reads a session's pages from the end on a thread of its own and folds them, handing each to the main
    loop and waiting for it to be put in before reading the next."""

    def __init__(self, engine, session_id: str, deliver: Callable[[Any], Any], context=None):
        self.engine, self.session_id, self._deliver = engine, session_id, deliver
        self._context = context or GLib.MainContext.default()
        self._stop = threading.Event()
        self._taken = threading.Event()
        self._lock = threading.Lock()
        self._source: Optional[GLib.Source] = None
        self.thread = threading.Thread(target=self._run, name='TureenTimelineLoader', daemon=True)

    def start(self):
        self.thread.start()
        return self

    def taken(self):
        self._taken.set()

    def stop(self):
        """Stop reading, at once: a piece not yet handed over is dropped and none is handed over after this.
        The thread is not waited for; it ends by itself after the read or the run it is folding."""
        self._stop.set()
        with self._lock:
            source, self._source = self._source, None
        if source is not None:
            source.destroy()

    def _run(self):
        before, limit = None, PAGE
        try:
            while not self._stop.is_set():
                began = time.perf_counter()
                read = self.engine.read_session({'contextId': self.session_id, 'limit': limit,
                                                 **({'before': before} if before is not None else {})})
                runs, older = read['runs'], read['before']
                read = time.perf_counter()
                readers = []
                for run in runs:  # a run at a time, so a stop is not kept waiting for a whole piece
                    if self._stop.is_set():
                        return
                    readers += SessionReader.fold([run])
                states = {run['id']: run.get('state') for run in runs}
                ordinals = {run['id']: run['ordinal'] for run in runs if run.get('ordinal') is not None}
                piece = _Piece(self, readers, older, states, ordinals, read - began, time.perf_counter() - read)
                del runs
                self._taken.clear()
                if not self._hand(piece):
                    return
                while not self._taken.wait(0.05):
                    if self._stop.is_set():
                        return
                if older is None:
                    return
                before, limit = older, PIECE
        except Exception:
            log.exception('The timeline could not read session %s', self.session_id)
            self._hand(_Piece(self, [], None, {}, {}, failed=True))

    def _hand(self, piece) -> bool:
        with self._lock:
            if self._stop.is_set():
                return False
            source = GLib.idle_source_new()
            source.set_callback(self._on_main, piece)
            self._source = source
            source.attach(self._context)
        return True

    def _on_main(self, piece):
        with self._lock:
            if self._source is None:
                return GLib.SOURCE_REMOVE
            self._source = None
        self._deliver(piece)
        return GLib.SOURCE_REMOVE


class Timeline(Gtk.Overlay):
    """A session's runs, as a list view over a reader; see the module's docstring."""
    __gtype_name__ = 'TureenTimeline'
    __gsignals__ = {
        'answer': (GObject.SignalFlags.RUN_LAST, None, (str, str, object)),
        'stop': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'stop-subagent': (GObject.SignalFlags.RUN_LAST, None, (str, str)),
        'open-plan': (GObject.SignalFlags.RUN_LAST, None, (int,)),
        # The answer the plan's question asks about, against the version of the plan document it would take the place of (WP-477).
        'compare-plan': (GObject.SignalFlags.RUN_LAST, None, (int,)),
        # A named diagram's name and the version to open it at (WP-401).
        'open-diagram': (GObject.SignalFlags.RUN_LAST, None, (str, int)),
        # A project's plan, by its id, at a version of its document, 0 for one that has none; and a project's diagram: its id, its name and the version (WP-469).
        'open-project-plan': (GObject.SignalFlags.RUN_LAST, None, (str, int)),
        'open-project-diagram': (GObject.SignalFlags.RUN_LAST, None, (str, str, int)),
        'open-notes': (GObject.SignalFlags.RUN_LAST, None, (object,)),
        # A stored text a call's or a question's line names: its handle and its artifact's id (WP-451).
        'open-stored': (GObject.SignalFlags.RUN_LAST, None, (str, str)),
        # An outside MCP server's settings, from the step of its start that failed: the server's id (WP-456).
        'open-server': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'open-changes': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'loaded': (GObject.SignalFlags.RUN_LAST, None, ()),
        'run-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'plan-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(self, renderers: Optional[Dict[str, Callable[[dict], Gtk.Widget]]] = None,
                 labels: Optional[Callable[[Row], Optional[dict]]] = None,
                 row_widgets: Optional[Dict[str, type]] = None, hide: Optional[Callable[[Row], bool]] = None,
                 **kwargs: Any):
        super().__init__(**kwargs)
        self.renderers: Dict[str, Callable[[dict], Gtk.Widget]] = dict(renderers or {})
        self.labels = labels
        self.row_widgets: Dict[str, type] = dict(row_widgets or {})
        self.hide = hide
        # The owner's host and model picker for a role's question (`approval_card`), a callable of the role's kind and
        # name and the question's interrupt id; None where no question of a role is answered.
        self.pickers: Optional[Callable[[str, str, str], Gtk.Widget]] = None
        self.stats: Dict[str, Any] = {'built': {}, 'setups': 0, 'binds': 0, 'updates': 0, 'pieces': [],
                                      'end_frames': [], 'end_by_adjustment': 0, 'opened': None, 'first_rows': None}
        self.store = Gio.ListStore(item_type=Row)
        # The rows shown: every row, or those `hide` keeps.
        self._filter = Gtk.CustomFilter.new(self._shows) if hide is not None else None
        self.shown = Gtk.FilterListModel(model=self.store, filter=self._filter) if hide is not None else self.store
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup)
        factory.connect('bind', self._bind)
        factory.connect('unbind', self._unbind)
        factory.connect('teardown', self._teardown)
        self.list_view = Gtk.ListView(model=Gtk.NoSelection(model=self.shown), factory=factory, vexpand=True)
        self.list_view.add_css_class('timeline')
        self.scrolled = Gtk.ScrolledWindow(child=self.list_view, vexpand=True, hexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.set_child(self.scrolled)
        self.jump_button = Gtk.Button(label=_('Jump to latest'), halign=Gtk.Align.END, valign=Gtk.Align.END,
                                      margin_end=20, margin_bottom=12, visible=False, css_classes=['osd'])
        self.jump_button.connect('clicked', lambda *args: self.go_to_end())
        self.add_overlay(self.jump_button)
        self._pool: Dict[type, List[RowWidget]] = {}
        self._bound: Dict[Row, _Slot] = {}
        self._reset()
        self.following = True
        self._end_tick = 0
        self._end_clock: Any = None
        self._end_painted = 0
        self._end_attempts = 0
        self._end_value: Optional[float] = None  # where going to the end last left the view, and the upper then
        self._end_upper: Optional[float] = None
        self._end_wanted = False
        self._pressed = False  # a button or a finger is down in the view: the scrollbar, a pan, a selection
        self._gone_source = 0
        adjustment = self.scrolled.get_vadjustment()
        adjustment.connect('value-changed', self._scrolled_to)
        adjustment.connect('changed', self._resized)
        # What the person does in the view, seen before the view acts on it: a move they make is never undone.
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll.connect('scroll', self._wheel)
        self.scrolled.add_controller(scroll)
        self.keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self.keys.connect('key-pressed', self._key)
        self.scrolled.add_controller(self.keys)
        # Not a gesture: the scrollbar's own drag claims the pointer, and a gesture here would then see nothing.
        presses = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        presses.connect('event', self._event)
        self.scrolled.add_controller(presses)
        self.list_view.connect('map', self._list_mapped)
        self.connect('unrealize', self._maybe_gone)
        self.connect('destroy', lambda *args: self.close())

    def _reset(self) -> None:
        self.engine: Any = None
        self.session: Optional[SessionReader] = None
        self.complete = False
        self._top = _Node(None, None, None, {})
        self._nodes: Dict[str, _Node] = {}
        # An agent's plan (WP-265): the activities grafted and not yet placed, each placed one's row with the node it
        # stands after, by the activity's id, and the runs whose plans changed in the changes applied (`plan-changed`).
        self._plans_due: List[_Node] = []
        self._plans: Dict[str, tuple] = {}
        self._plans_touched: Dict[str, None] = {}
        self._changes: Dict[str, str] = {}  # the line of the files each run changed, by its task id
        self._loader: Optional[_Loader] = None
        self._followers: Dict[str, Follower] = {}
        self._cut: Dict[str, None] = {}  # runs whose following the connection's loss cut off, to follow again
        self._wanted: Dict[str, None] = {}  # runs to follow once their page is in, in the order asked
        self._low: Optional[int] = None     # the oldest ordinal loaded
        self._pieces: List[_Piece] = []
        self._piece_tick = 0
        self._first = True
        self._closed = False  # closed since it was opened: nothing more is read or followed

    # Opening, following, closing.

    def open(self, engine, session_id: str):
        """Show a session: the newest page first, then older pieces read on a worker thread until it is whole."""
        self.close()
        self.store.remove_all()
        self._reset()  # open again
        self.engine = engine
        self.session = SessionReader(session_id)
        self.following = True
        self.jump_button.set_visible(False)
        self.stats['opened'] = time.perf_counter()
        self.stats['pieces'].clear()
        self._loader = _Loader(engine, session_id, self._piece_arrived).start()

    def follow(self, task_id: str) -> None:
        """Follow a run live, at its own place: a run in a page loaded or still to come is followed from what
        was read of it on the loader's thread, once its page is in; any other run is added at the end. A
        timeline closed follows nothing more (its session may be being deleted) until it is opened again."""
        if self.session is None or self._closed or task_id in self._followers:
            return
        if task_id not in self.session.runs and self._in_a_page_to_come(task_id):
            self._wanted[task_id] = None
            return
        self._wanted.pop(task_id, None)
        self._follow(task_id)

    def _in_a_page_to_come(self, task_id: str) -> bool:
        if self._loader is None:  # every page is in, or the loading failed
            return False
        if self._first:  # the first page will hold it if it is one of the newest
            return True
        get_run = getattr(self.engine, 'get_run', None)
        try:
            found = get_run({'taskId': task_id}) if get_run is not None else None
        except Exception:
            found = None
        return bool(found and self.session is not None and found.get('session_id') == self.session.session_id
                    and self._low is not None and found.get('ordinal', self._low) < self._low)

    def _follow(self, task_id: str) -> None:
        assert self.session is not None
        run = self.session.runs.get(task_id)
        if run is None:
            run, changes = self.session.add_run(task_id)
            self.apply(changes)

        def ended(state):
            self._followers.pop(task_id, None)
            if state == Follower.TRUNCATED:
                self._cut[task_id] = None
                # Cut off (the connection lost): what its owner offers for the run may no longer be answered.
                self.emit('run-changed', task_id)
        # The follower reads the stored events after the last one read, and feeds the reader on the main loop;
        # the reader tells `apply` of each change.
        follower = Follower(self.engine, task_id, reader=run, observer=self.apply, ended=ended, main_loop=True)
        self._followers[task_id] = follower
        try:
            follower.start()
        except EngineError as error:
            log.warning('The timeline cannot follow run %s: %s', task_id, error)
            follower.close()
            self._followers.pop(task_id, None)
            try:
                state = self.engine.get_task({'id': task_id})['status']['state']
            except Exception:
                state = None
            run.truncate(state)
        except Exception:
            follower.close()
            self._followers.pop(task_id, None)
            raise

    def rejoin(self) -> None:
        """Attached again after a lost connection: each run cut off as it was followed is followed again from the
        last event read (its subscription's `lastSeenSequence`), nothing read twice and nothing missed; one that
        ended meanwhile shows how it ended."""
        if self.session is None or self._closed:
            return
        cut, self._cut = list(self._cut), {}
        for task_id in cut:
            run = self.session.runs.get(task_id)
            if run is None or task_id in self._followers:
                continue
            self.apply(run.resume())
            self._try_follow(task_id)

    def _try_follow(self, task_id: str) -> None:
        if self._closed or task_id in self._followers:
            return
        try:
            self._follow(task_id)
        except Exception:
            log.exception('The timeline could not follow run %s', task_id)

    def close(self):
        """Stop loading and following. What is shown stays; nothing more arrives, and nothing more is followed
        until the timeline is opened again."""
        self._closed = True
        if self._loader is not None:
            loader, self._loader = self._loader, None
            loader.stop()
        for follower in list(self._followers.values()):
            follower.close()
        self._followers.clear()
        self._wanted.clear()
        self._pieces.clear()
        if self._piece_tick:
            self.remove_tick_callback(self._piece_tick)
            self._piece_tick = 0
        self._stop_going(None)
        if self._gone_source:
            GLib.source_remove(self._gone_source)
            self._gone_source = 0

    def followed(self, task_id: str) -> bool:
        """Whether a run is followed live now: not when it ended, or its following was cut off."""
        return task_id in self._followers

    @property
    def busy(self) -> bool:
        """Whether anything is still loading or followed."""
        return bool(self._loader is not None or self._followers or self._pieces or self._wanted)

    def _maybe_gone(self, *_args):
        if not self._gone_source:
            self._gone_source = GLib.idle_add(self._check_gone)

    def _check_gone(self):
        self._gone_source = 0
        root = self.get_root()
        if root is None or not root.get_realized():
            self.close()
        return GLib.SOURCE_REMOVE

    # Pages.

    def _piece_arrived(self, piece: _Piece) -> None:
        if piece.loader is not self._loader:  # from a loader stopped since
            return
        if piece.failed:  # what is shown stays; a run waiting for its page is followed at the end
            self._loader = None
            for task_id in list(self._wanted):
                del self._wanted[task_id]
                self._try_follow(task_id)
            return
        self._pieces.append(piece)
        if self.get_mapped():
            if not self._piece_tick:
                self._piece_tick = self.add_tick_callback(self._piece_frame)
        else:
            self._put_pieces()

    def _piece_frame(self, _widget, _clock):
        self._piece_tick = 0
        self._put_pieces(1)
        return GLib.SOURCE_REMOVE

    def _put_pieces(self, at_most: Optional[int] = None) -> None:
        """Put waiting pieces in at the top, one a frame when shown; the list view keeps the place."""
        while self._pieces and at_most != 0 and self.session is not None:
            piece = self._pieces.pop(0)
            began = time.perf_counter()
            self.apply(self.session.add_folded(piece.readers, piece.before))
            self.stats['pieces'].append({'runs': len(piece.readers), 'read': piece.read, 'fold': piece.fold,
                                         'insert': time.perf_counter() - began, 'rows': self.store.get_n_items()})
            last = piece.before is None
            if self._loader is not None:  # the next piece is read while this one's runs are followed
                if last:
                    self._loader = None
                else:
                    self._loader.taken()
            if piece.ordinals:
                low = min(piece.ordinals.values())
                self._low = low if self._low is None else min(self._low, low)
            first, self._first = self._first, False
            self._follow_from(piece)
            if first:
                self.stats['first_rows'] = time.perf_counter()
                self.go_to_end()
            if last:
                self.emit('loaded')
            if at_most is not None:
                at_most -= 1

    def _follow_from(self, piece: _Piece) -> None:
        """Follow the runs of a piece that have not ended, and those asked for; then any asked for that no
        page still to come holds, at the end."""
        assert self.session is not None
        live = hasattr(self.engine, 'subscribe_events')
        for reader in piece.readers:
            task_id = reader.task_id
            if task_id in self._wanted or (live and piece.states.get(task_id) not in rec.TERMINAL):
                self._wanted.pop(task_id, None)
                self._try_follow(task_id)
        for task_id in list(self._wanted):
            if task_id in self.session.runs or not self._in_a_page_to_come(task_id):
                del self._wanted[task_id]
                self._try_follow(task_id)

    # The reader's changes, applied to the model.

    def apply(self, changes: list):
        """Apply the reader's changes: each insertion one splice, each change one row's `changed`."""
        batch: Optional[list] = None  # [parent node, next place, position, rows]
        touched: Dict[str, None] = {}  # the runs changed by more than text, in order
        for change in changes:
            if isinstance(change, Added):
                parent = self._top if change.parent is None else self._nodes.get(change.parent)
                if parent is None:
                    continue
                if change.item['kind'] in _MARKED or change.item['kind'] in _ARRIVING:
                    task_id = change.item['fields'].get('taskId') if change.item['kind'] == rd.RUN else parent.task_id
                    if task_id:
                        touched[task_id] = None
                if batch is not None and batch[0] is parent and batch[1] == change.place:
                    node = self._graft(parent, change.place, change.item)
                    _rows_of(node, batch[3])
                    batch[1] += 1
                    continue
                self._flush(batch)
                position = self._after(parent, change.place)
                node = self._graft(parent, change.place, change.item)
                batch = [parent, change.place + 1, position, _rows_of(node)]
                continue
            self._flush(batch)
            batch = None
            if isinstance(change, Changed):
                found = self._nodes.get(change.id)
                if found is not None and found.task_id and (found.kind in _MARKED or (
                        found.kind == rd.MESSAGE and ('open' in change.fields or 'metadata' in change.fields)) or (
                        found.kind == rd.TOOL_CALL and 'state' in change.fields)):
                    touched[found.task_id] = None
                self._changed(change)
            else:
                self._removed(change)
        self._flush(batch)
        self._place_plans()
        planned, self._plans_touched = self._plans_touched, {}
        for task_id in touched:
            self.emit('run-changed', task_id)
        for task_id in planned:
            self.emit('plan-changed', task_id)

    def _flush(self, batch):
        if batch and batch[3]:
            self.store.splice(batch[2], 0, batch[3])

    def _position(self, row: Row) -> int:
        found, position = self.store.find(row)
        return position if found else self.store.get_n_items()

    def _after(self, node: _Node, index: int) -> int:
        """Where rows go that are put among `node`'s items at `index`: before the first row after them."""
        while node is not None:
            for sibling in node.children[index:]:
                row = _first(sibling)
                if row is not None:
                    return self._position(row)
            last = node.tail or node.foot
            if last is not None:
                return self._position(last)
            parent = node.parent
            if parent is None:
                break
            index = parent.children.index(node) + 1
            node = parent
        return self.store.get_n_items()

    def _graft(self, parent: _Node, place: int, item: dict) -> _Node:
        """The item and everything in it as nodes, with their rows made; not yet in the model."""
        kind = item['kind']
        fields = dict(item['fields'])
        task_id = fields.get('taskId') if kind == rd.RUN else parent.task_id
        depth = parent.depth + (1 if parent.kind in _GROUPS else 0)
        item_id: str = item['id']
        node = _Node(item_id, kind, parent, fields, task_id, depth)
        parent.children.insert(place, node)
        self._nodes[item_id] = node
        row_kind = _message_kind(fields) if kind == rd.MESSAGE else _ROW_OF.get(kind)
        if kind == rd.ACTIVITY and fields.get('activityType') in _PLAN_SHOWS:
            self._plans_touched[task_id or ''] = None  # the Plan panel draws it (WP-331)
        if kind == rd.ACTIVITY and reply_so_far(fields) is not None:
            row_kind = None  # drawn in its call's card
            self._reply_told(node)
        elif is_plan(fields) and kind == rd.ACTIVITY:
            row_kind = None  # drawn at the head of its agent's work, once the rows are in (`_place_plans`)
            self._plans_due.append(node)
            self._plans_touched[task_id or ''] = None
        elif kind == rd.CUSTOM and fields.get('name') == ev.PLAN_GIVEN:
            # The session's plan a run was given (WP-282), which the model alone reads: a line where it was not given all of it (WP-477).
            row_kind = row_kind if run_words.plan_short_words(fields) is not None else None
        elif kind == rd.CUSTOM and fields.get('name') in (ev.PROJECT_NOTE, ev.PROJECT_NEWS, ev.PROJECT_NOTES_LEFT, ev.PLAN_ANSWERED, ev.PLANNING_BEGUN,
                                                                ev.OWN_INSTRUCTIONS, ev.INSTRUCTIONS_NOT_KEPT, ev.TOOLS_OFF):
            # The answer to a run's plan's question and the mark that the run
            # began by planning (WP-285): the model's words and the run's own facts, no row of their own (the
            # question's row says the answer); nor has the person's own text for every agent (WP-373), nor instructions that
            # could not be kept, which What Is Sent says (WP-448), nor how many outside tools are switched off (WP-456),
            # nor yet the note of its project's plan, the news of it, nor that earlier ones are sent no more (WP-467).
            row_kind = None
        elif kind == rd.CUSTOM and fields.get('name') == ev.NOTES and not run_words.notes_read(fields.get('value')):
            row_kind = None  # no note to show
        elif kind == rd.CUSTOM and fields.get('name') == ev.STRETCH_MODEL and run_words.took_over_words(fields) is None:
            # The planner's model written as a run plans first (WP-289): each reply says its model; a note only where
            # the orchestrator's takes over.
            row_kind = None
        if row_kind is not None:
            node.row = Row(item_id, row_kind, task_id, fields, depth)
        for index, child in enumerate(item['children']):
            self._graft(node, index, child)
        if kind == rd.STRETCH:
            ending = _ending_fields(node, self._run_of(node))
            if ending is not None:
                node.tail = Row(f'end:{node.id}', ENDING, task_id, ending, depth)
                self._mark_ended(node, ending['reason'])
        elif kind == rd.RUN and fields.get('fault'):
            node.tail = Row(f'fault:{node.id}', FAULT, task_id, {'fault': fields['fault']}, depth)
            self._mark_ended(node, 'fault')
        elif kind == rd.RUN and fields.get('state') == rd.REJECTED and not node.children:
            node.tail = Row(f'end:{node.id}', ENDING, task_id, _refused(fields), depth)
        if kind == rd.RUN and self._changes.get(task_id or ''):
            node.foot = self._changes_row(node)
        return node

    def set_changes(self, task_id: str, words: str) -> None:
        """The line of the files a run changed, its last row, drawn, changed or taken away ('')."""
        if words == self._changes.get(task_id, ''):
            return
        self._changes[task_id] = words
        node = self._nodes.get(f'run:{task_id}')
        if node is None:
            return
        if node.foot is not None and words:
            node.foot.update({'words': words})
        elif node.foot is not None:
            self.store.remove(self._position(node.foot))
            node.foot = None
        elif words:
            place = node.parent.children.index(node) + 1 if node.parent is not None else 0
            position = self._after(node.parent, place) if node.parent is not None else self.store.get_n_items()
            node.foot = self._changes_row(node)
            self.store.insert(position, node.foot)

    def _changes_row(self, node: _Node) -> Row:
        return Row(f'changes:{node.id}', CHANGES, node.task_id, {'words': self._changes[node.task_id or '']}, node.depth)

    def _reply_told(self, node: _Node) -> None:
        """Give the reply a call is reading (`reply_so_far`), as the activity `node` tells it now, to the call's row."""
        found = reply_so_far(node.fields)
        call = self._nodes.get(f"{node.task_id}/{rd.TOOL_CALL}:{found.get('toolCallId')}") if found else None
        if call is not None and call.row is not None:
            call.row.update({'reply': found})

    def _mark_ended(self, node: _Node, reason: str) -> None:
        """Tell each row of the run that it ended without finishing (`ended`, the reason): what is still open
        in it will stay so, and draws as stopped. Rows of a stretch after this one are not told."""
        run = self._run_of(node) or node
        for row in _rows_of(run):
            if row.kind not in (ENDING, FAULT, CHANGES) and row.fields.get('ended') != reason:
                row.update({'ended': reason})

    def _unmark(self, node: _Node, reason: str) -> None:
        """Take back `_mark_ended`'s word from a run's rows: a run cut off and followed again."""
        for row in _rows_of(self._run_of(node) or node):
            if row.fields.get('ended') == reason:
                row.update({'ended': None})

    @staticmethod
    def _run_of(node: Optional[_Node]) -> Optional[_Node]:
        while node is not None and node.kind != rd.RUN:
            node = node.parent
        return node

    def _changed(self, change: Changed):
        node = self._nodes.get(change.id)
        if node is None:
            return
        if node.row is not None:
            node.row.update(change.fields)  # the row holds the node's own fields
        else:
            node.fields.update(change.fields)
        if node.kind == rd.ACTIVITY and node.fields.get('activityType') in _PLAN_SHOWS:
            self._plans_touched[node.task_id or ''] = None
        if node.kind == rd.ACTIVITY and reply_so_far(node.fields) is not None:
            self._reply_told(node)
        if node.kind == rd.ACTIVITY and is_plan(node.fields):
            self._plans_touched[node.task_id or ''] = None
            placed = self._plans.get(change.id)
            if not run_words.plan_steps(node.fields.get('content')):
                self._unplace(change.id)  # cleared (WP-282): no row, until a plan is written after it
            elif placed is not None:
                placed[0].update(change.fields)  # the plan as it stands now, in place of the one before
            elif node not in self._plans_due:
                self._plans_due.append(node)
        if node.kind == rd.STRETCH:
            ending = _ending_fields(node, self._run_of(node))
            self._close_with(node, ending, ENDING, 'end')
            if ending is not None:
                self._mark_ended(node, ending['reason'])
            elif 'truncated' in change.fields:
                self._unmark(node, 'truncated')  # followed again: what is open in it may go on
        elif node.kind == rd.RUN:
            if 'fault' in change.fields:
                fault = node.fields.get('fault')
                self._close_with(node, {'fault': fault} if fault else None, FAULT, 'fault')
                if fault:
                    self._mark_ended(node, 'fault')
            if change.fields.get('state') == rd.REJECTED and not node.children:
                self._close_with(node, _refused(node.fields), ENDING, 'end')
            if 'taskState' in change.fields:
                for stretch in node.children:
                    if stretch.tail is not None:
                        self._close_with(stretch, _ending_fields(stretch, node), ENDING, 'end')
        elif node.kind == rd.SESSION and change.fields.get('complete'):
            self.complete = True

    def _close_with(self, node: _Node, fields: Optional[dict], kind: str, prefix: str):
        """Give `node` its closing row, change it, or take it away, as `fields` says."""
        if fields is None:
            if node.tail is not None:
                self.store.remove(self._position(node.tail))
                node.tail = None
            return
        if node.tail is not None:
            if node.tail.fields != fields:
                node.tail.update(fields)
            return
        position = self._after(node, len(node.children)) if node.foot is None else self._position(node.foot)
        node.tail = Row(f'{prefix}:{node.id}', kind, node.task_id, fields, node.depth)
        self.store.insert(position, node.tail)

    def _removed(self, change):
        node = self._nodes.get(change.id)
        if node is None:
            return
        rows = _rows_of(node)
        if rows:
            self.store.splice(self._position(rows[0]), len(rows), [])
        node.parent.children.remove(node)
        stack = [node]
        while stack:
            gone = stack.pop()
            self._nodes.pop(gone.id, None)
            if gone in self._plans_due:
                self._plans_due.remove(gone)
            if gone.id is not None:
                self._unplace(gone.id)  # a plan's row stands after another item's: it goes with its activity
            stack.extend(gone.children)

    def _unplace(self, plan_id: str) -> None:
        """Take away the row of the plan whose activity's id is `plan_id`, where it has one."""
        placed = self._plans.pop(plan_id, None)
        if placed is None or placed[1].after is not placed[0]:
            return
        found, position = self.store.find(placed[0])
        if found:
            self.store.remove(position)
        placed[1].after = None

    def _place_plans(self) -> None:
        """Each agent's plan grafted since (WP-265), or written again after it was cleared, one row for it, at the
        head of its agent's work: after the first message of its agent in its run (the person's for the run's first
        agent, a sub-agent's task in its group); where there is none, in its own place. A plan with no steps has
        none."""
        due, self._plans_due = self._plans_due, []
        for node in due:
            if node.id is None or node.id in self._plans or self._nodes.get(node.id) is not node \
                    or not run_words.plan_steps(node.fields.get('content')):
                continue
            anchor = _plan_anchor(self._run_of(node), node.fields.get('owner'))
            holder = anchor if anchor is not None and anchor.after is None and anchor.row is not None else node
            row = Row(f'plan:{node.id}', PLAN, node.task_id, dict(node.fields), holder.depth)
            if holder is anchor and anchor.row is not None:
                position = self._position(anchor.row) + 1
            else:
                place = node.parent.children.index(node) if node.parent is not None else 0
                position = self._after(node.parent, place + 1) if node.parent is not None else \
                    self.store.get_n_items()
            holder.after = row
            self._plans[node.id] = (row, holder)
            self.store.insert(position, row)

    # Rows, recycled.

    def _setup(self, _factory, item):
        self.stats['setups'] += 1
        item.set_activatable(False)
        item.set_selectable(False)
        item.set_child(_Slot())

    def _widget_class(self, kind: str) -> type:
        return self.row_widgets.get(kind) or WIDGETS[kind]

    def _bind(self, _factory, item):
        self.stats['binds'] += 1
        row, slot = item.get_item(), item.get_child()
        widget = slot.widget
        made = self._widget_class(row.kind)
        if widget is None or type(widget) is not made:
            if widget is not None:
                slot.remove(widget)
                self._pool.setdefault(type(widget), []).append(widget)
            spare = self._pool.get(made)
            widget = spare.pop() if spare else made(self)
            slot.widget = widget
            slot.append(widget)
        widget.bind(row)
        self._bound[row] = slot

    def _unbind(self, _factory, item):
        slot = item.get_child()
        if slot.widget is not None:
            if slot.widget.row is not None:
                self._bound.pop(slot.widget.row, None)
            slot.widget.unbind()

    def _teardown(self, _factory, item):
        slot = item.get_child()
        if slot is not None and slot.widget is not None:
            widget, slot.widget = slot.widget, None
            widget.unbind()
            slot.remove(widget)
            self._pool.setdefault(type(widget), []).append(widget)

    def rows(self) -> list:
        """The rows shown, in order, as (id, kind)."""
        return [(row.id, row.kind) for row in self.shown]

    def _shows(self, row) -> bool:
        hide = self.hide
        if hide is None:
            return True
        try:
            return not hide(row)
        except Exception:
            log.exception('The timeline could not tell whether to show row %s', row.id)
            return True

    def refilter(self) -> None:
        """Ask `hide` again of every row, for what it reads that has changed; the view keeps its place."""
        if self._filter is not None:
            self._filter.changed(Gtk.FilterChange.DIFFERENT)

    def row_widget(self, row_id: str) -> Optional[RowWidget]:
        """The widget showing a row now, if it is bound."""
        for row, slot in self._bound.items():
            if row.id == row_id:
                return slot.widget
        return None

    def widgets(self) -> list:
        """Every row widget made: bound and spare."""
        bound = [slot.widget for slot in self._bound.values() if slot.widget is not None]
        return bound + [widget for spare in self._pool.values() for widget in spare]

    # Keeping the place, and going to the end.

    def go_to_end(self):
        """Follow the newest row again, and go to the end over the next frames."""
        self.following = True
        self.jump_button.set_visible(False)
        self._end_attempts = 0
        if self._end_tick or not self.shown.get_n_items():
            return
        if not self.list_view.get_mapped():
            self._end_wanted = True
            return
        self._end_tick = self.list_view.add_tick_callback(self._end_frame)
        self._end_clock = self.list_view.get_frame_clock()
        self._end_painted = self._end_clock.connect('after-paint', self._end_checked)
        self._left_at()

    @property
    def going_to_end(self) -> bool:
        return bool(self._end_tick)

    def _left_at(self) -> None:
        adjustment = self.scrolled.get_vadjustment()
        self._end_value, self._end_upper = adjustment.get_value(), adjustment.get_upper()

    def _stop_going(self, frames: Optional[int]) -> None:
        if self._end_tick:
            self.list_view.remove_tick_callback(self._end_tick)
            self._end_clock.disconnect(self._end_painted)
            self._end_tick, self._end_clock, self._end_painted = 0, None, 0
            self.stats['end_frames'].append(frames)

    def _list_mapped(self, _widget):
        if self._end_wanted:
            self._end_wanted = False
            self.go_to_end()
        if self._pieces and not self._piece_tick:
            self._piece_tick = self.add_tick_callback(self._piece_frame)

    def at_end(self) -> bool:
        """The adjustment is at its end and the last row is drawn with its bottom in the view."""
        adjustment = self.scrolled.get_vadjustment()
        page = adjustment.get_page_size()
        if not self.shown.get_n_items() or page <= 0:
            return False
        if adjustment.get_value() + page < adjustment.get_upper() - 1:
            return False
        slot = self._bound.get(self.shown.get_item(self.shown.get_n_items() - 1))
        if slot is None or not slot.get_mapped():
            return False
        found, point = slot.compute_point(self.scrolled, Graphene.Point())
        bottom = point.y + slot.get_height() + slot.get_margin_bottom()
        return found and 0 < bottom <= page + 1

    def _end_checked(self, _clock):
        # After each frame's layout and paint: the end may have been reached in it.
        if self.at_end():
            self._stop_going(self._end_attempts)

    def _end_frame(self, _widget, _clock):
        """One frame of going to the end: `scroll_to` while it can work (not before the first layout, not to a
        row taller than the view), then the adjustment, until the end holds or the frames run out (D16)."""
        if self.at_end():
            self._stop_going(self._end_attempts)
            return GLib.SOURCE_REMOVE
        if self._pressed:  # the person holds the view: it does not move under them
            return GLib.SOURCE_CONTINUE
        self._left_at()
        self._end_attempts += 1
        if self._end_attempts > END_FRAMES or not self.shown.get_n_items():
            log.warning('The timeline did not reach its end in %s frames', END_FRAMES)
            self._stop_going(None)
            return GLib.SOURCE_REMOVE
        last = self.shown.get_n_items() - 1
        adjustment = self.scrolled.get_vadjustment()
        slot = self._bound.get(self.shown.get_item(last))
        taller = slot is not None and slot.get_height() > adjustment.get_page_size()
        if self._end_attempts <= 2 and not taller:
            self.list_view.scroll_to(last, Gtk.ListScrollFlags.NONE, None)
        else:
            self.stats['end_by_adjustment'] += 1
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
            self._left_at()
        return GLib.SOURCE_CONTINUE

    # What the person does. Each stops going to the end before the view acts on it, so the move that follows
    # is judged by where it leaves the view: away from the end it stops following, at the end it follows again.

    def _wheel(self, _controller, _dx, dy):
        if dy < 0:
            self._stop_going(None)
        return False

    def relabel(self) -> None:
        """Draw the rows on screen again, for `labels` that now say something else; the others are drawn as
        they are bound."""
        for slot in self._bound.values():
            if slot.widget is not None:
                slot.widget.refresh()

    def show_row(self, row_id: str, focus: bool = False) -> bool:
        """Bring a row into view at the top, as a move of the person's: the view stops going to the end and
        following it; with `focus`, the row takes the keyboard focus too (a search's hit, read out where it is).
        False for a row not held (yet: an older page may hold it), or not shown."""
        for position in range(self.shown.get_n_items()):
            if self.shown.get_item(position).id == row_id:
                self._stop_going(None)
                self.following = False
                self._show_jump()  # not while the end is in view: once the view moves away, it is
                self.list_view.scroll_to(position, Gtk.ListScrollFlags.FOCUS if focus else Gtk.ListScrollFlags.NONE,
                                         None)
                return True
        return False

    def _key(self, _controller, keyval, _keycode, _state):
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if isinstance(focus, (Gtk.Text, Gtk.TextView)):  # typing in a question's entry, not moving the view
            return False
        if keyval in _UP_KEYS:  # the list view moves on its next layout: stop following now
            self._stop_going(None)
            self.following = False
            self._show_jump()
        elif keyval in _DOWN_KEYS:
            self._stop_going(None)
        return False

    def _event(self, controller, event):
        if event is None:  # some events reach Python with no object; the controller may still have it
            event = controller.get_current_event()
            if event is None:
                return False
        kind = event.get_event_type()
        if kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN):
            self._pressed = True
            self._stop_going(None)
        elif kind in (Gdk.EventType.BUTTON_RELEASE, Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL):
            self._pressed = False
        return False

    def _scrolled_to(self, adjustment):
        # The list view sets its adjustment with `configure`, which says `changed` before the value moves, and a
        # change while following starts going to the end. So while going, a move is the loop's or the list
        # view's own, unless the view is held down, or it moved up from where going left it with nothing
        # added or taken away: the person's, whatever device made it (the backstop for one not seen above).
        value, upper = adjustment.get_value(), adjustment.get_upper()
        if self._end_tick:
            moved_up = (self._end_value is not None and value < self._end_value - 1
                        and self._end_upper is not None and abs(upper - self._end_upper) < 0.5)
            if not (self._pressed or moved_up):
                return
            self._stop_going(None)
        self.following = value + adjustment.get_page_size() >= upper - SLACK
        self.jump_button.set_visible(not self.following)

    def _resized(self, _adjustment):
        if self.following and not self._end_tick and self.shown.get_n_items():
            self.go_to_end()
        elif not self.following:
            self._show_jump()  # rows came below the view, or went, with the view where the person left it

    def _show_jump(self) -> None:
        """Jump to latest, shown while the view does not follow the newest rows and its end is out of view: a move
        that leaves the end in view (a row shown in a session that fits) does not show it."""
        adjustment = self.scrolled.get_vadjustment()
        in_view = adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - SLACK
        self.jump_button.set_visible(not self.following and not in_view)
