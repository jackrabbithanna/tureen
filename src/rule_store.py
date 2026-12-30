"""The remembered answers to approvals (`approval_rules`): adding one, finding those that match a call, listing,
removing and marking one used.

Four kinds: `tool`, which names a host and a model, or neither for a tool that uses none; `mcp_tool`, an outside
server's tool; `command`, by its first words; and `site`, a tool's calls to one host name.

A rule with the profile '' covers the user's own work (tabs, commands, agent runs), and never an outside MCP
client's own call; one with `mcp` covers only those clients (S19). Of an agent's run such
a client started (WP-359) the deny rules of both hold, and the allow rules of `mcp` alone (`matching`'s `own_denies`).

**A rule for everywhere or a project's** (step 23, WP-439). A rule with a `project_id` is that project's alone: it reaches a
call only of a run that began there, and never one of a profile `mcp` call, whoever says what project it is of. The project is
part of what a rule is (`approval_rules_key`), so the same rule stands for two projects and for everywhere side by side, and no
write to one touches another. Deleting the project deletes its rules, by the table, and none becomes one for everywhere.
A project's `allow` for a command keeps the folders it was given for (`folders`, real paths), and holds only where the command
works inside one of those and inside a folder the project has now (`holds_in`, the one function that says so). They are not
edited when the project's folders change: one it no longer has stops there, and one put back holds there again; with none left
the rule stays and holds nowhere. A project's `deny`, and its `allow` of every other kind, hold in any folder.

A `deny` wins over an `allow` (`verdict`, and the policy's third step) among all the rules that reach a call: so a Never for
everywhere wins over what a project allows, and a project's Never over what is allowed everywhere.

Rules are read live: nothing here is cached. A change is told to the settings store's subscribers as `SettingsChange('approval_rules', row=id)`.
"""
import json
import logging
import time
from typing import Iterable, Optional, Sequence

from .settings_descriptors import PROFILES
from .settings_store import SET_BY, SettingsChange
from .store_common import Repository
from .tools.paths import within

log = logging.getLogger(__name__)

KINDS = ('tool', 'mcp_tool', 'command', 'site')
EFFECTS = ('allow', 'deny')
# '' for every profile but `mcp`; `mcp` for outside MCP clients alone.
RULE_PROFILES = ('', 'mcp')
COLUMNS = ('id', 'kind', 'effect', 'profile', 'tool', 'host_id', 'model', 'server_id', 'prefix', 'site', 'added_by',
           'added_ref', 'added_profile', 'added_at', 'last_used_at', 'project_id', 'folders')

# The table and its key as version 47 makes them; `PROJECT_MIGRATION` gives both their projects.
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
# Version 60: a rule may be a project's. The rules there are stay as they are, for everywhere, with their ids and times. The
# folders are in the rule's row, not in a table of their own, so that one statement reads a rule whole, and the table itself
# holds that an allowance for a command of a project has some and that no other rule does.
PROJECT_MIGRATION = '''
ALTER TABLE approval_rules ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE CASCADE
    CHECK(project_id IS NULL OR profile = '');
ALTER TABLE approval_rules ADD COLUMN folders TEXT CHECK(CASE
    WHEN project_id IS NULL OR kind <> 'command' OR effect <> 'allow' THEN folders IS NULL
    WHEN folders IS NULL OR NOT json_valid(folders) THEN 0
    ELSE json_type(folders) = 'array' AND json_array_length(folders) > 0 END);
DROP INDEX approval_rules_key;
CREATE UNIQUE INDEX approval_rules_key ON approval_rules(
    profile, kind, ifnull(tool, ''), ifnull(host_id, ''), ifnull(model, ''), ifnull(server_id, ''), ifnull(prefix, ''),
    ifnull(site, ''), ifnull(project_id, ''));
CREATE INDEX approval_rules_project ON approval_rules(project_id);
'''
# Every read of a rule: its row, with the folders its project has now (`_row`).
_SELECT = '''SELECT r.*, p.folder AS project_folder, p.folders AS project_folders
             FROM approval_rules r LEFT JOIN projects p ON p.id=r.project_id'''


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


def holds_in(given: Iterable[str], have: Iterable[str]) -> list:
    """Where a project's allowance for a command holds: given for the folders `given`, in a project that has the folders `have`
    now. What is inside both, each a real path as it was kept, and never resolved again: the inner of two that lie in one
    another, so [] is nowhere. An entry that is no whole path's text is no folder, on either side. The match goes by this, and so
    does whatever says where such a rule holds."""
    have = [each for each in have if _whole(each)]
    found: dict = {}
    for one in filter(_whole, given):
        for other in have:
            if within(one, other):
                found[one] = None
            elif within(other, one):
                found[other] = None
    return list(found)


def _whole(path) -> bool:
    """Whether an entry of a rule's folders is a folder at all: the text of a whole path."""
    return isinstance(path, str) and path.startswith('/')


def _folders(folders) -> str:
    """The folders of a project's allowance for a command, as the row keeps them: each once, a whole path."""
    if isinstance(folders, (str, bytes)) or not isinstance(folders, Sequence) or not folders or not all(map(_whole, folders)):
        raise ValueError('A project\'s allowance for a command names the folders it was given for')
    return json.dumps(list(dict.fromkeys(folders)))


# The rules said in the log to keep something that is no folder, by their ids and what they keep: each once, as a rule is read
# at every call.
_said: set = set()


def _row(row) -> dict:
    """A rule as it is read (`_SELECT`): its columns, and `holds_in`, for a project's allowance for a command the folders it
    holds in now, None for every other rule. What its row keeps among its `folders` that is none, which `add` never writes, is
    left out and logged, so that a rule of no other folder holds nowhere and is listed all the same."""
    found = dict(row)
    if found['prefix'] is not None:
        found['prefix'] = json.loads(found['prefix'])
    main, further = found.pop('project_folder'), found.pop('project_folders')
    found['holds_in'] = None
    if found['folders'] is not None:
        said, kept = (found['id'], found['folders']), json.loads(found['folders'])
        found['folders'] = [path for path in kept if _whole(path)]
        if len(found['folders']) < len(kept) and said not in _said:
            _said.add(said)
            log.warning('The rule %s of a project keeps what is no folder; it does not hold for that', found['id'])
        have = [*([main] if main is not None else []), *(json.loads(further) if further else [])]
        found['holds_in'] = holds_in(found['folders'], have)
    return found


class RuleDatabase(Repository):
    """The rules over the shared connections; changes are told through `settings` (a `SettingsDatabase`).
    Callers write on the writer thread."""

    def __init__(self, connections, settings):
        super().__init__(connections)
        self.settings = settings

    def add(self, kind, effect='allow', profile='', tool=None, host_id=None, model=None, server_id=None, prefix=None,
            site=None, added_by='approval', added_ref=None, added_profile=None, at=None, keep_deny=False,
            project_id=None, folders=None) -> int:
        """Remember an answer; the rule's id. `prefix` is a list of words; `site` a host name, kept in lower case.

        A rule that is already there (the same profile, kind and what it names) stays one row with its id: with the
        same effect nothing changes; with the other, the new effect replaces the old, with how and when it arrived,
        and it counts as never used; but with `keep_deny`, an `allow` given for a rule that denies leaves the deny as
        it is (and is logged), as an answer of "always" never undoes a "never". KeyError for a host, a server or a
        project that is not there; ValueError for a rule malformed for its kind.

        `project_id` makes it that project's rule, of the profile '' alone; the rule for everywhere that names the same
        is another, and neither changes the other. `folders`, real paths, go with a project's `allow` for a command, and
        with no other rule: those it is given for. Given again, the rule has these beside the ones it had.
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
        if project_id is not None and (not _named(project_id) or profile != ''):
            raise ValueError('A project\'s rule names the project, and is for the user\'s own work')
        kept = None
        if project_id is not None and kind == 'command' and effect == 'allow':
            kept = _folders(folders)
        elif folders is not None:
            raise ValueError('Only a project\'s allowance for a command names folders')
        at = time.time() if at is None else at

        def work(conn):
            if host_id is not None and not conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone():
                raise KeyError(host_id)
            if server_id is not None and not conn.execute('SELECT 1 FROM mcp_servers WHERE id=?',
                                                          (server_id,)).fetchone():
                raise KeyError(server_id)
            if project_id is not None and not conn.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
                raise KeyError(project_id)
            old = conn.execute('''SELECT id, effect, folders FROM approval_rules WHERE profile=? AND kind=? AND tool IS ?
                                  AND host_id IS ? AND model IS ? AND server_id IS ? AND prefix IS ? AND site IS ?
                                  AND project_id IS ?''', (profile, kind, *named, project_id)).fetchone()
            if old is None:
                return conn.execute(
                    '''INSERT INTO approval_rules(kind, effect, profile, tool, host_id, model, server_id, prefix, site,
                       added_by, added_ref, added_profile, added_at, project_id, folders)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (kind, effect, profile, *named, added_by, added_ref, added_profile, at, project_id, kept)).lastrowid, True
            if old['effect'] == effect:
                both = None if kept is None else _folders([*filter(_whole, json.loads(old['folders'])), *json.loads(kept)])
                if both == old['folders']:
                    return old['id'], False
                conn.execute('UPDATE approval_rules SET folders=? WHERE id=?', (both, old['id']))
                return old['id'], True
            if keep_deny and old['effect'] == 'deny':
                log.info('The rule %s denies; an allow for it from %s is not written', old['id'], added_ref)
                return old['id'], False
            conn.execute('''UPDATE approval_rules SET effect=?, added_by=?, added_ref=?, added_profile=?, added_at=?,
                            last_used_at=NULL, folders=? WHERE id=?''',
                         (effect, added_by, added_ref, added_profile, at, kept, old['id']))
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
                 site=None, own_denies=False, project_id=None, folder=None) -> list:
        """The rules that match a call, oldest first; `verdict` reads them together.

        The facts of the call: its `profile` (`tab`, `cli`, `mcp` or `agent`); the tool's name; the host and model it
        uses, or neither; the outside server whose tool it is; the command it runs, as a list of words; the site it
        reaches. A `tool` rule matches the same tool of Tureen's with the same host and model (a rule naming neither
        matches only a call that uses none); `mcp_tool`, the same server and tool; `command`, a command whose first
        words are the rule's, word by word; `site`, the same tool of Tureen's and the same host name, whole.

        `own_denies`, for a call of profile `mcp`: the deny rules of the user's own work match too, and never its allow
        rules. What the user refused their agent holds when an outside client starts it; what they allowed it does not.

        `project_id` is the project the call's run began in, None for none: its rules match as well, by the same facts, and
        those of no other project. For a call of profile `mcp` it is not read. `folder` is the real path of the folder a
        `command` works in: a project's `allow` for one matches only inside a folder of `holds_in`, and with none given,
        nowhere; its `deny` matches whatever the folder.
        """
        if profile not in PROFILES:
            raise ValueError(f'Unknown profile {profile!r}')
        site = site.strip().lower() if isinstance(site, str) and site.strip() else None
        words = list(command) if command is not None else None
        if profile == 'mcp':
            project_id = None  # no rule of a project reaches a call an outside client is behind
        with self._get_conn() as conn:
            rows = conn.execute(
                _SELECT + ''' WHERE ((r.project_id IS NULL AND (r.profile=? OR (? AND r.profile='' AND r.effect='deny')))
                                 OR r.project_id=?) AND (
                       (r.kind='tool' AND ? IS NULL AND r.tool=? AND r.host_id IS ? AND r.model IS ?)
                    OR (r.kind='mcp_tool' AND r.server_id=? AND r.tool=?)
                    OR (r.kind='site' AND ? IS NULL AND r.tool=? AND r.site=?)
                    OR (r.kind='command' AND ?)) ORDER BY r.id''',
                ('mcp' if profile == 'mcp' else '', bool(own_denies), project_id, server_id, tool, host_id, model, server_id,
                 tool, server_id, tool, site, words is not None)).fetchall()
        return [rule for rule in map(_row, rows) if rule['kind'] != 'command' or words is not None
                and words[:len(rule['prefix'])] == rule['prefix'] and (rule['holds_in'] is None or folder is not None
                                                                      and any(within(folder, one) for one in rule['holds_in']))]

    def rules(self, kind=None, profile=None, project_id=None) -> list:
        """Every rule for everywhere, oldest first, or with `project_id` every one of that project's, and never both, so that
        no list shows one as the other; only those of `kind`, and of `profile` ('' or 'mcp'), where given."""
        with self._get_conn() as conn:
            rows = conn.execute(_SELECT + ''' WHERE r.project_id IS ? AND (? IS NULL OR r.kind=?)
                                             AND (? IS NULL OR r.profile=?) ORDER BY r.id''',
                                (project_id, kind, kind, profile, profile)).fetchall()
        return [_row(row) for row in rows]

    def in_projects(self) -> int:
        """How many rules are a project's, of whichever: what a list of those for everywhere leaves out."""
        with self._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM approval_rules WHERE project_id IS NOT NULL').fetchone()[0]

    def of_servers(self) -> dict:
        """How many rules name each outside server, by its id, a project's and those for everywhere together: what goes with
        a server that is removed or becomes another program (`mcp_servers`)."""
        with self._get_conn() as conn:
            return dict(map(tuple, conn.execute('SELECT server_id, count(*) FROM approval_rules WHERE server_id IS NOT NULL '
                                                'GROUP BY server_id')))

    def get(self, rule_id) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute(_SELECT + ' WHERE r.id=?', (rule_id,)).fetchone()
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
