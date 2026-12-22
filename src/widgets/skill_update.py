"""Updates of the library's skills in the Skill Manager (step 13, WP-310): `UpdateCheck`, one question of the person's to GitHub
whether there is anything newer, and `UpdateImport`, a skill fetched again from where it came from and reviewed as any import is.

Both are jobs of the engine's (`skills/check`, `skills/fetch` with `update`), waited for on the imports' one thread
(`skill_import.ImportLane`), so that neither is on its way beside the other or beside an import. Nothing here begins by
itself: the manager begins either as the person asks.

**The review** is `skill_import.OfferPage`, which has an update's parts for an import that is one. It is the question about the
replacement too, so none is asked after it."""
import threading
from gettext import gettext as _
from typing import Any, List, Optional

from ..hidden_text import visible_line
from ..skills.words import checked_words
from .skill_import import GitHubImport, Offer, ReadingPage, job_ended, said


class UpdateCheck:
    """A check for updates of every skill of the library from GitHub, or of the one named, from its beginning to its end: its
    words go to the manager's line, what it found to a toast."""

    def __init__(self, manager: Any, name: Optional[str] = None) -> None:
        self.manager, self.engine, self.name = manager, manager.engine, name
        self.over = False  # cancelled
        self._told = threading.Event()
        self._disconnect = manager.directory.connect('jobs', lambda _params: self._told.set())
        manager.lane.call(self._work, self._ended)

    def _work(self) -> dict:
        job = self.engine.check_skills({} if self.name is None else {'names': [self.name]})['jobId']
        return job_ended(self.engine, job, self._told, lambda: self.over, self._say)

    def _say(self, words: str) -> bool:
        if self.manager.checking is self and not self.over:
            self.manager.check_words.set_text(visible_line(words))
        return False

    def cancel(self) -> None:
        """End it; what was found by then is kept. It stays the manager's check until the job has ended."""
        self.over = True
        self._told.set()
        self.manager.check_cancel.set_sensitive(False)

    def _ended(self, record: Optional[dict], error: Any) -> None:
        self._disconnect()
        self.manager.check_over()
        if self.over:
            return
        if record is None:
            self.manager.toast(said(error))
        elif record['state'] == 'completed':
            self.manager.toast(checked_words(record['result']))
        else:
            self.manager.toast(said(record.get('error') or _('The check was cancelled.')))


class UpdateImport(GitHubImport):
    """The import of an update of the skill `name`, on its way as soon as it is made."""
    updating = True

    def __init__(self, manager: Any, name: str) -> None:
        self.skill = name
        super().__init__(manager)
        self.name = name
        manager.lane.call(self._bring, self._brought)

    def _first_page(self) -> ReadingPage:
        # Translators: {0} is the name of a skill.
        return ReadingPage(self, _('Update of {0}').format(visible_line(self.skill)), _('Asking GitHub…'))

    def _asks(self) -> dict:
        return {'update': self.skill}

    def install(self, offers: List[Offer]) -> None:
        """Install it. The page it is asked from is the question about what it replaces."""
        if not self.over and not self.installing and offers:
            self._send([{'name': offer.row['name'], 'scripts': offer.scripts, 'replace': True} for offer in offers])

    def out_of_date(self) -> str:
        return _('This review is out of date. Begin the update again.')
