"""Where a document of the library came from, when it was neither a file nor a web page the person imported (step 17,
WP-369): one row for a document at most, written with the document and removed with it. A web page's address is
`web_store`'s.

`kind` says who brought it. `server`: the person saved what an outside MCP server offers to read; `server` is the server's
name as it was then, which names it still once the server is removed, and `address` the resource's as it is shown, without a
sign-in. `agent` (WP-370): `session_id`, `run_id`, the `agent`'s name, and a page's `address` or a file's `path`. A column a
kind has nothing for is NULL. The ids are kept as they were: a session may be deleted, and its documents stay."""
import time

from .store_common import Repository

SERVER, AGENT = 'server', 'agent'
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
        """Where a document came from, by the names of `FIELDS`; None for one with no record."""
        # An older database is read before it is upgraded, as `web_store` says.
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_origins'").fetchone():
            return None
        row = conn.execute(f'SELECT {", ".join(FIELDS)} FROM knowledge_origins WHERE document_id=?',
                           (document_id,)).fetchone()
        return dict(row) if row else None

    def _keep_origin(self, conn, document_id, origin):
        """Write where a new document came from, in the transaction that writes the document: `kind`, and those of the
        other `FIELDS` that apply; `saved_at` is now without one."""
        values = dict(origin, saved_at=origin.get('saved_at') or time.time())
        conn.execute(f'INSERT INTO knowledge_origins (document_id, {", ".join(FIELDS)}) '
                     f'VALUES ({", ".join("?" * (len(FIELDS) + 1))})',
                     (document_id, *(values.get(field) for field in FIELDS)))
