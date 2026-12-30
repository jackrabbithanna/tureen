"""The history's questions, each read from the run store alone: the sessions listed, those a search finds, title
completions, and the drafts. Each takes plain arguments and gives plain data, so it can be asked through a call.

The window's sidebar and its search show the history's sessions alone, origin `window`: what a command made (origin
`cli`, or `mcp` for an outside client) is the activity record's, listed by `session_page` with its origin, until a
command's `--save` moves it to the history. A quick ask's session (origin `quick`) is in no list, search or count
here, until Continue moves it to the history."""
from gettext import gettext as _
import json
import re
import unicodedata
from typing import Any


CATEGORIES = ('drafts', 'pinned', 'chat', 'comparison', 'conversation', 'decision', 'image', 'agent')
# The kinds of session the history lists, finds, completes, pins, clears and exports. A single response's
# session (`generate`) is in the run store too, but lives only while its tab is open.
LISTED = CATEGORIES[2:]
# The modes of the drafts it lists: each listed kind's, and a tab of single responses', whose drafts have no session.
DRAFT_MODES = (*LISTED, 'generate')
# The origin of the history's sessions; the activity record's are the others' (`ACTIVITY`), and a `tool` run's of
# any origin, listed with them (`ACTIVITY_KINDS`).
HISTORY = 'window'
COMMAND = 'cli'
ACTIVITY = (COMMAND, 'mcp')
# A quick ask's session: a chat no list shows, deleted as its window closes and swept as the daemon starts.
QUICK = 'quick'
# The origins a listing may ask for: every one but `QUICK`.
LISTABLE = (HISTORY, *ACTIVITY)
ACTIVITY_KINDS = ('tool',)
# Rows of a group shown before Show more; one more is read, to know whether there are more.
SHOWN = 5
COMPLETIONS = 8
# The projects a sidebar has a group for: this many, those used last in its section, and each other one of which a session there waits.
PROJECTS = 5
# `session_page` with nothing said of a project, which None says something of.
ANY_PROJECT: Any = object()


def display_chat_title(title):
    """Localize the database's automatic-title marker only when displaying it."""
    return _('New Chat') if title == 'New Chat' else title


def folded_words(text):
    """The words of a text or of a query, case and accents aside."""
    normalized = unicodedata.normalize('NFD', text.casefold())
    return re.findall(r'\w+', ''.join(c for c in normalized if not unicodedata.combining(c)))


def words_begin(needles, text):
    """Whether each of the words `needles` (`folded_words` of a query; none finds nothing) begins a word of `text`, whatever
    their case and accents."""
    words = folded_words(text or '')
    return bool(needles) and all(any(word.startswith(needle) for word in words) for needle in needles)


def match_expression(query):
    """The FTS expression for a query: each word as a literal prefix, all required. Empty for a query of no words.
    The desktop search's reader (`search_reader`) matches with it too."""
    terms = re.findall(r'\w+', query, re.UNICODE)
    return ' AND '.join('"' + term.replace('"', '""') + '"*' for term in terms)


def agent_column(messages='d'):
    """The name of the sub-agent whose message a search found, beside the session's title (WP-262), as `agent`, over
    sessions `s` and the message's row `messages`: in an agent's session a message row has a name only where a
    sub-agent wrote it (`run_derived`)."""
    return f"CASE WHEN s.kind='agent' THEN {messages}.name END AS agent"


def agent_snippet(agent, snippet):
    """A found message's text, after the name of the sub-agent that wrote it where one did."""
    return _('{0}: {1}').format(agent, snippet) if agent and snippet else snippet


def named(row):
    """A row a search found, its `agent` (`agent_column`) taken out and put before its snippet."""
    agent = row.pop('agent', None)
    row['snippet'] = agent_snippet(agent, row.get('snippet'))
    return row


def _listed(kinds):
    return tuple(kind for kind in (LISTED if kinds is None else kinds) if kind in LISTED)


def _marks(values):
    return '(' + ','.join('?' * len(values)) + ')'


def _limit(key, expanded):
    return -1 if key in expanded else SHOWN + 1


# A session's columns as a sidebar's group has them, where nothing was searched for.
_ROW = ("SELECT s.id,s.title,s.kind,s.is_pinned,s.updated_at,s.project_id,NULL AS match_uid,'' AS snippet")


def _groups(conn, kinds, expanded, select, params, loose=False):
    """The pinned group and one group a kind, each sized by itself, from `select` over sessions `s`; with `loose`, the kinds'
    are of the sessions in no project alone."""
    groups = {}
    for key in ('pinned', *kinds):
        if key == 'pinned':
            condition, values = 's.is_pinned=1 AND s.kind IN ' + _marks(kinds), kinds
        else:
            condition, values = 's.is_pinned=0 AND s.kind=?' + (' AND s.project_id IS NULL' if loose else ''), (key,)
        # The index by project, named: else a kind few sessions in no project have would be looked for among all there are.
        source = select + (' INDEXED BY sessions_of_project' if loose and key != 'pinned' else '')
        rows = conn.execute(source + ' WHERE ' + condition + ' AND s.origin=? ORDER BY s.updated_at DESC,s.id LIMIT ?',
                            (*params, *values, HISTORY, _limit(key, expanded))).fetchall()
        groups[key] = [dict(row) for row in rows]
    return groups


def project_groups(conn, kinds):
    """The projects' groups of a section whose sessions are of `kinds`, the project used last there first: for each of the
    `PROJECTS` used last and every other one with a session there that waits, {'project_id', 'rows': its sessions as
    `list_sessions` gives them, the first `SHOWN` that are not pinned, 'more': whether there are others, 'waiting': how many of
    its sessions there wait, a pinned one too}.
    An archived project has none, nor one whose sessions there are all pinned. Three queries, however many projects there are, and each finds a project's sessions by the
    index `sessions_of_project`."""
    from .session_states import project_counts
    ours = f's.kind IN {_marks(kinds)} AND s.origin=?'
    used = conn.execute(f'''SELECT p.id, (SELECT s.updated_at FROM sessions s INDEXED BY sessions_of_project
            WHERE s.project_id=p.id AND s.is_pinned=0 AND {ours} ORDER BY s.updated_at DESC LIMIT 1) AS last
        FROM projects p WHERE p.archived_at IS NULL ORDER BY last DESC,p.id''', (*kinds, HISTORY)).fetchall()
    used = [row['id'] for row in used if row['last'] is not None]
    if not used:
        return []
    waiting = {id: counts['waiting'] for id, counts in project_counts(conn, kinds=kinds).items()}
    groups = {id: dict(project_id=id, rows=[], more=False, waiting=waiting.get(id, 0))
              for at, id in enumerate(used) if at < PROJECTS or waiting.get(id)}
    for row in conn.execute(f'''{_ROW} FROM json_each(?) w CROSS JOIN sessions s WHERE s.id IN (
            SELECT s.id FROM sessions s INDEXED BY sessions_of_project WHERE s.project_id=w.value AND s.is_pinned=0 AND {ours}
                ORDER BY s.updated_at DESC,s.id LIMIT ?) ORDER BY w.key,s.updated_at DESC,s.id''',
                            (json.dumps(list(groups)), *kinds, HISTORY, SHOWN + 1)):
        group = groups[row['project_id']]
        if len(group['rows']) < SHOWN:
            group['rows'].append(dict(row))
        else:
            group['more'] = True
    return list(groups.values())


def list_sessions(connections, kinds=None, expanded=()):
    """The history's sessions of `kinds` (every listed kind without), newest first: {'pinned': rows, kind: rows}. The pinned
    are of any project or none; a kind's are those in no project (`project_groups` has the others).

    A group holds six rows, or all of them when its key is in `expanded`. A row is the session's `id`, `title`,
    `kind`, `is_pinned`, `updated_at` and `project_id`, with no `match_uid` and an empty `snippet`."""
    kinds = _listed(kinds)
    with connections.connection() as conn:
        return _groups(conn, kinds, expanded, _ROW + ' FROM sessions s', (), loose=True)


def search_sessions(connections, query, kinds=None, expanded=()):
    """The history's sessions of `kinds` whose title or a message matches every word of `query` as a prefix, grouped and
    sized as `list_sessions`. A row's `match_uid` is the message found (None for its title) and `snippet` the
    text around it, after the name of the sub-agent that wrote it where one did (`named`); a title match comes first. A session
    is found whatever its project, an archived one's too.
    A query with no words finds nothing."""
    kinds = _listed(kinds)
    expression = match_expression(query)
    if not expression:
        return {key: [] for key in ('pinned', *kinds)}
    select = f'''WITH matches AS MATERIALIZED (
            SELECT session_id,NULL AS match_uid,title AS snippet,0 AS priority,rowid AS ordinal
                FROM title_search WHERE title_search MATCH ?
            UNION ALL SELECT session_id,message_uid,snippet(message_search,2,'','', '…',20),1,rowid
                FROM message_search WHERE message_search MATCH ?),
        ranked AS (SELECT *,row_number() OVER (PARTITION BY session_id ORDER BY priority,ordinal) AS rank FROM matches)
        SELECT s.id,s.title,s.kind,s.is_pinned,s.updated_at,s.project_id,m.match_uid,m.snippet,{agent_column()}
        FROM sessions s JOIN ranked m ON m.session_id=s.id AND m.rank=1 LEFT JOIN messages d ON d.uid=m.match_uid'''
    with connections.connection() as conn:
        groups = _groups(conn, kinds, expanded, select, (expression, expression))
    for rows in groups.values():
        for row in rows:
            named(row)
    return groups


def list_drafts(connections, query='', modes=None, expanded=False):
    """The drafts of `modes` (every listed mode without), newest first: six, or all when `expanded`.

    A draft is listed once it holds work and while its session, if it has one, has no run; with `query`, only one
    whose text holds every word of it as a prefix, whatever its case and accents. A row is its `id`, `mode`, the
    `chat_id` of its session, `title` (its text's start, or the questions it holds), `updated_at` and `project_id`, its own or, for
    a session's draft, the session's."""
    modes = tuple(mode for mode in (DRAFT_MODES if modes is None else modes) if mode in DRAFT_MODES)
    with connections.connection() as conn:
        return _drafts(conn, query, modes, -1 if expanded else SHOWN + 1)


def _drafts(conn, query, modes, limit, field='d.text', after=None):
    needles = folded_words(query)
    conn.create_function('draft_matches', 1, lambda text: words_begin(needles, text), deterministic=True)
    # A draft with no text yet is named by the questions it holds, if any.
    named = '''substr(CASE WHEN length(trim(d.text))>0 THEN d.text ELSE coalesce(
            (SELECT group_concat(q.key,', ') FROM json_each(d.settings,'$.questions') q),'') END,1,80) AS title'''
    worked = '''(length(trim(d.text))>0 OR d.targets!='[]' OR json_extract(d.settings,'$._configured')=1
        OR coalesce(json_extract(d.settings,'$.questions'),'{}') NOT IN ('{}','[]')
        OR EXISTS (SELECT 1 FROM draft_artifacts a WHERE a.draft_id=d.id))'''
    sql = (f'''SELECT d.id,d.mode,d.session_id AS chat_id,{named},d.updated_at,
        coalesce(d.project_id,(SELECT s.project_id FROM sessions s WHERE s.id=d.session_id)) AS project_id FROM drafts d
        WHERE d.mode IN {_marks(modes)} AND {worked}
        AND (d.session_id IS NULL OR NOT EXISTS (SELECT 1 FROM runs r WHERE r.session_id=d.session_id))'''
           + (f' AND draft_matches({field})' if query.strip() else '')
           + (' AND (d.updated_at<? OR (d.updated_at=? AND d.id>?))' if after is not None else '')
           + ' ORDER BY d.updated_at DESC,d.id LIMIT ?')
    keyset = (after[0], after[0], after[1]) if after is not None else ()
    return [dict(row) for row in conn.execute(sql, (*modes, *keyset, limit))]


def title_completions(connections, query, kinds=None, modes=None):
    """Up to eight titles that complete `query`, newest first, each once: the history's sessions' of `kinds` whose title matches
    it, and drafts' of `modes` whose first 80 characters do. Each is its `title`, `kind` ('drafts' for a draft),
    `is_pinned` and `updated_at`."""
    kinds = _listed(kinds)
    modes = tuple(mode for mode in (DRAFT_MODES if modes is None else modes) if mode in DRAFT_MODES)
    expression = match_expression(query)
    if not expression:
        return []
    with connections.connection() as conn:
        found = [dict(row) for row in conn.execute(f'''SELECT s.title,s.kind,s.is_pinned,s.updated_at
            FROM (SELECT session_id AS id FROM title_search WHERE title_search MATCH ?) t
            JOIN sessions s ON s.id=t.id WHERE s.kind IN {_marks(kinds)} AND s.origin=?
            GROUP BY s.title ORDER BY max(s.updated_at) DESC,s.title LIMIT ?''',
                                                   (expression, *kinds, HISTORY, COMPLETIONS))]
        for row in _drafts(conn, query, modes, COMPLETIONS, 'substr(d.text,1,80)'):
            found.append(dict(title=row['title'], kind='drafts', is_pinned=False, updated_at=row['updated_at']))
    unique: dict = {}
    for item in sorted(found, key=lambda r: (-r['updated_at'], r['title'])):
        unique.setdefault(item['title'], item)
    return list(unique.values())[:COMPLETIONS]


def sidebar_snapshot(connections, query='', expanded=(), kinds=None, modes=None):
    """What a sidebar shows, in one read: {'groups': {'drafts': ..., 'pinned': ..., kind: ...}, 'projects':
    `project_groups`, none with a query, 'suggestions': ...}.

    The sessions are `search_sessions`' with a query and `list_sessions`' without, each with its `state` too; `kinds` and
    `modes` limit them and the drafts to a window section's own."""
    from .session_states import with_states
    with connections.connection() as conn:
        conn.execute('BEGIN')
        projects = []
        if query.strip():
            groups = search_sessions(connections, query, kinds, expanded)
        else:
            groups = list_sessions(connections, kinds, expanded)
            projects = project_groups(conn, _listed(kinds))
        groups['drafts'] = list_drafts(connections, query, modes, 'drafts' in expanded)
        suggestions = title_completions(connections, query, kinds, modes)
        with_states(conn, [row for key, rows in groups.items() if key != 'drafts' for row in rows]
                    + [row for group in projects for row in group['rows']])
    return dict(groups=groups, projects=projects, suggestions=suggestions)


def pin_session(connections, session_id, pinned):
    """Pin or unpin a listed session; whether there is one."""
    with connections.connection() as conn:
        changed = conn.execute(f'UPDATE sessions SET is_pinned=? WHERE id=? AND kind IN {_marks(LISTED)}',
                               (int(bool(pinned)), session_id, *LISTED)).rowcount
        conn.commit()
    return bool(changed)


def listed_sessions(connections, kinds=None, until=None):
    """The ids of every listed session of the history's (origin `window`, as the window shows them) of `kinds` (every
    listed kind without), made at or before `until` if given. A command's or an outside client's is not one."""
    kinds = _listed(kinds)
    with connections.connection() as conn:
        return [row[0] for row in conn.execute(
            f'SELECT id FROM sessions WHERE kind IN {_marks(kinds)} AND origin=? AND created_at<=?',
            (*kinds, HISTORY, float('inf') if until is None else until))]


def session_page(connections, kinds=None, pinned=None, origin=None, after=None, limit=50, project=ANY_PROJECT,
                 states=None):
    """Sessions of `kinds` newest made first, `limit` of them after the (created_at, id) `after`, and one more if there
    is one: a session's place never moves, so a listing read in pages while sessions are written sees each that
    stays exactly once. Each row is the session's whole row and its `state` (`session_states`). `kinds` are the listed ones
    and `tool`; without, every listed kind, and `tool` too when every origin asked is the activity's (`ACTIVITY`). `origin` is one origin or a
    list of them (the Activity window's `cli` and `mcp` together); without, every origin but a quick ask's, which is
    never listed.

    With `project`, the sessions of that project, or with None those in none: without `origin` the history's alone, the
    pinned first and then the one last active first, after the (is_pinned, updated_at, id) `after`. A session that is
    active or pinned while such a list is read in pages moves in it, so its reader reads it anew when it hears of that.
    With `states` too, only those in one of these states, None for in none; it is asked beside `project` alone."""
    from .session_states import in_states, with_states
    of_project = project is not ANY_PROJECT
    origins = ((HISTORY,) if of_project else LISTABLE) if origin is None else (origin,) if isinstance(origin, str) else tuple(origin)
    origins = tuple(each for each in origins if each in LISTABLE)
    if kinds is None:
        kinds = LISTED + (ACTIVITY_KINDS if origin is not None and origins and all(each in ACTIVITY for each in origins)
                          else ())
    kinds = tuple(kind for kind in kinds if kind in LISTED + ACTIVITY_KINDS)
    conditions, values = [f'kind IN {_marks(kinds)}'], list(kinds)
    if pinned is not None:
        conditions.append('is_pinned=?')
        values.append(int(bool(pinned)))
    conditions.append(f'origin IN {_marks(origins)}')
    values += origins
    table, order = 'sessions', 'created_at DESC,id DESC'
    if of_project:
        # The project's own index, named: with statistics SQLite may walk every session by `sessions_recent` instead.
        table, order = 'sessions AS s INDEXED BY sessions_of_project', 'is_pinned DESC,updated_at DESC,id'
        conditions.append('project_id IS ?')
        values.append(project)
        if after is not None:
            conditions.append('(is_pinned<? OR (is_pinned=? AND (updated_at<? OR (updated_at=? AND id>?))))')
            values += [after[0], after[0], after[1], after[1], after[2]]
        if states is not None:
            condition, wanted = in_states(states)
            conditions.append(condition)
            values += wanted
    elif after is not None:
        conditions.append('(created_at<? OR (created_at=? AND id<?))')
        values += [after[0], after[0], after[1]]
    with connections.connection() as conn:
        conn.execute('BEGIN')
        return with_states(conn, [dict(row) for row in conn.execute(
            f'SELECT * FROM {table} WHERE {" AND ".join(conditions)} ORDER BY {order} LIMIT ?',
            (*values, limit + 1))])


def search_hits(connections, query, session_id=None, after=None, limit=50):
    """What a search finds, `limit` hits after `after` and one more if there is one. Without `session_id`: the
    history's listed sessions whose title matches, newest entry first, then each message of theirs that matches; with
    it, only that session's messages (find in session), whatever its origin but a quick ask's. `after` is a hit's (phase, rowid): titles are phase 0, messages 1. Each
    hit is its `session_id`, `kind`, `title`, `project_id`, the message's `uid` and `run_id` (None for a title), `snippet` (after
    the name of the sub-agent that wrote the message, where one did: `named`),
    `phase` and `rowid`."""
    expression = match_expression(query)
    if not expression:
        return []
    phase, rowid = after if after is not None else (0, None)
    hits: list = []
    with connections.connection() as conn:
        if session_id is None and phase == 0:
            hits += [dict(row) for row in conn.execute(f'''SELECT s.id AS session_id,s.kind,s.title,s.project_id,NULL AS uid,
                    NULL AS run_id,s.title AS snippet,0 AS phase,title_search.rowid AS rowid
                FROM title_search JOIN sessions s ON s.id=title_search.session_id
                WHERE title_search MATCH ? AND s.kind IN {_marks(LISTED)} AND s.origin=? AND title_search.rowid<?
                ORDER BY title_search.rowid DESC LIMIT ?''',
                                           (expression, *LISTED, HISTORY, rowid or float('inf'), limit + 1))]
            rowid = None
        if len(hits) <= limit:
            scope, values = ('s.id=? AND s.origin!=?', (session_id, QUICK)) if session_id is not None else (
                f's.kind IN {_marks(LISTED)} AND s.origin=?', (*LISTED, HISTORY))
            hits += [named(dict(row)) for row in conn.execute(f'''SELECT s.id AS session_id,s.kind,s.title,s.project_id,
                    message_search.message_uid AS uid,d.run_id,snippet(message_search,2,'','','…',20) AS snippet,
                    1 AS phase,message_search.rowid AS rowid,{agent_column()}
                FROM message_search JOIN sessions s ON s.id=message_search.session_id
                LEFT JOIN messages d ON d.uid=message_search.message_uid
                WHERE message_search MATCH ? AND {scope} AND message_search.rowid<?
                ORDER BY message_search.rowid DESC LIMIT ?''',
                (expression, *values, rowid or float('inf'), limit + 1 - len(hits)))]
    return hits


def draft_page(connections, query='', modes=None, after=None, limit=50):
    """The drafts `list_drafts` lists, newest saved first, `limit` of them after the (updated_at, id) `after`, and
    one more if there is one."""
    modes = tuple(mode for mode in (DRAFT_MODES if modes is None else modes) if mode in DRAFT_MODES)
    with connections.connection() as conn:
        return _drafts(conn, query, modes, limit + 1, after=after)


def is_listed(session):
    """Whether a session, its row or its record (`sessions/get`), is one the history lists: of a listed kind, and not
    a quick ask's (exported, pinned or opened in a tab only once Continue has moved it)."""
    return session is not None and session['kind'] in LISTED and session.get('origin') != QUICK


def is_activity(session):
    """Whether a session's record (`sessions/get`) is the activity record's: a command's or an outside client's, or
    a tool run's."""
    return session is not None and (session['origin'] in ACTIVITY or session['kind'] in ACTIVITY_KINDS)


def sessions_of(connections, kind):
    """The ids of the run store's sessions of a kind, as the engine names it (a single response's: `generate`)."""
    with connections.connection() as conn:
        return [row[0] for row in conn.execute('SELECT id FROM sessions WHERE kind=?', (kind,))]


def quick_sessions(connections):
    """The ids of the quick ask's sessions (origin `QUICK`), for the sweep as the daemon starts."""
    with connections.connection() as conn:
        return [row[0] for row in conn.execute('SELECT id FROM sessions WHERE origin=?', (QUICK,))]
