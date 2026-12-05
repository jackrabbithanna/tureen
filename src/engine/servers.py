"""Tureen's own calls on the outside MCP servers it may use (step 6), as the engine makes them in process: the list,
one server by its id or its name with its tools as last read, and adding, changing and removing one.

Any client may list and read; only a window that is not marked may add, change or remove (`calls.OWN_ACCESS`). A
secret value crosses once, inwards: `{"secret": "<value>"}` in a server's `environment` or `headers` keeps it in the
keyring (`credentials`), and `{"secret": true}` in a change keeps the one kept. The row, every answer and every
refusal hold only `{"secret": true}` in its place (`own.SECRET`), and nothing here logs one. The keyring is asked on
the calling thread, as the host calls ask it, and only for a server that has a secret.

Changing a server's command, arguments or address removes its rules and what it had earned (S21, `mcp_servers`):
`servers/update` says so in `reset`. A server switched off or removed, or changed in how it is reached (a secret value included), has its
connection ended, the calls waiting on it failing in words; any change registers its tools again (`tools.mcp`). Each change is told to every listener of `listen_changes` as
`notifications/servers/list_changed` with the server's id; a rule removed with it, as a change of the rules."""
import logging
import uuid
from gettext import gettext as _
from typing import Any, Optional

from ..credentials import SERVER_PARTS, CredentialError
from ..mcp_servers import SECRET, ServerNotFound, ServerRefused, secret_names
from . import own
from . import records as rec
from .errors import CredentialRefusedError, ServerNotFoundError, invalid

log = logging.getLogger(__name__)

# A server's fields as a call names them, and as its row does.
FIELDS = {'name': 'name', 'transport': 'transport', 'command': 'command', 'arguments': 'arguments',
          'workingFolder': 'working_folder', 'environment': 'environment', 'url': 'url', 'headers': 'headers',
          'isEnabled': 'is_enabled', 'isRequired': 'is_required', 'modelAnswers': 'model_answers', 'trust': 'trust',
          'startSeconds': 'start_seconds', 'callSeconds': 'call_seconds'}
CALLED = {column: name for name, column in FIELDS.items()}
# What a running connection was made with: a change of any ends it, and the next call starts it as the row then is.
REACHED = ('transport', 'command', 'arguments', 'working_folder', 'environment', 'url', 'headers')


def server(row: dict) -> dict:
    """A server's record from its row: a secret value is only `{"secret": true}`, as the row has it."""
    made = {name: row[column] for name, column in FIELDS.items()}
    made.update({'id': row['id'], 'protocolForm': row['protocol_form'],
                 'protocolProbedAt': None if row['protocol_probed_at'] is None else rec.timestamp(row['protocol_probed_at']),
                 'addedBy': row['added_by'], 'addedRef': row['added_ref'], 'addedAt': rec.timestamp(row['added_at']),
                 'updatedAt': rec.timestamp(row['updated_at'])})
    return made


def tools(listed: list, switches: list) -> list:
    """A server's tools as last read, and any the user set apart that the list no longer has, by name: each with its
    mark (`new`, `changed` or null), why the registry left it out (a code of `tools.mcp.LEFT_OUT`, or null), and the
    user's switch and trust level for it (null where the server's apply)."""
    own_settings = {row['tool']: row for row in switches}
    found = {row['tool']: row for row in listed}
    made = []
    for name in sorted(set(found) | set(own_settings)):
        kept, setting = found.get(name), own_settings.get(name)
        made.append({'name': name, 'mark': kept['mark'] if kept else None,
                     'leftOut': kept['left_out'] if kept else None,
                     'isEnabled': setting['is_enabled'] if setting else None,
                     'trust': setting['trust'] if setting else None})
    return made


def _refused(exc: ServerRefused):
    return invalid(str(exc), (CALLED.get(exc.field, exc.field),))


class ServerCalls(own.Part):
    """The engine's calls on outside MCP servers (`Engine` is made of this)."""

    def _server_told(self, server_id: str, end: bool = False) -> None:
        """Tell the change, and register the server's tools again (`tools.mcp`); with `end`, its connection is ended
        first, on a thread of its own so that this call answers at once, the calls waiting on it failing."""
        outside = getattr(self.context, 'outside_tools', None) if self.context is not None else None
        if outside is not None:
            try:
                outside.changed(server_id, end)
            except Exception:
                log.exception('The tools of the MCP server %s could not be registered again', server_id)
        self._changed(own.SERVERS_CHANGED, {'serverIds': [server_id]})

    def _server_row(self, server_id: str) -> dict:
        row = self.server_store.get(server_id)
        if row is None:
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id})
        return row

    @staticmethod
    def _secrets_given(params: dict, old: Optional[dict]) -> tuple:
        """The fields of a call as a row keeps them, and the secret values given to keep, by (part, name). A value
        `{"secret": true}` keeps the one kept, and is refused where none is."""
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        given: dict = {}
        for part in SERVER_PARTS:
            if part not in fields:
                continue
            kept = secret_names(old, part) if old is not None else set()
            values = {}
            for name, value in fields[part].items():
                if isinstance(value, dict) and value.get('secret') is True:
                    if name not in kept:
                        raise invalid(_('No secret is kept for {name}; enter its value.').format(name=name),
                                      (part, name))
                    values[name] = SECRET
                elif isinstance(value, dict):
                    values[name], given[(part, name)] = SECRET, value['secret']
                else:
                    values[name] = value
            fields[part] = values
        return fields, given

    def _keep_secrets(self, server_id: str, given: dict) -> None:
        """Keep the secret values given, in the keyring; refused, those kept here are removed again."""
        credentials = self.storage.credentials
        kept = []
        try:
            for (part, name), value in given.items():
                credentials.save_server_secret(server_id, part, name, value)
                kept.append((part, name))
        except CredentialError:
            self._drop_secrets(server_id, kept)
            raise CredentialRefusedError(_('Could not keep the server’s secret values in the keyring. Unlock the '
                                           'keyring and retry.')) from None

    def _drop_secrets(self, server_id: str, names) -> None:
        """Remove these secret values from the keyring; one it will not remove is logged by its name, and left."""
        for part, name in names:
            try:
                self.storage.credentials.clear_server_secrets(server_id, part, name)
            except CredentialError:
                log.warning('The keyring kept the secret %s of %s of the MCP server %s', name, part, server_id)

    # Reading.

    def list_servers(self, params: Any = None) -> dict:
        """`servers/list`: every outside MCP server, by name, case aside."""
        own.params('servers/list', self._in(params or {}))
        return self._out({'servers': [server(row) for row in self.server_store.servers()]})

    def get_server(self, params: Any) -> Optional[dict]:
        """`servers/get`: the server of `id`, or of `name` (case aside), with its `tools`; null where there is none."""
        params = own.params('servers/get', self._in(params))
        store = self.server_store
        row = store.get(params['id']) if 'id' in params else store.named(params['name'])
        if row is None:
            return self._out(None)
        return self._out(dict(server(row), tools=tools(store.tool_list(row['id']), store.tool_switches(row['id']))))

    # Writing: the keyring on the calling thread, as it may ask to be unlocked; the row on the writer.

    def add_server(self, params: Any) -> dict:
        """`servers/add`: keep a new server, its secret values in the keyring; the server."""
        params = own.params('servers/add', self._in(params))
        fields, given = self._secrets_given(params, None)
        try:
            self.server_store.check(fields)
        except ServerRefused as exc:
            raise _refused(exc) from None
        server_id = str(uuid.uuid4())
        self._keep_secrets(server_id, given)
        try:
            row = self.write(lambda: self.server_store.add(fields, server_id))
        except ServerRefused as exc:
            self._drop_secrets(server_id, given)
            raise _refused(exc) from None
        except BaseException:
            self._drop_secrets(server_id, given)
            raise
        self._server_told(server_id)
        return self._out(server(row))

    def update_server(self, params: Any) -> dict:
        """`servers/update`: change what is given of a server; `{server, reset}`, `reset` true when its command,
        arguments or address changed and what it had earned was removed (S21). Environment values and headers, when
        given, are given whole: a secret no longer there, or no longer secret, leaves the keyring."""
        params = own.params('servers/update', self._in(params))
        server_id = params['id']
        old = self._server_row(server_id)
        fields, given = self._secrets_given(params, old)
        store = self.server_store
        try:
            store.check(dict({column: old[column] for column in FIELDS.values()}, **fields), server_id)
        except ServerRefused as exc:
            raise _refused(exc) from None
        self._keep_secrets(server_id, given)
        # Refused, the values kept for names that had none are removed again; one that replaced a value kept stays.
        new = [(part, name) for part, name in given if name not in secret_names(old, part)]
        try:
            row, reset = self.write(lambda: store.update(server_id, fields))
        except ServerNotFound:
            self._drop_secrets(server_id, new)
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id}) from None
        except ServerRefused as exc:
            self._drop_secrets(server_id, new)
            raise _refused(exc) from None
        except BaseException:
            self._drop_secrets(server_id, new)
            raise
        self._drop_secrets(server_id, [(part, name) for part in SERVER_PARTS
                                       for name in secret_names(old, part) - secret_names(row, part)])
        self._server_told(server_id, not row['is_enabled'] or bool(given)
                          or any(row[column] != old[column] for column in REACHED))
        return self._out({'server': server(row), 'reset': reset})

    def remove_server(self, params: Any) -> dict:
        """`servers/remove`: forget a server, with its secret values, its rules and its tools; whether there was one.
        A secret the keyring will not remove keeps the server."""
        params = own.params('servers/remove', self._in(params))
        server_id = params['id']
        row = self.server_store.get(server_id)
        if row is None:
            return self._out({'removed': False})
        if any(secret_names(row, part) for part in SERVER_PARTS):
            try:
                self.storage.credentials.clear_server_secrets(server_id)
            except CredentialError:
                raise CredentialRefusedError(_('Could not remove the server’s secret values from the keyring. Unlock '
                                               'the keyring and retry.')) from None
        removed = bool(self.write(lambda: self.server_store.remove(server_id)))
        if removed:
            self._server_told(server_id, True)
        return self._out({'removed': removed})
