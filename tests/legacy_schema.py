"""Remove newer tables when constructing an older-schema migration fixture."""
# Version 17's tables, children first, and the four it renamed out of their way.
RUN_TABLES = ('draft_artifacts', 'drafts', 'message_artifacts', 'messages', 'title_search', 'message_search',
              'artifacts', 'run_changes', 'run_events', 'runs', 'sessions')
RENAMED = ('messages', 'drafts', 'title_search', 'message_search')
# Version 18's tables, children first, its indexes, and the columns it gave `hosts`.
SETTINGS_TABLES = ('approval_rules', 'mcp_server_tools', 'mcp_servers', 'agent_folder_binds', 'agent_folders',
                   'model_settings', 'roles', 'allowed_models', 'settings')
SETTINGS_INDEXES = ('hosts_short_name', 'draft_artifacts_by_artifact', 'message_artifacts_by_artifact', 'drafts_by_session',
                    'artifacts_handle')


def remove_settings(conn):
    """Leave a current database as version 17 stored it: no settings tables, hosts without short names."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone():
        return
    for name in SETTINGS_TABLES:
        conn.execute('DROP TABLE ' + name)
    for name in SETTINGS_INDEXES:
        conn.execute('DROP INDEX ' + name)
    for column in ('short_name', 'is_paid'):
        conn.execute('ALTER TABLE hosts DROP COLUMN ' + column)


def remove_runs(conn):
    """Leave a current database as every version before 17 stored it: no run store, the old tables by their names."""
    remove_settings(conn)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_messages'").fetchone():
        return
    for name in RUN_TABLES:
        conn.execute('DROP TABLE ' + name)
    for name in RENAMED:
        conn.execute(f'ALTER TABLE legacy_{name} RENAME TO {name}')


def remove_workspace(conn):
    remove_runs(conn)
    for name in ('chat_search_insert', 'chat_search_update', 'chat_search_delete',
                 'message_search_insert', 'message_search_update', 'message_search_delete'):
        conn.execute('DROP TRIGGER IF EXISTS ' + name)
    for name in ('image_runs', 'decision_runs', 'model_conversation_attempts', 'model_conversation_runs', 'message_search', 'title_search', 'comparison_targets', 'draft_images', 'drafts'):
        conn.execute('DROP TABLE IF EXISTS ' + name)
    for name in ('messages_uid', 'messages_order', 'chats_recent'):
        conn.execute('DROP INDEX IF EXISTS ' + name)
    for table, column in (('messages', 'uid'), ('messages', 'extra'), ('chats', 'kind')):
        if column in {row[1] for row in conn.execute('PRAGMA table_info(' + table + ')')}:
            conn.execute('ALTER TABLE ' + table + ' DROP COLUMN ' + column)
    remove_host_kind(conn)
    remove_media(conn)


def remove_media(conn):
    """Leave the knowledge tables as every version before 16 stored them, without image documents."""
    remove_runs(conn)
    conn.execute('DROP TABLE IF EXISTS knowledge_media')
    if 'media_type' in {row[1] for row in conn.execute('PRAGMA table_info(knowledge_documents)')}:
        conn.execute('ALTER TABLE knowledge_documents DROP COLUMN media_type')


def remove_host_kind(conn):
    """Leave the knowledge tables as every version before 13 stored them."""
    remove_runs(conn)
    for table in ('knowledge_collections', 'knowledge_indexes'):
        if 'host_kind' in {row[1] for row in conn.execute('PRAGMA table_info(' + table + ')')}:
            conn.execute('ALTER TABLE ' + table + ' DROP COLUMN host_kind')


def begin_index(db, index):
    """Start an index as a schema older than version 13 stored it, with no host type."""
    with db._get_conn() as conn:
        conn.execute('''INSERT INTO knowledge_indexes
            (id, document_id, config_id, host, model, chunk_size, overlap, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'indexing', ?)''', tuple(index[k] for k in
            ('id', 'document_id', 'config_id', 'host', 'model', 'chunk_size', 'overlap', 'created_at')))
        conn.commit()


def downgrade_to_version_three(conn):
    """Leave a current database as the version 3 schema stored it."""
    remove_runs(conn)
    for column in ('response_metadata', 'tool_calls', 'tool_name', 'tool_call_id'):
        conn.execute('ALTER TABLE messages DROP COLUMN ' + column)
    for table in ('knowledge_media', 'knowledge_web_sources', 'knowledge_collection_documents', 'knowledge_collections', 'knowledge_chunks', 'knowledge_indexes', 'embedding_configs', 'knowledge_documents'):
        conn.execute('DROP TABLE ' + table)
    conn.execute('ALTER TABLE hosts DROP COLUMN provider')
    conn.execute('ALTER TABLE hosts DROP COLUMN credential_id')
    remove_workspace(conn)
    conn.execute('PRAGMA user_version=3')
    conn.commit()


def old_decision(db, run_id, session_id, state, questions, result=None):
    """A decision as the decision store wrote one before decisions moved to the run store: a chat of kind
    `decision`, its state as a message, and its row in `decision_runs`, done when it has a `result`."""
    import json
    import time
    from src.store_common import append_messages
    now = time.time()
    with db._get_conn() as conn:
        conn.execute("INSERT INTO chats(id,title,created_at,updated_at,kind,options) VALUES (?,?,?,?,'decision',?)",
                     (session_id, state[:60], now, now, json.dumps(dict(questions=questions, state_mode='text'))))
        append_messages(conn, session_id, [dict(uid=run_id, role='user', content=state)], 0)
        conn.execute("""INSERT INTO decision_runs(id,session_id,position,state_mode,questions,target,status,result,created_at)
            VALUES (?,?,0,'text',?,'{}',?,?,?)""", (run_id, session_id, json.dumps(questions),
                                                  'done' if result else 'running', json.dumps(result) if result else None, now))
        conn.commit()


def old_decision_states(db, session_id):
    """(state, status) of each of a session's runs in `decision_runs`."""
    with db._get_conn() as conn:
        return [tuple(row) for row in conn.execute("""SELECT m.content, r.status FROM decision_runs r
            JOIN legacy_messages m ON m.uid=r.id WHERE r.session_id=? ORDER BY r.position""", (session_id,))]


def old_image(db, run_id, session_id, prompt, status='done'):
    """An image run as the image store wrote one before images moved to the run store: a chat of kind `image`,
    its prompt as a message, and its row in `image_runs`."""
    import json
    import time
    from src.store_common import append_messages
    now = time.time()
    with db._get_conn() as conn:
        if not conn.execute('SELECT 1 FROM chats WHERE id=?', (session_id,)).fetchone():
            conn.execute("INSERT INTO chats(id,title,created_at,updated_at,kind,options) VALUES (?,?,?,?,'image','{}')",
                         (session_id, prompt[:60], now, now))
        position = conn.execute('SELECT count(*) FROM image_runs WHERE session_id=?', (session_id,)).fetchone()[0]
        start = conn.execute('SELECT count(*) FROM legacy_messages WHERE chat_id=?', (session_id,)).fetchone()[0]
        append_messages(conn, session_id, [dict(uid=run_id, role='user', content=prompt)], start)
        conn.execute("""INSERT INTO image_runs(id,session_id,position,options,target,status,created_at)
            VALUES (?,?,?,?,'{}',?,?)""", (run_id, session_id, position, json.dumps({'n': 1}), status, now))
        conn.commit()


def old_image_statuses(db, session_id):
    """(prompt, status) of each of a session's runs in `image_runs`."""
    with db._get_conn() as conn:
        return [tuple(row) for row in conn.execute("""SELECT m.content, r.status FROM image_runs r
            JOIN legacy_messages m ON m.uid=r.id WHERE r.session_id=? ORDER BY r.position""", (session_id,))]


def old_comparison(db, session_id, prompt, answer):
    """A comparison as the workspace wrote one before comparisons moved to the run store: a chat of kind
    `comparison`, its prompt and one answer as messages, and the answer's row in `comparison_targets`."""
    import json
    import time
    from src.store_common import append_messages
    now = time.time()
    with db._get_conn() as conn:
        conn.execute("INSERT INTO chats(id,title,created_at,updated_at,kind,options) VALUES (?,?,?,?,'comparison','{}')",
                     (session_id, prompt[:60], now, now))
        append_messages(conn, session_id, [dict(uid=session_id + '-asked', role='user', content=prompt),
                                           dict(uid=session_id + '-answer', role='assistant', content=answer,
                                                response_metadata={'status': 'complete'})], 0)
        conn.execute("""INSERT INTO comparison_targets(id,run_id,position,settings,request,status)
            VALUES (?,?,0,?,?,'complete')""", (session_id + '-answer', session_id, json.dumps({'model': 'a'}),
                                               json.dumps({'model': 'a'})))
        conn.commit()


def old_comparison_count(db):
    """How many chats of kind `comparison`, and rows of `comparison_targets`, there are."""
    with db._get_conn() as conn:
        return (conn.execute("SELECT count(*) FROM chats WHERE kind='comparison'").fetchone()[0],
                conn.execute('SELECT count(*) FROM comparison_targets').fetchone()[0])


def old_conversation(db, session_id, prompt, answer):
    """A model conversation as the workspace wrote one before conversations moved to the run store: a chat of
    kind `model_conversation`, its prompt and one turn as messages, its run and the turn's attempt."""
    import json
    import time
    from src.store_common import append_messages
    now = time.time()
    with db._get_conn() as conn:
        conn.execute("INSERT INTO chats(id,title,created_at,updated_at,kind,options) VALUES (?,?,?,?,'model_conversation',?)",
                     (session_id, prompt[:60], now, now, json.dumps({'rounds': 1})))
        append_messages(conn, session_id, [dict(uid=session_id + '-opening', role='user', content=prompt),
                                           dict(uid=session_id + '-turn', role='assistant', content=answer,
                                                participant=0, turn=0, attempt=1,
                                                response_metadata={'status': 'complete'})], 0)
        conn.execute("INSERT INTO model_conversation_runs(id,status,next_turn) VALUES (?,'running',1)", (session_id,))
        conn.execute("INSERT INTO model_conversation_attempts VALUES (?,?,0,1,?,'complete')",
                     (session_id + '-turn', session_id, session_id + '-opening'))
        conn.commit()


def old_conversation_count(db):
    """How many chats of kind `model_conversation`, and rows of `model_conversation_attempts`, there are."""
    with db._get_conn() as conn:
        return (conn.execute("SELECT count(*) FROM chats WHERE kind='model_conversation'").fetchone()[0],
                conn.execute('SELECT count(*) FROM model_conversation_attempts').fetchone()[0])
