"""The question before a model is used whose host is not what the person knew it as (step 23, WP-436, WP-445): what of it the engine decides.
What is kept, and the one rule of what is asked, is `project_models`'.

**Where it stands.** `Engine._start` looks (`looks`) at each model a run is sent for, in every session: its own, each of a comparison's and of a
model conversation's, that of each role its tools or agents may use, and each other the person's settings or a saved recipe leads it to
(`Engine._leads`): the one Model for Compact names, for a run that may compact and for a chat's turn with Autocompact on in the window, and each a recipe's steps
name outright. It looks with their hosts' rows as they are then, after its other
checks and before anything of the message is stored. So do Compact, at the model that writes and at the session's own, which writes where that cannot, and Count
Exactly, which send a session's words too. Where something is
asked it refuses (`ProjectModelsError`), whoever sent it, with all that is asked at once in its `data`. A window asks the person and
sends the message again with the answer (`modelsAgreed` in its metadata), which is taken where it is of the very host, type, address, near
and paid the engine finds now, and is asked again where it is not. A command and any other client have the words alone, and may send no
answer. What is then kept, in the run (`kept`) and of the project's default (`settled`), is made of the facts this one look found, never of
a second: a host changed between the look and the write has not been said yes to.

**What each is judged by:**

- **The person's own choice** (`modelChosen`), where the message says it, of the session's own model or of a role's: what the host was as they chose
  the model, and nothing else. A role Preferences bind is no such choice.
- **The project's default** (`uses`), where the session has the part `projectModels`: what the default kept.
- **An earlier run**: what the newest run of the session that was sent for the same model of the same host kept (`before`), a refused, a
  failed and a compact's among them.
- With none of these there is nothing to compare: the host is taken as it is, and the run keeps that. So it is with a new session whose
  model nobody chose in the tab, a model or a role's binding new to the session, and a session with runs from before WP-445 alone.

A quick ask and a call of a tool by itself (a command's `tool` run, an outside client's) are not judged by an earlier run. No message can be
sent after such a call to be asked by; it keeps what it found all the same, for the wait until it runs.

**Then as each stretch of a run begins** (`RunContext.led`, `refused`): a run may wait in the queue, for an answer or over a restart, and its
host may be changed meanwhile. A stretch reaches its model through `chat_run.check_target`, `comparison.check_targets`,
`model_conversation.validate_participants`, `decision_run`, `image_run` or a tool's own check, and each of these looks with the very row
its connection is made from: what the rule would ask about, of what the run kept, is not sent, and the run, or the call, fails in words. The next
message of the session asks. The further requests of that stretch use the connection already made, to the address it was made for; a host
changed while an agent works is noticed as its next stretch begins, or, for a model a tool, a sub-agent or a summary reaches, as that
is reached. **A run from before WP-445** has nothing kept and is judged by its session's `projectModels`, or not at all; so is, in any
run, a model it was not sent for, such as one a role was bound to since. A model an agent names itself in a call is not judged.

**What a run comes to know later** is looked at then and kept from then on (`RunContext.keeps`): the models of a saved recipe that is run as a sub-agent, one
a step of a recipe names by what a step before it made, and one the person chose on a run's question for a role's model. Each is as its host is
then, but where the run was already sent for a model of the same host: that host's facts are what they were.

**An answer to a run that waits** (`Asking.waiting`, `Engine._answer`: an approval or a refusal of a tool, a question answered, a plan's, the
result of a call the person makes by hand, a pause gone on with) is looked at before it is taken, and so before the tool runs: the run goes on with what
its models are told of it. It goes by what that run kept, the one rule of a stretch (`refused`), and is refused as a send is; the run goes on waiting. A window
asks and sends the answer again with `modelsAgreed`: the run keeps from then on the host as it was agreed to (`agreed_since`), and so does the project's default. An
answer in a terminal is refused in words, and a window's is waited for. **An answer after which no model is asked** (`goes_on`) is taken with no question: a round
given up, a plan stopped, a run finished at its limit. **Two more are not refused**, since nobody could then say yes: a question that is closed
because nobody answered it, and the answer of an outside client's own user, whose question no window may answer. The stretch looks, as after a wait in the queue.

**What is of the project's default** (`uses`): the session's own model, for a turn, a decision, an image and an agent's run, and a
compact made for a turn; and the model each role is bound to, by the session as the default bound it, or, where the default's was
gone, by Preferences. Of any other run (a recipe's, a command's one call, a compact asked by hand) the own model is of it only where it
is the very model of the entry. **A recipe's run takes no project's default**, a command's neither (`tureen recipe run --project`): it
sends no part. An outside client's session cannot have it.

**A command's one call of `decide` or `generate_image`** (`CALLS`: `tureen decide --project`, `tureen image --project`, WP-442) names the
model it asks in its arguments, by its host's id where that is the project's default's, and in a session that carries the part that model is the
session's own: judged at the send, and again as the tool reaches its host (`refused`), there by the host it did reach, however the call named
it.

**What this is not:** Paid hosts (`approval.paid`) is asked of tools' calls, not of a chat's, a decision's or an image's own model, so for
those this question is the only one. And who is a window is what a connection says of itself: a program of the same user that speaks
to the socket could say it is one, and answer for the person."""
from gettext import gettext as _
from typing import Any, Callable, Iterable, List, NamedTuple, Optional

from ..agent.laying import ORCHESTRATOR
from ..project_giving import line
from ..project_models import FACTS, PART, SENT, asks, body, near, sent_for
from . import records as rec
from .errors import ProjectModelsError

# The runs whose own model stands where the project's default put one.
LED = ('chat', 'agent', 'decision', 'image')
# The calls a command's `tool` run makes whose named model stands there too.
CALLS = ('decide', 'generate_image')
# The tools that ask a model by its role, or one the call names: what makes a chat's turn, or a call by itself, use roles.
ASKING = ('generate_text', *CALLS)
# The kinds whose run has several models of its own.
SEVERAL = ('comparison', 'conversation')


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
    """One use of a model in a run about to start: its `role`, None for the run's own; `now`, `{hostId, model}` with its host's
    facts as they were found; the `entry` of the project's default it is judged by, None where it is not one's use; whether it is the
    person's own choice (`chosen`), judged by that alone; and what is `asked`, None for nothing."""
    role: Optional[str]
    now: dict
    entry: Optional[dict]
    chosen: bool
    asked: Optional[dict]


def same(one: Any, other: Any) -> bool:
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


def uses(settings: dict, record: dict, preference: Callable[[str], Optional[dict]]) -> list:
    """(the role, None for the session's own model; the model that is used for it now; the entry) of each use of the project's default
    in a run of `record`. `preference(role)` is the role's binding in Preferences."""
    part, own = settings.get(PART) or {}, settings.get('roles') or {}

    def bound(role: str) -> Optional[dict]:
        return own.get(role) or preference(role)
    found = []
    entry, model, named = part.get('target'), _own_model(record, bound), record.get('target')
    if entry is not None and named and same(named, entry) and (model is None or not same(model, entry)):
        found.append((None, named, entry))
    if model is not None and entry is not None:
        found.append((None, model, entry))
    for role, entry in (part.get('roles') or {}).items():
        if own.get(role) and not same(own[role], entry):
            continue  # the person bound it to another
        model = bound(role)
        if model is not None:
            found.append((role, model, entry))
    return found


def has_steps(record: dict) -> bool:
    """Whether the run is of a recipe with fixed steps, which has no model of its own."""
    return record['kind'] == 'recipe' and 'steps' in (record.get('document') or {})


def named_model(tool: Any, arguments: Any, host_id: Callable[[Any], Optional[str]]) -> Optional[dict]:
    """The model a call of `tool` names outright to be asked (`ASKING`), `{hostId, model}`; None for none, one whose host `host_id(name)` does
    not know, and one named by a result that is not there yet (`{{text#1}}`)."""
    from ..tools.handles import IN_TEXT
    named = (arguments or {}).get('model') if tool in ASKING else None
    if not isinstance(named, dict) or not isinstance(named.get('name'), str) or not named['name'] or IN_TEXT.search(named['name']):
        return None
    host = host_id(named.get('host'))
    return {'hostId': host, 'model': named['name']} if host else None


def step_models(record: dict, host_id: Callable[[Any], Optional[str]]) -> List[dict]:
    """The models the steps of the recipe's run of `record` name outright, its variables filled in."""
    from ..agent import recipe
    found = []
    for step in record['document']['steps']:
        try:
            filled = recipe.fill({'model': (step.get('args') or {}).get('model')}, record.get('values') or {})
        except recipe.RecipeError:  # the step fails in words
            continue
        found.append(named_model(step['tool'], filled, host_id))
    return [each for each in found if each is not None]


def own_models(record: dict, host_id: Callable[[Any], Optional[str]]) -> List[dict]:
    """The models a run of `record` is itself sent for, whatever a role is bound to: `{hostId, model}` each. `host_id(name)` is the id of
    the host a call names, None for none."""
    if record['kind'] == 'tool':
        named = named_model(record.get('name'), record.get('arguments'), host_id)
        return [named] if named is not None else []
    return [each for each in (record.get('target'), (record.get('turn') or {}).get('target'), *(record.get('targets') or ()),
                              *(participant['target'] for participant in record.get('participants') or ())) if each]


def uses_roles(record: dict) -> bool:
    """Whether a run of `record` may ask the model a role is bound to."""
    return record['kind'] in ('agent', 'recipe') or record['kind'] == 'tool' and record.get('name') in ASKING or any(
        name in ASKING for name in record.get('toolNames') or ())


class Asking:
    """The looks of one engine: its hosts, whether one is paid, and what Preferences bind; `roles(settings, record, profile)`, the models the roles
    are bound to for a run of `record` in a session of `settings`, by name; and `host_id(name)`, the id of the host a call names."""

    def __init__(self, host: Callable[[str], Optional[dict]], paid: Callable[[str], bool],
                 binding: Callable[[str], Optional[dict]], roles: Callable[[dict, dict, str], dict] = lambda _settings, _record, _profile: {},
                 host_id: Callable[[Any], Optional[str]] = lambda _name: None):
        self.host, self.paid, self.binding, self.roles, self.host_id = host, paid, binding, roles, host_id

    def facts(self, row: dict) -> dict:
        try:
            paid = self.paid(row['id'])
        except KeyError:  # removed while it was read
            paid = True
        return facts(row, paid)

    def type_name(self, provider: Any) -> str:
        return type_name(provider)

    def looks(self, settings: Optional[dict], record: dict, chosen: Iterable[dict] = (),
              before: Optional[Callable[[str, str], Optional[dict]]] = None, named: bool = False,
              profile: str = 'tab', leads: Iterable[tuple] = (), waits: bool = False) -> List[Look]:
        """The look at each model a run of `record` in a session of `settings` is sent for, before it starts (see the module). `chosen`, the
        models the message says the person chose; `named`, that they named the run's own in a command, which is their choice of it as
        its host is now; `before(host id, model)`, what an earlier run of the session kept of one, None for nothing; `profile`, the
        run's; `leads`, each other model the run is led to (`Engine._leads`), `{hostId, model}`, with what leads it there (`project_models.COMPACT`, `RECIPE`),
        None where it is the session's own model all the same. What is `asked` is `{role, hostId, model, hostName, hostType, typeName, address,
        near, paid, was}`: `was` what it is judged by, with its host's name where that is there, and beside them `chosen` true where that is
        the person's own choice, `sent` true where it is an earlier run's, or the run's own (`waits`), `among` true for one of several models of a run, `leads` what leads the run to it. A host that is
        gone is not looked at: no request can go to it. `waits`: the run of `record` waits for an answer (`waiting`), and what it kept of a model decides alone."""
        settings = settings or {}
        found: dict = {}  # (role, host id, model) -> the entry of the default, None where it is no use of it
        for role, model, entry in uses(settings, record, self.binding) if settings.get(PART) else ():
            found[(role, model['hostId'], model['model'])] = entry
        own = own_models(record, self.host_id)
        for model in own:
            found.setdefault((None, model['hostId'], model['model']), None)
        for role, model in self.roles(settings, record, profile).items() if uses_roles(record) else ():
            found.setdefault((role, model['hostId'], model['model']), None)
        led_by = {}
        target = None if any(role is None and entry is not None for (role, *_model), entry in found.items()) else (settings.get(PART) or {}).get('target')
        for lead, model in leads:
            key = (None, model['hostId'], model['model'])
            found.setdefault(key, target if target is not None and same(target, model) else None)
            led_by[key] = lead
        several = record['kind'] in SEVERAL
        others = set()  # what the run came to know later, or by a name of a call's: neither its own model, a role's nor what a setting leads to
        for item in record.get(SENT) or () if waits else ():
            if not any((host_id, name) == (item['hostId'], item['model']) for _role, host_id, name in found):
                found[(None, item['hostId'], item['model'])] = None
                others.add((None, item['hostId'], item['model']))
        choices = {(each.get('role'), each['hostId'], each['model']): {name: value for name, value in each.items() if name != 'role'} for each in chosen}
        facts_of: dict = {}  # a host's row and facts, read once: one look
        looks = []
        for (role, host_id, name), entry in found.items():
            if host_id not in facts_of:
                row = self.host(host_id)
                facts_of[host_id] = None if row is None else (row, self.facts(row))
            if facts_of[host_id] is None:
                continue
            row, known = facts_of[host_id]
            now = {'hostId': host_id, 'model': name, **known}
            choice = choices.get((role, host_id, name))
            if role is None and named and any(same(each, now) for each in own):
                choice = now
            by: list = []  # (what it is judged by, what is said of that)
            if choice is not None:
                by = [(choice, {'chosen': True})]
            else:
                kept = before(host_id, name) if before is not None else None
                by = [(each, said) for each, said in ((None if waits and kept is not None else entry, {}), (kept, {'sent': True})) if each is not None]
            asked = next(((each, said) for each, said in by if asks(each, now)), None)
            looks.append(Look(role, now, entry, choice is not None, None if asked is None else {
                'role': role, **now, 'hostName': row['name'], 'typeName': self.type_name(now['hostType']), **asked[1],
                **({'among': True} if several or (role, host_id, name) in others else {}),
                **({'leads': led_by[(role, host_id, name)]} if led_by.get((role, host_id, name)) else {}), 'was': self._was(asked[0])}))
        return looks

    def waiting(self, settings: Optional[dict], record: dict, profile: str, leads: Iterable[tuple]) -> List[Look]:
        """What is asked before an answer is taken of the run of `record`, which waits in a session of `settings`: a look at each model it is sent for
        whose host is not what the run kept (see the module), or, of one it kept nothing of, what its project's default meant."""
        return [look for look in self.looks(settings, record, (), lambda host_id, model: sent_for(record, host_id, model),
                                            profile=profile, leads=leads, waits=True) if look.asked is not None]

    def _was(self, entry: dict) -> dict:
        was = self.host(entry['hostId'])
        return {**{name: value for name, value in entry.items() if name != 'yes'},
                **({'typeName': self.type_name(entry['hostType'])} if 'hostType' in entry else {}),
                **({'hostName': was['name']} if was is not None else {})}

    def refused(self, session: Optional[dict], record: dict, row: dict, model: Any) -> Optional[str]:
        """Why `model` on the host of `row`, the row a connection is made from, may not be asked by a run of `record` in `session` as
        that is now; None where it may (see the module). What the run kept of it decides alone, where it kept anything."""
        now = {'hostId': row['id'], 'model': model, **self.facts(row)}
        kept = sent_for(record, row['id'], model)
        call = record['kind'] == 'tool'
        if kept is None and (call or has_steps(record)):
            # Its one model, or a recipe's step's, which it may have named by another name of its host's.
            kept = next((item for item in record.get(SENT) or () if item['hostId'] == row['id']), None)
        if kept is not None and not asks(kept, now):
            return None
        settings, one = (session or {}).get('settings') or {}, _one_call(record)
        if one:  # what it reached, whichever way the call named it
            record = {**record, 'arguments': {'model': {'host': row['id'], 'name': model}}}
        led = bool(settings.get(PART)) and any(same(used, now) and asks(entry, now) for _role, used, entry in uses(settings, record, self.binding))
        # A command's one call sent again is judged by its project's default first, and refused by that: these words say how to go on.
        if kept is not None and not (one and led):
            # No message can be sent in the session of a call by itself.
            words = _('{model} on {host} is not what it was when this was sent. Nothing was sent to it. Send it again to use it as it '
                      'is now.') if call else _(
                '{model} on {host} is not what it was when this message was sent. Nothing was sent to it. Send a message in this session to '
                'be asked.')
        elif led:
            words = _('{model} on {host} is not what the project’s default was saved with, and you have not said yes to it. Nothing '
                      'was sent to it. Name a model with --model, or change the project’s defaults in Tureen’s window.') if one else _(
                '{model} on {host} is not what the project’s default was saved with, and you have not said yes to it. Nothing '
                'was sent to it. Send a message in this session to be asked.')
        else:
            return None
        return words.format(model=line(model), host=line(row['name']))


def goes_on(record: dict, asked: List[dict], entries: List[dict], results: List[dict]) -> bool:
    """Whether the run of `record`, which waits with the questions `asked`, may ask a model after its answer: resume `entries`, or `results` of calls made
    by hand. It may not after:

    - the question of a run whose task changed before it began, stopped or left;
    - a chat's round of calls by hand that is given up (Cancel); a failed search with the draft kept (Keep Draft, and Adjust); a plan that is stopped;
    - a limit not raised (Finish Here), and a question about a call of the run's own agent, or for a role's model it needs, that is closed with no
      answer, where no other answer of the round lets a call run: the run ends with what it has, its sub-agents stopped as they rest. One of a
      sub-agent's closed ends that one, and the run's own agent goes on; one about the host's search left unanswered goes on without it;
    - a refused call of a run that is that one call, or of a recipe's step: it ends so.

    What cannot be told goes on, and is asked about."""
    from ..agent import owner, plan_first
    from ..chat_run import CANCELLED_RESULT, RETRY, WITHOUT, asked_after_search
    from ..tools import executor, host_search, policy
    from . import events as ev
    if results:
        return not (record['kind'] == 'chat' and any(each.get('error') == CANCELLED_RESULT for each in results))
    given = {entry.get('interruptId'): entry for entry in entries}

    def payload(item: dict) -> dict:
        entry = given.get(item.get('id')) or {}
        found = entry.get('payload') if entry.get('status') == ev.RESOLVED else None
        return found if isinstance(found, dict) else {}
    if record['kind'] == 'chat' and asked_after_search(asked):
        return any(payload(item).get('optionId') in (RETRY, WITHOUT) for item in asked)
    if asked and all(ev.asks_to_begin(item) for item in asked):
        from .plan_work import GO_ON
        return any(payload(item).get('optionId') == GO_ON for item in asked)
    if any(plan_first.asked(item) is not None for item in asked):
        return any(payload(item).get('optionId') in (plan_first.APPROVE, plan_first.REVISE) for item in asked)
    if not asked:
        return True
    alone, ends = record['kind'] == 'tool' or has_steps(record), False
    for item in asked:
        ours, option = (item.get('metadata') or {}).get(ev.TUREEN) or {}, payload(item).get('optionId')
        offered = option in [each.get('optionId') for each in ours.get('options') or () if isinstance(each, dict)]
        if ours.get('asker') != executor.ASKER:
            return True
        if item.get('reason') == ev.LIMIT:
            if offered and option == executor.LIMIT_RAISE:
                return True
            ends = True
        elif item.get('reason') == ev.APPROVAL and isinstance(ours.get('tool'), str):
            if offered and option in policy.ALLOWING or not offered and ours['tool'] == host_search.NAME:
                return True
            ends = ends or alone or not offered and owner.KEY not in item
        elif ours.get('question') == executor.ROLE_QUESTION and not payload(item):
            ends = ends or owner.KEY not in item
        else:
            return True
    return not ends


def kept(looks: List[Look]) -> List[dict]:
    """What a run whose `looks` were all found good or agreed to (`check`) keeps of what it is sent for (`SENT`): the facts those looks
    found, once for each model."""
    return list({(look.now['hostId'], look.now['model']): look.now for look in looks}.values())


def agreed_since(record: dict, looks: List[Look]) -> List[dict]:
    """What the run of `record` keeps of what it is sent for once the person said yes to `looks` as they answered it: those hosts as these
    looks found them, the others as they were."""
    now = {(item['hostId'], item['model']): item for item in kept(looks)}
    held = {(item['hostId'], item['model']): item for item in record.get(SENT) or ()}
    return list({**held, **now}.values())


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
            entries[look.role] = {**look.now, 'yes': True} if look.asked is not None else None
        elif look.entry is None or kept.get(look.role) != look.entry:
            continue
        elif look.asked is not None:
            entries[look.role] = {**look.now, 'yes': True}
        elif not same(look.now, look.entry):
            entries[look.role] = look.now
    roles = {role: entry for role, entry in entries.items() if role is not None and entry is not None
             and not (own.get(role) and not same(own[role], entry))}
    if entries[None] is None and not roles:
        return None
    return {'project': part['project'], **({'target': entries[None]} if entries[None] is not None else {}),
            **({'roles': roles} if roles else {})}


def told(models: List[dict], waits: bool = False) -> str:
    """What is asked, for a client that cannot ask it; `waits`, of a run that goes on waiting for its answer."""
    return body(models, line) + '\n\n' + (
        _('The run still waits. Answer it in Tureen’s window to be asked.') if waits else
        _('Send a message in this session from Tureen’s window to be asked.'))


def check(looks: List[Look], agreed: Any, project: Optional[str], waits: bool = False) -> None:
    """ProjectModelsError, of all that is asked, where some of it was not agreed to as it was found; `project`, the one whose default the
    session was begun with, None for none; `waits`, for an answer (`told`)."""
    models = [look.asked for look in looks if look.asked is not None]
    said = [(item['role'], item['hostId'], item['model'], *(item[name] for name in FACTS)) for item in agreed]
    if any((item['role'], item['hostId'], item['model'], *(item[name] for name in FACTS)) not in said for item in models):
        raise ProjectModelsError(told(models, waits), {'project': project, 'models': models})


__all__ = ['Asking', 'LED', 'Look', 'agreed_since', 'check', 'facts', 'goes_on', 'kept', 'settled', 'told', 'uses']
