"""The editor a chat, a single response and a comparison share, under the conversation (WP-378): from the top the model's
row, the message with what is attached, the lines that are always in sight, and the pages of the settings under their
switcher, which a button and the handle over the editor fold away (`run_split.RunSplit`, as an agent's tab). It sends
nothing and stores nothing: its owner reads it, keeps its draft (`draft`, a DraftController the owner makes) and sends."""
from gettext import gettext as _
import copy
import json
from typing import Any, Callable, Optional
from gi.repository import Adw, GLib, Gtk
from .context import describe_context, full_words, nearly_full, reached_words
from .records import WireOptions
from .sending import ComposerInput, ModelLimits, unavailable
from .widgets.source_views import KnowledgeControl

from .widgets.chatgpt import PlanBar
from .widgets.chat_input import ChatInput
from .widgets.options_panel import OptionsPanel
from .widgets.run_split import RunSplit, page_scroller

# What of the tab's height the editor has to begin with: half, as an agent's.
SHARE = 1 / 2
# How many frames a field just shown is waited for before it is scrolled to (`ChatEditor._show_field`).
FRAMES = 60


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/tab.ui')
class ChatEditor(Gtk.Box):
    """What a turn is written in. `mode` is 'chat' (tools and sources), 'generate' (neither) or 'comparison' (sources, and
    no one model's row: its targets are the owner's).

    The pages, each in a scroller of its own (`page_scrollers`): Knowledge, Tools, Chat Settings and Context Estimate for a
    chat, the last two for a response, Knowledge and Chat Settings for a comparison. Folded (`fold`), they and their
    switcher are hidden and the rest stays; it is open to begin with, and its owner folds it for a chat reopened and once
    a message is taken. A wrong value at Send opens it at the field."""
    __gtype_name__ = 'ChatEditor'

    row: Adw.WrapBox = Gtk.Template.Child()
    fold_button: Gtk.ToggleButton = Gtk.Template.Child()
    menu_button: Gtk.MenuButton = Gtk.Template.Child()
    compact_button: Gtk.Button = Gtk.Template.Child()
    defaults_button: Gtk.Button = Gtk.Template.Child()
    discard_button: Gtk.Button = Gtk.Template.Child()
    chat_input: ChatInput = Gtk.Template.Child()
    # The lines by the message: the context nearly full, the sources searched, and the owner's.
    lines: Gtk.Box = Gtk.Template.Child()
    offer_line: Gtk.Box = Gtk.Template.Child()
    offer_label: Gtk.Label = Gtk.Template.Child()
    offer_button: Gtk.Button = Gtk.Template.Child()
    retrieving_label: Gtk.Label = Gtk.Template.Child()
    pages_box: Gtk.Box = Gtk.Template.Child()
    switcher: Adw.InlineViewSwitcher = Gtk.Template.Child()
    pages: Adw.ViewStack = Gtk.Template.Child()

    def __init__(self, context, mode: str, discover_models=True, look=None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.init_template()
        self.context = context
        self.mode = mode
        self.limits = ModelLimits(context)
        self.options_panel = OptionsPanel()
        self.split: Optional[RunSplit] = None  # the editor's place under the conversation (`place_under`)
        self._dragged = False  # while a drag of the handle folds or opens it (`fold`)
        # The owner's: its draft, and what estimates the context a draft would use (`(prompt, wire)`).
        self.draft: Any = None
        self.estimate: Optional[Callable[[str, WireOptions], None]] = None
        # Whether the context's lines are what the person asked with Count Exactly: its wait, its answer or its failure.
        self.asked_count = False
        self._estimate_words = ''
        # Whether the person chose settings (a draft of only those is kept).
        self._configured = False
        self.chat_input.services = context.services
        self.chat_input.directory = context.directory
        self.chat_input.discovery_enabled = discover_models
        self.chat_input.look = look  # the owner's `host_look.HostLook`
        # A chat's turn takes a PDF, sent as its text to a model that reads none; a single response does not.
        self.chat_input.takes_documents = mode == 'chat'
        if mode == 'chat':
            self.chat_input.offer_choices()

        self.knowledge_control = KnowledgeControl(context, self._settings_edited)
        self.knowledge_control.set_visible(mode != 'generate')

        self.options_panel.tools_available = mode == 'chat'
        self.options_panel.tools_box.set_visible(mode == 'chat')
        self.options_panel.directory = context.directory
        self._tools_heard = None
        if mode == 'chat':
            # Tureen's tools, as the window's directory keeps them; read again if it could not read them, and shown
            # when they come. The names a draft or a turn switched on wait for them.
            directory = context.directory
            self.options_panel.set_tool_list(directory.tools, getattr(directory, 'tool_limit', None))
            self._tools_heard = directory.connect('tools', self._tools_listed)
            if directory.tools is None:
                directory.reload_tools()
        # The offered line's words, and those of the message sent (`show_offer`, `show_sent`).
        self._offered = self._sent = ''
        self._draw_row()
        if mode == 'chat':
            self.chat_input.plan_bar = PlanBar(context.directory, self.on_host_changed)
            self.insert_child_after(self.chat_input.plan_bar, self.row)
        self._make_pages()
        self.options_panel.show_field = self._show_field
        self.options_panel.update_hosts()
        self.options_panel.host_dropdown.connect('notify::selected-item', self.on_host_changed)
        self.options_panel.connect('tools-options-changed', self._settings_edited)
        self.chat_input.connect('capabilities-changed', self._tool_capabilities_changed)
        self.on_host_changed()
        self.options_panel.watch_draft(self._title_pages)
        self.knowledge_control.toggle.connect('toggled', self._title_pages)
        self._title_pages()
        self.options_panel.watch_draft(self._settings_edited)
        self.chat_input.thinking_dropdown.connect('notify::selected', self._settings_edited)
        self.chat_input.connect('choice-changed', self._settings_edited)
        self.options_panel.host_dropdown.connect('notify::selected', self._host_edited)
        self.chat_input.model_dropdown.connect('notify::selected', self._model_edited)
        self.fold_button.connect('notify::active', lambda *args: self._folded())
        self.pages.connect('notify::visible-child-name', lambda *args: self.update_context())
        self.chat_input.entry.connect('changed', self._written)

    def _tools_listed(self):
        restoring = self.draft.restoring if self.draft is not None else False
        if self.draft is not None:
            self.draft.restoring = True  # the list coming is no edit of the person's
        try:
            self.options_panel.set_tool_list(self.context.directory.tools,
                                             getattr(self.context.directory, 'tool_limit', None))
        finally:
            if self.draft is not None:
                self.draft.restoring = restoring
        self._title_pages()

    def tools_changed(self):
        """The list of tools is another one, by nobody's switch."""
        self._title_pages()

    def start_tools(self):
        """A new chat's: what it has on to begin with (`OptionsPanel.start_tools`), no edit of the person's."""
        self.options_panel.start_tools()
        self._title_pages()

    # The model's row and the menu.

    def _draw_row(self):
        """The row over the message: the fold's button, the server, the model, Thinking, the speed and Reply Detail for a
        model that has them, each with its label at its left, the line that describes the model, and the menu. A
        comparison's holds Thinking alone between the two buttons: its targets have the rest."""
        model, thinking, speed, verbosity, described = self.chat_input.detach_row()
        controls = [thinking] if self.mode == 'comparison' else [
            self.options_panel.host_row, model, thinking, speed, verbosity]
        before = self.fold_button
        for box in controls:
            box.set_orientation(Gtk.Orientation.HORIZONTAL)
            box.set_spacing(6)
            box.get_first_child().set_valign(Gtk.Align.CENTER)
            self.row.insert_child_after(box, before)
            before = box
        if self.mode != 'comparison':
            described.set_valign(Gtk.Align.CENTER)
            described.set_margin_bottom(0)
            self.row.insert_child_after(described, before)
        for button in (self.compact_button, self.defaults_button, self.discard_button):
            button.get_child().set_xalign(0)
            button.connect('clicked', lambda _button: self.menu_button.popdown())

    # The pages.

    def _make_pages(self):
        panel = self.options_panel
        for part in (panel.tools_box, panel.output_group, panel.provider_notice):
            panel.remove(part)
        # The settings' groups, the output after the system instructions, with what the host takes of them.
        panel.settings_content.insert_child_after(panel.output_group, panel.system_group)
        panel.settings_content.insert_child_after(panel.provider_notice, panel.output_group)
        self.context_label = Gtk.Label(wrap=True, xalign=0, selectable=True)
        self.count_button = Gtk.Button(label=_('Count Exactly'), halign=Gtk.Align.START, visible=False, tooltip_text=_(
            'Sends the draft, its attachments and the chat so far to the host to be counted. Nothing is answered, and it '
            'costs nothing.'))
        measured = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12)
        measured.append(self.context_label)
        measured.append(self.count_button)
        panel.tools_box.set_margin_start(12)
        panel.tools_box.set_margin_end(12)
        made = {'knowledge': (_('Knowledge'), self.knowledge_control), 'tools': (_('Tools'), panel.tools_box),
                'settings': (_('Chat Settings'), panel.settings_content), 'context': (_('Context Estimate'), measured)}
        names = {'chat': ('knowledge', 'tools', 'settings', 'context'), 'generate': ('settings', 'context'),
                 'comparison': ('knowledge', 'settings')}[self.mode]
        self.page_scrollers = {}
        for name in names:
            title, child = made[name]
            scroller = self.page_scrollers[name] = page_scroller(child)
            self.pages.add_titled(scroller, name, title)
        self.pages.set_visible_child_name({'chat': 'tools', 'generate': 'settings'}.get(self.mode, 'knowledge'))

    def _title_pages(self, *args):
        """The titles that say what is on: how many of the tools' switches, once the tools are read, and Knowledge."""
        if 'tools' in self.page_scrollers:
            on = self.options_panel.tools_on()
            self.pages.get_page(self.page_scrollers['tools']).set_title(
                _('Tools') if on is None else _('Tools: {on}/{total}').format(on=on[0], total=on[1]))
        if 'knowledge' in self.page_scrollers:
            self.pages.get_page(self.page_scrollers['knowledge']).set_title(
                _('Knowledge: On') if self.knowledge_control.toggle.get_active() else _('Knowledge'))

    def show_page(self, name):
        """The page `name` shown, the editor opened for it where it is folded."""
        self.fold(False)
        self.pages.set_visible_child_name(name)

    def _show_field(self, field):
        """A field of Chat Settings with a wrong value: its page shown, the keyboard's focus in it, and the page scrolled to
        it once both have a height."""
        self.show_page('settings')
        field.grab_focus()
        viewport, frames = self.page_scrollers['settings'].get_child(), iter(range(FRAMES))

        def scroll(*_args):
            if viewport.get_height() > 0 and field.get_height() > 0:
                viewport.scroll_to(field.get_parent(), None)  # with its title and what is wrong with it
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_REMOVE if next(frames, None) is None else GLib.SOURCE_CONTINUE
        self.add_tick_callback(scroll)

    def set_editing(self, editing):
        """Whether the tools and the settings may be changed."""
        for part in (self.options_panel.tools_box, self.options_panel.settings_content):
            part.set_sensitive(editing)

    # The pages folded away and opened again.

    def place_under(self, top):
        """The editor under `top`, the conversation, with the handle between them: the paned to put in the tab."""
        self.split = RunSplit(top, self, share=SHARE, dragged=lambda folded: self.fold(folded, dragged=True),
                              opens=lambda: sum(part.measure(Gtk.Orientation.VERTICAL, -1)[0]
                                                for part in (self.switcher, self.pages)))
        self.split.fold(self.folded)
        return self.split

    @property
    def folded(self) -> bool:
        return not self.fold_button.get_active()

    def fold(self, folded: bool = True, dragged: bool = False) -> None:
        """Fold the pages away, or open them, as the button does; `dragged`, as a drag of the handle did, which does
        nothing where the button is not there (a comparison being answered, whose editor holds Stop All alone)."""
        if dragged and not self.row.get_visible():
            return
        self._dragged = dragged
        try:
            self.fold_button.set_active(not folded)
        finally:
            self._dragged = False

    def _folded(self):
        """The button pressed, or the pages folded or opened for it: the focus, where it was in them, is the button's."""
        folded = self.folded
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if folded and focus is not None and focus.is_ancestor(self.pages_box):
            self.fold_button.grab_focus()  # before what holds the focus is hidden, which would leave it nowhere
        self.pages_box.set_visible(not folded)
        if self.split is not None:
            self.split.fold(folded, self._dragged)
        self.update_context()

    # The context estimate.

    def _written(self, *args):
        if self._sent and self.chat_input.entry.read_draft():  # not as a sent message leaves the composer empty
            self.show_sent(None)
        self.update_context()

    def update_context(self):
        """Estimate the context the draft would use, while the estimate is shown: its page, the pages not folded away."""
        if (not self.folded and self.pages.get_visible_child_name() == 'context' and self.estimate is not None):
            self.estimate(self.chat_input.entry.read_draft(), self.draft_wire())

    def draft_wire(self):
        """What the draft would be sent with, as the estimate measures it (a WireOptions)."""
        panel = self.options_panel
        options = {}
        for name in ('num_ctx', 'num_predict'):
            try:
                options[name] = int(getattr(panel, name + '_entry').get_text())
            except ValueError:
                pass
        # A draft is measured by the text of its tools and schema, valid or not, and Tureen's tools switched on.
        tureens = panel.tool_definitions()
        return WireOptions(options=options, system=panel.system_prompt_entry.get_text(),
                           tools=panel.tools_text + (json.dumps(tureens, ensure_ascii=False) if tureens else ''),
                           format=panel.schema_text)

    def show_offer(self, estimate):
        """A chat's line by the message, with Compact…: the next message would nearly fill the context, by `estimate`; None
        takes it back."""
        self._offered = reached_words(estimate) if estimate is not None else ''
        self._show_line()

    def show_sent(self, estimate):
        """The same line, for a message sent: it nearly fills the context, by `estimate`; it stays until another is written.
        None, or an estimate that leaves room, takes it back."""
        self._sent = full_words(estimate) if estimate is not None and nearly_full(estimate) else ''
        self._show_line()

    def _show_line(self):
        words = self._offered or self._sent
        self.offer_label.set_text(words)
        self.offer_line.set_visible(bool(words))

    def show_estimate(self, estimate, sent):
        """The estimate of the draft, or, `sent`, of a message sent, which the line by the message tells of too."""
        self.asked_count = False
        self._estimate_words = describe_context(estimate)
        self.context_label.set_text(self._estimate_words)
        if sent:
            self.show_sent(estimate)

    def show_count(self, estimate=None, error=None):
        """What Count Exactly came to, in the estimate's place: `estimate` with the host's count; or `error`, why there is
        none, above the estimate; with neither, that it is asked."""
        self.asked_count = True
        said = (describe_context(estimate) if estimate is not None else _('Counting…') if error is None else
                '\n'.join(filter(None, (_('The request could not be counted: {0}').format(error), self._estimate_words))))
        self.context_label.set_text(said)

    def drop_count(self):
        """The draft is no longer what was counted: the estimate again."""
        if self.asked_count:
            self.asked_count = False
            self.context_label.set_text(self._estimate_words)
            self.update_context()

    def counts(self):
        """Whether the host chosen counts a request before it is sent, and a model is chosen."""
        host = self.options_panel.get_selected_host()
        return bool(self.mode == 'chat' and host and self.chat_input.get_selected_model()
                    and self.context.directory.capabilities(host).exact_count)

    # The draft.

    def _model_edited(self, *args):
        if self.chat_input.get_selected_model() and self.draft is not None:
            # Model discovery is not an explicit settings edit.
            if not self.draft.restoring and not self.chat_input.listing:
                self.draft.chosen = True
            if self.draft.dirty:
                self.draft.changed()

    def _host_edited(self, *args):
        if not self.options_panel.listing_hosts:
            self._settings_edited()
            return
        # The hosts were listed again, as one was added, changed or removed: no setting the person changed.
        if self.draft is not None and self.draft.dirty:
            self.draft.changed()
        self.drop_count()

    def _settings_edited(self, *args):
        if (self.draft is not None and not self.draft.restoring
                and not getattr(self.chat_input, '_setting_thinking', False)):
            self._configured = True
            self.draft.chose()
            self.drop_count()

    def use_collections(self, options):
        """Answer from these sources, as another view asks (Use in Chat on a project's page): kept with the draft, and no setting the
        person changed (`DraftController.chose`), so that no question about a project's settings, which hold no sources, follows."""
        self.knowledge_control.load(options)
        self._configured = True
        self.draft.changed()
        self.drop_count()

    def read_draft(self):
        host = self.options_panel.get_selected_host()
        return dict(text=self.chat_input.entry.read_draft(), images=self.chat_input.get_images(),
                    settings=dict(panel=self.options_panel.snapshot_draft(), host_id=host['id'] if host else None,
                                  model=self.chat_input.get_selected_model(),
                                  thinking=self.chat_input.get_thinking_value(),
                                  **self.chat_input.choices(),
                                  knowledge=copy.deepcopy(self.knowledge_control.options),
                                  query_override=self.knowledge_control.query.get_text(),
                                  _configured=self._configured))

    def restore_draft(self, draft):
        """Show a saved draft: its text, images and settings. The owner holds its draft's `restoring`."""
        settings = draft.get('settings', {})
        self._configured = settings.get('_configured', False)
        self.options_panel.restore_draft(settings.get('panel', {}))
        self.knowledge_control.load(settings.get('knowledge', {}))
        self.knowledge_control.query.set_text(settings.get('query_override', ''))
        self.select_host(settings.get('host_id'))
        self.chat_input.pending_model_selection = settings.get('model')
        self.chat_input.load_thinking_val(settings.get('thinking'))
        self.on_host_changed()
        self.chat_input.load_choices(settings.get('speed'), settings.get('verbosity'))
        self.chat_input.entry.restore_draft(draft.get('text', ''))
        self.chat_input.restore_images(draft.get('images', []), draft.get('pages'))

    def clear_draft(self, query=True):
        """Empty the composer, as a sent draft leaves it, the sources' query too; Discard Draft leaves the query
        (`query` False). The settings stay."""
        self.chat_input.entry.clear_draft()
        self.chat_input.restore_images([])
        if query:
            self.knowledge_control.query.set_text('')
        self._configured = False

    def load_settings(self, settings):
        """Show a request's settings (a RequestSettings): its host and model, options, system prompt, thinking,
        speed, Reply Detail and sources, as a conversation reopened shows its last turn's."""
        self.options_panel.load_options(settings.wire, settings.view)
        self.options_panel.system_prompt_entry.set_text(settings.wire.system or '')
        self.knowledge_control.load(settings.view.knowledge)
        self.chat_input.load_thinking_val(settings.wire.thinking)
        target = settings.target
        if target is not None:
            self.select_host(target.host_id)
            if target.model:
                self.chat_input.pending_model_selection = target.model
                self.chat_input.select_model(target.model)
        self.chat_input.load_choices(settings.wire.speed, settings.wire.verbosity)

    def choose(self, host_id, model):
        """The host and the model chosen for the person, as soon as the host has listed it. The owner holds its draft's
        `restoring`."""
        self.select_host(host_id)
        self.chat_input.pending_model_selection = model
        self.on_host_changed()

    def select_host(self, host_id):
        for index, host in enumerate(self.options_panel.host_list):
            if host['id'] == host_id:
                self.options_panel.select_host_at(index)
                return

    def read_input(self, prompt):
        """What the composer and panel hold now, to be sent; the panel raises for tools or a schema that cannot
        be read."""
        panel = self.options_panel
        options = panel.get_options_from_ui()
        request = panel.get_request_settings()
        return ComposerInput(
            prompt=prompt, images=tuple(self.chat_input.get_images()), host=panel.get_selected_host(),
            model=self.chat_input.get_selected_model(), thinking=self.chat_input.get_thinking_value(),
            speed=self.chat_input.speed, verbosity=self.chat_input.verbosity, options=options, request=request,
            system=panel.system_prompt_entry.get_text().strip() or None,
            logprobs=panel.logprobs_enabled(), top_logprobs=panel.get_logprobs(),
            show_stats=panel.stats_check.get_active(), knowledge=copy.deepcopy(self.knowledge_control.options),
            query_override=self.knowledge_control.query.get_text().strip(), unsent=panel.get_unsent(),
            image_support=self.chat_input.image_support,
            capabilities_loading=self.chat_input.capabilities_loading)

    def local_options(self):
        # With what is held and not sent, or a ticked box the model cannot take would be stored as cleared.
        return dict(self.options_panel.get_tools_options(), knowledge=copy.deepcopy(self.knowledge_control.options),
                    unsent=self.options_panel.get_unsent())

    # The host and the model.

    def on_host_changed(self, *args):
        if not self.chat_input.discovery_enabled:
            return
        host = self.options_panel.get_selected_host()
        self.show_limits()
        self.chat_input.set_unavailable(unavailable(self.context.directory.capabilities(host), self.mode)
                                        if host else '')
        self.chat_input.fetch_models(host)

    def show_limits(self):
        """Offer in the panel what the selected host and model take; sending checks the same record."""
        if not self.chat_input.discovery_enabled:
            return  # Another view sets the panel for its own targets.
        host = self.options_panel.get_selected_host()
        self.options_panel.set_capabilities(self.limits.of(host, self.chat_input.get_selected_model()),
                                            self.context.directory.capabilities(host))
        self._title_pages()

    def update_hosts(self):
        self.options_panel.update_hosts()
        self.on_host_changed()

    def _tool_capabilities_changed(self, *args):
        self.options_panel.tool_support = self.chat_input.tool_support
        self.options_panel.tools_loading = self.chat_input.capabilities_loading
        self.show_limits()  # and says how many tools a turn is sent with, by what the model takes
        self.options_panel.update_tools_notice()

    # Closing.

    def close_dialogs(self):
        self.chat_input.cancel_fetches()
        self.knowledge_control.close_dialog()
        self.options_panel.close_dialogs()

    def close(self):
        """Close for good: a dialog that saves as it closes is not listened to."""
        self.knowledge_control.close_dialog(dispose=True)
        self.close_dialogs()
        self.chat_input.stop_reading()
        if self.split is not None:
            self.split.forget()
        if self._tools_heard is not None:
            self._tools_heard()
            self._tools_heard = None
        self.set_sensitive(False)
