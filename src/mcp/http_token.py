"""MCP over HTTP's token (step 5, WP-140), as the daemon holds it: one token, made from the system's random source
(`secrets`) when HTTP is switched on and the keyring keeps none, kept in the keyring (`credentials.CredentialStore`),
and held in memory, where the listener reads it for every request (`value`). Switching HTTP off keeps it; switched on
again, it is the same. Only the window may see it or have a new one made (the daemon's calls); a new one replaces the
old at once, and the listener refuses the old from its next request.

With the keyring locked or absent there is no token and the listener stays closed (decision 7 of step 5); `load`
says which. A read that failed is tried again at the next look (a client attaching or leaving, a setting of HTTP
changed, the window asking for the token): nothing watches the keyring itself. What the keyring was found to be is
logged once for each change, never the token."""
import logging
import secrets
import threading
from typing import Callable, Optional

from ..credentials import ABSENT, AVAILABLE, LOCKED, CredentialError

log = logging.getLogger(__name__)

# The bytes of randomness in a token: 43 characters of base64url.
TOKEN_BYTES = 32


def make() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


class HttpToken:
    """See the module. `credentials` is the engine's store of keys; `changed()` is called, outside any lock, once the
    token held or the keyring's state has changed, for the listener to look again."""

    def __init__(self, credentials, changed: Callable[[], None] = lambda: None):
        self.credentials, self.changed = credentials, changed
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._read = False  # whether the keyring has been read: the token held is then what it keeps
        self._keyring = AVAILABLE  # what the keyring was last found to be

    def value(self) -> Optional[str]:
        """The token held, or None: read for every request, so never the keyring's."""
        return self._token

    @property
    def keyring(self) -> str:
        """What the keyring was last found to be: `credentials.AVAILABLE`, `LOCKED` or `ABSENT`."""
        return self._keyring

    def load(self, make_one: bool = True) -> Optional[str]:
        """Read the token from the keyring unless it has been read, and make one when it keeps none and `make_one`.
        None once there is a token (or none is to be made); `credentials.LOCKED` or `ABSENT` when the keyring could
        not be read or could not keep it."""
        with self._lock:
            before = (self._token, self._keyring)
            why = self._load(make_one)
            after = (self._token, self._keyring)
        if after != before:
            self.changed()
        return why

    def renew(self) -> str:
        """Make a new token, keep it in the keyring and hold it in place of the old, which no request passes from
        now on. CredentialError when the keyring could not keep it: the old is then kept."""
        refused: Optional[CredentialError] = None
        with self._lock:
            before = (self._token, self._keyring)
            made = make()
            try:
                self.credentials.save_http_token(made)
            except CredentialError as error:
                refused = error
                self._found(self._state())
            else:
                self._token, self._read = made, True
                self._found(AVAILABLE)
                log.info('A new token for MCP over HTTP was made and kept in the keyring; the old one is refused')
            after = (self._token, self._keyring)
        if after != before:
            self.changed()
        if refused is not None:
            raise refused
        return made

    def _load(self, make_one: bool) -> Optional[str]:
        if not self._read:
            try:
                found = self.credentials.http_token()
            except CredentialError:
                return self._found(self._state())
            self._token, self._read = found, True
            self._found(AVAILABLE)
        if self._token is None and make_one:
            made = make()
            try:
                self.credentials.save_http_token(made)
            except CredentialError:
                return self._found(self._state())
            self._token = made
            self._found(AVAILABLE)
            log.info('A token for MCP over HTTP was made and kept in the keyring')
        return None

    def _state(self) -> str:
        return ABSENT if self.credentials.keyring == ABSENT else LOCKED

    def _found(self, state: str) -> Optional[str]:
        """Note what the keyring was found to be, said once for each change; None when it answered."""
        if state != self._keyring:
            if state == LOCKED:
                log.warning('The keyring is locked: MCP over HTTP has no token and stays off')
            elif state == ABSENT:
                log.warning('No keyring could be reached: MCP over HTTP has no token and stays off')
            else:
                log.info('The keyring answers again: MCP over HTTP can have its token')
            self._keyring = state
        return None if state == AVAILABLE else state
