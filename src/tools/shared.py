"""The one place that says which collections of the knowledge library a run may see (step 17, WP-361): whatever lists,
searches or reads the library for a run asks here, and decides nothing itself.

A run of any profile but `mcp` sees every collection. One of an outside MCP client, an agent's that a client started
among them, sees those the person shares (`mcp_server.collections`, none to start with), and one not shared is to it as
one that does not exist. The setting is read from the store at each call, on the thread that asks, and not from the
settings the run started with: a collection taken back is gone from a run's next call. An id whose collection was deleted
since is passed over. For any other profile the setting is not read."""
from typing import Optional

from ..settings_registry import MCP_COLLECTIONS
from .policy import OUTSIDE_COLLECTIONS

OUTSIDE = 'mcp'
# What a client's model reads where it could see no collection at all.
NONE_SHARED = f'No collection is shared with outside clients. {OUTSIDE_COLLECTIONS}'


def collections(app, settings, profile: Optional[str]) -> list:
    """The collections a run of `profile` may see, in the library's order, as `knowledge_collections` gives them: `app`
    is the application's context, whose library it is, and `settings` the settings store."""
    rows = app.storage.library.knowledge_collections()
    if profile != OUTSIDE:
        return rows
    shared = set(settings.resolve_global(MCP_COLLECTIONS, OUTSIDE).value or ())
    return [row for row in rows if row['id'] in shared]


def may_see(app, settings, profile: Optional[str], collection_id: str) -> bool:
    """Whether a run of `profile` may see the collection `collection_id`: False for one that does not exist."""
    return any(row['id'] == collection_id for row in collections(app, settings, profile))


__all__ = ['NONE_SHARED', 'OUTSIDE', 'collections', 'may_see']
