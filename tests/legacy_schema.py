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
