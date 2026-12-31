"""The sign-ins to outside MCP servers (step 16, WP-357): begun by a person alone, kept in the keyring alone, renewed
before they end, and given to no server but their own. `SignIns` is the daemon's, held by its `client.Servers`
(`sign_ins`); what is asked and answered over the network is `oauth`'s. Headless.

**One sign-in** (`SignIns.start`, for whatever stands for a person: nothing else calls it) finds the sign-in server,
says who Tureen is there, opens the listener the browser is sent back to, and gives a `SignIn`: the address to open, the
site's name, `wait` and `give_up`. A thread of its own waits for the answer (`WAIT_SECONDS`), exchanges it, keeps the
tokens and ends the server's connection, so that the next call connects signed in. Then, the sign-in over, it has the
server's tools read once (`made`), whether or not a window still waits for them. One at a time in a daemon.

**What is kept where.** In the keyring, under the server's id and the part `PART`: `TOKENS` (the access and the refresh
token, when the first ends, the scopes granted and asked for, the sign-in server they are from with its token and
revocation endpoints, and the client they were given to, its secret with it), `CLIENT` (the secret of an id the person gave, and
the sign-in server it was first used with), and one for each sign-in server Tureen registered with. In the server's row
(`sign_in`, through `keep`), nothing secret: whether somebody is signed in (`STATES`), why it must be done again
(`WHYS`), the site, the address of the server's metadata, and the scopes it last asked for. A server whose row says
nothing of a sign-in is never asked of in the keyring.

**A token goes to its own server.** It is given (`Signer`) to a connection to the address it was got for: one kept for
another address is not used. A renewal first reads where the server now says to sign in: another sign-in server than
the tokens' means they are used no more, there or here. A server whose row sets `Authorization` itself has no signer.

**Renewing.** A token that ends within `SOON_SECONDS` is renewed before it is sent, and one the server refuses (401)
once; however many requests find it so, one renewal is made, on a thread of its own with its own time, so that a request
given up meanwhile does not lose the new refresh token. A renewal refused leaves nothing usable; one that could not be
made (no answer) leaves all as it was."""
import json
import logging
import re
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..keys import CredentialError
from . import oauth
from .client import ClientError, RequestTimedOut, SignInNeeded, asks_you, where_to_sign_in
from .oauth_http import ADDRESS_MOST, SignInFailed, Stop, Unreached, given_up, on_this_computer
from .oauth_listener import DONE, FAILED, TAKEN, WRONG, Listener

log = logging.getLogger(__name__)

# The part of a server's secrets a sign-in's are (`credentials.SIGN_IN`), and their names in it.
PART = 'signIn'
TOKENS, CLIENT, REGISTRATION, CHECK = 'tokens', 'client', 'registration:', 'check'
# Finding everything; the browser; an exchange; how long the browser's page waits to say how it ended.
FIND_SECONDS = 30.0
WAIT_SECONDS = 600.0
EXCHANGE_SECONDS = 10.0
PAGE_SECONDS = 15.0
ASK_SECONDS = 10.0
SOON_SECONDS = 60.0
# How a server's sign-in is, and why it must be done again: it ended, the server signs in elsewhere now, or it asks for
# more rights (its token is still used meanwhile).
SIGNED_OUT, SIGNED_IN, AGAIN = 'signedOut', 'signedIn', 'again'
ENDED, MOVED, RIGHTS = 'ended', 'moved', 'rights'
STATES, WHYS = (SIGNED_OUT, SIGNED_IN, AGAIN), (ENDED, MOVED, RIGHTS)
# A keyring that is not there, as the store says it (`credentials.ABSENT`).
ABSENT = 'absent'


def sets_authorization(server: dict) -> bool:
    """Whether a server's row sets `Authorization` itself: it is then never signed in to."""
    return any(name.lower() == 'authorization' for name in server.get('headers') or {})


def header_words(name: str) -> str:
    """Why a server that is given an `Authorization` header is not signed in to."""
    return _('The server {name} is given an Authorization header: remove that header first, then sign in.').format(name=name)


def signable(server: dict) -> bool:
    """Whether a server's row is one a person may sign in to: reached over HTTP, with no `Authorization` of its own."""
    return server.get('transport', 'http') == 'http' and not sets_authorization(server)


def needed(name: str, state: dict) -> SignInNeeded:
    """What a request fails with that needs a person to sign in."""
    if state.get('state') != AGAIN:
        return SignInNeeded(asks_you(name))
    return SignInNeeded({
        MOVED: _('The server {name} now signs in at another site, so you must sign in to it again.'),
        RIGHTS: _('The server {name} asks for more rights than you gave when you signed in, so you must sign in to it '
                  'again.')}.get(str(state.get('why')), _('Your sign-in to the server {name} has ended, so you must sign '
                                                         'in to it again.')).format(name=name)
                        + ' ' + where_to_sign_in())


# A visible ASCII character as JSON may escape it.
_ESCAPED = re.compile(rb'\\(?:u00([2-7][0-9a-fA-F])|(["\\/]))')


class _Renewal:
    """One renewal under way, which every request that needs it waits for: of `began`, the record the entry then held.
    Once the entry holds another (a new sign-in, a sign-out), how it ends is nothing to it."""

    def __init__(self, began: Optional[dict]):
        self.began = began
        self.done = threading.Event()
        self.error: Optional[ClientError] = None


class _Entry:
    """What is held in memory of one server's sign-in, at one address: `state` as its row keeps it, and the record of
    `TOKENS` once read. All of it under `lock`; `gone` once the server is another or no more. `failed` is how the last
    sign-in failed (its `code` and its `words`, for a person alone), in memory only: a stranger's words are not written
    down, and it goes with the next start, a sign-in, a sign-out, another address and the daemon."""

    def __init__(self, server: dict):
        self.id, self.name, self.url = server['id'], server['name'], server['url']
        self.lock = threading.RLock()
        self.telling = threading.Lock()
        self.state: dict = dict(server.get('sign_in') or {})
        self.record: Optional[dict] = None
        self.read = False
        self.gone = False
        self.failed: Optional[dict] = None
        self.renewing: Optional[_Renewal] = None

    @property
    def used(self) -> bool:
        """Whether its tokens are sent."""
        return not self.gone and (self.state.get('state') == SIGNED_IN
                                  or self.state.get('state') == AGAIN and self.state.get('why') == RIGHTS)


class Signer:
    """One connection's hold on its server's sign-in. `sent` is every token it gave the connection, so that none is
    shown where the server's answer holds it."""

    def __init__(self, owner: 'SignIns', entry: _Entry):
        self.owner, self.entry = owner, entry
        self.sent: list = []

    def _given(self, token: Optional[str]) -> Optional[str]:
        if token is not None and token not in self.sent:
            self.sent = [*self.sent[-7:], token]
        return token

    def token(self, until: float) -> Optional[str]:
        """The token a request is to be sent with, renewed where it ends soon; None where nobody is signed in."""
        return self._given(self.owner.token(self.entry, until))

    def held(self) -> Optional[str]:
        """The token as it is in memory, never read nor renewed."""
        return self.sent[-1] if self.sent and self.entry.used else None

    def refused(self, sent: Optional[str], header: Optional[str], until: float, last: bool) -> Optional[str]:
        """The server answered 401 to a request sent with `sent`: the token to send it once more with. SignInNeeded
        where a person must sign in; None where it asks for no sign-in. `last`: it was sent once more already."""
        return self._given(self.owner.refused(self.entry, sent, self._challenge(header), until, last))

    def more(self, header: Optional[str]) -> Optional[SignInNeeded]:
        """The server answered 403: SignInNeeded where it asks for more rights than the sign-in gave, else None."""
        return self.owner.more(self.entry, self._challenge(header))

    def _challenge(self, header: Optional[str]) -> oauth.Challenge:
        """What a refusal asks, with nothing in it that holds a token: it is kept with the row."""
        found = oauth.challenge_of(header)
        return oauth.Challenge(None if found.metadata is not None and self._holds(found.metadata) else found.metadata,
                               tuple(scope for scope in found.scopes if not self._holds(scope)), found.error)

    def _holds(self, text: str) -> bool:
        return any(token in text for token in self.sent)

    def hidden(self, data: bytes) -> bytes:
        """What a server said, with no token it was sent."""
        for token in self.sent:
            data = data.replace(token.encode('ascii'), b'[token]')
        if b'\\' in data:  # JSON may write a character another way
            plain = _ESCAPED.sub(lambda found: found[2] or bytes([int(found[1], 16)]), data)
            if any(token.encode('ascii') in plain for token in self.sent):
                try:
                    return json.dumps(self._without(json.loads(data))).encode('ascii')
                except (ValueError, RecursionError):
                    return b'[token]'  # no message: nothing of it is used but to be noted
        return data

    def _without(self, value: Any) -> Any:
        """A JSON value, no text or name in it holding a token."""
        if isinstance(value, str):
            for token in self.sent:
                value = value.replace(token, '[token]')
            return value
        if isinstance(value, list):
            return [self._without(each) for each in value]
        if isinstance(value, dict):
            return {self._without(name): self._without(each) for name, each in value.items()}
        return value


class SignIn:
    """One sign-in under way, once `address` is ready for the browser: `site` the sign-in server's name as a person
    reads it, and `scopes` what is asked for."""

    def __init__(self, server: dict):
        self.server_id: str = server['id']
        self.name: str = server['name']
        self.address, self.site = '', ''
        self.scopes: tuple = ()
        self.error: Optional[SignInFailed] = None
        self._stop = Stop()
        self._answered: Optional[dict] = None
        self._came = threading.Event()  # the answer, or that it was given up
        self._ended = threading.Event()  # how it ended is known
        self._closed = threading.Event()  # and its listener is closed
        self._lock = threading.Lock()

    @property
    def done(self) -> bool:
        return self._closed.is_set()

    def give_up(self):
        """End it, at any moment: the listener closes and nothing is kept. Nothing for one that has ended."""
        self._stop.set()
        self._came.set()

    def wait(self, seconds: Optional[float] = None) -> bool:
        """Wait for its end: True once signed in, False where `seconds` passed first. SignInFailed, in words, where it
        failed or was given up."""
        if not self._closed.wait(seconds):
            return False
        if self.error is not None:
            raise SignInFailed(str(self.error), self.error.code)
        return True

    def _take(self, asked: oauth.Asked, fields: dict) -> str:
        """The listener's: an answer came."""
        if not oauth.is_answer(asked, fields):
            return WRONG
        with self._lock:
            if self._answered is not None:
                return WRONG
            self._answered = fields
        self._came.set()
        if not self._ended.wait(PAGE_SECONDS):
            return TAKEN
        return DONE if self.error is None else FAILED


class SignIns:
    """The daemon's sign-ins (see the module). `secrets` is the keyring's store; `keep(id, address, state)` keeps what
    a row keeps of one; `moved(id)` is told each change; `end(id)` ends the server's connection; `asks(server, seconds, stop)`
    connects to a server not asked yet, so that it says how to sign in to it; `made(id)` is told a sign-in that ended well,
    on that sign-in's own thread, once another may begin."""

    def __init__(self, secrets, keep: Optional[Callable[[str, str, dict], None]] = None,
                 moved: Optional[Callable[[str], None]] = None, end: Optional[Callable[[str], Any]] = None,
                 asks: Optional[Callable[[dict, float, Stop], None]] = None, client_id: str = oauth.CLIENT_ID,
                 ports: tuple = oauth.PORTS, wait_seconds: float = WAIT_SECONDS,
                 made: Optional[Callable[[str], None]] = None):
        self.secrets, self.keep, self.moved, self.end, self.asks = secrets, keep, moved, end, asks
        self.made = made
        self.client_id, self.ports, self.wait_seconds = client_id, ports, wait_seconds
        self._lock = threading.Lock()
        self._entries: dict = {}  # server id -> _Entry
        self._current: Optional[SignIn] = None
        self._stop = Stop()

    # What a server's sign-in is.

    def _entry(self, server: dict) -> _Entry:
        with self._lock:
            found = self._entries.get(server['id'])
            if found is None or found.url != server['url']:
                if found is not None:
                    found.gone = True  # what still goes on for the other address keeps nothing
                found = self._entries[server['id']] = _Entry(server)
            found.name = server['name']
            return found

    def signer(self, server: dict) -> Optional[Signer]:
        """What signs a connection's requests to `server`, None for one that is never signed in to."""
        if not signable(server):
            return None
        return Signer(self, self._entry(server))

    def state(self, server: dict) -> Optional[dict]:
        """How a server's sign-in is, for a window, from memory and its row alone: `state` (one of `STATES`; None where
        it never asked for one), `why` with `AGAIN`, `site` where it is known, `waiting`, whether one is under way, and
        `failed` where the last one failed (`_Entry`). None for a server that is never signed in to. It waits for no
        keyring, and a row read before its server changed changes nothing here."""
        if not signable(server):
            return None
        with self._lock:
            waiting = self._current is not None and self._current.server_id == server['id']
            entry = self._entries.get(server['id'])
        # Not under the entry's lock, which is held while the keyring is asked: both are replaced, never changed.
        known = entry is not None and entry.url == server['url']
        kept = entry.state if entry is not None and known else server.get('sign_in') or {}
        failed = entry.failed if entry is not None and known else None
        return {'state': None, 'waiting': waiting, **{key: kept[key] for key in ('state', 'why', 'site') if kept.get(key)},
                **({'failed': dict(failed)} if failed is not None and not waiting else {})}

    def _set(self, entry: _Entry, **changes):
        """Change what is kept of an entry's sign-in (None takes a member away); told by `_told`, outside its lock."""
        entry.state = {key: value for key, value in dict(entry.state, **changes).items() if value}

    def _keep_state(self, entry: _Entry):
        """Keep an entry's state with its row, as it now is."""
        with entry.telling:
            with entry.lock:
                state, gone = dict(entry.state), entry.gone
            if gone:
                return
            if self.keep is not None:
                try:
                    self.keep(entry.id, entry.url, state)
                except Exception:
                    log.exception('How the sign-in to the server %s is could not be kept', entry.name)

    def _told(self, entry: _Entry):
        """Keep an entry's state, and tell the change."""
        self._keep_state(entry)
        if self.moved is not None:
            self.moved(entry.id)

    # The keyring.

    def _load(self, server_id: str, name: str) -> Optional[dict]:
        """A record of the keyring's; None for none, or one that cannot be read. CredentialError as the store's."""
        if self.secrets is None:
            raise CredentialError('No keyring')
        kept = self.secrets.server_secret(server_id, PART, name)
        try:
            found = json.loads(kept) if kept else None
        except ValueError:
            return None
        return found if isinstance(found, dict) else None

    def _save(self, server_id: str, name: str, record: dict):
        if self.secrets is None:
            raise CredentialError('No keyring')
        self.secrets.save_server_secret(server_id, PART, name, json.dumps(record, separators=(',', ':')))

    def _forgotten(self, server_id: str, name: str):
        try:
            self.secrets.clear_server_secrets(server_id, PART, name)
        except CredentialError:
            log.warning('The keyring kept a part of the sign-in to the server %s', server_id)

    @property
    def _absent(self) -> bool:
        return self.secrets is None or getattr(self.secrets, 'keyring', None) == ABSENT

    def _keyring_fails(self) -> SignInFailed:
        if self._absent:
            return SignInFailed(_('No keyring could be reached, and a sign-in is kept nowhere else, so you cannot sign '
                                  'in to a server.'), SignInFailed.NO_KEYRING)
        return SignInFailed(_('The keyring is locked, and a sign-in is kept nowhere else: unlock it and try again.'),
                            SignInFailed.LOCKED)

    def _record(self, entry: _Entry) -> dict:
        """The tokens' record, read once; empty where there is none for this address. Under the entry's lock.
        ClientError, in words, where the keyring cannot be read."""
        if not entry.read:
            try:
                found = self._load(entry.id, TOKENS)
            except CredentialError:
                raise ClientError((_('No keyring could be reached, so the sign-in to the server {name} could not be read.')
                                   if self._absent else
                                   _('The keyring is locked, so the sign-in to the server {name} could not be read.'))
                                  .format(name=entry.name)) from None
            entry.record, entry.read = found, True
        record = entry.record or {}
        return record if record.get('url') == entry.url else {}

    # A connection's requests.

    def token(self, entry: _Entry, until: float) -> Optional[str]:
        with entry.lock:
            if not entry.used:
                return None
            record = self._record(entry)
            access, ends = record.get('access'), record.get('ends')
            # With nothing to renew it with, it is used to its last second.
            soon = SOON_SECONDS if record.get('refresh') is not None else 0.0
            if access is not None and (ends is None or ends - time.time() > soon):
                return access
        return self._renewed(entry, access, None, until)

    def _renewed(self, entry: _Entry, sent: Optional[str], metadata: Optional[str], until: float) -> str:
        """The token in place of `sent`, by one renewal however many ask. SignInNeeded where there is no renewing."""
        with entry.lock:
            if not entry.used:
                raise needed(entry.name, entry.state)
            access = self._record(entry).get('access')
            if access is not None and access != sent:
                return access  # another request renewed it
            job = entry.renewing
            if job is None or job.began is not entry.record:
                job = entry.renewing = _Renewal(entry.record)
                threading.Thread(target=self._renew, args=(entry, job, dict(self._record(entry)), metadata),
                                 name='TureenMcpRenewal', daemon=True).start()
        if not job.done.wait(max(0.0, until - time.monotonic())):
            raise RequestTimedOut(self._not_renewed(entry.name, _('no answer in time')))
        if job.error is not None:
            raise type(job.error)(str(job.error))
        with entry.lock:
            access = self._record(entry).get('access') if entry.used else None
        if access is None:
            raise needed(entry.name, entry.state)
        return access

    @staticmethod
    def _not_renewed(name: str, reason: str) -> str:
        return _('Your sign-in to the server {name} could not be renewed: {reason}.').format(name=name, reason=reason)

    def _renew(self, entry: _Entry, job: _Renewal, record: dict, metadata: Optional[str]):
        why: Optional[str] = None
        try:
            why = self._renew_now(entry, job, record, metadata)
        except SignInFailed as error:
            # Words a model may read: never the sign-in server's own.
            reason = str(error).rstrip('.') if isinstance(error, Unreached) else \
                _('the sign-in server gave an answer Tureen does not take')
            job.error = ClientError(self._not_renewed(entry.name, reason))
        except Exception as error:  # never with what it held
            log.error('The sign-in to the server %s could not be renewed: %s', entry.name, type(error).__name__)
            job.error = ClientError(self._not_renewed(entry.name, _('an error')))
        with entry.lock:
            if entry.renewing is job:
                entry.renewing = None
            told = False
            if entry.record is not job.began:
                job.error = None  # the requests go on with what the entry holds now
            elif why is not None and entry.used:
                job.error, told = self._drop(entry, why), True
        if told:
            self._told(entry)
        job.done.set()

    def _renew_now(self, entry: _Entry, job: _Renewal, record: dict, metadata: Optional[str]) -> Optional[str]:
        """Renew a record's tokens and keep the new ones where the entry still holds that record; why (`WHYS`) where a person must sign in instead."""
        local, until = on_this_computer(entry.url), time.monotonic() + FIND_SECONDS
        if record.get('access') is None:
            return ENDED
        try:
            now = oauth.resource_of(entry.url, entry.name, metadata or record.get('metadata'), until, self._stop)
        except SignInFailed:
            now = None  # it cannot be read now: the tokens still go to their own sign-in server alone
        if now is not None and record['issuer'] not in now.issuers:
            return MOVED
        if record.get('refresh') is None:
            return ENDED
        client = oauth.Client(**record['client'])
        try:
            tokens = oauth.renew(record['site'], record['tokenEndpoint'], client, record['resource'], record['refresh'],
                                 local, until, self._stop)
        except oauth.Refusal as error:
            log.info('The sign-in to the server %s was not renewed: %s', entry.name, error.error or 'an error')
            if error.error == 'invalid_client' and entry.record is job.began:
                self._forgotten(entry.id, REGISTRATION + record['issuer'])
            return ENDED
        made = dict(record, access=tokens.access, refresh=tokens.refresh or record['refresh'], ends=tokens.ends,
                    scopes=list(tokens.scopes if tokens.scopes is not None else record['scopes']))
        with entry.lock:
            if not entry.used or entry.record is not job.began:
                return None
            entry.record = made
            try:
                self._save(entry.id, TOKENS, made)
            except CredentialError:
                log.warning('The keyring did not take the renewed sign-in to the server %s; it is held until Tureen '
                            'stops', entry.name)
        return None

    def _drop(self, entry: _Entry, why: str) -> SignInNeeded:
        """Leave nothing usable of a sign-in that ended: only what was asked for, for the next. Under its lock."""
        record = entry.record or {}
        entry.record = {'url': entry.url, 'asked': record.get('asked') or []}
        entry.read = True
        try:
            self._save(entry.id, TOKENS, entry.record)
        except CredentialError:
            log.warning('The keyring kept the ended sign-in to the server %s', entry.name)
        self._set(entry, state=AGAIN, why=why)
        return needed(entry.name, entry.state)

    def refused(self, entry: _Entry, sent: Optional[str], challenge: oauth.Challenge, until: float,
                last: bool) -> Optional[str]:
        with entry.lock:
            if entry.gone:
                return None
            before = dict(entry.state)
            if challenge.metadata is not None and len(challenge.metadata) <= ADDRESS_MOST:
                self._set(entry, metadata=challenge.metadata)
            if challenge.scopes and entry.state.get('why') != RIGHTS:
                self._set(entry, scopes=list(challenge.scopes))
            again = entry.used and not last
            if entry.used and last and self._record(entry).get('access') == sent:
                self._drop(entry, ENDED)  # a token just renewed is refused too
            elif not entry.state.get('state') and challenge.metadata is not None:
                self._set(entry, state=SIGNED_OUT)
            changed = entry.state != before
            error = needed(entry.name, entry.state) if entry.state.get('state') else None
        if changed:
            self._told(entry)
        if again:
            return self._renewed(entry, sent, challenge.metadata, until)
        if error is not None:
            raise error
        return None

    def more(self, entry: _Entry, challenge: oauth.Challenge) -> Optional[SignInNeeded]:
        with entry.lock:
            if challenge.error != 'insufficient_scope' or not entry.used:
                return None
            before = dict(entry.state)
            # The scopes of every operation refused since, for the one sign-in that is to come.
            asked = entry.state.get('scopes') or [] if entry.state.get('why') == RIGHTS else []
            self._set(entry, state=AGAIN, why=RIGHTS,
                      scopes=list(oauth.scopes_of([*asked, *challenge.scopes])))
            changed = entry.state != before
        if changed:
            self._told(entry)
        return needed(entry.name, {'state': AGAIN, 'why': RIGHTS})

    # A person's.

    def start(self, server: dict, opener: Optional[Callable[[str], Any]] = None) -> SignIn:
        """Begin a sign-in to `server` (its row), for a person who asked for it: the `SignIn`, once its address is ready,
        `opener` then called with that address where it is given. It takes `FIND_SECONDS` at most, and may be given up
        meanwhile (`give_up`). SignInFailed, in words and by its `code`, where it cannot begin."""
        attempt = SignIn(server)
        with self._lock:
            self._stop.check()
            if self._current is not None:
                busy = SignInFailed(_('Another sign-in is under way: finish it in the browser, or give it up.'),
                                    SignInFailed.BUSY)
                busy.other = self._current.name
                raise busy
            self._current = attempt
        listener: Optional[Listener] = None
        entry: Optional[_Entry] = None
        try:
            if signable(server):
                entry = self._entry(server)
                entry.failed = None
            work = self._prepared(server, entry, attempt)
            assert entry is not None
            asked, listener = work.asked, work.listener
            assert asked is not None
            attempt._stop.check()
            attempt.address, attempt.site, attempt.scopes = asked.address, work.server.site, asked.scopes
            threading.Thread(target=self._finish, args=(entry, attempt, work), name='TureenMcpSignIn',
                             daemon=True).start()
        except BaseException as error:
            if listener is not None:
                listener.close()
            attempt.error = error if isinstance(error, SignInFailed) else given_up()
            if entry is not None and isinstance(error, SignInFailed):
                self._failed(entry, error)
            self._over(attempt)
            if self.moved is not None:
                self.moved(server['id'])
            raise
        if self.moved is not None:
            self.moved(entry.id)
        if opener is not None:
            try:
                opener(attempt.address)
            except BaseException:
                attempt.give_up()
                raise
        return attempt

    @staticmethod
    def _failed(entry: _Entry, error: SignInFailed):
        entry.failed = {'code': error.code, 'words': str(error)}

    def _over(self, attempt: SignIn):
        with self._lock:
            if self._current is attempt:
                self._current = None
        attempt._ended.set()
        attempt._closed.set()

    def _prepared(self, server: dict, entry: Optional[_Entry], attempt: SignIn) -> '_Work':
        stop, until = attempt._stop, time.monotonic() + FIND_SECONDS
        if server.get('transport', 'http') != 'http':
            raise SignInFailed(_('Only a server reached over HTTP can be signed in to.'), SignInFailed.HTTP_ONLY)
        if sets_authorization(server):
            raise SignInFailed(header_words(server['name']), SignInFailed.HEADER)
        try:  # whether the keyring keeps what it is given, asked before anybody signs in
            self._save(server['id'], CHECK, {})
            self.secrets.clear_server_secrets(server['id'], PART, CHECK)
        except CredentialError:
            raise self._keyring_fails() from None
        assert entry is not None
        with entry.lock:
            known = bool(entry.state.get('state'))
        if not known and self.asks is not None:
            self.asks(server, min(ASK_SECONDS, until - time.monotonic()), stop)  # its refusal says how, where it does
            stop.check()
        with entry.lock:
            state = dict(entry.state)
        local = on_this_computer(entry.url)
        resource = oauth.resource_of(entry.url, entry.name, state.get('metadata'), until, stop)
        found = oauth.issuer_of(resource.issuers[0], local, until, stop)
        client, kept = self._client(server, found, local, until, stop)
        scopes = list(state.get('scopes') or resource.scopes)
        if state.get('why') == RIGHTS:
            with entry.lock:
                try:
                    scopes = [*(self._record(entry).get('asked') or []), *scopes]
                except ClientError:
                    raise self._keyring_fails() from None
        if oauth.OFFLINE in found.scopes:
            scopes.append(oauth.OFFLINE)
        work = _Work(resource, found, client, kept, bool(server.get('client_id')), local)
        # The port is needed for the address, and an answer is judged by what was asked: none comes before both are.
        listener = Listener(self.ports, lambda fields: attempt._take(work.asked, fields) if work.asked else WRONG)
        try:
            work.listener = listener
            work.asked = oauth.ask(found, client, resource.resource, oauth.scopes_of(scopes), listener.port)
        except BaseException:
            listener.close()
            raise
        return work

    def _client(self, server: dict, found: oauth.Issuer, local: bool, until: float, stop: Stop) -> tuple:
        """Who Tureen is at a sign-in server, in the specification's order: the id the person gave for this server,
        the client document, a registration of its own (one kept is used again); (the client, whether it is a
        registration kept from before)."""
        given = server.get('client_id')
        try:
            if given:
                record = self._load(server['id'], CLIENT) or {}
                bound = record.get('issuer') if record.get('id') == given else None
                if bound is not None and bound != found.issuer:
                    raise SignInFailed(_('The client id kept for the server {name} is for another sign-in server than '
                                         '{site}: enter the one {site} gave you.')
                                       .format(name=server['name'], site=found.site), SignInFailed.ANOTHER_ISSUER)
                secret = record.get('secret') if record.get('id') == given else None
                return oauth.Client(given, oauth.secret_method(found.methods) if secret else oauth.NONE, secret), False
            if found.documents:
                return oauth.Client(self.client_id), False
            if found.registration is None:
                raise SignInFailed(_('{site} takes no program it does not know: enter a client id for the server '
                                     '{name}, which {site} gives you.').format(name=server['name'], site=found.site),
                                   SignInFailed.NO_CLIENT)
            name, ways = REGISTRATION + found.issuer, list(self.ports)
            record = self._load(server['id'], name) or {}
            if record.get('ports') == ways and (record.get('ends') is None or record['ends'] > time.time()):
                return oauth.Client(**record['client']), True
            client, ends = oauth.register(found, self.ports, local, until, stop)
            self._save(server['id'], name, {'client': vars(client), 'ends': ends, 'ports': ways})
            return client, False
        except CredentialError:
            raise self._keyring_fails() from None

    def _finish(self, entry: _Entry, attempt: SignIn, work: '_Work'):
        """A sign-in's own thread: its answer waited for, exchanged and kept."""
        assert work.asked is not None and work.listener is not None
        kept = False
        try:
            if not attempt._came.wait(self.wait_seconds):
                raise SignInFailed(_('Nobody finished the sign-in within {minutes} minutes, so it was given up.')
                                   .format(minutes=f'{self.wait_seconds / 60:g}'), SignInFailed.LATE)
            attempt._stop.check()
            code = oauth.code_of(work.server, work.asked, attempt._answered or {})
            tokens = oauth.exchange(work.server, work.client, work.resource.resource, work.asked, code, work.local,
                                    time.monotonic() + EXCHANGE_SECONDS, attempt._stop)
            self._keep_tokens(entry, attempt, work, tokens)
            kept = True
        except SignInFailed as error:
            attempt.error = error
            if work.kept and (attempt._answered is None or isinstance(error, oauth.Refusal)
                              and error.error == 'invalid_client'):
                # The sign-in server may have forgotten the registration, and tells only the browser: made anew next time.
                self._forgotten(entry.id, REGISTRATION + work.server.issuer)
        except Exception as error:  # never with what it held
            log.error('The sign-in to the server %s failed: %s', entry.name, type(error).__name__)
            attempt.error = SignInFailed(_('The sign-in failed for a reason Tureen does not know.'),
                                         SignInFailed.NOT_TAKEN)
        finally:
            attempt._ended.set()  # the browser's page says which
            work.listener.close()
            if attempt.error is not None:
                self._failed(entry, attempt.error)
            if kept:
                self._keep_state(entry)
                if self.end is not None:
                    self.end(entry.id)
            self._over(attempt)
            if self.moved is not None:
                self.moved(entry.id)
        if kept and self.made is not None:
            self.made(entry.id)

    def _keep_tokens(self, entry: _Entry, attempt: SignIn, work: '_Work', tokens: oauth.Tokens):
        assert work.asked is not None
        asked = list(work.asked.scopes)
        record = {'url': entry.url, 'access': tokens.access, 'refresh': tokens.refresh, 'ends': tokens.ends,
                  'scopes': list(tokens.scopes) if tokens.scopes is not None else asked, 'asked': asked,
                  'resource': work.resource.resource, 'issuer': work.server.issuer, 'site': work.server.site,
                  'tokenEndpoint': work.server.token, 'revocation': work.server.revocation,
                  'metadata': entry.state.get('metadata'), 'client': vars(work.client)}
        with entry.lock:
            if entry.gone:
                raise given_up()  # the server is another now, or no more
            attempt._stop.check()
            try:
                self._save(entry.id, TOKENS, record)
                if work.given:
                    self._save(entry.id, CLIENT, {'id': work.client.id, 'secret': work.client.secret,
                                                  'issuer': work.server.issuer})
            except CredentialError:
                raise self._keyring_fails() from None
            entry.record, entry.read = record, True
            self._set(entry, state=SIGNED_IN, why=None, site=work.server.site, scopes=None)

    def give_up(self, server_id: Optional[str] = None) -> bool:
        """Give up the sign-in under way, or the one to that server alone; whether there was one."""
        with self._lock:
            found = self._current
        if found is None or server_id is not None and found.server_id != server_id:
            return False
        found.give_up()
        return True

    def sign_out(self, server: dict) -> bool:
        """Forget the sign-in to `server`, its registrations kept, end its connection, and take the tokens back at its
        sign-in server where that one lets it; whether it said so. SignInFailed where the keyring does not let go."""
        entry = self._entry(server)
        with entry.lock:
            try:
                record = self._record(entry)
                self.secrets.clear_server_secrets(entry.id, PART, TOKENS)
            except (ClientError, CredentialError):
                raise self._keyring_fails() from None
            entry.record, entry.read, entry.failed = None, True, None
            self._set(entry, state=SIGNED_OUT, why=None, scopes=None)
        if self.end is not None:
            self.end(entry.id)
        self._told(entry)
        return self._taken_back(entry, record)

    def _taken_back(self, entry: _Entry, record: dict) -> bool:
        endpoint, until = record.get('revocation'), time.monotonic() + EXCHANGE_SECONDS
        if endpoint is None or record.get('access') is None:
            return False
        try:
            client, local = oauth.Client(**record['client']), on_this_computer(entry.url)
            return all([oauth.revoke(endpoint, client, record[name], f'{name}_token', local, until, self._stop)
                        for name in ('refresh', 'access') if record.get(name) is not None])
        except SignInFailed:
            return False

    def forget(self, server_id: str):
        """The server is another now, or no more: what is in memory of its sign-in goes, and one under way ends. The
        keyring's is the caller's to clear, after this."""
        with self._lock:
            entry = self._entries.pop(server_id, None)
        if entry is not None:
            with entry.lock:
                entry.gone, entry.record = True, None
        self.give_up(server_id)

    def close(self):
        """The daemon stops: the sign-in under way is given up, and none begins."""
        self._stop.set()
        self.give_up()


class _Work:
    """What a sign-in goes on with once the browser answers."""

    def __init__(self, resource: oauth.Resource, server: oauth.Issuer, client: oauth.Client, kept: bool, given: bool,
                 local: bool):
        self.resource, self.server, self.client = resource, server, client
        self.kept, self.given, self.local = kept, given, local  # a registration from before; an id the person gave
        self.asked: Optional[oauth.Asked] = None
        self.listener: Optional[Listener] = None
