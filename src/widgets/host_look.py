"""What a tab asks of a host that is not what the person knew it as: nothing, before they agree (step 23, WP-445b, `HostLook`).

A tab's picker reads its host's models as the tab opens, as its session, its draft or its project's defaults are read, and as the hosts change
(`ChatInput.fetch_models`, `RolePicker._fill_models`). A host that is near and costs nothing is asked at once, and so is one there is nothing to compare with. Of any
other the picker looks here first (`__call__`), once the tab has opened. The rule is the one a message is judged by (`project_models.asks`), of the same: what the person
chose, by the tab's draft; before the session is made, what the project's default kept; and after, what the engine says it would ask
about that model in its place, the tab's own, a role's or the one Model for Compact names (`sessions/get`'s `asksOf`), which asks no host. A host that would be asked about is left alone (`held`): the picker has the model as it was
kept and says why there are no others, and the question comes at Send or Run, by the engine.

**It is let go** (`again`) once the person said yes and the message, or the answer, was taken. **What they ask for themselves is not held back**: a host they choose
in the picker is judged by what it is as they choose it, and the list of models opened by a press or a key is read (`ChatInput.read_held`).

**A comparison and a model conversation check their models with their hosts as they are sent** (`comparison.check_targets`,
`model_conversation.validate_participants`), before the engine has looked: `asked_first` says where they are not to, for the engine refuses then
in any case, and the run makes the same checks once it may."""
from gettext import gettext as _
from typing import Any, Callable, Iterable, List, Optional

from gi.repository import GLib

from .. import project_models
from ..agent.laying import ORCHESTRATOR
from ..drafts import OWN, ROLES, picked_reads

# How often it is looked whether a tab that is opening has opened.
OPENING_MS = 50


def held_words() -> str:
    """Why a list has only the model that was kept."""
    return _('The host of this model is not what it was. Nothing is asked of it until you send and say yes, or open the list of models.')


def unsure_words() -> str:
    """As `held_words`, where that could not be found out."""
    return _('Tureen could not find out whether the host of this model is what it was. Nothing is asked of it until you send, or open the list of models.')


def chosen_words() -> str:
    """As `held_words`, of a host chosen in a picker whose model is used for nothing yet."""
    return _('This host is not what it was when you chose it. Nothing is asked of it until you open the list of models.')


def chosen_look(_picker: Any, host: dict, model: Callable[[], Optional[str]], _current: Callable[[], bool], then: Callable[[str], None],
                place: Optional[dict] = None, picked: Callable[[], Optional[tuple]] = lambda: None) -> None:
    """The look of a picker for a model that is the session's only once the person said so (a model to allow, the answer to a run's question for a
    role): by what the host was as they chose it, and nothing else."""
    choice, facts = _choice(picked(), host['id'], model()), project_models.seen(host)
    then(chosen_words() if choice is not None and facts is not None and project_models.asks(choice, {'hostId': host['id'], 'model': model(), **facts}) else '')


def _choice(own: Optional[tuple], host_id: str, model: Optional[str]) -> Optional[dict]:
    """What the person chose (`own`), where that was this host with this model, or with whichever it gives first."""
    if own is None or own[0] != host_id or own[1] not in (None, model):
        return None
    return {'hostId': host_id, 'model': model, **own[2]}


def _plain(facts: dict) -> bool:
    """Whether a host is never asked about (`project_models.asks`)."""
    return facts['near'] and not facts['paid']


def asked_first(engine: Any, session: Optional[str], models: Iterable[tuple], chosen: Optional[List[dict]]) -> bool:
    """Whether the engine would refuse a message to these models, (host id, model) each, until the person says yes to one: `chosen`, those of
    them they chose, as the message says them. Its calls block, and no host is asked anything."""
    hosts = {host['id']: host for host in engine.list_hosts()['hosts']}
    for host_id, model in models:
        host = hosts.get(host_id)
        facts = project_models.seen({**host, 'hostname': host['url']}) if host is not None else None
        if facts is None or _plain(facts):
            continue
        choice = next((each for each in chosen or () if (each['hostId'], each['model']) == (host_id, model)), None)
        if choice is not None:
            if project_models.asks(choice, {'hostId': host_id, 'model': model, **facts}):
                return True
        elif session is not None and (engine.get_session({'contextId': session, 'asksOf': {'hostId': host_id, 'model': model}}) or {}).get('asks'):
            return True
    return False


class HostLook:
    """See the module. Made by a tab for its pickers, before any of them; `pickers` are those that looked, each with `held` and `look_again`."""

    def __init__(self, tab: Any) -> None:
        self.tab = tab
        self.pickers: list = []

    def _gone(self) -> bool:
        return self.tab._disposed

    def _opening(self) -> bool:
        """Whether what the tab's models are judged by is still being read."""
        project = getattr(self.tab, 'project', None)
        return project is None or self.tab.closing or self.tab.loading or project.giving.taking

    def __call__(self, picker: Any, host: dict, model: Callable[[], Optional[str]], current: Callable[[], bool], then: Callable[[str], None],
                 place: Optional[dict] = None, picked: Callable[[], Optional[tuple]] = lambda: None) -> None:
        """`then(words)`: why `host` is to be asked nothing yet, '' where it may be, by `picker`, which is to have its `model()`; not called once that is no
        longer wanted (`current`). At once where it is a host that is never asked about. `place`, what the model is for, as `sessions/get`'s `asksOf` says it:
        `{'role': name}`, `{'leads': 'compact'}`, None for the tab's own. `picked()`, what the person chose in a picker that keeps its own choice."""
        facts = project_models.seen(host)
        if facts is None or _plain(facts) or host.get('provider') == 'chatgpt':
            then('')
            return
        if picker not in self.pickers:
            self.pickers.append(picker)

        def answer(words: str) -> None:
            if not self._gone() and current():
                then(words)

        def look() -> bool:
            if self._gone() or not current():
                return False
            if self._opening():
                return True
            self._judge(host['id'], model(), facts, place or {}, picked(), answer)
            return False

        def first() -> bool:
            if look():
                GLib.timeout_add(OPENING_MS, look)
            return False
        GLib.idle_add(first)  # the tab may be in the midst of being made, or be put in a project next

    def _judge(self, host_id: str, model: Optional[str], facts: dict, place: dict, picked: Optional[tuple], then: Callable[[str], None]) -> None:
        draft, session, role = self.tab.draft, self.tab.strategy.chat_id, place.get('role')
        now = {'hostId': host_id, 'model': model, **facts}

        def said(held: bool) -> None:
            then(held_words() if held else '')
        chosen = draft.roles.get(role) or picked if role is not None else picked if place else picked or draft.own
        choice = _choice(chosen, host_id, model)
        if choice is not None:
            said(project_models.asks(choice, now))
        elif session is None:
            led = draft.led or {}
            roles, target = led.get('roles') or {}, led.get('target')
            if role is not None:
                entries = [roles.get(role)]
            elif place:  # the project's default is what it is judged by where that is the tab's own model too
                entries = [target if target and target['model'] == model and self._own() in (None, (host_id, model)) else None]
            else:
                # Another model of this host in a comparison or a conversation may be one the person is asked about, and then the host is.
                others = [each.picked for each in getattr(self.tab, 'targets', ()) if each.picked is not None and each.picked[0] == host_id]
                if any(project_models.asks({'hostId': host_id, 'model': each[1], **each[2]}, now) for each in others):
                    said(True)
                    return
                own = roles.get(ORCHESTRATOR) if self.tab.mode == 'agent' else None  # the agent's own model, where it names none
                entries = [target, own if own and own['model'] == model else None]
            # With no model kept there is none to have without the host's list.
            said(bool(model) and any(entry is not None and project_models.asks(entry, now) for entry in entries))
        elif not model:
            if place:
                said(False)  # nobody but the person puts a host there with no model, and they chose none
            else:
                self._work(lambda: any(project_models.asks(entry, now) for entry in self._kept(host_id)), then)
        else:
            self._ask_engine(session, now, place, then)

    def _own(self) -> Optional[tuple]:
        """(host id, model) of the tab's own model; None while it has none."""
        value = self.tab.picker.value() if hasattr(self.tab, 'picker') else {}
        return (value['host_id'], value['model']) if value.get('host_id') and value.get('model') else None

    def _kept(self, host_id: str) -> List[dict]:
        """What the newest of the session's runs, of those the tab has read, that was sent for a model of this host kept of it. On a worker."""
        shown = getattr(self.tab, 'session', None) or getattr(getattr(self.tab, 'timeline', None), 'session', None)
        for reader in reversed(shown.ordered() if shown is not None else []):
            run = self.tab.engine.get_run({'taskId': reader.task_id}) or {}  # no event of the run has it
            kept = [each for each in (run.get('request') or {}).get(project_models.SENT) or () if each['hostId'] == host_id]
            if kept:
                return kept
        return []

    def _ask_engine(self, session: str, now: dict, place: dict, then: Callable[[str], None]) -> None:
        engine, model, role = self.tab.engine, {name: now[name] for name in ('hostId', 'model')}, place.get('role')

        def work() -> bool:
            if role is not None or not place:
                # The session's draft may not be in the tab yet: a choice kept with it goes before what the runs kept.
                settings = (engine.get_draft({'id': session}) or {}).get('settings') or {}
                kept = (settings.get(ROLES) or {}).get(role) if role is not None else settings.get(OWN)
                choice = _choice(picked_reads(kept), now['hostId'], now['model'])
                if choice is not None:
                    return project_models.asks(choice, now)
            return bool((engine.get_session({'contextId': session, 'asksOf': {**model, **place}}) or {}).get('asks'))
        self._work(work, then)

    def _work(self, work: Callable[[], bool], then: Callable[[str], None]) -> None:
        def done(held: Any, error: Any) -> None:
            # Where the engine cannot say, no host is asked.
            then(unsure_words() if error is not None else held_words() if held else '')
        try:
            self.tab.context.directory.call(work, done)
        except RuntimeError:
            pass  # the workers were shut down as the application quit

    def again(self) -> None:
        """The person said yes, or sent what they chose: each picker that was held looks again."""
        if not self._gone():
            for picker in self.pickers:
                if picker.held:
                    picker.look_again()


__all__ = ['HostLook', 'asked_first', 'chosen_look', 'held_words', 'unsure_words']
