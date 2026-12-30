"""The question before a model a project's default did not mean is used (step 23, WP-436): what of it the engine decides. What is kept
and what is asked is `project_models`' (the part `projectModels` of a session's settings).

**Where it stands.** `Engine._start` looks (`looks`) at the model of every run that asks one, and at each role's, with their hosts' rows as
they are then, after its other checks and before anything of the message is stored; so do Compact and Count Exactly, which send a
session's words too. Where something is asked it refuses (`ProjectModelsError`), whoever sent it, with all that is asked at once in its
`data`. A window asks the person and sends the message again with the answer (`modelsAgreed` in its metadata), which is taken where it is of
the very host, type, address, near and paid the engine finds now, and is asked again where it is not. A command and any other client
have the words alone, and may send no answer. What is then kept (`settled`) is made of the facts this one look found, never of a second:
a host changed between the look and the write has not been said yes to.

**Then as each stretch of a run begins** (`RunContext.led`, `Asking.refused`): a run may wait in the queue, for an answer or over a restart, and
its host may be changed meanwhile. A stretch reaches its model through `chat_run.check_target`, `decision_run`, `image_run` or a tool's own check,
and each of these looks with the very row its connection is made from: what `looks` would ask about is not sent, and the run, or
the call, fails in words. The next message of the session asks. The further requests of that stretch use the connection already made, to
the address it was made for; a host changed while an agent works is noticed as its next stretch begins, or, for a model a tool, a sub-agent or
a summary reaches, as that is reached.

**What is of the project's default** (`uses`): the session's own model, for a turn, a decision, an image and an agent's run, and a
compact made for a turn; and the model each role is bound to, by the session as the default bound it, or, where the default's was
gone, by Preferences. Of any other run (a recipe's, a command's one call, a compact asked by hand) the own model is of it only where it
is the very model of the entry. **A recipe's run takes no project's default**, a command's neither (`tureen recipe run --project`): it
sends no part. An outside client's session cannot have it.

**A command's one call of `decide` or `generate_image`** (`CALLS`: `tureen decide --project`, `tureen image --project`, WP-442) names the
model it asks in its arguments, by its host's id where that is the project's default's, and in a session that carries the part that model is the
session's own: judged at the send, and again as the tool reaches its host (`refused`), there by the host it did reach, however the call named
it. A call of a session with no part is not looked at, as before.

**The person's own choice** (`modelChosen`) is judged by what its host was as they chose it, and by nothing of the default's.

**What this is not:** Paid hosts (`approval.paid`) is asked of tools' calls, not of a chat's, a decision's or an image's own model, so for
those this question is the only one. And who is a window is what a connection says of itself: a program of the same user that speaks
to the socket could say it is one, and answer for the person."""
from gettext import gettext as _
from typing import Any, Callable, List, NamedTuple, Optional

from ..agent.laying import ORCHESTRATOR
from ..project_giving import line
from ..project_models import FACTS, PART, asks, body, near
from . import records as rec
from .errors import ProjectModelsError

# The runs whose own model stands where the project's default put one.
LED = ('chat', 'agent', 'decision', 'image')
# The calls a command's `tool` run makes whose named model stands there too.
CALLS = ('decide', 'generate_image')


def facts(row: dict, paid: Any) -> dict:
    """What a host is now, as `project_defaults` keeps it beside a model."""
    from ..providers import public_url  # late, as below: a command looks too (`cli.in_project.judged`), and loads no provider
    address = public_url(row['hostname'])
    return {'hostType': row['provider'] or 'ollama', 'address': address, 'near': near(address), 'paid': bool(paid)}


def type_name(provider: Any) -> str:
    """A host's type as it is named; one there is no more as it was kept."""
    from ..providers import provider_class
    try:
        return provider_class(provider).label
    except ValueError:
        return str(provider)


class Look(NamedTuple):
    """One use of a model in a run about to start: its `role`, None for the session's own model; `now`, `{hostId, model}` with its host's
    facts as they were found; the `entry` it is judged by, the person's own choice where `chosen`; and what is `asked`, None for nothing."""
    role: Optional[str]
    now: dict
    entry: dict
    chosen: bool
    asked: Optional[dict]


def _same(one: Any, other: Any) -> bool:
    return (one['hostId'], one['model']) == (other['hostId'], other['model'])


def _one_call(record: dict) -> bool:
    """Whether the run is a command's one call of a tool that asks a model a project has a default of (`CALLS`)."""
    return record['kind'] == 'tool' and record.get('name') in CALLS


def _own_model(record: dict, bound: Callable[[str], Optional[dict]]) -> Optional[dict]:
    """The model that stands in the place of the session's own in a run of `record`; None where that is not the run's to say."""
    if record['kind'] == rec.COMPACT:
        return (record.get('turn') or {}).get('target')
    if _one_call(record):
        named = (record.get('arguments') or {}).get('model')
        return {'hostId': named.get('host'), 'model': named.get('name')} if isinstance(named, dict) else None
    if record['kind'] not in LED:
        return None
    return record.get('target') or (bound(ORCHESTRATOR) if record['kind'] == 'agent' else None)


def uses(settings: dict, record: dict, preference: Callable[[str], Optional[dict]], chosen: Optional[dict] = None) -> list:
    """(the role, None for the session's own model; the model that is used for it now; the entry) of each use of the project's default
    in a run of `record`. `preference(role)` is the role's binding in Preferences. `chosen`, where it is the run's own model, is its entry."""
    part, own = settings.get(PART) or {}, settings.get('roles') or {}

    def bound(role: str) -> Optional[dict]:
        return own.get(role) or preference(role)
    found = []
    entry, model, named = part.get('target'), _own_model(record, bound), record.get('target')
    if entry is not None and named and _same(named, entry) and (model is None or not _same(model, entry)):
        found.append((None, named, entry))
    if model is not None:
        entry = chosen if chosen is not None and _same(model, chosen) else entry
        if entry is not None:
            found.append((None, model, entry))
    for role, entry in (part.get('roles') or {}).items():
        if own.get(role) and not _same(own[role], entry):
            continue  # the person bound it to another
        model = bound(role)
        if model is not None:
            found.append((role, model, entry))
    return found


class Asking:
    """The looks of one engine: its hosts, whether one is paid, and what Preferences bind."""

    def __init__(self, host: Callable[[str], Optional[dict]], paid: Callable[[str], bool],
                 binding: Callable[[str], Optional[dict]]):
        self.host, self.paid, self.binding = host, paid, binding

    def facts(self, row: dict) -> dict:
        try:
            paid = self.paid(row['id'])
        except KeyError:  # removed while it was read
            paid = True
        return facts(row, paid)

    def type_name(self, provider: Any) -> str:
        return type_name(provider)

    def looks(self, settings: Optional[dict], record: dict, chosen: Optional[dict] = None) -> List[Look]:
        """The look at each model a run of `record` in a session of `settings` uses for its project's default's, before it starts; `chosen`, the
        model the message says the person chose. What is `asked` is `{role, hostId, model, hostName, hostType, typeName, address, near, paid, was}`:
        `was` the entry, with its host's name where that is there, and `chosen` true beside them where it is the person's own choice. A
        host that is gone is not looked at: no request can go to it."""
        found = []
        for role, model, entry in uses(settings, record, self.binding, chosen) if settings and settings.get(PART) else ():
            row = self.host(model['hostId'])
            if row is None:
                continue
            now = {'hostId': model['hostId'], 'model': model['model'], **self.facts(row)}
            asked, own = None, entry is chosen
            if asks(entry, now):
                was = self.host(entry['hostId'])
                asked = {'role': role, **now, 'hostName': row['name'], 'typeName': self.type_name(now['hostType']), **({'chosen': True} if own else {}),
                         'was': {**{name: value for name, value in entry.items() if name != 'yes'},
                                 **({'typeName': self.type_name(entry['hostType'])} if 'hostType' in entry else {}),
                                 **({'hostName': was['name']} if was is not None else {})}}
            found.append(Look(role, now, entry, own, asked))
        return found

    def refused(self, session: Optional[dict], record: dict, row: dict, model: Any) -> Optional[str]:
        """Why `model` on the host of `row`, the row a connection is made from, may not be asked by a run of `record` in `session` as
        that is now; None where it may (see the module)."""
        settings = (session or {}).get('settings') or {}
        if not settings.get(PART):
            return None
        now = {'hostId': row['id'], 'model': model, **self.facts(row)}
        if _one_call(record):  # what it reached, whichever way the call named it
            record = {**record, 'arguments': {'model': {'host': row['id'], 'name': model}}}
        if any(_same(used, now) and asks(entry, now) for _role, used, entry in uses(settings, record, self.binding)):
            # No message can be sent in the session of a command's one call.
            words = _('{model} on {host} is not what the project’s default was saved with, and you have not said yes to it. Nothing '
                      'was sent to it. Name a model with --model, or change the project’s defaults in Tureen’s window.') if _one_call(record) else _(
                '{model} on {host} is not what the project’s default was saved with, and you have not said yes to it. Nothing '
                'was sent to it. Send a message in this session to be asked.')
            return words.format(model=line(model), host=line(row['name']))
        return None


def settled(settings: dict, looks: List[Look]) -> Optional[dict]:
    """The part of `settings` once a run may start whose `looks` were all found good or agreed to (`check`); None for nothing left. It is made
    of the facts of those looks. The model the person chose themselves, and a role they bound, are of the project's default no more. What
    they agreed to is kept with the facts it was said of, and so is a model that took another's place unasked; an entry that is another than
    the one looked at, changed meanwhile, stays as it is."""
    part, own = settings[PART], settings.get('roles') or {}
    kept = {None: part.get('target'), **(part.get('roles') or {})}
    entries = dict(kept)
    for look in looks:
        if look.chosen:
            entries[None] = {**look.now, 'yes': True} if look.asked is not None else None
        elif kept.get(look.role) != look.entry:
            continue
        elif look.asked is not None:
            entries[look.role] = {**look.now, 'yes': True}
        elif not _same(look.now, look.entry):
            entries[look.role] = look.now
    roles = {role: entry for role, entry in entries.items() if role is not None and entry is not None
             and not (own.get(role) and not _same(own[role], entry))}
    if entries[None] is None and not roles:
        return None
    return {'project': part['project'], **({'target': entries[None]} if entries[None] is not None else {}),
            **({'roles': roles} if roles else {})}


def told(models: List[dict]) -> str:
    """What is asked, for a client that cannot ask it."""
    return body(models, line) + '\n\n' + _('Send a message in this session from Tureen’s window to be asked.')


def check(looks: List[Look], agreed: Any, project: str) -> None:
    """ProjectModelsError, of all that is asked, where some of it was not agreed to as it was found."""
    models = [look.asked for look in looks if look.asked is not None]
    said = [(item['role'], item['hostId'], item['model'], *(item[name] for name in FACTS)) for item in agreed]
    if any((item['role'], item['hostId'], item['model'], *(item[name] for name in FACTS)) not in said for item in models):
        raise ProjectModelsError(told(models), {'project': project, 'models': models})


__all__ = ['Asking', 'LED', 'Look', 'check', 'facts', 'settled', 'told', 'uses']
