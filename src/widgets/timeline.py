"""The timeline: a session's runs as one list, the newest part first, filled backwards, keeping its place.

A `Gtk.ListView` over a `Gio.ListStore` of `Row`s, fed by the reader's changes (`engine/reader.py`). The shared
view of chat, model-to-model conversation and, later, agent runs; the tab that owns it talks to the engine.

A row is one thing drawn in a stretch: a message, a reasoning block, a tool call, an interrupt, an activity;
a step or a subagent is a header row with its items as the rows after it, one level in; a stretch that was
stopped, failed or cut off ends with a row saying so, and a run the reader could not read with one more.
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
  draws the rows on screen again when what it reads has changed.
- Signals: `answer(task_id, interrupt_id, payload)` from an interrupt's buttons; `stop(task_id)`; `loaded()`
  once every page is in; `run-changed(task_id)` once for each run a batch of changes did more to than add text
  (a run, stretch, step or interrupt added or changed, a message, reasoning or tool call added, a message opened
  or ended, a tool call's state changed), for an owner's controls; and for a run whose following was cut off
  (its connection lost), which `followed(task_id)` no longer says is followed live.
  The timeline never calls the engine except to read and follow.
- `CompactToolRow`, for `row_widgets[TOOL]`: a call in one line (its title, a spinner while it runs, how it stands
  as `tool_state` says it), its result made when opened, and its approval's question and buttons on it, which
  answer through `answer`; what it shows comes from the owner's `labels` (see the class).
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

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango

from ..artifact_ids import URL_PREFIX
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.errors import EngineError
from ..engine.reader import Added, Changed, Follower, SessionReader
from ..markdown_view import MarkdownView
from .feedback import copy_text
from .json_view import code_view

log = logging.getLogger(__name__)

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
# Characters a model's or a server's text may hold that would change how the rest reads: controls but the newline
# and the tab, and the bidirectional embeddings, overrides and isolates. Each is shown as U+FFFD.
_UNSAFE = {code: '\ufffd' for code in [*range(0x00, 0x09), 0x0b, 0x0c, *range(0x0e, 0x20), *range(0x7f, 0xa0),
                                       *range(0x202a, 0x202f), *range(0x2066, 0x206a)]}

# Row kinds.
USER, ASSISTANT, REASONING, TOOL, STEP, SUBAGENT = 'user', 'assistant', 'reasoning', 'tool', 'step', 'subagent'
INTERRUPT, NOTE, ENDING, FAULT = 'interrupt', 'note', 'ending', 'fault'
_ROW_OF = {rd.REASONING: REASONING, rd.TOOL_CALL: TOOL, rd.STEP: STEP, rd.SUBAGENT: SUBAGENT,
           rd.INTERRUPT: INTERRUPT, rd.ACTIVITY: NOTE, rd.CUSTOM: NOTE}
_GROUPS = (rd.STEP, rd.SUBAGENT)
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
    """The timeline's copy of one reader item, enough to place rows: its own row, its children, a closing row."""
    __slots__ = ('id', 'kind', 'parent', 'children', 'fields', 'row', 'tail', 'task_id', 'depth')

    def __init__(self, item_id: Optional[str], kind: Optional[str], parent: Optional['_Node'], fields: dict,
                 task_id: Optional[str] = None, depth: int = 0) -> None:
        self.id, self.kind, self.parent, self.fields = item_id, kind, parent, fields
        self.children: list = []
        self.row: Optional[Row] = None
        self.tail: Optional[Row] = None
        self.task_id, self.depth = task_id, depth


def _first(node) -> Optional[Row]:
    if node.row is not None:
        return node.row
    for child in node.children:
        found = _first(child)
        if found is not None:
            return found
    return node.tail


def _rows_of(node, out=None) -> list:
    out = [] if out is None else out
    if node.row is not None:
        out.append(node.row)
    for child in node.children:
        _rows_of(child, out)
    if node.tail is not None:
        out.append(node.tail)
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


def plain(text: Any) -> str:
    """Text written by a model or a server, safe to set in a label: every control character but the newline and
    the tab, and every bidirectional override, shown as U+FFFD."""
    return str(text or '').translate(_UNSAFE)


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
        for widget in (self.header, self.view, self.footer, self.more, self.copy):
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
        shown = (self.row.id, fields.get('text') or '', bool(fields.get('open')) and not fields.get('ended'))
        if shown != self._text:
            self._text = shown
            self.view.update(shown[1], streaming=shown[2])
            _tighten(self.view)
        self.copy.set_visible(not shown[2] and bool(shown[1]))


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


class ToolRow(RowWidget):
    """A tool call: its name and state, its arguments collapsed (filled in while open), then its result."""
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
        for widget in (top, self.arguments, self.result):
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

    def draw(self, fields):
        name = fields.get('name') or ''
        self.name.set_text(name)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.state.set_text(_call_state(fields.get('state'), fields.get('ended')))
        expanded = self.row.ui.get('expanded', False)
        self.arguments.set_expanded(expanded)
        if expanded:
            self._show_arguments(fields)
        key = (self.row.id, fields.get('resultId'), fields.get('state'))
        if key != self._result_key:
            self._result_key = key
            _clear(self.result)
            if fields.get('state') == rd.CALL_ANSWERED:
                self.result.append(_caption(_('Result'), 'caption-heading'))
                self.result.append(self._render(name)(fields))
            self.result.set_visible(fields.get('state') == rd.CALL_ANSWERED)


def tool_state(fields: dict, working: bool = False) -> str:
    """The word for how a call stands, as its compact card says it: from its state, how its result says it ended
    (`ending` and `code`), and whether its run is working now (`working`: a call with no result is running only
    then; else it waits, or was left open when its run ended)."""
    state, ended = fields.get('state'), fields.get('ended')
    if state == rd.CALL_ANSWERED:
        ending = fields.get('ending')
        code = ((fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('code')
        if ending == ev.ENDED_ERROR:
            return _('Failed')
        if ending == ev.ENDED_CANCELLED:
            return _('Cancelled')
        if ending == ev.ENDED_INVALID:
            return _('Not run')
        if ending == ev.ENDED_REFUSED:
            if code == 'unanswered':
                return _('Not answered')
            return _('Not run') if code in ('rounds', 'ended', 'limit') else _('Refused')
        return _('Done')
    if ended:
        return _ended_word(ended)
    if state == rd.CALL_APPROVAL:
        return _('Waiting for approval')
    if state == rd.CALL_PENDING:
        return _('Awaiting manual tool results')
    return _('Running') if working else _('Waiting')


class CompactToolRow(RowWidget):
    """A tool call in its small form: one line with the tool's title, a spinner while it runs and the word for how
    it stands (`tool_state`); behind the line, opened as the person chooses and made only then, its arguments and
    its result. While it waits for approval: the question, the arguments in view (`arguments_text`: each value
    cut, the whole behind an arrow), and a button for each option offered, which answer through the timeline's
    `answer` signal and are all made insensitive at a press until the owner says they may be pressed again.

    What the owner's `labels` say of it: `title` (else the call's name), `working` (its run works now), `question`
    and `interruptId` (its approval), `options` (offered only while it can be answered here), `ready` (the buttons
    may be pressed), and, for a choice kept until the run's other questions have theirs, `choice` (the option
    marked, the others still there to change it) and `chosen` (words saying so); `note`, a line under the card. Every text is set as plain text,
    the model's and a server's cleaned (`plain`): nothing in them is markup, and nothing is opened."""
    KIND = TOOL

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                       accessible_role=Gtk.AccessibleRole.GROUP)
        self.card = card
        self.line = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner(visible=False)
        self.name = _caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = _caption('', 'dim-label')
        self.state.set_hexpand(False)
        for widget in (self.spinner, self.name, self.state):
            self.line.append(widget)
        self.expander = Gtk.Expander(visible=False)
        self.expander.connect('notify::expanded', self._toggled)
        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.expander.set_child(self.result)
        self.question = _label(visible=False)
        # The arguments while it asks: their short form in view, the whole behind an arrow when it was cut.
        self.arguments = _label(css_classes=['monospace'], visible=False)
        self.whole = Gtk.Expander(label=_('Arguments'), visible=False)
        self.whole.set_child(_label(css_classes=['monospace']))
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=6, homogeneous=False, visible=False)
        self.chosen = _label(css_classes=['dim-label'], visible=False)
        for widget in (self.line, self.expander, self.question, self.arguments, self.whole, self.actions,
                       self.chosen):
            card.append(widget)
        self.append(card)
        self.buttons: List[Gtk.Button] = []
        self._ids: List[str] = []
        self._in_expander = False
        self._shown: Optional[tuple] = None
        self._result_key: Optional[tuple] = None

    def _place(self, expandable: bool) -> None:
        """The line alone, or the line as the expander's label when there is a result to open."""
        if expandable == self._in_expander:
            return
        self._in_expander = expandable
        if expandable:
            self.card.remove(self.line)
            self.expander.set_label_widget(self.line)
        else:
            self.expander.set_label_widget(None)
            self.card.prepend(self.line)
        self.expander.set_visible(expandable)

    def _toggled(self, expander, _spec):
        if self.row is None:
            return
        self.row.ui['expanded'] = expander.get_expanded()
        self._show_result(self.row.fields)

    def _show_result(self, fields):
        opened = self.expander.get_expanded() and fields.get('state') == rd.CALL_ANSWERED
        key = (self.row.id, fields.get('resultId'), opened)
        if key == self._result_key:
            return
        self._result_key = key
        _clear(self.result)
        if opened:  # made the first time it is opened: most never are
            _short, whole, _cut_off = arguments_text(fields.get('arguments') or '')
            self.result.append(_caption(_('Arguments'), 'caption-heading'))
            self.result.append(_text(whole))
            self.result.append(_caption(_('Result'), 'caption-heading'))
            timeline = self.timeline
            render = (timeline.renderers.get(fields.get('name') or '') if timeline is not None else None) or default_result
            self.result.append(render(fields))

    def _answer(self, option_id):
        for button in self.buttons:
            button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('answer', row.task_id or '', self.said().get('interruptId') or '', {'optionId': option_id})

    def draw(self, fields):
        said = self.said()
        title = said.get('title') or fields.get('name') or ''
        self.name.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        working = bool(said.get('working'))
        word = tool_state(fields, working)
        self.state.set_text(word)
        running = working and fields.get('state') in (rd.CALL_OPEN, rd.CALL_ENDED) and not fields.get('ended')
        self.spinner.set_visible(running)
        self.spinner.set_spinning(running)
        answered = fields.get('state') == rd.CALL_ANSWERED
        self._place(answered)
        self.expander.set_expanded(answered and bool(self.row.ui.get('expanded')))
        self._show_result(fields)
        waiting = fields.get('state') == rd.CALL_APPROVAL and not fields.get('ended')
        question = plain(said.get('question')) if waiting else ''
        self.question.set_text(question)
        self.question.set_visible(bool(question))
        short, whole, cut_off = arguments_text(fields.get('arguments') or '') if waiting else ('', '', False)
        self.arguments.set_text(short)
        self.arguments.set_visible(bool(short))
        self.whole.get_child().set_text(whole if cut_off else '')
        self.whole.set_visible(cut_off)
        options = said.get('options') if waiting else None
        key = (self.row.id, json.dumps(options))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons, self._ids = [], []
            for option in options or ():
                button = Gtk.Button(label=option.get('name') or option.get('optionId') or '')
                if str(option.get('kind', '')).startswith('reject'):
                    button.add_css_class('destructive-action')
                button.connect('clicked', lambda _button, option_id=option.get('optionId'): self._answer(option_id))
                self.actions.append(button)
                self.buttons.append(button)
                self._ids.append(option.get('optionId'))
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        for button, option_id in zip(self.buttons, self._ids):
            button.set_sensitive(ready)
            mark(button, option_id == choice)
        self.actions.set_visible(bool(self.buttons))
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.footnote(said.get('note'))


def mark(button: Gtk.Button, chosen: bool) -> None:
    """Mark an option's button as the one chosen, to be sent with the rest, or not: a look and a pressed state, the
    button where it was."""
    if chosen:
        button.add_css_class('timeline-chosen')
    else:
        button.remove_css_class('timeline-chosen')
    button.update_state([Gtk.AccessibleState.PRESSED],
                        [Gtk.AccessibleTristate.TRUE if chosen else Gtk.AccessibleTristate.FALSE])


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


def _subagent_state(state: Optional[str], ended: Optional[str] = None) -> str:
    if ended and state in (rd.ACTIVE, rd.UNANNOUNCED):
        return _ended_word(ended)
    return {rd.ACTIVE: _('Running'), rd.UNANNOUNCED: _('Running'), rd.DONE: _('Done'), rd.FAILED: _('Failed'),
            rd.SUSPENDED: _('Paused')}.get(state or '', state or '')


class SubagentRow(RowWidget):
    """The heading of a subagent, with its state; its items follow, one level in."""
    KIND = SUBAGENT

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        top = Gtk.Box(spacing=12, accessible_role=Gtk.AccessibleRole.GROUP)
        self.top = top
        self.name = _caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = _caption('', 'dim-label')
        top.append(self.name)
        top.append(self.state)
        self.error = _label(css_classes=['error'])
        self.append(top)
        self.append(self.error)

    def draw(self, fields):
        name = fields.get('name') or fields.get('subagentRunId') or ''
        self.name.set_text(name)
        self.top.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.state.set_text(_subagent_state(fields.get('state'), fields.get('ended')))
        self.error.set_text(fields.get('error') or '')
        self.error.set_visible(bool(fields.get('error')))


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
                self._button(_('Stop'), self._stop)
        self.entry.set_visible(waiting and reason == ev.QUESTION and not options)
        self.actions.set_visible(waiting)
        self.answered.set_visible(not waiting)
        if not waiting:
            self.answered.set_text(self._how(fields, options))

    @staticmethod
    def _how(fields, options):
        if fields.get('state') != ev.RESOLVED:
            return _('Not answered')  # expired, cancelled, or its run ended first
        payload = fields.get('payload')
        if isinstance(payload, dict) and 'optionId' in payload:
            chosen = next((option.get('name') for option in options if option.get('optionId') == payload['optionId']),
                          payload['optionId'])
            said = payload.get('message')
            return _('Answered: {0}').format(chosen + (f' ({said})' if said else ''))
        if payload is None:
            return _('Answered: {0}').format(_('Continue'))
        return _('Answered: {0}').format(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False))


class NoteRow(RowWidget):
    """An activity or a custom event: its type and its content, shortened."""
    KIND = NOTE

    def __init__(self, timeline: 'Timeline') -> None:
        super().__init__(timeline)
        self.title = _caption('', 'caption-heading')
        self.content = _label(css_classes=['dim-label'], lines=6, ellipsize=Pango.EllipsizeMode.END)
        self.append(self.title)
        self.append(self.content)

    def draw(self, fields):
        self.title.set_text(fields.get('activityType') or fields.get('name') or '')
        self.content.set_text(_bounded_json(fields.get('content', fields.get('value')), RESULT_CHARS))


class EndingRow(RowWidget):
    """How a stretch ended when it did not simply finish: stopped, failed with its error and code, or cut off
    with the state the engine gave; a run refused before it began, with the refusal; or a run the reader could
    not read."""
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
        self.title.set_text(title)
        if fields.get('reason') in ('failed', 'rejected') or self.row.kind == FAULT:
            self.title.add_css_class('error')
        else:
            self.title.remove_css_class('error')
        text = '\n'.join(part for part in details if part)
        self.detail.set_text(text)
        self.detail.set_visible(bool(text))


WIDGETS = {cls.KIND: cls for cls in (UserRow, AssistantRow, ReasoningRow, ToolRow, StepRow, SubagentRow,
                                     InterruptRow, NoteRow, EndingRow)}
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
        'loaded': (GObject.SignalFlags.RUN_LAST, None, ()),
        'run-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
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
        for task_id in touched:
            self.emit('run-changed', task_id)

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
            if node.tail is not None:
                return self._position(node.tail)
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
        row_kind = (USER if fields.get('role') == 'user' else ASSISTANT) if kind == rd.MESSAGE else _ROW_OF.get(kind)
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
        return node

    def _mark_ended(self, node: _Node, reason: str) -> None:
        """Tell each row of the run that it ended without finishing (`ended`, the reason): what is still open
        in it will stay so, and draws as stopped. Rows of a stretch after this one are not told."""
        run = self._run_of(node) or node
        for row in _rows_of(run):
            if row.kind not in (ENDING, FAULT) and row.fields.get('ended') != reason:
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
        position = self._after(node, len(node.children))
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
            stack.extend(gone.children)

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
                self.jump_button.set_visible(True)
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
            self.jump_button.set_visible(True)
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
