"""What a project gives a new session of it (step 23, WP-436), `defaults` in the project's row and in `projects/get`: its form, the
checks `projects/put` makes, and what is kept beside a model. No widgets, and no SQL.

`{agent?, models?, instructions?}`, each member there only where the project has that default, `{}` for none:

- `agent`, `{agentId, preset, document, without?}`: the agent a new tab begins with, a saved one by its id (`agentId`, `preset`
  null) or a built-in one by its English name (`preset`, one of `saved.BUILT_INS`, `agentId` null), and what differs from it:
  `document`, in the form of a saved agent's document and held to that one's checks (`agent.saved.check`), each field it has
  taken whole in place of the agent's, but for `settings`, taken key by key over the agent's. Its `name` is the agent's as it
  was. `without` names the fields the agent has and the tab had not, of those whose absence no value of a document says (`ABSENT`:
  Standard speed, Automatic detail, the setting's instructions, no allowed models of its own), and as `settings.` and its key a
  setting the agent has and the tab had not. `models`, beside them, `{target?, roles?}`: the models the agent itself led to
  as the default was put, its own target and each role's, each with the facts below; of one whose host was gone, nothing.
- `models`, `{chat?, decision?, image?}`, each `{hostId, model}` with what is kept beside a model.
- `instructions`, text, held to the check of Your Instructions (`settings_descriptors.validate`).

**Beside each model**, that of `document.target` and of each role in `document.roles` too, stand `hostType`, `address` (with no
user or password), `near` (`near`) and `paid`, as the host was when that default was put. The engine writes them from the host's
row; a caller that gives them is refused, as for any member that is not known. So is one that gives the agent's `models`.

**What the person is asked before is never in a default:** `document.settings` and `without` may name no `approval.*` setting and not
`agent.summary_model` (`project_words.guarded`). A saved agent's own are left to the taking (`project_giving`), which takes only
what asks no less than the person's own settings.

**A put may say what it was made from** (`defaultsWere`, WP-436): for each member and each of `models` it names, what the caller
read there, null for nothing. Where the project has another now, the put is refused (`DefaultsChanged`) and changes nothing.

**A put changes what it names:** a member left out stays as it is, its kept facts too, and null clears it; so does each of
`models`. So the window that changes one keeps another's change to the rest, and a host that has gone since stands in the way of
nothing else. The folders are the project's own, and nothing here grants one."""
import dataclasses
import ipaddress
import json
from gettext import gettext as _
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from ..agent import saved
from ..project_words import guarded
from ..providers import public_url
from ..settings_descriptors import SettingRefused, validate
from ..settings_registry import OWN_INSTRUCTIONS
from ..tools.web import local_address

MEMBERS = ('agent', 'models', 'instructions')
MODELS = ('chat', 'decision', 'image')
AGENT_MEMBERS = ('agentId', 'preset', 'document', 'without')
ABSENT = ('speed', 'verbosity', 'system', 'allowedModels')
FACTS = ('hostType', 'address', 'near', 'paid')
# The most the whole of them may hold as it is kept, in bytes.
MOST_BYTES = 64 * 1024
# How `without` names a setting.
SETTING = 'settings.'
# The endings of a name that is of the local network alone, and Teredo's addresses, which are reached over the internet.
LOCAL_ENDINGS = ('.local', '.home.arpa')
TEREDO = ipaddress.ip_network('2001::/32')


class DefaultsChanged(Exception):
    """The project has another default now than the one a put was made from: `field`, which."""

    def __init__(self, field: str):
        super().__init__(_('This default was changed in another window meanwhile. Save again to replace it.'))
        self.field = field


class DefaultsRefused(Exception):
    """What a put of `defaults` holds that is not kept: the `field`, and `words` with a place for it and for the `facts`. Words that
    only a fault of the window's own could bring are English."""

    def __init__(self, field: str, words: str, **facts: Any):
        super().__init__(words.format(field=field, **facts))
        self.field, self.facts = field, facts


def near(address: Any) -> bool:
    """Whether a host's address is one of this computer or of the local network: a Unix socket; an IP address that is not a
    public one (`tools.web.local_address`: loopback, private, link-local, shared), but for Teredo's; or, of names, `localhost`, one
    with no dot, and one under `.local` or `.home.arpa`. A name that ends in a number or in `0x…` is an address written another way
    (`134744072` is 8.8.8.8), and is far. Nothing is looked up, and an address that cannot be read is far."""
    text = address.strip() if isinstance(address, str) else ''
    try:
        parts = urlsplit(text)
        name = parts.hostname
    except ValueError:
        return False
    if text.startswith('/') or parts.scheme in ('unix', 'http+unix'):
        return True
    if not name:
        return False
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        name = name.rstrip('.').lower()
        last = name.rpartition('.')[2]
        return bool(last) and not last.isdigit() and not last.startswith('0x') and ('.' not in name or name.endswith(LOCAL_ENDINGS))
    return local_address(name) and not (address.version == 6 and address in TEREDO)


def _object(field: str, value: Any, known: tuple) -> dict:
    if not isinstance(value, dict):
        raise DefaultsRefused(field, _('{field}: must be an object.'))
    for name in value:
        if name not in known:
            raise DefaultsRefused(f'{field}.{name}', _('{field}: there is no such field here.'))
    return value


class Checks:
    """The checks of one put: `host(id)`, a host's row or None; `paid(id)`; `agent(id)`, a saved agent as the store has it or None;
    `document(document, held)`, the findings of a saved agent's checks, which may have the name `held`; `registry`, the
    settings'."""

    def __init__(self, host: Callable, paid: Callable, agent: Callable, document: Callable, registry: Any):
        self.host, self.paid, self.agent, self.document, self.registry = host, paid, agent, document, registry

    def read(self, given: Any) -> dict:
        """What a put gives, checked, each model with its facts: only the members named, None for one cleared.
        `DefaultsRefused`."""
        given = _object('defaults', given, MEMBERS)
        made: dict = {}
        if 'agent' in given:
            made['agent'] = None if given['agent'] is None else self._agent(given['agent'])
        if 'models' in given:
            models = _object('defaults.models', {} if given['models'] is None else given['models'], MODELS)
            made['models'] = {kind: None for kind in MODELS} if given['models'] is None else {
                kind: None if value is None else self._model(f'defaults.models.{kind}', value) for kind, value in models.items()}
        if 'instructions' in given:
            made['instructions'] = self._instructions(given['instructions'])
        return made

    def _facts(self, field: str, host_id: str) -> dict:
        row = self.host(host_id)
        try:
            paid = self.paid(host_id) if row is not None else None
        except KeyError:  # removed while it was read
            row = None
        if row is None:
            raise DefaultsRefused(field, _('{field}: there is no such host.'))
        return self._beside(row, paid)

    @staticmethod
    def _beside(row: dict, paid: Any) -> dict:
        address = public_url(row['hostname'])
        return {'hostType': row['provider'] or 'ollama', 'address': address, 'near': near(address), 'paid': bool(paid)}

    def _leads(self, document: dict) -> dict:
        """`models` of a default's agent: the models its own document leads to, with their hosts' facts."""
        def kept(bound: Any) -> Optional[dict]:
            if not isinstance(bound, dict):
                return None
            try:
                return {'hostId': bound['hostId'], 'model': bound['model'], **self._facts('', bound['hostId'])}
            except DefaultsRefused:  # its host is gone, which stands in the way of nothing here
                return None
        target = kept(document.get('target'))
        roles = {role: found for role, bound in (document.get('roles') or {}).items() if (found := kept(bound)) is not None}
        return {**({'target': target} if target else {}), **({'roles': roles} if roles else {})}

    def _model(self, field: str, value: Any) -> dict:
        _object(field, value, ('hostId', 'model'))
        for name in ('hostId', 'model'):
            if not isinstance(value.get(name), str) or not value[name]:
                raise DefaultsRefused(f'{field}.{name}', _('{field}: must be text.'))
        return {'hostId': value['hostId'], 'model': value['model'], **self._facts(f'{field}.hostId', value['hostId'])}

    def _agent(self, value: Any) -> dict:
        field = 'defaults.agent'
        _object(field, value, AGENT_MEMBERS)
        agent_id, preset, document = (value.get(name) for name in ('agentId', 'preset', 'document'))
        if agent_id is None:
            if preset not in saved.BUILT_INS:
                raise DefaultsRefused(f'{field}.preset', '{field}: must be one of: {names}.', names=', '.join(saved.BUILT_INS))
            held = preset
            own = saved.small_model()['document'] if preset == saved.SMALL_MODEL else {}
        else:
            if preset is not None:
                raise DefaultsRefused(f'{field}.preset', '{field}: must be left out where a saved agent is named.')
            row = self.agent(agent_id) if isinstance(agent_id, str) else None
            if row is None:
                raise DefaultsRefused(f'{field}.agentId', _('{field}: there is no such agent.'))
            held, own = row['name'], row['document']
        found = self.document(document, held)
        if found:
            named = '' if found[0]['field'] == saved.AGENT else f'.{found[0]["field"]}'
            raise DefaultsRefused(f'{field}.document{named}', found[0]['message'].replace('{', '{{').replace('}', '}}'))
        settings = document.get('settings') or {}
        for key in settings:
            if guarded(key):
                raise DefaultsRefused(f'{field}.document.settings.{key}', '{field}: a default does not say what is asked first.')
        without = value.get('without') or []
        if not isinstance(without, list) or any(
                not isinstance(name, str) or name not in ABSENT and not (
                    name.startswith(SETTING) and (key := name[len(SETTING):]) in self.registry and not guarded(key)
                    and key not in settings) or name in document for name in without):
            raise DefaultsRefused(f'{field}.without', '{field}: must be a list of: {names}, or settings, each not in the document.',
                                  names=', '.join(ABSENT))
        document = dict(document)
        if 'target' in document:
            document['target'] = {**document['target'],
                                  **self._facts(f'{field}.document.target', document['target']['hostId'])}
        if 'roles' in document:
            document['roles'] = {role: None if bound is None else {
                **bound, **self._facts(f'{field}.document.roles.{role}', bound['hostId'])}
                for role, bound in document['roles'].items()}
        leads = self._leads(own)
        return {'agentId': agent_id, 'preset': preset, 'document': document,
                **({'without': list(dict.fromkeys(without))} if without else {}), **({'models': leads} if leads else {})}

    def _instructions(self, value: Any) -> Optional[str]:
        """The text, held to the check of Your Instructions; None for none, or one of white space alone."""
        if value is None:
            return None
        try:
            validate(dataclasses.replace(self.registry.get(OWN_INSTRUCTIONS), key='instructions'), value)
        except SettingRefused as exc:
            raise DefaultsRefused('defaults.instructions', str(exc).replace('{', '{{').replace('}', '}}')) from None
        return value if value.strip() else None


def unchanged(kept: dict, were: Any) -> None:
    """`DefaultsChanged` where the project has another default than `were` says, in what that names."""
    were = _object('defaultsWere', were, MEMBERS)
    for name, value in were.items():
        if name == 'models':
            for kind, model in _object('defaultsWere.models', value, MODELS).items():
                if (kept.get('models') or {}).get(kind) != model:
                    raise DefaultsChanged(f'defaults.models.{kind}')
        elif kept.get(name) != value:
            raise DefaultsChanged(f'defaults.{name}')


def merged(kept: dict, given: dict) -> dict:
    """The defaults a project has after a put: those `kept`, with what was `given` (`Checks.read`) in their place, and no member
    for one cleared. `DefaultsRefused` where the whole holds too much."""
    models = {**kept.get('models', {}), **given.get('models', {})}
    made = {**kept, **given, 'models': {kind: models[kind] for kind in MODELS if models.get(kind) is not None}}
    made = {name: made[name] for name in MEMBERS if made.get(name)}
    size = len(json.dumps(made, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'surrogatepass'))
    if size > MOST_BYTES:
        raise DefaultsRefused('defaults', _('{field}: it is {size} KiB, and a project’s defaults may hold at most {most} KiB.'),
                              size=-(-size // 1024), most=MOST_BYTES // 1024)
    return made
