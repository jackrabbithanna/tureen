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
user or password), `near` (`project_models.near`) and `paid`, as the host was when that default was put. The engine writes them from the host's
row; a caller that gives them is refused, as for any member that is not known. So is one that gives the agent's `models`.

**What the person is asked before is never in a default:** `document.settings` and `without` may name no `approval.*` setting and not
`agent.summary_model` (`project_words.guarded`). A saved agent's own are left to the taking (`project_giving`), which takes only
what asks no less than the person's own settings.

**A put may say what it was made from** (`defaultsWere`, WP-436): for each member and each of `models` it names, what the caller
read there, null for nothing. Where the project has another now, the put is refused (`DefaultsChanged`) and changes nothing.

**A put may name the models the person said yes to** (`defaultsAgreed`, Use This from Now On), each with its role, null for the own
model, and with its host's facts as they were shown. Those facts are what is kept of them, and the put is refused (`DefaultsMoved`) where
the host is not so now. Of every other model it holds, which the person was not asked about, it keeps what `defaultsWere` had, or no
facts where that had none: a host that has moved meanwhile is then still asked about.

**A put changes what it names:** a member left out stays as it is, its kept facts too, and null clears it; so does each of
`models`. So the window that changes one keeps another's change to the rest, and a host that has gone since stands in the way of
nothing else. The folders are the project's own, and nothing here grants one."""
import dataclasses
import json
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..agent import saved
from ..project_models import entry, near
from ..project_words import guarded
from ..providers import public_url
from ..settings_descriptors import SettingRefused, validate
from ..settings_registry import OWN_INSTRUCTIONS

MEMBERS = ('agent', 'models', 'instructions')
MODELS = ('chat', 'decision', 'image')
AGENT_MEMBERS = ('agentId', 'preset', 'document', 'without')
ABSENT = ('speed', 'verbosity', 'system', 'allowedModels')
FACTS = ('hostType', 'address', 'near', 'paid')
# The most the whole of them may hold as it is kept, in bytes.
MOST_BYTES = 64 * 1024
# How `without` names a setting.
SETTING = 'settings.'


class DefaultsChanged(Exception):
    """The project has another default now than the one a put was made from: `field`, which."""

    def __init__(self, field: str):
        super().__init__(_('This default was changed in another window meanwhile. Save again to replace it.'))
        self.field = field


class DefaultsMoved(Exception):
    """A host is not what it was as the person said yes to a model on it: the `field`."""

    def __init__(self, field: str, host: str):
        super().__init__(_('{host} was changed while you were asked, so the project’s default was not changed.').format(host=host))
        self.field = field


class DefaultsRefused(Exception):
    """What a put of `defaults` holds that is not kept: the `field`, and `words` with a place for it and for the `facts`. Words that
    only a fault of the window's own could bring are English."""

    def __init__(self, field: str, words: str, **facts: Any):
        super().__init__(words.format(field=field, **facts))
        self.field, self.facts = field, facts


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
    settings'; `agreed` and `were`, the put's `defaultsAgreed`, None for none, and `defaultsWere`."""

    def __init__(self, host: Callable, paid: Callable, agent: Callable, document: Callable, registry: Any,
                 agreed: Optional[list] = None, were: Any = None):
        self.agreed, self.were = agreed, were if isinstance(were, dict) else {}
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
                kind: None if value is None else self._model(f'defaults.models.{kind}', kind, value) for kind, value in models.items()}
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

    def _kept(self, field: str, role: Optional[str], bound: dict, *were: Any) -> dict:
        """What is kept beside the model `bound` of a role, None for the own model; `were`, the models the project had there."""
        if self.agreed is None:
            return self._facts(field, bound['hostId'])
        said = next((item for item in self.agreed if (item['role'], item['hostId'], item['model'])
                     == (role, bound['hostId'], bound['model'])), None)
        if said is None:
            found = (entry(bound, old) or {} for old in were)
            return next(({name: old[name] for name in FACTS} for old in found if 'near' in old), {})
        now = self._facts(field, bound['hostId'])
        if any(now[name] != said[name] for name in FACTS):
            raise DefaultsMoved(field, (self.host(bound['hostId']) or {}).get('name') or now['address'])
        return now

    def _agent_were(self, role: Optional[str]) -> tuple:
        """The models the project's agent had for a role, None for its own: the default's, and that of its agent."""
        agent = self.were.get('agent')
        agent = agent if isinstance(agent, dict) else {}
        found = [part for part in (agent.get('document'), agent.get('models')) if isinstance(part, dict)]
        if role is None:
            return tuple(part.get('target') for part in found)
        return tuple(part['roles'].get(role) for part in found if isinstance(part.get('roles'), dict))

    @staticmethod
    def _beside(row: dict, paid: Any) -> dict:
        address = public_url(row['hostname'])
        return {'hostType': row['provider'] or 'ollama', 'address': address, 'near': near(address), 'paid': bool(paid)}

    def _leads(self, document: dict) -> dict:
        """`models` of a default's agent: the models its own document leads to, with their hosts' facts."""
        def kept(role: Optional[str], bound: Any) -> Optional[dict]:
            if not isinstance(bound, dict):
                return None
            try:
                return {'hostId': bound['hostId'], 'model': bound['model'], **self._kept('defaults.agent', role, bound, *self._agent_were(role))}
            except DefaultsRefused:  # its host is gone, which stands in the way of nothing here
                return None
        target = kept(None, document.get('target'))
        roles = {role: found for role, bound in (document.get('roles') or {}).items() if (found := kept(role, bound)) is not None}
        return {**({'target': target} if target else {}), **({'roles': roles} if roles else {})}

    def _model(self, field: str, kind: str, value: Any) -> dict:
        _object(field, value, ('hostId', 'model'))
        for name in ('hostId', 'model'):
            if not isinstance(value.get(name), str) or not value[name]:
                raise DefaultsRefused(f'{field}.{name}', _('{field}: must be text.'))
        return {'hostId': value['hostId'], 'model': value['model'],
                **self._kept(f'{field}.hostId', None, value, were.get(kind) if isinstance(were := self.were.get('models'), dict) else None)}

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
                                  **self._kept(f'{field}.document.target', None, document['target'], *self._agent_were(None))}
        if 'roles' in document:
            document['roles'] = {role: None if bound is None else {
                **bound, **self._kept(f'{field}.document.roles.{role}', role, bound, *self._agent_were(role))}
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
