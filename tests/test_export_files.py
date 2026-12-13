"""The exported files of a session of each type, pinned: what export writes is read from the run store alone."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.app_context import AppContext
from src.artifact_ids import artifact_url
from src.chat_run import turn_of
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.reader import SessionReader
from src.export import export_json, export_markdown
from src.providers import ProviderError
from src.run_store import RunChange
import test_chat_run
import walkthroughs as walks
import store_reads

FIXTURE = Path(__file__).parent / 'fixtures' / 'exports.json'
PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000'
                    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082')
WALKS = {'chat': walks.chat_turn, 'tool_call': walks.answered_tool_call, 'decision': walks.decision,
         'image': lambda: walks.image_generation(artifact_url), 'comparison': walks.comparison,
         'conversation': walks.conversation, 'agent': walks.approval}


def store(storage, walk):
    """Write a walk into the run store as the engine would, with the hosts it names and the image it makes."""
    storage.db.hosts.add_host('a41d', 'Local', 'http://localhost:11434', True)
    storage.db.hosts.add_host('b52e', 'OpenRouter', 'https://openrouter.ai/api/v1', False, 'openrouter')
    runs = storage.db.runs
    runs.create_session(walk.thread_id, walk.request['kind'], 'A walk', at=walks.AT)
    starts, text, held = {}, {}, None
    for index, (what, first, second) in enumerate(walk.timeline):
        at = walks.AT + index
        if what == 'change':
            item, state = first, second
            said = item.get('statusUpdate', {}).get('status', {}).get('message')
            following = walk.timeline[index + 1] if index + 1 < len(walk.timeline) else ('none', None, None)
            if index == 0:
                runs.start_run(walk.thread_id, walk.task_id, walk.request['kind'], walk.request, item, at=at)
                if walk.request['kind'] == 'image':
                    with patch('src.artifact_store.uuid.uuid4', return_value=uuid.UUID(walks.IMAGE_ARTIFACT)):
                        file = storage.db.artifacts.write(PNG, 'image/png', 'image')
                    storage.db.artifacts.add(file, walk.thread_id, walk.task_id, at=at)
            elif state == rec.WORKING and following[0] == 'event' and following[2]['type'] == ev.RUN_STARTED:
                held = RunChange(item, state, said)
            else:
                runs.record_change(walk.task_id, RunChange(item, state, said), at=at)
            continue
        sequence, event = first, second
        if sequence is None:
            key = event.get('messageId') or event['toolCallId']
            text[key] = text.get(key, '') + event['delta']
            runs.set_content(walk.task_id, starts[key], text[key])
            continue
        stretch = [run for begun, run in walk.stretches if begun <= sequence][-1]
        runs.append_event(walk.task_id, stretch, event, at=at, change=held)
        held = None
        if event['type'] in ev.CONTENT:
            starts[event.get('messageId') or event['toolCallId']] = sequence
            text.pop(event.get('messageId') or event['toolCallId'], None)


def exports():
    """Each walk's session as export writes it: {name: {'markdown': ..., 'json': ...}}."""
    made = {}
    for name, build in WALKS.items():
        with tempfile.TemporaryDirectory() as temp:
            context = AppContext(temp)
            try:
                store(context.storage, build())
                snapshot = store_reads.export_snapshot(context.storage, walks.THREAD)
                made[name] = {'markdown': export_markdown(snapshot), 'json': export_json(snapshot)}
            finally:
                context.storage.writer.flush().result(4)
                context.shutdown()
                context.services.shutdown()
                context.knowledge.shutdown()
    return made


class ReplacedTurnTests(test_chat_run.ChatCase):
    """A chat turn asked again twice, through the chat kind and the run store (WP-225): the Markdown file has the
    turn that stands, the JSON file every run, each replaced one's messages naming the run that replaced it."""

    def chain(self):
        """Q asked, asked again (and failing), asked a third time; then a later turn. The four tasks."""
        def failing(kwargs):
            raise ProviderError('The host did not answer.')
            yield  # a generator
        self.script += [test_chat_run.answering(test_chat_run.piece('First answer.'), test_chat_run.done()), failing,
                        test_chat_run.answering(test_chat_run.piece('Third answer.'), test_chat_run.done()),
                        test_chat_run.answering(test_chat_run.piece('Later answer.'), test_chat_run.done())]
        first = self.made('Which way?')
        session = first['contextId']
        second = self.made('Which way?', session, supersedes=turn_of(self.tree(first['id']))[2])
        self.assertEqual(self.task(second['id'])['status']['state'], rec.FAILED)
        third = self.made('Which way?', session, supersedes=turn_of(self.tree(second['id']))[2])
        later = self.made('And then?', session)
        return session, [task['id'] for task in (first, second, third, later)]

    def test_markdown_has_the_turn_that_stands_and_json_every_run_marking_the_replaced(self):
        session, (first, second, third, later) = self.chain()
        # The reader's answer is the store's: the replaced runs' messages are the ones no longer current.
        runs, _before = self.db.runs.read_session(session)
        replaced = rd.replaced_runs(SessionReader.fold(runs))
        self.assertEqual(replaced, {first: second, second: third})
        with self.db.connections.connection() as conn:
            current = {row[0]: bool(row[1]) for row in conn.execute(
                'SELECT run_id, max(is_current) FROM messages WHERE session_id=? GROUP BY run_id', (session,))}
        self.assertEqual(current, {first: False, second: False, third: True, later: True})
        snapshot = store_reads.export_snapshot(self.storage, session)
        markdown = export_markdown(snapshot)
        self.assertEqual(markdown.count('## User'), 2)
        self.assertEqual(markdown.count('Which way?'), 2)  # the title, and the turn that stands
        self.assertIn('Third answer.', markdown)
        self.assertNotIn('First answer.', markdown)
        self.assertNotIn('The host did not answer.', markdown)
        self.assertNotIn('replacedBy', markdown)
        written = json.loads(export_json(snapshot))['conversation']['messages']
        asked = [message for message in written if message['role'] == 'user']
        self.assertEqual([message['content'] for message in asked], ['Which way?'] * 3 + ['And then?'])
        self.assertEqual([message.get('replacedBy') for message in asked], [second, third, None, None])
        self.assertEqual([(message['content'], message.get('replacedBy')) for message in written
                          if message['role'] == 'assistant'],
                         [('First answer.', second), ('', third), ('Third answer.', None), ('Later answer.', None)])
        self.assertEqual(written[3]['response_metadata']['status'], 'failed')  # the failed turn's own end


class ExportFileTests(unittest.TestCase):
    def test_each_type_exports_the_same_files_as_before_history_moved_to_the_run_store(self):
        pinned = json.loads(FIXTURE.read_text(encoding='utf-8'))
        made = exports()
        self.assertEqual(set(made), set(pinned))
        for name, files in made.items():
            for format in ('markdown', 'json'):
                with self.subTest(type=name, format=format):
                    self.assertEqual(files[format], pinned[name][format])


if __name__ == '__main__':
    import sys
    Path(sys.argv[1]).write_text(json.dumps(exports(), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
