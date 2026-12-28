"""One browser sign-in at a time for the daemon's ChatGPT hosts (WP-385)."""
import os
import secrets
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from . import chatgpt_oauth as oauth
from .chatgpt_oauth import Failed, Verified
from .mcp.oauth import TOKEN, pkce
from .mcp.oauth_http import SignInFailed, Stop
from .mcp.oauth_listener import FAILED, TAKEN, WRONG, Listener

CALLBACK = '/auth/callback'
SECONDS = 600.0


def _host_id(folder: Path) -> str:
    """Publish a complete file once, even if another process gets here first."""
    path = folder / 'chatgpt-host-id'
    try:
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=folder) as temp:
                temp.write(uuid.uuid4().urn.encode('ascii'))
                temp.flush()
                os.fsync(temp.fileno())
                try:
                    os.link(temp.name, path)
                except FileExistsError:
                    pass
        with path.open('rb') as saved:
            value = saved.read(64).decode('ascii')
        parsed = uuid.UUID(value)
        if parsed.version == 4 and parsed.urn == value:
            return value
    except (ValueError, OSError):
        pass
    raise Failed('hostId')


class SignIns:
    """The daemon owns one of these. Closing it ends any wait, even before finish is called."""

    def __init__(self, folder: Path):
        self._folder = folder
        self._lock = threading.Lock()
        self._active: Attempt | None = None
        self._closed = False

    def start(self, client_id: str = '', subject: str = '', consent: bool = False) -> 'Attempt':
        with self._lock:
            if self._closed:
                raise Failed('cancelled')
            if self._active is not None:
                raise Failed('busy')
            if (client_id and not oauth.issued(client_id)) or (not client_id and (consent or subject)):
                raise Failed('client')
            attempt = Attempt(self, _host_id(self._folder), client_id, subject, consent)
            self._active = attempt
            attempt._timer.start()
            return attempt

    def close(self) -> None:
        with self._lock:
            self._closed = True
            active = self._active
        if active is not None:
            active.cancel()


class Attempt:
    """Hand address to the browser once, call finish on a worker. Cancel on browser failure or abandonment."""

    def __init__(self, owner: SignIns, host_id: str, client_id: str, subject: str, consent: bool):
        self._owner = owner
        self._new = not client_id
        self._client_id, self._subject = client_id, subject
        self._state, self._nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self._verifier, challenge = pkce()
        self._stop = Stop()
        self._ready = threading.Event()
        self._ending = threading.Lock()
        self._finishing = False
        self._staging = False
        self._ended = ''
        self._failure = ''
        self._code = ''
        self._until = time.monotonic() + SECONDS
        self._timer = threading.Timer(SECONDS, self._end, args=('timeout',))
        self._timer.daemon = True
        try:
            self._listener = Listener((0,), self._take, CALLBACK)
        except (SignInFailed, OSError):
            raise Failed('listener') from None
        self.address = oauth.address(host_id, self._listener.url, self._state, self._nonce, challenge, client_id, consent)

    def _take(self, fields: dict) -> str:
        with self._owner._lock:
            if self._ready.is_set() or time.monotonic() >= self._until or fields.get('state') != [self._state]:
                return WRONG
            client_id = fields.get('client_id', [self._client_id])[0]
            code = fields.get('code', [''])[0]
            if any(len(values) != 1 for values in fields.values()):
                self._failure = 'answer'
            elif 'error' in fields:
                self._failure = 'denied'
            elif not oauth.issued(client_id) or self._client_id and self._client_id != client_id:
                self._failure = 'client'
            elif not TOKEN.fullmatch(code):
                self._failure = 'answer'
            else:
                self._code, self._client_id = code, client_id
            self._ready.set()
            return FAILED if self._failure else TAKEN

    def _end(self, reason: str) -> str:
        # A waiter woken by cancellation must be able to retry as soon as finish returns.
        with self._ending:
            with self._owner._lock:
                if self._ended:
                    return self._ended
                if self._owner._closed:
                    reason = 'cancelled'
                self._ended = 'timeout' if time.monotonic() >= self._until else reason
                self._ready.set()
                self._timer.cancel()
            self._stop.set()
            self._listener.close()
            with self._owner._lock:
                if not self._staging:
                    self._owner._active = None
            return self._ended

    @property
    def ended(self) -> bool:
        with self._owner._lock:
            return bool(self._ended)

    def cancel(self) -> None:
        self._end('cancelled')

    def finish(self, pending: Callable[[str], None]) -> Verified:
        """Stage an issued id before the first exchange. A caller may retry with it after a failure."""
        with self._ending:
            if self._ended or self._finishing:
                raise Failed(self._ended or 'busy')
            self._finishing = True
        try:
            self._ready.wait(max(0, self._until - time.monotonic()))
            with self._owner._lock:
                if self._ended or time.monotonic() >= self._until:
                    raise Failed(self._ended or 'timeout')
                if self._failure:
                    raise Failed(self._failure)
                self._staging = self._new
            if self._new:
                # Cancellation closes the listener immediately but a retry must not race this write.
                try:
                    pending(self._client_id)
                finally:
                    with self._ending, self._owner._lock:
                        self._staging = False
                        if self._ended:
                            self._owner._active = None
            result = oauth.exchange(self._code, self._client_id, self._listener.url, self._verifier, self._nonce,
                                    self._subject, self._until, self._stop)
        except Failed as error:
            raise Failed(self._end(error.code)) from None
        except Exception:
            raise Failed(self._end('answer')) from None
        ended = self._end('used')
        if ended != 'used':
            raise Failed(ended)
        return result
