"""Which of a session's models a project's default led to, and what is asked before one is used that is not what the project kept
(step 23, WP-436). Read by the engine, which decides, and by the window, which asks. No widgets, no engine.

**The part `projectModels` of a session's settings** (`PART`), `{project, target?, roles?}`: `project`, the id of the project whose
default it was; `target`, what that kept of the session's own model, and `roles`, by name, of each role's. Each is an entry
`{hostId, model}` with `FACTS` beside it, all four or, where they are not known, none: what the host was as the default was put. The
window sends it with the message that makes the session (`with_part`). From then on the engine alone changes it
(`engine.project_models`): an entry the person said yes to holds the model and the facts they said it of, with `yes`.

**An entry is of a use, not of a model**: `target` is what the default kept for whatever the session's own model is now, `roles`
for whatever a role is bound to now, so that a model put in the place of one that is gone is judged by what the gone one was. It
ends with the person choosing a model themselves (`modelChosen` in the message that is sent with it; for a role, a binding of the
session's own).

**The person's own choice** goes with its message as an entry of its own, `CHOSEN`, with the facts of the host as the person saw it at
the pick. It is judged by those and never by the default's: a far or paid model they picked is not asked about, one that has moved
away or was marked as paid since is.

**What is asked** (`asks`): a model that is far, where the entry's was near, or paid, where it was not; and any far or paid one where
the entry has no facts. After a yes, any far or paid model or host but the very one it was said of. A model that is near and
costs nothing is never asked about."""
import copy
import re
from gettext import gettext as _, ngettext
from typing import Any, Callable, List, Optional

PART = 'projectModels'
FACTS = ('hostType', 'address', 'near', 'paid')
# In the metadata of a message that starts a run, beside the session's settings, and in the `turn` of `sessions/compact`: the model where
# that is the person's own choice, an entry with its facts, and the models they said yes to, each as it was asked of them. A window
# alone may send them.
CHOSEN, AGREED = 'modelChosen', 'modelsAgreed'
# What an agreed model holds: the role it is of (None for the session's own model), and what the engine said of it.
AGREED_FIELDS = ('role', 'hostId', 'model', *FACTS)
# The networks of this computer and of a local one, written out: `ipaddress`'s `is_private` holds others too.
NEAR_4 = ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '0.0.0.0/32')
LINK_LOCAL, NEAR_6 = 'fe80::/10', ('::1/128', '::/128', 'fc00::/7')
LOCAL_ENDINGS = ('.localhost', '.local', '.home.arpa')


def near(address: Any) -> bool:
    """Whether a host's address is one of this computer or of the local network: a Unix socket; an IPv4 address of `NEAR_4`; an IPv6
    one of `NEAR_6` or, with a zone too, `LINK_LOCAL`, and one that is an IPv4 address mapped, judged by that; and of names `localhost`,
    one under `LOCAL_ENDINGS`, and one with no dot. Everything else is far: NAT64, 6to4 and Teredo, 100.64.0.0/10, a name that ends in
    a number or in `0x…`, which is an address written another way (`134744072` is 8.8.8.8), one that is not plain ASCII, and what
    cannot be read. Nothing is looked up."""
    from ipaddress import IPv4Address, ip_address, ip_network
    from urllib.parse import urlsplit
    text = address.strip() if isinstance(address, str) else ''
    try:
        parts = urlsplit(text)
        name = (parts.hostname or '').lower()
    except ValueError:
        return False
    if text.startswith('/') and not text.startswith('//') or parts.scheme in ('unix', 'http+unix'):
        return True
    if not name or re.search(r'[\\\s]', text):  # a backslash is read in ways that differ
        return False
    try:
        found: Any = ip_address(name)
    except ValueError:
        if not re.fullmatch(r'[a-z0-9_-]+(\.[a-z0-9_-]+)*\.?', name):
            return False
        whole = name.removesuffix('.')
        last = whole.rpartition('.')[2]
        if last.isdigit() or last.startswith('0x'):
            return False
        return '.' not in name or whole == 'localhost' or whole.endswith(LOCAL_ENDINGS)
    if found.version == 6:
        if found.scope_id is not None or found in ip_network(LINK_LOCAL):
            return found in ip_network(LINK_LOCAL)
        if found.ipv4_mapped is None:
            return any(found in ip_network(each) for each in NEAR_6)
        found = found.ipv4_mapped
    return isinstance(found, IPv4Address) and any(found in ip_network(each) for each in NEAR_4)


def _named(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def facts_read(value: dict) -> bool:
    return (isinstance(value.get('hostType'), str) and isinstance(value.get('address'), str)
            and isinstance(value.get('near'), bool) and isinstance(value.get('paid'), bool))


def entry_reads(entry: Any) -> bool:
    if not isinstance(entry, dict) or not _named(entry.get('hostId')) or not _named(entry.get('model')):
        return False
    rest = set(entry) - {'hostId', 'model'}
    if not rest:
        return True
    return rest - {'yes'} == set(FACTS) and facts_read(entry) and entry.get('yes', True) is True


def reads(part: Any) -> bool:
    """Whether this is the part as it is kept."""
    if not isinstance(part, dict) or not set(part) <= {'project', 'target', 'roles'} or not _named(part.get('project')):
        return False
    roles = part.get('roles', {})
    return (('target' not in part or entry_reads(part['target'])) and isinstance(roles, dict)
            and all(_named(role) and entry_reads(entry) for role, entry in roles.items()))


def answered(part: Any) -> bool:
    """Whether an entry says yes, which the engine alone writes."""
    return any('yes' in entry for entry in [*([part['target']] if 'target' in part else ()), *(part.get('roles') or {}).values()])


def agreed_reads(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, dict) and set(item) == set(AGREED_FIELDS) and (item['role'] is None or _named(item['role']))
        and _named(item['hostId']) and _named(item['model']) and facts_read(item) for item in value)


def chosen_reads(value: Any) -> bool:
    """Whether this is a model the person chose, with the facts of its host as they chose it."""
    return isinstance(value, dict) and set(value) == {'hostId', 'model', *FACTS} and entry_reads(value)


def seen(host: Optional[dict]) -> Optional[dict]:
    """The facts of a host as the window has it (`directory.view_host`); None for none."""
    if not host:
        return None
    return {'hostType': host['provider'] or 'ollama', 'address': host['hostname'], 'near': near(host['hostname']), 'paid': bool(host['paid'])}


def entry(binding: Any, kept: Any = None) -> Optional[dict]:
    """The entry of the model `binding` (`{hostId, model}`), with the facts of `kept` where that is of the same model; None for no
    binding."""
    if not isinstance(binding, dict) or not binding.get('hostId') or not binding.get('model'):
        return None
    made = {'hostId': binding['hostId'], 'model': binding['model']}
    if isinstance(kept, dict) and (kept.get('hostId'), kept.get('model')) == (made['hostId'], made['model']) and facts_read(kept):
        made.update({name: kept[name] for name in FACTS})
    return made


def part(project_id: str, target: Optional[dict], roles: Optional[dict] = None) -> Optional[dict]:
    """The part of these entries; None for none."""
    roles = {role: each for role, each in (roles or {}).items() if each is not None}
    if target is None and not roles:
        return None
    return {'project': project_id, **({'target': target} if target is not None else {}), **({'roles': roles} if roles else {})}


def asks(entry: dict, now: dict) -> bool:
    """Whether the person is asked before the model of `now` (`{hostId, model}` and its facts) is used for the use `entry` is of."""
    if now['near'] and not now['paid']:
        return False
    if any(name not in entry for name in FACTS):
        return True
    if entry.get('yes') and any(entry[name] != now[name] for name in ('hostId', 'model', 'hostType', 'address')):
        return True
    return entry['near'] and not now['near'] or now['paid'] and not entry['paid']


def answer(models: List[dict]) -> List[dict]:
    """The yes to these, as it is sent: each as it was asked of the person."""
    return [{name: item[name] for name in AGREED_FIELDS} for item in models]


def with_metadata(params: dict, ext: str, kept: Optional[dict] = None, chosen: Optional[dict] = None,
                  agreed: Optional[List[dict]] = None) -> dict:
    """The params of a message that starts a run, with what it says of its models under `ext` (`records.EXT`): `kept`, the part, among the
    settings of the session it makes; its model, where that is the person's own choice (`chosen`); and the models they said yes to."""
    if kept is None and chosen is None and not agreed:
        return params
    made = copy.deepcopy(params)
    ours = made['message'].setdefault('metadata', {}).setdefault(ext, {})
    if kept is not None:
        ours['sessionSettings'] = {**(ours.get('sessionSettings') or {}), PART: kept}
    if chosen is not None:
        ours[CHOSEN] = chosen
    if agreed:
        ours[AGREED] = answer(agreed)
    return made


# The words, of what the engine says is asked (`engine.project_models.asked`): plain text, a line for each thing said.

def _host(was: dict) -> str:
    """The host an entry is of, as it is named: its name, where it is still there, else its address as it was."""
    return was.get('hostName') or was.get('address') or _('a host that was removed')


def _use(item: dict, line: Callable[[Any], str]) -> str:
    """What a model is for, the session's own model or a role, and which it is."""
    names = {'model': line(item['model']), 'host': line(item['hostName']), 'address': line(item['address'])}
    if item['role'] is None:
        return _('The model of this session: {model} on {host}, at {address}').format(**names)
    return _('The role {role}: {model} on {host}, at {address}').format(role=line(item['role']), **names)


def grouped(models: List[dict]) -> List[List[dict]]:
    """What is asked, that of one model and in place of one and the same together."""
    found: dict = {}
    for item in models:
        was = item['was']
        found.setdefault((item['hostId'], item['model'], was['hostId'], was['model'], was.get('hostType'), was.get('address'),
                          was.get('near'), was.get('paid'), bool(item.get('chosen'))), []).append(item)
    return list(found.values())


def about(items: List[dict], line: Callable[[Any], str]) -> List[str]:
    """The lines of one model that is asked about: a line for each use of it, with its host and address; in place of what; and what
    changed."""
    now, was = items[0], items[0]['was']
    said = [_use(item, line) for item in items]
    if (was['hostId'], was['model']) != (now['hostId'], now['model']):
        said.append(_('In place of {model} on {host}.').format(model=line(was['model']), host=line(_host(was))))
    elif was.get('address') not in (None, now['address']):
        said.append(_('In place of the same model at {address}.').format(address=line(was['address'])))
    if was['hostId'] == now['hostId'] and was.get('hostType') not in (None, now['hostType']):
        said.append(_('This host is now {type2}; it was {type}.').format(type=line(was['typeName']), type2=line(now['typeName'])))
    far, paid = not now['near'] and was.get('near') is not False, now['paid'] and was.get('paid') is not True
    if not far and not paid:  # neither is new: the yes was said of another model, address or type
        far, paid = not now['near'], now['paid']
    if far:
        said.append(_('This is not on your computer or network.'))
    if paid:
        said.append(_('This host is marked as paid.'))
    return said


def heading(models: List[dict]) -> str:
    return ngettext('Use This Model?', 'Use These Models?', len(grouped(models)))


def body(models: List[dict], line: Callable[[Any], str]) -> str:
    """What is asked, in plain text; the names pass through `line`."""
    groups = grouped(models)
    if all(item.get('chosen') for item in models):
        return '\n\n'.join([_('This is not what it was when you chose it. Nothing has been sent.'),
                            *('\n'.join(about(items, line)) for items in groups)])
    return '\n\n'.join([_('This is not what the project’s default was saved with. Nothing has been sent.'), *('\n'.join([
        *about(items, line), *([_('It was not so when you chose it.')] if items[0].get('chosen') else [])]) for items in groups)])


__all__ = ['AGREED', 'CHOSEN', 'FACTS', 'PART', 'about', 'agreed_reads', 'answer', 'answered', 'asks', 'body', 'chosen_reads', 'entry',
           'entry_reads', 'grouped', 'heading', 'near', 'part', 'reads', 'seen', 'with_metadata']
