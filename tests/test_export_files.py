"""The exported files of a session of each type, pinned: what export writes is read from the run store alone."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.app_context import AppContext
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.export import export_json, export_markdown
from src.run_store import RunChange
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
