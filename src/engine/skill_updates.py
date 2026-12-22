"""Whether a skill of Tureen's library has something newer where it came from, and what taking it would change (step 13,
WP-310), as the engine makes it in process: `skills/check`, which begins the job that asks GitHub, and what `skills/fetch`'s
`update` and the preview of one (`engine.skill_imports`) use of this.

**Nothing is asked unasked.** No start, no timer, no notice, no listing and no install begins a check: the call does, which a
person makes.

**What is compared** is the commit that last changed the skill's folder, as it was when the skill was installed (`pathCommit`
of its `source`) and as it is on its branch now (`skills.github.Client.newest`): one question a skill, one at a time. Another
is `update`, whatever else moved in the repository; none at all is `gone`. Of a skill installed before that commit was kept,
or fetched among several, it is asked first, once, and kept. A skill of the repository's top has the commit it was installed
at. One taken at a tag or a commit is `pinned`, and nothing is asked. A zip's, a folder's and one put there by hand are not
checked.

**What is found is kept as it is found** (`skill_store.checked`), under the skills' lock for the row alone and only where the
row still has the source that was asked about: an install made meanwhile is never marked by an answer about what it
replaced. So a check that is cancelled, or that GitHub's hour ends, keeps what it learned. Where some skills could not be
asked about, the job completes and says how many and why; where none could, it fails with why. An answer that is none about
one skill leaves the others to be asked about; the hour, a pause, the time and GitHub not reached end it. One check is on its
way at a time.

**An update** is a skill of the same name in the same folder of the same branch, or it is refused. A folder that was taken away
has a newer commit too, the one that took it away, and a check's one question does not tell: it is known as the update is
fetched, and kept then as `gone`, with that commit, by which a later check knows it again."""
import threading
import time
from gettext import gettext as _, ngettext
from typing import Any, Iterable, Optional

from .. import line_diff
from ..hidden_text import visible
from ..skills import github, places, unpacking
from ..skills.reading import read_with_text
from ..skills.words import again_words, fault_words, pinned_words
from . import own
from .errors import SkillNotFoundError, SkillRefusedError
from .skills import said_of

CURRENT, UPDATE, GONE, PINNED = STATES = 'current', 'update', 'gone', 'pinned'
# What GitHub said that is of one skill's repository alone: the next is asked about.
_OF_ONE = ('github_answered', 'github_unclear', 'github_too_many')
# What GitHub said of an update that is not there to be fetched.
_NOT_THERE = ('github_repository', 'github_ref', 'github_path_no_skill', 'github_no_skill')
# The most lines of a text that are compared line by line, how long that may take, the most lines given, and the longest.
TEXT_LINES_MOST = 2000
LINES_SECONDS = 2.0
LINES_MOST = 400
LINE_MOST = 500


def lines_between(old: str, new: str) -> tuple:
    """(the lines that differ between two texts and those round them, as a record of `own.SKILL_UPDATES` has them; how many
    past those given). (None, 0) where they are too long to be compared."""
    before, after = (text.split('\n') if text else [] for text in (old, new))
    if max(len(before), len(after)) > TEXT_LINES_MOST:
        return None, 0
    windows = '\r\n' in old and '\r\n' in new  # the endings are the file's, and no line's own
    made: list = []
    count = at = 0
    try:
        for part in line_diff.parts(before, after, time.monotonic() + LINES_SECONDS):
            skipped, at = part.old_at - at, part.old_at + part.old_count
            count += len(part.lines)
            for number, (kind, line) in enumerate(part.lines[:LINES_MOST - len(made)]):
                shown = visible((line[:-1] if windows and line.endswith('\r') else line)[:LINE_MOST + 1])
                made.append({'kind': kind, 'text': shown if len(shown) <= LINE_MOST else shown[:LINE_MOST] + '…',
                             **({'skipped': skipped} if skipped and not number else {})})
    except line_diff.Late:
        return None, 0
    return made, count - len(made)


class SkillUpdateCalls(own.Part):
    """The engine's call that checks for updates of skills (`Engine` is made of this)."""

    _github_hour: Any
    _hour_said: Any
    _not_taken: Any
    _skills_found: Any
    start_job: Any

    def _init_skill_updates(self) -> None:
        self._skill_check: Any = None  # what stands for the check on its way
        self._skill_check_guard = threading.Lock()

    # Which skills.

    def _library_rows(self) -> dict:
        """Each skill the library holds, by name, with its row in the store, None for one with no row."""
        said = said_of(self.skill_store.rows())
        return {each.skill.name: said.get(each.key) for each in self._skills_found().skills
                if each.place.code == places.LIBRARY}

    @staticmethod
    def _of_github(rows: dict, name: str) -> dict:
        """The row of a skill of the library that came from GitHub; SkillNotFoundError and SkillRefusedError for another."""
        if name not in rows:
            raise SkillNotFoundError(_('Tureen’s library has no skill named {0}.').format(name), {'name': name})
        row = rows[name]
        if row is None or row['source'].get('kind') != 'github':
            raise SkillRefusedError(_('{0} did not come from GitHub, so Tureen cannot look for an update of it.').format(name),
                                    {'reason': 'notGitHub'})
        return row

    def _from_there(self, name: str) -> dict:
        """The `source` of a skill that may be updated: one from a branch on GitHub. In words for any other."""
        source = self._of_github(self._library_rows(), name)['source']
        if source['refKind'] != 'branch':
            raise SkillRefusedError(pinned_words(name, source), {'reason': 'pinned'})
        return source

    # The check.

    def check_skills(self, params: Any = None) -> dict:
        """`skills/check`: begin the job that asks GitHub whether the library's skills from there have an update, those of
        `names` or every one; its id. SkillNotFoundError for a name the library has not; SkillRefusedError, in words, for one
        that did not come from GitHub, and while another check is on its way."""
        params = own.params('skills/check', self._in(params or {}))
        rows = self._library_rows()
        if 'names' in params:
            chosen = [self._of_github(rows, name) for name in dict.fromkeys(params['names'])]
        else:
            chosen = [row for row in rows.values() if row is not None and row['source'].get('kind') == 'github']
        ours = object()
        with self._skill_check_guard:
            if self._skill_check is not None:
                raise SkillRefusedError(_('Tureen is checking for updates already. Wait for that to end, or cancel it.'),
                                        {'reason': 'checking'})
            self._skill_check = ours

        def let_go() -> None:
            with self._skill_check_guard:
                if self._skill_check is ours:
                    self._skill_check = None

        def work(job: Any) -> dict:
            try:
                return self._updates_asked(chosen, job)
            finally:
                let_go()
        try:
            # No name of a repository's or a skill's: any client reads a job.
            return self._out({'jobId': self.start_job('skillCheck', _('Checking skills for updates'), work, ended=let_go)})
        except BaseException:
            let_go()
            raise

    def _updates_asked(self, rows: Iterable[dict], job: Any) -> dict:
        """The check's work, and what it says of it (`own`'s `skills/check`)."""
        found = dict.fromkeys(STATES, 0)
        pinned = [row for row in rows if row['source']['refKind'] != 'branch']
        asked = [row for row in rows if row['source']['refKind'] == 'branch']
        left, note, wrote = len(asked), None, False
        try:
            for row in pinned:
                found[PINNED] += 1
                wrote = self._check_kept(row, {'state': PINNED, 'checked': time.time()}) is not None or wrote
            if asked:
                with github.Client(job.cancel, self._hour_told) as client:
                    for number, row in enumerate(asked, 1):
                        job.progress(number - 1, len(asked), _('Asking GitHub about {0} of {1}…').format(number, len(asked)))
                        try:
                            update = self._found_of(client, row)
                        except unpacking.Refused as refused:
                            if refused.note.code in _OF_ONE:
                                note = note or refused.note
                                continue
                            note = refused.note
                            break
                        left -= 1
                        if update is not None:
                            wrote = True
                            found[update['state']] += 1
        finally:
            if wrote:
                self._changed(own.SKILLS_CHANGED, {})
        if note is not None and left == len(asked):
            refused_all = self._not_taken(note)
            raise SkillRefusedError(str(refused_all), {**(refused_all.data or {}), **self._hour_said()})
        return {'checked': len(asked) - left, 'updates': found[UPDATE], 'current': found[CURRENT], 'gone': found[GONE],
                'pinned': found[PINNED], 'notAsked': left, **self._hour_said(),
                **({'message': self._left_words(note, left)} if note is not None else {})}

    def _hour_told(self, hour: dict) -> None:
        self._github_hour = hour

    @staticmethod
    def _left_words(note: Any, left: int) -> str:
        """Why some skills were not asked about, and how many."""
        if note.code != 'github_hour':
            return fault_words(note.code, note.facts) + ' ' + ngettext(
                '{0} skill was not checked.', '{0} skills were not checked.', left).format(left)
        return ' '.join(filter(None, (ngettext(
            'GitHub’s hour of questions is used up: {0} skill was not asked about.',
            'GitHub’s hour of questions is used up: {0} skills were not asked about.', left).format(left), again_words(note.facts))))

    def _found_of(self, client: github.Client, row: dict) -> Optional[dict]:
        """What GitHub says of one skill, kept with it; None where the skill was replaced or removed meanwhile."""
        source: dict = row['source']
        path, known = source['path'], source.get('pathCommit')
        if known is None:
            known = client.newest(source['owner'], source['repo'], source['commit'], path) if path else source['commit']
            if known is not None:
                kept = self._check_kept(row, path_commit=known)
                if kept is None:
                    return None
                row = kept
        newest = client.newest(source['owner'], source['repo'], source['ref'], path)
        before = row.get('update_state') or {}
        gone = newest is None or before.get('state') == GONE and before.get('commit') == newest
        update: dict = {'state': GONE if gone else CURRENT if newest == known else UPDATE, 'checked': time.time()}
        if newest is not None and newest != known:
            update['commit'] = newest
        return None if self._check_kept(row, update) is None else update

    def _check_kept(self, row: dict, update: Optional[dict] = None, path_commit: Optional[str] = None) -> Optional[dict]:
        with self._skills_lock:
            return self.write(lambda: self.skill_store.checked(row['name'], row['source'], update, path_commit))

    # An update fetched.

    def _is_the_same(self, held: Any) -> None:
        """Hold an update's preview to its skill: the one of the same folder, by the same name. SkillRefusedError, in words,
        for another; one refused is left for its own reason to be said."""
        if held.update is None or not held.skills:
            return
        name, source = held.update
        there = next((each for each in held.skills.values() if each.path == source['path']), None)
        held.refused, held.more = [], 0  # of skills in folders below it
        if there is None:
            raise self._not_taken(unpacking.Refused('github_path_no_skill', path=source['path'] or '/').note)
        if there.skill.name != name:
            raise SkillRefusedError(_('The folder {0} was installed from now holds a skill of another name, {1}. To have that '
                                      'one, add it from its address.').format(name, there.skill.name), {'reason': 'renamed'})
        held.skills = {name: there}

    def _update_failed(self, update: Optional[tuple], data: dict) -> None:
        """Where an update could not be fetched since nothing is there, keep that."""
        if update is None or data.get('code') not in _NOT_THERE:
            return
        name, source = update
        row = said_of(self.skill_store.rows()).get((places.LIBRARY, '', name))
        if row is not None and row['source'] == source:
            commit = (row.get('update_state') or {}).get('commit')
            if self._check_kept(row, {'state': GONE, 'checked': time.time(),
                                      **({'commit': commit} if commit is not None else {})}) is not None:
                self._changed(own.SKILLS_CHANGED, {})

    def _updates(self, held: Any, text: str, replaces: Optional[dict], found: places.Everything, rows: list) -> dict:
        """What the preview of an update says beside what it `replaces` (`own.SKILL_UPDATES`), as a member; nothing for an
        import that is none. `text` is the new `SKILL.md`; the one there is read now."""
        if held.update is None:
            return {}
        name, source = held.update
        key = (places.LIBRARY, '', name)
        there = next((each for each in found.skills if each.key == key), None)
        said = said_of(rows).get(key) or {}
        lines, more = lines_between('' if there is None else read_with_text(there.skill.folder)[1], text)
        return {'updates': {'from': source['commit'], 'lines': lines, 'more': more,
                            'findingsBefore': said.get('findings', []),
                            'changedHere': None if replaces is None else replaces['changedSinceInstall'],
                            'scriptsAllowed': bool(said.get('scripts', False))}}
