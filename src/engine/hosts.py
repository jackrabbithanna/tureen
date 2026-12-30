"""Tureen's own calls on hosts, as the engine makes them in process: the hosts and the types a host may be, one
host with what its type can be sent, a connection test, and adding, changing and removing a host with its key.

A key crosses once, inwards, in `hosts/add` or `hosts/update` (or `hosts/test`, for a host not yet saved, which
keeps nothing). No call returns one, no refusal quotes one (`own.SECRET`), and nothing here logs one: a host says
only whether it has a key (`hasKey`) and whether that key is kept for this session only, in the daemon's memory
(`keyForSessionOnly`). `keyring` is what the keyring was found to be when it was last asked.

A call that asks a host runs in that host's lane of the engine's `services.discovery` and is given
`HOST_SECONDS` from when it starts, after waiting at most as long for the lane: a host that does not answer holds
up only its own lane, and the call answers at that time. Hosts not saved, being tested, share one lane.

An address may hold a user and password (`http://user:pass@host`). The engine keeps it whole for its requests; a
host record a call returns has them removed from `url` (`public_url`), says so (`urlHasCredentials`), and only the
window reads the whole address, with `hosts/address`, to show it in the host editor."""
import concurrent.futures
import functools
import threading
import time
import uuid
from concurrent.futures import TimeoutError as FutureTimeout
from gettext import gettext as _
from typing import Any, Optional

from gi.repository import Gio

from ..chatgpt_oauth import Failed
from ..keys import CredentialError, check_key
from ..providers import PROVIDERS, ProviderError, RequestCancelled, provider_class, public_url, validate_url
from ..providers.base import routing_refusal
from ..settings_descriptors import SettingRefused
from ..lanes import host_key
from ..settings_store import SHORT_NAME, SHORT_NAME_LENGTH
from . import own, plans
from .errors import (CredentialRefusedError, HostError, HostNotFoundError, HostTimedOutError,
                     UnsupportedOperationError, invalid)

# How long a call that asks a host waits for it in the engine: a host that has not answered by then is reported
# as not answering. A client waits longer (`client.HOST_CALL_SECONDS`), so this is what it hears.
HOST_SECONDS = 20.0
# How often a call that may be cancelled looks whether it was.
CANCEL_POLL = 0.1
# The lane every host being tested before it is saved shares: one per address would make threads without bound.
UNSAVED = ('unsaved',)
# Where `hosts/update` changes a host's record (and its key), and not only its short name or whether it is paid.
RECORD = ('name', 'url', 'provider', 'apiKey', 'sessionOnly', 'clearKey', 'isDefault')


def host_type(kind) -> dict:
    """A provider type as the host editor reads it; its texts are untranslated, for the window to translate."""
    return {'provider': kind.kind, 'label': kind.label, 'defaultUrl': kind.default_url,
            'defaultName': kind.default_name, 'keyUrl': kind.key_url, 'nameExample': kind.name_example,
            'urlExample': kind.url_example, 'optionalSuffix': kind.optional_suffix,
            'emptyNotice': kind.empty_notice, 'openNotice': kind.open_notice, 'fixedUrl': kind.fixed_url,
            'requiresKey': bool(kind.requires_key), 'keyOptional': bool(kind.key_optional),
            'paid': bool(kind.is_paid), 'capabilities': own.capabilities(kind.capabilities)}


class _OneKey:
    """The credentials of a host being tested before it is saved: the key it was given, kept nowhere else."""

    def __init__(self, key):
        self._key = key

    def lookup(self, host_id, reference, cancellable=None):
        if not self._key:
            raise CredentialError(_('An API key is required. Edit this host to enter one.'))
        return self._key

    def __repr__(self):
        return '_OneKey()'


def wait_for(future, seconds: float, cancel=None):
    """A host's answer within `seconds`, or the error that says why there is none; the request is cancelled at the
    time. A host's own error is `HostError`, a refused key `CredentialRefusedError`, an operation its type lacks
    `UnsupportedOperationError`: each with the provider's message, which holds no key."""
    try:
        return future.result(seconds)
    except FutureTimeout:
        if cancel is not None:
            cancel.cancel()
        raise HostTimedOutError(_('The host did not answer within {0} seconds.').format(round(seconds)),
                                {'seconds': seconds}) from None
    except CredentialError as exc:
        raise CredentialRefusedError(str(exc)) from None
    except (ProviderError, RequestCancelled) as exc:
        raise HostError(str(exc) or _('Error occurred.'), exc.diagnostics) from None
    except NotImplementedError:
        raise UnsupportedOperationError(_('This server does not offer this operation.')) from None


def _sign_error(code):
    if code == 'noKeyring':
        return CredentialRefusedError(_('No keyring could be reached, and Tureen keeps a token nowhere else.'))
    if code in ('keyringLocked', 'cleanup'):
        return CredentialRefusedError(_('The keyring did not take the change. Unlock it and try again.'))
    if code == 'busy':
        return HostError(_('Another sign-in is under way: finish it in the browser, or give it up.'))
    if code in ('registration', 'invalidClient', 'client'):
        return HostError(_('Invalid ChatGPT registration. Add a separate host.'))
    if code == 'differentAccount':
        return HostError(_('Use the same ChatGPT account or add a separate host.'))
    if code == 'timeout':
        return HostError(_('Sign-in timed out. Try again.'))
    if code == 'storage':
        return HostError(_('Changes could not be saved'))
    if code == 'unreached':
        return HostError(_('Could not reach OpenAI. Check your connection.'))
    return HostError(_('Check your ChatGPT sign-in and permission to use the plan.'))


class HostCalls(own.Part):
    """The engine's calls on hosts (`Engine` is made of this)."""

    def _needs_context(self):
        if self.context is None:
            raise UnsupportedOperationError('This engine was made without the application\'s services')
        return self.context

    def _host_row(self, host_id: str) -> dict:
        row = self.storage.get_host(host_id)
        if row is None:
            raise HostNotFoundError(_('This host was removed.'), {'id': host_id})
        return row

    def _host_record(self, row: dict, with_capabilities=False) -> dict:
        settings, credentials = self.settings_store, self.storage.credentials
        try:
            short_name, paid = settings.short_name(row['id']), settings.is_paid(row['id'])
        except KeyError:  # removed while it was read
            short_name, paid = None, True
        session = credentials.has_session(row['id'])
        url = public_url(row['hostname'])
        made = {'id': row['id'], 'name': row['name'], 'shortName': short_name, 'provider': row['provider'] or 'ollama',
                'url': url, 'urlHasCredentials': url != row['hostname'], 'isDefault': bool(row['default']),
                'paid': paid, 'refusalFallback': bool(row.get('refusal_fallback', True)),
                'cacheHour': bool(row.get('cache_hour', False)),
                'keepNothing': bool(row.get('keep_nothing', False)), 'noTraining': bool(row.get('no_training', False)),
                'region': row.get('region') or None,
                'maxInputPrice': row.get('max_input_price'), 'maxOutputPrice': row.get('max_output_price'),
                'hasKey': bool(row['credential_id']) or session, 'keyForSessionOnly': session}
        if made['provider'] == 'chatgpt' and self.context is not None:
            try:
                made['sessionGeneration'] = self.context.chatgpt.generation(row['id'])
            except Failed:
                pass  # The host disappeared, or the daemon is shutting down.
        if with_capabilities:
            try:
                made['capabilities'] = own.capabilities(provider_class(row['provider']).capabilities)
            except ValueError:
                pass  # a type this version does not know: it can be sent nothing
        return made

    def on_host(self, connection, work, seconds: Optional[float] = None, lane=None, cancel=None):
        """`work(cancel)` in the lane of `connection`'s server (or `lane`), its answer within `seconds`
        (`HOST_SECONDS`) of starting, after waiting at most `HOST_SECONDS` for the lane: see `wait_for`. For the
        calls that ask a host. A `cancel` given (a `Gio.Cancellable`) is the work's, and when it is cancelled the
        call ends at once with `RequestCancelled`, waiting neither for the lane nor for the work, which sees it."""
        outside = cancel is not None
        cancel, started = cancel if outside else Gio.Cancellable(), threading.Event()

        def begun(cancel):
            started.set()
            return work(cancel)
        lanes = self._needs_context().services.discovery
        future = lanes.submit(lane or host_key(connection), begun, cancel)
        if not outside:
            if not started.wait(HOST_SECONDS) and future.cancel():
                raise HostTimedOutError(_('The host did not answer within {0} seconds.').format(round(HOST_SECONDS)),
                                        {'seconds': HOST_SECONDS})
            return wait_for(future, HOST_SECONDS if seconds is None else seconds, cancel)
        waited = time.monotonic() + HOST_SECONDS
        while not started.wait(CANCEL_POLL):
            if cancel.is_cancelled() and future.cancel():
                raise RequestCancelled(_('Operation stopped'))
            if time.monotonic() >= waited and future.cancel():
                raise HostTimedOutError(_('The host did not answer within {0} seconds.').format(round(HOST_SECONDS)),
                                        {'seconds': HOST_SECONDS})
        end = time.monotonic() + (HOST_SECONDS if seconds is None else seconds)
        while not future.done():
            if cancel.is_cancelled():
                raise RequestCancelled(_('Operation stopped'))
            if time.monotonic() >= end:
                break
            concurrent.futures.wait([future], CANCEL_POLL)
        if cancel.is_cancelled():  # the work saw it first and ended
            raise RequestCancelled(_('Operation stopped'))
        return wait_for(future, max(0.0, end - time.monotonic()), cancel)

    # Reading.

    def list_hosts(self, params: Any = None) -> dict:
        """`hosts/list`: every host (`id`, `name`, `shortName`, `provider`, `url`, `isDefault`, `paid`,
        `refusalFallback`, `cacheHour`, `keepNothing`, `noTraining`, `region`, `maxInputPrice`, `maxOutputPrice`,
        `hasKey`, `keyForSessionOnly`), the keyring's state, and every type a host may be, in the order the editor offers."""
        own.params('hosts/list', self._in(params or {}))
        hosts = [self._host_record(row) for row in self.storage.get_all_hosts()]
        return self._out({'hosts': hosts, 'keyring': self.storage.credentials.keyring,
                          'types': [host_type(kind) for kind in PROVIDERS.values()]})

    def get_host(self, params: Any) -> Optional[dict]:
        """`hosts/get`: the host with the `capabilities` of its type, or None."""
        params = own.params('hosts/get', self._in(params))
        row = self.storage.get_host(params['id'])
        return self._out(None if row is None else self._host_record(row, True))

    def host_address(self, params: Any) -> dict:
        """`hosts/address`: the host's address as it was saved, with any user and password in it: for the host
        editor, which shows what was saved. The window's alone."""
        params = own.params('hosts/address', self._in(params))
        return self._out({'url': self._host_row(params['id'])['hostname']})

    def _plan_state(self, host, state):
        limited = state.plan and self.context.chatgpt.usage_paused(host, state.generation)
        return dict(label=state.label, generation=state.generation, status=state.status,
                    plan=state.plan, limited=limited, ask=state.ask, afterClose=state.after_close)

    def host_status(self, params: Any) -> dict:
        given = own.params('hosts/status', self._in(params))
        sessions, host = self._needs_context().chatgpt, given['id']
        try:
            before = sessions.snapshot(host)
            state = sessions.state(host) if given.get('check') else before
            if state is not before and sessions.snapshot(host) != before:
                self._hosts_changed(host)
            if state.status in ('keyringLocked', 'noKeyring', 'registration', 'timeout'):
                raise _sign_error(state.status)
            return self._out(self._plan_state(host, state))
        except Failed as error:
            raise _sign_error(error.code) from None

    def sign_in_host(self, params: Any, holder=None) -> dict:
        given = own.params('hosts/signIn', self._in(params))
        host = given['id']
        if holder is None or holder.gone:
            raise _sign_error('cancelled')
        try:
            attempt = self._needs_context().chatgpt.start(host, given['consent'], given['generation'])
        except Failed as error:
            raise _sign_error(error.code) from None
        key = str(uuid.uuid4())
        with holder.lock:
            if holder.gone:
                attempt.cancel()
                raise _sign_error('cancelled')
            holder.signing = (host, key, attempt)
        self._hosts_changed(host)
        return self._out(dict(attemptId=key, opens=attempt.address))

    def _attempt(self, method, params, holder):
        given = own.params(method, self._in(params))
        if holder is not None:
            with holder.lock:
                signing = holder.signing
                if signing and signing[:2] == (given['id'], given['attemptId']):
                    return signing
        raise _sign_error('cancelled')

    def finish_host_sign_in(self, params: Any, holder=None) -> dict:
        signing = self._attempt('hosts/finishSignIn', params, holder)
        host, _, attempt = signing
        try:
            state = attempt.finish()
            return self._out(dict(self._plan_state(host, state), welcome=attempt.welcome and state.plan))
        except Failed as error:
            raise _sign_error(error.code) from None
        finally:
            with holder.lock:
                if holder.signing is signing and not attempt.pending():
                    holder.signing = None
            self._hosts_changed(host)

    def give_up_host_sign_in(self, params: Any, holder=None) -> dict:
        signing = self._attempt('hosts/giveUpSignIn', params, holder)
        signing[2].cancel()
        with holder.lock:
            if holder.signing is signing:
                holder.signing = None
        self._hosts_changed(signing[0])
        return {}

    def sign_out_host(self, params: Any) -> dict:
        given = own.params('hosts/signOut', self._in(params))
        try:
            revoked = self._needs_context().chatgpt.sign_out(given['id'], given['generation'])
            return self._out(dict(revoked=revoked))
        except Failed as error:
            raise _sign_error(error.code) from None
        finally:
            self._hosts_changed(given['id'])

    def set_plan_use(self, params: Any, holder=None) -> dict:
        """`hosts/planUse`: whether Tureen asks before each use of this sign-in's plan (`ask`), and whether a run it does
        not ask about goes on using it after its window closes (`afterClose`). A window's alone; no setting holds it."""
        given = own.params('hosts/planUse', self._in(params))
        if not plans.window(holder):
            raise plans.refused()
        sessions, host = self._needs_context().chatgpt, given['id']
        try:
            sessions.choose(host, given['generation'], given.get('ask'), given.get('afterClose'))
            state = self._plan_state(host, sessions.snapshot(host))
        except Failed as error:
            raise _sign_error(error.code) from None
        # Every window is told, and the lists of models stay: dropping them would cancel one a run is waiting for.
        self._changed(own.HOSTS_CHANGED, {'hostIds': [host]})
        return self._out(state)

    def review_host_usage(self, params: Any) -> dict:
        given = own.params('hosts/reviewUsage', self._in(params))
        try:
            self._needs_context().chatgpt.usage_limit(given['id'], given['generation'], reviewed=True)
        except Failed as error:
            raise _sign_error(error.code) from None
        return {}

    def test_host(self, params: Any) -> dict:
        """`hosts/test`: whether a saved host (`id`), or one not saved (`provider`, `url`, `apiKey`), answers, with
        what it said (`message`) or why not (`error`). Within `HOST_SECONDS`; it stores nothing."""
        params = own.params('hosts/test', self._in(params))
        if params.get('provider') == 'chatgpt':
            raise invalid(_('Check your ChatGPT sign-in and permission to use the plan.'))
        return self._test_host(params)

    def _test_host(self, params, connection=None, cancel=None):
        context = self._needs_context()
        try:
            if 'id' in params:
                if connection is None:
                    connection = context.connection(self._host_row(params['id']))
            else:
                kind = provider_class(params['provider'])
                url = validate_url(params['url'])
                kind.check_url(url)
                given = check_key(params['apiKey']) if params.get('apiKey') else ''
                connection = kind(url, None, 'unsaved' if given else None, credentials=_OneKey(given),
                                  transport=context.transport)
            message = self.on_host(connection, lambda cancel: connection.probe(cancellable=cancel),
                                   lane=None if 'id' in params else UNSAVED, cancel=cancel)
        except (HostError, HostTimedOutError, CredentialRefusedError, UnsupportedOperationError) as exc:
            diagnostic = {'providerError': exc.data} if isinstance(exc, HostError) and exc.data else {}
            return self._out({'ok': False, 'error': exc.message, **diagnostic})
        except (ValueError, ProviderError, CredentialError) as exc:
            return self._out({'ok': False, 'error': str(exc)})
        return self._out({'ok': True, 'message': str(message)})

    def host_account(self, params: Any) -> dict:
        """`hosts/account`: what the key of a saved host and its account have spent and what is left, as the host says
        now (`host_account.HostAccount`): asked anew by each call, within `HOST_SECONDS`, and kept nowhere. Refused for
        a host whose type cannot say it (`Capabilities.account`)."""
        params = own.params('hosts/account', self._in(params))
        row = self._host_row(params['id'])
        kind = self._type_of(row['provider'])
        if kind is None or not kind.capabilities.account:
            raise UnsupportedOperationError(_('This server does not offer this operation.'))
        connection = self._needs_context().connection(row)
        return self._out(self.on_host(connection, lambda cancel: connection.account(cancellable=cancel)).record())

    # Writing: on the calling thread, as the host manager's worker did, since the keyring may ask to be unlocked.

    def add_host(self, params: Any) -> dict:
        """`hosts/add`: save a host, its key in the keyring (or for this session only); the host."""
        params = own.params('hosts/add', self._in(params))
        self._check_short_name(params.get('shortName'), None)
        self._check_routing(params['provider'], params)
        row = self._save(None, params['name'], params['url'], params['provider'], params)
        return self._out(self._host_record(self._extras(row['id'], params), True))

    def update_host(self, params: Any) -> dict:
        """`hosts/update`: change what is given of a host; a blank or absent `apiKey` keeps its key where its type
        allows, `clearKey` removes it. An address of another origin (scheme, host, port) keeps no key: the saved one
        is removed and a session one forgotten, unless a new key is given. The host, with `keyRemoved` true where
        its key was removed so and it has none now (false otherwise)."""
        params = own.params('hosts/update', self._in(params))
        row = self._host_row(params['id'])
        self._check_short_name(params.get('shortName'), row['id'])
        self._check_routing(params.get('provider', row['provider']), params)
        had_key = bool(row['credential_id']) or self.storage.credentials.has_session(row['id'])
        changing = [name for name in RECORD if name in params]
        if changing == ['isDefault'] and params['isDefault']:
            self.write(lambda: self.storage.set_default_host(row['id']))
        elif changing:
            row = self._save(row['id'], params.get('name', row['name']), params.get('url', row['hostname']),
                             params.get('provider', row['provider'] or 'ollama'),
                             dict(params, isDefault=params.get('isDefault', bool(row['default']))))
        made = self._host_record(self._extras(row['id'], params), True)
        made['keyRemoved'] = (had_key and not made['hasKey'] and not params.get('clearKey')
                              and not params.get('apiKey') and self._takes_key(row['provider']))
        return self._out(made)

    @staticmethod
    def _type_of(provider):
        """A host's type, or None for one this version does not know."""
        try:
            return provider_class(provider)
        except ValueError:
            return None

    def _takes_key(self, provider) -> bool:
        kind = self._type_of(provider)
        return bool(kind and (kind.requires_key or kind.key_optional))

    def _check_routing(self, provider, params):
        """Refuse a gateway's switch, region or price ceiling given to a host whose type does not have it, before anything
        of the host         is written. A type not known is refused as the host is saved."""
        if provider == 'chatgpt' and any(field in params for field in ('apiKey', 'sessionOnly', 'clearKey')):
            raise invalid(_('Add a separate ChatGPT host without an API key.'))
        kind = self._type_of(provider)
        found = routing_refusal(kind, params) if kind else None
        if found is not None:
            raise invalid(found[1], (found[0],))

    def delete_host(self, params: Any) -> dict:
        """`hosts/delete`: remove a host and its key. A key the keyring will not remove keeps the host."""
        params = own.params('hosts/delete', self._in(params))
        if self.storage.get_host(params['id']) is None:
            return self._out({'deleted': False})
        try:
            self.storage.delete_host(params['id'])
        except CredentialError as exc:
            raise CredentialRefusedError(str(exc)) from None
        return self._out({'deleted': True})

    def _save(self, host_id, name, url, provider, params) -> dict:
        try:
            return self.storage.save_host(name, url, params.get('isDefault', False), host_id=host_id,
                                          provider=provider, api_key=params.get('apiKey', ''),
                                          session_only=params.get('sessionOnly', False),
                                          clear_key=params.get('clearKey', False))
        except CredentialError as exc:
            raise CredentialRefusedError(str(exc)) from None
        except (ValueError, ProviderError) as exc:
            if host_id is not None and self.storage.get_host(host_id) is None:
                raise HostNotFoundError(str(exc), {'id': host_id}) from None
            raise invalid(str(exc)) from None

    def _check_short_name(self, name, host_id):
        if name is None:
            return
        if len(name) > SHORT_NAME_LENGTH or not SHORT_NAME.fullmatch(name):
            raise invalid(_('A short name may hold only lowercase letters, digits and hyphens.'), ('shortName',))
        holder = self.settings_store.host_by_short_name(name)
        if holder is not None and holder != host_id:
            raise invalid(_('Another host already has the short name {name}.').format(name=name), ('shortName',))

    def _extras(self, host_id, params) -> dict:
        """Set the host's short name, whether it is paid, whether another of its models may answer a declined
        request, whether an agent's cache is kept an hour and where a gateway may send its requests on to, on the
        writer; its row."""
        settings = self.settings_store
        try:
            if 'shortName' in params:
                self.write(lambda: settings.set_short_name(host_id, params['shortName']))
            if 'paid' in params:
                self.write(lambda: settings.set_paid(host_id, params['paid']))
            if 'refusalFallback' in params:
                self.write(lambda: settings.set_refusal_fallback(host_id, params['refusalFallback']))
            if 'cacheHour' in params:
                self.write(lambda: settings.set_cache_hour(host_id, params['cacheHour']))
            self._set_routing(host_id, params)
        except SettingRefused as exc:
            raise invalid(str(exc), ('shortName',)) from None
        except KeyError:
            raise HostNotFoundError(_('This host was removed.'), {'id': host_id}) from None
        return self._host_row(host_id)

    def _set_routing(self, host_id, params):
        """Set what `params` gives of a gateway's switches, its region and its price ceiling; of a host whose type does not
        have them, as one given another type may not, what was kept goes back to off, to any region and to no ceiling."""
        settings, row = self.settings_store, self._host_row(host_id)
        kind = self._type_of(row['provider'])
        prices = (('maxInputPrice', 'input'), ('maxOutputPrice', 'output'))
        given = {name: params[name] for name in ('keepNothing', 'noTraining', 'region', 'maxInputPrice', 'maxOutputPrice')
                 if name in params}
        if kind is not None and not kind.capabilities.privacy_switches:
            given.update({name: False for name, column in (('keepNothing', 'keep_nothing'), ('noTraining', 'no_training'))
                          if row.get(column)})
        if kind is not None and row.get('region') and not kind.capabilities.regions:
            given['region'] = None
        if kind is not None and not kind.capabilities.price_ceiling:
            given.update({name: None for name, part in prices if row.get(f'max_{part}_price') is not None})
        if 'keepNothing' in given:
            self.write(lambda: settings.set_keep_nothing(host_id, given['keepNothing']))
        if 'noTraining' in given:
            self.write(lambda: settings.set_no_training(host_id, given['noTraining']))
        if 'region' in given:
            self.write(lambda: settings.set_region(host_id, given['region'] or None))
        for name, part in prices:
            if name in given:
                self.write(functools.partial(settings.set_price_ceiling, host_id, part, given[name]))

    def _hosts_changed(self, host_id=None):
        """The store's hook: a host record changed, here or by a write made straight to the store."""
        context = self._needs_context()
        context.services.catalog.invalidate()
        if getattr(context, 'lines', None) is not None:
            context.lines.hosts_changed(context.storage.get_host)
        self._changed(own.HOSTS_CHANGED, {'hostIds': [host_id] if host_id else []})
