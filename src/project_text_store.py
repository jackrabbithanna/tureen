"""The text of a project plan's document that the person is writing and has not saved (step 25, WP-471a): one for a plan at most, kept over a
restart, until it is saved as a version (`project_plan_store.write`) or given up. No widgets, and nothing of the engine.

**It is no version,** and no agent is told of it or reads it. `made_from` is the version it was begun from, None where the plan had none, and stays
so while others write versions. It goes with its plan.

**Its `revision`** is another with each text kept, and is never used again, in any plan: so one kept from an older revision than the one there is refused
with what is there (`TextChanged`), and of two windows that write on one text neither is lost. Where none is there nothing can be lost, and one is kept
whatever it names.

Callers write on the writer thread."""
import time
from typing import Optional

from .project_store import PlanGone, ProjectError
from .run_store import MOST_DOCUMENT_BYTES
from .store_common import Repository

# The most bytes of one: more than a version may have, since a text over that is kept too while it is cut down.
MOST_TEXT_BYTES = 2 * MOST_DOCUMENT_BYTES
# Version 72.
MIGRATION = '''
CREATE TABLE project_plan_texts(
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL UNIQUE REFERENCES project_plans(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    made_from INTEGER,
    at REAL NOT NULL);
'''


class TextTooLarge(ProjectError):
    """A text over `MOST_TEXT_BYTES`, which is not kept: `size`."""

    def __init__(self, size: int):
        super().__init__(size)
        self.size = size


class TextChanged(ProjectError):
    """Another text was kept since the one this was written on, or that was to be given up (`giving_up`): `found`, as `ProjectTextDatabase.get` gives it."""

    def __init__(self, found: dict, giving_up: bool = False):
        super().__init__(found['revision'])
        self.found, self.giving_up = found, giving_up


def take_away(conn, plan_id: str, revision: int) -> bool:
    """Take away the text of this revision, in a caller's transaction; whether it was there. One kept since stays."""
    return conn.execute('DELETE FROM project_plan_texts WHERE plan_id=? AND revision=?', (plan_id, revision)).rowcount > 0


class ProjectTextDatabase(Repository):
    """The table `project_plan_texts`."""

    @staticmethod
    def _found(conn, plan_id: str) -> Optional[dict]:
        row = conn.execute('SELECT revision, text, made_from, at FROM project_plan_texts WHERE plan_id=?', (plan_id,)).fetchone()
        return None if row is None else dict(row)

    def get(self, plan_id: str) -> Optional[dict]:
        """The plan's text that is not saved: its `text`, `made_from`, `revision` and when it was kept (`at`); None for none."""
        with self._get_conn() as conn:
            return self._found(conn, plan_id)

    def about(self, plan_id: str) -> Optional[dict]:
        """`made_from` and `at` of that text, which is not read; None for none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT made_from, at FROM project_plan_texts WHERE plan_id=?', (plan_id,)).fetchone()
        return None if row is None else dict(row)

    def keep(self, plan_id: str, text: Optional[str], made_from: Optional[int], revision: Optional[int], at: Optional[float] = None) -> tuple:
        """Keep the text in place of the one of `revision`, None for none known; with None for it that one is given up. Returns (the revision it has now, None
        for one given up; whether there is one now and was none, or the other way round). `PlanGone`, `TextTooLarge`, and `TextChanged` where the one
        there is of another revision: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                if conn.execute('SELECT 1 FROM project_plans WHERE id=?', (plan_id,)).fetchone() is None:
                    raise PlanGone(plan_id)
                size = len(text.encode('utf-8')) if text is not None else 0
                if size > MOST_TEXT_BYTES:
                    raise TextTooLarge(size)
                found = self._found(conn, plan_id)
                if found is not None and found['revision'] != revision:
                    raise TextChanged(found, text is None)
                conn.execute('DELETE FROM project_plan_texts WHERE plan_id=?', (plan_id,))
                made = None if text is None else conn.execute(
                    'INSERT INTO project_plan_texts(plan_id, text, made_from, at) VALUES (?,?,?,?)',
                    (plan_id, text, made_from, time.time() if at is None else at)).lastrowid
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return made, (found is None) != (made is None)


__all__ = ['MIGRATION', 'MOST_TEXT_BYTES', 'ProjectTextDatabase', 'TextChanged', 'TextTooLarge', 'take_away']
