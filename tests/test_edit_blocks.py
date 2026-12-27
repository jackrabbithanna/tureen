"""The edit format for each model (step 7, WP-181): search/replace blocks in a model's text beside the `edit` tool.

The parser alone (`agent.blocks.parse`), pure: one block and several, several files, a block in a fence, CRLF, the
slips it forgives and those it does not, each malformed kind in words with the expected form. Then through a real
engine with the chat's scripted host (no model is called), in folders the test made under a temporary folder
(`test_new_agent.NewAgentCase`): a model in each form makes the same change, with the same bytes, the same kept change
and the same result; the block form offers no `edit` and describes blocks, the tool form parses none; a block is a call
of `edit` Tureen makes, asked about, refused and kept as one; blocks apply in order, a failed one stops no other file's,
and a later one of its file is not applied; results go back as the user's words; the other form is suggested once a
run, in each direction; `changes/revert` puts a block's change back; the setting round-trips through the engine calls
and is read by a run. No process is started."""
import json
import os
import unittest

import engine_modes

from src.agent import blocks
from src.agent.blocks import parse
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import EngineError, InvalidParamsError
from src.tools import executor, os_write
from src.tools.policy import EDIT_NO_MATCH
from test_chat_run import call, done, piece
from test_new_agent import NewAgentCase

NOTES = 'one\ntwo\nthree\n'


def block(path, search, replace):
    """A block as D1's prompt asks for it."""
    return f'{path}\n{blocks.SEARCH}\n{search}{blocks.DIVIDER}\n{replace}{blocks.REPLACE}\n'


class ParseTests(unittest.TestCase):
    def test_one_block(self):
        found, = parse('Here it is.\n\n' + block('src/app.py', 'x = 1\n', 'x = 2\n') + '\nDone.')
        self.assertEqual(found, blocks.Block(1, 'src/app.py', 'x = 1\n', 'x = 2\n'))
        self.assertIsNone(found.words())
        self.assertEqual(found.call(), {'function': {'name': 'edit', 'arguments': {
            'path': 'src/app.py', 'old_text': 'x = 1\n', 'new_text': 'x = 2\n'}}})

    def test_several_blocks_and_several_files_in_order(self):
        text = (block('a.txt', 'one\n', 'ONE\n') + block('b.txt', 'two\nthree\n', 'TWO\n') + 'and\n'
                + block('a.txt', 'four\n', ''))
        self.assertEqual([(found.number, found.path, found.search, found.replace) for found in parse(text)],
                         [(1, 'a.txt', 'one\n', 'ONE\n'), (2, 'b.txt', 'two\nthree\n', 'TWO\n'), (3, 'a.txt', 'four\n', '')])

    def test_a_block_inside_a_fence_and_the_slips_d1_saw_are_forgiven(self):
        for text in ('notes.txt\n```python\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n```\n',
                     '```\nnotes.txt\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n```\n',
                     '`notes.txt`\n<<<<<<< SEARCH  \nx\n=======\t\ny\n>>>>>>> REPLACE \n',
                     '**notes.txt**:\n~~~\n<<<<<<<SEARCH\nx\n=======\ny\n>>>>>>>REPLACE\n~~~',
                     'notes.txt:\r\n<<<<<<< SEARCH\r\nx\r\n=======\r\ny\r\n>>>>>>> REPLACE\r\n'):
            with self.subTest(text=text):
                self.assertEqual(parse(text), [blocks.Block(1, 'notes.txt', 'x\n', 'y\n')])

    def test_a_path_with_spaces_and_lines_kept_as_written(self):
        found, = parse(block('my notes/to do.txt', '\tdone  \n\n', '\tDONE  \n\n'))
        self.assertEqual((found.path, found.search, found.replace), ('my notes/to do.txt', '\tdone  \n\n', '\tDONE  \n\n'))

    def test_markers_inside_the_replaced_text(self):
        # A conflict marker that is no block's marker is content; a second divider is refused, never guessed.
        found, = parse(block('a.txt', 'x\n', '<<<<<<< HEAD\n>>>>>>> theirs\n'))
        self.assertEqual(found.replace, '<<<<<<< HEAD\n>>>>>>> theirs\n')
        found, = parse(block('a.rst', 'Title\n', 'Title\n=======\n'))
        self.assertEqual(found.fault, blocks.DIVIDERS)
        self.assertIn('more than one =======', found.words())
        # An indented marker is not one: it is content of the block around it.
        found, = parse(block('a.txt', '  =======\n', 'x\n'))
        self.assertEqual(found.search, '  =======\n')

    def test_each_malformed_kind_fails_in_words_with_the_expected_form(self):
        cases = {
            blocks.NO_PATH: '<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n',
            blocks.OPTION: block('--output=/etc/passwd', 'x\n', 'y\n'),
            blocks.BAD_PATH: block('a\x00b', 'x\n', 'y\n'),
            blocks.NO_DIVIDER: 'a.txt\n<<<<<<< SEARCH\nx\n>>>>>>> REPLACE\n',
            blocks.NO_END: 'a.txt\n<<<<<<< SEARCH\nx\n=======\ny\n',
            blocks.NO_START: 'a.txt\nx\n=======\ny\n>>>>>>> REPLACE\n',
            blocks.EMPTY: block('a.txt', '', 'new\n'),
        }
        for kind, text in cases.items():
            with self.subTest(kind=kind):
                found, = parse(text)
                self.assertEqual(found.fault, kind)
                words = found.words()
                self.assertTrue(words.startswith('This block was not applied: '), words)
                self.assertIn('Nothing was changed by it.', words)
                self.assertTrue(words.endswith(blocks.EXPECTED))
                self.assertNotIn('old_text', found.arguments())

    def test_no_path_is_guessed_nor_carried_over_and_a_blank_line_is_not_forgiven(self):
        first, second = parse(block('a.txt', 'x\n', 'y\n') + '<<<<<<< SEARCH\nz\n=======\nw\n>>>>>>> REPLACE\n')
        self.assertIsNone(first.fault)
        self.assertEqual((second.path, second.fault), (None, blocks.NO_PATH))
        found, = parse('a.txt\n\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n')
        self.assertEqual(found.fault, blocks.NO_PATH)

    def test_a_block_left_open_ends_at_the_next_one(self):
        first, second = parse('a.txt\n<<<<<<< SEARCH\nx\n' + block('b.txt', 'y\n', 'z\n'))
        self.assertEqual(first.fault, blocks.NO_DIVIDER)
        self.assertEqual((second.number, second.path, second.fault), (2, 'b.txt', None))

    def test_text_with_no_block(self):
        for text in ('', 'Done: nothing to change.', 'Heading\n=======\n', None):
            self.assertEqual(parse(text), [])


class MatchingTests(unittest.TestCase):
    def test_a_block_matches_whole_lines_where_the_edit_tool_matches_text(self):
        text = 'max = 1\ny = 2\n'
        self.assertEqual(os_write.matched(text, 'x = 1\n', 'x = 9\n').text, 'max = 9\ny = 2\n')
        with self.assertRaises(os_write.EditFailed) as raised:
            os_write.matched(text, 'x = 1\n', 'x = 9\n', whole_lines=True)
        self.assertEqual(raised.exception.kind, os_write.MISSING)
        self.assertEqual(os_write.matched(text, 'y = 2\n', '', whole_lines=True).text, 'max = 1\n')
        # The last line of a file with no line break is matched by the next rung, and keeps having none.
        self.assertEqual(os_write.matched('a\nb', 'b\n', 'c\n', whole_lines=True).text, 'a\nc')


class BlockCase(NewAgentCase):
    def form(self, value, model='one'):
        self.engine.set_model_settings({'hostId': 'a41d', 'model': model, 'editFormat': value})

    def text(self, relative):
        with open(os.path.join(self.work, relative), 'rb') as stream:
            return stream.read()

    def starts(self, task_id):
        return [event for event in self.stored_of(task_id, ev.TOOL_CALL_START)]

    def outcome(self, task_id):
        """Each result's (name, ending, code, content), in order."""
        starts = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [(starts[event['toolCallId']]['toolCallName'], self.ours(event).get('ending'),
                 self.ours(event).get('code'), event['content'])
                for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]

    def suggestions(self, task_id):
        return [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.EDIT_FORMAT]


class SameChangeTests(BlockCase):
    def test_a_scripted_model_in_each_form_makes_the_same_change(self):
        tool = self.new_agent([piece(calls=[call('edit', path='notes.txt', old_text='two\n', new_text='TWO\n')]),
                               done()], [piece('Done.'), done()])
        self.assertEqual(tool['status']['state'], rec.COMPLETED)
        made = self.text('notes.txt')
        tool_change, = self.engine.list_changes({'runId': tool['id']})['changes']
        tool_result, = self.outcome(tool['id'])
        self.assertNotIn('edit_format', self.system(0))
        self.assertIn('edit', self.offered(0))
        self.write('notes.txt', NOTES)
        self.form(blocks.BLOCK)
        reply = 'I will change it.\n\n' + block('notes.txt', 'two\n', 'TWO\n')
        task = self.new_agent([piece(reply), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.text('notes.txt'), made)
        self.assertEqual(made, b'one\nTWO\nthree\n')
        # The same kept change, and the same result with its diff.
        change, = self.engine.list_changes({'runId': task['id']})['changes']
        self.assertEqual({key: change[key] for key in ('path', 'created', 'canRevert', 'changedSince', 'reverted')},
                         {key: tool_change[key] for key in ('path', 'created', 'canRevert', 'changedSince', 'reverted')})
        result, = self.outcome(task['id'])
        self.assertEqual(result, tool_result)
        self.assertEqual(result[:3], ('edit', 'ok', None))
        self.assertIn('-two\n+TWO', result[3])
        # The block form: no edit offered, the blocks described, the call Tureen's, marked, with no model's call.
        self.assertNotIn('edit', self.offered(2))
        self.assertLessEqual({'read', 'write', 'ls'}, set(self.offered(2)))
        self.assertIn(blocks.prompt(self.work), self.system(2))
        self.assertNotIn(self.work + '/example.py', self.system(0))
        start, = self.starts(task['id'])
        self.assertEqual(self.ours(start).get('block'), 1)
        self.assertNotIn('call', self.ours(start))
        self.assertEqual(change['toolCallId'], start['toolCallId'])
        self.assertEqual(json.loads(self.stored_args(task['id'], start['toolCallId'])),
                         {'path': 'notes.txt', 'old_text': 'two\n', 'new_text': 'TWO\n'})
        # The model's text is its message; the result comes back as the user's words, not as a tool's.
        sent = self.given(3)
        self.assertEqual([message['role'] for message in sent[-2:]], ['assistant', 'user'])
        self.assertEqual(sent[-2]['content'], reply)
        self.assertNotIn('tool_calls', sent[-2])
        self.assertTrue(sent[-1]['content'].startswith(blocks.RESULTS + '\n\nBlock 1 (notes.txt): ' + blocks.APPLIED))
        self.assertIn('-two\n+TWO', sent[-1]['content'])
        self.assertNotIn('tool', [message['role'] for message in sent])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])

    def stored_args(self, task_id, call_id):
        return next(row['content'] for row in self.db.runs.read_events(task_id)
                    if row['type'] == ev.TOOL_CALL_START and row['event']['toolCallId'] == call_id)

    def test_crlf_text_and_a_crlf_file(self):
        self.form(blocks.BLOCK)
        with open(os.path.join(self.work, 'dos.txt'), 'wb') as stream:
            stream.write(b'one\r\ntwo\r\n')
        reply = 'dos.txt\r\n<<<<<<< SEARCH\r\ntwo\r\n=======\r\nTWO\r\n>>>>>>> REPLACE\r\n'
        self.new_agent([piece(reply), done()], [piece('Done.'), done()])
        self.assertEqual(self.text('dos.txt'), b'one\r\nTWO\r\n')


class FormTests(BlockCase):
    def test_the_tool_form_parses_no_block_and_gives_no_hint(self):
        reply = 'Change it so:\n' + block('notes.txt', 'two\n', 'TWO\n')
        task = self.new_agent([piece(reply), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.text('notes.txt'), NOTES.encode())
        self.assertEqual(self.starts(task['id']), [])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(reply)])

    def test_a_reply_with_no_block_and_no_call_is_the_answer(self):
        self.form(blocks.BLOCK)
        task = self.new_agent([piece('Nothing needs changing.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)

    def test_blocks_apply_before_the_reply_s_calls_in_one_round(self):
        self.form(blocks.BLOCK)
        task = self.new_agent([piece(block('notes.txt', 'two\n', 'TWO\n'), calls=[call('read', path='notes.txt')]),
                               done()], [piece('Done.'), done()])
        self.assertEqual([found[:3] for found in self.outcome(task['id'])], [('edit', 'ok', None), ('read', 'ok', None)])
        self.assertIn('TWO', self.outcome(task['id'])[1][3])
        rounds = {self.ours(start)['round'] for start in self.starts(task['id'])}
        self.assertEqual(len(rounds), 1)
        sent = self.given(1)
        self.assertEqual([message['role'] for message in sent[-3:]], ['assistant', 'tool', 'user'])
        self.assertEqual([one['function']['name'] for one in sent[-3]['tool_calls']], ['read'])
        self.assertIn('Block 1 (notes.txt): ' + blocks.APPLIED, sent[-1]['content'])

    def test_two_blocks_on_one_file_apply_in_order(self):
        self.form(blocks.BLOCK)
        reply = block('notes.txt', 'two\n', 'TWO\n') + block('notes.txt', 'TWO\nthree\n', 'TWO\nTHREE\n')
        task = self.new_agent([piece(reply), done()], [piece('Done.'), done()])
        self.assertEqual(self.text('notes.txt'), b'one\nTWO\nTHREE\n')
        self.assertEqual([found[:3] for found in self.outcome(task['id'])], [('edit', 'ok', None)] * 2)
        self.assertEqual(len(self.engine.list_changes({'runId': task['id']})['changes']), 2)

    def test_a_failed_block_stops_no_other_file_but_the_later_blocks_of_its_own(self):
        self.form(blocks.BLOCK)
        self.write('other.txt', 'alpha\n')
        reply = (block('notes.txt', 'missing\n', 'x\n') + block('other.txt', 'alpha\n', 'ALPHA\n')
                 + block('notes.txt', 'one\n', 'ONE\n'))
        task = self.new_agent([piece(reply), done()], [piece('Done.'), done()])
        found = self.outcome(task['id'])
        self.assertEqual([one[:3] for one in found], [('edit', 'error', EDIT_NO_MATCH), ('edit', 'ok', None),
                                                       ('edit', 'error', executor.BLOCK)])
        self.assertIn('block 1 before it names the same file', found[2][3])
        self.assertEqual(self.text('other.txt'), b'ALPHA\n')
        self.assertEqual(self.text('notes.txt'), NOTES.encode())
        words = self.given(1)[-1]['content']
        self.assertIn(f'Block 1 (notes.txt): {self.work}/notes.txt: old_text was not found', words)
        self.assertIn('Block 2 (other.txt): ' + blocks.APPLIED, words)
        self.assertLess(words.index('Block 1'), words.index('Block 2'))

    def test_malformed_blocks_fail_in_words_and_change_nothing(self):
        self.form(blocks.BLOCK)
        reply = ('<<<<<<< SEARCH\none\n=======\nONE\n>>>>>>> REPLACE\n'
                 'notes.txt\n<<<<<<< SEARCH\none\n>>>>>>> REPLACE\n'
                 + block('--force', 'one\n', 'ONE\n') +
                 'notes.txt\n<<<<<<< SEARCH\none\n=======\nONE\n')
        task = self.new_agent([piece(reply), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        found = self.outcome(task['id'])
        self.assertEqual([one[:3] for one in found], [('edit', 'invalid', executor.BLOCK)] * 4)
        for one in found:
            self.assertIn('This block was not applied', one[3])
            self.assertTrue(one[3].endswith(blocks.EXPECTED))
        self.assertIn('no path', found[0][3])
        self.assertIn('no ======= line', found[1][3])
        self.assertIn('begins with "-"', found[2][3])
        self.assertIn('no >>>>>>> REPLACE line', found[3][3])
        self.assertEqual(self.text('notes.txt'), NOTES.encode())
        self.assertEqual(self.engine.list_changes({'runId': task['id']})['changes'], [])
        self.assertIn(blocks.EXPECTED, self.given(1)[-1]['content'])

    def test_the_block_form_offers_no_edit_and_its_record_lists_none(self):
        self.form(blocks.BLOCK)
        task = self.new_agent([piece('Nothing to do.'), done()])
        self.assertNotIn('edit', self.offered())
        started, = self.stored_of(task['id'], ev.RUN_STARTED)
        self.assertNotIn('edit', [tool['name'] for tool in started['input']['tools']])


class PolicyTests(BlockCase):
    def test_a_path_outside_the_folders_is_asked_about_as_edit_s_and_nothing_changes_until_allowed(self):
        self.form(blocks.BLOCK)
        outside = os.path.join(self.elsewhere, 'far.txt')
        with open(outside, 'w', encoding='utf-8') as stream:
            stream.write('far\n')
        task = self.new_agent([piece(block(outside, 'far\n', 'FAR\n')), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item = self.asked(task['id'])
        facts = self.ours(item)
        self.assertEqual((facts['tool'], facts['outside'], facts['path']), ('edit', True, outside))
        self.assertIn('-far\n+FAR', facts['change']['diff'])
        with open(outside, encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'far\n')
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([one[:2] for one in self.outcome(task['id'])], [('edit', 'refused')])
        with open(outside, encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'far\n')

    def test_a_secret_file_is_asked_about_every_time_and_no_line_is_shown(self):
        self.form(blocks.BLOCK)
        # A value no identifier or temporary folder's name can hold: `abc` was once found in a task's.
        self.write('.env', 'TOKEN=KEPT-OUT\n')
        task = self.new_agent([piece(block('.env', 'TOKEN=KEPT-OUT\n', 'TOKEN=PUT-IN\n')), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        facts = self.ours(self.asked(task['id']))
        self.assertEqual((facts['tool'], facts.get('askEvery'), facts['change']['hidden'], facts['change']['diff']),
                         ('edit', True, 'secret', ''))
        self.assertNotIn('KEPT-OUT', json.dumps(self.asked(task['id'])))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.text('.env'), b'TOKEN=PUT-IN\n')
        result, = self.outcome(task['id'])
        self.assertEqual(result[:2], ('edit', 'ok'))
        self.assertNotIn('KEPT-OUT', result[3])
        self.assertNotIn('PUT-IN', result[3])

    def test_a_block_in_a_folder_of_skills_is_asked_about_every_time_with_its_diff(self):
        self.form(blocks.BLOCK)
        os.makedirs(os.path.join(self.work, '.agents', 'skills', 'sums'))
        self.write('.agents/skills/sums/SKILL.md', 'one\ntwo\n')
        task = self.new_agent([piece(block('.agents/skills/sums/SKILL.md', 'two\n', 'TWO\n')), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        facts = self.ours(self.asked(task['id']))
        self.assertEqual((facts['tool'], facts.get('askEvery'), facts['change']['hidden']), ('edit', True, None))
        self.assertIn('-two\n+TWO', facts['change']['diff'])
        self.assertEqual(self.respond(task['id'], 'allow_once')['status']['state'], rec.COMPLETED)
        self.assertEqual(self.text('.agents/skills/sums/SKILL.md'), b'one\nTWO\n')

    def test_revert_puts_back_a_change_a_block_made(self):
        self.form(blocks.BLOCK)
        task = self.new_agent([piece(block('notes.txt', 'two\n', 'TWO\n')), done()], [piece('Done.'), done()])
        self.assertEqual(self.text('notes.txt'), b'one\nTWO\nthree\n')
        change, = self.engine.list_changes({'runId': task['id']})['changes']
        self.assertEqual(self.engine.revert_changes({'id': change['id']}),
                         {'reverted': [change['id']], 'changedSince': [], 'refused': []})
        self.assertEqual(self.text('notes.txt'), NOTES.encode())


class SuggestionTests(BlockCase):
    def failing(self, form, names):
        if form == blocks.BLOCK:
            return [piece(''.join(block(name, 'missing\n', 'x\n') for name in names)), done()]
        return [piece(calls=[call('edit', path=name, old_text='missing', new_text='x') for name in names]), done()]

    def suggested_once(self, form):
        for name in 'abcdef':
            self.write(f'{name}.txt', 'here\n')
        task = self.new_agent(self.failing(form, ['a.txt', 'b.txt']), self.failing(form, ['c.txt']),
                              self.failing(form, ['d.txt', 'e.txt', 'f.txt']), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        found = self.suggestions(task['id'])
        self.assertEqual(len(found), 1)
        other = blocks.TOOL if form == blocks.BLOCK else blocks.BLOCK
        self.assertEqual({key: found[0][key] for key in ('hostId', 'model', 'form', 'suggested', 'failures')},
                         {'hostId': 'a41d', 'model': 'one', 'form': form, 'suggested': other, 'failures': 3})
        self.assertIn('one failed to match several', found[0]['text'])
        self.assertIn('Model Details', found[0]['text'])
        # It comes after the third failure, before the request that follows it, and never to the model.
        kinds = [(event['type'], event.get('name') or event.get('stepName')) for _s, event in self.stored(task['id'])
                 if event['type'] in (ev.CUSTOM, ev.STEP_STARTED)]
        self.assertEqual(kinds.index((ev.CUSTOM, ev.EDIT_FORMAT)), kinds.index((ev.STEP_STARTED, 'turn 3')) - 1)
        self.assertNotIn('Model Details', json.dumps([made['messages'] for made in self.calls]))
        return found[0]

    def test_after_three_failed_blocks_the_edit_tool_is_suggested_once(self):
        self.form(blocks.BLOCK)
        found = self.suggested_once(blocks.BLOCK)
        self.assertIn('the edit tool', found['text'])

    def test_after_three_failed_edits_blocks_are_suggested_once(self):
        found = self.suggested_once(blocks.TOOL)
        self.assertIn('search/replace blocks', found['text'])

    def test_two_failures_suggest_nothing(self):
        self.form(blocks.BLOCK)
        self.write('a.txt', 'here\n')
        task = self.new_agent(self.failing(blocks.BLOCK, ['a.txt', 'notes.txt']), [piece('Done.'), done()])
        self.assertEqual(self.suggestions(task['id']), [])


class SettingTests(BlockCase):
    def test_the_setting_round_trips_through_the_engine_calls_and_a_run_reads_it(self):
        engine = self.engine
        self.assertEqual(engine.get_model_settings({'hostId': 'a41d', 'model': 'one'}),
                         {'editFormat': 'tool', 'layer': None, 'contextSize': None, 'fallbacks': []})
        self.assertEqual(engine.set_model_settings({'hostId': 'a41d', 'model': 'one', 'editFormat': 'block'}),
                         {'changed': True})
        self.assertEqual(engine.set_model_settings({'hostId': 'a41d', 'model': 'one', 'editFormat': 'block'}),
                         {'changed': False})
        self.assertEqual(engine.get_model_settings({'hostId': 'a41d', 'model': 'one'}),
                         {'editFormat': 'block', 'layer': 'model', 'contextSize': None, 'fallbacks': []})
        self.assertEqual(self.db.settings.model_setting('a41d', 'one', blocks.KEY), 'block')
        self.assertEqual(engine.get_model_settings({'hostId': 'a41d', 'model': 'two'})['editFormat'], 'tool')
        self.new_agent([piece('Nothing to do.'), done()])
        self.assertNotIn('edit', self.offered(0))
        self.assertEqual(engine.set_model_settings({'hostId': 'a41d', 'model': 'one', 'editFormat': 'tool'}),
                         {'changed': True})
        self.assertIsNone(self.db.settings.model_setting('a41d', 'one', blocks.KEY))
        self.new_agent([piece('Nothing to do.'), done()])
        self.assertIn('edit', self.offered(1))
        with self.assertRaises(InvalidParamsError):
            engine.set_model_settings({'hostId': 'a41d', 'model': 'one', 'editFormat': 'diff'})
        with self.assertRaises(EngineError):
            engine.get_model_settings({'hostId': 'nowhere', 'model': 'one'})

    def test_a_run_without_a_folder_is_in_the_tool_form_whatever_its_model_s_setting(self):
        self.form(blocks.BLOCK)
        task = self.run_agent([piece(block('notes.txt', 'two\n', 'TWO\n')), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.starts(task['id']), [])
        self.assertNotIn(blocks.SEARCH, self.system(0))
        self.assertEqual(self.text('notes.txt'), NOTES.encode())


engine_modes.over_socket(globals(), SettingTests, {})


if __name__ == '__main__':
    unittest.main()
