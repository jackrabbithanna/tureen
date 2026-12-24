"""Which model a call names, worked out once for the tools that ask a model (`tools.tureen`) and for the call that
names one for a client (`models/resolve`): `model: {host, name}`, its host found by its id, else its name (case
aside), else its short name; or a `role`, of the kind asked, and its binding as the caller may use it. Each says in
its own words why there is none: a tool to a model, in English; the call to a person, translated (`NoTarget`).

`near` gives the names near a model's name that its host does not list, for the tools that ask a model (WP-276); a
name `holds` the words of a query (`words`) as `list_models` finds names by them. Nothing here reads a store."""
from typing import Callable, Optional

# Why a call names no model (`NoTarget.reason`).
UNKNOWN_HOST, TWO_HOSTS, NO_ROLE, OTHER_KIND, UNBOUND = 'unknown host', 'two hosts', 'no role', 'other kind', 'unbound'


class NoTarget(Exception):
    """A call names no model, for `reason`: `named` is the host or the role as it was given; `found` the hosts of
    that name (`TWO_HOSTS`); `role_kind` the kind of the role named (`OTHER_KIND`)."""

    def __init__(self, reason: str, named: str, found: tuple = (), role_kind: Optional[str] = None):
        super().__init__(reason)
        self.reason, self.named, self.found, self.role_kind = reason, named, tuple(found), role_kind


def host_id(hosts: list, short_name: Callable[[str], Optional[str]], named: str) -> str:
    """The id of the host `named` among `hosts` (the stored hosts' records): by its id, else its name (case aside),
    else its short name (`short_name(text)`, the store's lookup). `NoTarget` for none, or for a name two hosts have."""
    if any(host['id'] == named for host in hosts):
        return named
    wanted = named.strip().casefold()
    found = [host for host in hosts if str(host.get('name') or '').strip().casefold() == wanted]
    if len(found) == 1:
        return found[0]['id']
    if found:
        raise NoTarget(TWO_HOSTS, named, tuple(found))
    short = short_name(named.strip())
    if short is not None:
        return short
    raise NoTarget(UNKNOWN_HOST, named)


def target(args: dict, kind: str, role: str, hosts: Callable[[], list], settings,
           resolve_role: Callable[[str], Optional[tuple]]) -> tuple:
    """(host id, model) that `args` name: their `model` when given, else their `role`, or `role` when they name
    none, which must be a role of `kind` (chat, decision, image) with a binding `resolve_role(name)` gives. `hosts`
    gives the stored hosts, `settings` is the settings store (`role`, `host_by_short_name`). `NoTarget` for none.
    Reads the stores alone: whether the model may be used is the policy's to say."""
    named = args.get('model')
    if named is not None:
        return host_id(hosts(), settings.host_by_short_name, named['host']), named['name']
    role = args.get('role', role)
    row = settings.role(role)
    if row is None:
        raise NoTarget(NO_ROLE, role)
    if row['kind'] != kind:
        raise NoTarget(OTHER_KIND, role, role_kind=row['kind'])
    bound = resolve_role(role)
    if bound is None:
        raise NoTarget(UNBOUND, role)
    return bound


def words(query) -> list:
    """The words of a `query`, cut at white space, case aside."""
    return str(query or '').casefold().split()


def holds(name: str, wanted: list) -> bool:
    """Whether `name` holds each of `wanted` (`words`), case aside."""
    folded = name.casefold()
    return all(word in folded for word in wanted)


def near(given: str, names) -> list:
    """The names of `names` near `given`, a name not among them: each that equals it with case set aside, where any
    does, whatever else matches; else each that holds every word of it (`holds`). In the order of `names`, each
    once; none for a name with no word."""
    listed = list(dict.fromkeys(names))
    folded = given.casefold()
    same = [name for name in listed if name.casefold() == folded]
    if same:
        return same
    wanted = words(given)
    return [name for name in listed if holds(name, wanted)] if wanted else []
