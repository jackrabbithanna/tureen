"""What the repositories share: the connection provider, and a table of documents kept under names (the recipes', the
saved agents')."""
import json
import time
import uuid
from typing import Optional


class Repository:
    """Persistence for one area of the schema, over the shared connections."""

    def __init__(self, connections):
        self.connections = connections

    def _get_conn(self):
        return self.connections.connection()


class NameTaken(ValueError):
    """Another row of the table has this name, case set aside: `name` as that row has it, and its `id`."""

    def __init__(self, name: str, row_id: str):
        super().__init__(name)
        self.name, self.id = name, row_id


def _row(row) -> dict:
    return {'id': row['id'], 'name': row['name'], 'document': json.loads(row['document']), 'format': row['format'],
            'created_at': row['created_at'], 'updated_at': row['updated_at']}


class NamedDocuments(Repository):
    """A table (`table`) of JSON documents, each under a name no other row has, case set aside (`casefold`: "Daily" and
    "daily" are one name): `id`, `name`, `document`, `format`, `created_at` and `updated_at`, and a unique index on the
    folded name, which needs the connections' `casefold` function to write the table. A document is checked before it
    is put; the table keeps it as it is given, with the format it was written in, and refuses a name another row holds.
    Callers write on the writer thread."""

    table = ''

    def every(self) -> list:
        """Every row, by name, case aside."""
        with self._get_conn() as conn:
            rows = conn.execute(f'SELECT * FROM {self.table} ORDER BY casefold(name), name').fetchall()
        return [_row(row) for row in rows]

    def get(self, row_id: str) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute(f'SELECT * FROM {self.table} WHERE id=?', (row_id,)).fetchone()
        return None if row is None else _row(row)

    def named(self, name: str) -> Optional[dict]:
        """The row of this name, case set aside."""
        with self._get_conn() as conn:
            row = conn.execute(f'SELECT * FROM {self.table} WHERE casefold(name)=casefold(?)', (name,)).fetchone()
        return None if row is None else _row(row)

    def put(self, document: dict, row_id: Optional[str] = None, at: Optional[float] = None) -> tuple:
        """Store a checked document under its name: a new row, or with `row_id` the one of that id replaced (renamed
        when its name is another, or the same in another case). Returns (the row, whether it is new). KeyError for an
        id no row has; NameTaken for a name another row holds, case set aside."""
        name, text = document['name'], json.dumps(document, ensure_ascii=False, separators=(',', ':'))
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            taken = conn.execute(f'SELECT id, name FROM {self.table} WHERE casefold(name)=casefold(?)',
                                 (name,)).fetchone()
            if taken is not None and taken[0] != row_id:
                raise NameTaken(taken[1], taken[0])
            if row_id is None:
                row_id, created = str(uuid.uuid4()), True
                conn.execute(f'INSERT INTO {self.table}(id, name, document, format, created_at, updated_at) '
                             'VALUES (?, ?, ?, ?, ?, ?)', (row_id, name, text, document['format'], at, at))
            else:
                created = False
                if conn.execute(f'UPDATE {self.table} SET name=?, document=?, format=?, updated_at=? WHERE id=?',
                                (name, text, document['format'], at, row_id)).rowcount == 0:
                    raise KeyError(row_id)
            row = conn.execute(f'SELECT * FROM {self.table} WHERE id=?', (row_id,)).fetchone()
            conn.commit()
        return _row(row), created

    def delete(self, row_id: str) -> bool:
        with self._get_conn() as conn:
            deleted = conn.execute(f'DELETE FROM {self.table} WHERE id=?', (row_id,)).rowcount > 0
            conn.commit()
        return deleted
