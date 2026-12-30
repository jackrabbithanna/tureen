from typing import Any, Callable, Dict, List, Optional
from gettext import gettext as _, ngettext
from gi.repository import Gtk, GObject, Gio, GLib, Gdk, Pango
import base64
import binascii
import os
import threading

from .. import attached_text, image_files, pdf_text, project_models, sent_files
from ..context import estimate_tokens
from ..import_words import thinking_labels
from ..model_summary import ceiling_of, prices, summary_parts
from ..providers import RequestCancelled, generates, supports, takes_fast, takes_verbosity, thinking_values
from ..notifications import plain
from ..records import FAST, THINKING, VERBOSITIES
from ..sending import is_document, is_image
from .search import searchable
from . import chatgpt, feedback
from .composer import Composer  # noqa: F401 - registers the type chat_input.ui names

# What a model may have and a request ask for besides its thinking, as the composer, a draft and a session name each, and
# their values in the order they are offered, None first: Standard speed, and Automatic detail.
CHOICES = ('speed', 'verbosity')
SPEEDS = (None, FAST)
DETAILS = (None, *VERBOSITIES)
# `load_choices` says nothing of Thinking.
STAYS = object()


# One PDF's text is taken out at a time, whatever the composers hold.
_ONE = threading.Lock()


class _Text:
    """What the composer knows of a PDF's text: being read at first, then the tokens it is estimated at and its pages
    with none, or why it cannot be sent (`scan`: it has no text). `cancel` ends the reading."""

    def __init__(self):
        self.cancel = Gio.Cancellable()
        self.reading, self.tokens, self.empty, self.refused, self.scan = True, 0, (), '', False


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/widgets/chat_input.ui')
class ChatInput(Gtk.Box):
    __gtype_name__ = 'ChatInput'
    __gsignals__ = {'capabilities-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    'attachments-ready': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    # Images began to be read (`pending_imports` raised); `attachments-ready` once they are in.
                    'attachments-pending': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    # The speed or Reply Detail was chosen, or Thinking where it is kept (`keep_thinking`), or went back
                    # with a model that does not have it; not one loaded.
                    'choice-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    connection_box = Gtk.Template.Child()
    model_dropdown: Gtk.DropDown = Gtk.Template.Child()
    thinking_dropdown: Gtk.DropDown = Gtk.Template.Child()
    speed_cell: Gtk.FlowBoxChild = Gtk.Template.Child()
    speed_box: Gtk.Box = Gtk.Template.Child()
    speed_dropdown: Gtk.DropDown = Gtk.Template.Child()
    verbosity_cell: Gtk.FlowBoxChild = Gtk.Template.Child()
    verbosity_box: Gtk.Box = Gtk.Template.Child()
    verbosity_dropdown: Gtk.DropDown = Gtk.Template.Child()
    model_summary: Gtk.Label = Gtk.Template.Child()
    model_summary_cell = Gtk.Template.Child()
    entry: Gtk.Entry = Gtk.Template.Child()
    send_button: Gtk.Button = Gtk.Template.Child()
    
    image_preview_scrolled: Gtk.ScrolledWindow = Gtk.Template.Child()
    image_preview_box: Gtk.Box = Gtk.Template.Child()
    attach_button: Gtk.Button = Gtk.Template.Child()
    # Attach from a Server (`server_button.ServerButton`), shown by whoever offers it.
    server_button: Gtk.Button = Gtk.Template.Child()
    image_label: Gtk.Label = Gtk.Template.Child()
    clear_image_button: Gtk.Button = Gtk.Template.Child()
    capability_notice = Gtk.Template.Child()

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        
        self.selected_image_paths: List[str] = []
        self.restored_images: List[str] = []
        self.pending_imports = 0
        self._image_generation = 0
        self.entry.set_placeholder_text(_('Type a message...'))
        self.plan_bar: Optional[chatgpt.PlanBar] = None
        self._host = None
        self._host_identity = None
        self._model_labels: dict[str, str] = {}
        self._slugs: list[str] = []
        self.discovery_enabled = True
        # Which list of the host's models is offered: 'chat', or 'decision' or 'image', whose
        # models are each described by their entry in that list.
        self.kind = 'chat'
        self._models_loading = False
        self._setting_models = False
        self._selection_explicit = False
        self.pending_model_selection = None  # The model to select once the list that holds it arrives.
        self._selecting = False
        # The tab's look at a host before it is asked its models (`host_look.HostLook`), None for a picker that has none; `picked()`, the
        # choice a picker keeps itself; and whether the host is asked nothing until the person agrees (`held`), but what they ask for themselves (`read_held`).
        self.look: Optional[Callable[..., None]] = None
        self.picked: Callable[[], Optional[tuple]] = lambda: None
        self.held = False
        self._let: Optional[tuple] = None  # the host whose list they opened, as it was then
        self.services = None
        # The window's directory of hosts (`directory.Directory`): the engine's calls on models go through it.
        self.directory = None
        self._fetch_id = 0
        self._capability_id = 0
        self._fetch_cancel = None
        self._capability_cancel = None
        self._model_details: Dict[str, Any] = {}
        self._model_list_notice = ''
        self._model_placeholder = False
        self._running = False
        self._desired_thinking = None
        self._thinking_values: List[Any] = []
        # The speed chosen, `FAST` or None for Standard, and the Reply Detail, one of `VERBOSITIES` or None for Automatic
        # (`load_choices`); where they are offered (`offer_choices`), each is shown for a model that has it alone.
        # `_chosen_on` holds, by name, the host and model a choice made was last shown for.
        self.speed: Optional[str] = None
        self.verbosity: Optional[str] = None
        self._offers_choices = self._showing_choices = False
        # An agent's Thinking (`keep_thinking`), one of `THINKING`: None for Model default.
        self.thinking: bool | str | None = None
        self._keeps_thinking = self._setting_thinking = False
        # Set while the model selected is not yet the one the choices were kept with: none goes back meanwhile
        # (`await_model`).
        self._awaits_model = False
        self._chosen_on: Dict[str, tuple] = {}
        self.image_support = None
        # Set where another widget chooses the model: why images cannot be attached, or '' where they can.
        self.image_refusal = None
        self.tool_support = None
        self.awaiting_tools = False
        self.capabilities_loading = False
        self.unavailable = ''  # Why this host cannot be sent to at all, if it cannot.
        self.has_history_images = False
        # Whether this composer's turn may take a PDF (a chat's, `Tab`), and whether its model reads one: its host's
        # type and its details say so; one that does not is sent the PDF's text (`pdf_text`). A PDF attached is kept
        # with the images, by its base64; `documents` holds its name and its pages, counted once as it was attached.
        self.takes_documents = False
        self.document_support = False
        self.model_details = None
        self.documents: Dict[str, tuple] = {}
        # The images and PDFs of the draft that came from an outside MCP server, and how many are being read: with the
        # texts, which all did, the most a message takes is `attached_text.SERVED_MOST`.
        self._served: set = set()
        self._serving = 0
        # Set where Attach from a Server writes into the message what was chosen (an agent's), which no model's sight limits.
        self.inserts_resources = False
        # Set by the tab that can: `save_text(data, served)` puts an attached text of a server into a collection of the
        # library, for which its chip then has a button.
        self.save_text = None
        # What is known of each PDF's text, by its base64, for a model that is sent it: `_Text`.
        self._texts: Dict[str, _Text] = {}
        # The PDFs attached and not yet known to have a text: one that has none is taken off again, and said.
        self._attached: set = set()
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda f, item: item.set_child(Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=24, xalign=0)))
        factory.connect('bind', lambda f, item: item.get_child().set_text(item.get_item().get_string()))
        self.model_dropdown.set_factory(factory)
        searchable(self.model_dropdown)
        click = Gtk.GestureClick(button=1)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect('pressed', self._retry_empty_models)
        self.model_dropdown.add_controller(click)
        focus = Gtk.EventControllerFocus()
        focus.connect('enter', lambda *_args: None if self.held else self._retry_empty_models())
        self.model_dropdown.add_controller(focus)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._model_key_pressed)
        self.model_dropdown.add_controller(keys)
        self._set_thinking_options(None)
        self.attach_button.connect('clicked', self.on_attach_clicked)
        self.clear_image_button.connect('clicked', self.on_clear_image_clicked)
        self.entry.connect('paste-attachment', self.on_paste_attachment)
        self.model_dropdown.connect('notify::selected-item', self._model_changed)
        self.thinking_dropdown.connect('notify::selected-item', self._thinking_changed)
        self.speed_dropdown.set_model(Gtk.StringList.new([_('Standard'), _('Fast')]))
        self.verbosity_dropdown.set_model(Gtk.StringList.new([_('Automatic'), _('Low'), _('Medium'), _('High')]))
        for dropdown in (self.speed_dropdown, self.verbosity_dropdown):
            dropdown.connect('notify::selected', self._choice_made)

    def _thinking_changed(self, *args):
        self._desired_thinking = self.get_thinking_value()
        if self._keeps_thinking and not self._setting_thinking:
            self.thinking = self._desired_thinking
            self._show_choices()
            self.emit('choice-changed')

    def reset_thinking_options(self):
        """Offer every thinking level, as before a model's details are known."""
        self._set_thinking_options(None)

    def _set_thinking_options(self, details):
        named = dict(zip(THINKING, thinking_labels()))
        values = thinking_values(details)
        labels = [named[value] for value in values]
        self._setting_thinking = True
        desired = self.thinking if self._keeps_thinking else self._desired_thinking
        self._thinking_values = values
        self.thinking_dropdown.set_model(Gtk.StringList.new(labels))
        self.thinking_dropdown.set_selected(values.index(desired) if desired in values else 0)
        self.thinking_dropdown.set_sensitive(len(values) > 1)
        self._setting_thinking = False

    def detach_row(self):
        """Hand what stands over the message to a view that draws the row itself: the model, Thinking, the speed and Reply
        Detail, each a box of its label and its control, and the line that describes the model."""
        parts = []
        for part in (self.model_dropdown.get_parent(), self.thinking_dropdown.get_parent(), self.speed_box,
                     self.verbosity_box, self.model_summary):
            cell = part.get_parent()
            cell.set_child(None)
            self.connection_box.remove(cell)
            parts.append(part)
        self.model_summary.set_visible(bool(self.model_summary.get_text()))
        self.connection_box.set_visible(False)
        return parts

    def get_thinking_value(self):
        index = self.thinking_dropdown.get_selected()
        return self._thinking_values[index] if index < len(self._thinking_values) else None

    def load_thinking_val(self, value):
        self._desired_thinking = value
        if value in self._thinking_values:
            self.thinking_dropdown.set_selected(self._thinking_values.index(value))

    def keep_thinking(self):
        """Offer Thinking here as the speed is offered, an agent's composer alone: for a model whose details are known and
        offer more than its default, what is chosen kept (`thinking`) while a list or details are on their way, and set
        back, and said, with a model that does not offer it."""
        self._keeps_thinking = True
        self.thinking_dropdown.get_parent().get_parent().set_focusable(False)
        self._show_choices()

    def await_model(self, waits):
        """While `waits`, the model selected is not the one the choices were kept with, which is still being read: none
        goes back for lack of it."""
        self._awaits_model = waits
        self._show_choices()

    def offer_choices(self):
        """Offer the choice of a speed and of Reply Detail here, each for a model that has it: a chat's and an agent's
        composer, no other."""
        self._offers_choices = True
        self._show_choices()

    def choices(self):
        """`{'speed': …, 'verbosity': …}`, each only where one is chosen, as a draft and a session keep them."""
        return {name: getattr(self, name) for name in CHOICES if getattr(self, name)}

    def load_choices(self, speed, verbosity, thinking=STAYS):
        """Show what something kept holds: Fast, or for anything else Standard; a Reply Detail, or for anything else
        Automatic; and an agent's Thinking, one of `THINKING`, where it is given."""
        self.speed = speed if speed in SPEEDS else None
        self.verbosity = verbosity if verbosity in DETAILS else None
        if thinking is not STAYS:
            self.thinking = thinking
        self._chosen_on.clear()
        self._show_choices()

    def _choice_made(self, *args):
        if self._showing_choices:
            return
        self.speed = SPEEDS[self.speed_dropdown.get_selected()]
        self.verbosity = DETAILS[self.verbosity_dropdown.get_selected()]
        self._show_choices()
        self.emit('choice-changed')

    def _show_choices(self):
        """Each choice shown for a model that has it, else hidden. One made goes back to Standard, to Automatic, or to
        Model default, which is said, once the model is known not to have it, or is another than the one it was shown
        for and its host does not say; while a list or a model's details are on their way, it waits for them."""
        model = self.get_selected_model()
        here = (self._host_identity, model)
        ready = (model and not self.capabilities_loading and not self.pending_model_selection
                 and not self._awaits_model)
        lost = {}
        for name, has, values, dropdown, parts in (
                ('speed', takes_fast, SPEEDS, self.speed_dropdown, (self.speed_box, self.speed_cell)),
                ('verbosity', takes_verbosity, DETAILS, self.verbosity_dropdown,
                 (self.verbosity_box, self.verbosity_cell))):
            offered = self._offers_choices and has(self.model_details)
            if getattr(self, name) and offered:
                self._chosen_on[name] = here
            elif getattr(self, name) and ready and (self.model_details is not None
                                                    or self._chosen_on.get(name, here) != here):
                lost[name] = getattr(self, name)
                setattr(self, name, None)
                self._chosen_on.pop(name, None)
            for part in parts:
                part.set_visible(offered)
            self._showing_choices = True
            dropdown.set_selected(values.index(getattr(self, name)))
            self._showing_choices = False
        if self._keeps_thinking:
            values = self._thinking_values
            offered = self.model_details is not None and len(values) > 1
            if self.thinking is not None and self.model_details is not None and self.thinking in values:
                self._chosen_on['thinking'] = here
            elif self.thinking is not None and ready and (self.model_details is not None
                                                          or self._chosen_on.get('thinking', here) != here):
                lost['thinking'] = self.thinking
                self.thinking = None
                self._chosen_on.pop('thinking', None)
            for part in (self.thinking_dropdown.get_parent(), self.thinking_dropdown.get_parent().get_parent()):
                part.set_visible(offered)
            self._setting_thinking = True
            self.thinking_dropdown.set_selected(values.index(self.thinking) if self.thinking in values else 0)
            self._setting_thinking = False
        if lost:
            # In one telling, a toast waiting for the one before it; from a choice itself, which stands in the window
            # where the composer may not (`detach_row`, `ModelTarget`).
            said = []
            if 'speed' in lost and 'verbosity' in lost:
                said.append(_('This model has no Fast speed and takes no Reply Detail. Speed is Standard and Reply Detail is '
                              'Automatic again.'))
            elif 'speed' in lost:
                said.append(_('This model has no Fast speed. Speed is Standard again.'))
            elif 'verbosity' in lost:
                said.append(_('This model takes no Reply Detail. It is Automatic again.'))
            if 'thinking' in lost:
                # Translators: {0} is a choice of the list Thinking, such as High or Off.
                said.append(_('This model does not offer {0} for Thinking. Thinking is Model default again.').format(
                    thinking_labels()[THINKING.index(lost['thinking'])]))
            feedback.toast(self.speed_box, ' '.join(said))
            self.emit('choice-changed')

    def set_running(self, running):
        self._running = running
        self.send_button.set_icon_name('media-playback-stop-symbolic' if running else 'system-search-symbolic')
        self.send_button.set_tooltip_text(_('Stop response') if running else _('Send Message'))
        blocked = (self.pending_imports or self.capabilities_loading or self.unavailable or
                   (self.image_support is False and self.has_draft_images()) or
                   self._refused_documents())
        self.send_button.set_sensitive(running or (self.get_selected_model() is not None and not blocked and not self.awaiting_tools))
        self.entry.set_sensitive(not self.awaiting_tools)

    def set_unavailable(self, reason):
        """Block sending with an explanation, or allow it again with ''."""
        self.unavailable = reason
        self.update_capability_controls()

    def set_model_details(self, details, loading=False):
        self.capabilities_loading = loading
        self.model_details = details  # what the host says of the chosen model, None until it has
        # None where the server did not say.
        self.image_support = supports(details, 'vision')
        before = self.document_support, self._sends_text()
        self.document_support = self._reads_documents(details)
        if self.document_support:
            self._attached.clear()  # taken whole: a change of the model does not take one off
        self.tool_support = supports(details, 'tools')
        self._set_thinking_options(details)
        self._show_choices()
        region = self._host.get('region') if self._host else None
        parts = [] if loading else summary_parts(details, region, ceiling_of(self._host))
        self._show_summary(' · '.join(parts), bool(prices(details)))
        if before != (self.document_support, self._sends_text()) and self.has_draft_documents():
            self.update_image_preview()  # what goes of each PDF, on its chip
        else:
            self.update_capability_controls()
        self.emit('capabilities-changed')

    def _sends_text(self):
        """Whether a PDF of the draft goes as its text: a chat's, its model known and reading none."""
        return bool(self.takes_documents and self.kind == 'chat' and self._host is not None
                    and not self.capabilities_loading and self.get_selected_model() and not self.document_support)

    def _refused_documents(self):
        """Why the draft's PDFs stop a send, or '': this composer takes none, or the model reads none and one has no
        text to send in its place."""
        if not self.has_draft_documents():
            return ''
        if not self.takes_documents:
            return ' '.join([sent_files.no_documents(), sent_files.remove_documents()])
        if not self._sends_text():
            return ''
        return next((words for image in self.restored_images if image in self._texts
                     for words in [self._refusal(self._texts[image])] if words), '')

    def _refusal(self, found):
        """Why a PDF's text cannot go to the chosen model, or ''."""
        return sent_files.no_text(self.get_selected_model()) if found.scan else found.refused

    def _reads_documents(self, details):
        """Whether the model of `details` reads a PDF in this composer: a chat's, on a host whose type reads them, for
        a model whose details say it does."""
        if not self.takes_documents or self.kind != 'chat' or self._host is None or self.directory is None:
            return False
        return bool(self.directory.capabilities(self._host).documents) and supports(details, 'documents') is True

    def _show_summary(self, text, priced):
        """The line beside the selector that describes the selected model; gone when there is nothing to say."""
        self.model_summary.set_text(text)
        self.model_summary.set_tooltip_text(
            _('Prompt and completion prices in US dollars per million tokens, as listed when the model list was read.')
            if text and priced else None)
        for part in (self.model_summary, self.model_summary_cell):
            part.set_visible(bool(text))
        # Read out with the selector, which is where the focus is.
        self.model_dropdown.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])

    def update_capability_controls(self):
        self.attach_button.set_sensitive(self.get_selected_model() is not None and not self.capabilities_loading and
                                         (self.image_support is not False or self.takes_documents) and
                                         not self.awaiting_tools)
        self.server_button.set_sensitive(self.attach_button.get_sensitive()
                                         or self.inserts_resources and not self.awaiting_tools)
        if self.unavailable:
            notice = self.unavailable
        elif not self.get_selected_model():
            notice = self._model_list_notice
        elif self.capabilities_loading:
            notice = _('Checking image support…')
        else:
            notices = []
            if self.image_support is False:
                # The summary beside the selector says the model takes no images; this says what that stops.
                needed = ([_('Remove draft images or select a vision model to send.')] if self.has_draft_images() else []) + \
                         ([_('Earlier images remain saved; only text history will be sent.')] if self.has_history_images else [])
                if needed:
                    notices.append(' '.join([_('This model does not support images.')] + needed))
            refused_documents = self._refused_documents()
            if refused_documents:
                notices.append(refused_documents)
            if self.held:
                notices.append(self._model_list_notice)
            notice = ' '.join(notices)
        refused = (self.image_support is False and not self.takes_documents and not self.capabilities_loading and
                   self.get_selected_model())
        attach = _('Attach Image')
        if self.takes_documents:
            attach = _('Attach an Image or a PDF') if self.image_support is not False else _('Attach a PDF')
        self.attach_button.set_tooltip_text(_('This model does not support images.') if refused else attach)
        if self.image_refusal is not None:
            self.attach_button.set_sensitive(self.image_support is True)
            self.attach_button.set_tooltip_text(self.image_refusal or _('Attach Image'))
        self.capability_notice.set_text(notice)
        self.capability_notice.set_visible(bool(notice))
        self.set_running(self._running)

    def set_image_support(self, supported, refusal=''):
        """Allow or refuse attachments for a model chosen in another widget; `refusal` says why not."""
        self.image_support, self.image_refusal = bool(supported), refusal
        self.update_capability_controls()

    def set_models(self, models):
        pending = getattr(self, 'pending_model_selection', None)
        self._selection_explicit = bool(pending)
        self._model_placeholder = bool(models and pending and pending not in models)
        placeholder = {'decision': _('Select a decision model'),
                       'image': _('Select an image model')}.get(self.kind) or _('Select a chat model')
        labels = [placeholder] + models if self._model_placeholder else models
        self._slugs = labels if self._model_labels else []
        if self._slugs:
            labels = [self._model_labels.get(name, name) for name in labels]
        self._setting_models = True
        try:
            self.model_dropdown.set_model(Gtk.StringList.new(labels))
            if pending in models:
                self.select_model(pending)
                self.pending_model_selection = None
        finally:
            self._setting_models = False
        self._model_changed(preserve_selection=True)

    @property
    def listing(self):
        """Whether the application selects in the drop-down, or puts the list of models in it, so that it is nobody's choice."""
        return self._setting_models or self._selecting

    def select_model(self, model_name):
        """Select it in the drop-down, as the application does: what a person selects, they select there."""
        model = self.model_dropdown.get_model()
        if model:
            for i in range(model.get_n_items()):
                if (self._slugs[i] if self._slugs else model.get_item(i).get_string()) == model_name:
                    self._selecting = True
                    try:
                        self.model_dropdown.set_selected(i)
                    finally:
                        self._selecting = False
                    return

    def get_selected_model(self):
        if self._model_placeholder and self.model_dropdown.get_selected() == 0:
            return None
        item = self.model_dropdown.get_selected_item()
        if item and self._slugs:
            return self._slugs[self.model_dropdown.get_selected()]
        return item.get_string() if item else None

    def selected_details(self):
        """What is known of the selected model: its details, or its list entry for a decision or image model;
        None if neither."""
        return self._model_details.get(self.get_selected_model())

    def cancel_fetches(self):
        self._fetch_id += 1
        self._capability_id += 1
        self._models_loading = False
        for cancellable in (self._fetch_cancel, self._capability_cancel):
            if cancellable is not None:
                cancellable.cancel()

    def _retry_empty_models(self, *args):
        if self.held:
            self.read_held()
        elif self.discovery_enabled and self._host and not self.get_selected_model() and not self._models_loading:
            self.fetch_models(self._host, refresh=True)

    def read_held(self):
        """The person opened the list of a host that is held: it is read."""
        if self.held and self._host:
            self._let = (self._host['id'], project_models.seen(self._host))
            self.fetch_models(self._host, refresh=True)

    def look_again(self):
        """They said yes to a model of the host."""
        if self.held:
            self.fetch_models(self._host)

    def _hold(self, words):
        """Have the model as it was kept, and ask the host nothing: `words` say why."""
        self.held, self._models_loading = True, False
        self._model_list_notice = words
        self.set_models([self.pending_model_selection] if self.pending_model_selection else [])
        self.update_capability_controls()

    def _model_key_pressed(self, controller, key, code, state):
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space, Gdk.KEY_Down, Gdk.KEY_F4):
            self._retry_empty_models()
        return False

    @staticmethod
    def _not_chat(details):
        """Whether details or a list entry say a model embeds or decides and does not chat."""
        return not generates(details)

    def _empty_model_notice(self):
        if self.kind == 'decision':
            return _('No decision models found on this server.')
        if self.kind == 'image':
            return _('No image models found on this server.')
        kind = self.directory.type_of(self._host) if self._host is not None else None
        if self.kind == 'chat' and kind is not None and kind.empty_notice:
            return _(kind.empty_notice)
        if kind is None or kind.capabilities.model_management:
            return _('No chat models found. Pull one in Manage Models, then refresh.')
        # A hosted service, whose models the user cannot add to.
        if kind.fixed_url:
            return _('No cloud models are available. Try refreshing later.')
        return _('No models found on this server. Load one there, then refresh.')

    def fetch_models(self, host, refresh=False):
        """List the models of the host record `host` (`models/list`), in its server's lane; but of one held (`look`), unless the person asked for them (`refresh`)."""
        if not self.discovery_enabled:
            return
        identity = host['id'] if host else None
        if host and 'session_generation' in host:
            identity = (identity, host['session_generation'])
        if identity == self._host_identity and not getattr(self, 'pending_model_selection', None):
            self.pending_model_selection = self.get_selected_model()
        self.cancel_fetches()
        self.held = False
        self._host = host
        self._host_identity = identity
        if self.plan_bar is not None:
            self.plan_bar.select(host)
        request_id = self._fetch_id
        self._model_details = {}
        self._model_labels, self._slugs = {}, []
        checking = {'decision': _('Checking decision models…'),
                    'image': _('Checking image models…')}.get(self.kind) or _('Checking chat models…')
        self._model_list_notice = checking if host else ''
        self._model_placeholder = False
        self._models_loading = bool(host)
        self._setting_models = True
        self.model_dropdown.set_model(Gtk.StringList.new([]))
        self._setting_models = False
        self.set_model_details(None)
        if not host:
            return
        if refresh:
            self.directory.forget_models(host['id'])
        cancel = self._fetch_cancel = Gio.Cancellable()
        generation = self.directory.model_generation(host)

        def deliver(models, details, error, known, labels):
            if request_id == self._fetch_id and not cancel.is_cancelled():
                self._models_loading = False
                if not self.directory.current_models(host, generation):
                    self._model_list_notice = ''
                    self.update_capability_controls()
                    return False
                for model, found in known.items():
                    self.directory.remember_model(host['id'], model, found, generation)
                self._model_labels = labels
                self._model_details = details
                self._model_list_notice = error or ('' if models else self._empty_model_notice())
                self.set_models(models)
                self.update_capability_controls()
            return False

        params = {'hostId': host['id'], 'kind': self.kind, 'refresh': refresh}

        def finished(future=None, listing=None):
            models, details, known, error = [], {}, {}, None
            labels = {}
            try:
                if future is not None:
                    listing = future.result()
                for tag in listing['models']:
                    model = tag['name']
                    if self.kind != 'chat':
                        models.append(model)
                        details[model] = tag
                        continue
                    info = listing['details'].get(model)
                    # Some servers say so in the list itself.
                    if self._not_chat(info) or self._not_chat(tag):
                        continue
                    models.append(model)
                    if generation is not None:
                        labels[model] = tag.get('display_name') or model
                    if info is not None:
                        details[model] = info
                        known[model] = {'details': info, 'capabilities': listing['capabilities'][model]}
            except RequestCancelled:
                GLib.idle_add(deliver, [], {}, _('Request stopped'), {}, {})
                return
            except Exception as exc:
                error = str(exc)
            if cancel.is_cancelled():
                return
            if generation is None:
                models.sort(key=str.casefold)
            GLib.idle_add(deliver, models, details, error, known, labels)
        if generation is not None:
            saved = self.directory.plan_list(host) if self.plan_bar is not None else None
            if saved:
                finished(listing=saved)
            else:
                self._models_loading = False
                self._model_list_notice = ''
                self.update_capability_controls()
            return

        def read(held):
            if held:
                self._hold(held)
                return
            # Tabs on one server asking the same list share one call, and its answer or its error.
            self.directory.shared(host, ('models/list', host['id'], self.kind, refresh),
                                  lambda: self.directory.engine.list_models(params), cancel).add_done_callback(finished)
        if self.look is None or refresh or self._let == (host['id'], project_models.seen(host)):
            read('')
        else:
            self.look(self, host, lambda: self.pending_model_selection, lambda: request_id == self._fetch_id, read, picked=self.picked)

    def _model_changed(self, *args, preserve_selection=False):
        if self._setting_models:
            return
        self._capability_id += 1
        request_id = self._capability_id
        if self._capability_cancel is not None:
            self._capability_cancel.cancel()
        model, host = self.get_selected_model(), self._host
        if model and not preserve_selection:
            self._selection_explicit = True
            self.pending_model_selection = None
        if self.kind != 'chat':
            # The list entry is all that is known of a decision or image model.
            self.set_model_details(self._model_details.get(model))
            return
        found = self.directory.model(host['id'], model) if host and model else None
        cached = found.get('details') if found else None
        if host and host.get('provider') == 'chatgpt':
            self.set_model_details(cached or self._model_details.get(model))
            return
        if cached is not None:
            self.set_model_details(cached)
            return
        if self.held:
            self.set_model_details(None)
            return
        self.set_model_details(None, loading=bool(model and host))
        if not model or not host:
            return
        cancel = self._capability_cancel = Gio.Cancellable()
        generation = self.directory.model_generation(host)

        def deliver(details, found):
            if request_id != self._capability_id or cancel.is_cancelled():
                return False
            if not self.directory.current_models(host, generation):
                self.set_models([])
                return False
            if found is not None:
                self.directory.remember_model(host['id'], model, found, generation)
            self._model_details[model] = details
            if self._not_chat(details):
                values = self.model_dropdown.get_model()
                slugs = self._slugs or [values.get_string(i) for i in range(values.get_n_items())]
                remaining = [slug for i, slug in enumerate(slugs)
                             if slug != model and not (self._model_placeholder and i == 0)]
                if self._selection_explicit:
                    self.pending_model_selection = model
                self._model_list_notice = '' if remaining else self._empty_model_notice()
                self.set_models(remaining)
            else:
                self.set_model_details(details)
            return False

        def finished(future):
            found = None
            try:
                found = future.result()
                details = found.get('details')
            except RequestCancelled:
                GLib.idle_add(deliver, None, None)
                return
            except Exception:
                details = None  # Older hosts retain manual controls.
            if cancel.is_cancelled():
                return
            GLib.idle_add(deliver, details, found if details is not None else None)
        self.directory.shared(host, ('models/get', host['id'], model),
                              lambda: self.directory.engine.get_model({'hostId': host['id'], 'model': model}),
                              cancel).add_done_callback(finished)

    def on_attach_clicked(self, btn: Gtk.Button) -> None:
        """Opens a file chooser to attach one or multiple images, and PDFs to a chat."""
        if not self.attach_button.get_sensitive():
            return
        parent_window = self.get_root()
        if not isinstance(parent_window, Gtk.Window):
            return

        dialog = Gtk.FileDialog()
        pictures, documents = self.image_support is not False, self.takes_documents
        dialog.set_title(_('Select PDFs') if not pictures else _('Select Images or PDFs') if documents else
                         _("Select Images"))

        filters = Gio.ListStore.new(Gtk.FileFilter)
        for name, types, offered in ((_('Images and PDFs'), ('image/png', 'image/jpeg', sent_files.PDF),
                                      pictures and documents),
                                     (_("Images"), ('image/png', 'image/jpeg'), pictures),
                                     (_('PDFs'), (sent_files.PDF,), documents)):
            if offered:
                found = Gtk.FileFilter()
                found.set_name(name)
                for media in types:
                    found.add_mime_type(media)
                filters.append(found)
        dialog.set_filters(filters)
        
        def on_files_selected(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                files = dialog.open_multiple_finish(result)
                if files:
                    paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
                    self.import_images([path for path in paths if path])
            except GLib.Error as e:
                if not (e.domain == 'gtk-dialog-error-quark' and e.code == 2):
                    print(f"Error selecting files: {e}")
                    
        dialog.open_multiple(parent_window, None, on_files_selected)

    def on_paste_attachment(self, composer, clipboard, kind):
        """Attaches a pasted image or copied image files and PDFs; other files paste as text."""
        if kind == 'image':
            def textured(clipboard, result):
                try:
                    texture = clipboard.read_texture_finish(result)
                except GLib.Error as exc:
                    self._toast(str(exc.message))
                    return
                if texture:
                    self.attach_pasted([texture])
            clipboard.read_texture_async(None, textured)
            return

        def text_read(clipboard, result):
            try:
                text = clipboard.read_text_finish(result)
            except GLib.Error:
                return
            if text:
                composer.insert_text(text)

        def files_read(clipboard, result):
            try:
                value = clipboard.read_value_finish(result)
                files = value.get_files() if value else []
            except GLib.Error:
                files = []
            # A PDF is attached only by a composer that takes them (a chat's); any other pastes its path as text.
            paths = [f.get_path() for f in files if f.get_path() and (
                Gio.content_type_guess(f.get_basename(), None)[0].startswith('image/') or
                (self.takes_documents and
                 sent_files.is_pdf_type(Gio.content_type_guess(f.get_basename(), None)[0])))]
            if paths:
                self.attach_pasted(paths)
            else:
                clipboard.read_text_async(None, text_read)
        clipboard.read_value_async(Gdk.FileList, GLib.PRIORITY_DEFAULT, None, files_read)

    def attach_pasted(self, sources):
        """Attach what was pasted: an image for a model that sees none is refused in words (`import_images`): which a
        file is, is known only once it is read."""
        if self.image_support is False and not self.takes_documents:
            self._toast(_('This model does not support images.'))
            return
        self.import_images(sources, refuse_images=self.image_support is False)

    def attach_served(self, kind, data, served):
        """Attach what an outside MCP server gave (`attached_text.Served`): a text as it is, an image or a PDF as from a file.
        '' once it is attached or being read, else why it is not."""
        texts = [each for each in self.restored_images if attached_text.is_text(each)]
        if len(texts) + len(self._served) + self._serving >= attached_text.SERVED_MOST:
            return _('At most {0} attachments from servers go with one message.').format(attached_text.SERVED_MOST)
        if kind != 'text':
            self._serving += 1
            self.import_images([(data, served.name)], refuse_images=self.image_support is False, served=True)
            return ''
        held = attached_text.held(data, served)
        if any(each.partition(',')[2] == held.partition(',')[2] for each in texts):
            return _('This text is attached already.')  # kept once with a message, where one name stands beside it
        self.restored_images.append(held)
        self.update_image_preview()
        self.emit('attachments-ready')
        return ''

    def _toast(self, message):
        from .feedback import toast
        toast(self, message)

    def import_images(self, sources, refuse_images=False, served=False):
        """Adds draft images from file paths, Gdk.Texture objects, or the bytes of a file already read (an image
        opened from the desktop, `TureenWindow.open_files`), or those with their name (what a server gave, `served`);
        and a PDF, in a chat's composer, its pages counted here, once. A PDF that cannot be read, or has a password, is
        refused in words, as is any in another composer, and an image where `refuse_images`; one with no text, for a
        model that is sent the text alone, once that is known (`_read_text`)."""
        limit = sent_files.IMAGE_BYTES
        documents = self.takes_documents
        self.pending_imports += 1
        self.set_running(self._running)
        self.emit('attachments-pending')
        generation = self._image_generation
        def read():
            images, errors, found = [], [], {}
            for source in sources:
                name = os.path.basename(source) if isinstance(source, str) else ''
                if isinstance(source, tuple):
                    source, name = source
                try:
                    if isinstance(source, Gdk.Texture):
                        raw = source.save_to_png_bytes().get_data()
                    elif isinstance(source, bytes):
                        raw = source
                    else:
                        with open(source, 'rb') as stream:
                            raw = stream.read(limit + 1)
                    if len(raw) > limit:
                        raise ValueError(_('Files must be no larger than 50 MiB.'))
                    encoded = base64.b64encode(raw).decode('ascii')
                    if sent_files.is_pdf(raw):
                        if not documents:
                            raise ValueError(sent_files.no_documents())
                        found[encoded] = (name, sent_files.pdf_pages(raw, name))
                    else:
                        if refuse_images:
                            raise ValueError(_('This model does not support images.'))
                        if not isinstance(source, Gdk.Texture):
                            image_files.texture(raw)
                    images.append(encoded)
                except (OSError, ValueError, GLib.Error) as exc:
                    errors.append(str(exc))
            def deliver():
                if served:
                    self._serving -= 1
                if generation == self._image_generation:
                    if served:
                        self._served.update(images)
                    self.documents.update(found)
                    if not self.document_support:
                        self._attached.update(found)
                    self.restored_images.extend(images)
                    self.update_image_preview()
                self.pending_imports -= 1
                self.update_capability_controls()
                self.emit('attachments-ready')
                if errors:
                    self._toast('\n'.join(errors))
                return False
            GLib.idle_add(deliver)
        self.services.control.submit(read)

    def get_images(self):
        images = list(self.restored_images)
        for path in self.selected_image_paths:
            with open(path, 'rb') as stream:
                raw = stream.read(sent_files.IMAGE_BYTES + 1)
            if len(raw) > sent_files.IMAGE_BYTES:
                raise ValueError(_('Files must be no larger than 50 MiB.'))
            image_files.texture(raw)
            images.append(base64.b64encode(raw).decode('ascii'))
        return images

    def has_draft_images(self):
        """Whether the draft holds an image (a PDF is no image, nor is a text)."""
        return bool(self.selected_image_paths or any(is_image(image) for image in self.restored_images))

    def has_draft_documents(self):
        """Whether the draft holds a PDF."""
        return any(is_document(image) for image in self.restored_images)

    def document_pages(self):
        """The pages of each PDF the draft holds, by its base64, where they were counted."""
        return {image: self._document(image)[1] for image in self.restored_images if is_document(image)}

    def document_names(self):
        """The file's name of each PDF the draft holds, by its base64, where it is known: not of one restored from a
        draft, which keeps none; and where each text it holds came from (`attached_text.Served`)."""
        return {**{image: known[0] for image, known in self.documents.items() if known[0] and image in self.restored_images},
                **{image: attached_text.origin(image) for image in self.restored_images if attached_text.is_text(image)}}

    def document_tokens(self):
        """The tokens the text of each PDF the draft holds is estimated at, by its base64, where it goes as its text and
        that is known."""
        if not self._sends_text():
            return {}
        return {image: self._texts[image].tokens for image in self.restored_images
                if image in self._texts and self._texts[image].tokens}

    def stop_reading(self):
        """Give up what is being read of the draft's PDFs: the composer is going."""
        for found in self._texts.values():
            found.cancel.cancel()
        self._texts = {}

    def _read_texts(self):
        """Take out the text of each PDF of the draft that goes as its text, where it is not known; let go of those of
        the PDFs that went."""
        held = {image for image in self.restored_images if is_document(image)}
        for image in [image for image in self._texts if image not in held]:
            self._texts.pop(image).cancel.cancel()
        self._attached &= held
        if self._sends_text() and self.services is not None:
            for image in held - set(self._texts):
                self._read_text(image)

    def _read_text(self, encoded):
        """Take a PDF's text out on a thread of its own, which `pdf_text.SECONDS` or its removal ends: what is kept of it
        is its size and its pages with none. One just attached that has no text to send is taken off the draft, its
        reason said; one restored, or held as the model changed, stays and stops the send (`_refused_documents`). A send
        meanwhile is not held up: the engine takes the text out itself, and refuses the same."""
        found = self._texts[encoded] = _Text()
        model = self.get_selected_model()

        def read():
            tokens, empty, refused, scan = 0, (), '', False
            try:
                with _ONE:
                    if found.cancel.is_cancelled():
                        return
                    text = pdf_text.take_out(base64.b64decode(encoded), model, found.cancel)
                tokens, empty = estimate_tokens(pdf_text.block(text)), text.empty
            except RequestCancelled:
                return
            except pdf_text.Unsendable as exc:
                refused, scan = str(exc), exc.scan
            except (ValueError, binascii.Error) as exc:
                refused = str(exc)

            def deliver():
                if self._texts.get(encoded) is not found:
                    return False
                found.reading, found.tokens, found.empty, found.refused, found.scan = False, tokens, empty, refused, scan
                attached = encoded in self._attached
                self._attached.discard(encoded)
                if refused and attached and self._sends_text():
                    words = self._refusal(found)
                    self.restored_images = [image for image in self.restored_images if image != encoded]
                    self.update_image_preview()
                    self._toast(words)
                else:
                    self.update_image_preview()
                return False
            GLib.idle_add(deliver)
        threading.Thread(target=read, name='TureenPdfText', daemon=True).start()

    def _document(self, encoded):
        """(the name, the pages) of a PDF the draft holds: as counted when it was attached. One restored from a draft
        or a turn has no name, and no pages until a worker has counted them, once (`_count`): nothing of a PDF is
        decoded or parsed on the main loop."""
        if encoded not in self.documents:
            self.documents[encoded] = ('', None)
            self._count(encoded)
        return self.documents[encoded]

    def _count(self, encoded):
        """Count a restored PDF's pages on a worker; the preview, and so the estimate, are drawn again with them."""
        def count():
            try:
                pages = sent_files.pdf_pages(base64.b64decode(encoded))
            except (ValueError, binascii.Error):
                pages = None

            def deliver():
                name, known = self.documents.get(encoded, ('', None))
                if pages is not None and known is None and encoded in self.restored_images:
                    self.documents[encoded] = (name, pages)
                    self.update_image_preview()
                return False
            GLib.idle_add(deliver)
        if self.services is not None:
            self.services.control.submit(count)

    def add_images(self, images):
        """Attach more images, keeping those attached and those still being read."""
        self.restored_images.extend(images)
        self.update_image_preview()

    def restore_images(self, images, pages=None, names=None):
        """Hold `images` (base64) in place of what the draft held; `pages`, a PDF's stored count by its base64,
        where the daemon gave one: one with none is counted on a worker (`_document`); `names`, the PDFs' files', where a
        message being edited gave them."""
        self._image_generation += 1
        self.selected_image_paths = []
        self.restored_images = list(images)
        for image, count in (pages or {}).items():
            if image in self.restored_images and self.documents.get(image, ('', None))[1] is None:
                self.documents[image] = (self.documents.get(image, ('', None))[0], count)
        for image in self.restored_images if names else ():
            if names.get(image) and is_document(image):
                known = self._document(image)
                self.documents[image] = (known[0] or names[image], known[1])
        self.update_image_preview()

    def update_image_preview(self) -> None:
        """Updates the image preview UI based on selected paths."""
        self._read_texts()
        self.update_capability_controls()
        child = self.image_preview_box.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self.image_preview_box.remove(child)
            child = next_child

        # What is known of a PDF goes with it: removed, cleared, restored over or sent.
        held = set(self.restored_images)
        self.documents = {encoded: known for encoded, known in self.documents.items() if encoded in held}
        self._served &= held
        if not (self.selected_image_paths or self.restored_images):
            self.image_preview_scrolled.set_visible(False)
            self.image_label.set_text(_("No image selected"))
            self.clear_image_button.set_visible(False)
            self.entry.emit('changed')
            return

        self.image_preview_scrolled.set_visible(True)
        count = len(self.selected_image_paths) + len(self.restored_images)
        if any(not is_image(image) for image in self.restored_images):
            self.image_label.set_text(ngettext('{0} file selected', '{0} files selected', count).format(count))
        else:
            self.image_label.set_text(ngettext("{0} image selected", "{0} images selected", count).format(count))
        self.clear_image_button.set_visible(True)

        for path in self.selected_image_paths:
            try:
                with open(path, "rb") as f:
                    data = f.read()
                texture = image_files.texture(data)
                img_widget = Gtk.Picture.new_for_paintable(texture)
                img_widget.set_size_request(80, 80)
                img_widget.set_content_fit(Gtk.ContentFit.SCALE_DOWN)
                
                remove_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
                remove_btn.add_css_class("osd")
                remove_btn.add_css_class("circular")
                remove_btn.set_valign(Gtk.Align.START)
                remove_btn.set_halign(Gtk.Align.END)
                remove_btn.connect("clicked", self.on_remove_single_image_clicked, path)
                
                overlay = Gtk.Overlay()
                overlay.set_child(img_widget)
                overlay.add_overlay(remove_btn)
                
                self.image_preview_box.append(overlay)
            except GLib.Error as e:
                print(f"Error loading image preview for {path}: {e}")

        for index, encoded in enumerate(self.restored_images):
            if is_document(encoded):
                self.image_preview_box.append(self._document_chip(index, encoded))
                continue
            if attached_text.is_text(encoded):
                self.image_preview_box.append(self._text_chip(index, encoded))
                continue
            try:
                texture = image_files.texture(base64.b64decode(encoded))
                picture = Gtk.Picture.new_for_paintable(texture)
                picture.set_size_request(80, 80)
                picture.set_content_fit(Gtk.ContentFit.SCALE_DOWN)
                remove = Gtk.Button(icon_name='window-close-symbolic', halign=Gtk.Align.END, valign=Gtk.Align.START)
                remove.set_tooltip_text(_('Clear Image'))
                overlay = Gtk.Overlay(child=picture)
                overlay.add_overlay(remove)
                remove.connect('clicked', lambda button, n=index: self._remove_restored(n))
                self.image_preview_box.append(overlay)
            except (ValueError, GLib.Error):
                self.capability_notice.set_text(_('Could not restore an image. Remove it before sending.'))
                self.capability_notice.set_visible(True)
        self.entry.emit('changed')

    def _document_chip(self, index, encoded):
        """A PDF attached, as its preview: its name and its pages, and a button that removes it; it is not drawn. Where
        its text alone goes, the chip says so, and what is known of that text."""
        name, pages = self._document(encoded)
        chip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER,
                       css_classes=['card'], tooltip_text=name or None)
        chip.set_size_request(80, 80)
        lines = [ngettext('{0} page', '{0} pages', pages).format(pages)] if pages else []
        if self._sends_text():
            lines.append(_('Sent as text'))
            found = self._texts.get(encoded)
            if found is not None and found.reading:
                lines.append(_('Reading…'))
            elif found is not None and found.refused:
                lines.append(_('No text to send'))
            elif found is not None and found.empty:
                lines.append(ngettext('Page {0} has no text', 'Pages {0} have no text',
                                      len(found.empty)).format(pdf_text.ranges(found.empty)))
            told = _('This model does not read PDFs: the text alone is sent. Tables, columns and figures may be lost, '
                     'and a scan cannot be read.')
            chip.set_tooltip_text(f'{name}\n{told}' if name else told)
        chip.append(Gtk.Image(icon_name='x-office-document-symbolic', pixel_size=32, margin_top=6))
        chip.append(Gtk.Label(label=name or _('PDF'), ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=14,
                              margin_start=6, margin_end=6))
        for line in lines:
            chip.append(Gtk.Label(label=line, ellipsize=Pango.EllipsizeMode.END, max_width_chars=24,
                                  css_classes=['dim-label'], margin_start=6, margin_end=6,
                                  margin_bottom=6 if line is lines[-1] else 0))
        return self._removable(index, chip, _('Remove PDF'))

    def _text_chip(self, index, encoded):
        """A text a server gave, as its preview: its name, its server and its size, a button that removes it, and, where the tab
        can, one that saves it to a collection."""
        served = attached_text.origin(encoded)
        words = plain(attached_text.words(served))
        chip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, css_classes=['card'],
                       tooltip_text=words)
        chip.set_size_request(80, 80)
        chip.append(Gtk.Image(icon_name='text-x-generic-symbolic', pixel_size=32, margin_top=6))
        chip.append(Gtk.Label(label=words, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=3, max_width_chars=24,
                              ellipsize=Pango.EllipsizeMode.END, margin_start=6, margin_end=6, margin_bottom=6))
        overlay = self._removable(index, chip, _('Remove Text'))
        if self.save_text is not None and served.server:
            save = Gtk.Button(icon_name='folder-download-symbolic', halign=Gtk.Align.START, valign=Gtk.Align.START,
                              tooltip_text=_('Save to Collection…'))
            save.update_property([Gtk.AccessibleProperty.LABEL], [_('Save to Collection…')])
            save.connect('clicked', lambda button: self.save_text(attached_text.data_of(encoded), served))
            overlay.add_overlay(save)
        return overlay

    def _removable(self, index, chip, words):
        """`chip` under the button that removes the attachment `index`, which says so in `words`."""
        remove = Gtk.Button(icon_name='window-close-symbolic', halign=Gtk.Align.END, valign=Gtk.Align.START)
        remove.set_tooltip_text(words)
        overlay = Gtk.Overlay(child=chip)
        overlay.add_overlay(remove)
        remove.connect('clicked', lambda button, n=index: self._remove_restored(n))
        return overlay

    def _remove_restored(self, index):
        del self.restored_images[index]
        self.update_image_preview()

    def on_remove_single_image_clicked(self, btn: Gtk.Button, path: str) -> None:
        """Removes a single image from the selection."""
        if path in self.selected_image_paths:
            self.selected_image_paths.remove(path)
            self.update_image_preview()

    def on_clear_image_clicked(self, btn: Optional[Gtk.Button]) -> None:
        """Clears all selected images."""
        self._image_generation += 1
        self.selected_image_paths = []
        self.restored_images = []
        self.update_image_preview()
