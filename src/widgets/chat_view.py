"""A chat, or a tab of single responses: the session's turns on the shared timeline, and the editor under it.

Everything shown of a turn comes from its run's events: the timeline reads the session's log, follows a run that
works or waits, and draws each reply as a chat always drew it (`ChatReplyRow`: its host and model, the request,
the answer, its statistics, its sources and its tool round). A turn is sent with `engine.send`, stopped with
`engine.cancel_task`, and what a waiting run asks (a question of the executor's, a failed search, an outside server's
start, a tool round) is answered through `answering.Answering`, as the Agents tab answers, naming the generation it
was read at; each call is made on a worker. The checks that need no host are made here first, in the words and
order the chat always used; one that refuses leaves the draft as it is and stores nothing. A turn that never
reached its host (a check of the run's that failed, Keep Draft, a stop during the search) is left out of the
view, and its prompt and attachments come back to the composer. A turn another took the place of (a request that
named its messages in `supersedes`, as quick ask's Retry sends: `SessionReader.replaced`) is left out too, as a
model is no longer sent it; under the turn that replaced it a line says how many earlier versions there are and
opens them, read only (`earlier_versions`).

In a chat, each reply of a current turn has Run Again beside Copy Answer, and each question Edit: Run Again asks
the turn again (`chat_run.regenerate_params`), Edit puts the message in the composer, whose Send sends it
(`chat_run.edit_params`). Either replaces that turn and every turn after it, asked first on any turn but the last,
with the model and options the composer has, and either may be pressed only when a send could be made. While a
message is edited the draft the composer held is held aside: it is what is saved, and it comes back by Cancel or once
the edit is taken.

A chat is compacted (step 15, WP-338) by Compact… in the composer's menu, which asks the engine for a look
(`sessions/compact`, `dryRun`) and then the person (`compact_dialog`), or by Compact and Try Again on the notice of its
newest turn, refused as too long, which asks that turn again once the summary is written (`compact_and_try_again`), and
never otherwise. The compact is a run of its own and no turn: at work it is what Stop stops, and its one line is shown;
done, its rows are not, and the first turn still sent word for word has a marker above it, which opens to the summary
(`_marked`), while it is the summary in force: a turn it tells of that is replaced takes it away. Until a message is sent
the marker has Undo (WP-342, `compact_undo`), which takes the compact back for every later request, and the marker with it.

With Autocompact on (`chat.autocompact`, WP-339) Send asks the engine first whether the chat is to be compacted for the
new message, with what it alone knows of it (`_compact_first`), and what the composer held at that press is sent once that
run has ended, whether it wrote a summary or not (`_send_again`), or at once where there is nothing to win. A stop leaves
the composer as it is and sends nothing. Off, a line by the message, with Compact…, says that the next message would nearly fill the
context, where a look says that there is enough to compact (`_offer_changed`).

A chat's draft is the session's: the composer and the panel, and the results typed into a tool round, each saved
as it is typed. A tab of single responses (`mode='generate'`) keeps no session: it is deleted when the tab
closes, and one a crash left behind is deleted when the application starts next; its draft is its own, kept
under the tab's draft id as every draft is.
"""
from gettext import gettext as _, ngettext
import dataclasses
from functools import partial
import json
import logging
import uuid
from types import SimpleNamespace
from gi.repository import Adw, GLib, GObject, Gio, Gtk, Pango
from .. import chat_run, citations, fallbacks, generate_run, pdf_text, project_words, run_words
from ..agent import context as contexts
from ..agent.presets import PROJECT_PLANS
from ..artifact_ids import URL_PREFIX
from ..attached_text import is_text, is_text_type, origin, served_of
from ..attached_text import tokens as text_tokens
from ..attached_text import words as text_words
from ..bubbles import AiBubble
from ..context import estimate_context
from ..drafts import DraftController, as_held, attach, read_draft, read_image
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.artifacts import read_whole
from ..engine.connection import ConnectionClosed
from ..engine.errors import ProjectModelsError, SessionNotFoundError
from ..history import display_chat_title
from ..notifications import plain
from ..providers import ProviderError
from ..records import RequestSettings, ModelTarget
from ..sending import check_send, check_target, is_document, is_image
from ..sent_files import is_pdf_type
from ..settings_registry import ASSUMED_CONTEXT, CHAT_AUTOCOMPACT, DEFAULT_NEAR_FULL, NEAR_FULL
from ..structured import InvalidSchema
from ..tab import ChatEditor
from ..tool_calling import InvalidTools
from ..tools import host_search
from . import chatgpt, feedback
from .host_look import HostLook
from .. import project_models
from .project_button import ProjectButton
from .queued_run import QueuedRun, last_run
from . import timeline as tl
from .answering import Answering, compacting, newest
from .approval_card import ApprovalCard, CompactToolRow, chosen, executors, owners_picker, role_chosen, role_question
from .compact_dialog import CompactDialog, looked as compact_looked, nothing_words
from .compact_undo import CompactUndo, UndoButton
from .decision_images import load
from .earlier_versions import EarlierVersions, line_words
from .run_split import RUN_AREA_LEAST
from .server_button import ServerButton
from .server_prompts import ServerPrompts
from .skill_completion import SkillCompletion
from .server_question import ServerQuestionCard, server_chosen, server_question
from .source_views import SourcesView
from .tool_view import ToolCallsView, show_stored, tool_renderers

log = logging.getLogger(__name__)

# The side an attached image is shown at, at most, as the chat showed it.
IMAGE_SIDE = 200
# A failed search's own answer, for Adjust Sources: Keep Draft, then the sources are opened.
ADJUST = 'adjust'
# How long the context estimate waits after a keystroke before it is made again.
ESTIMATE_DELAY = 300


def _ours(fields):
    return (fields.get('metadata') or {}).get(ev.TUREEN) or {}


def _kept_list(value) -> list:
    """A list a record kept, or none where it kept something else in its place."""
    return value if isinstance(value, list) else []


def _ids_of(fields, is_type) -> set:
    """The artifacts a user message's parts name of the types `is_type` tells (a PDF's, a text's), by the type each part
    gives."""
    return {source['value'][len(URL_PREFIX):] for source in (part.get('source') for part in
            fields.get('parts') or () if isinstance(part, dict))
            if isinstance(source, dict) and is_type(source.get('mimeType'))
            and str(source.get('value')).startswith(URL_PREFIX)}


def file_chip(words, icon='x-office-document-symbolic', save=None):
    """An attachment shown by its kind and `words`: it is not drawn. `save()`, where given, saves it to a collection."""
    chip = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, css_classes=['card'])
    chip.append(Gtk.Image(icon_name=icon, margin_start=6, margin_top=6, margin_bottom=6))
    chip.append(Gtk.Label(label=words, margin_end=6, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=40,
                          lines=3, ellipsize=Pango.EllipsizeMode.END, tooltip_text=words))
    if save is not None:
        button = Gtk.Button(icon_name='folder-download-symbolic', tooltip_text=_('Save to Collection…'),
                            css_classes=['flat'], valign=Gtk.Align.CENTER)
        button.update_property([Gtk.AccessibleProperty.LABEL], [_('Save to Collection…')])
        button.connect('clicked', lambda _button: save())
        chip.append(button)
    return chip


def _file_names(attached, images, files):
    """The names of the files of the attachments a message is sent with, by their artifacts' ids: `files` has them by the
    base64 of each of `images`, where they are known; a text's is where it came from. They stay with the message; no
    model's host is sent a file's name."""
    return {artifact_id: files[image] for (artifact_id, _media), image in zip(attached, images) if files.get(image)}


def legacy_metadata(ours, round_=None):
    """A reply's end, as the bubble reads it: today's `response_metadata` by its names."""
    made = {'status': ours.get('status', 'complete'), 'error': ours.get('error'), 'metrics': ours.get('metrics'),
            'elapsed_seconds': ours.get('elapsedSeconds'), 'first_token_seconds': ours.get('firstTokenSeconds'),
            'validation': ours.get('validation'), 'history_images_omitted': ours.get('historyImagesOmitted'),
            'history_documents_omitted': ours.get('historyDocumentsOmitted'), 'citations': ours.get(citations.CITATIONS),
            'tool_round': ours.get('toolRound') or round_}
    return {key: value for key, value in made.items() if value is not None}


def not_asked(reader):
    """Whether a run ended before its host was asked (`chat_run.asked`, read from the reader's own items): a
    check that failed, Keep Draft, a stop during the search, a refusal, or a restart that closed a run which had
    begun no reply. Such a turn is no part of the conversation."""
    return not chat_run.asked(reader.root.fields, lambda: any(
        item.kind in (rd.MESSAGE, rd.REASONING) and item.fields.get('role') != 'user' for _s, item in _items(reader)))


def _items(reader):
    """A run's items in its stretches, in order: (stretch, item)."""
    for stretch in reader.root.children:
        for item in stretch.children:
            yield stretch, item


def _manual(item):
    """Whether an item is a call of the playground's, answered by hand: written with how it was checked."""
    return item.kind == rd.TOOL_CALL and item.fields.get('origin') != ev.ENGINE and 'check' in _ours(item.fields)


def _tureens(reader, item):
    """Whether an item is a call of Tureen's tools, which the executor runs: of a turn that switched some on, and
    not the engine's own (the search) or the playground's."""
    return (item.kind == rd.TOOL_CALL and item.fields.get('origin') != ev.ENGINE and 'check' not in _ours(item.fields)
            and bool(chat_run.tool_names_of(reader.root.fields.get('request') or {})))


def _call_id(item):
    return item.id.rpartition(rd.TOOL_CALL + ':')[2]


def _executors(item):
    return executors(item.fields)


def find_sent(engine, context, message_id):
    """The run a send whose answer was lost made, by its message's id, which no other message may have: (its task,
    its session's title) when its session's newest run holds it, else (None, None). On a worker; what the engine
    raises, other than a session there is not, is raised."""
    try:
        runs = engine.read_session({'contextId': context, 'limit': 1})['runs']
    except SessionNotFoundError:
        return None, None
    found = next((run for run in runs if message_id in json.dumps(run)), None)
    if found is None:
        return None, None
    made = engine.get_session({'contextId': context})
    return engine.get_task({'id': found['id'], 'historyLength': 0}), made['title'] if made else None


def earlier_line(row_widget, said):
    """The line under a turn that took the place of others (`said['earlier']`: how many, and what opens them), a
    flat button after everything the row shows; hidden on a row without one, as a widget is used again."""
    earlier = said.get('earlier')
    button = getattr(row_widget, 'earlier_button', None)
    if button is None:
        if not earlier:
            return
        button = Gtk.Button(css_classes=['flat'], halign=Gtk.Align.START)

        def clicked(_button):
            found = row_widget.said().get('earlier') if row_widget.row is not None else None
            if found:
                found[1]()
        button.connect('clicked', clicked)
        row_widget.earlier_button = button
        row_widget.append(button)
    last = row_widget.get_last_child()
    if last is not button:
        row_widget.reorder_child_after(button, last)
    if earlier:
        button.set_label(line_words(earlier[0]))
    button.set_visible(bool(earlier))


def offer(button, action):
    """A row's Run Again or Edit as the chat's tab offers it (`said['run_again']`, `said['edit']`: whether it may be
    pressed now, and what it does): shown and sensitive or not; hidden where nothing is offered, as in every view
    but a chat's own timeline."""
    button.set_visible(action is not None)
    button.set_sensitive(bool(action) and bool(action[0]))


def pressed(row_widget, name):
    """A row's Run Again or Edit pressed: what the tab offers for the row now, as the widget may have been bound to
    another row since it was drawn."""
    action = row_widget.said().get(name) if row_widget.row is not None else None
    if action and action[0]:
        action[1]()


class ChatUserRow(tl.RowWidget):
    """What was asked: its text, and its images as the chat showed them, read from their artifacts. In a chat's
    own timeline, Edit under it (`said['edit']`); above the first turn kept word for word after a compact, the marker
    that says so and opens to the summary (`said['marker']`, its record), with Undo while the compact can be undone
    (`said['undo']`)."""
    KIND = tl.USER

    def __init__(self, timeline):
        super().__init__(timeline)
        self.set_halign(Gtk.Align.END)
        self.bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.END, css_classes=['user-bubble'])
        self.images = Gtk.Box(spacing=6, halign=Gtk.Align.END, visible=False)
        self.label = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                               width_chars=tl.WIDTH_CHARS)
        self.bubble.append(self.images)
        self.bubble.append(self.label)
        self.append(self.bubble)
        self.edit_button = Gtk.Button(icon_name='document-edit-symbolic', tooltip_text=_('Edit'),
                                      css_classes=['flat'], halign=Gtk.Align.END, visible=False)
        self.edit_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Edit')])
        self.edit_button.connect('clicked', lambda _button: pressed(self, 'edit'))
        self.append(self.edit_button)
        self._shown = None
        self.marker = self.marker_words = self.marker_summary = self.marker_expander = None  # made when first needed
        self.marker_undo = None

    def _mark(self, value, undo):
        """The marker of the summary's record `value` above the question, or none, and what its Undo does (`undo`)."""
        if self.marker is None:
            if value is None:
                return
            self.marker = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=6,
                                  accessible_role=Gtk.AccessibleRole.GROUP)
            title = _('Earlier messages compacted')
            self.marker.update_property([Gtk.AccessibleProperty.LABEL], [title])
            self.marker_words = tl._label(css_classes=['dim-label'])
            self.marker_summary = tl._label()
            self.marker_expander = Gtk.Expander(label=_('Show the summary'), child=self.marker_summary)
            self.marker_expander.connect('notify::expanded', self._marker_toggled)
            self.marker_undo = UndoButton(self)
            for child in (Gtk.Separator(), tl._caption(title, 'caption-heading'), self.marker_words, self.marker_expander,
                          self.marker_undo, Gtk.Separator()):
                self.marker.append(child)
            self.prepend(self.marker)
        self.marker.set_visible(value is not None)
        self.set_halign(Gtk.Align.END if value is None else Gtk.Align.FILL)  # the marker is as wide as the chat
        if value is not None:
            self.marker_words.set_text(run_words.marker_words(value))
            self.marker_summary.set_text(tl.plain(value.get('text')))
            self.marker_expander.set_expanded(bool(self.row.ui.get('summary')))
            self.marker_undo.offer(undo)

    def _marker_toggled(self, expander, _spec):
        if self.row is not None:
            self.row.ui['summary'] = expander.get_expanded()

    def draw(self, fields):
        self.label.set_text(fields.get('text') or '')
        self.label.set_visible(bool(fields.get('text')))
        said = self.said()
        offer(self.edit_button, said.get('edit'))
        self._mark(said.get('marker'), said.get('undo'))
        earlier_line(self, said)
        artifacts = (self.row.id, tuple(fields.get('artifacts') or ()))
        if artifacts == self._shown:
            return
        self._shown = artifacts
        tl._clear(self.images)
        read, submit = said.get('read'), said.get('submit')
        # A PDF is shown by its kind alone, and a text by where it came from: neither is drawn.
        documents, texts = _ids_of(fields, is_pdf_type), served_of(fields.get('parts'), ev.TUREEN)
        for artifact_id in artifacts[1]:
            if artifact_id in documents:
                self.images.append(file_chip(_('PDF')))
                continue
            if artifact_id in texts:
                served, save = texts[artifact_id], said.get('save_text')
                self.images.append(file_chip(
                    plain(text_words(served)), 'text-x-generic-symbolic',
                    (lambda artifact_id=artifact_id, served=served: save(artifact_id, served))
                    if save is not None and served.server else None))
                continue
            picture = Gtk.Picture(content_fit=Gtk.ContentFit.SCALE_DOWN, can_shrink=True)
            picture.set_size_request(IMAGE_SIDE, IMAGE_SIDE)
            self.images.append(picture)
            if read is not None:
                load(artifact_id, lambda seen, picture=picture: picture.set_paintable(seen.texture if seen else None),
                     submit, lambda artifact_id=artifact_id: read(artifact_id))
        self.images.set_visible(bool(artifacts[1]))


class ChatReplyRow(tl.RowWidget):
    """A reply, as the chat's bubble draws it: "host (model)", the request's details, the answer (or its JSON),
    its probabilities, how it ended and its figures, the sources it was given and the round of calls it made."""
    KIND = tl.ASSISTANT

    def __init__(self, timeline):
        super().__init__(timeline)
        self.bubble = None
        self.round_view = None
        self._key = None
        self._kept = set()
        self._actions = {}

    def _build(self, said, key):
        if self.bubble is not None:
            self.remove(self.bubble)
        if self.round_view is not None:
            self.round_view.close_editor()
        self._key = key
        self.bubble = AiBubble(model_name=said.get('model'), output_format=said.get('format'),
                               host_name=said.get('host'))
        if said.get('details') is not None:
            self.bubble.set_api_details(said['details'])
        self.bubble.run_again_button.connect('clicked', lambda _button: pressed(self, 'run_again'))
        self.append(self.bubble)
        self.round_view, self._calls, self._actions = None, 0, {}
        self._drawn, self._probabilities, self._ended, self._sources = 0, 0, False, None
        self._first_probability = None
        self._kept = set()

    def draw(self, fields):
        said = self.said()
        key = (self.row.id, said.get('host'), said.get('model'), json.dumps(said.get('format')))
        if key != self._key:
            self._build(said, key)
        bubble = self.bubble
        text = fields.get('text') or ''
        if len(text) > self._drawn:
            bubble.append_text(text[self._drawn:])
            self._drawn = len(text)
        probabilities = fields.get('logprobs') or []
        if self._probabilities and probabilities and probabilities[0] != self._first_probability:
            # The end's whole list took the place of the pieces' (they were joined late): drawn again whole.
            bubble.active_logprobs_label.get_buffer().set_text('')
            self._probabilities = 0
        if len(probabilities) > self._probabilities:
            bubble.append_logprobs(probabilities[self._probabilities:])
            self._probabilities = len(probabilities)
            self._first_probability = probabilities[0]
        if said.get('sources') and not self._sources:
            self._sources = SourcesView(said['sources'], said.get('context'))
            bubble.bubble_box.append(self._sources)
        if self._sources:
            self._sources.show_cited(said.get('cited') or ())
        ours = _ours(fields)
        round_ = said.get('round')
        if ours.get('status') and not self._ended:
            found = tl.web_found(ours)
            if found is not None:  # what the host found as it searched the web, kept with the reply
                bubble.bubble_box.append(found)
            self._ended = True
            bubble.show_response_metadata(legacy_metadata(ours, round_ and round_['state']),
                                          said.get('show_stats', True))
        elif fields.get('ended') and not self._ended:
            # Its run ended with the reply open (a restart closed it): how, in the run's words.
            self._ended = True
            stopped = fields['ended'] == 'cancelled'
            bubble.show_response_metadata({'status': 'stopped' if stopped else 'failed',
                                           **({} if stopped else {'error': said.get('error')})},
                                          said.get('show_stats', True))
        shown = round_ or (ours.get('toolRound') if self._ended else None)
        if shown and self.round_view is not None and self._calls != len(shown['calls']):
            # Drawn while its calls were still coming: drawn again with them all.
            self.round_view.close_editor()
            bubble.bubble_box.remove(self.round_view)
            self.round_view = None
        if shown and self.round_view is None:
            self._calls = len(shown['calls'])
            # Its buttons ask the tab as they are pressed: the round may be drawn from the reply's end before
            # its calls are read, when there is nothing yet to answer.
            self.round_view = ToolCallsView(shown['calls'], shown['validation'],
                                            lambda *args: self._round_action('save_result', *args),
                                            lambda: self._round_action('continue_round'),
                                            lambda: self._round_action('cancel_round'))
            view = self.round_view
            for button in view.buttons:  # after the view opens its editor: the tab is told
                button.connect_after('clicked', lambda *args, view=view: view.dialog is not None
                                     and self._round_action('editing', view))
            bubble.bubble_box.append(self.round_view)
        self.footnote(said.get('note'))
        self.show_refused(said.get('refused'))  # the bubble shows the host's own words, as of any failure
        if said.get('refused'):
            again = said.get('compact_again')
            self.refused.get_last_child().offer_compact(None if again is None else bool(again[0]),
                                                        lambda: pressed(self, 'compact_again'))
        if said.get('save_result') is not None:
            self._actions = {name: said[name] for name in ('save_result', 'continue_round', 'cancel_round', 'editing')}
        if self.round_view is not None and shown:
            self.round_view.update(shown['state'], shown.get('results') or [None] * len(shown['calls']),
                                   bool(shown.get('editable')), answerer=said.get('model'))
        offer(bubble.run_again_button, said.get('run_again'))
        keep_expanders(self, self.bubble)
        earlier_line(self, said)

    def _round_action(self, name, *args):
        # The round's actions name its run and calls: a dialog left open while this widget let go of its row
        # still answers that round.
        action = (self.said().get(name) if self.row is not None else None) or self._actions.get(name)
        if action is not None:
            action(*args)


def keep_expanders(row_widget, bubble):
    """Open or close each of a reply's expanders (its request's details, statistics, probabilities, sources) as
    the person left it, from the row's own state, and keep it there as they change it: a recycled widget shows
    each row as it was, and lends none of its own."""
    found = [('details', bubble.api_expander), ('thinking', bubble.thinking_expander)]
    child = bubble.bubble_box.get_first_child()
    while child is not None:
        if isinstance(child, SourcesView):
            found.append(('sources', child))
        elif isinstance(child, Gtk.Expander):
            found.append(('stats' if child.get_child() is getattr(bubble, '_stats_label', None) else 'logprobs', child))
        child = child.get_next_sibling()
    for name, expander in found:
        if id(expander) in row_widget._kept:
            continue
        row_widget._kept.add(id(expander))
        expander.set_expanded(bool(row_widget.row.ui.get(name)))

        def changed(expander, _spec, name=name):
            if row_widget.row is not None and row_widget.bubble is bubble:
                row_widget.row.ui[name] = expander.get_expanded()
        expander.connect('notify::expanded', changed)


class ChatEndingRow(tl.EndingRow):
    """How a stretch ended. One whose host was asked and that ended, stopped or failed, before it said anything
    is drawn as the chat drew it: a reply with its host and model, its request's details, how it ended and how
    long it took. Any other ending as the timeline draws it."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.bubble = None
        self._key = None
        self._kept = set()

    def draw(self, fields):
        said = self.said()
        reply = said.get('reply')
        self.title.set_visible(reply is None)
        if reply is None:
            if self.bubble is not None:
                self.remove(self.bubble)
                self.bubble, self._key = None, None
            super().draw(fields)
            return
        self.detail.set_visible(False)
        key = (self.row.id, said.get('host'), said.get('model'), json.dumps(reply))
        if key != self._key:
            if self.bubble is not None:
                self.remove(self.bubble)
            self._key, self._kept = key, set()
            self.bubble = AiBubble(model_name=said.get('model'), output_format=said.get('format'),
                                   host_name=said.get('host'))
            if said.get('details') is not None:
                self.bubble.set_api_details(said['details'])
            self.bubble.show_response_metadata(reply, said.get('show_stats', True))
            self.bubble.run_again_button.connect('clicked', lambda _button: pressed(self, 'run_again'))
            self.append(self.bubble)
        offer(self.bubble.run_again_button, said.get('run_again'))
        keep_expanders(self, self.bubble)


class SearchQuestionRow(tl.InterruptRow):
    """A failed search: why, and the four choices the chat's dialog gave. Retry, Send Without Knowledge and Keep
    Draft answer the run; Adjust Sources answers it as Keep Draft, and the sources are opened.

    A question of the executor's is drawn here too, as its own line (`_draw_options`): the limit of a run's tool
    calls (`tureen:limit`), and an approval whose call has no card. Its words, cleaned, and a button for each of
    its options, made insensitive at a press until the owner says they may be pressed again; a choice kept until
    the run's other questions have theirs is marked, the other buttons left to change it; once answered, how. A role's
    question (`role_question`) is the approval card's large form, with its picker of a model; an outside server's
    question (`server_question`) its own card, the server's form to fill in."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.large = None  # made for a role's question
        self.server = None  # made for a server's question

    def _server(self, fields):
        """An outside server's question, drawn as its own card."""
        if self.server is None:
            self.server = ServerQuestionCard(self._send, self._stop)
            self.append(self.server)
        self.card.set_visible(False)
        if self.large is not None:
            self.large.set_visible(False)
        self.server.set_visible(True)
        self.server.draw(fields, self.said())
        self.footnote(self.said().get('note'))

    def _role(self, fields):
        """A role's question, drawn as the large card."""
        if self.large is None:
            self.large = ApprovalCard(lambda option_id: self._send({'optionId': option_id}), self._stop, self._send,
                                      self._picker)
            self.append(self.large)
        self.card.set_visible(False)
        self.large.set_visible(True)
        self.large.draw(fields, None, self.said())
        self.footnote(self.said().get('note'))

    def _picker(self, kind, role, interrupt_id):
        return owners_picker(self.timeline, kind, role, interrupt_id)

    def _choose(self, option_id):
        for button in self.buttons:
            button.set_sensitive(False)  # at once; the owner says when they may be pressed again
        self._send({'optionId': option_id})

    def _draw_options(self, fields):
        said = self.said()
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        title = (_('Limit reached') if fields.get('reason') == ev.LIMIT else _('Question')
                 if fields.get('reason') == ev.QUESTION else _('Approval needed'))
        self.title.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        words = tl.plain(fields.get('message'))
        self.message.set_text(words)
        self.message.set_visible(bool(words))
        self.entry.set_visible(False)
        options = fields.get('options') or []
        offered = waiting and said.get('offered', True)
        key = (self.row.id, offered, json.dumps(options))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons = []
            for option in options if offered else ():
                self._button(option.get('name') or option.get('optionId'),
                             lambda option_id=option.get('optionId'): self._choose(option_id),
                             *(('destructive-action',) if str(option.get('kind', '')).startswith('reject') else ()))
        ready = bool(said.get('ready'))
        for button, option in zip(self.buttons, options):
            button.set_sensitive(ready)
            tl.mark(button, waiting and option.get('optionId') == said.get('choice'))
        self.actions.set_visible(bool(self.buttons))
        if waiting:
            self.answered.set_text(said.get('chosen') or '')
            self.answered.set_visible(bool(said.get('chosen')))
        else:
            self.answered.set_text(tl.answered_words(fields, options))
            self.answered.set_visible(True)
        self.footnote(said.get('note'))

    def draw(self, fields):
        if server_question(fields):
            self._server(fields)
            return
        if self.server is not None:
            self.server.set_visible(False)
        if role_question(fields):
            self._role(fields)
            return
        self.card.set_visible(True)
        if self.large is not None:
            self.large.set_visible(False)
        if executors(fields) or tl.server_start(fields):
            self._draw_options(fields)
            return
        self.footnote(None)
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        title = _('Could Not Retrieve Sources')
        self.title.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.message.set_text(fields.get('message') or '')
        self.message.set_visible(bool(fields.get('message')))
        self.entry.set_visible(False)
        options = fields.get('options') or []
        key = (self.row.id, waiting)
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons = []
            if waiting:
                for choice, label, classes in ((ADJUST, _('Adjust Sources'), ()),
                                               (chat_run.RETRY, _('Retry'), ()),
                                               (chat_run.WITHOUT, _('Send Without Knowledge'), ()),
                                               (chat_run.KEEP, _('Keep Draft'), ('suggested-action',))):
                    self._button(label, lambda choice=choice: self._send({'optionId': choice}), *classes)
        # Its choices are offered once the view has read the run as it waits (an answer names that reading).
        ready = bool(self.said().get('ready'))
        for button in self.buttons:
            button.set_sensitive(ready)
        self.actions.set_visible(waiting)
        self.answered.set_visible(not waiting)
        if not waiting:
            self.answered.set_text(tl.answered_words(fields, options))


class ChatTab(Gtk.Box):
    """A chat (`mode='chat'`) or a tab of single responses (`mode='generate'`)."""
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None, mode='chat', discover_models=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.context, self.engine, self.mode = context, engine, mode
        chat = mode == 'chat'
        # A chat's session is the sidebar's; a tab of single responses keeps its own, to delete.
        # A draft opened alone (its session is gone) is a new chat's, as before, and saved under no session.
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved and chat else None, deleted=False)
        self.session_id = saved['id'] if saved else None
        self.title = display_chat_title(saved['title']) if saved else (_('New Chat') if chat else _('New Response'))
        self.closing = self._disposed = self._close_saving = self._shutting_down = False
        self._close_callback = None
        self._discard_on_close = False
        self.loading = saved is not None
        # The send being prepared, from Send until the engine has the run; the newest run and its state.
        self.sending = None
        self.task_id = None
        self.state = None
        self.error = ''
        self._writing = False  # whether the message had the keyboard's focus as it was sent (`_changed`)
        # A send whose answer the lost connection took: found once attached again (`rejoin`), and no other sent
        # meanwhile, which could make a second turn of it.
        self._unanswered = None
        # A stop asked.
        self._stopping = False
        self._deleting = None
        # Runs seen working or waiting here, whose turn comes back to the composer if their host was never asked.
        self._live = set()
        self._given = set()
        # The newest run given back, as the session's draft keeps it: given back once, though the tab that
        # should have closed first (a crash, a quit, a close during the search); and whether that draft is read.
        self._given_back = None
        self._project_given = None
        self._draft_read = saved is None
        self._searching = False
        # The newest run waits for its tool round's results: Send is no Stop then, as before.
        self._round_waits = False
        self._history_images = False
        self._panel_set = False
        self._estimate_source = 0
        self._estimating = 0
        # The results typed into the waiting round, by call id, and the run they answer.
        self.tool_results = {}
        self.results_task = None
        # Each host's (name, address), by id, read on a worker once a run names it; each run's request details.
        self._hosts = {}
        self._hosts_asked = set()
        self._result_editor = None  # the round view whose result editor is open
        self._details = {}
        self._found_sources = {}
        self._open_cards = set()
        self._found = None
        self._estimated = None
        # The context size the person gave the composer's model, for the estimate: (host id, model) and the size, None
        # until it is read (`_read_size`) and where none is given. The context assumed where nobody says
        # (`agent.assumed_context`), None until it is read (`_read_assumed`), and the percent of the context from which
        # the estimate warns (`agent.near_full_share`), read with it.
        self._size_of, self._size = None, None
        # The models the host may ask in its place (`fallbacks.Fallback`), read with the size: a draft is measured by the
        # smallest context among them.
        self._others: tuple = ()
        self._assumed, self._near = None, DEFAULT_NEAR_FULL
        # Whether the chat has Autocompact on, None until it is read (`_read_assumed`). For the line that offers Compact…: its
        # timer and the count of what was asked for it; the messages the next one follows, as last read, None since a run
        # changed; and what the engine's look said, with what it was asked of.
        self._autocompact: bool | None = None
        self._offer_source = self._offering = 0
        self._history = self._look = None
        self._hidden_replies = set()
        # The runs another took the place of, as `_run_changed` last read them (`SessionReader.replaced`), and each
        # run that took the place of others with those it stands for (`SessionReader.earlier`): what each row is
        # judged by, read once per change of a run, never per row; emptied as the timeline opens a session
        # (`_open_timeline`). The dialog of earlier versions open.
        self._replaced: dict = {}
        self._replacing: dict = {}
        self.earlier_dialog = None
        # The compact (WP-338): whether the engine is asked for a look or to compact; the dialog; the compact followed
        # and the refused turn asked again after it (`compact_and_try_again`), its id, or the message it was made for
        # (`_compact_first`), and that one once the compact has ended, until a turn may be asked (`_send_again`). As `_read_turns` last read the session: its last turn
        # whose host was asked, and (the first turn kept, the summary's record, its compact) of the one in force; and what can be
        # undone (WP-342).
        self._compact_asking = False
        self.compact_dialog = None
        self._again_after = self._again = None
        self._turn, self._marked = None, None
        self.compact_undo = CompactUndo(self, self._may_replace)
        # Run Again and Edit (`run_again`, `edit_message`): the edit in the composer, with the draft held aside
        # while it is there (`_edit`); the question asked before turns are replaced; whether a turn may be replaced
        # now, as the rows were last drawn.
        self._edit = None
        self.replace_question = None
        self._replace_drawn = None

        renderers = tool_renderers(lambda artifact_id: read_image(self.engine, artifact_id), self._submit,
                                   lambda host_id: (self.context.directory.host(host_id) or {}).get('name'))
        self.timeline = tl.Timeline(renderers=renderers, labels=self._labels, hide=self._hidden, vexpand=True,
                                    visible=False,
                                    row_widgets={tl.USER: ChatUserRow, tl.ASSISTANT: ChatReplyRow,
                                                 tl.TOOL: CompactToolRow, tl.INTERRUPT: SearchQuestionRow,
                                                 tl.ENDING: ChatEndingRow})
        self.timeline.connect('run-changed', lambda _timeline, task_id: self._run_changed(task_id))
        self.timeline.connect('loaded', lambda *args: self._loaded())
        self.stored_dialog = None
        self.timeline.connect('open-stored', lambda timeline, name, artifact_id: show_stored(
            timeline, name, artifact_id, lambda found: read_image(self.engine, found), self._submit,
            lambda dialog: setattr(self, 'stored_dialog', dialog)))
        self.timeline.connect('open-server', tl.open_server)
        # What the newest run asks, answered from its cards and the tool round (`answering`); one answer at a time,
        # none once the tab closes or the application quits, nor while the run is not followed (its connection lost).
        self.answers = Answering(
            engine, context.directory, self.timeline, self._call, session=lambda: self.strategy.chat_id, profile='tab',
            closing=lambda: self.closing,
            blocked=lambda: self.closing or self._shutting_down or not self.timeline.followed(self.task_id),
            gone=lambda: self._disposed, said=self._said, refresh=self._refresh,
            cancel=lambda task_id: self._call(lambda: self.engine.cancel_task({'id': task_id})),
            ask=lambda params, error, done, over: self.project.giving.ask_answer(params, error, done, over))
        self.timeline.connect('answer', lambda _timeline, task_id, interrupt_id, payload:
                              self._card_answered(task_id, interrupt_id, payload))
        self.timeline.connect('stop', lambda *args: self.stop())
        # An outside server's start for a turn, cancelled alone (`runs/stopSubagent`).
        self.timeline.connect('stop-subagent', lambda _timeline, task_id, subagent: self._call(
            lambda: self.engine.stop_subagent({'taskId': task_id, 'subagentRunId': subagent})))
        self.empty = Adw.StatusPage(
            title=_('Start a Conversation'), icon_name='tureen-chats-symbolic', css_classes=['compact'], vexpand=True,
            description=_('Choose a model and enter a message. Select knowledge collections to ask questions about your documents.'))
        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                margin_start=12, margin_end=12, visible=False, css_classes=['error'])
        # While a message is edited in the composer it says so, by it, with Cancel, which puts back the draft.
        self.editing_bar = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_bottom=6, visible=False)
        self.editing_label = Gtk.Label(
            label=_('Editing a message. Send replaces its turn and every turn after it.'), wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, hexpand=True)
        self.cancel_edit_button = Gtk.Button(label=_('Cancel'), valign=Gtk.Align.CENTER)
        self.cancel_edit_button.connect('clicked', lambda *args: self.cancel_edit())
        self.editing_bar.append(self.editing_label)
        self.editing_bar.append(self.cancel_edit_button)
        self.host_look = HostLook(self)
        self.editor = ChatEditor(context, mode, discover_models=discover_models, look=self.host_look)
        self.chat_input, self.options_panel = self.editor.chat_input, self.editor.options_panel
        self.knowledge_control = self.editor.knowledge_control
        self.discard_button, self.compact_button = self.editor.discard_button, self.editor.compact_button
        for button in (self.compact_button, self.editor.offer_button):
            button.set_visible(chat)
        # The conversation, and under it the editor, whose handle parts them; a chat reopened begins with the editor's
        # pages folded away, a new one or a draft with them open.
        self.plan_use = chatgpt.Questions(self, context.directory)
        self.queued = QueuedRun(engine, context.services.control.submit, lambda: last_run(self.timeline.session),
                                lambda: self.session_id, margin_start=12, margin_end=12)
        self.editor.lines.append(self.editing_bar)
        self.timeline.set_size_request(-1, RUN_AREA_LEAST)
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for child in (self.empty, self.timeline, self.notice, self.queued, self.plan_use.using):
            top.append(child)
        self.editor.fold(saved is not None)
        self.append(self.editor.place_under(top))
        self.draft = DraftController(engine, mode, self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=self.strategy.chat_id)
        self.editor.draft = self.draft
        # Which project the chat is in, first in the model's row. A single response is in none, as the history keeps none.
        self.project = ProjectButton(self, saved)
        self.project.set_visible(chat)
        self.editor.row.prepend(self.project)
        self.editor.lines.append(self.project.giving.note)
        self.project.giving.watch(self.options_panel, self.chat_input)
        if chat:
            self.project.giving.entry = self.editor.defaults_button
            self.project.draw()
        self.editor.defaults_button.connect('clicked', lambda *_args: self.project.giving.save())
        self.editor.estimate = self._estimate
        # Attach from a Server (WP-367): a chat's message takes attachments.
        self.from_server = ServerButton(
            self.chat_input, context.directory, engine,
            save=lambda found: self._save_resource(found.kind, found.data, found.served)) if chat else None
        if chat:
            self.chat_input.save_text = lambda data, served: self._save_resource('text', data, served)
        # Whether a message’s text is being read for Save to Collection…
        self._reading_text = False
        # The prompts of those servers, offered as `/` begins the message (WP-368).
        self.completion = SkillCompletion(self.chat_input.entry, prompts=ServerPrompts(
            self.chat_input, self.from_server, context.directory, engine, attaches=True)) if chat else None
        self.chat_input.entry.connect('changed', self._typed)
        self.chat_input.connect('attachments-ready', lambda *args: self._changed())
        self.chat_input.connect('attachments-pending', lambda *args: self._changed())  # Run Again and Edit off
        self.chat_input.connect('capabilities-changed', self._model_changed)
        self.chat_input.model_dropdown.connect('notify::selected', self._model_changed)
        self.connect('map', lambda *args: (self._read_size(), self._read_assumed()))  # a command may have changed them
        self._sizes_heard = context.directory.connect(
            'model_settings', lambda host, model: self._read_size()
            if self._size_of and host == self._size_of[0]
            and model in (self._size_of[1], *(each.model for each in self._others)) else None)
        self._assumed_heard = context.directory.connect(
            'settings', lambda keys: self._read_assumed()
            if {ASSUMED_CONTEXT, NEAR_FULL, CHAT_AUTOCOMPACT} & set(keys) else None)
        self._read_assumed()
        self.chat_input.send_button.connect('clicked', self.send_or_stop)
        self.chat_input.entry.connect('activate', self.send)
        self.discard_button.connect('clicked', self.discard_draft)
        for button in (self.compact_button, self.editor.offer_button):
            button.connect('clicked', self.compact)
        # Count Exactly (`count_exactly`): whether a count is on its way, and the draft counted, as `_draft_state` says it:
        # another has the estimate again.
        self._counting, self._counted_at = False, None
        self.editor.count_button.connect('clicked', self.count_exactly)
        if draft:
            self.restore_draft(draft)
        elif chat and not saved:
            self.editor.start_tools()  # the web on (WP-379); the draft hears nothing of it
        if saved:
            self.timeline.set_visible(True)
            self._open_timeline(saved['id'])
            revision = self.draft.revision

            def fetch():
                try:
                    found = read_draft(engine, saved['id'])
                except Exception:
                    found = None
                GLib.idle_add(fetched, found)

            def fetched(found):
                # Read off the main loop: what was typed meanwhile is more recent, and kept.
                if self._disposed:
                    return False
                if found and self.draft.revision == revision and not self.draft.dirty:
                    self.restore_draft(found)
                elif found:
                    self._given_back = self._given_back or (found.get('settings') or {}).get('given_back')
                self._draft_read = True
                self._drop_ended_results()
                self._give_back_left()
                return False
            self._submit(fetch)
        self._changed()

    # What the window reads.

    @property
    def request(self):
        """The turn being sent, or working; a closed tab's run, or one working as the application quits, is the
        engine's, no longer the tab's. A tab of single responses deleting its session as it quits waits for it."""
        if self.closing or self._shutting_down:
            return self.sending or self._deleting
        return self.sending or (self.task_id if self.state in (rd.NEW, rd.WORKING) else None)

    @property
    def waiting(self):
        return self.state in (rd.WAITING, rd.PENDING) and self.task_id is not None

    # The draft.

    def read_draft(self):
        value = self.editor.read_draft()
        if self._edit is not None:
            # A message being edited is never the draft: the draft held aside is what is kept, as it was.
            value['text'], value['images'] = self._edit.text, list(self._edit.images)
        if self.tool_results and self.results_task:
            value['settings']['tool_results'] = {'task': self.results_task, 'results': dict(self.tool_results)}
        if self._given_back:
            value['settings']['given_back'] = self._given_back
        if self._project_given is not None and self.strategy.chat_id is None:
            value['settings'][project_words.FIELD] = self._project_given
        return value

    def restore_draft(self, draft):
        if self.sending or self._edit is not None:
            return
        self.draft.restoring = True
        try:
            self.editor.restore_draft(draft)
            self.draft.restored(draft)
            kept = draft.get('settings', {}).get('tool_results') or {}
            self.results_task, self.tool_results = kept.get('task'), dict(kept.get('results') or {})
            self._given_back = draft.get('settings', {}).get('given_back') or self._given_back
            given = draft.get('settings', {}).get(project_words.FIELD)
            self._project_given = given if project_words.reads(given) else None
        finally:
            self.draft.restoring = False
        self._panel_set = True  # the draft's settings, not the last turn's
        self._drop_ended_results()
        self.timeline.relabel()
        self._changed()

    # A project's defaults (`project_defaults`). `_project_given`, the instructions taken from it, `{project, text}`.

    def take_project(self, given, _untouched):
        """The project's model chosen, and its instructions the chat's system prompt, its own from here on."""
        restoring, self.draft.restoring = self.draft.restoring, True
        try:
            if given.model is not None:
                self.editor.choose(given.model.host_id, given.model.model)
            if given.instructions is not None:
                self.options_panel.system_prompt_entry.set_text(given.instructions['text'])
                self._project_given = given.instructions
        finally:
            self.draft.restoring = restoring
        self.draft.took()

    def leave_project(self):
        """The project's instructions out of the system prompt, where they are still as they were taken."""
        words, self._project_given = self._project_given, None
        entry = self.options_panel.system_prompt_entry
        if words is None or entry.get_text().strip() != words['text'].strip():
            return None
        restoring, self.draft.restoring = self.draft.restoring, True
        entry.set_text('')
        self.draft.restoring = restoring
        return words

    def put_back(self, words):
        entry = self.options_panel.system_prompt_entry
        if not entry.get_text().strip():
            restoring, self.draft.restoring = self.draft.restoring, True
            entry.set_text(words['text'])
            self.draft.restoring = restoring
            self._project_given = words

    def replaced(self, given):
        parts = ['model'] if given.model is not None and self._chosen_model() != given.model[:2] else []
        if given.instructions is not None and \
                self.options_panel.system_prompt_entry.get_text().strip() != given.instructions['text'].strip():
            parts.append('instructions')
        return parts

    def default_part(self):
        chosen = self._chosen_model()
        return {'models': {'chat': {'hostId': chosen[0], 'model': chosen[1]}}} if chosen is not None else None

    def _model_changed(self, *args):
        if self._chosen_model() != self._size_of:
            self.editor.show_sent(None)  # what the last message filled was another model's context
            self._read_size()
        self.editor.update_context()  # another model's context, or its host has said what it takes
        self._changed()

    def _chosen_model(self):
        host, model = self.options_panel.get_selected_host(), self.chat_input.get_selected_model()
        return (host['id'], model) if host and model else None

    def _read_size(self):
        """Read the context size the person gave the composer's model and its fallbacks (`modelSettings/get`), with what
        the host says of each of these, on a worker: as another model is chosen, as the tab is shown, and once this
        window changed the settings of one of them. Until it has come the estimate is as with none; one that changed
        makes the estimate shown again."""
        chosen = self._chosen_model()
        if chosen != self._size_of:
            self._size_of, self._size, self._others = chosen, None, ()
        if chosen is None or self.closing or self._disposed:
            return

        capabilities = self.context.directory.capabilities(self.options_panel.get_selected_host())
        held = self.chat_input.held  # its host is asked nothing yet

        def deliver(size, others):
            if (chosen == self._size_of and (size, others) != (self._size, self._others) and not self._disposed
                    and not self.closing):
                self._size, self._others = size, others
                self.editor.update_context()
                self._offer_changed()
            return False

        def work():
            try:
                kept = self.engine.get_model_settings({'hostId': chosen[0], 'model': chosen[1]})
            except Exception:
                return  # not known: as with none
            GLib.idle_add(deliver, kept['contextSize'], tuple(map(other, kept['fallbacks'])))

        def other(name):
            details = size = None
            try:
                size = self.engine.get_model_settings({'hostId': chosen[0], 'model': name})['contextSize']
                details = None if held else self.engine.get_model({'hostId': chosen[0], 'model': name}).get('details')
            except Exception:
                pass  # not known: the estimate is not lowered by it
            return fallbacks.of(name, details, capabilities, size)
        self._submit(work)

    def _read_assumed(self):
        """Read the context assumed where nobody says, the percent of a context the estimate warns from and whether
        Autocompact is on (`settings/get`; the chat's own where it has one), as a turn sent from this tab gets them, on a
        worker: as the tab is made or shown and whenever one changes. Until they have come no context is assumed, and the
        percent is the default."""
        if self.closing or self._disposed:
            return

        def deliver(read):
            if read != (self._assumed, self._near, self._autocompact) and not self._disposed and not self.closing:
                self._assumed, self._near, self._autocompact = read
                self.editor.update_context()
                self._offer_changed()
            return False

        session = self.session_id if self.mode == 'chat' else None

        def work():
            try:
                values = self.engine.get_settings({'keys': [ASSUMED_CONTEXT, NEAR_FULL, CHAT_AUTOCOMPACT],
                                                   'profile': 'tab'})['values']
                own = (self.engine.get_session({'contextId': session}) or {}).get('settings') if session else None
                compacts = ((own or {}).get('overrides') or {}).get(CHAT_AUTOCOMPACT, values[CHAT_AUTOCOMPACT]['value'])
                read = values[ASSUMED_CONTEXT]['value'], values[NEAR_FULL]['value'], compacts
            except Exception:
                return  # not known: nothing is assumed
            GLib.idle_add(deliver, read)
        self._submit(work)

    def _typed(self, *args):
        self.draft.changed()
        self._changed()

    def discard_draft(self, *args):
        """Empty the composer: its text and images. The sources' query stays, and the results typed into a
        waiting round (the draft keeps those, and that a turn was given back, without its text). While a message is
        edited (the sidebar's Discard Draft: the composer's own is off then), the draft held aside is emptied and the
        edit left in the composer, so that neither the next save nor Cancel brings the draft back."""
        if self.sending:
            return
        if self._edit is not None:
            self._edit.text, self._edit.images = '', []
            self._changed()
            return
        self._drop_message()
        self.draft.consumed()
        self.draft.restoring = True
        try:
            self.editor.clear_draft(query=False)
        finally:
            self.draft.restoring = False
        if self.tool_results or self._given_back:
            self.draft.changed()
            self.draft.flush()
        elif self.mode == 'chat':
            self.draft.delete(then=lambda: self.emit('chat-updated', '', ''))
        else:
            self.draft.delete()
        self._changed()

    # Sending and stopping.

    def send_or_stop(self, *args):
        if self.sending is not None or self.request is not None or (self.waiting and not self._round_waits):
            self.stop()
        else:
            self.send()

    def _send_blocked(self):
        """Whether Send is refused now: a turn being sent, working or waiting, the tab loading or closing, a send
        whose answer was lost, images still read, the model's abilities still asked, a question about replacing
        turns open, or a message to edit not yet in the composer."""
        return (self.closing or self.loading or self.sending is not None or self.request is not None or self.waiting
                or self._unanswered is not None or self.chat_input.pending_imports or self.project.giving.taking
                or self.chat_input.capabilities_loading or self.replace_question is not None
                or (self._edit is not None and not self._edit.ready))

    def send(self, *args):
        """Send what the composer holds: a new turn, or, while a message is edited, that message in place of its
        turn and every turn after it (`edit_message`), asked first on any turn but the last."""
        if self._send_blocked():
            return
        prompt = self.chat_input.entry.read_draft()
        if not prompt.strip():
            return
        if self.mode == 'chat' and self.options_panel.tools_unread():
            # Not sent without the tools the person switched on: their list is asked for again.
            self.error = _("Tureen's tools could not be read. Try again.")
            self.context.directory.reload_tools()
            self._changed()
            return
        checked = self._checked(prompt)
        if checked is None:
            return
        settings, composer = checked
        images = list(composer.images)
        edit = self._edit
        if edit is None:
            if not self._compact_first(prompt, settings, images):
                self._dispatch(prompt, settings, images)
            return
        found = self._turns_from(edit.task_id)
        if found is None:
            # The turn edited was replaced meanwhile (a run of the session from elsewhere): nothing is sent, and
            # the edit stays in the composer, its text kept; Cancel returns to the draft.
            self.error = _('The message being edited is no longer one of the chat’s current turns, so the edit '
                           'cannot be sent. Cancel returns to the draft.')
            self._changed()
            return
        readers, count = found
        replacing = SimpleNamespace(kind='edit', edit=edit, trees=[reader.tree() for reader in readers])

        def go():
            if not self._send_blocked() and self._edit is edit:
                self._dispatch(prompt, settings, images, replacing)
        self._ask_replace(count, _('Send Message'), go)  # the composer's own button's word: it sends

    def _checked(self, prompt, attachments=None):
        """What the composer sends `prompt` with: (the RequestSettings, the ComposerInput), from the checks a send
        makes, in the order the chat made them (the target first, then the panel as it is read, then the rest); None
        where one refuses, which is shown. `attachments`, a turn's asked again, stand in for the composer's images,
        as what the model must take."""
        try:
            return self._read_send(prompt, attachments)
        except InvalidTools as exc:
            self.editor.show_page('tools')
            self.options_panel.edit_tools(error=str(exc))
            return None
        except InvalidSchema as exc:
            self.editor.show_page('settings')
            self.options_panel.edit_schema(error=str(exc))
            return None
        except (ValueError, OSError, RecursionError, GLib.Error, ProviderError) as exc:
            words = str(exc) or _('Error occurred.')
            if attachments and words == _('Remove draft images or select a vision model to send.'):
                # A turn asked again holds images of its own, not the draft's.
                words = _('This turn has images: select a vision model to run it again.')
            self.error = words
            self._changed()
            return None

    def _read_send(self, prompt, attachments=None):
        """`_checked`, whose checks are raised."""
        check_target(self.context, self.options_panel.get_selected_host(), self.chat_input.get_selected_model())
        self.editor.show_limits()
        composer = self.editor.read_input(prompt)
        if attachments is not None:
            composer = dataclasses.replace(composer, images=tuple(attachments))
        return check_send(self.context, self.editor.limits, composer, self.mode,
                          self._history_images and self.mode == 'chat'), composer

    def _dispatch(self, prompt, settings, images, replacing=None, held=None):
        """Send a turn the checks passed, on a worker. `replacing` says what it takes the place of: Run Again's
        (`kind` 'again': the trees of the turns it replaces, its attachments and Tureen's tools), or an edit's
        (`kind` 'edit'); such a turn consumes no draft, and its images are the session's, written for it. `held`, the
        message a compact was made for (`_compact_first`), says what the composer held beside them at its Send."""
        self._panel_set = True  # the panel holds what is sent: a turn read back does not set it again
        self._again = None
        self.draft.flush()
        session, draft_id = self.session_id, self.draft.id
        revision = held.revision if held is not None else self.draft.revision
        project = self.project.begins()
        # A new session's id is chosen here, so that a send whose answer is lost can be looked for in it.
        context = session or str(uuid.uuid4())
        chat = self.mode == 'chat'
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable(), replacing=replacing)
        sending.expected = (self.context.directory.host(settings.target.host_id), settings.target.model)
        says = sending.says = self.project.giving.says(session, settings.target.host_id, settings.target.model)
        says.agreed = held.agreed if held is not None else None
        self.error = ''
        if self._estimate_source:
            GLib.source_remove(self._estimate_source)
        tool_names = held.tool_names if held is not None else self.options_panel.tool_names() if chat else []
        names_sent = replacing.tool_names if replacing is not None and replacing.kind == 'again' else tool_names
        # The host's search switched on by hand since the last turn: this one asks about it again, and says so.
        switched = held.switched if held is not None else self.options_panel.search_switched if chat else 0
        switched = sending.switched = switched if host_search.NAME in names_sent else 0
        pages = held.pages if held is not None else self.chat_input.document_pages()
        files = held.files if held is not None else self.chat_input.document_names()
        wire = held.wire if held is not None else self._with_tureens(settings.wire)
        self.editor.show_sent(None)
        self._estimate_now(prompt, wire, sent=True, images=images, pages=pages)  # as it starts
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, error='', title=None, params=None, unanswered=None, prompt=prompt,
                                   asked=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                # The draft's writes asked before this send are stored first, so the run consumes what was saved.
                self.draft.settle()
                owner = draft_id if chat and replacing is None else None
                attached = attach(self.engine, images, session, owner, pages) if images else []
                names = _file_names(attached, images, files)
                if sending.cancel.is_cancelled():
                    return
                if replacing is not None and replacing.kind == 'again':
                    params = chat_run.regenerate_params(settings, replacing.trees, context,
                                                        tool_names=replacing.tool_names, ask_search=bool(switched))
                elif replacing is not None:
                    params = chat_run.edit_params(settings, replacing.trees, prompt, attached, context,
                                                  tool_names=tool_names, names=names, ask_search=bool(switched))
                elif chat:
                    # The run consumes the draft it was written in, in the transaction that stores it.
                    params = chat_run.send_params(settings, prompt, attached, context, draft=(draft_id, revision),
                                                  tool_names=tool_names or None, names=names,
                                                  ask_search=bool(switched), project_id=project)
                else:
                    params = generate_run.send_params(settings, prompt, attached, context)
                sent.params = params
                sent.task = self.engine.send(says.of(params))
                made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                if sent.task is None and sent.params is not None and isinstance(exc, (ConnectionClosed, TimeoutError)):
                    # Sent, perhaps received: the answer is what was lost.
                    sent.unanswered = sent.params
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._sent, sending, sent, draft_id, revision)
        if not self._submit(work):
            self.sending = None
            self._changed()

    def _sent(self, sending, sent, draft_id, revision):
        if getattr(sent, 'asked', None) is not None and not self._disposed and not sending.cancel.is_cancelled():
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, sending.says, partial(self._sent, sending, sent, draft_id, revision))
            return False
        if self.sending is sending:
            self.sending = None
        task = sent.task
        if task is not None and (self.closing or self._shutting_down or sending.cancel.is_cancelled()) and \
                task['status']['state'] not in rec.TERMINAL:
            # Closed, or stopped, while it was sent: stopped now the engine has it.
            self._call(lambda: self.engine.cancel_task({'id': task['id']}))
        if self._disposed:
            return False
        if task is None:
            self._stopping = False
            if sent.unanswered is not None:
                self._unanswered = SimpleNamespace(params=sent.unanswered, prompt=sent.prompt, draft_id=draft_id,
                                                   revision=revision, replacing=sending.replacing,
                                                   switched=sending.switched, says=sending.says)
                self.error = _('The connection was lost as this was sent. Once Tureen has reconnected, this tab '
                               'shows whether it was received.')
                if not self.engine.stopped:
                    self._find_unanswered()  # attached again already
            elif not sending.cancel.is_cancelled():
                self.error = sent.error
            self._changed()
            return False
        refused = task['status']['state'] == rec.REJECTED
        replacing = sending.replacing
        if sending.switched and not refused:
            self.options_panel.search_told(sending.switched)
        if replacing is not None:
            # Run Again consumed no draft and left the composer as it was. An edit taken: the draft held aside comes
            # back to the composer, as it is still saved; refused, the edit stays there to be changed or cancelled.
            if replacing.kind == 'edit' and not refused and self._edit is replacing.edit:
                self._end_edit()
            if sending.switched and not refused:
                self.draft.changed()  # the draft kept says it no longer
        elif not refused and self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; the composer is emptied as a sent turn leaves it
            self.draft.restoring = True
            try:
                self.editor.clear_draft()
            finally:
                self.draft.restoring = False
            if self._estimate_source:  # of the composer just emptied: it would stand over a quick reply's figures
                GLib.source_remove(self._estimate_source)
                self._estimate_source = 0
            if self.mode != 'chat':
                self.draft.delete(draft_id, revision)
        if not refused and not sending.cancel.is_cancelled() and not self.closing and not self._shutting_down and (
                replacing is None or replacing.kind == 'edit'):
            self.editor.fold()  # Send's message is taken; nothing opens it again but the person, or a wrong setting
        session = task['contextId']
        if self.session_id is None:
            self.session_id = session
            if self.mode == 'chat':
                self.strategy.chat_id = session
                self.title = display_chat_title(sent.title) if sent.title else self.title
                # From here on a draft is the session's, kept under its id.
                self.draft.id = self.draft.chat_id = session
                if draft_id != session:
                    self.draft.delete(draft_id)
                self.draft.dirty = refused or self.draft.revision != revision
        shown = self.timeline.session
        if (shown is None or shown.session_id != session) and not self.closing and not self._shutting_down:
            # A new session's, or one a draft named: its turns are shown from here.
            self.timeline.set_visible(True)
            self._open_timeline(session)
        if refused:
            # Refused: what was written stays, now the session's draft; nothing comes back to it.
            self._given.add(task['id'])
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.')
            self.draft.dirty = True
        if self.draft.dirty:
            self.draft.flush()
        self._live.add(task['id'])
        if task['id'] != self.task_id:
            # The run is the tab's newest from here, before its events are read: working, Stop is there and
            # Send refused; refused, it is the run that said why.
            self.task_id, self.state = task['id'], rd.REJECTED if refused else rd.NEW
            self._stopping = not refused and sending.cancel.is_cancelled()
        if not self.closing and not self._shutting_down:
            self.plan_use.follow(task['id'], getattr(sending, 'expected', None))
            self.timeline.follow(task['id'])
        if not refused:
            self.project.giving.sent(sending.says)
        if self.mode == 'chat':
            self.emit('chat-updated', session, self.title)
        self._changed()
        return False

    def _submit(self, work):
        """Run `work` on a worker; False, and nothing run, once the workers were shut down as the application
        quit."""
        try:
            self.context.services.control.submit(work)
            return True
        except RuntimeError:
            return False

    def _call(self, call, then=None):
        """An engine call on a worker; `then` on the main loop after it, with what it returned and what it raised
        (None if nothing). Whatever it raises is handed back, so no control is left waiting."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            finally:
                if then is not None:
                    GLib.idle_add(lambda: then(result, error) and False)
        try:
            self.context.services.control.submit(work)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            refused = exc
            if then is not None:
                GLib.idle_add(lambda: then(None, refused) and False)

    def stop(self, *args):
        self._again_after = self._again = None
        if self.sending is not None:
            # Pressed while it is sent: stopped once the engine has it (`_sent`).
            self.sending.cancel.cancel()
            self._stopping = True
            self._changed()
            return
        task_id = self.task_id
        if (task_id is None or not (self.state in (rd.NEW, rd.WORKING) or (self.waiting and not self._round_waits))
                or self._stopping):
            return
        self._stopping = True
        self._changed()

        def stopped(_result, error):
            # Done, the run's events say it stopped; refused (it had ended first), the control is free again.
            if not self._disposed and error is not None:
                self._stopping = False
                self._changed()
        self._call(lambda: self.engine.cancel_task({'id': task_id}), stopped)

    def _said(self, words):
        """An answer's failure, from `answers` ('' when there is none)."""
        self.error = words

    def _refresh(self):
        """`answers` changed what may be pressed: the cards and the controls drawn again."""
        self.timeline.relabel()
        self._changed()

    # Run Again and Edit.

    def _may_replace(self):
        """Whether a turn may be asked again or edited now: in a chat, when a send could be made (no turn of the
        session sent, working or waiting, the tab neither loading nor closing, its connection there, no send whose
        answer was lost, no image still read into the composer), with no message already being edited and no
        question about replacing turns open."""
        return (self.mode == 'chat' and self.timeline.session is not None
                and not (self.closing or self.loading or self._shutting_down or self._disposed)
                and self.sending is None and self.request is None and not self.waiting
                and self._unanswered is None and not self.chat_input.pending_imports
                and self._edit is None and self.replace_question is None and not self._compact_asking
                and not self.answers.answering and not self.engine.stopped)

    def _offered(self, row, action):
        """What a row of a current turn offers to replace it (`said['run_again']`, `said['edit']`): (whether it may
        be pressed now, `action(task_id)`); None in a tab of single responses."""
        if self.mode != 'chat' or row.task_id in self._replaced:
            return None
        task_id = row.task_id
        return self._may_replace(), lambda: action(task_id)

    def _turns_from(self, task_id):
        """The session's current turns from the run `task_id` on: (their readers, in order, how many of them are
        drawn); None when that run is not one of them. A turn that never reached its host is drawn in none, but its
        question is the session's still, and is replaced with the rest."""
        session = self.timeline.session
        if session is None:
            return None
        readers = session.ordered()
        replaced = session.replaced()
        readers = [reader for reader in readers if not run_words.is_compact(reader.root.fields)]
        ids = [reader.task_id for reader in readers]
        if task_id not in ids or task_id in replaced:
            return None
        turns = [reader for reader in readers[ids.index(task_id):] if reader.task_id not in replaced]
        return turns, sum(1 for reader in turns if not self._left_out(reader))

    def _ask_replace(self, count, verb, then):
        """On any turn but the last, ask first whether `count` turns (the one and those after it) are to be
        replaced, every time; `then()` once the person goes on (`verb`, the action's own name), nothing on Cancel.
        On the last, `then()` at once."""
        if count <= 1:
            then()
            return
        dialog = self.replace_question = Adw.AlertDialog(heading=_('Replace Turns?'), body=ngettext(
            'This replaces {0} turn: this one and every turn after it. The turns replaced can still be read as '
            'earlier versions.',
            'This replaces {0} turns: this one and every turn after it. The turns replaced can still be read as '
            'earlier versions.', count).format(count))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('replace', verb)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def response(_dialog, choice):
            if self.replace_question is dialog:
                self.replace_question = None
            if choice == 'replace' and not self._disposed:
                then()
            self._changed()

        def closed(*_args):
            if self.replace_question is dialog:  # closed with no response: nothing is replaced
                self.replace_question = None
                self._changed()
        dialog.connect('response', response)
        dialog.connect('closed', closed)
        dialog.present(self)
        self._changed()

    def run_again(self, task_id):
        """Ask a turn again in place of it and every turn after it: its prompt, its attachments and Tureen's tools it
        had (`chat_run.regenerate_params`), with the model and options the composer has now, checked as a send is;
        asked first on any turn but the last. The composer and the draft are left as they are."""
        if not self._may_replace():
            return
        found = self._turns_from(task_id)
        if found is None:
            return
        readers, count = found
        trees = [reader.tree() for reader in readers]
        prompt, attachments, _uids = chat_run.turn_of(trees[0])
        checked = self._checked(prompt, attachments)
        if checked is None:
            return
        record = trees[0]['fields'].get('request') or {}
        # The sources are searched with what that turn searched with (its own query, else its prompt), never a query
        # typed in the composer for the draft.
        settings = dataclasses.replace(checked[0], view=dataclasses.replace(
            checked[0].view, query_override=(record.get('knowledge') or {}).get('query') or ''))
        # Tureen's tools that turn had; none where the composer's model cannot call tools, as for a send.
        names = chat_run.tool_names_of(record) if self.options_panel.capabilities.tools else []
        replacing = SimpleNamespace(kind='again', trees=trees, tool_names=names)

        def go():
            if self._may_replace():
                self._dispatch(prompt, settings, [], replacing)
        self._ask_replace(count, _('Run Again'), go)

    # Compact.

    def compact(self, *_args):
        """Compact…: what it would do, read from the engine, then the dialog."""
        if not self._may_replace() or self._turn is None:
            return
        engine, session = self.engine, self.session_id

        def looked(result):
            dialog = self.compact_dialog = CompactDialog(result['state'], result.get('figures') or {}, self._compact_with,
                                                         chat=True, attached=result.get('attached') is True,
                                                         writer=result.get('writer'), rebuild=result.get('rebuild'))

            def closed(*_args):
                if self.compact_dialog is dialog:
                    self.compact_dialog = None
            dialog.connect('closed', closed)
            dialog.present(self)
        self._ask_compact(lambda: compact_looked(engine, session), looked)

    def _ask_compact(self, call, then, asked=None):
        """A compact call of the engine's, one at a time: `then` with its answer, or why not, said; `asked(error)` where the
        person is asked first about the model that is to write it."""
        self._compact_asking = True
        self._changed()

        def answered(result, error):
            self._compact_asking = False
            if self.closing or self._disposed:
                if error is None and result['state'] == 'started':
                    self._call(lambda: self.engine.cancel_task({'id': result['taskId']}))  # as a send then is
                return
            if error is None:
                then(result)
            elif asked is not None and isinstance(error, ProjectModelsError):
                self._compact_asking = True  # until they have answered
                asked(error)
            else:
                log.warning('The chat %s was not compacted: %s', self.session_id, error)
                feedback.toast(self, _('The chat was not compacted: {0}').format(error))
            self._changed()
        self._call(call, answered)

    def _compact_with(self, words, rebuild=False, again=None, agreed=None):
        """The chat compacted with the person's `words`, or with `rebuild` from its full history, its run followed; `again`,
        the turn asked again once the summary is written; `agreed`, the models they said yes to for it."""
        engine = self.engine
        params = {'contextId': self.session_id, **({'keepWords': words} if words else {}),
                  **({'rebuild': True} if rebuild else {}),
                  **({project_models.AGREED: project_models.answer(agreed)} if agreed else {})}

        def refused():  # the person said no, or the tab is closing
            self._compact_asking = False
            if not self._disposed:
                self._changed()

        def asked(error):
            self.project.giving.ask_models(SimpleNamespace(asked=error, error=''), None, refused,
                                           lambda models: self._compact_with(words, rebuild, again, models))

        def done(result):
            if result['state'] != 'started':
                feedback.toast(self, nothing_words(True))
                return
            self._follow_compact(result['taskId'], again)
        self._ask_compact(lambda: engine.compact_session(params), done, asked)

    def compact_and_try_again(self, task_id):
        """The notice's button on a turn refused as too long: the chat compacted, and once the summary is written the turn
        asked again as Run Again asks it. Too little to win is said, and neither that nor a compact stopped or failed
        sends anything; refused again, the turn has its notice again."""
        if self._may_replace() and task_id == self._turn:
            self._compact_with('', again=task_id)

    def _compact_first(self, prompt, settings, images, agreed=None):
        """Autocompact, on Send of a new message: whether the engine is asked first if the chat is to be compacted for it
        (`sessions/compact`, `turn`), which measures the chat itself; the tab is sending until it has answered. Not asked
        with Autocompact off, in a chat with nothing sent yet, or for a model whose context is not known. The compact it
        starts is followed as any; the message is sent as the composer holds it now once that has ended
        (`_compact_changed`), or now where there is nothing to win or the engine could not be asked. Where the message's model is
        one the person is asked about first, they are asked here, before the compact, and once for both: `agreed` is their yes."""
        self._again_after = self._again = None
        if self.mode != 'chat' or self._autocompact is False or self._turn is None:
            return False
        wire, pages = self._with_tureens(settings.wire), self.chat_input.document_pages()
        latest, size = self._measured(prompt, wire, images, pages)
        if not size['capacity']:
            return False
        made = estimate_context([latest], wire, **size)
        parts, loaded = made['parts'], settings.wire.options.get('num_ctx')
        told = {'target': {'hostId': settings.target.host_id, 'model': settings.target.model}, 'tokens': parts['prompt'],
                'fixed': parts['system'] + parts['tools_schema'], 'output': made['output_allowance'],
                'limit': size['capacity'], **({'contextSize': loaded} if loaded else {}),
                **({'keepAlive': settings.wire.keep_alive} if settings.wire.keep_alive not in (None, '') else {})}
        says = self.project.giving.says(self.session_id, settings.target.host_id, settings.target.model)
        says.agreed = agreed
        told.update(says.compact())
        held = SimpleNamespace(prompt=prompt, settings=settings, images=images, revision=self.draft.revision, wire=wire,
                               pages=pages, files=self.chat_input.document_names(),
                               tool_names=self.options_panel.tool_names(),
                               switched=self.options_panel.search_switched, turn=self._turn, agreed=agreed)
        engine, session = self.engine, self.session_id
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable(), replacing=None)
        self.error = ''
        self._changed()

        def gone():
            return self.closing or self._disposed or self._shutting_down or sending.cancel.is_cancelled()

        def refused():  # the person said no, or the tab is closing
            if self.sending is sending:
                self.sending = None
            self._stopping = False
            if not self._disposed:
                self._changed()

        def resume(models):
            if gone() or self.sending is not sending:
                refused()
                return
            self.sending = None
            held.agreed = models
            if not self._compact_first(prompt, settings, images, models):
                self._send_message(held)

        def answered(result, error):
            if isinstance(error, ProjectModelsError) and self.sending is sending and not gone():
                self.project.giving.ask_models(SimpleNamespace(asked=error, error=''), says, refused, resume)
                return
            if self.sending is sending:
                self.sending = None
            started = error is None and result['state'] == 'started'
            if gone():
                self._stopping = False
                if started:
                    self._call(lambda: engine.cancel_task({'id': result['taskId']}))  # as a send then is
                if not self._disposed:
                    self._changed()
                return
            if started:
                self._follow_compact(result['taskId'], held)
                self._changed()
                return
            if error is not None:
                log.warning('Whether the chat %s is to be compacted could not be asked: %s', session, error)
            self._send_message(held)
        self._call(lambda: engine.compact_session({'contextId': session, 'turn': told}), answered)
        return True

    def _drop_message(self):
        """The message a compact was made for is not sent after it."""
        if self._again_after is not None and not isinstance(self._again_after[1], str):
            self._again_after = None
        if not isinstance(self._again, str):
            self._again = None

    def _follow_compact(self, task_id, again):
        """The compact just started is the tab's run, at once, as a turn sent: Send is Stop. `again` is what follows it
        (`_send_again`), None for nothing."""
        self._again_after = (task_id, again) if again is not None else None
        self.task_id, self.state = task_id, rd.NEW
        self._live.add(task_id)
        self.plan_use.follow(task_id)
        self.timeline.follow(task_id)

    def _read_turns(self, session):
        """Read the session's last turn whose host was asked, as the engine takes it (`compact_run`), and the summary in
        force with the first turn drawn after the last one it tells of (`_marked`): the newest compact's that wrote one, was
        not undone (`compact_undo`) and whose turns are all current still, as the engine chooses it (`chat_run.summary_holds`)."""
        readers = session.ordered()
        turns = [reader for reader in readers if not run_words.is_compact(reader.root.fields)
                 and reader.task_id not in self._replaced]
        self._turn = next((reader.task_id for reader in reversed(turns) if not not_asked(reader)), None)
        marked = None
        self.compact_undo.read()
        for reader in reversed(readers) if len(readers) > len(turns) else ():
            value = run_words.summary_of(reader.root)
            if value is None or not run_words.is_compact(reader.root.fields) or reader.task_id in self.compact_undo.undone \
                    or reader.root.fields.get('state') != rd.FINISHED_STATE:
                continue
            told = {*(value.get('runs') or ()), value.get('taskId')}
            if told & self._replaced.keys():
                continue
            last = max((index for index, turn in enumerate(turns) if turn.task_id in told), default=-1)
            kept = next((turn.task_id for turn in turns[last + 1:] if not self._left_out(turn)), None)
            marked = (kept, value, reader.task_id) if kept is not None else None
            break
        if marked != self._marked:
            self._marked = marked
            self.timeline.relabel()
        self.compact_undo.redraw()

    def _compact_changed(self, reader):
        """A compact's run changed: at work it is the tab's; ended, the newest turn is again, what is shown is judged anew
        and the turn it was made for is asked again."""
        task_id = reader.task_id
        if compacting(self.timeline) is reader:
            self._live.add(task_id)
            changed = (self.task_id, self.state) != (task_id, reader.root.fields.get('state'))
            self.task_id, self.state = task_id, reader.root.fields.get('state')
            if changed:
                self._stopping = False
        elif self.task_id == task_id:
            last = newest(self.timeline)
            self.task_id = last.task_id if last is not None else None
            self.state = last.root.fields.get('state') if last is not None else None
            self._stopping = False
            self.editor.show_sent(None)
            self.editor.update_context()  # the next turn is sent less
        elif not self.loading and task_id not in self._live:
            self.editor.update_context()  # over as it was learned of: what undid a compact, and the next turn is sent more
        self.timeline.refilter()
        self.timeline.relabel()
        self._changed()
        if self.task_id != task_id and self._again_after is not None and self._again_after[0] == task_id:
            again, self._again_after = self._again_after[1], None
            state = reader.root.fields.get('state')
            # A message is sent whatever came of the compact but its stop; a refused turn only with a summary.
            if state in (rd.FINISHED_STATE, rd.FAILED) if not isinstance(again, str) else \
                    state == rd.FINISHED_STATE and run_words.summary_of(reader.root) is not None:
                self._again = again
                self._send_again()

    def _send_again(self):
        """The turn a compact was made for asked again, or the message it was made for sent, as soon as one may be
        (`_may_replace`): a picture may still be read into the composer as the summary is written. A stop, an edit, any
        turn sent and the tab closing drop it, and Discard Draft the message."""
        if self._again is not None and self._may_replace():
            again, self._again = self._again, None
            if isinstance(again, str):
                if again == self._turn:  # else another window has gone on
                    self.run_again(again)
            elif again.turn == self._turn:
                self._send_message(again)

    def _send_message(self, held):
        self._dispatch(held.prompt, held.settings, held.images, held=held)

    def edit_message(self, task_id):
        """Put a turn's message, its text and attachments, in the composer to be edited, which says so and offers
        Cancel; Send then sends it in place of that turn and every turn after it (`send`). The draft the composer
        held is saved first, held aside while the edit is there (it is what the draft keeps, however the tab
        closes), and put back by Cancel or once the edit is taken."""
        if not self._may_replace():
            return
        found = self._turns_from(task_id)
        if found is None:
            return
        tree = found[0][0].tree()
        prompt, attachments, _uids = chat_run.turn_of(tree)
        names = chat_run.names_of(tree)
        try:
            images = self.chat_input.get_images()
        except (ValueError, OSError) as exc:
            self.error = str(exc) or _('Error occurred.')
            self._changed()
            return
        self._again = None
        self.draft.flush()  # what was typed is saved as the draft before the composer holds anything else
        edit = self._edit = SimpleNamespace(task_id=task_id, text=self.chat_input.entry.read_draft(), images=images,
                                            ready=not attachments)
        # The message's text at once, so that nothing typed after the press is written over; its attachments as
        # they are read, Send refused until they are in.
        self.draft.restoring = True
        try:
            self.chat_input.entry.restore_draft(prompt)
            self.chat_input.restore_images([])
        finally:
            self.draft.restoring = False
        self.chat_input.entry.grab_focus()
        self._changed()
        if not attachments:
            return

        def read():
            found_images, failed = [], None
            files = {}
            try:
                for artifact_id, media in attachments:
                    try:
                        found_images.append(as_held(read_image(self.engine, artifact_id), media, names.get(artifact_id)))
                        files[found_images[-1]] = names.get(artifact_id, '')
                    except (KeyError, OSError):
                        pass  # one whose file is gone is left out, as a turn given back leaves it
            except Exception as exc:
                failed = exc  # not read (the connection lost): the edit is not made without them
            finally:
                GLib.idle_add(given, found_images, files, failed)  # whatever happened: the edit is never left waiting

        def given(found_images, files, failed):
            if self._edit is not edit or self._disposed or self.closing:
                return False
            if failed is not None:
                self._end_edit()
                self.error = str(failed) or _('Error occurred.')
                self._changed()
                return False
            try:
                typed = self.chat_input.get_images()
            except (ValueError, OSError):
                typed = []
            self.draft.restoring = True
            try:
                self.chat_input.restore_images(found_images + [image for image in typed if image not in found_images],
                                               names=files)
            finally:
                self.draft.restoring = False
            edit.ready = True
            self._changed()
            return False
        if not self._submit(read):
            self._end_edit()

    def cancel_edit(self):
        """The edit's Cancel: the composer as it was before Edit, its draft back."""
        if self._edit is None or self.sending is not None:
            return
        self._end_edit()

    def _end_edit(self):
        edit, self._edit = self._edit, None
        if edit is not None and not self._disposed:
            self.draft.restoring = True
            try:
                self.chat_input.entry.restore_draft(edit.text)
                self.chat_input.restore_images(edit.images)
            finally:
                self.draft.restoring = False
        self._changed()

    # The tool round.

    def _round_of(self, reader, message_uid):
        """The round of the playground's calls a reply made, as the playground shows it, or None. A call of
        Tureen's tools has a card of its own."""
        calls = [item for _stretch, item in _items(reader)
                 if item.kind == rd.TOOL_CALL and item.fields.get('parent') == message_uid
                 and item.fields.get('origin') != ev.ENGINE and not _tureens(reader, item)]
        if not calls:
            return None
        task_id = reader.task_id
        cancelled = set()
        for stretch in reader.root.children:
            for given in stretch.fields.get('given') or []:
                if given.get('role') == 'tool' and given.get('error') == chat_run.CANCELLED_RESULT:
                    cancelled.add(given.get('toolCallId'))
        made = [_ours(call.fields).get('call') or {'function': {'name': call.fields.get('name'), 'arguments': {}}}
                for call in calls]
        validation = [_ours(call.fields).get('check') or {'message': ''} for call in calls]
        ids = [call.id.rpartition(rd.TOOL_CALL + ':')[2] for call in calls]
        states = [call.fields.get('state') for call in calls]
        if all(state == rd.CALL_ANSWERED for state in states):
            engine_closed = any(_ours(call.fields).get('origin') == ev.ENGINE for call in calls)
            state = 'cancelled' if engine_closed or cancelled & set(ids) else 'submitted'
            results = [call.fields.get('result') for call in calls]
        else:
            ended = reader.root.fields.get('state') in (rd.FAILED, rd.CANCELLED, rd.FINISHED_STATE)
            state = 'cancelled' if ended else 'pending'
            saved = self.tool_results if self.results_task == task_id else {}
            results = [call.fields.get('result') if call.fields.get('state') == rd.CALL_ANSWERED
                       else saved.get(call_id) for call, call_id in zip(calls, ids)]
        waiting = state == 'pending' and task_id == self.task_id and self.waiting
        editable = (waiting and not self.answers.answering and not self.closing
                    and task_id in self.answers.generations)
        return dict(calls=made, validation=validation, state=state, results=results, editable=editable, ids=ids)

    def save_result(self, task_id, call_id, text):
        """Keep a result typed for a call of the waiting round, in the session's draft, at once."""
        if self.closing or task_id != self.task_id or not self.waiting:
            return
        if self.results_task != task_id:
            self.tool_results = {}
        self.results_task = task_id
        self.tool_results[call_id] = text
        self.draft.changed()
        self.draft.flush()
        self.timeline.relabel()

    def _results_sent(self):
        self.tool_results, self.results_task = {}, None
        self.draft.changed()
        self.draft.flush()

    def _drop_ended_results(self):
        """Forget the results typed into a round that is no longer waiting (continued, cancelled, stopped, or
        ended while the tab was closed): they are never given to another round."""
        if not self.results_task or self.loading or not self._draft_read:
            return
        session = self.timeline.session
        reader = session.runs.get(self.results_task) if session is not None else None
        if reader is not None and reader.root.fields.get('state') in (rd.WAITING, rd.PENDING) and any(
                item.kind == rd.TOOL_CALL and item.fields.get('origin') != ev.ENGINE and not _tureens(reader, item)
                and item.fields.get('state') != rd.CALL_ANSWERED for _s, item in _items(reader)):
            return
        self._results_sent()

    def continue_round(self, task_id, ids):
        if any(call_id not in self.tool_results for call_id in ids) or self.results_task != task_id:
            return
        results = [(call_id, self.tool_results[call_id]) for call_id in ids]
        self.answers.answer(task_id, lambda generation: chat_run.tool_results_params(task_id, results, generation),
                            _('This tool round has already been submitted.'), self._results_sent)

    def cancel_round(self, task_id, ids):
        saved = self.tool_results if self.results_task == task_id else {}
        results = [(call_id, saved[call_id]) for call_id in ids if call_id in saved]
        rest = [call_id for call_id in ids if call_id not in saved]
        self.answers.answer(task_id, lambda generation: chat_run.tool_results_params(task_id, results, generation,
                                                                                     cancel_rest=rest),
                            _('This tool round has already been submitted.'), self._results_sent)

    # A failed search, an approval and a limit.

    def _card_answered(self, task_id, interrupt_id, payload):
        """A card's button: a question of the executor's is the shared code's (`answers.answered`: the stretch's
        questions sent as one answer); an outside server's start out of time and a failed search are the chat's
        own, each answered alone."""
        session = self.timeline.session
        reader = session.runs.get(task_id) if session is not None else None
        asked = next((item for _s, item in _items(reader) if item.kind == rd.INTERRUPT
                      and item.fields.get('interruptId') == interrupt_id), None) if reader is not None else None
        if asked is not None and _executors(asked):
            self.answers.answered(task_id, interrupt_id, payload)
        elif asked is not None and tl.server_start(asked.fields) is not None:
            # An outside server's start ran out of time: try again with longer, or go on without its tools.
            choice = (payload or {}).get('optionId') if isinstance(payload, dict) else None
            if isinstance(choice, str):
                self.answers.answer(task_id, lambda generation: chat_run.search_answer_params(
                    task_id, interrupt_id, choice, generation), _('Not answered'))
        else:
            self._search_answered(task_id, interrupt_id, payload)

    def _search_answered(self, task_id, interrupt_id, payload):
        choice = (payload or {}).get('optionId') if isinstance(payload, dict) else None
        adjust = choice == ADJUST
        if adjust:
            choice = chat_run.KEEP
        if choice not in (chat_run.RETRY, chat_run.WITHOUT, chat_run.KEEP):
            return
        self.answers.answer(task_id, lambda generation: chat_run.search_answer_params(task_id, interrupt_id, choice,
                                                                                      generation), _('Not answered'),
                            self.knowledge_control.open_picker if adjust else None)  # once it was taken

    # What the timeline shows.

    def _open_timeline(self, session_id):
        """Show a session on the timeline: what was read of another's replaced turns is emptied first, so no row of
        this one is judged by it; this session's are read as its pages come (`_run_changed`)."""
        self._replaced, self._replacing = {}, {}
        self._turn, self._marked = None, None
        self.timeline.open(self.engine, session_id)

    def _left_out(self, reader):
        """Whether a turn is left out of the chat as never asked (`not_asked`), drawn nowhere and given back to the
        composer: not one that took the place of others (`_replacing`, read in `_run_changed` before a run's end is
        judged), which is drawn with how it ended, the line under it opening the turns it replaced, and is never
        given back."""
        return not_asked(reader) and reader.task_id not in self._replacing

    def _hidden(self, row):
        """A turn that never reached its host is no part of the conversation (`_left_out`), nor one another took the
        place of (shown from the line under that turn, `show_earlier`); a call is drawn in its reply (or, for the
        search, as its sources), and a stretch's ending by its reply, which says how it ended."""
        session = self.timeline.session
        reader = session.runs.get(row.task_id) if session is not None else None
        if reader is None:
            return False
        if run_words.is_compact(reader.root.fields):
            # At work, stopped or failed, its one line and how it ended; done, the marker says it.
            return not (row.kind == tl.ENDING or row.kind == tl.STEP and reader.root.fields.get('state') != rd.FINISHED_STATE
                        or row.kind == tl.NOTE and row.fields.get('name') == ev.COMPACT)
        if row.task_id in self._replaced or self._left_out(reader):
            return True
        if row.kind == tl.TOOL:
            # A call of Tureen's tools is a card of its own; the playground's are drawn in their reply.
            item = reader.item(row.id)
            return item is None or not _tureens(reader, item)
        if row.kind == tl.ASSISTANT:
            return self._retried(reader, row) or self._calls_only(reader, row)
        if row.kind == tl.INTERRUPT:
            item = reader.item(row.id)
            if item is not None and _executors(item):
                # An approval is drawn on its call's card; the limit of the run's calls is a line of its own.
                return item.fields.get('reason') == ev.APPROVAL and any(
                    each.kind == rd.TOOL_CALL and _call_id(each) == item.fields.get('toolCallId')
                    for _s, each in _items(reader))
            # A failed search's question is shown while it waits, as its dialog was, and gone once answered.
            if row.fields.get('state') == rd.OPEN and not row.fields.get('ended') and reader.root.fields.get(
                    'state') in (rd.NEW, rd.WORKING, rd.WAITING, rd.PENDING):
                self._open_cards.add(row.id)
                return False
            return True
        if row.kind == tl.ENDING:
            # A reply says how its stretch ended; a stretch that ended with none is drawn as one (`_ending`).
            stretch = self._stretch_of(reader, row)
            if stretch is None:
                return False
            if any(item.kind == rd.MESSAGE and item.fields.get('role') != 'user' for item in stretch.children):
                return True
            # A round's continuation stopped before its host was asked (Cancel Tool Round, or a stop): the
            # round says how it ended, as before.
            stretches = reader.root.children
            place = stretches.index(stretch)
            after_round = place > 0 and any(item.kind == rd.TOOL_CALL and item.fields.get('origin') != ev.ENGINE
                                            and not _tureens(reader, item) for item in stretches[place - 1].children)
            stopped = row.fields.get('reason') == 'cancelled' or row.fields.get('code') == 'cancelled'
            return after_round and stopped and not (stretch.fields.get('figures') or {}).get('asked')
        return False

    @staticmethod
    def _retried(reader, row):
        """Whether a reply is the empty one of reasoning alone that was asked again: it said nothing and called
        nothing, ended, and a reply follows it in its stretch."""
        fields = row.fields
        if fields.get('text') or fields.get('open') or _ours(fields).get('status') != 'complete':
            return False
        uid = row.id.rpartition(rd.MESSAGE + ':')[2]
        stretch = next((s for s, item in _items(reader) if item.id == row.id), None)
        if stretch is None:
            return False
        children = stretch.children
        place = next(index for index, item in enumerate(children) if item.id == row.id)
        if any(item.kind == rd.TOOL_CALL and item.fields.get('parent') == uid for item in children):
            return False
        return any(item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' for item in children[place + 1:])

    def _calls_only(self, reader, row):
        """Whether a reply is only calls of Tureen's tools, each drawn as a card: it ended said nothing, and its
        bubble would be empty. Its reasoning is a row of its own, and stays; a reply that holds its turn's sources
        stays, for them."""
        fields = row.fields
        ours = _ours(fields)
        if fields.get('text') or fields.get('open') or ours.get('status') != 'complete' or ours.get('manualCalls'):
            return False  # the playground's calls it made are drawn in it, once Tureen's are settled
        uid = row.id.rpartition(rd.MESSAGE + ':')[2]
        calls = [item for _s, item in _items(reader) if item.kind == rd.TOOL_CALL and item.fields.get('parent') == uid]
        if not calls or not all(_tureens(reader, item) for item in calls):
            return False
        stretch = next((s for s, item in _items(reader) if item.id == row.id), None)
        first = next((item for item in stretch.children if item.kind == rd.MESSAGE
                      and item.fields.get('role') == 'assistant'), None) if stretch is not None else None
        return not (first is not None and first.id == row.id and self.mode == 'chat' and self._sources(reader, stretch))

    def _note(self, reader):
        """How a run's turn ended, where it says (`note`): (the id of the row it is shown under, its words), or
        None. It stands under the turn's last row of a reply, a card or a question of the executor's; not when it
        only says again the title of the limit's question right above it."""
        notes = [note for stretch in reader.root.children
                 for note in [(stretch.fields.get('figures') or {}).get('note')] if isinstance(note, str) and note]
        if not notes:
            return None
        kinds = {rd.TOOL_CALL: tl.TOOL, rd.INTERRUPT: tl.INTERRUPT, rd.MESSAGE: tl.ASSISTANT}
        last = None
        for _s, item in _items(reader):
            kind = kinds.get(item.kind)
            if kind is None or (kind == tl.ASSISTANT and item.fields.get('role') != 'assistant') or (
                    kind == tl.INTERRUPT and not _executors(item)):
                continue
            if not self._hidden(SimpleNamespace(kind=kind, id=item.id, task_id=reader.task_id, fields=item.fields)):
                last = item
        if last is None:
            return None
        if last.kind == rd.INTERRUPT and last.fields.get('reason') == ev.LIMIT:
            notes = [note for note in notes if note != _('Limit reached')]
        return (last.id, '\n'.join(notes)) if notes else None

    def _note_of(self, row):
        session = self.timeline.session
        reader = session.runs.get(row.task_id) if session is not None else None
        found = self._note(reader) if reader is not None else None
        return found[1] if found is not None and found[0] == row.id else None

    def _tool_labels(self, row):
        """What a call of Tureen's tools' card says: its tool's title, whether its run works, and while it waits
        for approval the question, its options and whether they may be pressed, or the option chosen."""
        session = self.timeline.session
        reader = session.runs.get(row.task_id) if session is not None else None
        if reader is None:
            return None
        tool = self.context.directory.tool(row.fields.get('name'))
        state = reader.root.fields.get('state')
        came = _ours(row.fields).get('outside')
        # An outside server's tool says so, by its server, as the record kept it.
        # A permit of the host's search that went by the answer of the turn before (`goneBy`) says so: nothing was asked.
        note = '\n'.join(filter(None, (_('From outside Tureen: the server {0}, its tool {1}').format(
            came.get('server') or '', came.get('tool') or '') if isinstance(came, dict) else None,
            run_words.search_gone_by_words(_ours(row.fields)),
            self._note_of(row))))
        said = {'title': tool['title'] if tool else row.fields.get('name'),
                'working': state in (rd.NEW, rd.WORKING) and not reader.root.fields.get('truncated')
                and self.timeline.followed(row.task_id), 'note': note or None}
        asked = reader.item(row.fields['interrupt']) if row.fields.get('interrupt') else None
        if asked is not None and asked.fields.get('state') == rd.OPEN and server_question(asked.fields):
            said['waits'] = _('Waiting for an answer')  # its server's question is a card of its own
        elif asked is not None and asked.fields.get('state') == rd.OPEN:
            interrupt_id = asked.fields.get('interruptId')
            options = asked.fields.get('options') or []
            said.update(question=asked.fields.get('message'), interruptId=interrupt_id, facts=asked.fields.get('metadata'),
                        ready=self.answers.may_answer(row.task_id),
                        **chosen(self.answers.choices.get(row.task_id), interrupt_id, options))
            # One of several calls answered together: the group, its buttons on the last call's row (WP-461).
            together = self.answers.group(SimpleNamespace(task_id=row.task_id, fields=asked.fields), reader)
            if together:
                said.update(together, chosen=together['chosen']
                            if together['group'][-1]['interruptId'] == interrupt_id else None)
            if state == rd.WAITING and row.task_id == self.task_id:
                said['options'] = options
        return said

    @staticmethod
    def _stretch_of(reader, row):
        """The stretch an ending row closes."""
        stretch_id = row.id.partition(':')[2]
        return next((stretch for stretch in reader.root.children if stretch.id == stretch_id), None)

    def _record(self, task_id):
        session = self.timeline.session
        reader = session.runs.get(task_id) if session is not None else None
        return (reader.root.fields.get('request') if reader is not None else None) or {}, reader

    def _host_of(self, record):
        """The (name, address) of the host a run was sent to: as the record kept them when it was sent, which a
        rename or a removal since does not change; for a record that did not keep them, as the host is now."""
        target = record.get('target') or {}
        if 'hostName' in target:
            return target['hostName'], target.get('hostUrl')
        return self._hosts.get(target.get('hostId'))

    def _line_row(self, reader):
        """The row a turn's line of earlier versions stands under: its last reply shown, else its question."""
        last = None
        for _s, item in _items(reader):
            if item.kind != rd.MESSAGE:
                continue
            role = item.fields.get('role')
            if role == 'user' and last is None:
                last = item
            elif role == 'assistant' and not self._hidden(SimpleNamespace(
                    kind=tl.ASSISTANT, id=item.id, task_id=reader.task_id, fields=item.fields)):
                last = item
        return last.id if last is not None else None

    def _earlier_of(self, row):
        """What the line under a row says, where the row is the one under which a turn that replaced others
        says so: (how many it replaced, what opens them); else None."""
        session = self.timeline.session
        if session is None or self.mode != 'chat':
            return None
        earlier = self._replacing.get(row.task_id)
        if not earlier:
            return None  # a turn that replaced nothing: the most of them, answered without reading the session
        reader = session.runs.get(row.task_id)
        if not earlier or reader is None or self._line_row(reader) != row.id:
            return None
        task_id = row.task_id
        return len(earlier), lambda: self.show_earlier(task_id)

    def _version(self, reader):
        """A turn another took the place of, as the dialog of earlier versions draws it (`EarlierVersions`)."""
        record = reader.root.fields.get('request') or {}
        settings = chat_run.settings_from_record(record) if record else None
        target = record.get('target') or {}
        host = self._host_of(record)
        question, images, texts, replies, thinking = None, [], [], [], ''
        for _s, item in _items(reader):
            fields = item.fields
            if item.kind == rd.MESSAGE and fields.get('role') == 'user':
                if question is None:
                    question, served = fields.get('text') or '', served_of(fields.get('parts'), ev.TUREEN)
                    images = [each for each in fields.get('artifacts') or () if each not in served]
                    texts = [plain(text_words(each)) for each in served.values()]
            elif item.kind == rd.REASONING:
                thinking += fields.get('text') or ''
            elif item.kind == rd.MESSAGE and fields.get('role') == 'assistant' and (fields.get('text') or thinking):
                replies.append({'text': fields.get('text') or '', 'thinking': thinking,
                                'metadata': legacy_metadata(_ours(fields))})
                thinking = ''
        state = reader.root.fields.get('state')
        if not replies and state in (rd.FAILED, rd.CANCELLED):
            # A turn that ended before it said anything, as the chat draws its ending (`_ending`).
            error = reader.root.fields.get('error')
            replies.append({'text': '', 'thinking': thinking, 'metadata': {
                'status': 'stopped' if state == rd.CANCELLED else 'failed',
                **({'error': error} if error and state == rd.FAILED else {})}})
        return {'taskId': reader.task_id, 'question': question or '', 'images': images,
                'texts': texts, 'replies': replies,
                'model': target.get('model'), 'host': host[0] if host else None,
                'format': settings.wire.format if settings else None,
                'show_stats': settings.view.show_stats if settings else True}

    def show_earlier(self, task_id):
        """Open the turns the run `task_id` took the place of, read only, newest first; when each was asked is
        read from its run's row on a worker."""
        session = self.timeline.session
        if session is None or self._disposed or self.closing:
            return
        readers = [session.runs[each] for each in session.earlier(task_id) if each in session.runs]
        if not readers:
            return
        if self.earlier_dialog is not None:
            self.earlier_dialog.close()
        dialog = self.earlier_dialog = EarlierVersions([self._version(reader) for reader in readers],
                                                       lambda artifact_id: read_image(self.engine, artifact_id),
                                                       self._submit)

        def closed(*_args):
            if self.earlier_dialog is dialog:
                self.earlier_dialog = None
        dialog.dialog.connect('closed', closed)
        dialog.present(self)
        ids = [reader.task_id for reader in readers]

        def read():
            found = {}
            for each in ids:
                try:
                    found[each] = (self.engine.get_run({'taskId': each}) or {}).get('created_at')
                except Exception:
                    found[each] = None  # said without its time
            GLib.idle_add(lambda: [dialog.asked(each, at) for each, at in found.items()] and False)
        self._submit(read)

    def _save_resource(self, kind, data, served):
        """Save to Collection…, for what an outside MCP server gave: the library's own import opens on it (WP-369)."""
        from .knowledge_import import save_resource
        save_resource(self.context, self, kind, data, served)

    def _save_text(self, artifact_id, served):
        """The same for a text a message of the chat holds, from the copy kept with it."""
        if self._reading_text:
            return
        self._reading_text = True

        def read(found, error):
            self._reading_text = False
            if self.closing or self._shutting_down:
                return
            if error is not None:
                feedback.toast(self, str(error) or _('Error occurred.'))
            else:
                self._save_resource('text', found[0], served)
        self.context.directory.call(read_whole, read, self.engine, artifact_id)

    def run_noticed(self, task_id):
        """The engine said a run of the tab's session moved (`WindowLink`)."""
        self.compact_undo.noticed(task_id)

    def _labels(self, row):
        if row.kind == tl.USER:
            marked = self._marked if self._marked is not None and self._marked[0] == row.task_id else None
            return {'read': lambda artifact_id: read_image(self.engine, artifact_id), 'submit': self._submit,
                    'save_text': self._save_text,
                    'earlier': self._earlier_of(row), 'edit': self._offered(row, self.edit_message),
                    'marker': marked[1] if marked is not None else None,
                    'undo': self.compact_undo.offered(marked[2]) if marked is not None else None}
        if row.kind == tl.STEP:
            return {'heading': _('Compacting earlier work')}  # a chat's only step
        if row.kind == tl.TOOL:
            return self._tool_labels(row)
        if row.kind == tl.INTERRUPT:
            if not executors(row.fields):
                # The chat's own questions (a failed search, a server's start) are offered once the run's
                # generation is read.
                return {'ready': row.task_id in self.answers.generations and not self.closing}
            said = {'ready': self.answers.may_answer(row.task_id), 'offered': row.task_id == self.task_id,
                    'note': self._note_of(row)}
            choices = self.answers.choices.get(row.task_id)
            choice = (choices or {}).get(row.fields.get('interruptId'))
            if server_question(row.fields):
                return {**said, **(server_chosen(choice) if isinstance(choice, dict) else {})}
            if role_question(row.fields):
                hosts = {host['id']: host.get('name') or host['id'] for host in self.context.directory.hosts}
                tool = self.context.directory.tool((row.fields.get('metadata') or {}).get('tool'))
                said.update(hosts=hosts, title=tool['title'] if tool else None)
                if isinstance(choice, dict):
                    said.update(role_chosen(choice, hosts))
                return said
            return {**said, **chosen(choices, row.fields.get('interruptId'), row.fields.get('options'))}
        if row.kind not in (tl.ASSISTANT, tl.ENDING):
            return None
        record, reader = self._record(row.task_id)
        if reader is None or run_words.is_compact(reader.root.fields):
            return None
        settings = (chat_run if self.mode == 'chat' else generate_run).settings_from_record(record) if record else None
        target = record.get('target') or {}
        host = self._host_of(record)
        said = {'model': target.get('model'), 'host': host[0] if host else None, 'context': self.context,
                'error': reader.root.fields.get('error'),
                'format': settings.wire.format if settings else None,
                'show_stats': settings.view.show_stats if settings else True,
                'details': self._request_details(row.task_id, settings, host)}
        said['run_again'] = self._offered(row, self.run_again)
        if row.kind == tl.ENDING:
            said['reply'] = self._ending(reader, row, row.task_id in self._replacing)
            return said
        uid = row.id.rpartition(rd.MESSAGE + ':')[2]
        stretch = next((s for s, item in _items(reader) if item.id == row.id), None)
        item = reader.item(row.id)
        refused = run_words.refusal_of(reader.root, item) if item is not None else None
        if refused is not None:
            said['refused'] = [refused]
            if row.task_id == self._turn:
                said['compact_again'] = self._offered(row, self.compact_and_try_again)
        if stretch is not None and self.mode == 'chat':
            first = next((item for item in stretch.children if item.kind == rd.MESSAGE
                          and item.fields.get('role') == 'assistant'), None)
            found = self._sources(reader, stretch) if first is not None and first.id == row.id else None
            if found:
                said['sources'] = found
                # Any reply sent them may cite them: one after a round of tools is drawn below the list.
                # A record is read as it was kept: one that is no list of entries, or names no passage by number, cites none.
                said['cited'] = {entry['passage'] for _s, item in _items(reader) if item.kind == rd.MESSAGE
                                 for entry in _kept_list(_ours(item.fields).get(citations.CITATIONS))
                                 if isinstance(entry, dict) and type(entry.get('passage')) is int}
            said['note'] = self._note_of(row)
            said['earlier'] = self._earlier_of(row)
            round_ = self._round_of(reader, uid)
            if round_ is not None:
                ids, task_id = round_.pop('ids'), row.task_id
                said['round'] = round_
                said['save_result'] = lambda index, text: self.save_result(task_id, ids[index], text)
                said['continue_round'] = lambda: self.continue_round(task_id, ids)
                said['cancel_round'] = lambda: self.cancel_round(task_id, ids)
                said['editing'] = self._editing
        return said

    @classmethod
    def _ending(cls, reader, row, replacing=False):
        """A stretch that ended, stopped or failed, after its host was asked and before it said anything, as the
        chat drew it: a reply saying how it ended and how long it took (`legacy_metadata`'s names); else None. A
        turn that took the place of others (`replacing`) is drawn so though its host was never asked, with why
        if its run said."""
        stretch = cls._stretch_of(reader, row)
        reason = row.fields.get('reason')
        if stretch is None or reason not in ('cancelled', 'failed'):
            return None
        figures = stretch.fields.get('figures') or {}
        if (not figures.get('asked') and not replacing) or any(
                item.kind == rd.MESSAGE and item.fields.get('role') != 'user' for item in stretch.children):
            return None
        error = row.fields.get('error') or (None if figures.get('asked') else reader.root.fields.get('error'))
        made = {'status': 'stopped' if reason == 'cancelled' else 'failed',
                'error': None if reason == 'cancelled' else error,
                'elapsed_seconds': figures.get('elapsedSeconds'),
                'history_images_omitted': figures.get('historyImagesOmitted'),
                'history_documents_omitted': figures.get('historyDocumentsOmitted')}
        return {key: value for key, value in made.items() if value is not None}

    def _sources(self, reader, stretch):
        """What the engine's last search in a run found by the end of a stretch, for the stretch's first reply:
        a round's continuation is sent the turn's sources, and its reply shows them as the turn's first did.
        Read once each."""
        found = None
        for each in reader.root.children:
            for item in each.children:
                fields = item.fields
                if (item.kind == rd.TOOL_CALL and fields.get('name') == chat_run.SEARCH
                        and fields.get('origin') == ev.ENGINE and fields.get('state') == rd.CALL_ANSWERED
                        and not _ours(fields).get('error')):
                    key = fields.get('resultId')
                    if key not in self._found_sources:
                        try:
                            self._found_sources[key] = json.loads(fields.get('result') or '')
                        except ValueError:
                            self._found_sources[key] = None
                    found = self._found_sources[key]
            if each is stretch:
                break
        return found

    def _request_details(self, task_id, settings, host):
        """What the reply's request was, as its bubble shows it: the destination and what was sent."""
        key = (task_id, host)
        if self._details.get(task_id, (None,))[0] != key:
            if settings is None:
                return None
            target = settings.target or ModelTarget()
            made = RequestSettings(ModelTarget(target.host_id, host[1] if host else None, target.model,
                                               host[0] if host else None), settings.wire,
                                   endpoint='chat' if self.mode == 'chat' else 'generate')
            self._details[task_id] = (key, made.api_details())
        return self._details[task_id][1]

    def _read_hosts(self, record):
        """Ask a worker for the name and address of the host a run names, once each, when its record did not
        keep them; the rows say them after."""
        target = record.get('target') or {}
        host_id = target.get('hostId')
        if not host_id or 'hostName' in target or host_id in self._hosts_asked:
            return
        self._hosts_asked.add(host_id)

        def work():
            try:
                host = self.context.engine.get_host({'id': host_id})
            except Exception:
                host = None
            GLib.idle_add(read, (host['name'], host['url']) if host else None)

        def read(found):
            if not self._disposed and found is not None:
                self._hosts[host_id] = found
                self.timeline.relabel()
            return False
        if not self._submit(work):
            self._hosts_asked.discard(host_id)

    def _run_changed(self, task_id):
        session = self.timeline.session
        if session is None:
            return
        replaced = session.replaced()  # the one place the tab reads it: once per change of a run
        self._history = self._look = None
        if replaced != self._replaced:
            # A run began that takes the place of others, or a page brought one: they are hidden, and the line
            # under the turn says how many.
            self._replaced = dict(replaced)
            self._replacing = {each: session.earlier(each) for each in set(replaced.values())}
            self.timeline.refilter()
            self.timeline.relabel()
        self._read_turns(session)
        reader = session.runs.get(task_id)
        if reader is None:
            self.answers.moved(None, False)  # a question no longer waiting loses its picker
            return
        if run_words.is_compact(reader.root.fields):
            self._compact_changed(reader)
            return
        record = reader.root.fields.get('request') or {}
        self._read_hosts(record)
        last = newest(self.timeline)
        if reader is last and self.sending is None and self.plan_use.task != task_id:
            self.plan_use.follow(task_id)
            target = record.get('target') or {}
            self.plan_use.using.select(self.context.directory.host(target.get('hostId')), target.get('model'))
        state = reader.root.fields.get('state')
        if reader.root.fields.get('truncated') and state in (rd.NEW, rd.WORKING):
            # Cut off with the engine unknown (its connection lost): no longer working here, whatever it is now.
            state = None
        if state not in (rd.FINISHED_STATE, rd.FAILED, rd.CANCELLED, rd.REJECTED):
            self._live.add(task_id)
        # Judged after `_replacing` was read above: a turn that replaced others is drawn, and never given back.
        hidden = self._left_out(reader)
        if self._open_cards and any(item.id in self._open_cards and (item.fields.get('state') != rd.OPEN or state not in (
                rd.NEW, rd.WORKING, rd.WAITING, rd.PENDING)) for _s, item in _items(reader)):
            self._open_cards.clear()
            self.timeline.refilter()
        chat = self.mode == 'chat'
        if self.loading and task_id not in self._live:
            # A page put in: its runs are drawn as they are; the newest is read once every page is in.
            if chat and not hidden and self._asked_images(reader):
                self._history_images = self.chat_input.has_history_images = True
            self.answers.moved(None, False)
            return
        if hidden:
            self.timeline.refilter()
            if task_id in self._live and task_id not in self._given and not (self.closing or self._shutting_down):
                # (A tab closing, or quitting, leaves it to be given back when the chat is opened again.)
                self._given.add(task_id)
                self._give_back(reader)
        elif chat and self._asked_images(reader):
            self._history_images = self.chat_input.has_history_images = True
        changed = False
        if reader is last:
            before = (self.task_id, self.state)
            self.task_id, self.state = task_id, state
            changed = before != (self.task_id, self.state)
            if changed:
                self._stopping = False
            self._round_waits = state in (rd.WAITING, rd.PENDING) and any(
                item.kind == rd.TOOL_CALL and item.fields.get('origin') != ev.ENGINE and not _tureens(reader, item)
                and item.fields.get('state') != rd.CALL_ANSWERED for _s, item in _items(reader))
            self._searching = any(item.kind == rd.TOOL_CALL and item.fields.get('name') == chat_run.SEARCH
                                  and item.fields.get('origin') == ev.ENGINE
                                  and item.fields.get('state') in (rd.CALL_OPEN, rd.CALL_ENDED)
                                  for _s, item in _items(reader))
            if self.mode == 'chat' and not self._panel_set and not self.draft.dirty and record:
                self._panel_set = True
                self.draft.restoring = True
                try:
                    settings = chat_run.settings_from_record(record)
                    self.editor.load_settings(settings)
                    # The tools of Tureen's its last turn switched on, or held for a model that could not call
                    # them; one no longer registered is dropped. A project's plans were held too while the chat was in none.
                    held = (settings.view.unsent or {}).get('tool_names')
                    held = held if isinstance(held, list) else []
                    sent = chat_run.tool_names_of(record)
                    self.options_panel.set_tool_names([*sent, *(name for name in held if name == PROJECT_PLANS and name not in sent)] if sent else held)
                finally:
                    self.draft.restoring = False
                self.editor._title_pages()  # the switches were set as a restore, which tells nobody
            ended = next((item for _s, item in reversed(list(_items(reader))) if item.kind == rd.MESSAGE
                          and _ours(item.fields).get('contextEstimate')), None)
            if ended is not None and ended.id != self._estimated:
                self._estimated = ended.id
                # The reply's own figures stand: an estimate made as the request began, still on its way from the
                # worker that read the history, is not shown over them.
                self._estimating += 1
                self.editor.show_estimate(_ours(ended.fields)['contextEstimate'], task_id in self._live)
            if before[1] != state and state in (rd.FINISHED_STATE, rd.FAILED, rd.CANCELLED) and self.mode == 'chat':
                self.emit('chat-updated', self.strategy.chat_id or '', self.title)
        quiet = {item.id for _s, item in _items(reader) if item.kind == rd.MESSAGE
                  and item.fields.get('role') == 'assistant'
                  and (self._retried(reader, item) or self._calls_only(reader, item))}
        if not quiet <= self._hidden_replies:
            # An empty reply of reasoning alone asked again, or one of calls each drawn as a card, once it ends.
            self._hidden_replies |= quiet
            self.timeline.refilter()
        # The newest run come to wait has its generation read; one that no longer waits, its choices dropped.
        self.answers.moved(reader if reader is last else None, changed)
        self._drop_ended_results()
        self.timeline.relabel()
        self._changed()

    @staticmethod
    def _asked_images(reader):
        """Whether a turn of the run attached an image: a PDF is no image, nor is a text."""
        return any(item.kind == rd.MESSAGE and item.fields.get('role') == 'user'
                   and set(item.fields.get('artifacts') or ())
                   - _ids_of(item.fields, lambda media: is_pdf_type(media) or is_text_type(media))
                   for _s, item in _items(reader))

    def _give_back_left(self):
        """Once the session's turns and its draft are read: the newest turn, if its host never saw it and it was
        never given back (the tab closed, the application quit or stopped before it could be), comes back to
        the composer now, once."""
        session = self.timeline.session
        if self.loading or not self._draft_read or self._disposed or self.closing or session is None:
            return
        reader = newest(self.timeline)
        if reader is None:
            return
        task_id = reader.task_id
        if (task_id in self._given or task_id == self._given_back
                or reader.root.fields.get('state') not in (rd.FINISHED_STATE, rd.FAILED, rd.CANCELLED)
                or not self._left_out(reader)):
            # A refused run consumed no draft: what was written is the draft still. One that replaced others is
            # drawn, its question on it.
            return
        self._given.add(task_id)
        self._give_back(reader, quiet=True)

    def _give_back(self, reader, quiet=False):
        """A turn its host never saw comes back to the composer, before what is typed there, with why if the
        run said (not when the chat is opened again: `quiet`); the draft keeps that it was given back."""
        task_id = reader.task_id
        error = reader.root.fields.get('error')
        if error and reader.root.fields.get('code') != 'cancelled' and not quiet:
            self.error = error
        tree = reader.tree()
        prompt, attachments, _uids = chat_run.turn_of(tree)
        names = chat_run.names_of(tree)

        def read():
            images = []
            for artifact_id, media in attachments:
                try:
                    images.append(as_held(read_image(self.engine, artifact_id), media, names.get(artifact_id)))
                except (KeyError, OSError):
                    pass  # one whose file is gone is left out
            GLib.idle_add(given, images)

        def given(images):
            if self._disposed or self.closing:
                return False
            edit = self._edit
            typed = self.chat_input.entry.read_draft() if edit is None else edit.text
            # What the composer holds already (a draft saved with the turn given back, before what was typed) is
            # not given twice.
            text = typed
            if typed != prompt and not typed.startswith(prompt + '\n\n'):
                text = prompt + ('\n\n' + typed if typed.strip() else '')
            held = self.chat_input.get_images() if edit is None else list(edit.images)
            images = [image for image in images if image not in held] + held
            if edit is not None:
                # A message is edited in the composer: the turn comes back into the draft held aside, not the edit.
                edit.text, edit.images = text, images
            else:
                if text != typed:
                    self.chat_input.entry.restore_draft(text)
                self.chat_input.restore_images(images)
            self._given_back = task_id
            self.draft.changed()
            self.draft.flush()
            self._changed()
            return False
        self._submit(read)

    def _loaded(self):
        if self.loading and self.timeline.session is not None and not self.timeline.session.ordered():
            self.editor.fold(False)  # a draft with no turn yet, as a new chat
        self.loading = False
        session = self.timeline.session
        last = newest(self.timeline) if session is not None else None
        if last is not None:
            self._run_changed(last.task_id)
            if session.ordered()[-1] is not last:  # a compact since: at work, or what is sent is less than was
                self._run_changed(session.ordered()[-1].task_id)
                self.editor.update_context()
        self._drop_ended_results()
        self._give_back_left()
        if self._found:
            uid, self._found = self._found, None
            self.show_message(uid)
        self._changed()

    def show_message(self, uid):
        """Bring a search hit, by its message's id, into view, once the page holding it is in."""
        session = self.timeline.session
        for task_id in (session.runs if session is not None else {}):
            if self.timeline.show_row(f'{task_id}/message:{uid}', focus=True):
                return
        if not self.timeline.complete:
            self._found = uid

    # The context estimate of the draft.

    def count_exactly(self, *_args):
        """Count Exactly: what Send would send now, sent to the host to be counted (`sessions/countTokens`), and its answer in
        the estimate's place, or why there is none. Asked by this button alone, never as the draft is written."""
        if not self._may_count():
            return
        prompt, edit = self.chat_input.entry.read_draft(), self._edit
        found = self._turns_from(edit.task_id) if edit is not None else None
        try:
            if edit is not None and found is None:
                raise ValueError(_('The message being edited is no longer one of the chat’s current turns, so the edit '
                                   'cannot be sent. Cancel returns to the draft.'))
            settings, composer = self._read_send(prompt)
        except (ValueError, OSError, RecursionError, GLib.Error, ProviderError) as exc:
            self._counted_at = self._draft_state()
            self.editor.show_count(error=str(exc) or _('Error occurred.'))
            return
        self.draft.flush()  # its attachments are the draft's, stored as it is saved
        engine, draft, session, images = self.engine, self.draft, self.session_id, list(composer.images)
        owner, revision, pages = draft.id if edit is None else None, draft.revision, self.chat_input.document_pages()
        trees = [reader.tree() for reader in found[0]] if found is not None else None
        tool_names = self.options_panel.tool_names()
        says = self.project.giving.says(session, settings.target.host_id, settings.target.model)
        wire, files = self._with_tureens(settings.wire), self.chat_input.document_names()
        latest, size = self._measured(prompt, wire, images, pages)
        self._counting = True
        self._counted_at = self._draft_state()
        self._estimating += 1  # an estimate on its way is not shown over it
        if self._estimate_source:
            GLib.source_remove(self._estimate_source)
            self._estimate_source = 0
        self.editor.show_count()
        self._changed()

        made = SimpleNamespace(params=None)

        def call():
            draft.settle()
            attached = attach(engine, images, session, owner, pages) if images else []
            names = _file_names(attached, images, files)
            if trees is not None:
                params = chat_run.edit_params(settings, trees, prompt, attached, session, tool_names=tool_names, names=names)
            else:
                params = chat_run.send_params(settings, prompt, attached, session, draft=(owner, revision),
                                              tool_names=tool_names or None, names=names)
            made.params = params
            return engine.count_tokens(says.of(params))['tokens']

        def refused():  # the person said no, or the tab is closing: nothing was counted
            self._counting = False
            if not self._disposed:
                self.editor.drop_count()
                self._changed()

        def answered(tokens, error):
            if isinstance(error, ProjectModelsError) and not self._disposed and not self.closing and self.editor.asked_count:
                self.project.giving.ask_models(SimpleNamespace(asked=error, error=''), says, refused, lambda models: self._call(
                    lambda: engine.count_tokens(says.of(made.params, models))['tokens'], answered))
                return
            self._counting = False
            if self._disposed:
                return
            if self.editor.asked_count:  # not once the draft was changed, or a reply's figures are shown
                if error is None:
                    self.editor.show_count(dict(estimate_context([latest], wire, **size), counted=tokens))
                else:
                    self.editor.show_count(error=str(error) or _('Error occurred.'))
            self._changed()
        self._call(call, answered)

    def _may_count(self):
        """Whether Count Exactly may be pressed: a host that counts, something to send, and a send that could be made now."""
        return (self.editor.counts() and not self._counting and not self._send_blocked() and not self.engine.stopped
                and bool(self.chat_input.entry.read_draft().strip()) and not self.options_panel.tools_unread())

    def _draft_state(self):
        """What a count holds for: the draft, its settings by its revision, its attachments and its model."""
        return (self.chat_input.entry.read_draft(), self.draft.revision, self._edit,
                tuple(self.chat_input.restored_images), self._chosen_model())

    def show_project_plans(self, project_id):
        """The project the chat is in now, None for none: the tool that reads its plans with it (`ProjectButton.draw`)."""
        if self.mode == 'chat':
            self.options_panel.show_project_plans(project_id is not None)
            self.editor.tools_changed()

    def _estimate(self, prompt, wire):
        if self.sending is not None or self.request is not None:
            return  # the request's estimate is shown while it works
        if self._estimate_source:
            GLib.source_remove(self._estimate_source)
        self._estimate_source = GLib.timeout_add(ESTIMATE_DELAY, self._estimate_now, prompt, wire)

    def _with_tureens(self, wire):
        """A turn's options with the definitions of Tureen's tools switched on beside the playground's: what the
        context estimate counts."""
        tureens = self.options_panel.tool_definitions() if self.mode == 'chat' else []
        if not tureens:
            return wire
        if isinstance(wire.tools, str):
            return dataclasses.replace(wire, tools=wire.tools + json.dumps(tureens, ensure_ascii=False))
        return dataclasses.replace(wire, tools=list(wire.tools or []) + tureens)

    def _measured(self, prompt, wire, images, pages):
        """(a prompt as a message to be measured, what `estimate_context` measures it and the chat with). A PDF (`images`
        holds it beside the images) is counted by its pages (`pages`, by its base64; the history's as they were stored)
        at the host's type's figure; where the model reads none, by its text once the composer knows it, and until then,
        as the history's, at `pdf_text.PAGE_TOKENS` a page. A text a server gave is counted by its length."""
        if not images and self.mode == 'chat':
            # The meter, as the draft is written: its PDFs and texts counted as soon as they are attached.
            images = [image for image in self.chat_input.restored_images if not is_image(image)]
            pages = self.chat_input.document_pages() if images else pages
        latest = dict(role='user', content=prompt)
        pictures = [image for image in images if is_image(image)]
        if pictures:
            latest['images'] = pictures
        tokens = self.chat_input.document_tokens()
        documents = [{'pages': (pages or {}).get(image), 'tokens': tokens.get(image)} for image in images
                     if is_document(image)]
        if documents:
            latest['documents'] = documents
        texts = [{'tokens': text_tokens(origin(image))} for image in images if isinstance(image, str) and is_text(image)]
        if texts:
            latest['texts'] = texts
        figure = (self.context.directory.capabilities(self.options_panel.get_selected_host()).page_tokens
                  if self.chat_input.document_support else pdf_text.PAGE_TOKENS)
        # The model's context, which it warns against, as the engine's own estimate has it. None is assumed while the
        # host is still asked what the model takes.
        window = contexts.window(self.chat_input.model_details, wire.options, self.context.directory.capabilities(
            self.options_panel.get_selected_host()).context_size, given=self._size,
            assumed=None if self.chat_input.capabilities_loading else self._assumed,
            fallbacks=dataclasses.replace(wire, fallbacks=self._others).sent_fallbacks())
        return latest, {'page_tokens': figure, 'capacity': window.limit, 'source': window.source, 'near': self._near}

    def _read_history(self, session):
        """The messages the chat's next request holds, as the estimate counts them. On a worker."""
        return [dict(role=message['role'], content=message['content'], thinking=message.get('thinking', ''),
                     tool_calls=message.get('toolCalls'), images=message.get('images', []),
                     documents=message.get('documents', []), texts=message.get('texts', []))
                for message in self.engine.session_context({'contextId': session})['messages']]

    def _estimate_now(self, prompt, wire, sent=False, images=(), pages=None):
        """Estimate the context a prompt would use after the chat's history (`_measured`); `sent`, a request's as it
        starts, which the line by the message tells of where it warns (its reply's end corrects it, with the sources
        found)."""
        self._estimate_source = 0
        latest, size = self._measured(prompt, wire, images, pages)
        session = self.session_id if self.mode == 'chat' else None
        if session is None:
            self._estimating += 1
            self.editor.show_estimate(estimate_context([latest], wire, **size), sent)
            return False
        self._estimating += 1
        asked = self._estimating
        # The draft's says what Autocompact will do; a request's own is what was sent.
        compacts = self._autocompact and size['capacity'] and self._turn is not None and not sent

        def work():
            try:
                history = self._read_history(session)
            except Exception:
                return
            made = estimate_context(history + [latest], wire, **size)
            if compacts:
                made['compacts'] = True

            def deliver():
                if asked == self._estimating and not self._disposed and not self.closing:
                    self.editor.show_estimate(made, sent)
                return False
            GLib.idle_add(deliver)
        self._submit(work)
        return False

    # The line by the message that offers Compact…, with Autocompact off.

    def _offer_changed(self):
        """The next message may have come to nearly fill the context, or no longer: judged after a pause in the typing. The
        line goes at once where none is offered: Autocompact on, nothing sent yet, a turn on its way or a message edited."""
        self._offering += 1
        if self._offer_source:
            GLib.source_remove(self._offer_source)
            self._offer_source = 0
        if self._offers():
            self._offer_source = GLib.timeout_add(ESTIMATE_DELAY, self._offer_now)
        else:
            self.editor.show_offer(None)

    def _offers(self):
        return (self.mode == 'chat' and self._autocompact is False and self._turn is not None and self._edit is None
                and self.sending is None and self.request is None and not self.waiting and not self.closing and not self._disposed
                and not self._shutting_down)

    def _offer_now(self):
        """Judge the draft on a worker: the chat's messages are read once and kept until a run of it changes, and the engine
        is asked for a look (`sessions/compact`, `dryRun`) once the draft reaches the share, once for the chat as it is: a
        look measures the messages sent before, which no typing changes."""
        self._offer_source = 0
        if not self._offers():
            return False
        wire, asked = self.editor.draft_wire(), self._offering
        latest, size = self._measured(self.chat_input.entry.read_draft(), wire, (), None)
        if not size['capacity']:
            self.editor.show_offer(None)
            return False
        session, engine, kept, look = self.session_id, self.engine, self._history, self._look

        def work():
            history, state = kept, look
            try:
                if history is None:
                    history = self._read_history(session)
                made = estimate_context(history + [latest], wire, **size)
                if made['warning'] and state is None:
                    state = engine.compact_session({'contextId': session, 'dryRun': True})['state']
            except Exception:
                return  # not known: nothing is offered

            def deliver():
                if asked == self._offering and self._offers():
                    self._history, self._look = history, state
                    self.editor.show_offer(made if made['warning'] and state == 'ready' else None)
                return False
            GLib.idle_add(deliver)
        self._submit(work)
        return False

    # The controls.

    def _changed(self):
        if self._disposed:
            return
        self.queued.look()
        self.plan_use.check()
        sending = self.sending is not None
        working = self.request is not None and not self.closing
        waiting = self.waiting
        # While a round waits for its results, Send is no Stop: it and the composer wait, as before.
        active = sending or working or (waiting and not self._round_waits)
        shown = self.timeline.shown.get_n_items() > 0 or self.loading
        self.empty.set_visible(not shown)
        self.timeline.set_visible(shown)
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))
        editing = not sending and not self.loading and not self.closing
        awaiting = waiting or self._searching or sending
        if awaiting != self.chat_input.awaiting_tools:
            # The message cannot be written in while it is sent or waited on, which would take the keyboard's focus from it
            # for good: it has it again after, unless it went elsewhere meanwhile.
            root, entry = self.get_root(), self.chat_input.entry
            focus = root.get_focus() if root is not None else None
            if awaiting:
                self._writing = focus is not None and focus.is_ancestor(entry)
            self.chat_input.awaiting_tools = awaiting
            self.chat_input.update_capability_controls()
            if not awaiting and self._writing and focus is None and entry.get_mapped():
                entry.grab_focus()
        self.chat_input.set_running(active)
        self.chat_input.send_button.set_sensitive(
            (active and not self._stopping and not self.answers.answering and not self.closing)
            or (not active and editing and not self.project.giving.taking and self.chat_input.send_button.get_sensitive()))
        self.editor.set_sensitive(not self.loading and not self.closing)
        # While the sources are searched, a line by the message says so, and they are not chosen.
        self.knowledge_control.set_sensitive(editing and not self._searching)
        self.editor.retrieving_label.set_visible(self._searching)
        self.editor.set_editing(editing)
        self.discard_button.set_sensitive(editing and self._edit is None)  # the draft is held aside while editing
        self.editor.defaults_button.set_sensitive(self.default_part() is not None)
        self.editing_bar.set_visible(self._edit is not None)
        self.cancel_edit_button.set_sensitive(not sending and not self.closing)
        replace = self._may_replace()
        for button in (self.compact_button, self.editor.offer_button):
            button.set_sensitive(replace and self._turn is not None)
        if self.editor.asked_count and self._draft_state() != self._counted_at:
            self.editor.drop_count()
        self.editor.count_button.set_visible(self.editor.counts())
        self.editor.count_button.set_sensitive(self._may_count())
        if replace != self._replace_drawn:
            # Run Again and Edit may be pressed now, or no longer: the rows say so.
            self._replace_drawn = replace
            self.timeline.relabel()
        self.compact_undo.redraw()
        self._offer_changed()
        self.emit('request-changed')
        self._finish_close()
        self._send_again()

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        self.editor.update_hosts()
        self._hosts_asked.clear()
        self._details.clear()
        session = self.timeline.session
        for reader in (session.runs.values() if session is not None else ()):
            self._read_hosts(reader.root.fields.get('request') or {})

    def _close_dialogs(self):
        for widget in self.timeline.widgets():
            if isinstance(widget, ChatReplyRow) and widget.round_view is not None:
                widget.round_view.close_editor()  # every widget made, bound or spare
        if self._result_editor is not None:
            self._result_editor.close_editor()  # one whose widget the list has let go of
        if self.earlier_dialog is not None:
            self.earlier_dialog.close()
        if self.replace_question is not None:
            self.replace_question.close()  # its Cancel: nothing is replaced
        if self.compact_dialog is not None:
            self.compact_dialog.close()

    def _editing(self, view):
        """A round's result editor opened: the tab's to close, wherever its row's widget is then."""
        self._result_editor = view

        def closed(*args):
            if self._result_editor is view:
                self._result_editor = None
        view.dialog.connect('closed', closed)

    def working_runs(self):
        """The turn working, by its run's id."""
        return [self.task_id] if self.task_id is not None and self.state in (rd.NEW, rd.WORKING) else []

    def waiting_runs(self):
        """The turn waiting for an answer, by its run's id: it waits on, stored, after the window."""
        return [self.task_id] if self.task_id is not None and self.state in (rd.WAITING, rd.PENDING) else []

    def rejoin(self):
        """Attached again after a lost connection: a send whose answer was lost is looked for, and the runs cut
        off as they were followed are followed again from the last event read."""
        if self._disposed or self.closing:
            return
        if self._unanswered is not None:
            self._find_unanswered()
        elif self.timeline.session is not None:
            self.timeline.rejoin()
            if self.waiting:
                self.answers.read_generation(self.task_id)  # it may have moved on while the connection was lost
            self.timeline.relabel()  # a card's buttons may be pressed again
        self._changed()  # and Run Again and Edit

    def lost_connection(self):
        """The window's connection to the engine was lost (`WindowLink`): what can no longer be pressed is drawn so,
        Run Again and Edit among it, until `rejoin`."""
        if not self._disposed and not self.closing:
            self.timeline.relabel()
            self._changed()

    def _find_unanswered(self):
        """Whether the engine stored the send whose answer was lost, by its message's id, which no other message
        may have: in its session's newest run. Stored, the tab goes on as if it had been answered, the composer
        emptied and the run followed; not, the composer keeps it for Send."""
        lost = self._unanswered
        message = lost.params['message']
        context, message_id = message['contextId'], message['messageId']
        engine = self.engine

        def work():
            sent = SimpleNamespace(task=None, error='', title=None, params=None, unanswered=None)
            try:
                sent.task, sent.title = find_sent(engine, context, message_id)
            except Exception as exc:
                GLib.idle_add(lambda error=exc: self._unanswered_unread(lost, error) and False)
                return
            GLib.idle_add(lambda: self._unanswered_read(lost, sent) and False)
        if not self._submit(work):
            self._unanswered = None

    def _unanswered_unread(self, lost, error):
        if self._unanswered is lost and not self._disposed:
            log.warning('Whether a send was received could not be read: %s', error)  # read again once attached
        return False

    def _unanswered_read(self, lost, sent):
        if self._unanswered is not lost or self._disposed:
            return False
        self._unanswered = None
        self.error = ''
        if sent.task is None:
            # Run Again sent nothing of the composer, which holds the draft: it is pressed again, not Send.
            again = lost.replacing is not None and lost.replacing.kind == 'again'
            self.error = (_('It was not received. Press Run Again once more.') if again
                          else _('It was not received. Send it again.'))
            self._changed()
            return False
        # What attaching again read (the hosts, the panel) may have touched the draft: the composer is emptied
        # as a sent turn leaves it while it still holds what was sent.
        unchanged = self.chat_input.entry.read_draft() == lost.prompt
        return self._sent(SimpleNamespace(cancel=Gio.Cancellable(), replacing=lost.replacing, switched=lost.switched,
                                          says=lost.says),
                          sent, lost.draft_id, self.draft.revision if unchanged else lost.revision)

    def prepare_shutdown(self, keep_runs=False):
        """Stop work and close dialogs so the application can quit. A run working is the engine's: it carries on
        in the daemon (`keep_runs`), or is stopped by the window (`WindowLink.stop_runs`) or by an engine in process
        as it stops, keeping what it said; one waiting stays waiting, with the results typed so far in the draft.
        A tab of single responses keeps its session until the quit is certain (`quit_for_certain`)."""
        self._shutting_down = True
        self.draft.flush()
        self.editor.close_dialogs()
        self._close_dialogs()
        if self.sending is not None:
            self.sending.cancel.cancel()
        self.timeline.relabel()  # no card is answered from here as the application quits
        self._changed()

    def quit_for_certain(self):
        """The application quits now, everything saved: a tab of single responses deletes its session, which
        keeps nothing. Called on the main thread before the engine stops; a crash before it leaves the session to
        start-up's sweep. Asked on a worker: nothing here waits on the engine."""
        if self.mode == 'chat' or not self.session_id:
            return
        self.timeline.close()  # nothing more is followed in a session being deleted
        session_id, engine = self.session_id, self.engine

        def delete():
            try:
                engine.delete_session({'contextId': session_id})
            except Exception:
                log.exception('A session of single responses could not be deleted as the application quit')
        self._submit(delete)  # the quit waits for it, as for any call (`window.QUIT_SECONDS` at most)

    def cancel_shutdown(self):
        """The application stays open after all (Keep Open, when its changes could not be saved): the tab works
        as before, and a turn sent while it was quitting is shown and followed."""
        if not self._shutting_down:
            return
        self._shutting_down = False
        shown = self.timeline.session
        if self.session_id and (shown is None or shown.session_id != self.session_id):
            self.timeline.set_visible(True)
            self._open_timeline(self.session_id)
        if self.task_id is not None and self.state in (rd.NEW, rd.WORKING):
            self.timeline.follow(self.task_id)
        self._give_back_left()  # a turn that ended unasked while the tab quit comes back now
        self.timeline.relabel()
        self._changed()

    def _delete_session(self, then=None):
        session = self._deleting = SimpleNamespace(id=self.session_id)

        def deleted(_result, _error):
            if self._deleting is session:
                self._deleting = None
            if then is not None:
                then()
            else:
                self._changed()
        self._call(lambda: self.engine.delete_session({'contextId': session.id}), deleted)

    def close_session(self, on_done, delete=False):
        """Close the tab. A turn working is stopped, keeping what it said; one waiting for its results or an
        answer stays waiting, to be answered when the chat is opened again."""
        if self.task_id is not None and self.state in (rd.NEW, rd.WORKING) and not delete:
            task_id = self.task_id

            def stop_if_working():
                # The run may have come to wait for its results since the tab last read it: that one stays.
                if self.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in (
                        rec.SUBMITTED, rec.WORKING):
                    self.engine.cancel_task({'id': task_id})
            self._call(stop_if_working)
        elif self.loading and self.session_id and not delete:
            session = self.session_id

            def stop_working():
                for task in self.engine.list_tasks({'contextId': session, 'status': rec.WORKING})['tasks']:
                    try:
                        self.engine.cancel_task({'id': task['id']})
                    except Exception:
                        pass  # it ended first
            self._call(stop_working)
        self.closing, self._discard_on_close = True, delete
        self._again_after = self._again = None
        self._close_callback = on_done
        self.plan_use.close()
        self.answers.close()
        self.editor.close()
        self._sizes_heard()
        self._assumed_heard()
        if self.completion is not None:
            self.completion.shut()
        if self.from_server is not None:
            self.from_server.close()
        self._close_dialogs()
        if self.sending is not None:
            self.sending.cancel.cancel()
        self.timeline.relabel()  # its cards answer nothing more: the run waits for the chat opened again
        self._changed()

    def _finish_close(self):
        if (self.closing and self.sending is None and not self.answers.answering and self._close_callback
                and not self._close_saving and not self.chat_input.pending_imports):
            self._close_saving = True
            if self._estimate_source:
                GLib.source_remove(self._estimate_source)
                self._estimate_source = 0
            self.timeline.close()
            self.draft.close(discard=self._discard_on_close)

            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                self.project.close()
                callback()

            def written():
                self.draft.after(complete)  # once the draft's writes asked so far are stored
            if self.mode != 'chat' and self.session_id:
                self._delete_session(then=written)
            else:
                written()


def GenerateTab(context, engine, draft=None, discover_models=True):
    """A tab of single responses: each prompt to one model's raw generate, kept nowhere."""
    return ChatTab(context, engine, draft=draft, mode='generate', discover_models=discover_models)

