"""Lightweight, independently limited sidebar queries and title completions."""
from gettext import gettext as _
import re
import unicodedata


CATEGORIES = ('drafts', 'pinned', 'chat', 'comparison', 'model_conversation', 'decision', 'image')
# WP-36: the kinds whose sessions and drafts are in the run store (`sessions`, `drafts`), which the sidebar lists
# and searches beside the workspace's (`chats`, `legacy_drafts`) until every kind has moved.
MOVED = ('decision', 'image', 'comparison', 'model_conversation', 'chat')
# A moved category whose sessions the run store keeps under another kind, its request record's: a model
# conversation's is `conversation` (records.KINDS). Drafts keep the category's name as their mode.
STORED = {'model_conversation': 'conversation'}
STORED_MOVED = tuple(STORED.get(kind, kind) for kind in MOVED)
# The modes whose drafts are in the run store: the moved kinds', and a tab of single responses', whose sessions
# are never listed (each is deleted when its tab closes) but whose drafts are, as they always were.
DRAFTS_MOVED = (*MOVED, 'generate')
_CATEGORY_OF = {stored: kind for kind, stored in STORED.items()}
# A run store session's kind as the sidebar names it, in SQL.
_SESSION_KIND = ('CASE kind ' + ' '.join(f"WHEN '{stored}' THEN '{kind}'" for stored, kind in _CATEGORY_OF.items())
                 + ' ELSE kind END')


def display_chat_title(title):
    """Localize the database's automatic-title marker only when displaying it."""
    return _('New Chat') if title == 'New Chat' else title


def category_of(kind):
    """The sidebar's category of a run store session's kind."""
    return _CATEGORY_OF.get(kind, kind)


def category(record):
    if record.get('kind') == 'drafts':
        return 'drafts'
    if record.get('is_pinned'):
        return 'pinned'
    return record.get('kind') if record.get('kind') in CATEGORIES[2:] else 'chat'


def _words(text):
    normalized = unicodedata.normalize('NFD', text.casefold())
    return re.findall(r'\w+', ''.join(c for c in normalized if not unicodedata.combining(c)))


def sidebar_snapshot(connections, query='', expanded=(), kinds=None, modes=None):
    """One read snapshot; limits apply after searching, separately per section.

    `kinds` limits the sessions to those kinds and `modes` the drafts to those modes;
    each window section lists only its own. Without them every one is listed.
    """
    kinds = tuple(kinds) if kinds is not None else CATEGORIES[2:]
    kind_list = '(' + ','.join('?' * len(kinds)) + ')'
    mode_filter = (' AND d.mode IN (' + ','.join('?' * len(modes)) + ')') if modes is not None else ''
    modes = tuple(modes or ())
    terms = re.findall(r'\w+', query, re.UNICODE)
    expression = ' AND '.join('"' + term.replace('"', '""') + '"*' for term in terms)
    searching = bool(query.strip())
    moved = '(' + ','.join('?' * len(MOVED)) + ')'
    with connections.connection() as conn:
        conn.execute('BEGIN')
        prefix, join, params = '', '', []
        if expression:
            prefix = '''WITH matches AS MATERIALIZED (
                SELECT chat_id,NULL AS match_uid,title AS snippet,0 AS priority,rowid AS ordinal
                    FROM legacy_title_search WHERE legacy_title_search MATCH ?
                UNION ALL SELECT session_id,NULL,title,0,rowid FROM title_search WHERE title_search MATCH ?
                UNION ALL SELECT chat_id,message_uid,snippet(legacy_message_search,2,'','', '…',20),1,rowid
                    FROM legacy_message_search WHERE legacy_message_search MATCH ?
                UNION ALL SELECT session_id,message_uid,snippet(message_search,2,'','', '…',20),1,rowid
                    FROM message_search WHERE message_search MATCH ?),
                ranked AS (SELECT *,row_number() OVER (PARTITION BY chat_id ORDER BY priority,ordinal) AS rank FROM matches) '''
            join = ' JOIN ranked m ON m.chat_id=c.id AND m.rank=1 '
            params = [expression] * 4
        fields = 'm.match_uid,m.snippet' if expression else "NULL AS match_uid,'' AS snippet"
        sessions = (f'(SELECT id,title,kind,is_pinned,updated_at FROM chats WHERE kind NOT IN {moved} UNION ALL '
                    f'SELECT id,title,{_SESSION_KIND} AS kind,is_pinned,updated_at FROM sessions WHERE kind IN {moved}) c')
        sql = prefix + 'SELECT c.id,c.title,c.kind,c.is_pinned,c.updated_at,' + fields + ' FROM ' + sessions + join
        params = [*params, *MOVED, *STORED_MOVED]
        groups = {}
        for key in ('pinned', *kinds):
            condition = 'c.is_pinned=1 AND c.kind IN ' + kind_list if key == 'pinned' else 'c.is_pinned=0 AND c.kind=?'
            values = list(kinds) if key == 'pinned' else [key]
            if searching and not expression:
                condition += ' AND 0'
            rows = conn.execute(sql + ' WHERE ' + condition + ' ORDER BY c.updated_at DESC,c.id LIMIT ?',
                                (*params, *values, -1 if key in expanded else 6)).fetchall()
            groups[key] = [dict(row) for row in rows]

        # Drafts are not in the persistent message FTS index. Match their full
        # text on the worker, before applying the per-section limit.
        needles = _words(query)
        def matches(text):
            words = _words(text or '')
            return bool(needles) and all(any(word.startswith(needle) for word in words) for needle in needles)
        conn.create_function('draft_matches', 1, matches, deterministic=True)
        # A draft with no text yet is named by the questions it holds, if any. A session's draft is listed
        # only while the session has nothing else in it.
        named = '''substr(CASE WHEN length(trim(d.text))>0 THEN d.text ELSE coalesce(
                (SELECT group_concat(q.key,', ') FROM json_each(d.settings,'$.questions') q),'') END,1,80) AS title'''
        worked = '''(length(trim(d.text))>0 OR d.targets!='[]' OR json_extract(d.settings,'$._configured')=1
            OR coalesce(json_extract(d.settings,'$.questions'),'{}') NOT IN ('{}','[]')'''
        drafts_moved = '(' + ','.join('?' * len(DRAFTS_MOVED)) + ')'
        drafts = (f'''(SELECT d.id,d.mode,d.chat_id,{named},d.text,d.updated_at FROM legacy_drafts d
            WHERE d.mode NOT IN {drafts_moved} AND {worked} OR EXISTS (SELECT 1 FROM draft_images i WHERE i.draft_id=d.id))
            AND (d.chat_id IS NULL OR NOT EXISTS (SELECT 1 FROM legacy_messages m WHERE m.chat_id=d.chat_id))
            UNION ALL SELECT d.id,d.mode,d.session_id,{named},d.text,d.updated_at FROM drafts d
            WHERE d.mode IN {drafts_moved} AND {worked} OR EXISTS (SELECT 1 FROM draft_artifacts a WHERE a.draft_id=d.id))
            AND (d.session_id IS NULL OR NOT EXISTS (SELECT 1 FROM runs r WHERE r.session_id=d.session_id))) d''')
        draft_sql = 'SELECT d.id,d.mode,d.chat_id,d.title,d.updated_at FROM ' + drafts + ' WHERE 1' + mode_filter
        draft_params = (*DRAFTS_MOVED, *DRAFTS_MOVED, *modes)
        groups['drafts'] = [dict(row) for row in conn.execute(draft_sql +
            (' AND draft_matches(d.text)' if searching else '') +
            ' ORDER BY d.updated_at DESC,d.id LIMIT ?', (*draft_params, -1 if 'drafts' in expanded else 6))]

        suggestions = []
        if expression:
            suggestions = [dict(row) for row in conn.execute('''SELECT c.title,c.kind,c.is_pinned,c.updated_at
                FROM (SELECT chat_id AS id FROM legacy_title_search WHERE legacy_title_search MATCH ?
                      UNION SELECT session_id FROM title_search WHERE title_search MATCH ?) t
                JOIN ''' + sessions + ''' ON c.id=t.id WHERE c.kind IN ''' + kind_list + '''
                GROUP BY c.title ORDER BY max(c.updated_at) DESC,c.title LIMIT 8''',
                (expression, expression, *MOVED, *STORED_MOVED, *kinds))]
            for row in conn.execute(draft_sql + ' AND draft_matches(substr(d.text,1,80)) ORDER BY d.updated_at DESC,d.id LIMIT 8',
                                    draft_params):
                suggestions.append(dict(title=row['title'], kind='drafts', is_pinned=False, updated_at=row['updated_at']))
        unique: dict = {}
        for item in sorted(suggestions, key=lambda r: (-r['updated_at'], r['title'])):
            unique.setdefault(item['title'], item)
        return dict(groups=groups, suggestions=list(unique.values())[:8])


def pin_session(connections, session_id, pinned):
    """Pin or unpin a session of a moved kind; whether there is one (WP-36)."""
    with connections.connection() as conn:
        changed = conn.execute(f"UPDATE sessions SET is_pinned=? WHERE id=? AND kind IN ({','.join('?' * len(MOVED))})",
                               (int(bool(pinned)), session_id, *STORED_MOVED)).rowcount
        conn.commit()
    return bool(changed)


def moved_sessions(connections):
    """The ids of every session of a moved kind (WP-36)."""
    with connections.connection() as conn:
        return [row[0] for row in conn.execute(
            f"SELECT id FROM sessions WHERE kind IN ({','.join('?' * len(MOVED))})", STORED_MOVED)]


def sessions_of(connections, kind):
    """The ids of the run store's sessions of a kind, as the engine names it (a single response's: `generate`)."""
    with connections.connection() as conn:
        return [row[0] for row in conn.execute('SELECT id FROM sessions WHERE kind=?', (kind,))]
