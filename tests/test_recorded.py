"""The comparison of two recordings of Tureen's runs (`tests/recorded`, `tools/recorded.sh`) and the labels that stand for what
cannot be fixed, on made-up recordings: each kind of difference is said by its place and its words, a link between two ids that
changed is found though each id looks as it did, and an id is one only where it stands by itself. No run is played here."""
import copy
import io
import json
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

FOLDER = str(Path(__file__).with_name('recorded'))
sys.path.insert(0, FOLDER)
try:
    import comparing
    import keeping
    import labels
    import reach
finally:
    sys.path.remove(FOLDER)

WORDS = 'Reads a file of the working folder, whole or in part, with the number of each line before it.'


def tool(name, words=WORDS):
    return {'type': 'function', 'function': {'name': name, 'description': words, 'parameters': {'type': 'object'}}}


def event(kind, number, **fields):
    return {'notice': 'notifications/event', 'taskId': '<id 2>', 'sequence': number, 'event': {'type': kind, **fields}}


def request(*messages):
    return {'to': 'http://127.0.0.1:11434', 'method': 'POST', 'path': '/api/chat', 'headers': {}, 'answered': 200,
            'body': {'model': 'heron', 'messages': list(messages), 'stream': True, 'tools': [tool('read'), tool('write'), tool('shell')]}}


def scene():
    """A made-up recording of one scene: the run of two requests, whose ids are met in an answer first."""
    return {
        'requests': [request({'role': 'user', 'content': 'Go.'}), request({'role': 'user', 'content': 'Go.'}, {'role': 'tool', 'content': 'Kept as <id 3>.'})],
        'calls': [{'client': 'window', 'calls': [{'method': 'SendMessage', 'params': {}, 'answer': {'task': {'id': '<id 2>', 'contextId': '<id 1>'}}}]}],
        'events': [[event('RUN_STARTED', 1, runId='<id 2>'), event('TOOL_CALL_START', 2, toolCallId='<id 3>', toolCallName='write'),
                    event('TOOL_CALL_END', 3, toolCallId='<id 3>'), event('TOOL_CALL_RESULT', 4, toolCallId='<id 3>', content='Wrote it.'),
                    event('RUN_FINISHED', 5, runId='<id 2>')]],
        'rows': {'runs': {'new': [{'id': '<id 2>', 'session_id': '<id 1>', 'state': 'completed', 'cost': 0.5}]}},
        'files': {'new': {'data/artifacts/<id 3>': {'size': 3, 'text': 'one'}}, 'changed': {}, 'gone': []}, 'ran': {'write': 1}}


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.old, self.new = {'writing': scene(), 'other': scene()}, {'writing': scene(), 'other': scene()}

    def said(self, lines=None):
        """What is said of the scene `writing`, the only one that differs."""
        found = comparing.differing(self.old, self.new)
        self.assertEqual(list(found), ['writing'])
        if lines is not None:
            self.assertEqual(len(found['writing']), lines, found)
        return '\n'.join(found['writing'])

    def holds(self, text, *words):
        for each in words:
            self.assertIn(each, text)

    def test_two_that_are_alike_agree(self):
        self.assertEqual(comparing.differing(self.old, self.new), {})

    def test_a_word_of_a_tool_s_description_is_said_once_with_the_request_the_tool_and_both_words(self):
        for made in self.new['writing']['requests']:
            made['body']['tools'][1] = tool('write', WORDS.replace('number', 'count'))
        self.holds(self.said(4), 'request 1 (POST /api/chat).body.tools[1] (write).function.description', '[number] of each', '[count] of each',
                   'at 1 more places, as request 2')

    def test_two_tools_in_each_other_s_place(self):
        tools = self.new['writing']['requests'][1]['body']['tools']
        tools[0], tools[1] = tools[1], tools[0]
        self.holds(self.said(3), 'request 2 (POST /api/chat).body.tools: another order from [0] on', 'was: read, write', 'is:  write, read')

    def test_a_tool_that_is_gone_and_one_that_is_new(self):
        self.new['writing']['requests'][0]['body']['tools'][2] = tool('command')
        self.holds(self.said(4), 'tools[2] (shell) is gone', 'tools[2] (command) is new')

    def test_a_member_moved_within_a_body_though_the_values_are_the_same(self):
        made = self.new['writing']['requests'][0]
        made['body'] = {name: made['body'][name] for name in ('messages', 'model', 'stream', 'tools')}
        self.assertEqual(made, self.old['writing']['requests'][0])  # as Python compares them
        self.holds(self.said(3), 'request 1 (POST /api/chat).body: the members stand in another order', 'was: model, messages', 'is:  messages, model')

    def test_an_event_left_out_is_one_difference_and_the_numbers_after_it_another(self):
        events = self.new['writing']['events'][0]
        del events[2]
        for number, item in enumerate(events, 1):
            item['sequence'] = number
        self.holds(self.said(6), 'run 1, event 3 (TOOL_CALL_END) is gone', 'event 4 (TOOL_CALL_RESULT).sequence', 'at 1 more places')

    def test_an_event_that_is_new_beside_one_that_is_another(self):
        """Each event is put beside one of its kind, so that the one more is told as one."""
        events = self.new['writing']['events'][0]
        events[3]['event']['content'] = 'Wrote them.'
        events.insert(3, event('ACTIVITY_SNAPSHOT', 4, activityType='progress'))
        self.holds(self.said(5), 'run 1, event 4 (ACTIVITY_SNAPSHOT) of the new ones is new', 'event 4 (TOOL_CALL_RESULT).event.content is another',
                   'Wrote [it.]', 'Wrote [them.]')

    def test_what_the_comparison_has_no_words_for_is_a_difference_all_the_same(self):
        self.new['writing']['requests'][1]['body']['stream'] = False
        with unittest.mock.patch.object(comparing.Comparison, 'lines', lambda _self: []):
            self.assertIn('no words for', self.said(1))

    def test_a_stream_that_ends_for_another_reason(self):
        for recording, reason in ((self.old, 'finished'), (self.new, 'stopped')):
            recording['writing']['events'][0].append({'the stream is': 'ended', 'answer': {'reason': reason}})
        self.holds(self.said(3), 'run 1, event 6 (the stream is ended).answer.reason is another', '[finished]', '[stopped]')

    def test_a_label_of_another_form(self):
        self.new['writing']['rows']['runs']['new'][0]['id'] = '<id 2, 32 digits>'
        self.holds(self.said(3), 'rows.runs.new[0].id is another', '<id 2, 32 digits>')

    def test_two_events_in_another_order(self):
        events = self.new['writing']['events'][0]
        events[2], events[3] = events[3], events[2]
        self.holds(self.said(), 'run 1, event', 'TOOL_CALL_')

    def test_a_column_with_another_value_and_one_of_another_type(self):
        row = self.new['writing']['rows']['runs']['new'][0]
        row['state'], row['cost'] = 'failed', '0.5'
        self.holds(self.said(6), 'rows.runs.new[0].state is another', '[completed]', '[failed]', 'rows.runs.new[0].cost is another', '"0.5"')

    def test_a_whole_number_is_not_the_same_as_a_fraction_or_as_true(self):
        for value, other in ((1, 1.0), (1, True), (0, False), (None, 0)):
            with self.subTest(value=value, other=other):
                self.old['writing']['ran']['write'], self.new['writing']['ran']['write'] = value, other
                self.holds(self.said(3), 'ran.write is another')

    def test_a_tool_that_ran_twice(self):
        self.new['writing']['ran']['write'] = 2
        self.new['writing']['requests'][0]['body']['model'] = 'wren'
        self.assertIn('ran.write is another\n      was: 1\n      is:  2', self.said(6)[:80])  # first of all that is said

    def test_what_is_in_one_alone(self):
        for where, name, words in (('rows', 'notes', 'rows.notes is new'), ('files', 'kept', 'files.kept is new')):
            with self.subTest(where=where):
                self.new = copy.deepcopy(self.old)
                self.new['writing'][where][name] = {'new': [{'id': 1}]}
                self.holds(self.said(2), words)
        self.new = copy.deepcopy(self.old)
        del self.new['writing']['rows']['runs']['new'][0]['cost']
        self.holds(self.said(2), 'rows.runs.new[0].cost is gone')
        for one, other, words in ((self.old, {'writing': scene()}, 'only in the old'), ({'writing': scene()}, self.old, 'only in the new')):
            found = comparing.differing(one, other)
            self.assertEqual(list(found), ['other'])
            self.holds(found['other'][0], words)

    def test_ids_that_have_other_numbers_throughout_are_the_same(self):
        """One id more was made before them."""
        text = json.dumps(self.new['writing'])
        for number in (3, 2, 1):
            text = text.replace(f'<id {number}>', f'<id {number + 4}>')
        self.new['writing'] = json.loads(text)
        self.assertEqual(comparing.differing(self.old, self.new), {})

    def test_a_link_between_two_ids_that_is_another_though_each_looks_the_same(self):
        for change, where in ((lambda made: made['events'][0][3]['event'].update(toolCallId='<id 2>'), 'event 4 (TOOL_CALL_RESULT)'),
                              (lambda made: made['rows']['runs']['new'][0].update(session_id='<id 9>'), 'rows.runs.new[0].session_id')):
            with self.subTest(where=where):
                self.new = copy.deepcopy(self.old)
                change(self.new['writing'])
                self.holds(self.said(3), where, 'names another thing', 'the one of ')

    def test_a_link_in_a_file_s_name(self):
        files = self.new['writing']['files']
        files['new'] = {'data/artifacts/<id 1>': files['new'].pop('data/artifacts/<id 3>')}
        self.holds(self.said(), 'data/artifacts/<id 3>')

    def test_a_scene_says_no_more_than_its_lines_and_how_much_is_left(self):
        rows = self.new['writing']['rows']['runs']['new'][0]
        self.old['writing']['rows']['runs']['new'][0].update({f'column {number}': f'old {number}' for number in range(40)})
        rows.update({f'column {number}': f'new {number}' for number in range(40)})
        said = comparing.differing(self.old, self.new)['writing']
        self.assertLessEqual(len(said), comparing.MOST_LINES + 1)
        self.assertRegex(said[-1], r'and \d+ more differences')

    def test_a_long_text_is_shown_by_the_words_round_what_differs(self):
        text = 'The river runs from the spring to the sea. ' * 400
        one, other = comparing.pieces(f'{text}By the weir stands a heron. {text}', f'{text}By the weir stands a wren. {text}')
        self.assertIn('stands a [heron.] The river', one)
        self.assertIn('stands a [wren.] The river', other)
        self.assertLess(max(len(one), len(other)), 200)


class KeepingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='tureen-recorded-')
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_what_is_kept_is_read_back_whole_and_a_long_piece_is_there_once(self):
        scenes = {'writing': scene(), 'other': scene()}
        scenes['other']['requests'][0]['body']['messages'][0]['content'] = 'One line.\nAnd another, so that it is long enough to be told apart.\n'
        keeping.write(self.folder, scenes)
        found = keeping.read(self.folder)
        self.assertEqual(comparing.text_of(found['writing']), comparing.text_of(scenes['writing']))  # the members' order too
        self.assertEqual(comparing.text_of(found['other']), comparing.text_of(scenes['other']))
        self.assertEqual(sum(path.read_text().count(WORDS) for path in self.folder.glob('*.json')), 1)

    def test_messages_that_go_on_from_the_request_before_are_read_back_whole(self):
        said = [{'role': 'user', 'content': f'{number}'} for number in range(6)]
        for bodies in ([said[:3], said[:5], said], [said[:4], said[2:]], [said, said[:3]], [said[:2], [], said], [said, 'not a list', said],
                       [[*said[:3], {'content': '3', 'role': 'user'}], said]):
            for apart in (False, True):
                with self.subTest(bodies=bodies, apart=apart):
                    requests = [{**request(), 'body': {'model': 'heron', 'messages': each}} for each in bodies]
                    requests.append({'method': 'GET', 'path': '/api/tags', 'body': None})
                    whole = {'one': {**scene(), 'requests': {'the heron': requests, 'the wren': requests} if apart else requests}}
                    keeping.write(self.folder, whole)
                    self.assertEqual(comparing.text_of(keeping.read(self.folder)['one']), comparing.text_of(whole['one']))

    def test_a_value_that_looks_like_a_form_of_the_keeping_is_refused(self):
        for value in ({'kept': 0}, {'lines': ['one', 'two']}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'one'):
                keeping.write(self.folder, {'one': {**scene(), 'log': [value]}})

    def test_the_comparison_ends_in_one_line_and_a_number(self):
        for name, made in (('old', scene()), ('same', scene()), ('new', {**scene(), 'ran': {'write': 2}})):
            keeping.write(self.folder / name, {'writing': made})
        for name, code, words in (('same', 0, 'RECORDINGS AGREE'), ('new', 1, 'RECORDINGS DIFFER')):
            with self.subTest(name=name), redirect_stdout(io.StringIO()) as said:
                self.assertEqual(comparing.main(self.folder / 'old', self.folder / name), code)
            self.assertEqual(said.getvalue().strip().split('\n')[-1], words)

    def test_a_folder_with_no_recording_is_no_recording_that_agrees(self):
        with self.assertRaises(FileNotFoundError):
            keeping.read(self.folder)


def made(number, whole=True):
    return f'c0de{number:04x}-c0de-40de-80de-c0de00000000' if whole else f'c0de{number:04x}'


class LabelTests(unittest.TestCase):
    def setUp(self):
        self.labels = labels.Labels()

    def test_an_id_is_one_label_wherever_it_stands(self):
        found = self.labels.of({'id': made(7), 'text': f'Kept as tureen:artifact/{made(9)}, for {made(7)}.', made(9): [made(7, False), made(9).replace('-', '')]})
        self.assertEqual(found, {'id': '<id 1>', 'text': 'Kept as tureen:artifact/<id 2>, for <id 1>.', '<id 2>': ['<id 1, short>', '<id 2, 32 digits>']})
        self.assertEqual(self.labels.of(made(9, False) + 'e' * 16), '<id 2, token of 24>')

    def test_an_id_inside_a_longer_word_is_left_alone_and_told(self):
        for text in (f'x{made(7)}', f'{made(7)}0', f'{made(7, False)}abc'):
            with self.subTest(text=text):
                self.assertEqual(self.labels.of(text), text)
                self.assertEqual(self.labels.left.pop(), text)
        self.assertEqual(self.labels.ids, {})

    def test_what_only_looks_like_an_id_is_compared_as_it_is(self):
        for text in ('3f2c9a10-7be1-4c6e-9d2b-0a1b2c3d4e5f', 'f01d0007-f01d-401d-801d-f01d00000000', '0123456789abcdef', 'a decoded word'):
            self.assertEqual(self.labels.of(text), text)
        self.assertEqual(self.labels.left, [])

    def test_a_time_of_the_clock_is_cut_to_its_minute_and_keeps_its_form(self):
        at = reach.BEGIN + 3 * 60 + 0.417
        for value, label in ((at, '<minute 3, seconds>'), (int(at), '<minute 3, whole seconds>'), (float(int(at)), '<minute 3, whole seconds>'),
                             (int(at * 1000), '<minute 3, milliseconds>'), (int(at * 1000) + 0.5, '<minute 3, parts of milliseconds>'),
                             (str(int(at * 1000)), '<minute 3, milliseconds as text>'), ('2031-03-04T05:03:00Z', '<minute 3>'),
                             ('2031-03-04T05:03:00.417Z', '<minute 3, with milliseconds>'), ('2031-03-04T05:03:00.417000Z', '<minute 3, with microseconds>'),
                             ('2031-03-04T05:03:00.4Z', '<minute 3, 1 places>'), ('[2031-03-04 05:03:00] begun', '[<minute 3, as a log has it>] begun')):
            with self.subTest(value=value):
                self.assertEqual(self.labels.of(value), label)
        for value in (reach.BEFORE + 60, 1700000000, 42, 0.417, True, None, '2031-03-03T09:01:00Z', '2026-01-01T00:00:00Z'):
            with self.subTest(value=value):
                self.assertIs(type(self.labels.of(value)), type(value))
                self.assertEqual(self.labels.of(value), value)

    def test_seconds_are_replaced_by_their_field_and_no_other_number_is(self):
        self.assertEqual(self.labels.of({'elapsedSeconds': 0.2, 'seconds': 60, 'facts': {'seconds': 0.1, 'bytes': 3}}),
                         {'elapsedSeconds': '<seconds>', 'seconds': 60, 'facts': {'seconds': '<seconds>', 'bytes': 3}})
        self.assertEqual(self.labels.of('Exit code 0. It ran on this computer, not contained, in /tmp/a, for 0.1 seconds.\nIt took 3 seconds.'),
                         'Exit code 0. It ran on this computer, not contained, in /tmp/a, for <seconds> seconds.\nIt took 3 seconds.')
        self.assertEqual(self.labels.of('It is still running after 1.0 seconds, on this computer.\nc2 is still running, after 1.5 seconds.'),
                         'It is still running after <seconds> seconds, on this computer.\nc2 is still running, after <seconds> seconds.')

    def test_the_files_a_set_gave_stand_by_their_names_and_no_other_column_is_put_in_order(self):
        given = {'run_repositories': {'new': [{'before': {'json, spaced': {'b': 1, 'a': 2}}, 'after': {'json, spaced': {'b': 1, 'a': 2}}}]}}
        row, = self.labels.of(given)['run_repositories']['new']
        self.assertEqual([list(row[name]['json, spaced']) for name in ('before', 'after')], [['a', 'b'], ['b', 'a']])

    def test_the_pieces_of_a_message_are_one_however_they_were_cut(self):
        def stream(*pieces):
            return [event('TEXT_MESSAGE_START', 1, messageId='a'),
                    *({'requestId': 4, 'taskId': 't', 'event': {'type': 'TEXT_MESSAGE_CONTENT', 'messageId': name, 'delta': piece}} for name, piece in pieces),
                    event('TEXT_MESSAGE_END', 2, messageId='a')]
        whole = labels.joined(stream(('a', 'The heron'), ('a', ' stands.'), ('b', 'No.')))
        self.assertEqual(whole, labels.joined(stream(('a', 'The '), ('a', 'heron stands.'), ('b', 'No.'))))
        self.assertEqual([item['event'].get('delta') for item in whole], [None, 'The heron stands.', 'No.', None])
        self.assertNotIn('requestId', whole[1])

    def test_how_a_stream_ends_is_kept_and_that_it_is_open_is_not(self):
        opened, ended = {'notice': labels.OPENED, 'requestId': 4, 'replayed': 2}, {'the stream is': 'ended', 'answer': {'reason': 'finished'}}
        other = {'notice': 'notifications/of/another/kind', 'requestId': 4, 'taskId': 't'}
        self.assertEqual(labels.joined([opened, event('RUN_STARTED', 1), other, ended]),
                         [event('RUN_STARTED', 1), {'notice': 'notifications/of/another/kind', 'taskId': 't'}, ended])
        apart = labels.by_agent({'events': [[event('RUN_STARTED', 1), ended]], 'requests': [], 'rows': {}})
        self.assertEqual(apart['events'][0]['the stream'], [ended])

    def test_only_looks_at_several_hosts_running_are_put_in_one_order(self):
        def asked(method, to, path='/'):
            return {'method': method, 'to': to, 'path': path}
        found = labels.in_order([asked('POST', 'b'), asked('GET', 'c'), asked('GET', 'a', '/1'), asked('GET', 'a', '/0'), asked('POST', 'a'), asked('GET', 'b')])
        self.assertEqual([(each['method'], each['to'], each['path']) for each in found],
                         [('POST', 'b', '/'), ('GET', 'a', '/1'), ('GET', 'a', '/0'), ('GET', 'c', '/'), ('POST', 'a', '/'), ('GET', 'b', '/')])

    def test_calls_an_outside_server_had_at_once_stand_by_what_they_ask(self):
        def asked(number, bird, tool='note'):
            return {'method': 'tools/call', 'id': number, 'params': {'name': tool, 'arguments': {'bird': bird}, '_meta': {'token': number}}}

        def order(*lines):
            return [(each['id'], each['params']['name'], each['params']['arguments']['bird'], each['params']['_meta']['token'])
                    for each in labels.side_by_side(list(lines)) if each['method'] == 'tools/call']
        first, listed = [asked(1, 'wren', 'look'), {'answered': 1}], {'method': 'tools/list', 'id': 2}
        kept = [(1, 'look', 'wren', 1), (3, 'note', 'heron', 3), (4, 'note', 'wren', 4)]
        self.assertEqual(order(*first, listed, asked(3, 'wren'), asked(4, 'heron'), {'answered': 4}, {'answered': 3}), kept)
        self.assertEqual(order(*first, listed, asked(3, 'heron'), {'answered': 3}, asked(4, 'wren')), kept)
        self.assertEqual(order(asked(3, 'wren'), {'answered': 3}, asked(4, 'heron')), [(3, 'note', 'wren', 3), (4, 'note', 'heron', 4)])

    def test_agents_side_by_side_are_each_kept_in_their_own_order(self):
        """Whichever of the two came first; and two events of one agent in another order are still a difference."""
        parent, child = [event('STEP_STARTED', 0), event('STEP_FINISHED', 0)], [event(kind, 0, subagentRunId='s') for kind in ('STEP_STARTED', 'STEP_FINISHED')]

        def kept(*events):
            begun = event('SUBAGENT_STARTED', 1, subagentRunId='s', name='the heron')
            made = [begun, *({**item, 'sequence': number} for number, item in enumerate(events, 2))]
            return labels.by_agent({'events': [made], 'requests': [{'of': 'the heron', 'path': '/a'}, {'path': '/b'}],
                                    'rows': {'run_events': {'new': [{'position': number, **item} for number, item in enumerate(made)]}}})
        one = kept(parent[0], child[0], child[1], parent[1])
        self.assertEqual(one, kept(child[0], parent[0], parent[1], child[1]))
        self.assertNotEqual(one, kept(parent[0], child[1], child[0], parent[1]))
        self.assertEqual(list(one['requests']), ['/b', 'the heron'])


if __name__ == '__main__':
    unittest.main()
