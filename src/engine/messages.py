"""An agent's message to the person (`tools.notify`, step 17, WP-372): who sends it as a desktop notification, and how the
tool learns what became of it.

As with the notices of a question and of a run that ended (`notifications`), a window sends it while one is attached and the
daemon sends it only when none is. A window finds those two out by reading the run that moved; a message is in no run's state,
and the agent is told whether it was sent, so a window hears it as a notice of its own (`names.MESSAGE`, to a window's
connections alone) and answers with `notices/answer`: `sent`, `inView` (the person is looking at the session, so nothing was
sent), or `none` (it can send none: a quick ask's window alone, a window that is closing). The first `sent` or `inView` settles
it. Where every window attached says `none`, or the last one goes before it answered, the daemon sends it (`messenger`). A
window that does not answer within `TELL_SECONDS` settles it as sent by nobody."""
import logging
import threading
import time
from typing import Any, Callable, Optional

from . import names, own

log = logging.getLogger(__name__)

# What became of a message: the words of `notices/answer`.
SENT, IN_VIEW, NOBODY = 'sent', 'inView', 'none'
# How long a window's answer is waited for (`notifications.TOLD_SECONDS`, what the engine waits to learn that a question was
# told; a test holds the two together), and how often it is looked whether one is still attached and the run still goes on.
TELL_SECONDS = 8.0
LOOK_SECONDS = 0.1


class _Telling:
    """A message windows were told of: `outcome` once one settled it, and how many said `none`."""

    def __init__(self) -> None:
        self.settled = threading.Event()
        self.outcome: Optional[str] = None
        self.nones = 0


class MessageCalls(own.Part):
    """An agent's messages to the person (`Engine` is made of this). Its state: `_telling`, by the message's id."""
    _attached: set
    messenger: Optional[Callable[[Any], bool]]

    def _init_messages(self):
        self._telling: dict = {}

    def tell_person(self, notice: Any, stopped: Callable[[], bool] = lambda: False) -> str:
        """Have a message sent (`notifications.Notice`), by a window or by the daemon, and say what became of it: `SENT`,
        `IN_VIEW` or `NOBODY`. Waits, `TELL_SECONDS` and the daemon's own deadline at most, and no longer than until
        `stopped()`. In process, for the tool."""
        if self._windows():
            told = _Telling()
            with self._lock:
                self._telling[notice.id] = told
            try:
                self._changed(own.MESSAGE, {'noticeId': notice.id, 'title': notice.title, 'body': notice.body,
                                            'contextId': notice.session_id})
                end = time.monotonic() + TELL_SECONDS
                while not told.settled.wait(LOOK_SECONDS):
                    if told.nones >= self._windows():
                        break  # no window is left that could send it
                    if stopped():
                        return NOBODY
                    if time.monotonic() >= end:
                        log.warning('No window said what became of an agent\'s message within %s s', TELL_SECONDS)
                        return NOBODY
            finally:
                with self._lock:
                    self._telling.pop(notice.id, None)
            if told.outcome is not None:
                return told.outcome
        messenger = self.messenger
        if messenger is None or stopped():
            return NOBODY
        try:
            return SENT if messenger(notice) else NOBODY
        except Exception:
            log.exception('An agent\'s message could not be sent')
            return NOBODY

    def answer_notice(self, params: Any) -> dict:
        """`notices/answer`: what a window did with an agent's message; `taken` where it was still waited for."""
        found = own.params('notices/answer', self._in(params))
        with self._lock:
            told = self._telling.get(found['noticeId'])
            taken = told is not None and told.outcome is None
            if told is not None and taken:
                if found['outcome'] == NOBODY:
                    told.nones += 1
                else:
                    told.outcome = found['outcome']
                    told.settled.set()
        return self._out({'taken': taken})

    def _windows(self) -> int:
        """How many windows are attached."""
        with self._lock:
            return sum(holder.kind == names.WINDOW for holder in self._attached)
