"""The person's comments on the document of a project plan that no agent has read yet (step 25, WP-471b): kept with the plan until they are read or removed, over a restart too, and gone with it. No
widgets, and nothing of the engine. What a comment is, and the message they are sent as, are `plan_comments`'.

**No agent is told of them** but by being sent them, and no version is made of one. Each is on the `version` it was written on, which may be kept no longer.

**A comment's `id`** stands for the words it has: it is another with each change, and is never used again, in any plan. So what the person had sent is what they saw, and of a change made from words that are
there no longer, since another window changed, sent or removed them, a new comment is made: neither is lost.

**One that is there word for word** and is not on its way is not added again: a window whose answer was lost with its connection may ask for the same once more.

**One that was sent is marked** with the run and the id of the message it went in (`mark`), before that goes; where no agent will read it the marks are taken off (`unmark`): the run refuses it, it comes to wait
and drops it, or is stopped before it began, for which its message stands in its session too. What becomes of it is worked out as the
comments are read, from what the store has of both, and kept nowhere else, so that it holds over a restart:

    the store has that message         the run read it: it is no comment of the plan's any more, and its row goes (`drop_read`)
    it has not, the run goes on        on its way: it can be neither changed, removed nor sent
    it has not, the run is finished    not sent, as before, and was sent to that run, which ended before it read it
    or deleted

**One that a new agent's message carries** is marked likewise, in the transaction that stores its run (`carry`): a tab was opened with that message (Start an Agent With These, WP-472), and until it is sent the comments stay as
they are. Only those go that are in the message as they are now: one that was changed or removed since has another id, or none, and one that the person took out of the message, or changed in it, did not go: read twice is better than lost.

A message is in the store once its run has written it into its log, which it does as its agent is given it or as its stretch ends (`RunContext.steering`). One that a stop cut off between its start and its text is there with no
text, and was not read.

Callers write on the writer thread."""
import json
import time
from typing import Iterable, List, Optional, Sequence, Tuple

from .engine.records import OPEN, WAITING
from .plan_comments import LONGEST, standing
from .project_store import PlanGone, ProjectError
from .store_common import Repository

# The most comments a plan may have that were not read, and the most characters of what one says. Its quote, and the heading it is under, have `LONGEST`.
MOST_COMMENTS, MOST_CHARACTERS = 200, 4000
# Version 73. `run_id` names no row that has to be there: a run that was deleted read nothing.
MIGRATION = '''
CREATE TABLE project_plan_comments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL REFERENCES project_plans(id) ON DELETE CASCADE,
    place INTEGER NOT NULL,
    version INTEGER NOT NULL,
    quote TEXT NOT NULL,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    diagram INTEGER NOT NULL CHECK(diagram IN (0, 1)),
    named INTEGER NOT NULL CHECK(named IN (0, 1)),
    at REAL NOT NULL,
    run_id TEXT,
    message_id TEXT,
    CHECK((run_id IS NULL) = (message_id IS NULL)));
CREATE INDEX project_plan_comments_of_plan ON project_plan_comments(plan_id, place);
CREATE INDEX project_plan_comments_of_message ON project_plan_comments(message_id) WHERE message_id IS NOT NULL;
CREATE INDEX project_plan_comments_of_run ON project_plan_comments(run_id) WHERE run_id IS NOT NULL;
'''
_SAYS = ('version', 'quote', 'heading', 'text', 'diagram', 'named')
# Whether the message a comment `c` went in was read: it has always some text.
_READ = "EXISTS(SELECT 1 FROM messages m WHERE m.uid=c.message_id AND m.content<>'')"


class TooManyComments(ProjectError):
    """The plan would have more than `MOST_COMMENTS`: nothing is changed."""


class CommentTooLong(ProjectError):
    """The `field` (`text`, `quote`, `heading`) of a comment has `size` characters and may have `most`: nothing is changed."""

    def __init__(self, field: str, size: int, most: int):
        super().__init__(field, size)
        self.field, self.size, self.most = field, size, most


class NoSuchVersion(ProjectError):
    """A comment is said to be on a `version` that the plan's document never had: nothing is changed."""

    def __init__(self, version: int):
        super().__init__(version)
        self.version = version


class CommentOnItsWay(ProjectError):
    """A comment is to be changed or removed that is on its way to an agent: nothing is changed."""


class CommentsMoved(ProjectError):
    """Of the comments that are to be sent one is there no longer, or is on its way already: none is marked."""


def carry(conn, ids: Sequence[int], run_id: str, message_id: str, text: str) -> None:
    """In a caller's transaction, in which the run's row is there: keep that those of these comments that `text` still has (`plan_comments.standing`) go to the run in its message of this id, but for one that is on its way
    already."""
    found = conn.execute(f'''SELECT c.id, {", ".join(f"c.{name}" for name in _SAYS)} FROM project_plan_comments c LEFT JOIN runs r ON r.id=c.run_id WHERE c.id IN (SELECT value FROM json_each(?)) AND NOT {_READ}
        AND (r.state IS NULL OR r.state NOT IN {OPEN})''', (json.dumps(list(ids)),)).fetchall()
    conn.executemany('UPDATE project_plan_comments SET run_id=?, message_id=? WHERE id=?', [(run_id, message_id, each['id']) for each in standing([dict(row) for row in found], text)])


class ProjectCommentDatabase(Repository):
    """The table `project_plan_comments`."""

    @staticmethod
    def _all(conn, plan_id: str) -> Tuple[List[dict], bool]:
        """(the plan's comments that no agent read, whether there is one that was)."""
        found, read = [], False
        for row in conn.execute(f'''SELECT c.id, {", ".join(f"c.{name}" for name in _SAYS)}, c.at, c.place, c.run_id, {_READ} AS read, r.session_id, s.title,
                    r.state IS NOT NULL AND r.state IN {OPEN} AS goes_on
                FROM project_plan_comments c LEFT JOIN runs r ON r.id=c.run_id LEFT JOIN sessions s ON s.id=r.session_id WHERE c.plan_id=? ORDER BY c.place''', (plan_id,)):
            if row['read']:
                read = True
                continue
            found.append({**{name: row[name] for name in ('id', *_SAYS, 'at', 'place')}, 'diagram': bool(row['diagram']), 'named': bool(row['named']),
                          'sent': None if row['run_id'] is None else {**{name: row[name] for name in ('run_id', 'session_id', 'title')}, 'on_its_way': bool(row['goes_on'])}})
        return found, read

    def all(self, plan_id: str) -> Tuple[List[dict], bool]:
        """(The plan's comments that no agent read, the oldest first; whether there is a row of one that was, which `drop_read` takes away.) Each its `id`, the `version` it was written on, its `quote`, `heading` and
        `text`, whether it is on a `diagram` and that is `named`, when it was written first (`at`), and, where it was `sent`, None for not: to which run (`run_id`), its session and the `title` of that, None where
        the run is deleted, and whether it is `on_its_way`, or that run ended and did not read it."""
        with self._get_conn() as conn:
            return self._all(conn, plan_id)

    @staticmethod
    def _put(conn, plan_id: str, each: dict, at: float, place: int) -> None:
        conn.execute(f'INSERT INTO project_plan_comments(plan_id, place, {", ".join(_SAYS)}, at) VALUES ({",".join("?" * (len(_SAYS) + 3))})',
                     (plan_id, place, *(each[name] for name in _SAYS), at))

    def change(self, plan_id: str, add: Sequence[dict] = (), changed: Sequence[dict] = (), remove: Iterable[int] = (), at: Optional[float] = None) -> Tuple[List[dict], bool]:
        """Take away those of these ids (`remove`), write those of `changed` in place of the one of its `id`, which keeps its place, or as a new one where that is there no longer, and `add`
        these after them, all of it or nothing. An id that is there no longer is passed over as it is removed, and one that was sent in vain and is changed is not sent any more. Returns (the comments
        there are now, as `all` gives them; whether anything changed). `PlanGone`, `CommentOnItsWay`, `CommentTooLong`, `NoSuchVersion`, and `TooManyComments` where there would be more."""
        now, removed = time.time() if at is None else at, set(remove)
        for each in (*add, *changed):
            for field, most in (('text', MOST_CHARACTERS), ('quote', LONGEST), ('heading', LONGEST)):
                if len(each[field]) > most:
                    raise CommentTooLong(field, len(each[field]), most)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                if conn.execute('SELECT 1 FROM project_plans WHERE id=?', (plan_id,)).fetchone() is None:
                    raise PlanGone(plan_id)
                newest = conn.execute('SELECT max(version) FROM project_plan_versions WHERE plan_id=?', (plan_id,)).fetchone()[0] or 0
                there = {each['id']: each for each in self._all(conn, plan_id)[0]}
                going = {number for number, each in there.items() if each['sent'] is not None and each['sent']['on_its_way']}
                if going & removed or any(each['id'] in going and any(there[each['id']][name] != each[name] for name in _SAYS) for each in changed):
                    raise CommentOnItsWay(plan_id)
                last, written = max((each['place'] for each in there.values()), default=0), False

                def take(number: int) -> None:
                    del there[number]
                    conn.execute('DELETE FROM project_plan_comments WHERE id=?', (number,))
                for number in removed & set(there):
                    take(number)
                    written = True
                for each in (*changed, *add):
                    if each['version'] > newest:
                        raise NoSuchVersion(each['version'])
                    was = there.get(each['id']) if 'id' in each else None
                    if was is not None:
                        if all(was[name] == each[name] for name in _SAYS):
                            continue
                        take(was['id'])
                        written = True
                    if any(all(other[name] == each[name] for name in _SAYS) for number, other in there.items() if number not in going):
                        continue  # word for word
                    last += was is None
                    self._put(conn, plan_id, each, now if was is None else was['at'], last if was is None else was['place'])
                    written = True
                    there = {found['id']: found for found in self._all(conn, plan_id)[0]}
                found = self._all(conn, plan_id)[0]
                if len(found) > MOST_COMMENTS:
                    raise TooManyComments(plan_id)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return found, written

    def mark(self, plan_id: str, ids: Sequence[int], run_id: str, message_id: str) -> None:
        """Keep that these go to the run in the message of this id: all of them, or `CommentsMoved`."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                there = {each['id'] for each in self._all(conn, plan_id)[0] if each['sent'] is None or not each['sent']['on_its_way']}
                if not set(ids) <= there:
                    raise CommentsMoved(plan_id)
                conn.executemany('UPDATE project_plan_comments SET run_id=?, message_id=? WHERE id=?', [(run_id, message_id, number) for number in ids])
            except BaseException:
                conn.rollback()
                raise
            conn.commit()

    def unmark(self, message_id: str) -> None:
        """The message did not go, or nobody will read it: what was to go in it is not sent."""
        with self._get_conn() as conn:
            conn.execute('UPDATE project_plan_comments SET run_id=NULL, message_id=NULL WHERE message_id=?', (message_id,))
            conn.commit()

    def went_in(self, message_id: str) -> List[Tuple[str, str]]:
        """(the project's id, the plan's) of each plan a comment of which went in this message; none for any other message."""
        with self._get_conn() as conn:
            return [(row[0], row[1]) for row in conn.execute('''SELECT p.project_id, p.id FROM project_plans p WHERE p.id IN (
                SELECT plan_id FROM project_plan_comments WHERE message_id=?)''', (message_id,))]

    def dropped(self) -> List[str]:
        """The ids of the messages in which comments went to a run that waits now and that it did not read. Once the engine that gave it them has ended, it never will."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute(f'''SELECT DISTINCT c.message_id FROM project_plan_comments c JOIN runs r ON r.id=c.run_id
                WHERE r.state IN {WAITING} AND NOT {_READ}''')]

    def drop_read(self, plan_ids: Iterable[str]) -> None:
        """Take away the rows of those of these plans' comments that were read."""
        with self._get_conn() as conn:
            conn.executemany(f'DELETE FROM project_plan_comments WHERE id IN (SELECT c.id FROM project_plan_comments c WHERE c.plan_id=? AND {_READ})', [(plan_id,) for plan_id in plan_ids])
            conn.commit()


__all__ = ['MIGRATION', 'MOST_CHARACTERS', 'MOST_COMMENTS', 'CommentOnItsWay', 'CommentTooLong', 'CommentsMoved', 'NoSuchVersion', 'ProjectCommentDatabase', 'TooManyComments', 'carry']
