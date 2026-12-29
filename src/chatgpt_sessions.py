"""The daemon's ChatGPT sessions. Only an explicit sign-in opens a listener (WP-386)."""
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from gi.repository import Gio

from . import chatgpt_oauth as oauth
from .chatgpt_oauth import Failed, Tokens
from .chatgpt_reasons import ENDING, HOST_DELETED, SIGNED_IN, SIGNED_OUT
from .chatgpt_records import ASKING, UNASKED, Records, Registration
from .chatgpt_sign_in import Attempt, SignIns
from .mcp.oauth_http import Stop


@dataclass(frozen=True)
class State:
    label: str
    status: str
    plan: bool
    generation: int
    ask: bool = True  # whether the person is asked before each use, where plan use is granted
    after_close: bool = False  # whether a run not asked about may go on using it after its window closes


@dataclass
class Learned:
    """What the requests of one sign-in have shown, kept in memory only."""
    generation: int
    models: dict[str, float] = field(default_factory=dict)  # each model the account offers: when that was last seen
    cache_key: bool = True  # False once the plan has refused the field


class Sessions:
    """One entry per saved ChatGPT host, one browser attempt for the whole daemon."""

    def __init__(self, folder: Path, keys, host_of: Callable):
        self._folder, self._keys, self._host_of = folder, keys, host_of
        self.changed: Callable = lambda host: None
        # Told, with the reason, as a sign-in ends or becomes another: what was opened with it is closed (`chatgpt_lines`).
        self.ended: Callable = lambda host, why: None
        self._signs = SignIns(folder)
        self._lock = threading.Lock()
        self._closed = False
        self._entries: dict[str, _Entry] = {}

    def _entry(self, host: str) -> '_Entry':
        with self._lock:
            if self._closed:
                raise Failed('cancelled')
            row = self._host_of(host)
            if not row or row['provider'] != 'chatgpt':
                raise Failed('host')
            if host not in self._entries:
                self._entries[host] = _Entry(Records(self._folder, self._keys, host), lambda why: self.ended(host, why))
            return self._entries[host]

    def start(self, host: str, consent: bool = False, generation: int | None = None) -> 'SignIn':
        entry = self._entry(host)
        with entry.held():
            saved = entry.records.read()
            entry.records.probe()
            with entry.lock:
                entry.check(generation=generation)
                if entry.waiting():
                    raise Failed('busy')
                attempt = self._signs.start(saved.client_id, saved.subject, consent)
                entry.pending = SignIn(entry, attempt)
                return entry.pending

    def state(self, host: str, allowed: Callable | None = None) -> State:
        """Explicit status read on a worker. No credential is returned."""
        entry = self._entry(host)
        with entry.lock:
            status = entry.records.state
            if entry.ending or status == 'cleanup':
                return entry.state('cleanup')
            if entry.waiting():
                return entry.state('waiting')
        try:
            with entry.held():
                if allowed is not None and not allowed():
                    raise Failed('cancelled')
                saved = entry.records.read()
                with entry.lock:
                    entry.check()
                    return entry.state(entry.records.state, saved.tokens)
        except Failed as error:
            return entry.state(error.code)

    def generation(self, host: str) -> int:
        """For caches and queued requests. Does not ask the keyring."""
        return self._entry(host).generation

    def snapshot(self, host: str) -> State:
        """A local label and marker for the window. Never read credentials here."""
        entry = self._entry(host)
        with entry.lock:
            status = 'waiting' if entry.waiting() else entry.records.state
            if status == 'reconnect' and entry.renewing:
                status = 'signedIn'  # the marker is for a crash; a renewal that fails for good tells the window itself
            if entry.ending:
                status = 'cleanup'
            if status == 'signedIn' and entry.plan is None:
                status = 'unchecked'
            return entry.shown(status)

    def connected(self, host: str, generation: int) -> bool:
        """Preflight without looking up a token. The grant itself is checked at send time."""
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            return entry.granted()

    def choose(self, host: str, generation: int, ask: bool | None = None, after_close: bool | None = None) -> None:
        """What the person chose of the plan's use in Manage Hosts, kept with this sign-in. Asks no keyring."""
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            if not entry.granted():
                raise Failed('planOff')
            before = entry.records.choice or ASKING
            entry.records.choose((before[0] if ask is None else ask, before[1] if after_close is None else after_close))

    def history_tag(self, host: str, generation: int) -> str:
        """Local to this sign-in, stable across a restart and ordinary token rotation. Grants no access."""
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            return entry.records.history_tag

    def learned(self, host: str, generation: int) -> Learned:
        """Another account or a changed grant begins with nothing. A late request writes to what was dropped."""
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            if entry.learned.generation != generation:
                entry.learned = Learned(generation)
            return entry.learned

    def usage_paused(self, host: str, generation: int) -> bool:
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            return entry.limited == generation

    def usage_limit(self, host: str, generation: int, *, reviewed: bool = False) -> None:
        """Pause this session until the person chooses to retry after reviewing usage."""
        entry = self._entry(host)
        with entry.lock:
            entry.check(generation=generation)
            entry.limited = None if reviewed else generation
        self.changed(host)

    @contextmanager
    def authorization(self, host: str, cancellable: Gio.Cancellable, generation: int,
                      check: Callable | None = None) -> Iterator[str]:
        """Hold the request cancellable from the last check through the end of the response."""
        entry = self._entry(host)
        with entry.held(cancellable, generation):
            if check is not None:
                check()  # the operation may have ended while waiting for another renewal
            saved = entry.records.read()
            with entry.lock:
                entry.check(cancellable, generation)
                if entry.records.state != 'signedIn' or saved.tokens is None:
                    raise Failed(entry.records.state)
                granted = saved.tokens.plan
                if not granted:
                    entry.remember(False)
            if not granted:
                self.changed(host)  # what was remembered of the grant said otherwise
                raise Failed('planOff')
            if check is not None:
                check()
            try:
                tokens = entry.current(saved, saved.tokens)
            finally:
                if generation != entry.generation:
                    self.ended(host, SIGNED_IN)
                    self.changed(host)
            with entry.lock:
                entry.check(cancellable, generation)
                if not tokens.plan:
                    raise Failed('planOff')
                if time.time() >= tokens.received_at + tokens.expires_in:
                    raise Failed('expired')
                entry.active.add(cancellable)
        try:
            yield tokens.access_token
        finally:
            with entry.lock:
                entry.active.discard(cancellable)

    def sign_out(self, host: str, generation: int | None = None) -> bool:
        """True if remote revocation was confirmed. Local cleanup failure raises and can be retried."""
        return self._entry(host).end(False, generation)

    def delete(self, host: str) -> bool:
        """Keep the entry disabled through removal of the host row."""
        return self._entry(host).end(True)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            entries = list(self._entries.values())
        self._signs.close()
        for entry in entries:
            entry.close()


class SignIn:
    """Hand the address to the browser and finish on a worker. A late result cannot commit."""

    def __init__(self, entry: '_Entry', attempt: Attempt):
        self._entry, self._attempt = entry, attempt
        self.address = attempt.address
        self.welcome = False
        self.finishing = False

    def pending(self) -> bool:
        with self._entry.lock:
            return self._entry.pending is self

    def cancel(self) -> None:
        with self._entry.lock:
            if self._entry.pending is self:
                self._entry.pending = None
        self._attempt.cancel()

    def _check(self) -> None:
        self._entry.check()
        if self._entry.pending is not self:
            raise Failed('cancelled')

    def _stage(self, client: str) -> None:
        entry = self._entry
        with entry.held():
            with entry.lock:
                self._check()
            entry.records.save(entry.records.slot, Registration(client_id=client))
            with entry.lock:
                self._check()
                entry.records.mark('pending')

    def finish(self) -> State:
        entry = self._entry
        records = entry.records
        with entry.lock:
            self._check()
            if self.finishing:
                raise Failed('busy')
            self.finishing = True
        try:
            verified = self._attempt.finish(self._stage)
            with entry.held():
                with entry.lock:
                    self._check()
                saved = Registration(verified.issuer, verified.subject, verified.client_id, verified.tokens)
                slot = records.other
                try:
                    records.save(slot, saved)
                    with entry.lock:
                        self._check()
                        # Commit, but keep use disabled until the previous slot has been removed.
                        records.mark('cleanup', slot, new_history=True)
                        entry.generation += 1
                        active = list(entry.active)
                except Failed:
                    try:
                        records.clear(slot)
                    except Failed:
                        with entry.lock:
                            entry.disable()
                    raise
                entry.over(SIGNED_IN)
                for request in active:
                    request.cancel()
                try:
                    records.clear(records.other)
                    with entry.lock:
                        if entry.ending or entry.closed:
                            return entry.state('cleanup')
                        self.welcome = verified.tokens.plan and not records.welcomed
                        records.welcomed |= self.welcome
                        records.grant(verified.tokens.plan, UNASKED)
                        records.mark('signedIn')
                        return entry.state('signedIn', verified.tokens)
                except Failed:
                    return entry.state('cleanup')
        finally:
            with entry.lock:
                if entry.pending is self:
                    entry.pending = None


class _Entry:
    """The lane serializes keyring changes and renewal. The short lock lets sign-out disable use during either."""

    def __init__(self, records: Records, over: Callable):
        self.records = records
        self.over = over  # `Sessions.ended` of this host, called with the reason and without `lock`
        self.lock = threading.Lock()
        self.lane = threading.Lock()
        self.stop = Stop()
        self.pending: SignIn | None = None
        self.active: set[Gio.Cancellable] = set()
        self.generation = 0
        # Only a successful sign-in or explicit status read can establish this. The marker remembers a grant.
        self.plan: bool | None = records.plan or None
        self.renewing = False
        self.limited: int | None = None
        self.learned = Learned(0)
        self.ending = self.deleted = self.closed = False

    def waiting(self) -> bool:
        return self.pending is not None and (self.pending.finishing or not self.pending._attempt.ended)

    def state(self, status: str, tokens: Tokens | None = None) -> State:
        if status == 'signedIn':
            self.remember(bool(tokens and tokens.plan))
        return self.shown(status)

    def shown(self, status: str) -> State:
        return State(self.records.label, status, status == 'signedIn' and bool(self.plan), self.generation,
                     *(self.records.choice or ASKING))

    def granted(self) -> bool:
        return bool(self.plan) and (self.records.state == 'signedIn' or self.renewing)

    def remember(self, plan: bool) -> None:
        """What the tokens say of plan use, for the window after a restart too. It permits nothing by itself. A grant found
        here is no new sign-in: with no choice kept, Tureen asks."""
        self.plan = plan
        before = self.records.plan, self.records.choice
        self.records.grant(plan)
        if (self.records.plan, self.records.choice) != before:
            try:
                self.records.mark(self.records.state)
            except Failed:
                pass  # looked at again after a restart

    def check(self, cancel=None, generation=None) -> None:
        if self.closed or self.deleted or self.ending or cancel is not None and cancel.is_cancelled() or \
                generation is not None and generation != self.generation:
            raise Failed('cancelled')
        if self.records.state == 'cleanup':
            raise Failed('cleanup')

    @contextmanager
    def held(self, cancel=None, generation=None) -> Iterator[None]:
        until = time.monotonic() + 30
        while time.monotonic() < until:
            with self.lock:
                self.check(cancel, generation)
            if self.lane.acquire(timeout=.05):
                try:
                    with self.lock:
                        self.check(cancel, generation)
                    yield
                finally:
                    self.lane.release()
                return
        raise Failed('timeout')

    def current(self, saved: Registration, old: Tokens) -> Tokens:
        now = time.time()
        expiry = old.received_at + old.expires_in
        if now < expiry - min(60, old.expires_in / 4) or now < (old.earliest_refresh_at or 0):
            return old
        if not old.refresh_token and now < expiry:
            return old
        with self.lock:
            self.check()
            self.records.mark('reconnect')
            self.renewing = True
        try:
            return self._renew(saved, old)
        finally:
            with self.lock:
                self.renewing = False

    def _renew(self, saved: Registration, old: Tokens) -> Tokens:
        try:
            if not old.refresh_token:
                raise Failed('invalidGrant')
            fresh = oauth.renew(saved.client_id, old, self.stop)
        except Failed as error:
            if error.code in ('invalidGrant', 'invalidClient', 'reconnect'):
                with self.lock:
                    self.generation += 1
                    if not self.ending and error.code == 'invalidClient':
                        self.records.mark('invalidClient')
                self.records.save(self.records.slot, saved.without_tokens())
            else:
                with self.lock:
                    self.check()
                    self.records.mark('signedIn')
            raise
        try:
            # Even if the initiating request was cancelled, the old refresh token has been spent.
            self.records.save(self.records.slot, Registration(saved.issuer, saved.subject, saved.client_id, fresh))
            with self.lock:
                self.check()
                self.records.grant(fresh.plan)
                self.records.mark('signedIn', new_history=fresh.scopes != old.scopes)
                self.plan = fresh.plan
                if fresh.scopes != old.scopes:
                    self.generation += 1
            return fresh
        except Failed:
            with self.lock:
                self.generation += 1
            raise Failed('reconnect') from None

    def _cancel(self, why: str) -> None:
        with self.lock:
            pending, active = self.pending, list(self.active)
        if pending:
            pending.cancel()
        self.over(why)  # first, so that a connection in use knows why its reply is cancelled
        for request in active:
            request.cancel()

    def close(self) -> None:
        with self.lock:
            self.closed = True
        self.stop.set()
        self._cancel(ENDING)

    def disable(self) -> None:
        self.records.state = 'cleanup'
        self.records.mark('cleanup')

    def end(self, delete: bool, generation: int | None = None) -> bool:
        records = self.records
        with self.lock:
            if generation is not None and generation != self.generation:
                raise Failed('cancelled')
            if self.ending or self.closed:
                raise Failed('busy')
            self.ending = True
            self.generation += 1
        try:
            try:
                with self.lock:
                    records.choice = None
                    self.disable()
            finally:
                self._cancel(HOST_DELETED if delete else SIGNED_OUT)
            if not self.lane.acquire(timeout=30):
                raise Failed('cleanup')
            try:
                saved = records.read()
                confirmed = False
                if saved.tokens and saved.tokens.refresh_token:
                    confirmed = oauth.revoke(saved.client_id, saved.tokens.refresh_token, self.stop)
                records.clear('probe')
                records.clear(records.other)
                if delete:
                    records.clear(records.slot)
                    records.path.unlink(missing_ok=True)
                    self.deleted = True
                else:
                    if saved.tokens:
                        records.save(records.slot, saved.without_tokens())
                    records.mark('out')
                return confirmed
            finally:
                self.lane.release()
        except (Failed, OSError):
            raise Failed('cleanup') from None
        finally:
            with self.lock:
                self.ending = False
