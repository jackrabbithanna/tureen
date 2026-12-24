"""Tureen's own calls on SkillsMP (step 13, WP-309): one search of it (`skills.skillsmp`, which says what is sent and what is
known of the answers), and the token the person may keep for it. A skill found there is installed by `skills/fetch`.

**The token** is in the keyring and nowhere else (`credentials.SKILLSMP_SCHEMA`). It is written by `skillsmp/setToken`, the
window's alone, read here for each search and for nothing else, and handed to `skillsmp.search`, which sends it to SkillsMP
and takes it out of every text of the answer. No call gives it back, not in a refusal either. Where the keyring is locked a
search goes on without it, and says so (`without`); nothing asks for an unlock, and nothing keeps a token the keyring refused.

A search is any writer's, a command's among them, and not a marked connection's: an agent's own command searches nothing here.
Its words are logged nowhere. What SkillsMP last said is left of the day is held in memory alone (`left`)."""
import threading
from gettext import gettext as _
from typing import Any, Optional

from ..credentials import ABSENT, LOCKED, CredentialError
from ..keys import check_key
from ..skills import skillsmp
from ..skills.unpacking import Refused, Stopped
from ..skills.words import fault_words
from . import own
from .errors import CredentialRefusedError, SkillRefusedError
from .skills import _plain

from gi.repository import Gio


class SkillsMPCalls(own.Part):
    """The engine's calls on SkillsMP (`Engine` is made of this)."""

    def _init_skillsmp(self) -> None:
        self._skillsmp_guard = threading.Lock()
        self._skillsmp_left: Optional[dict] = None  # `remaining`, and `limit` where it was said
        self._skillsmp_stops: set = set()  # of each search under way
        self._skillsmp_ended = False

    def _stop_skillsmp(self) -> None:
        with self._skillsmp_guard:
            self._skillsmp_ended = True
            stops = list(self._skillsmp_stops)
        for stop in stops:
            stop.cancel()

    def skillsmp_status(self, params: Any = None) -> dict:
        """`skillsmp/status`: whether a token is kept, how the keyring was found, and what is left of the day where known."""
        own.params('skillsmp/status', self._in(params or {}))
        keys = self.storage.credentials
        try:
            kept = keys.has_skillsmp_token()
        except CredentialError:
            kept = False
        with self._skillsmp_guard:
            left = self._skillsmp_left
        return self._out({'hasToken': kept, 'keyring': keys.keyring, **({'left': left} if left is not None else {})})

    def set_skillsmp_token(self, params: Any) -> dict:
        """`skillsmp/setToken`: keep a token in the keyring in place of any other, or clear it; `skillsmp/status`'s answer.
        CredentialRefusedError, in words, for one that is no token or where the keyring would not."""
        params = own.params('skillsmp/setToken', self._in(params))
        keys = self.storage.credentials
        try:
            token = check_key(params['token']) if 'token' in params else None
        except CredentialError as exc:
            raise CredentialRefusedError(str(exc)) from None
        try:
            if token is None:
                keys.clear_skillsmp_token()
            else:
                keys.save_skillsmp_token(token)
        except CredentialError:
            if keys.keyring == ABSENT:
                raise CredentialRefusedError(_('No keyring could be reached, and Tureen keeps a token nowhere else.')) from None
            raise CredentialRefusedError(_('The keyring did not take the change. Unlock it and try again.')) from None
        with self._skillsmp_guard:
            self._skillsmp_left = None  # it was said of a search with another token, or with none
        return self.skillsmp_status()

    def search_skillsmp(self, params: Any) -> dict:
        """`skillsmp/search`: one page of results. SkillRefusedError, in words, where there is none to give."""
        params = own.params('skillsmp/search', self._in(params))
        page, keys, without = params.get('page', 1), self.storage.credentials, None
        stop = Gio.Cancellable()
        with self._skillsmp_guard:
            if self._skillsmp_ended:
                stop.cancel()
            self._skillsmp_stops.add(stop)
        try:
            words = skillsmp.words_of(params['q'])
            try:
                token = keys.skillsmp_token()
            except CredentialError:
                token, without = None, 'locked' if keys.keyring == LOCKED else None
            said: list = []
            try:
                found = skillsmp.search(words, params.get('sort', skillsmp.SORTS[0]), page, token, stop, said.append)
            finally:
                with self._skillsmp_guard:
                    self._skillsmp_left = said[-1] if said else self._skillsmp_left
                    left = self._skillsmp_left
        except Refused as refused:
            note = refused.note
            raise SkillRefusedError(fault_words(note.code, note.facts),
                                    _plain({'reason': 'search', 'code': note.code, 'facts': note.facts})) from None
        except Stopped:
            raise SkillRefusedError(_('The search was stopped.'), {'reason': 'stopped'}) from None
        finally:
            with self._skillsmp_guard:
                self._skillsmp_stops.discard(stop)
        return self._out(_plain({'results': found.results, 'page': page, 'more': found.more, 'dropped': found.dropped,
                                 **({'left': left} if left is not None else {}),
                                 **({'without': without} if without is not None else {})}))
