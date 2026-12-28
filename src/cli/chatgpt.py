"""Interactive ChatGPT commands. The command never reads the registration or its credentials."""
import queue
import threading
import time
from gettext import gettext as _

from ..engine import events as ev
from ..engine import names
from ..engine.errors import EngineError
from . import statuses
from .service import Failed


def remedy():
    return _('Check your ChatGPT sign-in and permission to use the plan.') + ' — ' + _('Manage Hosts')


def discover(service, host, action):
    """Only a specifically named host. The daemon checks its generation and the command's allowed models."""
    engine = service.engine()
    if 'sessionGeneration' not in host:
        service.output.say(remedy())
        raise Failed(statuses.REFUSED)
    try:
        item = engine.prepare_plan(dict(action=action, hostId=host['id'], generation=host['sessionGeneration']))
        return engine.answer_plan(dict(operationId=item['operationId'], decision='allow'))
    except EngineError as error:
        if isinstance(error.data, dict) and error.data.get('recovery') == 'usage':
            service.output.say(error.message)
            raise Failed(statuses.LIMIT) from error
        raise service.failure(error) from error


def public(event, replies):
    """For plan runs output only the main answer and stretch boundaries. Raw events include private inputs."""
    kind = event['type']
    if kind == ev.RUN_STARTED:
        return ev.run_started(event['threadId'], event['runId'],
                              dict(threadId=event['threadId'], runId=event['runId'], messages=[]))
    if kind == ev.RUN_FINISHED:
        outcome = event['outcome']
        if outcome['type'] == 'interrupt':
            outcome = ev.interrupted([ev.interrupt(item['id'], item['reason']) for item in outcome['interrupts']])
        return ev.run_finished(event['threadId'], event['runId'], outcome, usage=event.get('usage'))
    if kind == ev.RUN_ERROR:
        return ev.run_error(event['message'], event.get('code') or names.ERROR)
    if kind in (ev.TEXT_MESSAGE_START, ev.TEXT_MESSAGE_CONTENT, ev.TEXT_MESSAGE_END) and event.get('messageId') in replies:
        return {key: value for key, value in event.items() if key != 'metadata'}
    return None


class Questions:
    """Queue notices before SendMessage. Only the runner's main thread talks to the terminal."""

    def __init__(self, runner, record):
        self.runner, self.record = runner, record
        self.pending: queue.SimpleQueue = queue.SimpleQueue()
        self.subscription = None

    def listen(self, engine):
        if self.record.get('canAnswer') and not self.record.get('askWindow'):
            self.subscription = engine.listen_changes(self.receive)
        if self.runner.options.json or self.runner.options.trace or self.runner.options.ask_window:
            hosts = [host['id'] for host in engine.list_hosts()['hosts'] if host['provider'] == 'chatgpt']
            target = self.record.get('target') or {}
            # Roles, recipes and tool follow-ups can add a registration after the first event.
            tools = self.record.get('toolNames') or self.record.get('tools') or []
            mixed = bool({'generate_text', 'spawn_agent'} & set(tools))
            if hosts and self.record['kind'] == 'agent':
                roles = engine.list_roles({'profile': 'cli'})['roles']
                mixed |= any((row.get('applies') or {}).get('hostId') in hosts for row in roles)
                mixed |= 'tools' not in self.record
            self.runner.printer.private = bool(hosts and (not target or target['hostId'] in hosts or mixed))

    def receive(self, event):
        if event['method'] == names.PLAN_ASK and event['params'].get('command'):
            self.pending.put(event['params'])
            self.runner._poke()

    def ask(self):
        from .runner import Asked
        try:
            item = self.pending.get_nowait()
        except queue.Empty:
            return
        runner = self.runner
        if item['taskId'] != runner.task_id:
            return
        runner.printer.private = True
        over = threading.Event()
        until = time.monotonic() + 120

        def poll(seconds):
            if time.monotonic() >= until:
                over.set()
            return runner._poll(over, seconds) or runner._stopping is not None

        asked = Asked(runner.task_id, [], 0, over, {}, runner._wake[0], poll)
        runner.printer.end_line()
        allow = runner.approver.plan(asked, item)
        if poll(0):
            return
        given = dict(operationId=item['operationId'], decision='allow' if allow else 'decline')
        try:
            runner._io(lambda: runner.engine.answer_plan(given))
        except EngineError:
            # A stop, disconnect or expired question also ends the worker, which reports the outcome.
            pass
