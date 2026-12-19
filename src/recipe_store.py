"""The recipes a person keeps (step 4): each one JSON document under a name no other recipe has, case set aside
(`casefold`: "Daily" and "daily" are one name). Version 22 makes the table and its index on the folded name, which
needs the connections' `casefold` function to write the table. A document is checked before it is put
(`agent.recipe`); the store keeps it as it is given, with the format it was written in, and refuses a name another
recipe holds. Callers write on the writer thread."""
import json
import time
import uuid
from typing import Optional

from .store_common import Repository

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


class NameTaken(ValueError):
    """Another recipe has this name, case set aside: `name` as that recipe has it, and its `id`."""

    def __init__(self, name: str, recipe_id: str):
        super().__init__(name)
        self.name, self.id = name, recipe_id


def _row(row) -> dict:
    return {'id': row['id'], 'name': row['name'], 'document': json.loads(row['document']), 'format': row['format'],
            'created_at': row['created_at'], 'updated_at': row['updated_at']}


class RecipeDatabase(Repository):
    """The `recipes` table."""

    def recipes(self) -> list:
        """Every recipe, by name, case aside."""
        with self._get_conn() as conn:
            rows = conn.execute('SELECT * FROM recipes ORDER BY casefold(name), name').fetchall()
        return [_row(row) for row in rows]

    def get(self, recipe_id: str) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM recipes WHERE id=?', (recipe_id,)).fetchone()
        return None if row is None else _row(row)

    def named(self, name: str) -> Optional[dict]:
        """The recipe of this name, case set aside."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM recipes WHERE casefold(name)=casefold(?)', (name,)).fetchone()
        return None if row is None else _row(row)

    def put(self, document: dict, recipe_id: Optional[str] = None, at: Optional[float] = None) -> tuple:
        """Store a checked document under its name: a new recipe, or with `recipe_id` the one of that id replaced
        (renamed when its name is another, or the same in another case). Returns (the recipe, whether it is new).
        KeyError for an id no recipe has; NameTaken for a name another recipe holds, case set aside."""
        name, text = document['name'], json.dumps(document, ensure_ascii=False, separators=(',', ':'))
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            taken = conn.execute('SELECT id, name FROM recipes WHERE casefold(name)=casefold(?)', (name,)).fetchone()
            if taken is not None and taken[0] != recipe_id:
                raise NameTaken(taken[1], taken[0])
            if recipe_id is None:
                recipe_id, created = str(uuid.uuid4()), True
                conn.execute('INSERT INTO recipes(id, name, document, format, created_at, updated_at) '
                             'VALUES (?, ?, ?, ?, ?, ?)', (recipe_id, name, text, document['format'], at, at))
            else:
                created = False
                if conn.execute('UPDATE recipes SET name=?, document=?, format=?, updated_at=? WHERE id=?',
                                (name, text, document['format'], at, recipe_id)).rowcount == 0:
                    raise KeyError(recipe_id)
            row = conn.execute('SELECT * FROM recipes WHERE id=?', (recipe_id,)).fetchone()
            conn.commit()
        return _row(row), created

    def delete(self, recipe_id: str) -> bool:
        with self._get_conn() as conn:
            deleted = conn.execute('DELETE FROM recipes WHERE id=?', (recipe_id,)).rowcount > 0
            conn.commit()
        return deleted
