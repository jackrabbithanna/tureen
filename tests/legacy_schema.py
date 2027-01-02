"""Old databases for the migration tests: a version as the migrations make it, 0.21.0's as that release made it, and
sessions as the stores before the engine wrote them."""
import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

# Version 16 as 0.21.0 made it, statement by statement, from the release's `sqlite_master`; what SQLite makes by
# itself (automatic indexes, `sqlite_sequence`, the full-text tables' shadow tables) is left out.
SCHEMA_0_21_0 = json.loads((Path(__file__).parent / 'fixtures' / 'schema_0_21_0.json').read_text())
# What version 47 dropped: every table of the old sessions, and the indexes and triggers on them.
OLD_TABLES = ('chats', 'messages', 'message_images', 'drafts', 'draft_images', 'comparison_targets', 'decision_runs',
              'image_runs', 'model_conversation_runs', 'model_conversation_attempts', 'title_search', 'message_search')
# Those whose names the run store's tables take.
TAKEN = ('messages', 'drafts', 'title_search', 'message_search')
OLD_INDEXES = ('idx_messages_chat_id', 'idx_message_images_message_id', 'messages_uid', 'messages_order', 'chats_recent',
               'model_conversation_active', 'model_conversation_completed', 'image_runs_output')
OLD_TRIGGERS = ('chat_search_insert', 'chat_search_update', 'chat_search_delete',
                'message_search_insert', 'message_search_update', 'message_search_delete')
# The run store's tables, which version 47 makes and an upgrade leaves empty.
RUN_TABLES = ('sessions', 'runs', 'run_events', 'run_changes', 'artifacts', 'messages', 'message_artifacts',
              'drafts', 'draft_artifacts', 'title_search', 'message_search')


def database_at(path, version, progress=None):
    """A database upgraded no further than `version`, 16 at most: the next is today's (`database.version_of`)."""
    from src import database
    assert version <= database.RELEASED
    with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:version - 1]):
        return database.DatabaseManager(str(path), progress=progress)


def before_project_plans(conn):
    """Take from a database what versions 65 to 73 add (WP-465, WP-467, WP-468, WP-471): the plans of projects and their texts that are not saved and comments that are not sent, what works on them and what for, their tasks, those a run keeps, and the projects' diagrams."""
    conn.execute('DROP TABLE project_plan_comments')
    conn.execute('DROP TABLE project_plan_texts')
    conn.execute('DROP TABLE project_diagram_versions')
    conn.execute('DROP TABLE project_diagrams')
    conn.execute('DROP TABLE run_plan_tasks')
    for table, columns in (('sessions', ('plan_purpose', 'plan_task', 'plan_may_change')),
                           ('drafts', ('plan_purpose', 'plan_task', 'plan_task_revision', 'plan_task_was', 'plan_may_change')),
                           ('runs', ('plan_purpose', 'plan_task', 'plan_may_change', 'plan_sent'))):
        for column in columns:
            conn.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
    conn.execute('DROP TABLE project_tasks')
    for index in ('sessions_of_plan', 'runs_of_plan'):
        conn.execute(f'DROP INDEX {index}')
    for table, columns in (('sessions', ('plan_id', 'plan_sent')), ('drafts', ('plan_id', 'plan_sent')), ('runs', ('plan_id',)),
                           ('projects', ('next_plan',))):
        for column in columns:
            conn.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
    conn.execute('DROP TABLE project_plan_versions')
    conn.execute('DROP TABLE project_plans')


def version_0_21_0(path):
    """An empty database as 0.21.0 left it, at version 16, written from the release's schema."""
    conn = sqlite3.connect(path)
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        for statement in SCHEMA_0_21_0:
            conn.execute(statement)
        conn.execute('PRAGMA user_version=16')
        conn.commit()
    finally:
        conn.close()


def old_messages(conn, chat_id, messages):
    """Messages after a chat's last, as the chat store wrote them from version 11: each with a `uid`, its images as
    rows of `message_images`, and what has no column in `extra`."""
    start = conn.execute('SELECT count(*) FROM messages WHERE chat_id=?', (chat_id,)).fetchone()[0]
    columns = ('role', 'content', 'model', 'thinking_content', 'tool_name', 'tool_call_id')
    for index, message in enumerate(messages, start):
        extra = {k: v for k, v in message.items()
                 if k not in columns + ('uid', 'images', 'api_details', 'response_metadata', 'tool_calls')}
        cursor = conn.execute(
            '''INSERT INTO messages(chat_id,uid,order_index,role,content,model,thinking_content,tool_name,
                tool_call_id,api_details,response_metadata,tool_calls,extra) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (chat_id, message.get('uid') or f'{chat_id}-{index}', index, message['role'], message.get('content', ''),
             *(message.get(k) for k in columns[2:]),
             *(json.dumps(message[k]) if k in message else None for k in ('api_details', 'response_metadata', 'tool_calls')),
             json.dumps(extra)))
        conn.executemany('INSERT INTO message_images(message_id,image_data) VALUES (?,?)',
                         [(cursor.lastrowid, image) for image in message.get('images', ())])


def old_chat(conn, chat_id, title, messages=(), kind='chat', options=None, pinned=False):
    """A session as the stores before the engine wrote it, from version 11 on: a row of `chats` and its messages."""
    now = time.time()
    conn.execute('INSERT INTO chats(id,title,created_at,updated_at,model,options,is_pinned,kind) VALUES (?,?,?,?,?,?,?,?)',
                 (chat_id, title, now, now, 'model', json.dumps(options or {}), int(pinned), kind))
    old_messages(conn, chat_id, messages)


def old_draft(conn, draft_id, text, mode='chat', chat_id=None, images=()):
    """A draft as the workspace store wrote it, with its images as rows of `draft_images`."""
    conn.execute('INSERT INTO drafts VALUES (?,?,?,?,?,?,1,?)',
                 (draft_id, mode, chat_id, text, '{}', '[]', time.time()))
    conn.executemany('INSERT INTO draft_images VALUES (?,?,?)', [(draft_id, i, image) for i, image in enumerate(images)])


def old_decision(conn, run_id, session_id, state, questions, result=None):
    """A decision as the decision store wrote one: a chat of kind `decision`, its state as a message, and its row in
    `decision_runs`, done when it has a `result`."""
    old_chat(conn, session_id, state[:60], [dict(uid=run_id, role='user', content=state)], 'decision',
             dict(questions=questions, state_mode='text'))
    conn.execute("""INSERT INTO decision_runs(id,session_id,position,state_mode,questions,target,status,result,created_at)
        VALUES (?,?,0,'text',?,'{}',?,?,?)""", (run_id, session_id, json.dumps(questions),
                                              'done' if result else 'running', json.dumps(result) if result else None,
                                              time.time()))


def old_image(conn, run_id, session_id, prompt, images=(), status='done'):
    """An image run as the image store wrote one: a chat of kind `image`, its prompt as a message, the images it made
    on a message of their own, and its row in `image_runs`."""
    old_chat(conn, session_id, prompt[:60], [dict(uid=run_id, role='user', content=prompt),
                                             dict(uid=run_id + '-made', role='assistant', content='', images=images)],
             'image')
    conn.execute("""INSERT INTO image_runs(id,session_id,position,output_id,options,target,status,created_at)
        VALUES (?,?,0,?,?,'{}',?,?)""", (run_id, session_id, run_id + '-made', json.dumps({'n': 1}), status, time.time()))


def old_comparison(conn, session_id, prompt, answer):
    """A comparison as the workspace store wrote one: a chat of kind `comparison`, its prompt and one answer as
    messages, and the answer's row in `comparison_targets`."""
    old_chat(conn, session_id, prompt[:60], [dict(uid=session_id + '-asked', role='user', content=prompt),
                                             dict(uid=session_id + '-answer', role='assistant', content=answer,
                                                  response_metadata={'status': 'complete'})], 'comparison')
    conn.execute("""INSERT INTO comparison_targets(id,run_id,position,settings,request,status)
        VALUES (?,?,0,?,?,'complete')""", (session_id + '-answer', session_id, json.dumps({'model': 'a'}),
                                           json.dumps({'model': 'a'})))


def old_conversation(conn, session_id, prompt, answer):
    """A model conversation as the workspace store wrote one: a chat of kind `model_conversation`, its prompt and one
    turn as messages, its run and the turn's attempt."""
    old_chat(conn, session_id, prompt[:60], [dict(uid=session_id + '-opening', role='user', content=prompt),
                                             dict(uid=session_id + '-turn', role='assistant', content=answer,
                                                  participant=0, turn=0, attempt=1,
                                                  response_metadata={'status': 'complete'})],
             'model_conversation', {'rounds': 1})
    conn.execute("INSERT INTO model_conversation_runs(id,status,next_turn) VALUES (?,'running',1)", (session_id,))
    conn.execute("INSERT INTO model_conversation_attempts VALUES (?,?,0,1,?,'complete')",
                 (session_id + '-turn', session_id, session_id + '-opening'))


def begin_index(db, index):
    """Start an index as a schema older than version 13 stored it, with no host type."""
    with db._get_conn() as conn:
        conn.execute('''INSERT INTO knowledge_indexes
            (id, document_id, config_id, host, model, chunk_size, overlap, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'indexing', ?)''', tuple(index[k] for k in
            ('id', 'document_id', 'config_id', 'host', 'model', 'chunk_size', 'overlap', 'created_at')))
        conn.commit()


def old_host(conn, host_id, name, hostname='http://localhost:11434', is_default=False):
    """A host as version 16 and those before stored it, with no short name."""
    conn.execute('INSERT INTO hosts(id,name,hostname,is_default) VALUES (?,?,?,?)', (host_id, name, hostname, int(is_default)))
