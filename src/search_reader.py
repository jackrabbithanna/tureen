"""The desktop search's reader: the history's sessions whose title, or with the second switch what the user and the
model wrote, match a query, read from the database read-only (EP2, PM3).

It is the one module beside the stores that opens the database, and it never writes, migrates or starts the daemon.
A new read-only connection is opened for each answer and closed after it, and one read transaction holds the
version check, the switches and the queries. Anything that goes wrong is no answer and one line in the log. The
search provider's process loads it, so it imports the standard library and `history` alone."""
import logging
import os
import pwd
import sqlite3
from typing import Iterable, List, Mapping, NamedTuple, Optional, Sequence
from urllib.parse import quote

from .history import HISTORY, LISTED, agent_column, agent_snippet, match_expression

# The schema version it reads (`database.MIGRATIONS`' length and one): another version gives nothing.
SCHEMA_VERSION = 39
# The database's file in the data folder (`storage.ChatStorage`'s), and the switches, global layer, in `settings`.
FILE = 'tureen.db'
ENABLED = 'search.enabled'
MESSAGE_TEXT = 'search.message_text'
# The most results, the shortest query, the longest snippet, the most ids `sessions` looks at, and the most
# matching messages a search reads: a word said a thousand times in a few sessions is not read to its end.
MOST = 10
SHORTEST = 2
SNIPPET = 120
MOST_IDS = 50
MOST_ROWS = 2000
TIMEOUT = 0.25

_log = logging.getLogger(__name__)
_KINDS = '(' + ','.join('?' * len(LISTED)) + ')'
_TITLES = f'''SELECT s.id,s.title,s.kind FROM title_search JOIN sessions s ON s.id=title_search.session_id
    WHERE title_search MATCH ? AND s.kind IN {_KINDS} AND s.origin=? ORDER BY title_search.rowid DESC LIMIT ?'''
_MESSAGES = f'''SELECT s.id,s.title,s.kind,snippet(message_search,2,'','','…',20),{agent_column('m')} FROM message_search
    JOIN sessions s ON s.id=message_search.session_id JOIN messages m ON m.uid=message_search.message_uid
    WHERE message_search MATCH ? AND s.kind IN {_KINDS} AND s.origin=? AND m.role IN ('user','assistant')
    ORDER BY message_search.rowid DESC'''


class Result(NamedTuple):
    """A session found: its title as stored, its kind, and for a message found the text around it, after the name of
    the sub-agent that wrote it where one did (`history.named`)."""
    session_id: str
    title: str
    kind: str
    snippet: str = ''


def database_path(environ: Optional[Mapping[str, str]] = None) -> str:
    """The database in the data folder the daemon uses, by `engine.attach.data_folder`'s rule."""
    environ = os.environ if environ is None else environ
    base = environ.get('XDG_DATA_HOME', '')
    if not base:
        home = environ.get('HOME', '') or pwd.getpwuid(os.getuid()).pw_dir
        base = os.path.join(home, '.local', 'share')
    return os.path.join(base, 'tureen', FILE)


def search(query: str, path: Optional[str] = None) -> List[Result]:
    """The history's sessions whose title matches every word of `query` as a prefix, newest entry first, then with
    `search.message_text` those with such a message of the user's or the model's, among the newest `MOST_ROWS`
    such messages; each once, at most `MOST`.
    Nothing while `search.enabled` is off, for a query under `SHORTEST` characters, or on any failure."""
    expression = match_expression(query) if len(query.strip()) >= SHORTEST else ''
    if not expression:
        return []

    def read(conn, switches):
        found: dict = {}
        for row in conn.execute(_TITLES, (expression, *LISTED, HISTORY, MOST)):
            found.setdefault(row[0], Result(row[0], row[1], row[2]))
        if len(found) < MOST and switches.get(MESSAGE_TEXT):
            cursor = conn.execute(_MESSAGES + ' LIMIT ?', (expression, *LISTED, HISTORY, MOST_ROWS))
            for row in cursor:
                if row[0] not in found:
                    found[row[0]] = Result(row[0], row[1], row[2], agent_snippet(row[4], row[3])[:SNIPPET])
                    if len(found) >= MOST:
                        break
            cursor.close()
        return list(found.values())
    return _read(path, read)


def sessions(ids: Iterable[str], path: Optional[str] = None) -> List[Result]:
    """Of the first `MOST_IDS` of `ids`, the sessions the history lists, in the order given, with no snippet.
    Nothing while `search.enabled` is off, or on any failure."""
    wanted: Sequence[str] = list(dict.fromkeys(each for each in ids if isinstance(each, str)))[:MOST_IDS]
    if not wanted:
        return []

    def read(conn, switches):
        rows = {row[0]: Result(row[0], row[1], row[2]) for row in conn.execute(
            f"SELECT id,title,kind FROM sessions WHERE id IN ({','.join('?' * len(wanted))}) "
            f'AND kind IN {_KINDS} AND origin=?', (*wanted, *LISTED, HISTORY))}
        return [rows[each] for each in wanted if each in rows]
    return _read(path, read)


def _read(path, read):
    """`read(conn, switches)` in one read transaction of a new read-only connection, when the version is ours and
    `search.enabled` is on; else, and on any failure, nothing. A missing database is nothing, and no file is made."""
    path = database_path() if path is None else path
    if not os.path.isfile(path):
        return []
    conn = None
    try:
        conn = sqlite3.connect('file:' + quote(os.path.abspath(path)) + '?mode=ro', uri=True, timeout=TIMEOUT,
                               isolation_level=None)
        conn.execute('BEGIN')
        if conn.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
            return []
        switches = {key: value == 'true' for key, value in conn.execute(
            "SELECT key,value FROM settings WHERE profile='' AND key IN (?,?)", (ENABLED, MESSAGE_TEXT))}
        if not switches.get(ENABLED):
            return []
        found = read(conn, switches)
        conn.execute('COMMIT')
        return found
    except Exception as error:
        # Its name alone: an error's text may hold a part of the query, or the path.
        _log.warning('The desktop search read nothing: %s',
                     getattr(error, 'sqlite_errorname', None) or type(error).__name__)
        return []
    finally:
        if conn is not None:
            conn.close()
