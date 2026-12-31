"""Where a document of the library came from, when it was neither a file nor a web page the person imported (step 17,
WP-369): one row for a document at most, written with the document and removed with it. A web page's address is
`web_store`'s.

`kind` says who brought it. `server`: the person saved what an outside MCP server offers to read; `server` is the server's
name as it was then, which names it still once the server is removed, and `address` the resource's as it is shown, without a
sign-in. `agent`: an agent saved it (WP-370); `session_id`, `run_id` and the `agent`'s name, NULL for one with none; and what it was
saved from, told apart by which column is set and by the address's form (`knowledge.agent_source`):

- a web page: `address`, the page's own at the end;
- a resource of an outside MCP server: `server` and `address`, as they are shown;
- a page of a document of the library: `address`, `tureen:document/<id>`;
- a file of a skill a tool gave: `address`, `tureen:skill/<skill>/<path>`, the path in the skill's folder;
- any other result of the run: `address`, its handle (`text#2`);
- a file: `path`, as resolved against the run's folders;
- the agent's own words: none of the three.

Each is read from the session's record of the result, never from what the model said of it. A column a kind has nothing for
is NULL. The ids are kept as they were: a session may be deleted, and its documents stay. What only the present can say is
found as a row is read, and kept in none: `title`, that of the document an address names, and `is_open`, whether the
session is still there to open."""
import time

from .store_common import Repository

SERVER, AGENT = 'server', 'agent'
# How an address names a document of the library (`artifact_ids.library_url`).
DOCUMENT_URL = 'tureen:document/'
MIGRATION = '''
CREATE TABLE knowledge_origins (
    document_id TEXT PRIMARY KEY REFERENCES knowledge_documents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('server', 'agent')),
    server TEXT, address TEXT, session_id TEXT, run_id TEXT, agent TEXT, path TEXT, saved_at REAL NOT NULL
);
'''
FIELDS = ('kind', 'server', 'address', 'session_id', 'run_id', 'agent', 'path', 'saved_at')


class OriginDatabase(Repository):
    def _origin(self, conn, document_id):
        """Where a document came from, by the names of `FIELDS`, and for an
        agent's `title` and `is_open` (see the module); None for one with no record."""
        # An older database is read before it is upgraded, as `web_store` says.
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_origins'").fetchone():
            return None
        row = conn.execute(f'SELECT {", ".join(FIELDS)} FROM knowledge_origins WHERE document_id=?',
                           (document_id,)).fetchone()
        if row is None:
            return None
        found = dict(row)
        if found['kind'] == AGENT:
            found['title'] = None
            named = str(found['address'] or '')
            if named.startswith(DOCUMENT_URL):
                there = conn.execute('SELECT title FROM knowledge_documents WHERE id=?',
                                     (named[len(DOCUMENT_URL):],)).fetchone()
                found['title'] = there['title'] if there else None
            found['is_open'] = conn.execute('SELECT 1 FROM sessions WHERE id=?', (found['session_id'],)).fetchone() is not None
        return found

    def _keep_origin(self, conn, document_id, origin):
        """Write where a new document came from, in the transaction that writes the document: `kind`, and those of the
        other `FIELDS` that apply; `saved_at` is now without one."""
        values = dict(origin, saved_at=origin.get('saved_at') or time.time())
        conn.execute(f'INSERT INTO knowledge_origins (document_id, {", ".join(FIELDS)}) '
                     f'VALUES ({", ".join("?" * (len(FIELDS) + 1))})',
                     (document_id, *(values.get(field) for field in FIELDS)))
