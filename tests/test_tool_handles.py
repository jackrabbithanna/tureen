"""Artifacts a tool stores, and handles in a call's arguments: `tools.handles` alone, then through the executor in real
runs (`tool` runs, and a scripted kind for one reply's calls at once), in process and over the socket."""
import base64
import json
import unittest
import uuid

import engine_modes
import test_engine
import test_tool_executor as executor_tests
import test_tool_run as run_tests
from src import run_words, tool_run
from src.agent import presets
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.knowledge import passage
from src.tools import ToolResult, executor, handles
from src.tools.handles import HandleError, resolve_refs, resolve_text
from src.tools.types import AS_WRITTEN
from tool_kit import handle_tools

TUREEN = ev.TUREEN
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(64))
ANSWERS = {'age_fit': {'answer': 'yes', 'probability': 0.9}, 'tone': {'answer': 'calm', 'probability': 0.6}}
HITS = [{'title': 'Foxes', 'text': 'Foxes are quick.'}, {'title': 'Dogs', 'text': 'Dogs are lazy.'}]


def artifact(handle, data, media_type):
    return handles.Artifact(handle, str(uuid.uuid4()), media_type, len(data), lambda: data)


def lookup_of(*found):
    table = {one.handle: one for one in found}
    return table.get


def ours(event):
    return (event.get('metadata') or {}).get(TUREEN) or {}


class PureTests(unittest.TestCase):
    """The replacing alone, with a lookup over a table."""

    def setUp(self):
        self.text = artifact('text#1', 'a quick fox'.encode(), 'text/plain')
        self.json_text = artifact('text#2', b'{"title": "Fox", "pages": [3, 4]}', 'text/plain')
        self.image = artifact('image#2', PNG, 'image/png')
        self.decision = artifact('decision#3', json.dumps({'answers': ANSWERS}).encode(), 'application/json')
        self.passages = artifact('passages#4', json.dumps({'hits': HITS}).encode(), 'application/json')
        self.lookup = lookup_of(self.text, self.json_text, self.image, self.decision, self.passages)

    def test_a_handle_in_text_is_replaced_by_the_artifact_s_text_several_in_one_string(self):
        value = 'Draw {{text#1}}, then {{ text#1 }} again; {{text#1}}!'
        self.assertEqual(resolve_text(value, self.lookup), 'Draw a quick fox, then a quick fox again; a quick fox!')

    def test_a_decision_is_its_answers_as_short_json_and_passages_are_joined_as_a_search_joins_them(self):
        self.assertEqual(resolve_text('{{decision#3}}', self.lookup), json.dumps(ANSWERS, separators=(',', ':')))
        joined = '\n\n'.join(passage(number, hit) for number, hit in enumerate(HITS, 1))
        self.assertEqual(resolve_text('Read: {{passages#4}}', self.lookup), 'Read: ' + joined)

    def test_a_path_reaches_into_an_artifact(self):
        for written, expected in (('{{decision#3.answers.age_fit.answer}}', 'yes'),
                                  ('p={{decision#3.answers.age_fit.probability}}', 'p=0.9'),
                                  ('{{decision#3.answers.tone}}', '{"answer":"calm","probability":0.6}'),
                                  ('{{passages#4.hits[1].text}}', 'Dogs are lazy.'),
                                  ('{{passages#4.hits.0.title}}', 'Foxes'),
                                  ('{{text#2.pages[1]}}', '4')):
            with self.subTest(written=written):
                self.assertEqual(resolve_text(written, self.lookup), expected)

    def test_nested_values_and_lists_are_replaced_and_the_value_given_is_left_as_it_was(self):
        given = {'prompt': 'x {{text#1}}', 'options': {'list': ['{{text#1}}', 3, None, {'deep': ['{{decision#3.answers'
                                                                                               '.tone.answer}}']}]},
                 '{{text#1}}': 'keys are not read'}
        before = json.loads(json.dumps(given))
        made = resolve_text(given, self.lookup)
        self.assertEqual(made, {'prompt': 'x a quick fox',
                                'options': {'list': ['a quick fox', 3, None, {'deep': ['calm']}]},
                                '{{text#1}}': 'keys are not read'})
        self.assertEqual(given, before)

    def test_braces_that_hold_no_handle_are_left_as_they_are(self):
        for value in ('{{ name }}', 'Hello {{name}}', '{{x#y}}', '{{TEXT#1}}', '{text#1}', '{{text#}}', '{{text#1 x}}',
                      '{{#1}}'):
            with self.subTest(value=value):
                self.assertEqual(resolve_text(value, self.lookup), value)

    def test_a_kept_form_loses_one_equals_sign_and_nothing_is_looked_up(self):
        def none(handle):
            self.fail(f'{handle} was looked up')
        for written, expected in (('{{=text#1}}', '{{text#1}}'),
                                  ('See {{=decision#3.answers.fit[0].text}}.', 'See {{decision#3.answers.fit[0].text}}.'),
                                  ('{{=text#1}} and {{=text#99}}', '{{text#1}} and {{text#99}}'),
                                  ('{{==text#1}}', '{{=text#1}}'), ('{{===text#1.a}}', '{{==text#1.a}}'),
                                  ('{{= text#1 }}', '{{ text#1 }}'), ('{{=text#1 }}', '{{text#1 }}'),
                                  ('{{{=text#1}}}', '{{{text#1}}}'),
                                  (['{{=text#1}}', {'deep': ['a {{=image#2}}', 3, None]}],
                                   ['{{text#1}}', {'deep': ['a {{image#2}}', 3, None]}]),
                                  ({'{{=text#1}}': '{{=text#1}}'}, {'{{=text#1}}': '{{text#1}}'})):
            with self.subTest(written=written):
                self.assertEqual(resolve_text(written, none), expected)
        self.assertEqual(resolve_text('{{=text#1}}: {{text#1}}, {{==text#1}}', self.lookup),
                         '{{text#1}}: a quick fox, {{=text#1}}')
        for left in ('{{=name}}', '{{ name }}', '{{=x#y}}', '{{ =text#1}}', '{{= =text#1}}', '{{=text#}}', '{{=}}',
                     '{=text#1}', '{{=text#1 x}}'):
            with self.subTest(left=left):
                self.assertEqual(resolve_text(left, none), left)

    def test_what_was_put_in_is_each_handle_with_its_path_its_length_and_how_often_it_stands(self):
        value = {'a': ['{{text#1}} and {{ text#1 }}', {'b': '{{text#2.title}}, {{=text#1}}, {{text#2}}'}],
                 'image': {'ref': 'image#2'}}
        given, found = handles.put_in(value, self.lookup)
        self.assertEqual(given, resolve_text(value, self.lookup))
        self.assertEqual(found, [handles.Put('text#1', '', 11, self.text.artifact_id, 2),
                                 handles.Put('text#2', '.title', 3, self.json_text.artifact_id),
                                 handles.Put('text#2', '', 33, self.json_text.artifact_id)])
        self.assertEqual(handles.put_in('{{=text#1}} {{ name }}', self.lookup), ('{{text#1}} {{ name }}', []))
        # Characters, not bytes, and a text of none of them.
        self.assertEqual(handles.put_in('{{text#3}}{{text#4}}', lookup_of(
            artifact('text#3', '\u00fc\U0001f98a'.encode(), 'text/plain'), artifact('text#4', b'', 'text/plain')))[1][0].characters, 2)

    def test_the_lines_a_person_and_a_model_read(self):
        url = artifact_url(self.text.artifact_id)
        facts = {'putIn': [{'handle': 'text#3', 'characters': 7744, 'count': 1, 'artifactUrl': url},
                           {'handle': 'decision#1', 'path': '.a', 'characters': 1, 'count': 2, 'artifactUrl': url}],
                 'putInMore': 4}
        self.assertEqual(run_words.put_in(facts), [
            ('Puts in text#3 (7,744 characters)', url),
            ('Puts in decision#1.a (1 character), 2 times', url), ('Puts in 4 more texts', None)])
        self.assertEqual(executor._said_put_in(facts, 16384).split('\n'), [
            'text#3 (7,744 characters) was put in for {{text#3}}.',
            'decision#1.a (1 character) was put in for {{decision#1.a}}, 2 times.', '4 more texts were put in for handles.'])
        # Lines there is no room for are counted, never cut.
        self.assertEqual(executor._said_put_in(facts, 240).split('\n'), [
            'text#3 (7,744 characters) was put in for {{text#3}}.', '5 more texts were put in for handles.'])
        self.assertEqual(executor._said_put_in(facts, 100), '6 texts were put in for handles.')
        # A log from before has no such member.
        for none in (None, {}, {'ending': 'ok'}, {'putIn': []}, {'putIn': 'x'}, {'putIn': [7, {'handle': 'a'}]}):
            self.assertEqual(run_words.put_in(none), [])
        self.assertEqual(executor._said_put_in({}, 16384), '')

    def test_what_is_kept_comes_back_as_it_was(self):
        given = {'a': ['{{text#1}} {{=text#1}} {{ decision#3.answers }} {{{text#1}}}', '{{name}} {{=name}} {{x#y}}', 4],
                 '{{text#1}}': True}
        written = handles.kept(given)
        self.assertEqual(written['a'][0], '{{=text#1}} {{==text#1}} {{= decision#3.answers }} {{{=text#1}}}')
        self.assertEqual(resolve_text(written, lambda handle: self.fail(handle)), given)

    def test_the_error_of_a_handle_in_text_names_the_kept_form_and_a_ref_s_does_not(self):
        for written, form in (('{{text#5}}', '{{=text#5}}'), ('a {{ text#1.title }}', '{{=text#1.title}}'),
                              ('{{image#2}}', '{{=image#2}}'), ('{{decision#3.answers.age}}', '{{=decision#3.answers.age}}')):
            with self.subTest(written=written):
                with self.assertRaises(HandleError) as raised:
                    resolve_text(written, self.lookup)
                self.assertTrue(str(raised.exception).endswith(f'. To send the braces themselves, write {form}.'),
                                str(raised.exception))
        for act in (lambda: resolve_refs({'ref': 'text#5'}, self.lookup), lambda: handles.value_at(self.text, 'title')):
            with self.assertRaises(HandleError) as raised:
                act()
            self.assertNotIn('braces', str(raised.exception))

    def test_text_put_in_is_not_read_again(self):
        braces = artifact('text#9', b'{{text#1}} stays', 'text/plain')
        self.assertEqual(resolve_text({'a': '{{text#9}}'}, lookup_of(braces, self.text)), {'a': '{{text#1}} stays'})
        self.assertEqual(resolve_refs({'a': '{{text#1}}'}, self.lookup), {'a': '{{text#1}}'})
        both = artifact('text#9', b'{{=text#1}} and {{text#1}}', 'text/plain')
        self.assertEqual(resolve_text('{{text#9}}, {{=text#9}}', lookup_of(both, self.text)),
                         '{{=text#1}} and {{text#1}}, {{text#9}}')

    def test_a_ref_is_replaced_by_the_artifact_as_a_tool_takes_one_wherever_it_is(self):
        image = self.image
        expected = {'ref': 'image#2', 'artifactId': image.artifact_id, 'url': artifact_url(image.artifact_id),
                    'mediaType': 'image/png', 'size': len(PNG)}
        given = {'image': {'ref': 'image#2'}, 'images': [{'ref': 'image#2'}, {'ref': 'text#1'}],
                 'nested': {'deeper': [{'ref': 'image#2'}]}}
        made = resolve_refs(given, self.lookup)
        self.assertEqual(made['image'], expected)
        self.assertEqual(made['images'][0], expected)
        self.assertEqual(made['images'][1]['ref'], 'text#1')
        self.assertEqual(made['nested']['deeper'][0], expected)
        self.assertEqual(given['image'], {'ref': 'image#2'})
        # Text is left to resolve_text, and resolve_text leaves a ref.
        self.assertEqual(resolve_text({'image': {'ref': 'image#2'}}, self.lookup), {'image': {'ref': 'image#2'}})
        # An object that is not the value form is left as it is.
        for value in ({'ref': 'image'}, {'ref': 'image#2', 'also': 1}, {'ref': 3}, {'reference': 'image#2'}):
            with self.subTest(value=value):
                self.assertEqual(resolve_refs(value, self.lookup), value)

    def test_what_cannot_be_put_in_is_an_error_that_names_the_handle(self):
        def gone():
            raise KeyError('gone')
        unreadable = handles.Artifact('text#7', str(uuid.uuid4()), 'text/plain', 3, gone)
        lookup = lookup_of(self.text, self.json_text, self.image, self.decision, unreadable)
        for value, words in (
                ('{{text#5}}', 'There is no artifact text#5 in this session.'),
                ({'ref': 'image#9'}, 'There is no artifact image#9 in this session.'),
                ('{{decision#3.answers.age}}', 'The path .answers.age leads nowhere in decision#3: there is no .age '
                                               'in decision#3.answers.'),
                ('{{decision#3.answers.age_fit.answer.more}}', 'there is no .more in decision#3.answers.age_fit.answer'),
                ('{{passages#4.hits[0]}}', 'There is no artifact passages#4'),
                ('{{text#2.pages[5]}}', 'there is no [5] in text#2.pages'),
                ('{{text#1.title}}', 'text#1 holds plain text, not structured data, so the path .title cannot'),
                ('Look: {{image#2}}', 'image#2 is image/png, not text, so it cannot be put into text. Pass it as '
                                      '{"ref": "image#2"}'),
                ('{{image#2.width}}', 'image#2 is image/png, not structured data'),
                ('{{text#7}}', 'The artifact text#7 cannot be read.')):
            with self.subTest(value=value):
                with self.assertRaises(HandleError) as raised:
                    resolve_refs(resolve_text(value, lookup), lookup)
                self.assertIn(words, str(raised.exception))


class HandleCase(run_tests.ToolCase):
    """`tool` runs with the kit's tools and the two that store and take artifacts."""

    def open(self):
        self.kit.update((tool.name, tool) for tool in self.__dict__.setdefault('extra', handle_tools()))
        return super().open()

    def in_session(self, name, arguments, context_id, state=rec.COMPLETED):
        """A `tool` run in the session `context_id` (made by the run when new), reached `state`."""
        task = self.engine.send(tool_run.send_params(name, arguments, context_id=context_id))
        return self.reach(task['id'], state)

    def store(self, context_id, kind='text', **given):
        """Store through `kit_store` in the session; the finished task."""
        return self.in_session('kit_store', {'kind': kind, **given}, context_id)

    def handle_of(self, task):
        return self.last(task['id'])['result']['artifact']

    def result_metadata(self, task_id):
        event, = [event for _s, event in self.stored(task_id) if event['type'] == ev.TOOL_CALL_RESULT]
        return ours(event)

    def bytes_of(self, task):
        """The stored artifact the task points at, read through the engine's `artifacts/read`."""
        url = [part for part in task['artifacts'][0]['parts'] if 'url' in part][0]['url']
        return read_whole(self.engine, url[len('tureen:artifact/'):])

    def invalid(self, task, words):
        """The call ended `invalid` with the code `arguments` and words holding `words`; the run failed so."""
        message, code, _figures = self.failed(task['id'])
        self.assertEqual(code, tool_run.INVALID)
        self.assertIn(words, message)
        metadata = self.result_metadata(task['id'])
        self.assertEqual((metadata['ending'], metadata['code']), ('invalid', 'arguments'))


class StoreTests(HandleCase):
    def test_a_stored_text_s_handle_is_the_result_s_artifact_and_names_the_task_s_one_artifact(self):
        session = str(uuid.uuid4())
        task = self.store(session, text='a quick fox')
        result = self.last(task['id'])['result']
        stored = self.db.artifacts.find(session, 'text#1')
        url = artifact_url(stored['id'])
        self.assertEqual((result['artifact'], result['artifactUrl'], result['text']), ('text#1', url, 'stored text#1'))
        metadata = self.result_metadata(task['id'])
        self.assertEqual((metadata['artifact'], metadata['artifactUrl']), ('text#1', url))
        # The task's one artifact is named by the handle and points at the stored artifact: one, kept once.
        made, = task['artifacts']
        self.assertEqual(made['name'], 'text#1')
        data, link = made['parts']
        self.assertEqual(data['data']['artifact'], 'text#1')
        self.assertEqual((link['url'], link['mediaType']), (url, 'text/plain'))
        self.assertEqual(self.bytes_of(task), (b'a quick fox', 'text/plain'))
        self.assertEqual((stored['run_id'], stored['session_id']), (task['id'], session))
        # The call reads back as one tool call whose result's metadata names it.
        item, = self.tool_calls(task['id'])
        self.assertEqual(item['fields']['metadata'][TUREEN]['artifact'], 'text#1')

    def test_an_image_and_structured_data_are_stored_and_read_back_whole(self):
        session = str(uuid.uuid4())
        image = self.store(session, 'image', data=base64.b64encode(PNG).decode(), media_type='image/png')
        self.assertEqual(self.handle_of(image), 'image#1')
        self.assertEqual(self.bytes_of(image), (PNG, 'image/png'))
        value = {'answers': ANSWERS}
        decision = self.store(session, 'decision', structured=value)
        self.assertEqual(self.handle_of(decision), 'decision#1')
        data, media_type = self.bytes_of(decision)
        self.assertEqual((json.loads(data), media_type), (value, 'application/json'))

    def test_a_stored_value_too_big_for_the_log_is_whole_in_the_store(self):
        session = str(uuid.uuid4())
        value = {'hits': [{'title': f'Page {n}', 'text': 'x' * 1000} for n in range(40)]}
        task = self.store(session, 'passages', structured=value)
        self.assertNotIn('structured', self.result_metadata(task['id']))  # the log keeps no more than its bound
        data, media_type = self.bytes_of(task)
        self.assertEqual((json.loads(data), media_type), (value, 'application/json'))
        self.assertGreater(len(data), 16 * 1024)

    def test_what_a_tool_stores_wrongly_fails_its_call_as_an_error(self):
        session = str(uuid.uuid4())
        for given, words in (({'kind': 'image', 'text': 'no'}, 'An image is stored with an image media type'),
                             ({'kind': 'text'}, 'one of text, data or structured'),
                             ({'kind': 'text', 'text': 'a', 'structured': {}}, 'one of text, data or structured'),
                             ({'kind': 'text', 'data': 'AA=='}, 'data is bytes, stored with its media type')):
            with self.subTest(given=given):
                task = self.in_session('kit_store', given, session, rec.FAILED)
                message, code, _figures = self.failed(task['id'])
                self.assertEqual(code, tool_run.ERROR)
                self.assertIn(words, message)
        self.assertIsNone(self.db.artifacts.find(session, 'text#1'))

    def test_a_result_naming_an_artifact_the_session_has_not_is_an_error(self):
        class Claims(type(self.kit['kit_read'])):
            name, title, kind = 'kit_claims', 'Claims', 'text'
            description = 'Claim an artifact.'

            def run(self, args, ctx, cancel):
                return ToolResult(artifact='text#40', summary='claimed')
        self.runtime.context.tools.register('claims', [Claims()])
        task = self.in_session('kit_claims', {'key': 'a'}, str(uuid.uuid4()), rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('The tool kit_claims returned a result whose artifact text#40 is '
                                                       'no artifact of this session.', tool_run.ERROR))

    def test_handles_are_numbered_by_kind_within_their_session_and_kept_across_a_restart(self):
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        made = [self.handle_of(self.store(first, 'text', text='one')),
                self.handle_of(self.store(first, 'text', text='two')),
                self.handle_of(self.store(first, 'decision', structured={'answers': {}})),
                self.handle_of(self.store(second, 'text', text='other')),
                self.handle_of(self.store(first, 'image', data=base64.b64encode(PNG).decode(),
                                          media_type='image/png'))]
        self.assertEqual(made, ['text#1', 'text#2', 'decision#1', 'text#1', 'image#1'])
        kept = {handle: self.db.artifacts.find(first, handle)['id'] for handle in ('text#1', 'text#2', 'decision#1')}
        self.restart()
        self.assertEqual({handle: self.db.artifacts.find(first, handle)['id'] for handle in kept}, kept)
        self.assertEqual(self.handle_of(self.store(first, 'text', text='three')), 'text#3')
        task = self.in_session('kit_take', {'prompt': '{{text#1}}+{{text#2}}'}, first)
        self.assertEqual(self.kit['kit_take'].calls[-1]['prompt'], 'one+two')
        self.assertEqual(task['status']['state'], rec.COMPLETED)


class ReplaceTests(HandleCase):
    def setUp(self):
        super().setUp()
        self.session = str(uuid.uuid4())
        self.store(self.session, text='a quick fox')
        self.store(self.session, 'image', data=base64.b64encode(PNG).decode(), media_type='image/png')
        self.store(self.session, 'decision', structured={'answers': ANSWERS})
        self.take = self.kit['kit_take']

    def test_a_handle_in_text_from_an_earlier_run_of_the_session_is_replaced_and_the_log_keeps_it_as_written(self):
        written = {'prompt': 'Draw {{text#1}}', 'options': {'notes': ['{{ text#1 }} twice: {{text#1}}', 7]}}
        task = self.in_session('kit_take', written, self.session)
        self.assertEqual(self.take.calls, [{'prompt': 'Draw a quick fox',
                                            'options': {'notes': ['a quick fox twice: a quick fox', 7]}}])
        item, = self.tool_calls(task['id'])
        self.assertEqual(json.loads(item['fields']['arguments']), written)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['arguments'], written)

    def test_a_result_keeps_what_was_put_in_without_asking_and_the_tool_s_words_say_nothing_of_it(self):
        url = artifact_url(self.db.artifacts.find(self.session, 'text#1')['id'])
        task = self.in_session('kit_take', {'prompt': '{{text#1}}', 'options': {'a': '{{ text#1 }} {{decision#1.answers.tone}}'}},
                               self.session)
        metadata = self.result_metadata(task['id'])
        self.assertEqual(metadata['putIn'][0], {'handle': 'text#1', 'characters': 11, 'count': 2, 'artifactUrl': url})
        self.assertEqual({key: metadata['putIn'][1][key] for key in ('handle', 'path', 'count')},
                         {'handle': 'decision#1', 'path': '.answers.tone', 'count': 1})
        self.assertNotIn('putInMore', metadata)
        self.assertNotIn('a quick fox', json.dumps(metadata))
        event, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual(event['content'], 'taken')  # Tureen's own tool: the model is told nothing more
        item, = self.tool_calls(task['id'])
        self.assertEqual(ours(item['fields'])['putIn'], metadata['putIn'])  # as a reader gives it
        for arguments in ({'prompt': 'none'}, {'prompt': '{{=text#1}}'}, {'image': {'ref': 'image#1'}}):
            with self.subTest(arguments=arguments):
                task = self.in_session('kit_take', arguments, self.session)
                self.assertNotIn('putIn', self.result_metadata(task['id']))

    def test_a_call_with_many_handles_keeps_the_first_and_counts_the_rest_and_a_long_path_is_cut(self):
        long = 'p' * 150
        self.store(self.session, 'decision', structured={'answers': {**{f'q{n}': n for n in range(24)}, long: 1}})
        written = [f'{{{{decision#2.answers.{name}}}}}' for name in (long, *(f'q{n}' for n in range(24)))]
        task = self.in_session('kit_take', {'options': {'all': written}}, self.session)
        metadata = self.result_metadata(task['id'])
        self.assertEqual((len(metadata['putIn']), metadata['putInMore']), (executor.PUT_IN_MOST, 5))
        self.assertEqual(metadata['putIn'][0]['path'], ('.answers.' + long)[:executor.PUT_IN_PATH - 1] + '\u2026')
        self.assertEqual([entry['path'] for entry in metadata['putIn'][1:]], [f'.answers.q{n}' for n in range(19)])

    def test_a_call_that_does_not_pass_its_check_had_nothing_put_in(self):
        for arguments in ({'prompt': '{{text#1}} {{text#9}}'}, {'prompt': '{{text#1}}' * 4}):
            with self.subTest(arguments=arguments):
                task = self.in_session('kit_take', arguments, self.session, rec.FAILED)
                metadata = self.result_metadata(task['id'])
                self.assertEqual(metadata['ending'], 'invalid')
                self.assertNotIn('putIn', metadata)

    def test_a_ref_is_replaced_by_the_artifact_and_the_tool_reads_its_bytes(self):
        stored = self.db.artifacts.find(self.session, 'image#1')
        expected = {'ref': 'image#1', 'artifactId': stored['id'], 'url': artifact_url(stored['id']),
                    'mediaType': 'image/png', 'size': len(PNG)}
        self.in_session('kit_take', {'image': {'ref': 'image#1'}, 'images': [{'ref': 'image#1'}],
                                     'options': {'deep': [{'ref': 'image#1'}]}}, self.session)
        given, = self.take.calls
        self.assertEqual((given['image'], given['images'], given['options']), (expected, [expected],
                                                                              {'deep': [expected]}))
        self.assertEqual(self.take.read, [('image#1', PNG, 'image/png'), ('image#1', PNG, 'image/png')])

    def test_a_lone_ref_is_wrapped_into_a_list_before_it_is_replaced(self):
        self.in_session('kit_take', {'images': {'ref': 'image#1'}}, self.session)
        self.assertEqual([value['ref'] for value in self.take.calls[0]['images']], ['image#1'])

    def test_a_path_reaches_into_a_decision(self):
        self.in_session('kit_take', {'prompt': '{{decision#1.answers.age_fit.answer}}'}, self.session)
        self.in_session('kit_take', {'options': {'all': '{{decision#1}}'}}, self.session)
        self.assertEqual(self.take.calls[0]['prompt'], 'yes')
        self.assertEqual(json.loads(self.take.calls[1]['options']['all']), ANSWERS)

    def test_braces_that_hold_no_handle_reach_the_tool_as_written(self):
        self.in_session('kit_take', {'prompt': 'Hi {{ name }} {{x#y}}'}, self.session)
        self.assertEqual(self.take.calls, [{'prompt': 'Hi {{ name }} {{x#y}}'}])

    def test_a_kept_form_reaches_the_tool_as_the_braces_and_the_log_keeps_it_as_written(self):
        written = {'prompt': '{{=text#9.title}}: {{text#1}}'}
        task = self.in_session('kit_take', written, self.session)
        self.assertEqual(self.take.calls, [{'prompt': '{{text#9.title}}: a quick fox'}])
        item, = self.tool_calls(task['id'])
        self.assertEqual(json.loads(item['fields']['arguments']), written)

    def test_a_tool_that_takes_its_arguments_as_written_gets_both_forms_as_they_are(self):
        class AsWritten(type(self.take)):
            name, title, as_written = 'kit_own_words', 'Own words', True
        tool = AsWritten()
        self.runtime.context.tools.register('own words', [tool])
        written = {'prompt': '{{text#1}} {{=text#1}} {{==text#1}}'}
        self.in_session('kit_own_words', written, self.session)
        self.assertEqual(tool.calls, [written])

    def test_the_tools_a_saved_step_was_sent_as_written_are_those_marked_so(self):
        # A run that worked in a folder is not saved as steps: the file tools are none of them.
        registry = self.runtime.context.tools
        marked = {name for name in registry.listed(presets.sources())
                  if registry.get(name).as_written and name not in presets.FILE_TOOLS}
        self.assertEqual(marked, set(AS_WRITTEN))

    def test_an_unknown_handle_a_bad_path_and_an_image_in_text_end_the_call_invalid(self):
        for arguments, words in (
                ({'prompt': '{{text#4}}'}, 'There is no artifact text#4 in this session.'),
                ({'image': {'ref': 'image#3'}}, 'There is no artifact image#3 in this session.'),
                ({'prompt': '{{decision#1.answers.mood}}'}, 'The path .answers.mood leads nowhere in decision#1'),
                ({'prompt': 'See {{image#1}}'}, 'image#1 is image/png, not text, so it cannot be put into text.')):
            with self.subTest(arguments=arguments):
                self.invalid(self.in_session('kit_take', arguments, self.session, rec.FAILED), words)
        self.assertEqual(self.take.calls, [])

    def test_the_schema_is_checked_against_the_text_put_in(self):
        self.store(self.session, text='far too long a text to fit the forty characters a prompt may have')
        task = self.in_session('kit_take', {'prompt': '{{text#2}}'}, self.session, rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual((code, self.result_metadata(task['id'])['code']), (tool_run.INVALID, 'arguments'))
        self.assertEqual(self.take.calls, [])

    def test_a_handle_of_another_session_is_never_found(self):
        other = str(uuid.uuid4())
        for arguments, words in (({'prompt': '{{text#1}}'}, 'There is no artifact text#1 in this session.'),
                                 ({'image': {'ref': 'image#1'}}, 'There is no artifact image#1 in this session.')):
            with self.subTest(arguments=arguments):
                self.invalid(self.in_session('kit_take', arguments, other, rec.FAILED), words)
        # Nor when the other session has an artifact of its own under the same handle: its own is used.
        self.store(other, text='another fox')
        self.in_session('kit_take', {'prompt': '{{text#1}}'}, other)
        self.assertEqual(self.take.calls, [{'prompt': 'another fox'}])


class AttachmentTests(HandleCase):
    """`attachment#k`: the k-th artifact the message that started a `tool` run names (`executor.attachments_named`)."""

    def setUp(self):
        super().setUp()
        self.take = self.kit['kit_take']

    def with_parts(self, parts, arguments, state=rec.COMPLETED, record=None):
        """A run of `record` (a `kit_take` call) from a message of `parts`, reached `state`."""
        record = record or tool_run.request_record('kit_take', arguments)
        task = self.engine.send(rec.send_params(test_engine.user(parts=parts), record))
        return self.reach(task['id'], state)

    def test_the_messages_artifacts_are_named_in_order_as_a_value_and_in_text(self):
        uploaded = self.engine.write_artifact({'mediaType': 'image/png', 'data': base64.b64encode(PNG).decode()})
        parts = [rec.text_part('kit_take'), rec.raw_part(b'a quiet note', 'text/plain', 'note.txt'),
                 rec.url_part('https://example.org/elsewhere.png', 'image/png'),
                 rec.url_part(uploaded['url'], 'image/png')]
        written = {'prompt': 'Read: {{attachment#1}}', 'image': {'ref': 'attachment#2'},
                   'images': [{'ref': 'attachment#2'}, {'ref': 'attachment#1'}]}
        task = self.with_parts(parts, written)
        given, = self.take.calls
        self.assertEqual(given['prompt'], 'Read: a quiet note')
        self.assertEqual((given['image']['ref'], given['image']['artifactId'], given['image']['mediaType'],
                          given['image']['size']), ('attachment#2', uploaded['artifactId'], 'image/png', len(PNG)))
        self.assertEqual(self.take.read, [('attachment#2', PNG, 'image/png'), ('attachment#2', PNG, 'image/png'),
                                          ('attachment#1', b'a quiet note', 'text/plain')])
        # The log and the request keep the arguments as written; an attachment is no stored handle.
        item, = self.tool_calls(task['id'])
        self.assertEqual(json.loads(item['fields']['arguments']), written)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['arguments'], written)
        self.assertIsNone(self.db.artifacts.find(task['contextId'], 'attachment#1'))

    def test_a_number_out_of_range_and_a_part_that_is_no_artifact_are_unknown_handles(self):
        parts = [rec.text_part('kit_take'), rec.url_part('https://example.org/a.png', 'image/png'),
                 rec.raw_part(PNG, 'image/png')]
        for arguments, words in (({'image': {'ref': 'attachment#0'}}, 'There is no artifact attachment#0 in this '
                                                                       'session.'),
                                 ({'image': {'ref': 'attachment#2'}}, 'There is no artifact attachment#2 in this '
                                                                       'session.'),
                                 ({'prompt': '{{attachment#3}}'}, 'There is no artifact attachment#3 in this '
                                                                  'session.')):
            with self.subTest(arguments=arguments):
                self.invalid(self.with_parts(parts, arguments, rec.FAILED), words)
        # With no artifact in the message, the first is unknown too: a URL elsewhere is no attachment.
        self.invalid(self.with_parts(parts[:2], {'image': {'ref': 'attachment#1'}}, rec.FAILED),
                     'There is no artifact attachment#1 in this session.')
        self.assertEqual(self.take.calls, [])

    def test_in_a_run_of_another_kind_a_models_call_finds_no_attachment(self):
        context_id = str(uuid.uuid4())
        settled: list = []

        def action(context):
            tools = self.runtime.context.tools.tool_set(['kit_take'])
            made = self.runtime.context.executor.run_calls(
                context, tools, [executor_tests.call('kit_take', {'image': {'ref': 'attachment#1'}})])
            settled.extend(made.settled)
            return made.ask
        # The scripted kind in place of the application's agent, for a call it makes itself.
        getattr(self.engine, 'inner', self.engine).register(self.kinds['agent'])
        self.kinds['agent'].script(context_id, [[action]])
        task = self.engine.send(rec.send_params(
            test_engine.user(context_id=context_id, parts=[rec.text_part('Look'), rec.raw_part(PNG, 'image/png')]),
            {'kind': 'agent'}))
        self.reach(task['id'], rec.COMPLETED)
        one, = settled
        self.assertEqual(one.ending, ev.ENDED_INVALID)
        self.assertIn('There is no artifact attachment#1 in this session.', one.content)
        self.assertEqual(self.take.calls, [])

    def test_attachment_is_no_kind_a_tool_can_store(self):
        from src.tools.executor import ATTACHMENT
        from src.tools.types import ARTIFACT_KINDS
        self.assertNotIn(ATTACHMENT, ARTIFACT_KINDS)

    def test_a_result_names_every_artifact_its_tool_stored_in_order(self):
        class Twice(type(self.kit['kit_read'])):
            name, title, kind = 'kit_twice', 'Twice', 'image'
            description = 'Store two images.'

            def run(self, args, ctx, cancel):
                first = ctx.store_artifact('image', data=PNG, media_type='image/png')
                ctx.store_artifact('image', data=PNG + b'2', media_type='image/png')
                return ToolResult(artifact=first, summary='stored two')
        self.runtime.context.tools.register('twice', [Twice()])
        session = str(uuid.uuid4())
        task = self.in_session('kit_twice', {'key': 'a'}, session)
        result = self.last(task['id'])['result']
        urls = [artifact_url(self.db.artifacts.find(session, handle)['id']) for handle in ('image#1', 'image#2')]
        self.assertEqual((result['artifactUrl'], result['artifactUrls']), (urls[0], urls))
        self.assertEqual(self.result_metadata(task['id'])['artifactUrls'], urls)
        # A tool that stores nothing names none.
        self.assertNotIn('artifactUrls', self.last(self.in_session('kit_take', {'prompt': 'x'}, session)['id'])['result'])


class AskTests(HandleCase):
    def test_an_approval_for_a_call_with_a_handle_is_answered_after_a_restart(self):
        session = str(uuid.uuid4())
        self.store(session, text='https://example.org/page')
        written = {'url': '{{text#1}}'}
        task = self.engine.send(tool_run.send_params('kit_site', written, context_id=session))
        self.reach(task['id'], rec.AUTH_REQUIRED)
        item, = self.asked(task['id'])
        self.assertEqual(ours(item)['site'], 'example.org')  # the risk was worked out from the text put in
        self.restart()
        self.respond(task['id'], 'allow_site')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_site'].calls, [{'url': 'https://example.org/page'}])
        call, = self.tool_calls(task['id'])
        self.assertEqual(json.loads(call['fields']['arguments']), written)
        rule, = self.db.rules.rules()
        self.assertEqual((rule['kind'], rule['site']), ('site', 'example.org'))

    def test_the_question_says_what_is_put_in_and_the_result_does_whatever_the_answer(self):
        session = str(uuid.uuid4())
        self.store(session, text='https://example.org/page')
        expected = [{'handle': 'text#1', 'characters': 24, 'count': 1,
                     'artifactUrl': artifact_url(self.db.artifacts.find(session, 'text#1')['id'])}]
        for given, state, restarted in (('reject_once', rec.FAILED, False), (None, rec.FAILED, False),
                                        ('allow_site', rec.COMPLETED, True)):
            with self.subTest(given=given):
                task = self.engine.send(tool_run.send_params('kit_site', {'url': '{{text#1}}'}, context_id=session))
                self.reach(task['id'], rec.AUTH_REQUIRED)
                item, = self.asked(task['id'])
                self.assertEqual(ours(item)['putIn'], expected)
                if restarted:
                    self.restart()
                self.respond(task['id'], given)
                self.reach(task['id'], *rec.TERMINAL)
                self.assertEqual(self.state(task['id']), state)
                self.assertEqual(self.result_metadata(task['id'])['putIn'], expected)
        # Allowed for good, the next call is not asked about, and says it all the same.
        task = self.in_session('kit_site', {'url': '{{text#1}}'}, session)
        self.assertEqual(self.result_metadata(task['id'])['putIn'], expected)
        self.assertEqual(len(self.kit['kit_site'].calls), 2)

    def test_a_kept_form_loses_one_equals_sign_however_often_its_call_is_checked(self):
        session = str(uuid.uuid4())
        sent = {'url': 'https://example.org/{{text#1}}/{{=text#2}}'}
        for restarted in (False, True):
            with self.subTest(restarted=restarted):
                self.kit['kit_site'].calls.clear()
                task = self.engine.send(tool_run.send_params(
                    'kit_site', {'url': 'https://example.org/{{=text#1}}/{{==text#2}}'}, context_id=session))
                self.reach(task['id'], rec.AUTH_REQUIRED)
                if restarted:
                    self.restart()
                self.respond(task['id'], 'allow_once')
                self.reach(task['id'], rec.COMPLETED)
                self.assertEqual(self.kit['kit_site'].calls, [sent])


class ParallelTests(executor_tests.ExecutorCase):
    """One reply's calls through a scripted kind: two store at the same moment, a third beside them."""

    def open(self):
        self.kit.update((tool.name, tool) for tool in self.__dict__.setdefault('extra', handle_tools()))
        return super().open()

    def test_handles_are_unique_when_a_reply_s_tools_store_at_once(self):
        session = str(uuid.uuid4())
        calls = [executor_tests.call('kit_store', {'kind': 'text', 'text': f'n{index}', 'together': index < 2})
                 for index in range(3)]
        task_id = self.run_script([[self.calling(calls)]], context_id=session)
        settled, = self.settled
        handles_made = [one.metadata['artifact'] for one in settled]
        self.assertEqual(sorted(handles_made), ['text#1', 'text#2', 'text#3'])
        for one, index in zip(settled, range(3)):
            row = self.db.artifacts.find(session, one.metadata['artifact'])
            self.assertEqual((row['run_id'], self.db.artifacts.read(row['id'])), (task_id, f'n{index}'.encode()))
        self.assertEqual(self.kit['kit_store'].together.n_waiting, 0)
        self.assertFalse(self.kit['kit_store'].together.broken)
        # A later run of the session reads them by handle.
        texts = {one.metadata['artifact']: f'n{index}' for index, one in enumerate(settled)}
        self.run_script([[self.calling([executor_tests.call('kit_take', {'prompt': '{{text#1}}{{text#2}}{{text#3}}'})])]],
                        context_id=session)
        self.assertEqual(self.kit['kit_take'].calls[0]['prompt'], texts['text#1'] + texts['text#2'] + texts['text#3'])


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
