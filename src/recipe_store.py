"""The recipes a person keeps (step 4): each one JSON document under a name no other recipe has, case set aside
(`casefold`: "Daily" and "daily" are one name). Version 22 makes the table and its index on the folded name, which
needs the connections' `casefold` function to write the table. A document is checked before it is put
(`agent.recipe`); the store keeps it as it is given, with the format it was written in, and refuses a name another
recipe holds (`store_common.NamedDocuments`). Callers write on the writer thread."""
from typing import Optional

from .store_common import NamedDocuments, NameTaken  # noqa: F401  (what a put of a name another recipe has raises)

TABLE = '''CREATE TABLE recipes(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    document TEXT NOT NULL,
    format INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL)'''
# One name, case set aside: the house's `casefold` is registered deterministic, so an index may use it.
INDEX = 'CREATE UNIQUE INDEX recipes_folded_name ON recipes(casefold(name))'


def migrate_recipes(conn, progress=None):
    """Version 22: the recipes' table, and its index on the folded name."""
    conn.execute(TABLE)
    conn.execute(INDEX)


class RecipeDatabase(NamedDocuments):
    """The `recipes` table."""

    table = 'recipes'

    def recipes(self) -> list:
        """Every recipe, by name, case aside."""
        return self.every()

    def put(self, document: dict, recipe_id: Optional[str] = None, at: Optional[float] = None) -> tuple:
        """Store a checked document under its name: a new recipe, or with `recipe_id` the one of that id replaced
        (renamed when its name is another, or the same in another case). Returns (the recipe, whether it is new).
        KeyError for an id no recipe has; NameTaken for a name another recipe holds, case set aside."""
        return super().put(document, recipe_id, at)
