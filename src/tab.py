"""The editor a chat, a single response and a comparison share: the composer, its connection, the options
panel, the sources, the context estimate, Compact… (a chat's alone, which shows it) and Discard Draft. It sends nothing and stores nothing: its owner
reads it, keeps its draft (`draft`, a DraftController the owner makes) and sends."""
from gettext import gettext as _, ngettext
import copy
import json
from typing import Any, Callable, Optional
from gi.repository import Adw, Gtk
from .context import describe_context, nearly_full, reached_words
from .records import WireOptions
from .sending import ComposerInput, ModelLimits, unavailable
from .widgets.source_views import KnowledgeControl

from .widgets.chat_input import ChatInput
from .widgets.options_panel import OptionsPanel


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/tab.ui')
class ChatEditor(Gtk.Box):
    """What a turn is written in. `mode` is 'chat' (tools and sources) or 'generate' (neither)."""
    __gtype_name__ = 'ChatEditor'

    chat_input: ChatInput = Gtk.Template.Child()
    options_panel: OptionsPanel = Gtk.Template.Child()
    advanced: Gtk.Expander = Gtk.Template.Child()
    options_box: Gtk.Box = Gtk.Template.Child()
    context_expander: Gtk.Expander = Gtk.Template.Child()
    context_label: Gtk.Label = Gtk.Template.Child()
    count_button: Gtk.Button = Gtk.Template.Child()
    offer_label: Gtk.Label = Gtk.Template.Child()
    compact_button: Gtk.Button = Gtk.Template.Child()
    discard_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, context, mode: str, discover_models=True, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.init_template()
        self.context = context
        self.mode = mode
        self.limits = ModelLimits(context)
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
        # A chat's turn takes a PDF, sent as its text to a model that reads none; a single response does not.
        self.chat_input.takes_documents = mode == 'chat'
        if mode == 'chat':
            self.chat_input.offer_choices()

        self.knowledge_control = KnowledgeControl(context, self._settings_edited)
        self.knowledge_control.set_visible(mode == 'chat')
        self.prepend(self.knowledge_control)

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
        self.chat_input.connection_box.prepend(self.options_panel.host_row)
        self.options_panel.update_hosts()
        # The settings button stands below the options, always in reach, not folded away with them.
        button = self.options_panel.settings_button
        self.options_panel.remove(button)
        button.set_margin_start(12)
        button.set_margin_top(6)
        self.insert_child_after(button, self.advanced)

        self.options_panel.host_dropdown.connect('notify::selected-item', self.on_host_changed)
        self.options_panel.connect('tools-options-changed', self._settings_edited)
        self.chat_input.connect('capabilities-changed', self._tool_capabilities_changed)
        self.on_host_changed()
        self._summarize_options()
        self.options_panel.watch_draft(self._settings_edited)
        self.chat_input.thinking_dropdown.connect('notify::selected', self._settings_edited)
        self.chat_input.connect('choice-changed', self._settings_edited)
        self.options_panel.host_dropdown.connect('notify::selected', self._settings_edited)
        self.chat_input.model_dropdown.connect('notify::selected', self._model_edited)
        self.context_expander.connect('notify::expanded', lambda *args: self.update_context())
        self.chat_input.entry.connect('changed', lambda *args: self.update_context())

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
        if hasattr(self, '_summary'):
            self._summary()

    def start_tools(self):
        """A new chat's: what it has on to begin with (`OptionsPanel.start_tools`), no edit of the person's."""
        self.options_panel.start_tools()
        self._summary()

    def _summarize_options(self):
        # The composer is shared with other views, which keep thinking beside the model. Here it stands above
        # the options, in sight without opening them, the speed and Reply Detail at its right for a model that has them.
        # Below each other in a narrow window.
        row = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        thinking = self.chat_input.detach_thinking()
        thinking.set_hexpand(True)
        row.append(thinking)
        for box in self.chat_input.detach_choices():
            row.append(box)
        self.insert_child_after(row, self.chat_input)
        def summary(*args):
            active = []
            # Only what a request is sent with; a held value for an option the model lacks is not active.
            mode = self.options_panel.output_dropdown.get_selected_item()
            if mode and self.options_panel.output_mode() != 'text':
                active.append(mode.get_string())
            tools = len(self.options_panel.tool_names())
            if tools:
                active.append(ngettext('{0} Tool', '{0} Tools', tools).format(tools))
            if self.options_panel.get_tools_options()['tools_enabled']:
                active.append(_('Manual Tools'))
            self.advanced.set_label(_('Options') + (': ' + ', '.join(active) if active else ''))
        self.options_panel.watch_draft(summary)
        self._summary = summary
        summary()

    # The context estimate.

    def update_context(self):
        """Estimate the context the draft would use, while the estimate is shown."""
        if self.context_expander.get_expanded() and self.estimate is not None:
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
        """A chat's line above Compact…: the next message would nearly fill the context, by `estimate`; None hides it."""
        self.offer_label.set_text(reached_words(estimate) if estimate is not None else '')
        self.offer_label.set_visible(estimate is not None)

    def show_estimate(self, estimate, expand):
        self.asked_count = False
        self._estimate_words = describe_context(estimate)
        self.context_label.set_text(self._estimate_words)
        if expand and nearly_full(estimate):
            self.context_expander.set_expanded(True)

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
            if self.draft.dirty:
                self.draft.changed()

    def _settings_edited(self, *args):
        if (self.draft is not None and not self.draft.restoring
                and not getattr(self.chat_input, '_setting_thinking', False)):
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

    def select_host(self, host_id):
        for index, host in enumerate(self.options_panel.host_list):
            if host['id'] == host_id:
                self.options_panel.host_dropdown.set_selected(index)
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
        if hasattr(self, '_summary'):
            self._summary()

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
        if self._tools_heard is not None:
            self._tools_heard()
            self._tools_heard = None
        self.set_sensitive(False)
