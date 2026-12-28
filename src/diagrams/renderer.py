"""The daemon's side of drawing (`Renderer.draw`): one helper process (`helper`), started at the first diagram, asked one
diagram at a time, and ended when it is stuck, too large, idle, or no longer wanted.

A faulty diagram is a result, `{'error': {...}}`, never an exception. Its `reason` is `syntax` (Mermaid's own error),
`unsupported` (no such type), `limit` (the source, the SVG or the diagram past a limit), `timeout`, `failed` (the helper
died or answered nonsense) or `unavailable` (no JavaScriptCore here: then no helper is started again). `message` and
`hint` are English, for a model.

Threads. Each caller waits on its own thread, first for its turn and then for the helper, at most `TURN_SECONDS` and the
deadline; nothing else waits. Whoever has the turn alone reads, writes and ends the helper, so that `reaper.end` is
called by one thread at a time; a thread beside each helper takes the turn to end it once it is idle.

**No address leaves the SVG** (`_own_only`), so that a file made of it asks nothing of another computer, whoever opens it.
Mermaid lets a source leave one in two places alone: the picture of a node (`img`) and a link (`click`, a Markdown link, a
link of a Gantt chart). In styles it takes no `url(…)` and no `@import`, and it writes no `<style>`, `<use>` or script of a
source's; `tests/test_diagrams.py` holds an update of Mermaid to that.

The memory limit is a look at what the helper holds (`VmRSS`), not one the system sets: JavaScriptCore reserves some
70 GB of addresses, and does not start under a limit on them."""
import copy
import html
import json
import logging
import os
import re
import select
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, NoReturn, Optional

from ..engine import reaper
from . import settings
from .hints import hint

log = logging.getLogger(__name__)

SYNTAX, UNSUPPORTED, LIMIT, TIMEOUT, FAILED, UNAVAILABLE = \
    'syntax', 'unsupported', 'limit', 'timeout', 'failed', 'unavailable'
REASONS = (SYNTAX, UNSUPPORTED, LIMIT, TIMEOUT, FAILED, UNAVAILABLE)
# How long one diagram may take, a helper's start among it; how long a helper stays after its last; the most it may hold.
DRAW_SECONDS = 10.0
IDLE_SECONDS = 60.0
MEMORY_LIMIT = 512 * 1024 * 1024
# How long a caller waits for those before it. Without a bound, callers behind several stuck diagrams would wait for each.
TURN_SECONDS = 60.0
# How far past the deadline the helper's own alarm is, for a daemon that is gone and cannot end it.
ALARM_MARGIN = 5
# The stages of ending it (`reaper.end`): one that draws does not see its input close, and has nothing to keep.
ENDING_SECONDS, KILL_SECONDS = (0.3, 1.0), 2.0
# How often a wait looks at the helper's memory, and whether the renderer is closing.
LOOK_SECONDS = 0.2
# The longest line a helper may answer; a text form past its limit is left out.
REPLY_LIMIT = 32 * 1024 * 1024
TEXT_LIMIT = 1024 * 1024
# The latest results kept: how many, and their size with their sources, in characters.
KEPT_COUNT = 64
KEPT_SIZE = 8 * 1024 * 1024
KEPT_REASONS = (SYNTAX, UNSUPPORTED, LIMIT)

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'helper.py')
# The title and description of the source's `accTitle` and `accDescr`, first in Mermaid's SVG.
_SAID = re.compile(r'<svg[^>]*>(?:<title[^>]*>([^<]*)</title>)?(?:<desc[^>]*>([^<]*)</desc>)?')
# A tag with its attributes, whose values hold no quote; and an attribute that gives an address.
_TAG = re.compile(r'<([A-Za-z][\w:-]*)((?:\s+[\w:-]+="[^"]*")+)')
_ADDRESS = re.compile(r'\s+(?:[\w-]+:)?(?:href|src)="([^"]*)"', re.IGNORECASE)


def _own_only(svg: str) -> str:
    """The SVG without the addresses that lead out of it. One of its own parts (`#…`) stays, and so does a picture whose
    bytes are in it (`data:image/…`)."""
    def tag(found: re.Match) -> str:
        def address(given: re.Match) -> str:
            value = given[1].strip().lower()
            inside = value.startswith('#') or found[1] == 'image' and value.startswith('data:image/')
            return given[0] if inside else ''
        return f'<{found[1]}{_ADDRESS.sub(address, found[2])}'
    return _TAG.sub(tag, svg)


def error(reason: str, message: str, line: Optional[int] = None, column: Optional[int] = None,
          said: Optional[str] = None) -> dict:
    made: dict = {'reason': reason, 'message': message}
    made.update({name: value for name, value in (('line', line), ('column', column), ('hint', said)) if value is not None})
    return {'error': made}


class _Stopped(Exception):
    """The helper cannot go on with this diagram, and is ended: the reason, and the message."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason, self.message = reason, message


def _well_formed(source: str) -> str:
    """The source with no half of a surrogate pair, which has no UTF-8."""
    return source.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')


def _held(pid: int) -> int:
    """The bytes of memory a process holds; 0 once it has gone."""
    try:
        with open(f'/proc/{pid}/status', encoding='ascii', errors='replace') as file:
            for line in file:
                if line.startswith('VmRSS:'):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _size(source: str, result: dict) -> int:
    return len(source) + len(result.get('svg', '')) + len(result.get('text', ''))


class Renderer:
    """Draws Mermaid diagrams. `command` starts the helper; the limits are arguments for the tests alone."""

    def __init__(self, command: Optional[list] = None, seconds: float = DRAW_SECONDS, idle: float = IDLE_SECONDS,
                 memory: int = MEMORY_LIMIT, svg: int = settings.SVG_LIMIT, turn: float = TURN_SECONDS):
        self.seconds, self.idle, self.memory, self.svg, self.turn = seconds, idle, memory, svg, turn
        self.command = command or [sys.executable, '-P', HELPER, settings.MERMAID, str(int(seconds) + ALARM_MARGIN)]
        self.started = 0  # how many helpers were
        self._turn = threading.Lock()
        self._closing = threading.Event()
        self._unavailable: Optional[str] = None
        # The helper, under `_turn`: its process, whether it has said it is ready, what it has written past a line, when
        # it was last asked, and what tells its watcher that it was ended.
        self._child: Optional[reaper.Child] = None
        self._ready = False
        self._unread = b''
        self._asked = 0.0
        self._ended = threading.Event()
        self._kept: OrderedDict = OrderedDict()
        self._kept_size = 0
        self._kept_lock = threading.Lock()

    @property
    def pid(self) -> Optional[int]:
        """The helper's process, or None with none."""
        child = self._child
        return None if child is None else child.pid

    def draw(self, source: str, scheme: str, check: bool = False) -> dict:
        """`type`, `width`, `height`, `svg`, and where there are any `title`, `description` and `text`; with `check`,
        without `svg` and `text`. Or `error`, with `reason`, `message`, and where known `line`, `column` and `hint`."""
        source = _well_formed(source)
        if len(source) > settings.SOURCE_LIMIT:
            return error(LIMIT, f'The source has {len(source)} characters, and a diagram may have {settings.SOURCE_LIMIT}.')
        key = (source, scheme, check)
        found = self._find(key)
        if found is not None:
            return found
        if self._unavailable is not None:
            return error(UNAVAILABLE, self._unavailable)
        if not self._turn.acquire(timeout=self.turn):
            return error(TIMEOUT, 'The diagrams asked for before this one took too long.')
        try:
            found = self._find(key)  # drawn while this one waited
            if found is not None:
                return found
            if self._unavailable is not None or self._closing.is_set():
                return error(UNAVAILABLE, self._unavailable or 'Tureen is stopping.')
            result = self._ask(source, scheme, check)
        finally:
            self._turn.release()
        if 'error' not in result or result['error']['reason'] in KEPT_REASONS:
            self._keep(key, result)
        return result

    def close(self) -> None:
        """End the helper, and draw nothing more; a diagram being drawn is given up."""
        self._closing.set()
        # Whoever has the turn sees that within a look, and ends the helper.
        if not self._turn.acquire(timeout=LOOK_SECONDS + sum(ENDING_SECONDS) + KILL_SECONDS + 1.0):
            log.error('The diagram helper could not be ended; it ends with its input')
            return
        try:
            self._end()
        finally:
            self._turn.release()

    # The results kept.

    def _find(self, key: tuple) -> Optional[dict]:
        with self._kept_lock:
            found = self._kept.get(key)
            if found is None:
                return None
            self._kept.move_to_end(key)
        return copy.deepcopy(found)

    def _keep(self, key: tuple, result: dict) -> None:
        size = _size(key[0], result)
        if size > KEPT_SIZE:
            return
        with self._kept_lock:
            if key in self._kept:
                return
            self._kept[key] = copy.deepcopy(result)
            self._kept_size += size
            while len(self._kept) > KEPT_COUNT or self._kept_size > KEPT_SIZE:
                (gone, *_rest), old = self._kept.popitem(last=False)
                self._kept_size -= _size(gone, old)

    # The helper: every method below is called by whoever has the turn.

    def _ask(self, source: str, scheme: str, check: bool) -> dict:
        until = time.monotonic() + self.seconds
        config = settings.of(scheme)
        config['limits']['maxOutputLength'] = self.svg
        line = json.dumps({'source': source, 'config': config, 'now': settings.NOW, 'check': check}).encode('ascii')
        try:
            if self._child is not None and reaper.poll(self._child) is not None:
                self._end()
            if self._child is None:
                self._start()
            if not self._ready:
                said = self._reply(b'', until)
                if isinstance(said.get('unavailable'), str):
                    self._unavailable = f'Diagrams cannot be drawn here: {said["unavailable"]}'
                    log.warning('%s', self._unavailable)
                    raise _Stopped(UNAVAILABLE, self._unavailable)
                if said.get('ready') is not True:
                    self._nonsense()
                self._ready = True
            result = self._result(source, check, self._reply(line + b'\n', until))
        except _Stopped as stopped:
            self._end()
            return error(stopped.reason, stopped.message)
        self._asked = time.monotonic()
        if self._child is not None and _held(self._child.pid) > self.memory:
            self._end()
        return result

    def _start(self) -> None:
        # Dates are read in UTC and words sorted by their bytes, so that a machine's own settings change nothing.
        env = {**os.environ, 'TZ': 'UTC', 'LC_ALL': 'C.UTF-8'}
        try:
            child = reaper.spawn(self.command, stdin=reaper.PIPE, stdout=reaper.PIPE, stderr=reaper.DEVNULL, bufsize=0,
                                 env=env)
        except OSError as fault:
            raise _Stopped(FAILED, f'The process that draws diagrams did not start: {fault}') from None
        assert child.stdin is not None and child.stdout is not None
        os.set_blocking(child.stdin.fileno(), False)
        os.set_blocking(child.stdout.fileno(), False)
        self.started += 1
        self._child, self._ready, self._unread = child, False, b''
        self._asked = time.monotonic()
        self._ended = threading.Event()
        threading.Thread(target=self._watch, args=(child, self._ended), name='TureenDiagrams', daemon=True).start()

    def _end(self) -> None:
        child, self._child, self._ready, self._unread = self._child, None, False, b''
        if child is None:
            return
        self._ended.set()
        reaper.end(child, ENDING_SECONDS, KILL_SECONDS)
        if child.stdout is not None:
            child.stdout.close()

    def _watch(self, child: reaper.Child, ended: threading.Event) -> None:
        """End `child` once it has been idle for its time."""
        while not ended.wait(max(0.01, self._asked + self.idle - time.monotonic())):
            with self._turn:
                if self._child is child and time.monotonic() - self._asked >= self.idle:
                    self._end()

    @staticmethod
    def _nonsense() -> NoReturn:
        raise _Stopped(FAILED, 'The process that draws diagrams gave no answer that can be read.')

    def _reply(self, data: bytes, until: float) -> dict:
        """The helper's next line, once `data` is written to it. _Stopped for a helper that must be ended."""
        child = self._child
        assert child is not None and child.stdin is not None and child.stdout is not None
        into, out = child.stdin.fileno(), child.stdout.fileno()
        left = memoryview(data)
        waiting = select.poll()
        waiting.register(out, select.POLLIN)
        if left:
            waiting.register(into, select.POLLOUT)
        pieces, size = [self._unread], len(self._unread)
        while b'\n' not in pieces[-1]:
            if self._closing.is_set():
                raise _Stopped(UNAVAILABLE, 'Tureen is stopping.')
            remains = until - time.monotonic()
            if remains <= 0:
                raise _Stopped(TIMEOUT, f'The diagram was not drawn within {self.seconds:g} seconds.')
            ready = dict(waiting.poll(1000 * min(LOOK_SECONDS, remains)))
            if not ready and _held(child.pid) > self.memory:
                raise _Stopped(FAILED, 'The diagram takes more memory than a drawing may have.')
            try:
                if into in ready:
                    left = left[os.write(into, left):]
                    if not left:
                        waiting.unregister(into)
                if out in ready:
                    pieces.append(os.read(out, 1 << 20))
                    size += len(pieces[-1])
                    if not pieces[-1]:
                        raise _Stopped(FAILED, 'The process that draws diagrams ended before it answered.')
                    if size > REPLY_LIMIT:
                        self._nonsense()
            except BlockingIOError:
                continue
            except OSError:
                raise _Stopped(FAILED, 'The process that draws diagrams ended before it answered.') from None
        line, self._unread = b''.join(pieces).split(b'\n', 1)
        if left or self._unread:
            self._nonsense()  # it answered what it had not read, or more than was asked
        try:
            read = json.loads(line)
        except (ValueError, RecursionError):
            read = None
        if not isinstance(read, dict):
            self._nonsense()
        return read

    def _result(self, source: str, check: bool, reply: dict) -> dict:
        """What `draw` gives for a helper's reply."""
        fault = reply.get('error')
        kind = reply.get('type')
        if isinstance(fault, dict) and isinstance(fault.get('message'), str):
            code = fault.get('code')
            if code == 'INTERNAL':
                return error(FAILED, f'Mermaid could not draw the diagram: {fault["message"]}')
            reason = {'LIMIT': LIMIT, 'UNSUPPORTED_DIAGRAM': UNSUPPORTED}.get(str(code), SYNTAX)
            line, column = (place if type(place) is int and place > 0 else None
                            for place in (fault.get('line'), fault.get('column')))
            said = hint(kind, source, line, column) if reason == SYNTAX and isinstance(kind, str) else None
            return error(reason, fault['message'], line, column, said)
        svg, width, height = reply.get('svg'), reply.get('width'), reply.get('height')
        if not isinstance(kind, str) or not kind or not isinstance(svg, str) or not _number(width) or not _number(height):
            self._nonsense()
        size = len(svg.encode('utf-8', 'replace'))
        if size > self.svg:
            return error(LIMIT, f'The picture has {size} bytes, and a diagram\'s may have {self.svg}.')
        made: dict = {'type': kind, 'width': width, 'height': height}
        said_by = _SAID.match(svg)
        for name, text in zip(('title', 'description'), said_by.groups() if said_by else ()):
            if text:
                made[name] = html.unescape(text)
        if not check:
            made['svg'] = _own_only(svg)
            text = reply.get('text')
            if isinstance(text, str) and text and len(text) <= TEXT_LIMIT:
                made['text'] = text
        return made


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
