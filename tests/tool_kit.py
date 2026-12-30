"""Tools for tests only: one of each risk class, and the few a run of tools must be shown to survive.

Each tool keeps the arguments of its calls in `calls`. `kit_registry()` registers a fresh set under the source
'kit'. `kit_read` and `kit_write` given a `path` say where it lies, as an OS file tool's risk does (`Risk.where`, from
the run's folders); `kit_execute` given a `command` (beside its `argv`, `shell_call` makes both) says it runs that line, `contained` or not and with the `network`
or not, in the working folder, as the `shell` tool's risk will (`Risk.command`). Nothing is read, written or run. `Waiting` holds its call until the test releases it or the call is stopped; `Cancel` is a stop for a
test that has no run (a `Gio.Cancellable` serves as well). `handle_tools()` are two more, kept out of `kit_tools()`:
one that stores an artifact and one that takes artifact values. `Roled` asks the role writer's model, kept out too.
"""
import base64
import ipaddress
import threading
from urllib.parse import urlsplit

from src.tools import (ARTIFACT_KINDS, EXECUTE, NETWORK, PAID, READ, WRITE, Risk, RoleUnbound, Tool, ToolRegistry,
                       ToolResult)
from src.tools.paths import Folders

# The questions and limits a terminal's run has by default, which many tests were written for: the window's own defaults
# (step 21, WP-410) ask about next to nothing and stop at no count, and `test_fewer_questions` holds those.
ASKS = {'approval.paid': 'always', 'approval.write': 'once_per_run', 'approval.execute': 'always'}
LIMITS = {'limits.max_turns': 50, 'limits.max_tool_calls': 100}


def asks(settings, limits=True):
    """Set `ASKS` for every profile, as a person who wants to be asked would, and `LIMITS` unless told not to (an outside
    client's default is 50 calls); a test's own `set` replaces one."""
    for key, value in {**ASKS, **(LIMITS if limits else {})}.items():
        settings.set(key, value)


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


def where(path, ctx):
    """Where `path` lies among the run's folders (`ToolContext.folders`), or with none: outside, as `paths` says."""
    return (ctx.folders or Folders()).where(path)


class PathTool(KitTool):
    """A kit tool whose call may name a `path`: its risk then says where it lies."""

    def risk(self, args, ctx):
        if 'path' in args:
            return Risk(self.risk_class, where=where(args['path'], ctx))
        return self.risk_class


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


class Look(PathTool):
    name, title, risk_class = 'kit_read', 'Look', READ
    description = 'Read a value by its key.'
    input_schema = _object({'key': {'type': 'string'}, 'path': {'type': 'string'}}, ['key'])


class Note(PathTool):
    name, title, risk_class = 'kit_write', 'Note', WRITE
    description = 'Write lines under a key.'
    input_schema = _object({'key': {'type': 'string'}, 'lines': {'type': 'array', 'items': {'type': 'string'}},
                            'path': {'type': 'string'}}, ['key', 'lines'])


class Scribble(Note):
    """A second writing tool, for a test that registers it under a source of its own."""
    name, title = 'kit_scribble', 'Scribble'


class Execute(KitTool):
    name, title, risk_class = 'kit_execute', 'Execute', EXECUTE
    description = 'Run a program with its arguments.'
    input_schema = _object({'argv': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
                            'command': {'type': 'string'}, 'contained': {'type': 'boolean'},
                            'network': {'type': 'boolean'}}, ['argv'])

    def risk(self, args, ctx):
        if 'command' in args:
            folder = ctx.folders.working if ctx.folders is not None else None
            return Risk(EXECUTE, where=where(folder, ctx) if folder else None, command=args['command'],
                        contained=args.get('contained', False), network=args.get('network', False))
        return EXECUTE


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


# The value form of a handle, as conductor.md's `$defs/ref` has it.
REF = {'type': 'object', 'properties': {'ref': {'type': 'string', 'pattern': '^[a-z]+#[0-9]+$'}}, 'required': ['ref']}


class Keep(KitTool):
    """Stores what it is given as an artifact of `kind` and answers with its handle: `text`, `structured` (also given
    back as the result's structured value) or `data` (base64) of `media_type`. Calls that say `together` store only
    once two of them have reached the store at once."""
    name, title, risk_class = 'kit_store', 'Keep', READ
    description = 'Keep something as an artifact.'
    input_schema = _object({'kind': {'enum': list(ARTIFACT_KINDS)}, 'text': {'type': 'string'},
                            'structured': {'type': 'object'}, 'data': {'type': 'string'},
                            'media_type': {'type': 'string'}, 'together': {'type': 'boolean'}}, ['kind'])

    def __init__(self):
        super().__init__()
        self.together = threading.Barrier(2, timeout=WAIT)

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        if args.get('together'):
            self.together.wait()
        given = {key: args[key] for key in ('text', 'structured', 'media_type') if key in args}
        if 'data' in args:
            given['data'] = base64.b64decode(args['data'])
        handle = ctx.store_artifact(args['kind'], **given)
        return ToolResult(artifact=handle, summary=f'stored {handle}', structured=args.get('structured'))


class Take(KitTool):
    """Takes text, an artifact value and a list of them, and anything else under `options`: keeps what it was given
    in `calls` and, for each artifact value, (handle, bytes, media type) as read through its context in `read`."""
    name, title, risk_class, kind = 'kit_take', 'Take', READ, None
    description = 'Use text and images.'
    input_schema = _object({'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 40}, 'image': REF,
                            'images': {'type': 'array', 'items': REF}, 'options': {'type': 'object'}})

    def __init__(self):
        super().__init__()
        self.read = []

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        for value in [args['image']] if 'image' in args else []:
            self.read.append((value['ref'], *ctx.read_artifact(value['artifactId'])))
        for value in args.get('images', []):
            self.read.append((value['ref'], *ctx.read_artifact(value['artifactId'])))
        return ToolResult(summary='taken')


def handle_tools():
    return [Keep(), Take()]


class Roled(KitTool):
    """Asks the model the role writer is bound to for the run, as the product's tools do: a call with none raises
    `RoleUnbound`; keeps the model each call ran with."""
    name, title, risk_class = 'kit_roled', 'Roled', READ
    description = 'Use the writer.'
    input_schema = {'type': 'object', 'properties': {}}

    def __init__(self):
        super().__init__()
        self.models: list = []

    def risk(self, args, ctx):
        bound = ctx.resolve_role('writer') if ctx.resolve_role is not None else None
        if bound is None:
            raise RoleUnbound('The role writer is not bound to a model this run may use.', 'writer', 'chat')
        return Risk(READ, host_id=bound[0], model=bound[1])

    def run(self, args, ctx, cancel):
        self.models.append((ctx.risk.host_id, ctx.risk.model))
        return ToolResult(summary='wrote')


def shell_call(command, **flags):
    """`kit_execute`'s arguments for a call that runs `command`, with `contained` and `network` as given."""
    return {'argv': ['sh', '-c', command], 'command': command, **flags}


def kit_tools():
    return [Look(), Note(), Execute(), Fetch(), Spend(), Raising(), Waiting(), Choosing(), Visit(), Stubborn(), Priced()]


def kit_registry(tools=None):
    """A registry with the kit's tools (or `tools`) under the source 'kit'."""
    registry = ToolRegistry()
    registry.register('kit', kit_tools() if tools is None else tools)
    return registry
