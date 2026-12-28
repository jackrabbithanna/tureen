"""ChatGPT registrations in libsecret. Only a slot selector, history tag, recovery state, whether plan use was granted
and what the person chose of it live on disk (WP-386, WP-409)."""
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from gi.repository import Gio

from . import chatgpt_oauth as oauth
from .chatgpt_oauth import Failed, Tokens
from .credentials import ABSENT, CredentialError

STATES = ('out', 'pending', 'signedIn', 'reconnect', 'invalidClient', 'cleanup')
SLOTS = ('a', 'b')
READ = 64  # all that builds before 2026-12-28 read of a marker; they refuse one with a word they do not know
# What the person chose in Manage Hosts: whether Tureen asks before each use of the plan, and whether a run that was not
# asked about goes on using it after its window closes. `plan` with nothing after it is a sign-in made before there was
# a choice, whose person was told that Tureen asks.
ASKING = (True, False)
UNASKED = (False, False)  # what a new sign-in starts with
CHOICES = {'ask': ASKING, 'ask after': (True, True), 'unasked': UNASKED, 'unasked after': (False, True)}


@dataclass(frozen=True, repr=False)
class Registration:
    issuer: str = oauth.ISSUER
    subject: str = ''
    client_id: str = ''
    tokens: Tokens | None = None

    def without_tokens(self) -> 'Registration':
        return replace(self, tokens=None)


def _decode(value: str) -> Registration:
    try:
        if len(value) > 512 * 1024:
            raise ValueError
        data = json.loads(value)
        if data['issuer'] != oauth.ISSUER or not oauth.issued(data['client_id']) or \
                not re.fullmatch('[!-~]{0,255}', data['subject']):
            raise ValueError
        if data['tokens'] is not None:
            raw = data['tokens']
            if not data['subject'] or not isinstance(raw['scopes'], list):
                raise ValueError
            body = dict(raw, token_type='Bearer', scope=' '.join(raw['scopes']))
            if not body['refresh_token']:
                del body['refresh_token']
            received = raw['received_at']
            if type(received) not in (int, float) or not 0 < received < 253402300800:
                raise ValueError
            data['tokens'] = replace(oauth.tokens(body), received_at=received)
        return Registration(**data)
    except (TypeError, ValueError, KeyError, RecursionError, Failed):
        raise Failed('registration') from None


def _kept(tail: bytes) -> tuple[bool, tuple | None]:
    """What a marker says after its first bytes: whether plan use was granted, and the choice. Words not known say
    nothing of either."""
    words = tail.decode('ascii', 'replace')
    if words == 'plan':
        return True, ASKING
    choice = CHOICES.get(words.removeprefix('plan '))
    return choice is not None and words.startswith('plan '), choice


class Records:
    """Writes of a new sign-in go to the other slot first. A failed or cancelled write cannot replace a session."""

    def __init__(self, folder: Path, keys, host: str):
        self.host = host
        self.keys = keys
        digest = hashlib.sha256(host.encode()).hexdigest()
        self.label = digest[:12].upper()
        self.path = folder / ('chatgpt-session-' + digest)
        self.welcomed = False
        self.plan = False  # granted when last looked at: for the window's words, each request reads the tokens
        self.choice: tuple | None = None  # one of CHOICES, kept with the sign-in until it ends; None where none was made
        self.history_tag = secrets.token_hex(16)
        try:
            with self.path.open('rb') as saved:
                marker = saved.read(READ + 32)
            slot, state, *tags = marker[:READ].decode('ascii').split()
            if tags and tags[-1] == 'welcome':
                self.welcomed = True
                tags.pop()
            if tags:
                self.history_tag, = tags
                if not re.fullmatch('[0-9a-f]{32}', self.history_tag):
                    raise ValueError
            if slot not in SLOTS or state not in STATES:
                raise ValueError
            self.slot, self.state = slot, state
            granted, choice = _kept(marker[READ:])
            self.plan = state == 'signedIn' and granted
            self.choice = choice if granted or state != 'signedIn' else None
        except FileNotFoundError:
            self.slot, self.state = SLOTS[0], 'out'
        except (OSError, ValueError):
            raise Failed('registration') from None

    @property
    def other(self) -> str:
        return SLOTS[self.slot == SLOTS[0]]

    def mark(self, state: str, slot: str | None = None, *, new_history: bool = False) -> None:
        """Publish a complete marker. A crash during refresh or cleanup must never bring old tokens back."""
        slot = slot or self.slot
        tag = secrets.token_hex(16) if new_history else self.history_tag
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as temp:
                try:
                    marker = f'{slot} {state} {tag}' + (' welcome' if self.welcomed else '')
                    kept = ['plan'] if self.plan and state == 'signedIn' else []
                    if self.choice is not None and not (kept and self.choice == ASKING):
                        kept += [words for words, choice in CHOICES.items() if choice == self.choice]
                    if kept:
                        marker = marker.ljust(READ) + ' '.join(kept)
                    temp.write(marker.encode())
                    temp.flush()
                    os.fsync(temp.fileno())
                    os.replace(temp.name, self.path)
                    self.slot, self.state, self.history_tag = slot, state, tag
                    fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                finally:
                    Path(temp.name).unlink(missing_ok=True)
        except OSError:
            raise Failed('storage') from None

    def grant(self, plan: bool, new: tuple = ASKING) -> None:
        """Whether plan use is granted, for the next `mark`. A choice made is kept while it is, `new` where there is none."""
        self.plan, self.choice = plan, (self.choice or new) if plan else None

    def choose(self, choice: tuple) -> None:
        before, self.choice = self.choice, choice
        try:
            self.mark(self.state)
        except Failed:
            self.choice = before
            raise

    def _call(self, method, *args):
        cancel = Gio.Cancellable()
        timer = threading.Timer(5, cancel.cancel)
        timer.daemon = True
        timer.start()
        try:
            return method(self.host, *args, cancellable=cancel)
        except CredentialError:
            raise Failed('noKeyring' if self.keys.keyring == ABSENT else 'keyringLocked') from None
        finally:
            timer.cancel()

    def read(self) -> Registration:
        raw = self._call(self.keys.chatgpt_record, self.slot)
        if raw is None:
            if self.state not in ('out', 'cleanup'):
                raise Failed('registration')
            return Registration()
        return _decode(raw)

    def save(self, slot: str, registration: Registration) -> None:
        raw = json.dumps(asdict(registration))
        self._write(slot, raw)

    def _write(self, slot: str, raw: str) -> None:
        self._call(self.keys.save_chatgpt_record, slot, raw)
        if self._call(self.keys.chatgpt_record, slot) != raw:
            raise Failed('keyringLocked')

    def probe(self) -> None:
        # A missing entry and even a successful search say nothing about ability to store, including on the file backend.
        self._write('probe', '1')
        self.clear('probe')

    def clear(self, slot: str) -> None:
        self._call(self.keys.clear_chatgpt_record, slot)
