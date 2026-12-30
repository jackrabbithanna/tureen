"""The model manager: a host's models, those loaded in its memory, and pulling, unloading and deleting one, all
through the engine's calls (`models/...`, a pull as a job); and the details of one model, with its own settings at
their head: its edit format for an agent's run (step 7, WP-181), a row of the two forms (`agent.blocks.FORMAT`), and for
a chat model the context size the person gives it (step 14, WP-323, `agent.context.SIZE`), empty for none, with what the
host says of its context under it. Both are read and written with `modelSettings/get` and `modelSettings/set` in the
host's lane. On a gateway, the models it may ask in this one's place are chosen under them (step 16, WP-353,
`widgets.fallback_rows`), and a model priced over the host's ceiling says so, here and in the list. On a host that loads a
model when asked (LM Studio), whether it is loaded stands under them, with Load or Reload (WP-355, `widgets.load_row`). A refused
request's notice opens the manager at a model (`ModelManagerDialog.show_context_size`, WP-324), its context size's row
focused with the size the host named typed in, not applied."""
from gettext import gettext as _
from typing import Any, Callable, List, Dict, Optional
from gi.repository import Adw, Gtk, GLib
from .agent import blocks
from .agent import context as contexts
from . import fallbacks
from .directory import REATTACHED, gone
from .engine.errors import EngineError, ModelBusyError
from .providers.base import generates
from .records import region_words
from .widgets.fallback_rows import FallbackRows
from .widgets.feedback import ViewRequests
from .widgets.load_row import LoadRow
from .widgets.setting_rows import SettingRow
import json
from datetime import datetime


from .widgets import chatgpt
from .model_summary import capability_parts, ceiling_notice, ceiling_of, price_lines, region_notice


def running_model_subtitle(model):
    if 'instance' in model:
        # A host that loads several copies of a model says which each is and its context, and nothing of memory or expiry.
        name, context = model['instance'], model.get('context_length')
        return '\n'.join([*([_('Copy: {0}').format(name)] if name != model.get('name') else []),
                          *([_('Context: {0}').format(context)] if isinstance(context, int) else [])])

    def size(key):
        value = model.get(key)
        return GLib.format_size(value) if isinstance(value, int) and value >= 0 else _('Unavailable')
    context = model.get('context_length')
    context = str(context) if isinstance(context, int) and context >= 0 else _('Unavailable')
    try:
        expiry = datetime.fromisoformat(model['expires_at'].replace('Z', '+00:00')).astimezone().strftime('%x %X')
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        expiry = _('Unavailable')
    return _('Memory: {0} · VRAM: {1}\nContext: {2} · Expires: {3}').format(size('size'), size('size_vram'), context, expiry)

@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/model_details_view.ui')
class ModelDetailsView(Adw.Dialog):
    """Dialog for displaying detailed information about a model."""
    __gtype_name__ = 'ModelDetailsView'

    main_box: Gtk.Box = Gtk.Template.Child()

    def __init__(self, model_name: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.requests = ViewRequests(self)
        self.set_title(f"{_('Model Details')}: {model_name}")
        self.edit_format: Optional[SettingRow] = None  # the model's edit format row, once its manager adds it
        # Its context size's row and the words under it, shown once the details say it is a chat model.
        self.context_size: Optional[SettingRow] = None
        self.context_words: Optional[Gtk.Label] = None
        # On a gateway, the models it may ask in this one's place, shown likewise.
        self.fallbacks: Optional[FallbackRows] = None
        # On a host that loads a model when asked, whether it is loaded.
        self.load: Optional[LoadRow] = None

@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/model_manager.ui')
class ModelManagerDialog(Adw.Dialog):
    """Dialog for managing Ollama models (listing, info, deletion, pulling)."""
    __gtype_name__ = 'ModelManagerDialog'

    host_dropdown: Gtk.DropDown = Gtk.Template.Child()
    models_group: Adw.PreferencesGroup = Gtk.Template.Child()
    refresh_button: Gtk.Button = Gtk.Template.Child()
    pull_button: Gtk.Button = Gtk.Template.Child()
    model_stack = Gtk.Template.Child()
    running_group = Gtk.Template.Child()
    running_status = Gtk.Template.Child()

    def __init__(self, context, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.requests = ViewRequests(self)
        self.context = context
        self.engine = context.engine
        self.directory = context.directory
        self.model_rows: List[Adw.ActionRow] = []
        self.models: List[Dict[str, Any]] = []  # the chosen host's, as last listed
        self.host_list: List[Dict[str, Any]] = []
        self._fetch_cancel = None
        self._running_cancel = None
        self._running_pending = False
        self._poll_id = None
        # Each loaded model's row: (row, host, model, unload button, whether something in Tureen uses it). The row's
        # `instance` is its copy's id, on a host that loads several of a model.
        self._running_rows: List[Any] = []
        # The models this window is unloading, by server and name, which a tab will not send to meanwhile.
        self._unloading = self.directory.unloading
        # Of those, the one copy being unloaded where a host has several, by the same key.
        self._unloading_copies: Dict[Any, Any] = {}
        self.model_stack.connect('notify::visible-child-name', self._view_changed)
        self.connect('map', self._mapped)
        self.connect('unmap', self._unmapped)
        
        self.refresh_button.connect("clicked", self.on_refresh_clicked)
        self.pull_button.connect("clicked", self.on_pull_clicked)
        self.host_dropdown.connect("notify::selected-item", self.on_host_changed)
        
        self.update_hosts()

    def update_hosts(self) -> None:
        """Reloads the host list from the window's directory."""
        selected = self.get_selected_host()
        hosts = list(self.directory.hosts)
        self.host_list = hosts
        
        host_names = [h['name'] for h in hosts]
        string_list = Gtk.StringList.new(host_names)
        self.host_dropdown.set_model(string_list)
        
        target_idx = 0
        for i, h in enumerate(hosts):
            if h.get('default', False):
                target_idx = i
                break
        if selected:
            for i, h in enumerate(hosts):
                if h['id'] == selected['id']:
                    target_idx = i
                    break
        self.host_dropdown.set_selected(target_idx)
        self.fetch_models_for_selected_host()
        self._reset_running()
        self.refresh_running()

    def get_selected_host(self) -> Optional[Dict[str, Any]]:
        """Returns the currently selected host dictionary."""
        idx = self.host_dropdown.get_selected()
        if idx != Gtk.INVALID_LIST_POSITION and idx < len(self.host_list):
            return self.host_list[idx]
        return None

    def on_host_changed(self, dropdown: Gtk.DropDown, pspec: Any) -> None:
        """Callback for host selection changes."""
        self.fetch_models_for_selected_host()
        self._reset_running()
        self.refresh_running()

    def _capabilities(self):
        return self.directory.capabilities(self.get_selected_host())

    def on_refresh_clicked(self, btn: Gtk.Button) -> None:
        """Callback for the 'Refresh' button: what the tabs keep of every host's models is asked again too."""
        host = self.get_selected_host()
        if host and host.get('provider') == 'chatgpt':
            chatgpt.discover(self, self.directory, host, 'list', lambda found: self.update_models_list(found['models']),
                             lambda: not self.requests.closed and (self.get_selected_host() or {}).get('id') == host['id'])
            return
        self.directory.forget_models()
        if self.model_stack.get_visible_child_name() == 'running':
            self.refresh_running()
        else:
            self.fetch_models_for_selected_host()

    def _mapped(self, *args):
        if self._poll_id is None and self._capabilities().running_models:
            self._poll_id = GLib.timeout_add_seconds(5, self._poll_running)
        self.refresh_running()

    def _unmapped(self, *args):
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
            self._poll_id = None
        self._reset_running()

    def _view_changed(self, *args):
        running = self.model_stack.get_visible_child_name() == 'running'
        self.pull_button.set_visible(not running and self._capabilities().model_management)
        if running:
            self.refresh_running()
        else:
            self._reset_running()

    def _reset_running(self):
        if self._running_cancel:
            self._running_cancel.cancel()
        self._running_pending = False
        for row, *_rest in self._running_rows:
            self.running_group.remove(row)
        self._running_rows.clear()
        self.running_status.set_text('')

    def _poll_running(self):
        if not self._capabilities().running_models:
            self._poll_id = None
            return False
        self.refresh_running()
        return True

    def refresh_running(self):
        if (self.requests.closed or not self.get_mapped() or self.model_stack.get_visible_child_name() != 'running'
                or self._running_pending):
            return
        host = self.get_selected_host()
        if not self._capabilities().running_models:
            return
        if not host:
            self.running_status.set_text(_('No host configured.'))
            return
        self._running_pending = True
        cancel = self._running_cancel = self.requests.new_cancel()
        if not self._running_rows:
            self.running_status.set_text(_('Loading running models…'))
        def completed(models, error):
            self._running_pending = False
            if error:
                self.running_status.set_text(_('Could not refresh running models: {0}').format(error))
                return
            self.update_running_models(host, models)
        def fetch():
            try:
                models = self.engine.running_models({'hostId': host['id']})['models']
                self.requests.deliver(completed, models, None, cancellable=cancel)
            except EngineError as exc:
                self.requests.deliver(completed, [], str(exc), cancellable=cancel)
        self.directory.submit_for(host, fetch)

    def update_running_models(self, host, models):
        for row, *_rest in self._running_rows:
            self.running_group.remove(row)
        self._running_rows.clear()
        self.running_status.set_text('' if models else _('No models are loaded in memory.'))
        for model in models:
            name = model.get('name') or model.get('model')
            if not name:
                continue
            row = Adw.ActionRow(title=name, subtitle=running_model_subtitle(model), use_markup=False)
            button = Gtk.Button(label=_('Unload'), valign=Gtk.Align.CENTER,
                                tooltip_text=_('Release this model from memory; keep its downloaded files.'))
            button.connect('clicked', self.on_unload_clicked, host, name, model.get('instance'))
            row.add_suffix(button)
            self.running_group.add(row)
            row.instance = model.get('instance')
            self._running_rows.append((row, host, name, button, bool(model.get('busy'))))
        self._show_unload_buttons()

    def update_unload_buttons(self):
        """Something may have begun or stopped using a model: ask the host again."""
        self.refresh_running()

    def _show_unload_buttons(self):
        for row, host, model, button, busy in self._running_rows:
            key = self.directory.unloading_key(host, model)
            unloading = key in self._unloading
            button.set_sensitive(not busy and not unloading)
            button.set_label(_('Unloading…') if unloading and self._unloading_copies.get(key) == row.instance else _('Unload'))
            button.set_tooltip_text(_('A chat or embedding job is using this model in Tureen.') if busy else
                                    _('Release this model from memory; keep its downloaded files.'))

    def on_unload_clicked(self, button, host, model, instance=None):
        if not self._capabilities().running_models:
            return
        key = self.directory.unloading_key(host, model)
        if self.requests.closed or key is None or key in self._unloading:
            return
        self._unloading.add(key)
        self._unloading_copies[key] = instance
        self._show_unload_buttons()
        cancel = self.requests.new_cancel()
        def completed(error):
            self._unloading.discard(key)
            self._unloading_copies.pop(key, None)
            if self.requests.closed:
                return False
            self._show_unload_buttons()
            selected = self.get_selected_host()
            if selected and selected['id'] == host['id']:
                if error and not cancel.is_cancelled():
                    self.show_error(_('Could not unload model'), error)
                if self._running_cancel:
                    self._running_cancel.cancel()
                self._running_pending = False
                self.refresh_running()
            return False
        def unload():
            error = None
            try:
                self.engine.unload_model({'hostId': host['id'], 'model': model,
                                          **({'instance': instance} if instance else {})})
            except ModelBusyError:
                pass  # in use: the button says so once the list is read again
            except EngineError as exc:
                error = str(exc)
            finally:
                GLib.idle_add(completed, error)
        self.directory.submit_for(host, unload)

    def on_pull_clicked(self, btn: Gtk.Button) -> None:
        """Callback for the 'Pull' button."""
        host = self.get_selected_host()
        if not host or not self._capabilities().model_management:
            return
        dialog = PullModelDialog(self, host)
        dialog.present(self)

    def fetch_models_for_selected_host(self) -> None:
        """Fetches models from the currently selected host and updates the list."""
        if self._fetch_cancel is not None:
            self._fetch_cancel.cancel()
        self.update_models_list([])
        host = self.get_selected_host()
        caps = self._capabilities()
        cloud = not caps.running_models
        running_page = self.model_stack.get_page(self.model_stack.get_child_by_name('running'))
        if cloud:
            self.model_stack.set_visible_child_name('installed')
            self._reset_running()
            if self._poll_id is not None:
                GLib.source_remove(self._poll_id)
                self._poll_id = None
        running_page.set_visible(not cloud)
        self.model_stack.get_page(self.model_stack.get_child_by_name('installed')).set_title(
            _('Installed') if caps.model_management else _('Available Models'))
        self._view_changed()
        if self.get_mapped() and not cloud:
            self._mapped()
        if not host:
            return
        cancel = self._fetch_cancel = self.requests.new_cancel()
        generation = self.directory.model_generation(host)

        if generation is not None:
            self.update_models_list((self.directory.plan_list(host) or {}).get('models', []))
            return

        def deliver(models):
            if self.directory.current_models(host, generation):
                self.update_models_list(models)

        def thread_func() -> None:
            try:
                # As read from the host each time, not as the engine's catalog last had it.
                models = self.engine.list_models({'hostId': host['id'], 'kind': 'chat', 'refresh': True})['models']
                self.requests.deliver(deliver, models, cancellable=cancel)
            except EngineError as e:
                self.requests.deliver(self.show_error, _("Connection Error"), str(e), cancellable=cancel)
            
        self.directory.submit_for(host, thread_func)

    def update_models_list(self, models: List[Dict[str, Any]]) -> None:
        """Updates the UI with a new list of models."""
        for row in self.model_rows:
            self.models_group.remove(row)
        self.model_rows.clear()
        self.models = models
        
        for model in models:
            self.add_model_row(model)

    def add_model_row(self, model: Dict[str, Any]) -> None:
        """Adds a single model row to the preferences group."""
        row = Adw.ActionRow()
        if self.directory.model_generation(self.get_selected_host()) is not None:
            row.set_use_markup(False)
            row.set_title(model.get('display_name') or model['name'])
        else:
            row.set_title(model['name'])
        
        cloud = not self._capabilities().model_management
        details = model.get('details') or {}
        parts = [details.get('parameter_size'), details.get('format')]
        size = model.get('size')
        if not cloud and isinstance(size, (int, float)) and size >= 0:
            parts.insert(1, GLib.format_size(int(size)))
        said = (' | '.join(str(part) for part in parts if part) or
                (_(self.directory.type_of(self.get_selected_host()).label) if cloud else _('Unavailable')))
        over = ceiling_notice(model, ceiling_of(self.get_selected_host()))
        row.set_subtitle(f'{said}\n{over}' if over else said)
        
        info_btn = Gtk.Button.new_from_icon_name("dialog-information-symbolic")
        info_btn.set_valign(Gtk.Align.CENTER)
        info_btn.add_css_class("flat")
        info_btn.connect("clicked", self.on_model_info_clicked, model)
        info_btn.set_tooltip_text(_("Model Details"))
        row.add_suffix(info_btn)
        
        del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        del_btn.set_valign(Gtk.Align.CENTER)
        del_btn.add_css_class("flat")
        del_btn.connect("clicked", self.on_model_delete_clicked, model)
        del_btn.set_tooltip_text(_("Delete Model"))
        if not cloud:
            row.add_suffix(del_btn)
        
        self.models_group.add(row)
        self.model_rows.append(row)

    def on_model_info_clicked(self, btn: Gtk.Button, model: Dict[str, Any]) -> None:
        """Handles info button click to show model details."""
        host = self.get_selected_host()
        if not host:
            return
        if host.get('provider') == 'chatgpt':
            chatgpt.discover(self, self.directory, host, 'get', lambda found: self._show_details(host, model, plan=found),
                             lambda: not self.requests.closed and self.get_selected_host() == host, model['name'])
            return
        self._show_details(host, model)

    def show_context_size(self, host_id: str, name: str, offered: Optional[int] = None) -> None:
        """Choose the host `host_id` and show the details of its model `name`, its context size's row focused with
        `offered`, where given, typed into it and not applied. A host that is gone is said, and nothing is opened."""
        index = next((n for n, host in enumerate(self.host_list) if host['id'] == host_id), None)
        if index is None:
            self.show_error(_("Failed to fetch details"), _('This host was removed.'))
            return
        self.host_dropdown.set_selected(index)
        self._show_details(self.host_list[index], {'name': name}, lambda view: view.context_size.offer(offered))

    def _show_details(self, host: Dict[str, Any], model: Dict[str, Any],
                      then: Optional[Callable[[Any], None]] = None, plan=None) -> None:
        """Open the details of `model`, one of the host's list or its name alone; `then(view)` once its context size's
        row is shown."""
        if host.get('provider') == 'chatgpt' and plan is None:
            chatgpt.discover(self, self.directory, host, 'get', lambda found: self._show_details(host, model, then, found),
                             lambda: not self.requests.closed and self.get_selected_host() == host, model['name'])
            return
        view = ModelDetailsView(model['name'])
        view.main_box.append(self._model_settings(view, host, model['name']))
        most = self.directory.capabilities(host).fallback_models
        if most:
            view.fallbacks = self._fallback_rows(view, host, model['name'], most)
            view.main_box.append(view.fallbacks)
        if self.directory.capabilities(host).loads_models:
            view.load = LoadRow(self.engine, self.directory, view.requests, host, model['name'], lambda: refresh())
            for signal in ('closed', 'destroy'):
                view.connect(signal, view.load.stop)
            view.main_box.append(view.load)
        head = view.main_box.get_last_child()
        spinner = Gtk.Spinner()
        spinner.start()
        spinner.set_halign(Gtk.Align.CENTER)
        spinner.set_margin_top(24)
        spinner.set_margin_bottom(24)
        spinner.set_size_request(32, 32)
        view.main_box.append(spinner)
        view.present(self)
        cancel = view.requests.new_cancel()
        self.requests._cancellables.add(cancel)
        generation = self.directory.model_generation(host)

        def populate(data: Dict[str, Any]) -> None:
            if not self.directory.current_models(host, generation):
                view.close()
                return
            while view.main_box.get_last_child() is not head:  # the wait's spinner, or what was said before a load
                view.main_box.remove(view.main_box.get_last_child())
            # Opened by its name alone, the model is what the host's list, read meanwhile, says of it.
            selected = self.get_selected_host()
            listed = self.models if selected and selected['id'] == host['id'] else []
            self.populate_model_details(view, data, next((each for each in listed if each['name'] == model['name']),
                                                         model), host.get('region'), ceiling_of(host))

        def failed(message: str) -> None:
            view.close()  # which cancels what is still to be delivered: said here, not after it
            self.show_error(_("Failed to fetch details"), message)

        def thread_func() -> None:
            try:
                found = plan or self.engine.get_model({'hostId': host['id'], 'model': model['name']})
                data = found.get('details') or {}
                view.requests.deliver(self.directory.remember_model, host['id'], model['name'], found, generation,
                                      cancellable=cancel)
                view.requests.deliver(populate, data, cancellable=cancel)
                view.requests.deliver(self._show_context_size, view, host, data, then, cancellable=cancel)
                view.requests.deliver(self._show_fallbacks, view, host, model['name'], data, cancellable=cancel)
                if view.load is not None:
                    view.requests.deliver(view.load.begin, data.get('max_context_length'), cancellable=cancel)
            except EngineError as e:
                self.requests.deliver(failed, str(e), cancellable=cancel)

        def refresh() -> None:
            """What the host says of the model's context changed with a load."""
            def read():
                try:
                    data = self.engine.get_model({'hostId': host['id'], 'model': model['name']}).get('details') or {}
                except EngineError:
                    return  # the row of the load says what is wrong
                view.requests.deliver(populate, data, cancellable=cancel)
                view.requests.deliver(self._show_context_size, view, host, data, cancellable=cancel)
            self.directory.submit_for(host, read)

        self.directory.submit_for(host, thread_func)

    def _model_settings(self, view: Any, host: Dict[str, Any], name: str) -> Adw.PreferencesGroup:
        """The model's own settings in its details: its edit format and its context size, read once as the details open
        and each written as it is chosen or applied, a refusal said on its row. Choosing the edit tool again, emptying
        the size, or a row's reset, removes the model's own value. The size's row is hidden until the details say that
        the model chats (`_show_context_size`)."""
        params = {'hostId': host['id'], 'model': name}
        cancel = view.requests.new_cancel()
        self.requests._cancellables.add(cancel)

        def writer(row, key, none):
            def write(value):
                def work():
                    try:
                        self.engine.set_model_settings({**params, key: value})
                    except Exception as exc:  # refused, or the connection lost: shown, never silent
                        view.requests.deliver(row().refused, str(exc) or _('Error occurred.'), cancellable=cancel)
                        return
                    view.requests.deliver(row().refresh, value, None if value == none else 'model', cancellable=cancel)
                    if key == 'contextSize' and view.load is not None:
                        view.requests.deliver(view.load.give, value, cancellable=cancel)
                    GLib.idle_add(self.directory.model_settings_changed, host['id'], name)
                self.directory.submit_for(host, work)
            return write

        def read():
            try:
                found = self.engine.get_model_settings(params)
            except Exception as exc:
                for row in (form, size):
                    view.requests.deliver(row.failed, str(exc) or _('Error occurred.'), cancellable=cancel)
                return
            view.requests.deliver(form.refresh, found['editFormat'], found['layer'], cancellable=cancel)
            view.requests.deliver(size.refresh, found['contextSize'],
                                  None if found['contextSize'] is None else 'model', cancellable=cancel)
        write_form = writer(lambda: form, 'editFormat', blocks.TOOL)
        form: SettingRow = SettingRow(self.engine, lambda work: None, blocks.FORMAT, write=write_form,
                                      clear=lambda: write_form(blocks.TOOL), layer='model')
        write_size = writer(lambda: size, 'contextSize', None)
        size: SettingRow = SettingRow(self.engine, lambda work: None, contexts.SIZE, write=write_size,
                                      clear=lambda: write_size(None), layer='model',
                                      check=contexts.check_size)
        size.row.set_visible(False)
        words = Gtk.Label(wrap=True, xalign=0, visible=False, margin_top=6, margin_start=12, margin_end=12)
        words.add_css_class('dim-label')
        words.add_css_class('caption')
        size.row.update_relation([Gtk.AccessibleRelation.DESCRIBED_BY], [Gtk.AccessibleList.new_from_list([words])])
        view.edit_format, view.context_size, view.context_words = form, size, words
        group = Adw.PreferencesGroup()
        group.add(form.row)
        group.add(size.row)
        group.add(words)

        def close(*_args):
            for row in (form, size):  # a size typed and not applied is written
                row.close()
        view.connect('closed', close)
        self.directory.submit_for(host, read)
        return group

    def _show_context_size(self, view: Any, host: Dict[str, Any], details: Dict[str, Any],
                           then: Optional[Callable[[Any], None]] = None) -> None:
        """Show the context size's row where the model chats, and under it what the host says of the model's context
        and what the size does there; then `then(view)`."""
        if not generates(details):
            return
        per_request = self.directory.capabilities(host).context_size
        said = contexts.window(details, None, per_request)
        words = [contexts.SIZE.help()]
        if said.limit:
            words.append(_('The host reports {0}.').format(said.limit))
        elif said.most:
            words.append(_('The model takes at most {0}.').format(said.most))
        words.append(_('The size is sent to the host with each request, unless a chat’s own options name another.')
                     if per_request else
                     _('Load loads the model at this size. A model that the host loads by itself, because a request came '
                       'with none loaded, gets the host’s own size. Tureen reckons with yours, never with more than the '
                       'host reports.')
                     if self.directory.capabilities(host).loads_models else
                     _('It tells Tureen what to reckon with, never more than the host reports, and does not load the '
                       'model at that size.'))
        view.context_words.set_text(' '.join(words))
        view.context_size.row.set_visible(True)
        view.context_words.set_visible(True)
        if then is not None:
            then(view)

    def _fallback_rows(self, view: Any, host: Dict[str, Any], name: str, most: int) -> FallbackRows:
        """The rows of the models a gateway may ask in `name`'s place, each choice written as it is made."""
        def write(names):
            def work():
                try:
                    self.engine.set_model_settings({'hostId': host['id'], 'model': name, 'fallbacks': names})
                except Exception as exc:  # refused, or the connection lost: shown, never silent
                    view.requests.deliver(rows.refused, str(exc) or _('Error occurred.'), cancellable=cancel)
                    return
                view.requests.deliver(rows.show, names, cancellable=cancel)
                GLib.idle_add(self.directory.model_settings_changed, host['id'], name)
                self._judge_fallbacks(view, host, name, names, cancel)
            self.directory.submit_for(host, work)
        cancel = view.requests.new_cancel()
        self.requests._cancellables.add(cancel)
        rows = FallbackRows(most, write)
        return rows

    def _show_fallbacks(self, view: Any, host: Dict[str, Any], name: str, details: Dict[str, Any]) -> None:
        """Show the rows of the fallback models where the model chats, with those kept and the host's other chat models."""
        if view.fallbacks is None or not generates(details):
            return
        view.fallbacks.set_visible(True)
        cancel = view.requests.new_cancel()
        self.requests._cancellables.add(cancel)

        def read():
            try:
                kept = self.engine.get_model_settings({'hostId': host['id'], 'model': name})['fallbacks']
                view.requests.deliver(view.fallbacks.show, kept, cancellable=cancel)
                listed = self.engine.list_models({'hostId': host['id'], 'kind': 'chat'})['models']
            except Exception as exc:
                view.requests.deliver(view.fallbacks.refused, str(exc) or _('Error occurred.'), cancellable=cancel)
                return
            view.requests.deliver(view.fallbacks.offer, [each['name'] for each in listed if each['name'] != name],
                                  cancellable=cancel)
            self._judge_fallbacks(view, host, name, kept, cancel)
        self.directory.submit_for(host, read)

    def _judge_fallbacks(self, view: Any, host: Dict[str, Any], name: str, names: List[str], cancel: Any) -> None:
        """Read what the page says of the fallbacks `names`, on a worker; what cannot be read is said nothing of."""
        capabilities = self.directory.capabilities(host)

        def known(model):
            details = size = None
            try:
                size = self.engine.get_model_settings({'hostId': host['id'], 'model': model})['contextSize']
                details = self.engine.get_model({'hostId': host['id'], 'model': model}).get('details')
            except Exception:
                pass
            return fallbacks.of(model, details, capabilities, size)
        try:
            listed = [each['name'] for each in self.engine.list_models({'hostId': host['id'], 'kind': 'chat'})['models']]
        except Exception:
            listed = None
        own = known(name)
        view.requests.deliver(view.fallbacks.judge, own.details, own.window,
                              [known(each) for each in names], listed, cancellable=cancel)

    def show_error(self, title: str, msg: str) -> None:
        """Displays an error message dialog."""
        dialog = Adw.AlertDialog(
            heading=title,
            body=msg
        )
        dialog.add_response("close", _("Close"))
        dialog.present(self)

    def on_model_delete_clicked(self, btn: Gtk.Button, model: Dict[str, Any]) -> None:
        """Handles delete button click to remove a model: whether it is in use, and what of the knowledge library
        uses it, are read first, on a worker."""
        host = self.get_selected_host()
        if not host or not self._capabilities().model_management:
            return

        def read():
            try:
                found = self.engine.get_model({'hostId': host['id'], 'model': model['name'],
                                               'digest': model.get('digest', ''), 'details': False})
            except EngineError as exc:
                self.requests.deliver(self.show_error, _('Delete Failed'), str(exc))
                return
            self.requests.deliver(self._confirm_delete, host, model, found)
        self.context.services.control.submit(read)

    def _confirm_delete(self, host, model, found):
        if found['busy'] or found['unloading']:
            self.show_error(_('Model Is Busy'), _('Wait for active chats and embedding jobs before deleting this model.'))
            return
        usage = found['usedBy']
        body = _('Are you sure you want to delete {0}?').format(model['name'])
        cleanup = Gtk.CheckButton(label=_('Also delete matching vectors; keep source text'))
        if usage['indexes']:
            body += '\n\n' + _('Stored data using this model: {0} documents, {1} indexes, {2} vectors. Kept vectors can be used again with the same model digest on a compatible host.').format(usage['documents'], usage['indexes'], usage['vectors'])
        if usage['collections']:
            body += '\n\n' + _('Collections using this configuration: {0}. Deleting vectors keeps their documents and membership, but they will need embeddings rebuilt before searching.').format(usage['collections'])
            
        dialog = Adw.AlertDialog(
            heading=_("Delete Model?"),
            body=body
        )
        if usage['indexes']:
            dialog.set_extra_child(cleanup)
        dialog.set_default_response('cancel')
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        
        def on_response(d: Adw.AlertDialog, response: str) -> None:
            if response == "delete":
                params = {'hostId': host['id'], 'model': model['name'], 'digest': model.get('digest', ''),
                          'withEmbeddings': cleanup.get_active()}
                cancel = self.requests.new_cancel()
                def thread_func() -> None:
                    try:
                        self.engine.delete_model(params)
                        self.requests.deliver(self.fetch_models_for_selected_host)
                    except ModelBusyError as e:
                        self.requests.deliver(self.show_error, _('Model Is Busy'), str(e), cancellable=cancel)
                    except EngineError as e:
                        self.requests.deliver(self.show_error, _("Delete Failed"), str(e), cancellable=cancel)
                self.directory.submit_for(host, thread_func)
            d.close()
            
        dialog.connect("response", on_response)
        dialog.present(self)

    def populate_model_details(self, view: Any, show_data: Dict[str, Any], tag_data: Dict[str, Any],
                               region: Optional[str] = None, ceiling: Any = (None, None)) -> None:
        """Populates the model details window; `region` is the host's own, None for any, and `ceiling` its price ceiling
        (`ceiling_of`)."""
        
        def add_field(label: str, value: Any, collapsible: bool = False) -> None:
            if value is None or value == "":
                return
            
            if isinstance(value, (dict, list)):
                value_str = json.dumps(value, indent=2)
            else:
                value_str = str(value)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            
            if collapsible:
                expander = Gtk.Expander(label=label)
                expander.set_expanded(False)
                
                content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                content_box.add_css_class("card")
                content_box.add_css_class("margin-top-6")
                
                content_label = Gtk.Label(label=value_str)
                content_label.set_halign(Gtk.Align.START)
                content_label.set_xalign(0)
                content_label.set_wrap(True)
                content_label.set_selectable(True)
                content_label.add_css_class("margin-12")
                
                content_box.append(content_label)
                expander.set_child(content_box)
                box.append(expander)
            else:
                title_label = Gtk.Label(label=label)
                title_label.set_halign(Gtk.Align.START)
                title_label.add_css_class("heading")
                box.append(title_label)
                
                content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                content_box.add_css_class("card")
                
                content_label = Gtk.Label(label=value_str)
                content_label.set_halign(Gtk.Align.START)
                content_label.set_xalign(0)
                content_label.set_wrap(True)
                content_label.set_selectable(True)
                content_label.add_css_class("margin-12")
                
                content_box.append(content_label)
                box.append(content_box)
            
            view.main_box.append(box)

        # Priority properties from tags
        tag_keys = ["name", "model", "remote_model", "remote_host", "modified_at", "size", "digest"]
        for k in tag_keys:
            if k in tag_data:
                label = k.replace("_", " ").title()
                val = tag_data[k]
                if k == "size" and isinstance(val, (int, float)):
                    val = f"{val / (1024*1024*1024):.2f} GB ({val} bytes)"
                add_field(_(label), val)
        
        # Details from tags
        tag_details = tag_data.get("details") or {}
        detail_keys = ["format", "family", "families", "parameter_size", "quantization_level"]
        for k in detail_keys:
            if k in tag_details:
                label = f"Detail: {k.replace('_', ' ').title()}"
                add_field(_(label), tag_details[k])

        # Show properties (non-collapsible first)
        show_keys = ["parameters", "capabilities"]
        for k in show_keys:
            if k in show_data:
                label = k.replace("_", " ").title()
                add_field(_(label), show_data[k])

        # Shapes the application reads, not text: said in words, or left to the fields that hold the same.
        worded = {'pricing': (_('Pricing'), '\n'.join(filter(None, (*price_lines(show_data),
                                                                       ceiling_notice(show_data, ceiling))))),
                  'regions': (_('Regions'), '\n'.join(filter(None, (
                      ', '.join(region_words(name) for name in show_data.get('regions') or ()),
                      region_notice(show_data, region)))))}
        if isinstance(show_data.get('supports'), dict) and 'capabilities' not in show_data:
            worded['supports'] = (_('Capabilities'), ', '.join(capability_parts(show_data)))
        parameters = show_data.get('supported_parameters')
        if isinstance(parameters, list) and all(isinstance(name, str) for name in parameters):
            worded['supported_parameters'] = (_('Supported Parameters'), ', '.join(parameters))
        for label, value in worded.values():
            add_field(label, value)

        # Add everything else from both sources that hasn't been added yet
        merged = tag_data.copy()
        merged.update(show_data)
        
        # We'll also handle the collapsible ones later
        collapsible_keys = ["template", "license", "modelfile", "model_info"]
        already_added = set(tag_keys) | set(show_keys) | set(collapsible_keys) | {"details", "tensors", "advisory", "thinking_levels", "speeds", "verbosities"} | set(worded)
        
        for k, v in merged.items():
            if k not in already_added:
                label = k.replace("_", " ").title()
                add_field(_(label), v)

        # Collapsible properties at the bottom
        for k in collapsible_keys:
            if k in show_data:
                label = k.replace("_", " ").title()
                if k == "modelfile":
                    label = "Modelfile"
                add_field(_(label), show_data[k], collapsible=True)

@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/pull_model_dialog.ui')
class PullModelDialog(Adw.Dialog):
    """Dialog for pulling (downloading) a new model from a host."""
    __gtype_name__ = 'PullModelDialog'

    cancel_btn: Gtk.Button = Gtk.Template.Child()
    pull_btn: Gtk.Button = Gtk.Template.Child()
    model_name_entry: Gtk.Entry = Gtk.Template.Child()
    insecure_check: Gtk.CheckButton = Gtk.Template.Child()
    status_label: Gtk.Label = Gtk.Template.Child()
    status_textview: Gtk.TextView = Gtk.Template.Child()

    progress_bar = Gtk.Template.Child()

    def __init__(self, owner: Any, host: Dict[str, Any], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.requests = ViewRequests(self)
        # The model manager that opened this dialog, refreshed after a download.
        self.owner = owner
        self.engine = owner.engine
        self.services = owner.context.services
        self.host = host
        self.pulling: bool = False
        # The engine's job for the download, once `models/pull` has answered; its notices until then.
        self.job_id: Optional[str] = None
        self._early: List[Dict[str, Any]] = []
        self._cancel_asked = False
        self._unfollow = owner.directory.connect('jobs', self._job_notice)

        self.cancel_btn.connect("clicked", self.on_cancel_clicked)
        self.pull_btn.connect("clicked", self.on_pull_clicked)
        # Closed however (Escape too), a download still going is cancelled, as Cancel does.
        self.connect('closed', self._stop)

    def on_cancel_clicked(self, btn: Gtk.Button) -> None:
        """Handles cancel action, stops pulling if active."""
        self._stop()
        # Adw.Dialog.close() is only valid once the dialog has been presented.
        if self.get_parent() is not None:
            self.close()

    def _stop(self, *args):
        if self.pulling:
            self.pulling = False
            self._cancel_asked = True
            self._cancel_job()
        self._unfollow()
        self.requests.close()

    def _cancel_job(self):
        job_id = self.job_id
        if job_id is None:
            return  # asked again once `models/pull` answers
        def cancel():
            try:
                self.engine.cancel_job({'id': job_id})
            except EngineError:
                pass  # ended meanwhile
        self.services.control.submit(cancel)

    def on_pull_clicked(self, btn: Gtk.Button) -> None:
        """Starts the model pull process, as the engine's job."""
        model_name = self.model_name_entry.get_text().strip()
        if not model_name:
            return
            
        self.model_name_entry.set_sensitive(False)
        self.insecure_check.set_sensitive(False)
        self.pull_btn.set_sensitive(False)
        self.pulling = True
        
        buffer = self.status_textview.get_buffer()
        buffer.set_text("")
        self.status_label.set_text(_("Starting download…"))
        params = {'hostId': self.host['id'], 'model': model_name, 'insecure': self.insecure_check.get_active()}

        def pull():
            try:
                job_id = self.engine.pull_model(params)['jobId']
            except Exception as e:
                self.requests.deliver(self.update_status, {"error": str(e)})
                self.requests.deliver(self.pull_finished)
                return
            GLib.idle_add(self._started, job_id)
        self.services.control.submit(pull)

    def _started(self, job_id):
        self.job_id = job_id
        if self._cancel_asked:
            self._cancel_job()
        early, self._early = self._early, []
        for notice in early:
            self._job_notice(notice)
        return False

    def _job_notice(self, notice: Dict[str, Any]) -> None:
        """The engine's notice of a job: this dialog's download moved, or ended. Attached again, the job is read
        again: it went on, ended meanwhile, or went with a daemon that ended."""
        if notice.get(REATTACHED):
            if self.job_id is not None and self.pulling:
                self.owner.directory.call(self.engine.get_job, self._job_read, {'id': self.job_id})
            return
        if self.job_id is None:
            if self.pulling and 'state' in notice:
                self._early.append(notice)
            return
        if notice.get('id') != self.job_id or 'state' not in notice or self.requests.closed:
            return
        state = notice['state']
        if state == 'working':
            if not notice.get('status') and not notice['total']:
                return  # begun, or come out of the queue: nothing said yet
            response: Dict[str, Any] = {'status': notice.get('status', '')}
            if notice['total']:
                response.update(total=notice['total'], completed=notice['done'])
            self.update_status(response)
        elif state == 'failed':
            self.update_status({"error": notice.get('error', '')})
            self.pull_finished()
        elif state == 'completed':
            self.pull_finished()

    def _job_read(self, job, error):
        if not self.pulling or self.requests.closed:
            return
        if job is None and error is None:
            self.update_status({'error': gone()})
            self.pull_finished()
        elif job is not None and job.get('state') not in ('queued', 'working'):
            self._job_notice(job)

    def update_status(self, response: Dict[str, Any]) -> None:
        """Updates the status log in the UI."""
        buffer = self.status_textview.get_buffer()
        end_iter = buffer.get_end_iter()
        
        if "error" in response:
            buffer.insert(end_iter, f"{_('Error')}: {response['error']}\n")
            self.status_label.set_text(_("Error occurred."))
            return
            
        status = response.get("status", "")
        line = status
        if "total" in response and "completed" in response:
            total_mb = response["total"] / (1024 * 1024)
            completed_mb = response["completed"] / (1024 * 1024)
            line += f" ({completed_mb:.1f} MB / {total_mb:.1f} MB)"
            
        buffer.insert(end_iter, f"{line}\n")
        
        mark = buffer.create_mark(None, buffer.get_end_iter(), False)
        self.status_textview.scroll_to_mark(mark, 0.0, True, 0.0, 1.0)
        self.status_label.set_text(status)
        total = response.get('total', 0)
        completed = response.get('completed', 0)
        if total:
            self.progress_bar.set_fraction(min(1, max(0, completed / total)))
            self.progress_bar.set_text(_('{0:.0f}%').format(100 * completed / total))
        elif status == 'success':
            self.progress_bar.set_fraction(1)
            self.progress_bar.set_text(_('Download complete'))
        else:
            self.progress_bar.pulse()
            self.progress_bar.set_text(status)

    def pull_finished(self) -> None:
        """Cleans up after the pull process ends."""
        self.pulling = False
        self._unfollow()
        self.cancel_btn.set_label(_("Close"))
        self.cancel_btn.add_css_class("suggested-action")
        self.pull_btn.set_visible(False)
        parent = self.owner
        if parent and hasattr(parent, 'fetch_models_for_selected_host'):
            parent.fetch_models_for_selected_host()

# Translators: Dummy definitions for dynamic key extraction by xgettext
def _dummy_extractions():
    _("Name")
    _("Model")
    _("Remote Model")
    _("Remote Host")
    _("Modified At")
    _("Size")
    _("Digest")
    _("Detail: Format")
    _("Detail: Family")
    _("Detail: Families")
    _("Detail: Parameter Size")
    _("Detail: Quantization Level")
    _("Parameters")
    _("Capabilities")
    _("Template")
    _("License")
    _("Modelfile")
    _("Model Info")
    _("Context Length")
    _("Max Context Length")
    _("Max Completion Tokens")
    _("Reasoning")
