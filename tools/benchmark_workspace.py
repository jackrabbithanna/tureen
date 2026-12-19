#!/usr/bin/env python3
"""Reproducible local stress fixture; never opens the user's database. Sessions are run through the engine."""
import argparse
import base64
import gettext
import hashlib
import json
import platform
from pathlib import Path
import resource
import struct
import sys
import tempfile
import time
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
gettext.install('tureen')
from src import chat_run, history
from src.drafts import attach
from src.engine import records as rec
from src.engine.reader import SessionReader
from src.knowledge import make_document, new_config
from src.providers import OllamaProvider
from src.records import ModelTarget, RequestSettings
from src.runtime import Runtime
from src.vectors import vector_blob
from tests.provider_fixture import provider_patch

WAIT = 30


def png(seed, side=160):
    """A deterministic PNG of noise, about 75 KiB, that no two seeds share."""
    noise, block = b'', hashlib.sha256(str(seed).encode()).digest()
    while len(noise) < side * side * 3:
        block = hashlib.sha256(block).digest()
        noise += block
    rows = b''.join(b'\0' + noise[y * side * 3:(y + 1) * side * 3] for y in range(side))
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return base64.b64encode(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0))
                            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')).decode()


def replied(provider, *args, **kwargs):
    """The host's reply. Not a mock: one would keep every context it was sent, and the peak memory with them."""
    return iter([dict(message={'content': 'Saved reply. ' + 'Saved message text. ' * 100}, done=True, eval_count=3)])


def until(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError('The run did not end')
        time.sleep(.002)


def run(output, scale=1):
    results = dict(python=platform.python_version(), machine=platform.machine(), timings_ms={})
    def measure(name, fn):
        start = time.perf_counter()
        result = fn()
        results['timings_ms'][name] = round((time.perf_counter() - start) * 1000, 3)
        return result
    with tempfile.TemporaryDirectory(prefix='tureen-benchmark-') as directory, \
            provider_patch('list_models', return_value=['test']), \
            provider_patch('show_model', return_value={'capabilities': ['completion', 'vision']}), \
            patch.object(OllamaProvider, 'chat', replied):
        runtime = Runtime(directory).start()
        try:
            storage, engine = runtime.context.storage, runtime.engine
            db = storage.db
            count = 10000 * scale
            with db._get_conn() as conn:
                conn.executemany('INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,?,?,0,?)',
                    [(str(i), 'chat', 'Conversation benchmark ' + str(i), i) for i in range(count)])
                conn.executemany('INSERT INTO title_search(session_id,title) VALUES (?,?)',
                    [(str(i), 'Conversation benchmark ' + str(i)) for i in range(count)])
                docs = [make_document('Document ' + str(i), 'Passage ' + str(i) + '\n' + 'Reference text. ' * 20) for i in range(count)]
                conn.executemany('INSERT INTO knowledge_documents(id,title,filename,text,pages,content_hash,created_at) VALUES (?,?,?,?,?,?,0)',
                    [(d['id'], d['title'], '', d['text'], '[]', d['content_hash']) for d in docs])
                conn.commit()
            for i in range(1000):
                db.runs.save_named_draft(dict(id='draft-' + str(i), mode='chat', text='Draft benchmark ' + str(i),
                                        settings={}, targets=[], revision=1), [])
            host = storage.get_all_hosts()[0]
            settings = RequestSettings(ModelTarget(host['id'], host['hostname'], 'test'))
            session = None

            def turn(index):
                # Every fifth prompt has an image, as every tenth message did.
                attached = attach(engine, [png(index)], session) if index % 5 == 0 else ()
                task = engine.send(chat_run.send_params(
                    settings, 'Message ' + str(index) + '\n' + 'Saved message text. ' * 100, attached, session))
                until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
                return task['contextId']

            def seed():
                nonlocal session
                for index in range(500):
                    session = turn(index)
            measure('seed_1000_messages_with_images', seed)
            assert session is not None
            connections = db.connections
            groups = measure('list_sessions_collapsed', lambda: history.list_sessions(connections))
            assert len(groups['chat']) == history.SHOWN + 1
            groups = measure('list_sessions_expanded_10000', lambda: history.list_sessions(connections, expanded={'chat'}))
            assert len(groups['chat']) == count + 1
            runs, _before = measure('messages_page_50', lambda: db.runs.read_session(session, limit=25))
            assert len(runs) == 25
            readers = measure('session_page_30_read_and_folded',
                              lambda: SessionReader.fold(db.runs.read_session(session, limit=30)[0]))
            assert len(readers) == 30
            details = measure('chat_context_500_turns', lambda: db.runs.context_details(session))
            assert len(details['messages']) == 1000
            measure('search_10000_conversations', lambda: history.search_sessions(connections, 'benchmark 999'))
            drafts = measure('list_drafts_1000', lambda: history.list_drafts(connections, expanded=True))
            assert len(drafts) == 1000
            measure('sidebar_snapshot', lambda: history.sidebar_snapshot(connections))
            measure('sidebar_snapshot_search', lambda: history.sidebar_snapshot(connections, 'benchmark 999'))
            page = measure('documents_page_100', lambda: db.knowledge.document_page(limit=100))
            assert len(page) == 100
            with db._get_conn() as conn:
                # A new turn writes its own rows and leaves every earlier run's as they were.
                last = conn.execute('SELECT max(ordinal) FROM runs WHERE session_id=?', (session,)).fetchone()[0]
                earlier = f"SELECT id FROM runs WHERE session_id='{session}' AND ordinal<={last}"
                conn.execute(f"""CREATE TRIGGER bounded_write BEFORE UPDATE ON messages WHEN old.run_id IN ({earlier})
                    BEGIN SELECT RAISE(ABORT, 'old message rewritten'); END""")
                conn.execute(f"""CREATE TRIGGER bounded_delete BEFORE DELETE ON messages WHEN old.run_id IN ({earlier})
                    BEGIN SELECT RAISE(ABORT, 'old message deleted'); END""")
                conn.execute(f"""CREATE TRIGGER bounded_events BEFORE UPDATE ON run_events
                    WHEN old.session_id='{session}' AND old.ordinal<={last}
                    BEGIN SELECT RAISE(ABORT, 'old event rewritten'); END""")
                conn.commit()
            measure('append_one_after_1000', lambda: turn(1))
            assert len(db.runs.context_messages(session)) == 1002
            config = new_config('recorded-fixture', 'fixture-v1', dimensions=8)
            db.knowledge.add_embedding_config(config)
            db.knowledge.begin_knowledge_index(dict(id='vectors', document_id=docs[0]['id'], config_id=config['id'],
                host='http://localhost:11434', model=config['model'], chunk_size=1600, overlap=0, created_at=0))
            for offset in range(0, 50000 * scale, 1000):
                chunks = [dict(id='v' + str(i), ordinal=i, start=0, end=100,
                    vector=vector_blob([1, i / (50000 * scale), .1, .2, .3, .4, .5, .6])) for i in range(offset, offset + 1000)]
                db.knowledge.save_embedding_batch('vectors', config['id'], 8, chunks)
            db.knowledge.finish_knowledge_index('vectors', 'complete')
            measure('search_50000_vectors', lambda: db.knowledge.search_knowledge(config['id'], {'vectors': None}, [1, 0, .1, .2, .3, .4, .5, .6]))
            results['fixtures'] = dict(conversations=count, documents=count, messages=1002, drafts=1000, vectors=50000 * scale)
            results['peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            results['database_bytes'] = Path(db.db_path).stat().st_size
        finally:
            runtime.stop()
    Path(output).write_text(json.dumps(results, indent=2) + '\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='workspace-benchmark.json')
    parser.add_argument('--scale', type=int, default=1)
    args = parser.parse_args()
    run(args.output, args.scale)
