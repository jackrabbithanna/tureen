"""One-shot consent for a ChatGPT operation, held only in the daemon (WP-389). Where the person switched asking off for a
registration in Manage Hosts (WP-409), the daemon makes the permission of a window's run itself, with the same checks.

The socket authenticates a local user. It cannot distinguish another unmarked program
of that user completing the whole exchange from the window. A claimed kind alone,
a saved setting and answers to the ordinary tool questions give no permission.
"""
import threading
import time
import uuid
from dataclasses import replace
from gettext import gettext as _
from typing import Any

from gi.repository import Gio

from .. import chatgpt_lines, chatgpt_reasons as reasons, quick_model
from ..chatgpt_oauth import Failed
from ..providers import ProviderError
from ..providers.chatgpt import USAGE
from . import names, own
from .errors import ClientNotPermittedError

SECONDS = 120
MOST = 32


def refused():
    return ClientNotPermittedError(_('Check your ChatGPT sign-in and permission to use the plan.') + ' — ' +
                                   _('Manage Hosts'), {'recovery': 'session'})


def window(holder):
    return holder is not None and holder.kind == 'window' and not holder.gone and holder.notify is not None


def command(holder):
    return holder is not None and holder.kind == 'command' and not holder.gone and holder.notify is not None


def permitted(record, holder, profile):
    if record.get('quick'):
        return (window(holder) and profile == 'tab' and record['kind'] == 'chat' and not record.get('noPlan')
                and record.get('quickProvider') == 'chatgpt' and 'quickGeneration' in record)
    interactive = (profile == 'cli' and command(holder) and record['kind'] != 'compact'
                   and (record.get('canAnswer') or record.get('askWindow')))
    return ((interactive or window(holder) and profile in ('tab', 'agent')) and not record.get('noPlan')
            and (record['kind'] in ('chat', 'agent', 'compact') or
                 record['kind'] == 'recipe' and 'prompt' in record.get('document', {})))


def ending(run, otherwise=reasons.RUN_ENDED):
    """Why a connection of `run` closes now, for the log alone (`chatgpt_lines`): what stops the run, else `otherwise`."""
    access = run.plan_access
    if run.engine.stopped:
        return reasons.ENDING
    if run.engine.deleted(run.context_id):
        return reasons.SESSION_DELETED
    if not run.stop.is_set():
        return otherwise
    gone = access is not None and access.holder is not None and access.holder.gone and not access.goes_on
    return reasons.LEFT if gone else reasons.STOP


class Pending:
    """One discovery or one request from a worker. The holder owns its table of these."""

    def __init__(self, app, holder, row, generation, action, model=None, access=None, cancel=None, refresh=False):
        self.app, self.holder, self.row, self.generation = app, holder, row, generation
        self.responder = access.responder if access else holder
        self.action, self.model, self.access, self.cancel, self.refresh = action, model, access, cancel, refresh
        self.id = str(uuid.uuid4())
        self.until = time.monotonic() + SECONDS
        self.done = threading.Event()
        self.allowed = False
        self.after_close = False

    def present(self):
        return ((command(self.holder) or window(self.holder))
                and (self.allowed or self.responder is self.holder or window(self.responder)))

    def live(self):
        if self.access is not None and not self.access.active():
            return False
        if not self.after_close and not self.present() or self.cancel is not None and self.cancel.is_cancelled():
            return False
        try:
            return (self.app.storage.get_host(self.row['id']) == self.row and
                    self.app.chatgpt.connected(self.row['id'], self.generation))
        except Failed:
            return False

    def check(self):
        if not self.live():
            raise refused()
        try:
            if self.app.chatgpt.usage_paused(self.row['id'], self.generation):
                raise ClientNotPermittedError(
                    _('ChatGPT plan limit reached. Manage usage at {0} before retrying.').format(USAGE),
                    {'recovery': 'usage', 'url': USAGE})
        except Failed:
            raise refused() from None

    def unchecked(self):
        if (self.access is not None and not self.access.active() or not self.present()
                or self.cancel is not None and self.cancel.is_cancelled()
                or self.until <= time.monotonic() or self.app.storage.get_host(self.row['id']) != self.row):
            return False
        state = self.app.chatgpt.snapshot(self.row['id'])
        return state.status == 'unchecked' and state.generation == self.generation

    def offer(self):
        if self.access is not None or command(self.holder):
            try:
                unchecked = self.unchecked()
            except Failed:
                raise refused() from None
            if unchecked:
                # A cold registration may be offered. Still require a verified grant on answer and send.
                return self._offer()
        self.check()
        return self._offer()

    def _offer(self):
        holder = self.responder
        if not self.present():
            raise refused()
        with holder.lock:
            now = time.monotonic()
            holder.pending = {key: item for key, item in holder.pending.items() if item.until > now}
            if holder.gone or len(holder.pending) >= MOST:
                raise refused()
            holder.pending[self.id] = self
        made = dict(operationId=self.id, hostId=self.row['id'], generation=self.generation, action=self.action)
        if self.model is not None:
            made['model'] = self.model
        return made

    def ask(self):
        holder = self.responder
        question = self.offer()
        try:
            notify = holder.notify
            if notify is None:
                raise refused()
            if command(self.holder):
                question.update(command=True, hostName=self.row['name'])
            if self.access.run.request.get('quick'):
                question['action'] = 'quick'
            notify(names.PLAN_ASK, dict(question, taskId=self.access.run.task_id))
            while time.monotonic() < self.until and self.access.active() and self.present():
                if self.done.wait(.1) or self.cancel is not None and self.cancel.is_cancelled():
                    break
            if not self.allowed or not self.live():
                raise refused()
        finally:
            with holder.lock:
                holder.pending.pop(self.id, None)

    def permit(self, after_close=False):
        """The permission itself, as an answer makes it or, for a registration that is not asked about, `Access`."""
        holder = self.responder
        with holder.lock:
            if not self.present() or self.until <= time.monotonic():
                raise refused()
            self.after_close = after_close
            self.allowed = True
            if self.access is None:
                self.cancel = Gio.Cancellable()
                holder.discovery.add(self.cancel)
            else:
                self.access.background = self.access.background and after_close
                self.access.used = True

    def allows(self, host, generation, model):
        return (self.allowed and host == self.row['id'] and generation == self.generation and
                (model is None or self.access is not None and model == self.model) and self.live())

    def connection(self, seat=None):
        connection = self.app.connection(self.row)
        if connection.kind != 'chatgpt':
            raise refused()
        return replace(connection, sessions=self.app.chatgpt, generation=self.generation, allows=self.allows, seat=seat)


class Access:
    """The holder, host snapshots and primary selection of one stretch. Other uses get
    a fresh question for that invocation alone. A resumed stretch starts over."""

    def __init__(self, run, holder):
        self.run, self.holder = run, holder
        self.responder = holder
        if command(holder) and run.request.get('askWindow'):
            self.responder = run.engine._plan_listener()
        self.app = run.engine.context
        self.selected: Pending | None = None
        self.used = False
        self.background = not run.request.get('quick')
        self.hosts: dict = {}
        # Each registration's two switches as this run began or was run on: a change reaches no run under way.
        self.choices: dict = {}
        if self.app is not None and getattr(self.app, 'chatgpt', None) is not None:
            for row in self.app.storage.get_all_hosts():
                if row.get('provider') == 'chatgpt':
                    try:
                        state = self.app.chatgpt.snapshot(row['id'])
                        generation, choice = state.generation, (state.ask, state.after_close)
                    except Failed:
                        generation, choice = None, (True, False)
                    self.hosts[row['id']] = row, generation
                    self.choices[row['id']] = choice

        self.bound = (run.request.get('target') or {}).get('hostId') in self.hosts

    @property
    def goes_on(self):
        """Whether the run may go on using the plan once its window or command has gone."""
        return self.used and self.background

    def eligible(self):
        record = self.run.request
        return self.responder is not None and permitted(record, self.holder, record.get('profile'))

    def may_ask(self, host_id):
        if self.selected is None or host_id != self.selected.row['id']:
            return self.eligible()
        try:
            self.selected.check()
            return True
        except ClientNotPermittedError:
            return False

    def active(self):
        run = self.run
        return (run.plan_access is self and run.stretch_open and not run.terminal
                and not run.stop.is_set() and not run.engine.stopped)

    def carry(self, previous):
        """Same window answering a normal tool round. Never revive a prior stretch's connections."""
        if previous is None or previous.holder is not self.holder:
            return
        self.responder = previous.responder
        self.choices.update((host, choice) for host, choice in previous.choices.items()
                            if self.hosts.get(host) == previous.hosts[host])
        if previous.selected is None:
            return
        prior = previous.selected
        if self.hosts.get(prior.row['id']) != (prior.row, prior.generation):
            return
        item = Pending(self.app, self.holder, prior.row, prior.generation, prior.action, prior.model, self)
        item.after_close, item.allowed = prior.after_close, True
        self.bound = True  # the first stretch may have resolved a role instead of naming a target
        self.selected, self.used, self.background = item, True, previous.background

    def begin(self):
        target = self.run.request.get('target')
        if self.selected is not None:
            self.selected.check()
        elif target and target['hostId'] in self.hosts:
            self._ask(self.hosts[target['hostId']][0], target['model'], self.run.kind_name, None)

    def _ask(self, row, model, action, cancel):
        if not self.eligible():
            raise refused()
        saved, generation = self.hosts.get(row['id'], (None, None))
        if self.run.request.get('quick') and (action != 'chat' or self.selected is not None
                or generation != self.run.request['quickGeneration'] or not quick_model.matches(self.run.engine, self.run.request)):
            raise refused()
        if saved != row or generation is None:
            raise refused()
        self.bound = True
        item = Pending(self.app, self.holder, row, generation, action, model, self, cancel)
        ask, after_close = self.choices[row['id']]
        if ask or not window(self.holder):
            item.ask()
        else:
            item.check()
            item.permit(after_close and not self.run.request.get('quick'))
            self._tell(item)
        if action == self.run.kind_name and self.selected is None:
            self.selected = item
        return item

    def _tell(self, item):
        notify = self.responder.notify
        if notify is not None:
            action = 'quick' if self.run.request.get('quick') else item.action
            notify(names.PLAN_USE, dict(taskId=self.run.task_id, hostId=item.row['id'], generation=item.generation,
                                        model=item.model, action=action))

    def _seat(self, row, generation, action, agent):
        """The place of the run's own WebSocket for these requests, kept by the daemon and found again by every stretch
        (`chatgpt_lines`); None where they go over HTTP: Quick Ask's, a summary's, a compact's and a tool's. `agent` is the
        sub-agent that asks, which has one of its own. A planner's requests are the first agent's own turns while the run
        plans, never beside another of them, so they go on the run's. A window's run leaves its own to that window's next
        run in the session."""
        lines = getattr(self.app, 'lines', None)
        if (lines is None or self.run.request.get('quick') or self.run.kind_name == 'compact'
                or action not in (None, 'subagent', 'planner')):
            return None
        key = chatgpt_lines.Key(row['id'], generation, self.run.context_id, self.run.task_id, agent)
        return chatgpt_lines.Seat(lines, key, row, self.active, lambda: ending(self.run, reasons.CANCELLED),
                                  self.holder if window(self.holder) else None)

    def agent_ended(self, agent):
        """The sub-agent `agent` has ended: its connection closes."""
        lines = getattr(self.app, 'lines', None)
        if lines is not None:
            lines.agent_ended(self.run.task_id, agent)

    def connection(self, row, model, action, cancel, agent=None):
        """Bind only the model actually resolved, including one reached through a tool."""
        try:
            item = self.selected
            if item is None or item.row['id'] != row['id']:
                item = self._ask(row, model, action or self.run.kind_name, cancel)
            elif item.row != row or not item.live():
                raise refused()
            elif item.model != model or cancel is not None:
                # The selected registration covers follow-ups on the same run. Each
                # connection itself may send only the resolved model.
                bound = Pending(self.app, self.holder, row, item.generation, action, model, self, cancel)
                bound.allowed, bound.after_close = True, item.after_close
                item = bound
            return item.connection(self._seat(row, item.generation, action, agent))
        except ClientNotPermittedError as exc:
            raise ProviderError(exc.message, diagnostics=exc.data) from None


class PlanCalls(own.Part):
    """Private questions use the connection's own notifier, outside listen_changes broadcasts."""

    _list_models: Any
    _get_model: Any
    _test_host: Any
    _ending_with: Any

    def ending_plans(self, params: Any = None, holder=None) -> dict:
        """`plans/ending`: the runs of this window that use a plan and end when it closes, for its question at Quit."""
        own.params('plans/ending', self._in(params or {}))
        if not window(holder):
            raise refused()
        with self._lock:
            return self._out({'taskIds': [run.task_id for run in self._ending_with(holder)]})

    def prepare_plan(self, params: Any, holder=None) -> dict:
        given = own.params('plans/prepare', self._in(params))
        if given['action'] == 'listen':
            if not window(holder):
                raise refused()
            holder.plan_listener = True
            return {}
        row = self.storage.get_host(given['hostId'])
        if not (window(holder) or command(holder)) or not row or row.get('provider') != 'chatgpt':
            raise refused()
        try:
            generation = self.context.chatgpt.generation(row['id'])
        except Failed:
            raise refused() from None
        if command(holder) and (given['action'] == 'get' or given.get('generation') != generation):
            raise refused()
        return self._out(Pending(self.context, holder, row, generation, given['action'], given.get('model'),
                                 refresh=given.get('refresh', False)).offer())

    def answer_plan(self, params: Any, holder=None) -> dict:
        given = own.params('plans/answer', self._in(params))
        if not (window(holder) or command(holder)):
            raise refused()
        with holder.lock:
            item = holder.pending.pop(given['operationId'], None)
        if item is None:
            raise refused()
        try:
            quick = item.access is not None and item.access.run.request.get('quick')
            if item.until <= time.monotonic() or 'afterClose' in given and (
                    item.access is None or quick or not window(item.holder)):
                raise refused()
            if given['decision'] == 'decline':
                return {}
            if quick and not quick_model.matches(self, item.access.run.request):
                raise ClientNotPermittedError(quick_model.changed())
            if item.access is not None or command(holder):
                try:
                    sessions, host = self.context.chatgpt, item.row['id']
                    if item.unchecked():
                        if sessions.state(host, item.unchecked).status == 'signedIn':
                            self.context.storage.hosts_changed(host)
                except Failed:
                    raise refused() from None
            item.check()
            item.permit(given.get('afterClose', False))
            if item.access is not None:
                return {}
            connection = item.connection()
            if item.action == 'test':
                return self._test_host({'id': item.row['id']}, connection, item.cancel)
            if item.action == 'get':
                return self._get_model({'model': item.model}, item.row, connection, item.cancel)
            found = self._list_models({'kind': 'chat', 'refresh': item.refresh}, connection, item.cancel)
            if holder.kind == 'command':
                item.check()
                allowed = {m['name'] for m in found['models']
                           if self.settings_store.is_allowed('cli', item.row['id'], m['name'])}
                found['models'] = [m for m in found['models'] if m['name'] in allowed]
                for key in ('details', 'capabilities'):
                    found[key] = {k: v for k, v in found[key].items() if k in allowed}
            return found
        finally:
            if item.access is None:
                item.allowed = False
                with holder.lock:
                    holder.discovery.discard(item.cancel)
            item.done.set()
