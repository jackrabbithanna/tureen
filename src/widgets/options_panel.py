from gettext import gettext as _
from ..agent.presets import PROJECT_PLANS
from ..providers import LOCAL_SERVER
import math
from typing import Dict, Any, Callable, List, Optional
from gi.repository import Adw, Gtk, GObject, GLib, Pango
from ..run_words import plans_listing
from ..structured import request_format
from ..tools.host_search import NAME as WEB_SEARCH
from ..tools.host_search import listing as search_listing
from .json_view import SchemaEditor
from .tool_switches import ToolSwitches
from .tool_view import ToolsEditor
from ..tool_calling import parse_tools, InvalidTools
from .search import searchable
from .composer import Composer

# What a new chat starts with on (WP-379): the host's search and Tureen's tool that fetches a page.
START_TOOLS = ('fetch_url', WEB_SEARCH)
# The field of each sampling option, and the capability that some fields need.
OPTION_FIELDS = {'seed': 'seed_entry', 'temperature': 'temperature_entry', 'top_k': 'top_k_entry',
                 'top_p': 'top_p_entry', 'min_p': 'min_p_entry', 'num_ctx': 'num_ctx_entry',
                 'num_predict': 'num_predict_entry', 'stop': 'stop_entry'}
FIELD_FLAGS = {'top_k_entry': 'sampling_extras', 'min_p_entry': 'sampling_extras', 'num_ctx_entry': 'context_size',
               'top_logprobs_entry': 'logprobs'}

@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/widgets/options_panel.ui')
class OptionsPanel(Gtk.Box):
    """Common controls and reusable, adaptive chat settings: what holds them and reads them, and no part of a window
    itself. Its owner places its parts: the host's row (`host_row`), Tureen's tools and Manual Tools (`tools_box`), the
    output (`output_group`), the settings' groups (`settings_content`) and the line on what the host takes of them
    (`provider_notice`), as a chat's editor does on its pages (`tab.ChatEditor`), which says by `show_field` how a field
    with a wrong value is brought into view. A participant of a model-to-model conversation (`model_target`) has the
    groups in a dialog (`open_settings`), over `settings_parent`."""
    __gtype_name__ = 'OptionsPanel'
    __gsignals__ = {'tools-options-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    output_group = Gtk.Template.Child()
    output_dropdown = Gtk.Template.Child()
    schema_button = Gtk.Template.Child()
    tools_box = Gtk.Template.Child()
    tools_check = Gtk.Template.Child()
    tools_button = Gtk.Template.Child()
    tools_notice = Gtk.Template.Child()
    tureen_tools_heading = Gtk.Template.Child()
    tureen_tools_list = Gtk.Template.Child()

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.capabilities = LOCAL_SERVER
        self._provider = self._reason = None
        self._settings_dialog = None
        # Where the settings stand in a page, what brings one of their fields into view, the keyboard's focus in it; and
        # where they are a dialog's, the widget it is opened over.
        self.show_field: Optional[Callable[[Gtk.Widget], None]] = None
        self.settings_parent: Optional[Gtk.Widget] = None
        self._build_settings()
        # The window's directory of hosts, which the host list is read from.
        self.directory = None
        self.host_list: List[Dict[str, Any]] = []
        self.listing_hosts = False  # while the application selects a host, or puts the hosts in the drop-down
        self.schema_text = ''
        self._schema_dialog = None
        self._restoring_options = False
        self.tools_text = ''
        self._tools_dialog = None
        self.tools_available = False
        self.tool_support = None
        self.tools_loading = False
        # Whether the chat is in a project (`show_project_plans`); what the tool of its plans was switched to while it is in none; and the list
        # as it was given, which that tool is not in.
        self.in_project = self._plans_held = False
        self._listed_tools: Optional[list] = None
        self._listed_limit: Optional[int] = None
        # Tureen's own tools: those `tools/list` gives (None until it is read), a switch for each, and the names
        # switched on, in the order chosen. A name the list does not have is dropped once the list is read.
        # A chat's: an outside tool a chat may not use is listed and cannot be turned on.
        self.tool_switches = ToolSwitches(self.tureen_tools_list, self._tool_switched, chat=True)
        self.tool_search = Gtk.SearchEntry(placeholder_text=_('Search tools'), visible=False)
        self.tool_search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search tools')])
        self.tool_search.connect('search-changed', lambda entry: self.tool_switches.filter(entry.get_text()))
        self.tools_box.prepend(self.tool_search)
        # Those a new chat started with (`start_tools`) and nobody has touched since: a model reported to take no tools is
        # not sent them. One switched by hand is the person's.
        self.started: set = set()
        # Whether the person switched the host's search on since the chat's last turn was sent (a count of the times, 0 for
        # none): the next turn then asks about it again (`search_told`).
        self.search_switched = 0
        # The host's search (WP-254): a switch of its own, on in a new chat, shown for a model whose host can search
        # alone; on, the turn's tools name it (`tools.host_search`), and the chat asks once as Network access says.
        self.web_search_row = Adw.SwitchRow(title=_('Let the host search the web'),
                                            subtitle=search_listing()['description'])
        self.web_search_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'],
                                           visible=False)
        self.web_search_list.append(self.web_search_row)
        self.tools_box.insert_child_after(self.web_search_list, self.tureen_tools_list)
        self.web_search_row.connect('notify::active', self._search_switched)
        self.output_modes = ['text', 'json', 'schema']
        self.keep_alive_values = [None, 0, 300, 1800, -1, 'custom']
        self.output_dropdown.set_model(Gtk.StringList.new([_('Text'), _('JSON'), _('JSON Schema')]))
        self.keep_alive_dropdown.set_model(Gtk.StringList.new([
            _('Server default'), _('Unload after reply'), _('Five minutes'),
            _('Thirty minutes'), _('Indefinitely'), _('Custom seconds')]))
        self.output_dropdown.connect('notify::selected', self._format_changed)
        self.keep_alive_dropdown.connect('notify::selected', self._keep_alive_changed)
        self.schema_button.connect('clicked', self.edit_schema)
        self.tools_check.connect('toggled', self._tools_changed)
        self.tools_button.connect('clicked', self.edit_tools)
        self._format_changed()
        self._keep_alive_changed()
        self.provider_notice = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.append(self.provider_notice)

    def set_capabilities(self, capabilities, provider=None, reason=None):
        """Disable what the selected host or model lacks, and say why.

        `provider` is the host's own record where `capabilities` is one model's.
        `reason` replaces the explanation, for a panel that serves several targets.
        """
        self.capabilities = capabilities
        self._provider, self._reason = provider, reason
        self.output_dropdown.set_sensitive(capabilities.structured_output)
        self.output_dropdown.set_tooltip_text(None if capabilities.structured_output else self._why('structured_output'))
        self.memory_group.set_sensitive(capabilities.keep_alive)
        for name in {*OPTION_FIELDS.values(), *FIELD_FLAGS}:
            label, hint = self.field_hints[name]
            offered = self._offered(name)
            label.set_text(hint if offered else self._why(FIELD_FLAGS.get(name)))
            if name != 'top_logprobs_entry':
                getattr(self, name).get_parent().set_sensitive(offered)
        self.logprobs_check.set_sensitive(capabilities.logprobs)
        self._logprobs_changed()
        for widget in (self.tools_check, self.tools_button):
            widget.set_sensitive(capabilities.tools)
        self.tureen_tools_list.set_sensitive(capabilities.tools)
        self.tureen_tools_list.set_tooltip_text(None if capabilities.tools else self._why('tools'))
        self.web_search_list.set_visible(bool(capabilities.web_search))
        plan = (self.get_selected_host() or {}).get('provider') == 'chatgpt'
        self.web_search_row.set_subtitle(search_listing(plan)['description'])
        self.update_tools_notice()
        self.provider_notice.set_text(_(capabilities.options_notice) if capabilities.options_notice else '')
        self.provider_notice.set_visible(bool(capabilities.options_notice))
        self._format_changed()

    def _offered(self, name):
        """Whether the value of the field `name` can be sent to the selected host and model."""
        if name in FIELD_FLAGS:
            return getattr(self.capabilities, FIELD_FLAGS[name])
        return all(OPTION_FIELDS[key] != name for key in self.capabilities.left_out)

    def _why(self, flag):
        if self._reason:
            return self._reason
        # The host's type takes it, so it is this model that does not.
        if self._provider is not None and getattr(self._provider, flag or '', True):
            return _('Not available for this model.')
        return _('Not available on this server.')

    def _logprobs_changed(self, *args):
        self.top_logprobs_entry.get_parent().set_sensitive(self.logprobs_enabled())

    def logprobs_enabled(self):
        return self.capabilities.logprobs and self.logprobs_check.get_active()

    def output_mode(self):
        """The output mode a request is sent with."""
        return self.output_modes[self.output_dropdown.get_selected()] if self.capabilities.structured_output else 'text'

    def get_unsent(self):
        """What the panel holds for options the host or model lacks, as typed.

        Stored with the chat and never sent or checked; `load_options` puts it back.
        """
        limits = self.capabilities
        held = {key: getattr(self, name).get_text().strip() for key, name in OPTION_FIELDS.items()
                if not self._offered(name)}
        if not limits.logprobs and self.logprobs_check.get_active():
            held.update(logprobs=True, top_logprobs=self.top_logprobs_entry.get_text().strip())
        if not limits.structured_output:
            held['output_mode'] = self.output_modes[self.output_dropdown.get_selected()]
        if not limits.keep_alive:
            value = self.keep_alive_values[self.keep_alive_dropdown.get_selected()]
            held['keep_alive'] = self.keep_alive_entry.get_text().strip() if value == 'custom' else value
        if self.tools_available and not limits.tools and self.tools_check.get_active():
            held['tools_enabled'] = True
        # Not what the chat started with: nobody chose it.
        chosen = [name for name in self._tool_names if name not in self.started]
        if self.tools_available and not limits.tools and chosen:
            held['tool_names'] = chosen
        elif self._plans_held:  # sent with no turn while the chat is in no project (`show_project_plans`)
            held['tool_names'] = [PROJECT_PLANS]
        # Zero is a retention time; the rest are the defaults of an untouched panel.
        return {key: value for key, value in held.items() if value not in ('', None, 'text')}

    def snapshot_draft(self):
        return dict(fields={name: getattr(self, name).get_text() for name in self.field_errors},
            output=self.output_dropdown.get_selected(), retention=self.keep_alive_dropdown.get_selected(),
            stats=self.stats_check.get_active(), logprobs=self.logprobs_check.get_active(),
            tools=self.tools_check.get_active(), tools_text=self.tools_text, schema_text=self.schema_text,
            tool_names=[*self._tool_names, *([WEB_SEARCH] if self.web_search_row.get_active() else [])],
            **({'started': sorted(self.started)} if self.started else {}),
            **({'search_switched': True} if self.search_switched else {}))

    def restore_draft(self, settings):
        self._restoring_options = True
        try:
            for name, value in settings.get('fields', {}).items():
                if name in self.field_errors:
                    getattr(self, name).set_text(value)
            self.tools_text = settings.get('tools_text', '')
            self.schema_text = settings.get('schema_text', '')
            for key, widget in [('output', self.output_dropdown), ('retention', self.keep_alive_dropdown)]:
                widget.set_selected(settings.get(key, 0))
            for key, widget in [('stats', self.stats_check), ('logprobs', self.logprobs_check), ('tools', self.tools_check)]:
                widget.set_active(settings.get(key, key == 'stats'))
            names = settings.get('tool_names') or []
            self.set_tool_names(names)
            self.started = {name for name in settings.get('started') or () if name in names}
            self.search_switched = int(settings.get('search_switched') is True)
        finally:
            self._restoring_options = False

    def watch_draft(self, callback):
        for name in self.field_errors:
            getattr(self, name).connect('changed', callback)
        for widget in (self.output_dropdown, self.keep_alive_dropdown):
            widget.connect('notify::selected', callback)
        for widget in (self.stats_check, self.logprobs_check, self.tools_check):
            widget.connect('toggled', callback)
        self.connect('tools-options-changed', callback)

    def _build_settings(self):
        self.settings_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                       margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        self.field_errors = {}
        self.field_hints = {}
        self.host_dropdown = searchable(Gtk.DropDown(hexpand=True))
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda f, item: item.set_child(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=20)))
        factory.connect('bind', lambda f, item: item.get_child().set_text(item.get_item().get_string()))
        self.host_dropdown.set_factory(factory)
        self.host_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.host_row.append(Gtk.Label(label=_('Server'), xalign=0, mnemonic_widget=self.host_dropdown))
        self.host_row.append(self.host_dropdown)

        def group(title, description=''):
            value = Adw.PreferencesGroup(title=title, description=description)
            self.settings_content.append(value)
            return value

        def field(group, name, title, hint):
            entry = Composer(hexpand=True) if name == 'system_prompt_entry' else Gtk.Entry(hexpand=True)
            if isinstance(entry, Composer):
                entry.send_on_enter = False
            entry.set_placeholder_text(_('Server default'))
            entry.set_width_chars(8)
            setattr(self, name, entry)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                          margin_top=8, margin_bottom=8)
            box.append(Gtk.Label(label=title, xalign=0, wrap=True,
                                 wrap_mode=Pango.WrapMode.WORD_CHAR, mnemonic_widget=entry))
            box.append(entry)
            help_label = Gtk.Label(label=hint, xalign=0, wrap=True)
            box.append(help_label)
            self.field_hints[name] = (help_label, hint)
            error = Gtk.Label(xalign=0, wrap=True, visible=False)
            error.add_css_class('error')
            box.append(error)
            self.field_errors[name] = error
            entry.connect('changed', lambda *args: (error.set_visible(False), entry.remove_css_class('error')))
            group.add(box)

        system = self.system_group = group(_('System Instructions'))
        field(system, 'system_prompt_entry', _('System prompt'), _('Optional instructions applied to this conversation.'))
        self.system_prompt_entry.set_placeholder_text(_('Optional instructions'))
        limits = group(_('Generation Limits'), _('Blank fields use the server’s defaults.'))
        field(limits, 'num_ctx_entry', _('Context size (tokens)'), _('Maximum context available to the model; larger values need more memory.'))
        field(limits, 'num_predict_entry', _('Maximum output tokens'), _('Use −1 for unlimited output or −2 to fill the context.'))
        field(limits, 'stop_entry', _('Stop sequences'), _('Separate sequences with commas. Generation stops when one is produced.'))
        sampling = group(_('Sampling'))
        for name, title, hint in [
            ('temperature_entry', _('Temperature'), _('Higher values increase variation; zero is more predictable.')),
            ('seed_entry', _('Seed'), _('An integer used to initialize random sampling.')),
            ('top_k_entry', _('Top K'), _('Number of candidate tokens to consider.')),
            ('top_p_entry', _('Top P'), _('Cumulative probability cutoff, between 0 and 1.')),
            ('min_p_entry', _('Min P'), _('Minimum relative token probability, between 0 and 1.'))]:
            field(sampling, name, title, hint)
        memory = self.memory_group = group(_('Model Retention'))
        self.keep_alive_dropdown = Gtk.DropDown(hexpand=True)
        self.keep_alive_dropdown.set_factory(factory)
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=8, margin_bottom=8)
        row.append(Gtk.Label(label=_('Keep model loaded'), xalign=0, wrap=True,
                             mnemonic_widget=self.keep_alive_dropdown))
        row.append(self.keep_alive_dropdown)
        memory.add(row)
        field(memory, 'keep_alive_entry', _('Custom duration (seconds)'), _('Enter a positive whole number of seconds.'))
        self.keep_alive_row = self.keep_alive_entry.get_parent()
        diagnostics = group(_('Diagnostics'))
        self.stats_check = Gtk.CheckButton(active=True)
        self.stats_check.set_child(Gtk.Label(label=_('Show response statistics'),
                                            xalign=0, wrap=True, mnemonic_widget=self.stats_check))
        self.logprobs_check = Gtk.CheckButton()
        self.logprobs_check.set_child(Gtk.Label(label=_('Return token probabilities (logprobs)'),
                                               xalign=0, wrap=True, mnemonic_widget=self.logprobs_check))
        diagnostics.add(self.stats_check)
        diagnostics.add(self.logprobs_check)
        field(diagnostics, 'top_logprobs_entry', _('Top logprobs'), _('Number of alternative token probabilities, from 0 to 20.'))
        self.logprobs_check.connect('toggled', self._logprobs_changed)
        self._logprobs_changed()

    def field_error(self, name, message):
        widget = getattr(self, name)
        self.field_errors[name].set_text(message)
        self.field_errors[name].set_visible(True)
        widget.add_css_class('error')
        if self.show_field is not None:
            self.show_field(widget)
        else:
            self.open_settings()
            widget.grab_focus()
        raise ValueError(message)

    def open_settings(self, *args):
        if self.settings_parent is None or not isinstance(self.settings_parent.get_root(), Gtk.Window):
            return
        if self._settings_dialog is None:
            dialog = self._settings_dialog = Adw.Dialog(title=getattr(self, 'settings_title', _('Chat Settings')), content_width=600, content_height=660)
            toolbar = Adw.ToolbarView()
            header = Adw.HeaderBar()
            done = Gtk.Button(label=_('Done'), css_classes=['suggested-action'])
            done.connect('clicked', self._settings_done)
            header.pack_end(done)
            toolbar.add_top_bar(header)
            scroll = Gtk.ScrolledWindow(child=self.settings_content, hscrollbar_policy=Gtk.PolicyType.NEVER)
            toolbar.set_content(scroll)
            dialog.set_child(toolbar)
            def closed(*args):
                scroll.set_child(None)
                self._settings_dialog = None
            dialog.connect('closed', closed)
        self._settings_dialog.present(self.settings_parent)

    def _settings_done(self, *args):
        try:
            self.get_options_from_ui()
            self.get_keep_alive()
            self.get_logprobs()
        except ValueError:
            return
        self._settings_dialog.close()

    def close_dialogs(self):
        for dialog in (self._tools_dialog, self._schema_dialog, self._settings_dialog):
            if dialog is not None:
                dialog.close()

    def get_keep_alive(self):
        if not self.capabilities.keep_alive:
            return None
        value = self.keep_alive_values[self.keep_alive_dropdown.get_selected()]
        if value == 'custom':
            try:
                value = int(self.keep_alive_entry.get_text())
                if value <= 0:
                    raise ValueError()
            except ValueError:
                self.field_error('keep_alive_entry', _('Enter a positive whole number of seconds.'))
        return value

    def get_logprobs(self):
        text = self.top_logprobs_entry.get_text().strip()
        if not self.logprobs_enabled() or not text:
            return None
        try:
            value = int(text)
            if not 0 <= value <= 20:
                raise ValueError()
        except ValueError:
            self.field_error('top_logprobs_entry', _('Top logprobs must be between 0 and 20.'))
        return value

    def _tools_changed(self, *args):
        self.update_tools_notice()
        if not self._restoring_options:
            self.emit('tools-options-changed')
            if self.tools_check.get_active() and not self.tools_text.strip() and self.tools_check.get_mapped():
                GLib.idle_add(self._open_missing_tools)

    def _open_missing_tools(self):
        if (self.get_tools_options()['tools_enabled'] and self.tools_check.get_mapped()
                and not self.tools_text.strip() and self._tools_dialog is None):
            self.edit_tools()
        return False

    def update_tools_notice(self):
        try:
            count = len(parse_tools(self.tools_text)) if self.tools_text.strip() else 0
        except InvalidTools:
            count = 0
        enabled = self.tools_check.get_active()
        notice = _('Enabled tools: {0}. Results are supplied manually.').format(count) if enabled else _('Tool calling is off.')
        if not self.capabilities.tools:
            # Shown whether or not the box is ticked: it is why the box cannot be.
            notice, enabled = self._why('tools'), True
        elif enabled:
            if self.tools_loading:
                notice += ' ' + _('Checking tool support…')
            elif self.tool_support is False:
                notice += ' ' + _('This model reports no tool support; you can still test the API.')
            elif self.tool_support is None:
                notice += ' ' + _('Tool support is unknown.')
        self.tools_notice.set_text(notice)
        self.tools_notice.set_visible(enabled)

    # Tureen's own tools.

    # The list is the shared one (`tool_switches.ToolSwitches`); these name its parts as the panel always did.

    @property
    def tool_list(self):
        return self.tool_switches.tools

    @property
    def _tool_switches(self):
        return self.tool_switches.switches

    @property
    def _tool_names(self):
        return [*self.tool_switches.names, *([PROJECT_PLANS] if self._plans_held else [])]

    def show_project_plans(self, inside):
        """A chat in a project has a switch more, for the project's plans (WP-466). In none it is not there, and what it said is kept for when the
        chat is in one again, without a turn being sent with it."""
        if inside == self.in_project:
            return
        names = self._tool_names
        self.in_project = inside
        restoring, self._restoring_options = self._restoring_options, True
        try:
            self._list_tools()
            self._name_tools(names)
        finally:
            self._restoring_options = restoring

    def _list_tools(self):
        listed = self._listed_tools
        self.tool_switches.set_tool_list([*listed, plans_listing()] if listed is not None and self.in_project else listed, self._listed_limit)

    def _name_tools(self, names):
        self._plans_held = PROJECT_PLANS in names and not self.in_project
        self.tool_switches.set_names([name for name in names if name != WEB_SEARCH and (name != PROJECT_PLANS or self.in_project)])

    def set_tool_list(self, tools, limit=None):
        """Show a switch for each tool (`tools/list`, as the directory keeps it; None while it is not read), outside
        servers' grouped by server; `limit` the most outside tools a run may have. The names switched on that the list
        does not have are dropped, silently."""
        self._listed_tools, self._listed_limit = tools, limit
        self._list_tools()
        shown = bool(self.tool_list)
        self.tool_search.set_visible(shown)
        self.tureen_tools_heading.set_visible(shown)
        self.tureen_tools_list.set_visible(shown)

    def set_tool_names(self, names):
        """Switch on Tureen's tools `names` and no other: a draft's, or a turn's as it was sent. Before the list is
        read they are kept as given. The host's search among them is its own switch's."""
        names = list(names or ())
        self.started, self.search_switched = set(), 0
        restoring, self._restoring_options = self._restoring_options, True
        try:
            self.web_search_row.set_active(WEB_SEARCH in names)
        finally:
            self._restoring_options = restoring
        self._name_tools(names)

    def start_tools(self):
        """What a new chat has on (`START_TOOLS`): the start's, no choice of the person's."""
        self.set_tool_names(START_TOOLS)
        self.started = set(START_TOOLS)

    def _tool_switched(self):
        if not self._restoring_options:
            on = {*self._tool_names, *([WEB_SEARCH] if self.web_search_row.get_active() else [])}
            self.started &= on  # one switched off is the person's, on again too
            self.emit('tools-options-changed')

    def _search_switched(self, *_args):
        if not self._restoring_options and self.web_search_row.get_active():
            self.search_switched += 1
        self._tool_switched()

    def search_told(self, switched):
        """A turn sent said the search was switched on by hand, as `search_switched` counted then: not said again, unless
        it was switched since."""
        if self.search_switched == switched:
            self.search_switched = 0

    def tool_names(self):
        """The names of Tureen's tools a turn is sent with: those switched on, in the list's order, then the host's
        search where its switch is on and the model can (`searches`); none where the host or model cannot call tools, nor what
        the chat started with (`started`), untouched, where the model is reported to take none."""
        if not self.tools_available or not self.capabilities.tools:
            return []
        on = self.tool_switches.on()
        if self.tool_list is None:
            on = [name for name in self._tool_names if name in self.started]  # Tureen has them, listed yet or not
        names = [*on, *([WEB_SEARCH] if self.searches() else [])]
        return [name for name in names if name not in self.started] if self.tool_support is False else names

    def searches(self):
        """Whether the host's search is switched on, for a model whose host can search."""
        return bool(self.capabilities.web_search) and self.web_search_row.get_active()

    def tools_unread(self):
        """Whether Tureen's tools are switched on (by a draft, or a turn reopened) while their list is not read:
        a turn sent now would go without them. What a new chat starts with is sent all the same (`tool_names`)."""
        return (self.tool_switches.unread() and self.tools_available and self.capabilities.tools
                and any(name not in self.started for name in self._tool_names))

    def tools_on(self):
        """(how many of the tools' switches are on, of how many a chat can turn on): those a turn is sent with, the host's
        search and Manual Tools among them, the search where the model's host can; None while Tureen's tools are not
        read."""
        if self.tool_list is None:
            return None
        return (len(self.tool_names()) + int(self.get_tools_options()['tools_enabled']),
                len(self.tool_switches.choosable()) + int(bool(self.capabilities.web_search)) + 1)

    def tool_definitions(self):
        """The tools a turn is sent with, as a model is offered them: for the context estimate. The one that reads a project's plans is listed here with no
        schema (`run_words.plans_listing`) and is left out, so with it on the estimate is low by its definition; Count Exactly counts it."""
        found = {tool['name']: tool for tool in self.tool_list or ()}
        return [{'type': 'function', 'function': {'name': name, 'description': found[name]['description'],
                                                  'parameters': found[name]['inputSchema']}}
                for name in self.tool_names() if name in found and 'inputSchema' in found[name]]

    def edit_tools(self, *args, error=None):
        if not self.tools_available or not isinstance(self.tools_box.get_root(), Gtk.Window):
            return
        if self._tools_dialog is None:
            def apply(text):
                self.tools_text = text
                self._tools_changed()
            self._tools_dialog = ToolsEditor(self.tools_text, apply)
            self._tools_dialog.connect('closed', lambda *args: setattr(self, '_tools_dialog', None))
        if error:
            self._tools_dialog.show_error(error)
        self._tools_dialog.present(self.tools_box)

    def get_tools_options(self):
        enabled = self.tools_available and self.capabilities.tools and self.tools_check.get_active()
        return {'tools_enabled': enabled, 'tools_text': self.tools_text}

    def _format_changed(self, *args):
        schema_mode = self.capabilities.structured_output and self.output_dropdown.get_selected() == 2
        self.schema_button.set_visible(schema_mode)
        if (args and schema_mode and not self.schema_text.strip()
                and not self._restoring_options and self.output_dropdown.get_mapped()):
            # Let the dropdown finish handling selection before presenting a dialog.
            GLib.idle_add(self._open_missing_schema)

    def _open_missing_schema(self):
        if (self.capabilities.structured_output and self.output_dropdown.get_mapped()
                and self.output_dropdown.get_selected() == 2
                and not self.schema_text.strip() and self._schema_dialog is None):
            self.edit_schema()
        return False

    def _keep_alive_changed(self, *args):
        self.keep_alive_row.set_visible(self.keep_alive_dropdown.get_selected() == 5)

    def edit_schema(self, *args, error=None):
        if not isinstance(self.output_group.get_root(), Gtk.Window):
            return
        if self._schema_dialog is None:
            def apply(text):
                self.schema_text = text
            self._schema_dialog = SchemaEditor(self.schema_text, apply)
            self._schema_dialog.connect('closed', lambda *args: setattr(self, '_schema_dialog', None))
        if error:
            self._schema_dialog.show_error(error)
        self._schema_dialog.present(self.output_group)

    def get_request_settings(self):
        mode = self.output_mode()
        output_format = request_format(mode, self.schema_text)
        keep_alive = self.get_keep_alive()
        tools_options = self.get_tools_options()
        tools = parse_tools(self.tools_text) if tools_options['tools_enabled'] else None
        return dict(output_mode=mode, schema_text=self.schema_text, format=output_format,
                    keep_alive=keep_alive, tools=tools, **tools_options)

    def update_hosts(self) -> None:
        """Reloads the host list from the window's directory and updates the dropdown."""
        if not self.directory:
            return
        selected = self.get_selected_host()
        selected_id = selected['id'] if selected else None
        hosts = list(self.directory.hosts)
        self.host_list = hosts
        
        host_names = [h['name'] for h in hosts]
        if not host_names:
            host_names = [_("No hosts configured")]
        
        self.listing_hosts = True  # what the list selects is nobody's choice
        try:
            string_list = Gtk.StringList.new(host_names)
            self.host_dropdown.set_model(string_list)
        
            target_idx = 0
            for i, h in enumerate(hosts):
                if h.get('default', False):
                    target_idx = i
                    break
                
            for i, host in enumerate(hosts):
                if host['id'] == selected_id:
                    target_idx = i
                    break
            if hosts:
                self.host_dropdown.set_selected(target_idx)
        finally:
            self.listing_hosts = False

    def select_host_at(self, index: int) -> None:
        """Select a host in the drop-down, as the application does: what a person selects, they select there."""
        self.listing_hosts = True
        try:
            self.host_dropdown.set_selected(index)
        finally:
            self.listing_hosts = False

    def get_selected_host(self) -> Optional[Dict[str, Any]]:
        """Returns the currently selected host configuration."""
        if not self.host_list:
            return None
        idx = self.host_dropdown.get_selected()
        if idx != Gtk.INVALID_LIST_POSITION and idx < len(self.host_list):
            return self.host_list[idx]
        return None
        
    def get_options_from_ui(self) -> Dict[str, Any]:
        """Extracts Ollama generation options from the UI input fields."""
        options = {}
        key_names = OPTION_FIELDS
        def add_option(entry: Gtk.Entry, key: str, type_func: Callable[[str], Any]) -> None:
            # What the host or model lacks stays in its field, unchecked, and is left out of the request.
            text = entry.get_text().strip() if self._offered(key_names[key]) else ''
            if text:
                try:
                    val = type_func(text)
                    options[key] = val
                except ValueError:
                    self.field_error(key_names[key], _("Enter a valid number."))
                if isinstance(val, float) and not math.isfinite(val):
                    self.field_error(key_names[key], _("Enter a valid number."))
        
        add_option(self.seed_entry, 'seed', int)
        add_option(self.temperature_entry, 'temperature', float)
        add_option(self.top_k_entry, 'top_k', int)
        add_option(self.min_p_entry, 'min_p', float)
        add_option(self.top_p_entry, 'top_p', float)
        add_option(self.num_ctx_entry, 'num_ctx', int)
        add_option(self.num_predict_entry, 'num_predict', int)
        
        stop_text = self.stop_entry.get_text().strip() if self._offered('stop_entry') else ''
        if stop_text:
            stops = [s.strip() for s in stop_text.split(',') if s.strip()]
            if stops:
                options['stop'] = stops
        
        for key in ('temperature', 'top_k'):
            if options.get(key, 0) < 0:
                self.field_error(key_names[key], _("Value must not be negative."))
        for key in ('top_p', 'min_p'):
            if key in options and not 0 <= options[key] <= 1:
                self.field_error(key_names[key], _("Value must be between 0 and 1."))
        if 'num_ctx' in options and options['num_ctx'] <= 0:
            self.field_error('num_ctx_entry', _('Context size must be positive.'))
        if 'num_predict' in options and options['num_predict'] < -2:
            self.field_error('num_predict_entry', _('Max tokens must be -2, -1, or a nonnegative integer.'))
        return options

    def load_options(self, wire, view) -> None:
        """Populates the panel from stored WireOptions and ViewState.

        What was held and not sent goes back in its field, whatever the host takes now.
        """
        held = view.unsent
        mode = held.get('output_mode', view.output_mode)
        options = {**wire.options, **{key: held[key] for key in OPTION_FIELDS if key in held}}
        self._restoring_options = True
        self.tools_text = view.tools_text
        self.tools_check.set_active(view.tools_enabled or held.get('tools_enabled') is True)
        self.update_tools_notice()
        self.schema_text = view.schema_text
        self.output_dropdown.set_selected(self.output_modes.index(mode) if mode in self.output_modes else 0)
        self._restoring_options = False
        keep_alive = held.get('keep_alive', wire.keep_alive)
        if keep_alive in self.keep_alive_values:
            self.keep_alive_dropdown.set_selected(self.keep_alive_values.index(keep_alive))
        else:
            self.keep_alive_dropdown.set_selected(5)
            self.keep_alive_entry.set_text(str(keep_alive))
        self.stats_check.set_active(view.show_stats)
        self.seed_entry.set_text(str(options.get('seed', '')))
        self.temperature_entry.set_text(str(options.get('temperature', '')))
        self.top_k_entry.set_text(str(options.get('top_k', '')))
        self.top_p_entry.set_text(str(options.get('top_p', '')))
        self.min_p_entry.set_text(str(options.get('min_p', '')))
        self.num_ctx_entry.set_text(str(options.get('num_ctx', '')))
        self.num_predict_entry.set_text(str(options.get('num_predict', '')))
        
        stops = options.get('stop')
        if isinstance(stops, list):
            self.stop_entry.set_text(", ".join(stops))
        elif isinstance(stops, str):
            self.stop_entry.set_text(stops)
        else:
            self.stop_entry.set_text("")
            
        self.logprobs_check.set_active(wire.logprobs or held.get('logprobs') is True)
        top_logprobs = held.get('top_logprobs', wire.top_logprobs)
        if top_logprobs is not None:
            self.top_logprobs_entry.set_text(str(top_logprobs))
