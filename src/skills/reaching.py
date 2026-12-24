"""How the daemon reaches the few outside names skills come from (step 13): GitHub's (`skills.github`) and SkillsMP's
(`skills.skillsmp`), each of which says what it asks, of whom, and what it makes of the answers. The daemon alone loads this.

A name is looked up once by its client, every address of it has to be a public one, and those alone are connected to
(`addresses`), with no proxy and against the system's certificates (`session`). A redirect is never followed by the library
where a client asks it not to, and no answer is taken compressed, so that its bytes are counted as they come. A request has a
time of its own, whole (`Request`).

**In a process of the tests nothing is connected to** but what a test put in a client's place (`placed`)."""
import os
import re
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from ..tools.types import ToolError
from ..tools.web import local_address, resolve

from gi.repository import Gio, GLib, Soup  # Soup 3, as `web_import` requires it

USER_AGENT = 'Tureen'
PIECE = 64 * 1024

# Set by every entry point of the tests, in each process of theirs: then nothing is connected to but what a test put in
# place of a client's names (`placed`).
TESTS = 'TUREEN_TESTS'


class NoReach(RuntimeError):
    """A test asked for the outside itself."""


class Reach:
    """How a client's names are reached: looked up, connected to, and their certificates checked. The tests alone make
    another, whose every address is their own server's."""
    port = 443
    trust: Any = None  # the system's

    def lookup(self, name: str) -> tuple:
        return resolve(name)

    def dial(self, address: str) -> str:
        return address


def placed(there: Optional[Reach], who: str, kit: str) -> Optional[Reach]:
    """What a test put in the place of `who`, or None; `NoReach` in a process of the tests where none was put there. `kit`
    is the file that has one."""
    if there is None and os.environ.get(TESTS):
        raise NoReach(f'A test reaches {who} at a server of its own alone ({kit})')
    return there


class NotReached(Exception):
    """A name that is not connected to: `unreached`, that it was not found, or `local`."""


def addresses(reach: Reach, name: str) -> tuple:
    """The addresses a name is connected to at; `NotReached` where it has none, or one that is no public one."""
    try:
        found = reach.lookup(name)
    except ToolError:
        raise NotReached('unreached') from None
    if any(map(local_address, found)):
        raise NotReached('local')
    return tuple(map(reach.dial, found))


def session(connectable: Any, trust: Any, seconds: float) -> Any:
    """A session of the calling thread's, which connects to `connectable` (`tools.web.pinned`) alone."""
    options: dict = dict(remote_connectable=connectable, proxy_resolver=None, timeout=int(seconds), user_agent=USER_AGENT)
    if trust is not None:
        options['tls_database'] = trust
    made = Soup.Session(**options)
    made.remove_feature_by_type(Soup.ContentDecoder)
    return made


class Request:
    """The time a request may take, and what stops it: `cancel`, once `stop` is cancelled or its time is over (`late`)."""

    def __init__(self, stop: Gio.Cancellable, seconds: float):
        self.cancel, self.late = Gio.Cancellable(), False
        self._stop = stop
        self._handler = stop.connect(lambda *_args: self.cancel.cancel())
        self._timer: Any = None
        self.within(seconds)

    def within(self, seconds: float) -> None:
        """It has this long from now."""
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(max(0.0, seconds), self._over)
        self._timer.daemon = True
        self._timer.start()

    def _over(self) -> None:
        self.late = True
        self.cancel.cancel()

    def close(self, stream: Any = None, read: bool = True) -> None:
        """The request is over; its answer is closed, and what is left of one that was not `read` is not waited for."""
        self._timer.cancel()
        if self._handler:
            self._stop.disconnect(self._handler)
        if stream is not None:
            if not read:
                self.cancel.cancel()  # else closing it could wait for the rest
            try:
                stream.close(self.cancel)
            except GLib.Error:
                pass

    def fault(self, exc: GLib.Error) -> str:
        """Why it failed, where nobody stopped it: `slow`, `certificate` or `unreached`."""
        if self.late or exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            return 'slow'
        return 'certificate' if exc.domain == GLib.quark_to_string(Gio.tls_error_quark()) else 'unreached'


def number(value: Any) -> Optional[int]:
    """A header's whole number, or None."""
    return int(value) if isinstance(value, str) and re.fullmatch('[0-9]{1,12}', value) else None


def moment(value: Any) -> Optional[datetime]:
    """A time as a service may write it: seconds since 1970, or milliseconds where the number is that large; or a date, as
    HTTP or as ISO 8601 writes one, of UTC where it does not say. None for anything else."""
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch('[0-9]{1,15}([.][0-9]{1,9})?', value):
            value = float(value)
    try:
        if isinstance(value, str):
            try:
                found = datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                found = parsedate_to_datetime(value)
            return found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return datetime.fromtimestamp(value / 1000 if value >= 10 ** 11 else value, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError, IndexError):
        return None
