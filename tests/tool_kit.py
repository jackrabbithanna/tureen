"""Tools for tests only: one of each risk class, and the few a run of tools must be shown to survive.

Each tool keeps the arguments of its calls in `calls`. `kit_registry()` registers a fresh set under the source
'kit'. `Waiting` holds its call until the test releases it or the call is stopped; `Cancel` is a stop for a
test that has no run (a `Gio.Cancellable` serves as well).
"""
import ipaddress
import threading
from urllib.parse import urlsplit

from src.tools import EXECUTE, NETWORK, PAID, READ, WRITE, Risk, Tool, ToolRegistry, ToolResult

WAIT = 10.0  # a waiting tool gives up after this, rather than hang a test


class Cancel:
    """A stop with the part of `Gio.Cancellable` a tool reads."""

    def __init__(self):
        self._event = threading.Event()

    def cancel(self):
        self._event.set()

    def is_cancelled(self):
        return self._event.is_set()


class KitTool(Tool):
    """A test tool of one fixed class: it answers with its arguments."""
    risk_class = READ
    kind = 'text'

    def __init__(self):
        self.calls = []

    def risk(self, args, ctx):
        return self.risk_class

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(content=[{'type': 'text', 'text': f'{self.name} {sorted(args.items())}'}],
                          structured={'tool': self.name, 'arguments': args}, summary=f'{self.name} ran')


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


class Look(KitTool):
    name, title, risk_class = 'kit_read', 'Look', READ
    description = 'Read a value by its key.'
    input_schema = _object({'key': {'type': 'string'}}, ['key'])


class Note(KitTool):
    name, title, risk_class = 'kit_write', 'Note', WRITE
    description = 'Write lines under a key.'
    input_schema = _object({'key': {'type': 'string'}, 'lines': {'type': 'array', 'items': {'type': 'string'}}},
                           ['key', 'lines'])


class Execute(KitTool):
    name, title, risk_class = 'kit_execute', 'Execute', EXECUTE
    description = 'Run a program with its arguments.'
    input_schema = _object({'argv': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1}}, ['argv'])


class Fetch(KitTool):
    name, title, risk_class, kind = 'kit_network', 'Fetch', NETWORK, None
    description = 'Fetch a page by its address.'
    input_schema = _object({'url': {'type': 'string'}}, ['url'])


class Spend(KitTool):
    name, title, risk_class = 'kit_paid', 'Spend', PAID
    description = 'Ask a paid model for text.'
    input_schema = _object({'prompt': {'type': 'string'}}, ['prompt'])
    output_schema = _object({'tool': {'type': 'string'}, 'arguments': {'type': 'object'}})


class Raising(KitTool):
    name, title = 'kit_raise', 'Raise'
    description = 'Fail every time.'
    input_schema = _object({})

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        raise RuntimeError('The kit tool failed on purpose')


class Waiting(KitTool):
    """Holds the call until `release()` or a stop; `reached` is set once it is holding."""
    name, title = 'kit_wait', 'Wait'
    description = 'Wait until released.'
    input_schema = _object({})

    def __init__(self):
        super().__init__()
        self.reached = threading.Event()
        self.released = threading.Event()
        self.stopped = threading.Event()

    def release(self):
        self.released.set()

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        self.reached.set()
        for _ in range(int(WAIT / 0.02)):
            if cancel is not None and cancel.is_cancelled():
                self.stopped.set()
                return ToolResult(error='The call was stopped.')
            if self.released.wait(0.02):
                return ToolResult(summary='released')
        raise AssertionError('The waiting kit tool was neither released nor stopped')


class Stubborn(KitTool):
    """Takes no notice of its stop: holds the call until `release()`, and ends by itself after `WAIT` whatever
    happens. `reached` is set once it holds, `ended` once it has returned."""
    name, title = 'kit_stubborn', 'Stubborn'
    description = 'Wait until released, whatever is asked.'
    input_schema = _object({})

    def __init__(self):
        super().__init__()
        self.reached = threading.Event()
        self.released = threading.Event()
        self.ended = threading.Event()

    def release(self):
        self.released.set()

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        self.reached.set()
        try:
            self.released.wait(WAIT)
            return ToolResult(summary='released')
        finally:
            self.ended.set()


class Priced(KitTool):
    """A read that reports what it cost: `cost` in its arguments, 0.5 when not given."""
    name, title = 'kit_priced', 'Priced'
    description = 'Look something up, for a price.'
    input_schema = _object({'cost': {'type': 'number'}})

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(summary='priced', cost=args.get('cost', 0.5))


class Choosing(KitTool):
    """Its class follows its arguments, as a tool that may use a local host or a paid one; given a `host`, its
    risk names that host and the `model` (`m` if none is given), as a model tool's does."""
    name, title = 'kit_choose', 'Choose'
    description = 'Ask a model on a host for text.'
    input_schema = _object({'prompt': {'type': 'string'}, 'paid': {'type': 'boolean'}, 'host': {'type': 'string'},
                            'model': {'type': 'string'}}, ['prompt'])

    def risk(self, args, ctx):
        risk_class = PAID if args.get('paid') else READ
        if args.get('host'):
            return Risk(risk_class, host_id=args['host'], model=args.get('model') or 'm')
        return risk_class


class Visit(KitTool):
    """A `network` call that reaches a site, as `fetch_url`'s: its host name is the site, and a loopback or private
    address (or `localhost`) marks the call always-ask. Nothing is fetched."""
    name, title, risk_class, kind = 'kit_site', 'Visit', NETWORK, None
    description = 'Visit a page by its address.'
    input_schema = _object({'url': {'type': 'string'}}, ['url'])

    def risk(self, args, ctx):
        host = urlsplit(args.get('url') or '').hostname
        if not host:
            return Risk(NETWORK)
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            private = host == 'localhost'
        else:
            private = address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified
        return Risk(NETWORK, always_ask=private, site=host)


def kit_tools():
    return [Look(), Note(), Execute(), Fetch(), Spend(), Raising(), Waiting(), Choosing(), Visit(), Stubborn(), Priced()]


def kit_registry(tools=None):
    """A registry with the kit's tools (or `tools`) under the source 'kit'."""
    registry = ToolRegistry()
    registry.register('kit', kit_tools() if tools is None else tools)
    return registry
