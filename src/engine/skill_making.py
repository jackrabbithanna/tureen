"""A skill the agent wrote, looked at and installed (step 13, WP-312), as `agent.create_skill` asks the engine for it in process:
no client's call reaches either, and nothing here asks a person anything: the tool does, between the two.

**Made twice and held never.** `look_at_made` takes the zip of the arguments (`skills.making`) through the import's own unpacking
and check (`_import_skills`), with no owner, says what a card shows of it beside the arguments, and lets the preview go before
it returns. `install_made`, once a person said yes, does the same again and installs by the import's own install, only where the
files' hash is the one that was shown and what it would replace is still what was shown. The preview goes at every ending, so the
scratch folder is empty while a person thinks and after.

**It changes only what was made here:** a skill of the library whose row says it came from a session (`source.kind` `session`),
whatever was changed of it by hand since, and only where the call says it is to be replaced. One imported, or put there by hand,
is refused, and so is a library Tureen installs nothing in; under the lock of the install, too (`_install_one`)."""
import contextlib
import io
import os
import time
from typing import Any, Iterator, Optional

from ..skills import places, state
from ..skills.making import NOT_AS_SHOWN, SESSION, Made, quoted
from ..skills.words import fault_words
from .skills import _plain, said_of
from . import own, skill_imports
from .errors import SkillRefusedError

TITLE_MOST = 100
# The most of what the check found, and of the addresses, that a question carries.
FINDINGS_MOST = 50
ADDRESSES_MOST = 50
# Words a model reads.
IMPORTED = ('{0} in your library was imported, and create_skill changes only skills made in Tureen. Choose another name.')
EXISTS = 'The skill {0}, made in Tureen, already exists; say replace: true to replace it.'


def _refused(reason: str, words: str) -> SkillRefusedError:
    return SkillRefusedError(words, {'reason': reason})


class SkillMakingCalls(own.Part):
    """The engine's part for a skill made of a tool's arguments (`Engine` is made of this)."""

    _discard_skills: Any
    _import_skills: Any
    _import_held: Any
    _install_skills: Any
    _library_checked: Any
    _preview_skill: Any
    _skills_found: Any
    _entry_replaced: Any

    def look_at_made(self, made: Made, replace: bool = False) -> dict:
        """What a question about a skill made of arguments shows beside them: the files' `hash`; what the check found
        (`findings`, the warnings first, and `moreFindings`); `addresses` and `moreAddresses`; `hasScripts`; the places whose skill
        of its name it `hides`; and what it `replaces`, as `skills/preview` has it, with that one's `hash`, `session` and `title`.
        SkillRefusedError, in words, for one that cannot be installed."""
        self._fit(made.name, replace)
        with self._made_held(made) as whole:
            return self._shown(whole)

    def install_made(self, made: Made, shown: dict, session: Optional[str], scripts: bool = False) -> dict:
        """Install a skill a person said yes to, `shown` being what `look_at_made` gave for the question; what `skills/install`
        says of it. `session` is whose agent wrote it, kept with it with its title. SkillRefusedError, in words, with nothing
        changed, where it is not what was shown, and where the library does not take it."""
        self._fit(made.name, shown['replaces'] is not None)
        row = self.run_store.get_session(session) if session is not None else None
        title = ' '.join(str((row or {}).get('title') or '').split())[:TITLE_MOST]
        source = {'kind': SESSION, 'session': session or '', 'title': title, 'at': time.time()}
        with self._made_held(made, source, shown) as whole:
            now = self._shown(whole)
            if (now['hash'], now['hasScripts'], _kept(now)) != (shown['hash'], shown['hasScripts'], _kept(shown)):
                raise _refused('changed', NOT_AS_SHOWN)
            done = self._install_skills({'id': whole['id'], 'skills': [
                {'name': made.name, 'scripts': scripts and now['hasScripts'], 'replace': now['replaces'] is not None}]}, None)
        if not done['installed']:
            failed = done['failed'][0]
            raise _refused(failed['reason'], failed['message'])
        return done['installed'][0]

    @contextlib.contextmanager
    def _made_held(self, made: Made, source: Optional[dict] = None, shown: Optional[dict] = None) -> Iterator[dict]:
        """The preview of the skill whole, as `skills/preview` gives it, with the preview's `id`: let go at the end, however it
        ends."""
        preview = self._import_skills(lambda _held: io.BytesIO(made.data), made.name,
                                      source or {'kind': SESSION, 'session': '', 'title': '', 'at': 0.0}, None,
                                      time.monotonic() + skill_imports.UNPACK_SECONDS)
        if not preview['skills']:  # let go already
            reason = preview['refused'][0]['reason']
            raise _refused('archive', fault_words(reason['code'], reason['facts']))
        try:
            with self._import_held(preview['id'], None) as held:
                self._library_checked(held.folder)
                held.over = None if shown is None else _kept(shown)
            yield {'id': preview['id'], **self._preview_skill({'id': preview['id'], 'name': made.name}, None)}
        finally:
            self._discard_skills({'id': preview['id']}, None)

    def _fit(self, name: str, replace: bool) -> None:
        """Refuse, before anything is unpacked, what the library's skills of that name say no to."""
        self._library_checked()
        library = self.skill_store.library
        found = self._skills_found()
        there = self._made_there(name, found)
        if there is not None:
            if not replace:
                raise _refused('exists', EXISTS.format(name))
            self._entry_replaced(library, name, found)
        elif os.path.lexists(os.path.join(library, name)):
            raise _refused('taken', f'The library has something else named {quoted(name)}. Choose another name.')

    def _made_there(self, name: str, found: Optional[places.Everything] = None, rows: Optional[list] = None) -> Optional[dict]:
        """The library's skill of that name that was made in a session: its files' `hash`, its `session` and `title`; None where
        the library has none. SkillRefusedError where the one there was not made so."""
        found = self._skills_found() if found is None else found
        rows = self.skill_store.rows() if rows is None else rows
        key = (places.LIBRARY, '', name)
        stands = state.named(found.skills, rows, key)
        if stands is None:
            return None
        source = (said_of(rows).get(key) or {}).get('source') or {}
        if source.get('kind') != SESSION:
            raise _refused('imported', IMPORTED.format(name))
        return {'hash': stands.look.hash if stands.look is not None else '', 'session': source.get('session', ''),
                'title': source.get('title', '')}

    def _shown(self, whole: dict) -> dict:
        findings = sorted(whole['findings'], key=lambda each: each['level'] != 'warning')
        addresses = whole['addresses']
        there = self._made_there(whole['name'])
        return _plain({
            'hash': whole['hash'], 'hasScripts': bool(whole['hasScripts']),
            'findings': [_short(each) for each in findings[:FINDINGS_MOST]],
            'moreFindings': whole['moreFindings'] + max(0, len(findings) - FINDINGS_MOST),
            'addresses': addresses[:ADDRESSES_MOST], 'moreAddresses': max(0, len(addresses) - ADDRESSES_MOST),
            'hides': whole['hides'],
            'replaces': None if whole['replaces'] is None or there is None else {**whole['replaces'], **there}})


def _short(finding: dict) -> dict:
    """A finding as a question carries it: the addresses, which stand beside the findings, said once."""
    return {**finding, 'facts': {key: value for key, value in finding['facts'].items() if key != 'addresses'}}


def _kept(shown: dict) -> str:
    """What the question said would be replaced, by its files; '' for nothing."""
    return shown['replaces']['hash'] if shown['replaces'] is not None else ''
