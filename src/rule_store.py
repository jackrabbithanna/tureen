"""The remembered answers to approvals (`approval_rules`): adding one, finding those that match a call, listing,
removing and marking one used.

Version 20 rebuilds the table that version 18 made, since SQLite cannot change a CHECK: a fourth kind, `site`, for
a tool's calls to one host name, and a `tool` rule that names no host and no model, for a tool that uses none.

A rule with the profile '' covers the user's own work (tabs, commands, agent runs), and never an outside MCP
client; one with `mcp` covers only those (S19). A `deny` wins over an `allow`. Rules are read live: nothing here is
cached. A change is told to the settings store's subscribers as `SettingsChange('approval_rules', row=id)`.
"""
import json
import logging
import time
from typing import Iterable, Optional, Sequence

from .settings_descriptors import PROFILES
from .settings_store import SET_BY, SettingsChange
from .store_common import Repository

log = logging.getLogger(__name__)

KINDS = ('tool', 'mcp_tool', 'command', 'site')
EFFECTS = ('allow', 'deny')
# '' for every profile but `mcp`; `mcp` for outside MCP clients alone.
RULE_PROFILES = ('', 'mcp')
COLUMNS = ('id', 'kind', 'effect', 'profile', 'tool', 'host_id', 'model', 'server_id', 'prefix', 'site', 'added_by',
           'added_ref', 'added_profile', 'added_at', 'last_used_at')

TABLE = '''CREATE TABLE approval_rules(
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('tool', 'mcp_tool', 'command', 'site')),
    effect TEXT NOT NULL DEFAULT 'allow' CHECK(effect IN ('allow', 'deny')),
    profile TEXT NOT NULL DEFAULT '' CHECK(profile IN ('', 'mcp')),
    tool TEXT,
    host_id TEXT REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT,
    server_id TEXT REFERENCES mcp_servers(id) ON DELETE CASCADE,
    prefix TEXT,
    site TEXT,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_profile TEXT,
    added_at REAL NOT NULL,
    last_used_at REAL,
    CHECK((kind = 'tool' AND tool IS NOT NULL AND (host_id IS NULL) = (model IS NULL)
           AND server_id IS NULL AND prefix IS NULL AND site IS NULL)
       OR (kind = 'mcp_tool' AND tool IS NOT NULL AND server_id IS NOT NULL
           AND host_id IS NULL AND model IS NULL AND prefix IS NULL AND site IS NULL)
       OR (kind = 'command' AND prefix IS NOT NULL
           AND tool IS NULL AND host_id IS NULL AND model IS NULL AND server_id IS NULL AND site IS NULL)
       OR (kind = 'site' AND tool IS NOT NULL AND site IS NOT NULL AND site <> '' AND site = lower(site)
           AND host_id IS NULL AND model IS NULL AND server_id IS NULL AND prefix IS NULL)))'''
INDEX = '''CREATE UNIQUE INDEX approval_rules_key ON approval_rules(
    profile, kind, ifnull(tool, ''), ifnull(host_id, ''), ifnull(model, ''), ifnull(server_id, ''), ifnull(prefix, ''),
    ifnull(site, ''))'''
# The columns version 18 made, copied whole into version 20's table.
KEPT = ', '.join(name for name in COLUMNS if name != 'site')


def migrate_rules(conn, progress=None):
    """Version 20: `approval_rules` made again with the `site` kind and a tool rule with no model, every row kept
    with its id. The old table is renamed first, so the new one's SQL is written as `TABLE` is."""
    conn.execute('DROP INDEX approval_rules_key')
    conn.execute('ALTER TABLE approval_rules RENAME TO approval_rules_v18')
    conn.execute(TABLE)
    conn.execute(f'INSERT INTO approval_rules({KEPT}) SELECT {KEPT} FROM approval_rules_v18')
    conn.execute('DROP TABLE approval_rules_v18')
    conn.execute(INDEX)


def verdict(rules: Iterable[dict]) -> Optional[str]:
    """What the matching `rules` say together: 'deny' if any denies, else 'allow' if any allows, else None."""
    effects = {rule['effect'] for rule in rules}
    return 'deny' if 'deny' in effects else 'allow' if 'allow' in effects else None


def site_name(site) -> str:
    """A site as rules hold it: the host name in lower case. ValueError for an empty one."""
    if not isinstance(site, str) or not site.strip():
        raise ValueError('A site rule names a host')
    return site.strip().lower()


def _words(words) -> list:
    if (isinstance(words, (str, bytes)) or not isinstance(words, Sequence) or not words
            or not all(isinstance(word, str) and word for word in words)):
        raise ValueError('A command rule names a list of words')
    return list(words)


def _named(value) -> bool:
    return isinstance(value, str) and bool(value)


def _shape(kind, tool, host_id, model, server_id, prefix, site) -> tuple:
    """The columns a rule of `kind` fills, checked: (tool, host_id, model, server_id, prefix, site)."""
    given = {'tool': tool, 'host_id': host_id, 'model': model, 'server_id': server_id, 'prefix': prefix, 'site': site}
    fills = {'tool': ('tool', 'host_id', 'model'), 'mcp_tool': ('tool', 'server_id'), 'command': ('prefix',),
             'site': ('tool', 'site')}
    if kind not in fills:
        raise ValueError(f'Unknown kind of rule {kind!r}')
    extra = [name for name, value in given.items() if value is not None and name not in fills[kind]]
    if extra:
        raise ValueError(f'A {kind} rule does not name {extra[0]}')
    if kind == 'command':
        return None, None, None, None, json.dumps(_words(prefix)), None
    if not _named(tool):
        raise ValueError(f'A {kind} rule names a tool')
    if kind == 'tool':
        if (host_id is None) != (model is None) or host_id is not None and not (_named(host_id) and _named(model)):
            raise ValueError('A tool rule names a host and a model, or neither')
        return tool, host_id, model, None, None, None
    if kind == 'mcp_tool':
        if not _named(server_id):
            raise ValueError('An mcp_tool rule names a server')
        return tool, None, None, server_id, None, None
    return tool, None, None, None, None, site_name(site)


def _row(row) -> dict:
    found = dict(row)
    if found['prefix'] is not None:
        found['prefix'] = json.loads(found['prefix'])
    return found


class RuleDatabase(Repository):
    """The rules over the shared connections; changes are told through `settings` (a `SettingsDatabase`).
    Callers write on the writer thread."""

    def __init__(self, connections, settings):
        super().__init__(connections)
        self.settings = settings

    def add(self, kind, effect='allow', profile='', tool=None, host_id=None, model=None, server_id=None, prefix=None,
            site=None, added_by='approval', added_ref=None, added_profile=None, at=None, keep_deny=False) -> int:
        """Remember an answer; the rule's id. `prefix` is a list of words; `site` a host name, kept in lower case.

        A rule that is already there (the same profile, kind and what it names) stays one row with its id: with the
        same effect nothing changes; with the other, the new effect replaces the old, with how and when it arrived,
        and it counts as never used; but with `keep_deny`, an `allow` given for a rule that denies leaves the deny as
        it is (and is logged), as an answer of "always" never undoes a "never". KeyError for a host or a server that
        is not there; ValueError for a rule malformed for its kind.
        """
        if effect not in EFFECTS:
            raise ValueError(f'Unknown effect {effect!r}')
        if profile not in RULE_PROFILES:
            raise ValueError(f'Unknown profile of a rule {profile!r}')
        if added_by not in SET_BY:
            raise ValueError(f'Unknown origin {added_by!r}')
        if added_profile is not None and added_profile not in PROFILES:
            raise ValueError(f'Unknown profile {added_profile!r}')
        named = _shape(kind, tool, host_id, model, server_id, prefix, site)
        at = time.time() if at is None else at

        def work(conn):
            if host_id is not None and not conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone():
                raise KeyError(host_id)
            if server_id is not None and not conn.execute('SELECT 1 FROM mcp_servers WHERE id=?',
                                                          (server_id,)).fetchone():
                raise KeyError(server_id)
            old = conn.execute('''SELECT id, effect FROM approval_rules WHERE profile=? AND kind=? AND tool IS ?
                                  AND host_id IS ? AND model IS ? AND server_id IS ? AND prefix IS ? AND site IS ?''',
                               (profile, kind, *named)).fetchone()
            if old is None:
                return conn.execute(
                    '''INSERT INTO approval_rules(kind, effect, profile, tool, host_id, model, server_id, prefix, site,
                       added_by, added_ref, added_profile, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (kind, effect, profile, *named, added_by, added_ref, added_profile, at)).lastrowid, True
            if old['effect'] == effect:
                return old['id'], False
            if keep_deny and old['effect'] == 'deny':
                log.info('The rule %s denies; an allow for it from %s is not written', old['id'], added_ref)
                return old['id'], False
            conn.execute('''UPDATE approval_rules SET effect=?, added_by=?, added_ref=?, added_profile=?, added_at=?,
                            last_used_at=NULL WHERE id=?''',
                         (effect, added_by, added_ref, added_profile, at, old['id']))
            return old['id'], True
        return self._write(work)[0]

    def _write(self, work) -> tuple:
        """Run `work(conn)` in one transaction; it gives (the rule's id, whether it changed), and a change is told."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rule_id, changed = work(conn)
            conn.commit()
        if changed:
            self.settings.tell(SettingsChange('approval_rules', row=rule_id))
        return rule_id, changed

    def matching(self, profile, tool=None, host_id=None, model=None, server_id=None, command=None,
                 site=None) -> list:
        """The rules that match a call, oldest first; `verdict` reads them together.

        The facts of the call: its `profile` (`tab`, `cli`, `mcp` or `agent`); the tool's name; the host and model it
        uses, or neither; the outside server whose tool it is; the command it runs, as a list of words; the site it
        reaches. A `tool` rule matches the same tool of Tureen's with the same host and model (a rule naming neither
        matches only a call that uses none); `mcp_tool`, the same server and tool; `command`, a command whose first
        words are the rule's, word by word; `site`, the same tool of Tureen's and the same host name, whole.
        """
        if profile not in PROFILES:
            raise ValueError(f'Unknown profile {profile!r}')
        site = site.strip().lower() if isinstance(site, str) and site.strip() else None
        words = list(command) if command is not None else None
        with self._get_conn() as conn:
            rows = conn.execute(
                '''SELECT * FROM approval_rules WHERE profile=? AND (
                       (kind='tool' AND ? IS NULL AND tool=? AND host_id IS ? AND model IS ?)
                    OR (kind='mcp_tool' AND server_id=? AND tool=?)
                    OR (kind='site' AND ? IS NULL AND tool=? AND site=?)
                    OR (kind='command' AND ?)) ORDER BY id''',
                ('mcp' if profile == 'mcp' else '', server_id, tool, host_id, model, server_id, tool, server_id, tool,
                 site, words is not None)).fetchall()
        found = [_row(row) for row in rows]
        return [rule for rule in found
                if rule['kind'] != 'command' or words is not None and words[:len(rule['prefix'])] == rule['prefix']]

    def rules(self, kind=None, profile=None) -> list:
        """Every rule, oldest first; only those of `kind`, and of `profile` ('' or 'mcp'), where given."""
        with self._get_conn() as conn:
            rows = conn.execute('''SELECT * FROM approval_rules WHERE (? IS NULL OR kind=?) AND (? IS NULL OR profile=?)
                                   ORDER BY id''', (kind, kind, profile, profile)).fetchall()
        return [_row(row) for row in rows]

    def get(self, rule_id) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM approval_rules WHERE id=?', (rule_id,)).fetchone()
        return None if row is None else _row(row)

    def remove(self, rule_id) -> bool:
        """Forget a rule; whether there was one."""
        return self._write(lambda conn: (rule_id, conn.execute('DELETE FROM approval_rules WHERE id=?',
                                                               (rule_id,)).rowcount > 0))[1]

    def mark_used(self, rule_ids, at=None) -> int:
        """Note that these rules decided a call now; how many are still there. Told to no subscriber: a rule
        settles every call it matches, and its last use is read when the rules are listed."""
        at = time.time() if at is None else at
        ids = list(rule_ids)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            count = sum(conn.execute('UPDATE approval_rules SET last_used_at=? WHERE id=?', (at, rule_id)).rowcount
                        for rule_id in ids)
            conn.commit()
        return count
