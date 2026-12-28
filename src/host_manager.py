"""The host manager and the host editor: the hosts the engine keeps (`hosts/...`), each added, edited, tested and
removed through its calls, and the types a host may be as `hosts/list` gives them."""
import re
from decimal import Decimal
from gettext import gettext as _
from typing import Any, List, Dict, Optional
from gi.repository import Adw, Gtk, GLib, GObject, Pango
from .engine.errors import CredentialRefusedError
from .host_account import account_lines
from .keys import CredentialError, check_key
from .providers import ProviderError, on_this_machine, validate_url
from .records import (ceiling_refused, is_ceiling, keep_nothing_title, max_input_title, max_output_title, no_training_title,
                      region_words)
from .widgets import chatgpt
from .widgets.feedback import ViewRequests

def fallback_title():
    return _('Let another model answer a declined request')


def fallback_words():
    return _('Where the model has one, a request it declines is passed to another model of this host, and the reply '
             'names the model that answered.')


def cache_title():
    return _('Keep an Agent Run’s Cache for an Hour')


def cache_words():
    return _('Writing to the cache then costs 2 times the input’s price and not 1.25, so it pays only where a run waits '
             'more than five minutes, for an approval, a long command or a sub-agent. Chats are not changed by it.')


def ceiling_help():
    return _('No request to a chat model is sent to a provider that lists a higher rate for a token. It holds the rate, '
             'not what a run costs in all; a free model is always within it; and pictures, embeddings and decisions are '
             'not held to it. Leave both empty for no ceiling.')


def price_text(price):
    """A figure of the price ceiling as its row holds it; '' for none."""
    return '' if price is None else format(Decimal(str(price)).normalize(), 'f')


def read_price(text):
    """The figure of the price ceiling `text` gives, None for none; ValueError, in words, where it is none."""
    text = text.strip().removeprefix('$').strip().replace(',', '.')
    if not text:
        return None
    price = float(text) if re.fullmatch(r'[0-9]*\.?[0-9]*', text) and re.search('[0-9]', text) else None
    if price is None or not is_ceiling(price):
        raise ValueError(ceiling_refused())
    return price


# What each gateway promises, and what it does not, of the two switches and of a region: (keep nothing, no training,
# region). By the type's name, since each company's promise is its own; a row of `documentation/model-updates.md` each.
def routing_words(provider):
    return {
        'openrouter': (
            _('Requests go only to providers with zero data retention. OpenRouter still allows providers that may keep a '
              'request only to prevent abuse, unless your OpenRouter account itself is set to ZDR only.'),
            _('Requests go only to providers that do not collect them or train on them. A free model that trains on '
              'requests is then refused.'),
            ''),
        'vercel': (
            _('Requests go only to providers that commit to zero data retention. This needs a paid plan, bought credits '
              'or a Token Pass: without them Vercel refuses each request and says so. It does not cover tools that a '
              'provider runs, and a provider’s short-lived prompt cache is not counted as keeping a request.'),
            _('Requests go only to providers that do not train on them.'),
            _('Where a provider runs the model. Vercel itself may still receive and process the request in any of its '
              'regions before passing it on. A model with no endpoint there is refused, and picture models have none.')),
    }.get(provider, ('', '', ''))


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/host_edit_dialog.ui')
class HostEditDialog(Adw.Dialog):
    """Dialog for adding or editing a host of any provider type."""
    __gtype_name__ = 'HostEditDialog'
    __gsignals__ = {'response': (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    name_entry: Gtk.Entry = Gtk.Template.Child()
    hostname_entry: Gtk.Entry = Gtk.Template.Child()
    default_check: Gtk.CheckButton = Gtk.Template.Child()
    plan_box = Gtk.Template.Child()
    provider_dropdown = Gtk.Template.Child()
    fields_box = Gtk.Template.Child()
    save_button = Gtk.Template.Child()
    cancel_button = Gtk.Template.Child()

    def __init__(self, types: Dict[str, Any], host: Optional[Dict[str, Any]] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.set_title(_("Edit Host") if host else _("Add Host"))
        self.host = host
        self.has_key = bool(host and host.get('has_key'))
        self.busy = False
        self.session_only = False
        self._server_url = self._suggested_url = ''
        # The types a host may be (`directory.HostType`), in the order the editor offers them.
        self.kinds = dict(types)
        self._saved_kind = (host.get('provider') or 'ollama') if host else None
        if self._saved_kind == 'chatgpt':
            self.provider_dropdown.set_sensitive(False)
        elif not host:
            self.plan_box.append(Gtk.Label(label=_('Name this account or workspace. Save to sign in.'), wrap=True))
        self.provider_dropdown.set_model(Gtk.StringList.new([_(kind.label) for kind in self.kinds.values()]))
        self.key_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.api_key_entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
        self.api_key_entry.set_direction(Gtk.TextDirection.LTR)
        self.key_box.append(Gtk.Label(label=_('API key'), xalign=0, mnemonic_widget=self.api_key_entry))
        self.key_box.append(self.api_key_entry)
        self.key_hint = Gtk.Label(xalign=0, wrap=True)
        self.key_box.append(self.key_hint)
        self.remove_key_check = Gtk.CheckButton(label=_('Remove the saved key'))
        self.key_box.append(self.remove_key_check)
        self.key_link = Gtk.LinkButton(label=_('Create an API key'))
        self.key_box.append(self.key_link)
        self.fields_box.insert_child_after(self.key_box, self.hostname_entry)
        # What is left on the account of a saved host whose type can say it (`follow_account`).
        self.requests = ViewRequests(self)
        self._ask_account = None
        self.account_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        heading = Gtk.Box(spacing=6)
        title = Gtk.Label(label=_('Account'), xalign=0, hexpand=True, css_classes=['heading'])
        self.account_button = Gtk.Button(label=_('Refresh'), css_classes=['flat'])
        self.account_button.connect('clicked', self._read_account)
        heading.append(title)
        heading.append(self.account_button)
        self.account_box.append(heading)
        self.account_status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.account_box.append(self.account_status)
        # The key's figures and the account's, each a list of its own.
        self.account_parts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.account_box.append(self.account_parts)
        self.fields_box.insert_child_after(self.account_box, self.key_box)
        # Where the type is a gateway: which providers it may send a request on to, and where its models run.
        given = host or {}
        self.keep_nothing_row = Adw.SwitchRow(title=keep_nothing_title(), subtitle_lines=0,
                                              active=bool(given.get('keep_nothing', False)))
        self.no_training_row = Adw.SwitchRow(title=no_training_title(), subtitle_lines=0,
                                             active=bool(given.get('no_training', False)))
        self._region = given.get('region') or None
        self._regions: List[Optional[str]] = [None]
        self.region_row = Adw.ComboRow(title=_('Region'), subtitle_lines=0)
        self.routing_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        for row in (self.keep_nothing_row, self.no_training_row, self.region_row):
            self.routing_list.append(row)
        # And the most a chat model's tokens may cost there, where the type can hold a request to it.
        self.max_input_row, self.max_output_row = (
            Adw.EntryRow(title=title(), input_purpose=Gtk.InputPurpose.NUMBER, text=price_text(given.get(field)))
            for title, field in ((max_input_title, 'max_input_price'), (max_output_title, 'max_output_price')))
        self.ceiling_words = Gtk.Label(xalign=0, wrap=True, label=ceiling_help())
        self.ceiling_words.add_css_class('dim-label')
        self.ceiling_words.add_css_class('caption')
        for row in (self.max_input_row, self.max_output_row):
            self.routing_list.append(row)
            row.update_relation([Gtk.AccessibleRelation.DESCRIBED_BY],
                                [Gtk.AccessibleList.new_from_list([self.ceiling_words])])
        self.fields_box.insert_child_after(self.routing_list, self.account_box)
        self.fields_box.insert_child_after(self.ceiling_words, self.routing_list)
        # What a type warns of an address on another computer.
        self.address_notice = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.address_notice.add_css_class('warning')
        self.fields_box.insert_child_after(self.address_notice, self.hostname_entry)
        self.hostname_entry.set_direction(Gtk.TextDirection.LTR)
        self.validation_error = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.validation_error.add_css_class('error')
        # Where the type can let another of its models answer a request the model declines: the host's switch.
        self.fallback_row = Adw.SwitchRow(title=fallback_title(), subtitle=fallback_words(), subtitle_lines=0,
                                          active=bool(host.get('refusal_fallback', True)) if host else True)
        self.fallback_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.fallback_list.append(self.fallback_row)
        self.fields_box.insert_child_after(self.fallback_list, self.default_check)
        # Where the type can keep its cache an hour: the host's switch, for agents' runs.
        self.cache_row = Adw.SwitchRow(title=cache_title(), subtitle=cache_words(), subtitle_lines=0,
                                       active=bool(host.get('cache_hour', False)) if host else False)
        self.cache_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.cache_list.append(self.cache_row)
        self.fields_box.insert_child_after(self.cache_list, self.fallback_list)
        self.fields_box.append(self.validation_error)
        self.session_button = Gtk.Button(label=_('Use for This Session'), visible=False)
        self.fields_box.append(self.session_button)
        self.save_button.connect('clicked', lambda *_: self.emit('response', 'save'))
        self.cancel_button.connect('clicked', lambda *_: self.close())
        self.session_button.connect('clicked', self._use_session)
        self.name_entry.connect('changed', self.validate_fields)
        self.hostname_entry.connect('changed', self._address_changed)
        self.api_key_entry.connect('changed', self.validate_fields)
        self.remove_key_check.connect('toggled', self._remove_key_toggled)
        self.provider_dropdown.connect('notify::selected', self._provider_changed)
        self.region_row.connect('notify::selected', self._region_chosen)
        for row in (self.max_input_row, self.max_output_row):
            row.connect('changed', self.validate_fields)
        if host:
            self.name_entry.set_text(host['name'])
            self.hostname_entry.set_text(host['hostname'])
            self.default_check.set_active(host.get("default", False))
            if self._saved_kind in self.kinds:
                self.provider_dropdown.set_selected(list(self.kinds).index(self._saved_kind))
        self._provider_changed()
        self.validate_fields()

    @property
    def provider(self):
        return list(self.kinds)[self.provider_dropdown.get_selected()]

    @property
    def kind(self):
        return self.kinds[self.provider]

    @property
    def takes_key(self):
        return self.kind.requires_key or self.kind.key_optional

    @property
    def keeps_key(self):
        # As ChatStorage.save_host decides it, for what the fields hold now.
        return bool(self.has_key and self.host and
                    self.kind.keeps_key(self.host, self.hostname_entry.get_text().strip()))

    @property
    def offers_fallback(self):
        """Whether the type chosen can let another model answer a declined request: the switch is shown, and saved."""
        return self.kind.capabilities.refusal_fallback

    @property
    def refusal_fallback(self):
        return self.fallback_row.get_active()

    @property
    def offers_cache_hour(self):
        """Whether the type chosen can keep an agent's cache an hour: the switch is shown, and saved."""
        return self.kind.capabilities.cache_hour

    @property
    def cache_hour(self):
        return self.cache_row.get_active()

    @property
    def routing(self):
        """The gateway's switches, its region and its price ceiling as they are saved: those the type chosen has, and
        shows."""
        offered, given = self.kind.capabilities, {}
        if offered.privacy_switches:
            given.update(keepNothing=self.keep_nothing_row.get_active(), noTraining=self.no_training_row.get_active())
        if offered.regions:
            given['region'] = self._regions[self.region_row.get_selected()]
        return {**given, **self._ceiling()}

    def _ceiling(self):
        """The price ceiling as it is saved, where the type chosen has one; ValueError, in words, where a row holds none."""
        if not self.kind.capabilities.price_ceiling:
            return {}
        return {'maxInputPrice': read_price(self.max_input_row.get_text()),
                'maxOutputPrice': read_price(self.max_output_row.get_text())}

    def _show_routing(self):
        offered = self.kind.capabilities
        keeping, training, place = routing_words(self.provider)
        for row, words, shown in ((self.keep_nothing_row, keeping, offered.privacy_switches),
                                  (self.no_training_row, training, offered.privacy_switches),
                                  (self.region_row, place, bool(offered.regions))):
            row.set_subtitle(words)
            row.set_visible(shown)
        for part in (self.max_input_row, self.max_output_row, self.ceiling_words):
            part.set_visible(offered.price_ceiling)
        self.routing_list.set_visible(offered.privacy_switches or bool(offered.regions))
        if offered.regions:
            # One kept that the type no longer lists is still shown as what it is.
            chosen = self._region
            kept = [chosen] if chosen and chosen not in offered.regions else []
            self._regions = [None, *offered.regions, *kept]
            self.region_row.set_model(Gtk.StringList.new([region_words(region) for region in self._regions]))
            self.region_row.set_selected(self._regions.index(chosen))
            self._region = chosen

    def follow_account(self, ask):
        """Show what is left on the account of the host edited, where the type it is saved as can say it: read now, and
        again by the button, never by itself. `ask(answered)` asks the host on a worker, and `answered(found, error)` is
        called there with the result of `hosts/account` or why there is none."""
        kind = self.kinds.get(self._saved_kind)
        if self.host and kind is not None and kind.capabilities.account:
            self._ask_account = ask
            self._show_account_box()
            self._read_account()

    def _show_account_box(self):
        # Of the host as it is saved: another type chosen has no account yet.
        self.account_box.set_visible(self._ask_account is not None and self.provider == self._saved_kind)

    def _read_account(self, *args):
        self.account_button.set_sensitive(False)
        self._say_of_account(_('Asking the host…'))
        self._ask_account(lambda found, error: self.requests.deliver(self._show_account, found, error))

    def _say_of_account(self, words, failed=False):
        """`words` in the place of the figures; '' for none."""
        while (part := self.account_parts.get_first_child()) is not None:
            self.account_parts.remove(part)
        self.account_status.set_text(words)
        self.account_status.set_visible(bool(words))
        (self.account_status.add_css_class if failed else self.account_status.remove_css_class)('error')

    def _show_account(self, found, error):
        self.account_button.set_sensitive(True)
        if error is not None:
            self._say_of_account(_('The account could not be read: {0}').format(error), True)
            return
        self._say_of_account('')
        for lines in account_lines(found):
            part = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
            for title, value in lines:
                part.append(Adw.ActionRow(use_markup=False, title=title, subtitle=value, subtitle_lines=0, title_lines=0,
                                          subtitle_selectable=True, css_classes=['property']))
            self.account_parts.append(part)

    def _region_chosen(self, *args):
        selected = self.region_row.get_selected()
        if self.kind.capabilities.regions and selected < len(self._regions):
            self._region = self._regions[selected]

    @property
    def clear_key(self):
        return self.remove_key_check.get_visible() and self.remove_key_check.get_active()

    @property
    def api_key(self):
        return self.api_key_entry.get_text() if self.takes_key and not self.clear_key else ''

    def _provider_changed(self, *args):
        kind = self.kind
        url = self.hostname_entry.get_text()
        if url not in [k.fixed_url for k in self.kinds.values() if k.fixed_url]:
            self._server_url = url
        if not kind.fixed_url and (not self._server_url.strip() or self._server_url == self._suggested_url):
            self._server_url = self._suggested_url = kind.default_url
        self.hostname_entry.set_text(kind.fixed_url or self._server_url)
        if kind.default_name and not self.name_entry.get_text().strip():
            self.name_entry.set_text(_(kind.default_name))
        self.hostname_entry.set_editable(not kind.fixed_url)
        self.name_entry.set_placeholder_text(_(kind.name_example) if kind.name_example else None)
        self.hostname_entry.set_placeholder_text(kind.url_example or None)
        self.plan_box.set_visible(self.provider == 'chatgpt')
        self.key_box.set_visible(self.takes_key)
        self.fallback_list.set_visible(self.offers_fallback)
        self.cache_list.set_visible(self.offers_cache_hour)
        self._show_routing()
        self._show_account_box()
        self._show_address_notice()
        self.remove_key_check.set_active(False)
        self._show_key_state()
        self.key_link.set_uri(kind.key_url)
        self.key_link.set_visible(bool(kind.key_url))
        self.session_button.set_visible(False)
        self.session_only = False
        self.validate_fields()

    def _show_key_state(self):
        kind, keeps = self.kind, self.keeps_key
        self.key_hint.set_text(_('Leave blank to keep the existing key.') if keeps else
                               _('Stored securely in your desktop keyring.') if kind.requires_key else
                               _('Optional. Stored securely in your desktop keyring.'))
        if not (kind.key_optional and keeps):
            # A hidden check box must not leave the key field disabled.
            self.remove_key_check.set_active(False)
        self.remove_key_check.set_visible(kind.key_optional and keeps)

    def _show_address_notice(self):
        notice = self.kind.open_notice
        shown = bool(notice) and not on_this_machine(self.hostname_entry.get_text())
        self.address_notice.set_text(_(notice) if shown else '')
        self.address_notice.set_visible(shown)

    def _address_changed(self, *args):
        # Whether the key is kept depends on the address as well as the type.
        self._show_key_state()
        self._show_address_notice()
        self.validate_fields(*args)

    def _remove_key_toggled(self, *args):
        self.api_key_entry.set_sensitive(not self.remove_key_check.get_active())
        self.validate_fields()

    def _use_session(self, *args):
        self.session_only = True
        self.emit('response', 'save')

    def get_response_enabled(self, response):
        return self.save_button.get_sensitive() if response == 'save' else not self.busy

    def set_busy(self, busy):
        self.busy = busy
        self.fields_box.set_sensitive(not busy)
        self.cancel_button.set_sensitive(not busy)
        self.set_can_close(not busy)
        self.validate_fields()

    def validate_fields(self, *args):
        error = ''
        if self.host and (self._saved_kind == 'chatgpt') != (self.provider == 'chatgpt'):
            error = _('Add a separate ChatGPT host without an API key.')
        elif not self.name_entry.get_text().strip():
            error = _('Enter a name for this server.')
        else:
            try:
                validate_url(self.hostname_entry.get_text().strip())
            except (ValueError, ProviderError) as exc:
                error = str(exc)
        if not error:
            key = self.api_key
            if key or self.kind.requires_key and not self.keeps_key:
                try:
                    check_key(key)
                except CredentialError as exc:
                    error = str(exc)
        if not error:
            try:
                self._ceiling()
            except ValueError as exc:
                error = str(exc)
        self.save_button.set_sensitive(not error and not self.busy)
        self.validation_error.set_text(error)
        self.validation_error.set_visible(bool(error) and bool(args))

@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/host_manager.ui')
class HostManagerDialog(Adw.Dialog):
    """Dialog for managing host configurations."""
    __gtype_name__ = 'HostManagerDialog'

    hosts_group: Adw.PreferencesGroup = Gtk.Template.Child()
    add_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, context, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.requests = ViewRequests(self)
        self.context = context
        self.engine = context.engine
        self.directory = context.directory
        self.host_rows: List[Adw.ActionRow] = []
        
        self.add_button.connect("clicked", self.on_add_clicked)
        self._unfollow = self.directory.connect('hosts', self.load_hosts)
        self.connect('closed', lambda *args: self._unfollow())
        self.load_hosts()

    def load_hosts(self) -> None:
        """Shows the hosts as the window's directory has them: after a change here, or by another client."""
        if self.requests.closed:
            return
        for row in self.host_rows:
            self.hosts_group.remove(row)
        self.host_rows.clear()
            
        hosts = self.directory.hosts
        for host in hosts:
            self.add_host_row(host)

    def add_host_row(self, host: Dict[str, Any]) -> None:
        """Adds a single host row to the preferences group."""
        row = Adw.ActionRow()
        row.set_title(host['name'])
        if host.get('default', False):
            default_str = _("Default")
            row.set_subtitle(f"{host['hostname']} ({default_str})")
        else:
            row.set_subtitle(host['hostname'])
        
        if host.get('provider') == 'chatgpt':
            row.set_use_markup(False)
            row.set_title(chatgpt.account(host))

        info_btn = Gtk.Button(label=_("Test Connection"))
        info_btn.set_valign(Gtk.Align.CENTER)
        info_btn.add_css_class("flat")
        info_btn.connect("clicked", self.on_info_clicked, host)
        info_btn.set_tooltip_text(_("Test Connection"))
        row.add_suffix(info_btn)
        
        row.set_activatable(True)
        row.connect('activated', lambda *args: self.show_edit_dialog(host))
        row.set_tooltip_text(_('Edit Server'))

        del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        del_btn.set_valign(Gtk.Align.CENTER)
        del_btn.add_css_class("flat")
        del_btn.connect("clicked", self.on_delete_clicked, host, row)
        del_btn.set_tooltip_text(_("Delete Host"))
        row.add_suffix(del_btn)
        
        self.hosts_group.add(row)
        self.host_rows.append(row)

    def on_add_clicked(self, btn: Gtk.Button) -> None:
        """Callback for the 'Add' button."""
        self.show_edit_dialog()

    def on_info_clicked(self, btn: Gtk.Button, host: Dict[str, Any]) -> None:
        """Displays connection info and version for a host."""
        if host.get('provider') == 'chatgpt':
            chatgpt.discover(self, self.directory, host, 'test',
                             lambda result: chatgpt.show(self, result.get('message') or result.get('error'), host['name']),
                             lambda: not self.requests.closed)
            return
        dialog = Adw.AlertDialog(
            heading=host['name'],
            body=_("Checking connection…")
        )
        dialog.add_response("close", _("Close"))
        dialog.set_default_response("close")
        dialog.set_close_response("close")
        dialog.present(self)
        cancel = self.requests.new_cancel()
        dialog.connect('closed', lambda *_: cancel.cancel())

        def fetch_version_thread() -> None:
            try:
                tested = self.engine.test_host({'id': host['id']})
                msg = tested['message'] if tested['ok'] else _("Connection failed\n{0}").format(tested['error'])
            except Exception as e:
                msg = _("Connection failed\n{0}").format(str(e))
            self.requests.deliver(dialog.set_body, msg, cancellable=cancel)
            
        self.directory.submit_for(host, fetch_version_thread)

    def on_edit_clicked(self, btn: Gtk.Button, host: Dict[str, Any]) -> None:
        """Callback for the 'Edit' button."""
        self.show_edit_dialog(host)

    def show_edit_dialog(self, host: Optional[Dict[str, Any]] = None) -> None:
        """Shows a dialog to add or edit a host: one whose address holds a user and password with the address
        as it was saved, read first on a worker."""
        if host and host.get('url_has_credentials'):
            def read():
                try:
                    url = self.engine.host_address({'id': host['id']})['url']
                except Exception as exc:
                    self.requests.deliver(self._show_error, str(exc))
                    return
                self.requests.deliver(self._edit, dict(host, hostname=url))
            self.context.services.control.submit(read)
            return
        self._edit(host)

    def _key_removed(self, saved):
        """Say why a host saved at another server's address has no key now (`hosts/update`'s `keyRemoved`)."""
        alert = Adw.AlertDialog(heading=saved['name'],
                                body=_('Its address now names another server, so its saved API key was removed and '
                                       'is not sent there. Edit this host to enter a key for the new address.'))
        alert.add_response('close', _('Close'))
        alert.present(self)

    def _show_error(self, message):
        alert = Adw.AlertDialog(heading=_('Error occurred.'), body=message)
        alert.add_response('close', _('Close'))
        alert.present(self)

    def _edit(self, host: Optional[Dict[str, Any]] = None) -> None:
        dialog = HostEditDialog(self.directory.types, host=host)
        
        if not host and not self.directory.hosts:
            dialog.default_check.set_active(True)
        
        def on_response(dialog: HostEditDialog, response: str) -> None:
            if response != 'save' or dialog.busy or not dialog.get_response_enabled('save'):
                return
            values = dict(name=dialog.name_entry.get_text().strip(),
                          url=dialog.hostname_entry.get_text().strip(),
                          isDefault=dialog.default_check.get_active(), provider=dialog.provider,
                          apiKey=dialog.api_key, sessionOnly=dialog.session_only)
            if host:
                values.update(id=host['id'], clearKey=dialog.clear_key)
            if dialog.provider == 'chatgpt':
                for key in ('apiKey', 'sessionOnly', 'clearKey'):
                    values.pop(key, None)
            if dialog.offers_fallback:
                values['refusalFallback'] = dialog.refusal_fallback
            if dialog.offers_cache_hour:
                values['cacheHour'] = dialog.cache_hour
            values.update(dialog.routing)
            dialog.set_busy(True)

            def completed(error, listing, saved):
                dialog.set_busy(False)
                if error:
                    dialog.validation_error.set_text(str(error))
                    dialog.validation_error.set_visible(True)
                    dialog.session_button.set_visible(isinstance(error, CredentialRefusedError) and
                        bool(dialog.api_key))
                    dialog.session_only = False
                else:
                    dialog.api_key_entry.set_text('')
                    dialog.close()
                    if listing is not None:
                        self.directory.apply(listing)
                    self.load_hosts()
                    if not host and saved and saved['provider'] == 'chatgpt' and not self.requests.closed:
                        added = self.directory.host(saved['id'])
                        if added:
                            self._edit(added)
                    if saved and saved.get('keyRemoved') and not self.requests.closed:
                        self._key_removed(saved)
                return False

            def save():
                error = listing = saved = None
                try:
                    saved = (self.engine.update_host if host else self.engine.add_host)(values)
                    listing = self.directory.fetch()
                except Exception as exc:
                    error = exc
                finally:
                    values.pop('apiKey', None)
                GLib.idle_add(completed, error, listing, saved)
            self.context.services.control.submit(save)
            
        dialog.connect("response", on_response)
        dialog.present(self)
        if host:
            if host.get('provider') == 'chatgpt':
                dialog.sign_in = chatgpt.SignIn(self.directory, dialog, host)
                dialog.plan_box.append(dialog.sign_in)
            dialog.follow_account(lambda answered: self._ask_account(host, answered))

    def _ask_account(self, host, answered):
        """Ask the host what is left on its account, in the window's lane to it."""
        def ask():
            try:
                found, error = self.engine.host_account({'id': host['id']}), None
            except Exception as exc:
                found, error = None, str(exc)
            answered(found, error)
        self.directory.submit_for(host, ask)

    def on_delete_clicked(self, btn: Gtk.Button, host: Dict[str, Any], row: Adw.ActionRow) -> None:
        """Shows a confirmation dialog before deleting a host."""
        dialog = Adw.AlertDialog(
            heading=_("Delete Host"),
            body=_("Are you sure you want to delete {0}?").format(host['name'])
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        
        def on_response(dialog: Adw.AlertDialog, response: str) -> None:
            if response == "delete":
                def completed(error, listing):
                    if error and not self.requests.closed:
                        notice = Adw.AlertDialog(heading=_('Delete Failed'), body=str(error))
                        notice.add_response('close', _('Close'))
                        notice.present(self)
                    elif not error:
                        if listing is not None:
                            self.directory.apply(listing)
                        self.load_hosts()
                    return False
                def delete():
                    error = listing = None
                    try:
                        self.engine.delete_host({'id': host['id']})
                        listing = self.directory.fetch()
                    except Exception as exc:
                        error = exc
                    GLib.idle_add(completed, error, listing)
                self.context.services.control.submit(delete)
            # The alert closes itself on any response: closing it again is an error.

        dialog.connect("response", on_response)
        dialog.present(self)
