"""The configured hosts. Their keys are in the keyring; a row names its key by `credential_id`."""
from typing import Any, Dict, List, Optional

from .settings_store import short_name_for
from .store_common import Repository


def _host(row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "hostname": row["hostname"],
        "provider": row["provider"],
        "credential_id": row["credential_id"],
        "default": bool(row["is_default"]),
        # Whether another of the host's models may answer a request its model declines, where its type can (WP-245).
        "refusal_fallback": bool(row["refusal_fallback"]),
        # Whether what an agent's run caches there is kept an hour, where its type can (WP-350).
        "cache_hour": bool(row["cache_hour"]),
        # Whether a request goes only to providers that keep nothing of it, and only to those that do not train on it, and
        # the region its model runs in (None for any), where its type can say so (WP-352).
        "keep_nothing": bool(row["keep_nothing"]),
        "no_training": bool(row["no_training"]),
        "region": row["region"] or None,
        # The most US dollars a million input and a million output tokens of a chat model may cost, None for no ceiling
        # (WP-353).
        "max_input_price": row["max_input_price"],
        "max_output_price": row["max_output_price"]
    }


class HostDatabase(Repository):
    def get_all_hosts(self) -> List[Dict[str, Any]]:
        """Returns all configured hosts from database."""
        with self._get_conn() as conn:
            cursor = conn.execute("SELECT * FROM hosts")
            return [_host(row) for row in cursor.fetchall()]

    def get_host(self, host_id: str) -> Optional[Dict[str, Any]]:
        """Returns a specific host by its ID."""
        with self._get_conn() as conn:
            cursor = conn.execute("SELECT * FROM hosts WHERE id = ?", (host_id,))
            row = cursor.fetchone()
            return _host(row) if row else None

    def add_host(self, host_id: str, name: str, hostname: str, is_default: bool,
                 provider='ollama', credential_id=None) -> None:
        """Adds a host to database, with a short name made from its name."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            taken = [row[0] for row in conn.execute('SELECT short_name FROM hosts WHERE short_name IS NOT NULL')]
            conn.execute(
                "INSERT INTO hosts (id, name, hostname, is_default, provider, credential_id, short_name) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (host_id, name, hostname, 1 if is_default else 0, provider, credential_id, short_name_for(name, taken))
            )
            conn.commit()

    def update_host(self, host_id: str, name: str, hostname: str, is_default: bool,
                    provider=None, credential_id=None) -> None:
        """Updates an existing host configuration."""
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE hosts SET name = ?, hostname = ?, is_default = ? WHERE id = ?",
                (name, hostname, 1 if is_default else 0, host_id)
            )
            if provider is not None:
                conn.execute('UPDATE hosts SET provider = ?, credential_id = ? WHERE id = ?',
                             (provider, credential_id, host_id))
            conn.commit()

    def set_default_host(self, host_id: str) -> None:
        """Sets a host as the default, clearing other defaults. A host removed meanwhile changes nothing."""
        with self._get_conn() as conn:
            conn.execute("UPDATE hosts SET is_default = (id = ?) WHERE EXISTS (SELECT 1 FROM hosts WHERE id = ?)",
                         (host_id, host_id))
            conn.commit()

    def delete_host(self, host_id: str) -> None:
        """Deletes a host configuration."""
        with self._get_conn() as conn:
            conn.execute("DELETE FROM hosts WHERE id = ?", (host_id,))
            conn.commit()
