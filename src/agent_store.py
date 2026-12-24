"""The agents a person saves (step 11, WP-271): each one JSON document (`agent.saved`) under a name no other agent
has, case set aside, as a recipe is kept (`recipe_store`, `store_common.NamedDocuments`). Version 38 makes the table
and its index on the folded name. A document is checked before it is put; the store keeps it as it is given, and
refuses a name another agent holds. Callers write on the writer thread."""
from typing import Optional

from .store_common import NamedDocuments, NameTaken  # noqa: F401  (what a put of a name another agent has raises)

TABLE = '''CREATE TABLE agents(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    document TEXT NOT NULL,
    format INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL)'''
INDEX = 'CREATE UNIQUE INDEX agents_folded_name ON agents(casefold(name))'


def migrate_agents(conn, progress=None):
    """Version 38: the saved agents' table, and its index on the folded name."""
    conn.execute(TABLE)
    conn.execute(INDEX)


class AgentDatabase(NamedDocuments):
    """The `agents` table."""

    table = 'agents'

    def agents(self) -> list:
        """Every agent, by name, case aside."""
        return self.every()

    def put(self, document: dict, agent_id: Optional[str] = None, at: Optional[float] = None) -> tuple:
        """Store a checked document: a new agent, or with `agent_id` that agent replaced (renamed where its name is
        another). Returns (the agent, whether it is new). KeyError for an id no agent has; NameTaken for a name another
        agent holds, case set aside."""
        return super().put(document, agent_id, at)
