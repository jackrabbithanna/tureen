"""`tureen decide`, `tureen image` and `tureen tools call -o`, and the files a command reads and writes (`cli.files`),
in words and in JSON, against `daemon_child.py --app --models`: hosts whose decisions and images are the fixtures'
(no host is reached), what a decision host was sent kept in the data folder. Every file a test writes or reads is in
a folder of its own, made for it; the current folder is changed to one only where the command's default is tested."""
import base64
import hashlib
import io
import json
import os
import signal
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.cli import decide, files, statuses
from src.cli.output import MARK, Output
from src.engine import events as ev
from test_cli import Terminal
from test_cli_commands import Case, LOCAL, events_of, setUpModule, tearDownModule  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(json.loads((ROOT / 'tests' / 'fixtures' / 'images_openrouter.json').read_text())
                       ['answer']['data'][0]['b64_json'])
QUESTIONS = ('--question', 'billing=noul', '--question', 'tone=choice:angry,calm,excited',
             '--question', 'urgency=score:low,middle,high')
ANSWERED = 'billing: 0.99\ntone: calm\nurgency: 1.54\n'


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FileCase(Case):
    EXTRA = ('--models',)

    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(dir=self.base)  # the test's own files, in and out
        self.host = self.add_host('Local', LOCAL)

    def kept(self, name):
        """What the fixture's host was sent, kept in the data folder; None when it was sent nothing."""
        path = Path(self.data, name)
        return json.loads(path.read_text()) if path.exists() else None

    def tasks(self):
        return self.client().list_tasks({})['tasks']

    def file(self, name, data: bytes) -> str:
        path = os.path.join(self.folder, name)
        Path(path).write_bytes(data)
        return path

    def result_metadata(self, out):
        found = events_of(out)
        result, = [event for event in found if event['type'] == ev.TOOL_CALL_RESULT]
        return found, (result.get('metadata') or {}).get(ev.TUREEN) or {}


class DecideTests(FileCase):
    def test_the_answers_are_printed_one_a_line_and_json_is_the_runs_events(self):
        status, out, err = self.tureen('decide', '--state', 'Charged twice.', *QUESTIONS, '--host', 'Local',
                                       '--model', 'seeing')
        self.assertEqual((status, out, err), (statuses.OK, ANSWERED, ''))
        call = self.kept('decide-call.json')
        self.assertEqual((call['model'], call['state'], call['images']), ('seeing', 'Charged twice.', []))
        self.assertEqual(call['questions']['billing'], {'type': 'noul'})
        status, out, err = self.tureen('decide', '--state', 'Charged twice.', *QUESTIONS, '--host', 'Local',
                                       '--model', 'seeing', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertRegex(err, r'^tureen: run [0-9a-f-]+\n$')
        found, metadata = self.result_metadata(out)
        self.assertEqual(found[-1]['type'], ev.RUN_FINISHED)
        self.assertEqual(found[-1]['result']['structured']['answers']['tone']['answer'], 'calm')
        self.assertEqual(metadata['allowedBy'], 'typed')

    def test_a_paid_host_is_not_asked_about(self):
        self.add_host('Paid', 'http://127.0.0.2:11434', paid=True)
        status, out, err = self.tureen('decide', '--state', 'x', *QUESTIONS, '--host', 'Paid', '--model', 'seeing',
                                       '--json')
        self.assertEqual(status, statuses.OK)
        _found, metadata = self.result_metadata(out)
        self.assertEqual((metadata['risk'], metadata['allowedBy']), ('paid', 'typed'))

    def test_with_no_model_option_the_tools_role_is_used_and_an_unbound_one_is_its_error(self):
        status, out, err = self.tureen('decide', '--state', 'x', '--question', 'q=noul')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('The role judge is not bound to a model this run may use.', err)
        self.assertIsNone(self.kept('decide-call.json'))
        task, = self.tasks()
        arguments = self.client().get_run({'taskId': task['id']})['request']['arguments']
        self.assertEqual((arguments.get('model'), arguments.get('role')), (None, None))

    def test_images_small_and_large_are_sent_as_bytes_in_order(self):
        small = PNG
        large = PNG + bytes(files.RAW_BYTES + 1000)
        paths = [self.file('small.png', small), self.file('large.png', large)]
        status, out, err = self.tureen('decide', '--state', 'x', '--question', 'q=noul', '--host', 'Local',
                                       '--model', 'seeing', '--image', paths[0], '--image', paths[1])
        self.assertEqual((status, err), (statuses.OK, ''), err)
        self.assertEqual(self.kept('decide-call.json')['images'], [sha(small), sha(large)])
        task, = self.tasks()
        request = self.client().get_run({'taskId': task['id']})['request']
        self.assertEqual(request['arguments']['images'], [{'ref': 'attachment#1'}, {'ref': 'attachment#2'}])

    def test_a_file_too_large_missing_or_no_file_is_refused_before_anything_is_sent(self):
        large = os.path.join(self.folder, 'large.png')
        with open(large, 'wb') as made:
            made.truncate(files.MOST_BYTES + 1)  # sparse: nothing is written
        unreadable = self.file('closed.png', PNG)
        os.chmod(unreadable, 0)
        cases = [(large, 'is larger than 64 MiB, the most a file sent to Tureen may hold.'),
                 (os.path.join(self.folder, 'missing.png'), 'could not be read: No such file or directory'),
                 (self.folder, 'is not a file.')]
        if os.geteuid() != 0:
            cases.append((unreadable, 'could not be read: Permission denied'))
        for path, words in cases:
            with self.subTest(path=path):
                status, out, err = self.tureen('decide', '--state', 'x', '--question', 'q=noul', '--host', 'Local',
                                               '--model', 'seeing', '--image', path)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn(words, err)
                self.assertNotIn('Traceback', err)
        self.assertEqual(self.tasks(), [])
        self.assertIsNone(self.kept('decide-call.json'))

    def test_malformed_questions_are_bad_arguments_with_nothing_sent(self):
        for given, words in (('bad', 'A question is NAME=TYPE'), ('=noul', 'A question is NAME=TYPE'),
                             ('q=maybe', 'type is noul, choice, score or box, not “maybe”'),
                             ('q=noul:a,b', 'A question of type noul takes no choices'),
                             ('q=box:a', 'A question of type box takes no choices'),
                             ('q=choice', 'A question of type choice takes its choices after a colon'),
                             ('q=choice:a,,b', 'A question of type choice takes its choices after a colon'),
                             ('q=score:' + ','.join('l' * n for n in range(1, 12)), 'A score takes at most 10')):
            with self.subTest(given=given):
                status, out, err = self.tureen('decide', '--state', 'x', '--question', given)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn(words, err)
        status, out, err = self.tureen('decide', '--state', 'x', '--question', 'q=noul', '--question', 'q=box')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn('The question q is given twice.', err)
        self.assertEqual(self.tasks(), [])

    def test_criteria_are_sent_as_the_questions_instructions_of_any_type(self):
        status, out, err = self.tureen('decide', '--state', 'Charged twice.', '--question', 'billing=noul',
                                       '--question', 'tone=choice:angry,calm,excited',
                                       '--criteria', ' billing = Was the customer charged twice? a=b: c ',
                                       '--criteria', 'tone=How does the customer sound?',
                                       '--host', 'Local', '--model', 'seeing')
        self.assertEqual((status, err), (statuses.OK, ''), err)
        self.assertEqual(self.kept('decide-call.json')['questions'], {
            'billing': {'type': 'noul', 'instructions': 'Was the customer charged twice? a=b: c'},
            'tone': {'type': 'choice', 'instructions': 'How does the customer sound?',
                     'criteria': {'angry': None, 'calm': None, 'excited': None}}})
        task, = self.tasks()
        questions = self.client().get_run({'taskId': task['id']})['request']['arguments']['questions']
        self.assertEqual(questions['billing'], {'type': 'noul', 'criteria': 'Was the customer charged twice? a=b: c'})
        self.assertEqual(questions['tone']['criteria'], 'How does the customer sound?')
        status, out, err = self.tureen('decide', '--state', 'x', '--question', 'billing=noul',
                                       '--criteria', 'billing=Charged twice?', '--host', 'Local', '--model', 'seeing',
                                       '--json')
        self.assertEqual(status, statuses.OK)
        found, _metadata = self.result_metadata(out)
        self.assertEqual(found[-1]['type'], ev.RUN_FINISHED)
        self.assertEqual(self.kept('decide-call.json')['questions'],
                         {'billing': {'type': 'noul', 'instructions': 'Charged twice?'}})

    def test_malformed_criteria_are_bad_arguments_with_nothing_sent(self):
        malformed = 'Criteria are NAME=TEXT, the name of a question and what is asked of it, not “{0}”.'
        for given, words in (('billing', malformed.format('billing')), ('=Charged?', malformed.format('=Charged?')),
                             ('billing=', malformed.format('billing=')), ('billing=  ', malformed.format('billing=  ')),
                             ('tone=Calm?', 'No --question gives the question tone that --criteria names.')):
            with self.subTest(given=given):
                status, out, err = self.tureen('decide', '--state', 'x', '--question', 'billing=noul',
                                               '--criteria', given, '--host', 'Local', '--model', 'seeing')
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn(words, err)
        status, out, err = self.tureen('decide', '--state', 'x', '--question', 'billing=noul',
                                       '--criteria', 'billing=One?', '--criteria', ' billing =Two?',
                                       '--host', 'Local', '--model', 'seeing')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('The criteria of the question billing are given twice.', err)
        self.assertEqual(self.tasks(), [])
        self.assertIsNone(self.kept('decide-call.json'))

    def test_hostile_answer_text_forges_no_line_and_works_no_terminal(self):
        Path(self.data, 'decided.json').write_text(json.dumps({'model': 'd3', 'answers': {
            'billing': {'type': 'refusal', 'reason': 'no\x1b[2J\nforged: 1‮'}}}))
        for out in (None, Terminal()):
            with self.subTest(terminal=out is not None):
                status, said, err = self.tureen('decide', '--state', 'x', '--question', 'billing=noul',
                                                '--question', 'tone=choice:calm', '--host', 'Local', '--model',
                                                'seeing', out=out)
                self.assertEqual((status, err), (statuses.OK, ''))
                lines = said.splitlines()
                self.assertEqual(len(lines), 2, said)
                self.assertTrue(lines[0].startswith('billing: refused: '), said)
                self.assertEqual(lines[1], 'tone: not answered')
                self.assertNotIn('\x1b', said)
                if out is not None:
                    self.assertNotIn('‮', said)
                    self.assertIn(MARK, said)


class ImageTests(FileCase):
    def image(self, *argv, out=None):
        return self.tureen('image', *argv, '--host', 'Local', '--model', 'painter', out=out)

    def test_an_image_is_written_into_a_folder_and_a_second_does_not_overwrite_the_first(self):
        status, out, err = self.image('Two owls.', '-o', self.folder)
        self.assertEqual((status, err), (statuses.OK, ''))
        first, second = out.splitlines()
        self.assertEqual(os.path.dirname(first), self.folder)
        self.assertRegex(os.path.basename(first), r'^tureen-image-\d{8}-\d{6}\.png$')
        self.assertEqual(second, first[:-len('.png')] + '-2.png')
        for path in (first, second):
            self.assertEqual(Path(path).read_bytes(), PNG)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o666 & ~self.umask())
        self.assertEqual(self.kept('image-call.json'), {'model': 'painter', 'prompt': 'Two owls.'})

    def umask(self):
        mask = os.umask(0)
        os.umask(mask)
        return mask

    def test_a_file_named_by_o_is_never_replaced_nor_a_link_followed(self):
        named = os.path.join(self.folder, 'owl.png')
        status, out, err = self.image('An owl.', '-o', named)
        self.assertEqual((status, out, err), (statuses.OK, named + '\n', ''))
        status, out, err = self.image('An owl.', '-o', named)
        self.assertEqual((status, out), (statuses.OK, os.path.join(self.folder, 'owl-2.png') + '\n'))
        victim = self.file('victim.txt', b'keep')
        os.symlink(victim, os.path.join(self.folder, 'linked.png'))
        status, out, err = self.image('An owl.', '-o', os.path.join(self.folder, 'linked.png'))
        self.assertEqual((status, out), (statuses.OK, os.path.join(self.folder, 'linked-2.png') + '\n'))
        self.assertEqual(Path(victim).read_bytes(), b'keep')
        self.assertTrue(os.path.islink(os.path.join(self.folder, 'linked.png')))
        self.assertEqual(Path(self.folder, 'linked-2.png').read_bytes(), PNG)

    def test_without_o_a_terminal_writes_to_the_current_folder_and_a_pipe_is_refused_with_nothing_sent(self):
        status, out, err = self.image('An owl.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('Say where to write the files with -o', err)
        self.assertEqual(self.tasks(), [])
        self.assertIsNone(self.kept('image-call.json'))
        here = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, here)
        status, out, err = self.image('An owl.', out=Terminal())
        self.assertEqual((status, err), (statuses.OK, ''))
        name = out.strip()
        self.assertRegex(name, r'^tureen-image-\d{8}-\d{6}\.png$')
        self.assertEqual(Path(self.folder, name).read_bytes(), PNG)

    def test_a_folder_that_is_not_there_is_refused_before_anything_is_sent(self):
        for given in (os.path.join(self.folder, 'nowhere') + os.sep, os.path.join(self.folder, 'no', 'owl.png')):
            with self.subTest(given=given):
                status, out, err = self.image('An owl.', '-o', given)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn('does not exist', err)
        self.assertEqual(self.tasks(), [])

    def test_json_is_the_runs_events_and_the_paths_are_said_on_standard_error_on_a_paid_host_not_asked(self):
        self.add_host('Paid', 'http://127.0.0.2:11434', paid=True)
        status, out, err = self.tureen('image', 'An owl.', '-o', self.folder, '--host', 'Paid', '--model', 'painter',
                                       '--json')
        self.assertEqual(status, statuses.OK, err)
        found, metadata = self.result_metadata(out)
        self.assertEqual((metadata['risk'], metadata['allowedBy']), ('paid', 'typed'))
        self.assertEqual(len(found[-1]['result']['artifactUrls']), 1)
        lines = err.splitlines()
        self.assertRegex(lines[0], r'^tureen: run ')
        path = lines[1][len('tureen: Written: '):]
        self.assertTrue(lines[1].startswith('tureen: Written: '))
        self.assertEqual(Path(path).read_bytes(), PNG)

    def test_with_no_model_option_the_tools_role_is_used(self):
        status, out, err = self.tureen('image', 'An owl.', '-o', self.folder)
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('The role illustrator is not bound to a model this run may use.', err)
        self.assertEqual(os.listdir(self.folder), [])


class ToolsCallTests(FileCase):
    def test_o_writes_each_file_a_tool_stored(self):
        arguments = json.dumps({'prompt': 'two owls', 'model': {'host': 'Local', 'name': 'painter'}})
        status, out, err = self.tureen('tools', 'call', 'generate_image', '--args', arguments, '-o', self.folder)
        self.assertEqual((status, err), (statuses.OK, ''), err)
        lines = out.splitlines()
        written = [line for line in lines if line.startswith(self.folder)]
        self.assertEqual(len(written), 2)
        self.assertRegex(os.path.basename(written[0]), r'^tureen-file-\d{8}-\d{6}\.png$')
        self.assertEqual(sorted(os.listdir(self.folder)), sorted(os.path.basename(path) for path in written))
        # Without -o the handle is printed and nothing is written.
        status, out, err = self.tureen('tools', 'call', 'generate_image', '--args', arguments)
        self.assertEqual(status, statuses.OK)
        self.assertIn('image#', out)
        self.assertEqual(len(os.listdir(self.folder)), 2)

    def test_o_on_a_result_with_no_file_says_so(self):
        status, out, err = self.tureen('tools', 'call', 'list_models', '-o', self.folder)
        self.assertEqual(status, statuses.OK)
        self.assertIn('The result holds no file, so nothing was written.', err)
        self.assertEqual(os.listdir(self.folder), [])
        status, out, err = self.tureen('tools', 'call', 'list_models', '-o', os.path.join(self.folder, 'x', ''))
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(self.tasks()[1:], [])


class QuestionTests(unittest.TestCase):
    def setUp(self):
        self.err = io.StringIO()
        self.output = Output(io.StringIO(), self.err)

    def test_each_type_and_its_choices(self):
        self.assertEqual(decide.question('fits=noul', self.output), ('fits', {'type': 'noul'}))
        self.assertEqual(decide.question('where = box ', self.output), ('where', {'type': 'box'}))
        self.assertEqual(decide.question('tone=choice: calm ,angry', self.output),
                         ('tone', {'type': 'choice', 'options': [{'name': 'calm'}, {'name': 'angry'}]}))
        self.assertEqual(decide.question('Is it late?=score:low,high', self.output),
                         ('Is it late?', {'type': 'score', 'levels': ['low', 'high']}))
        self.assertEqual(self.err.getvalue(), '')

    def test_an_answer_in_words(self):
        self.assertEqual(decide.value_text({'type': 'noul', 'answer': 0.25}), '0.25')
        self.assertEqual(decide.value_text({'type': 'box', 'answer': {'left': 0.1}}), '{"left":0.1}')
        self.assertEqual(decide.value_text({'type': 'missing'}), 'not answered')
        self.assertEqual(decide.value_text({'type': 'invalid', 'extra': {'value': 'x'}}),
                         'not a valid answer: {"value":"x"}')
        text = decide.answers({'structured': {'answers': {'b': {'type': 'choice', 'answer': 'x\nforged: 1'},
                                                          'a': {'type': 'noul', 'answer': 1}}}}, ['a', 'b'])
        self.assertEqual(text, 'a: 1\nb: x forged: 1\n')


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tcf')
        self.addCleanup(lambda: [os.chmod(self.folder, 0o700), __import__('shutil').rmtree(self.folder, True)])
        self.err = io.StringIO()

    def output(self, terminal=False):
        return Output(Terminal() if terminal else io.StringIO(), self.err)

    def test_the_media_type_is_the_files_bytes_then_its_name(self):
        self.assertEqual(files.media_of('x.txt', PNG), 'image/png')
        self.assertEqual(files.media_of('x.jpg', b'\xff\xd8\xff\xe0'), 'image/jpeg')
        self.assertEqual(files.media_of('x', b'RIFF\0\0\0\0WEBPVP8 '), 'image/webp')
        self.assertEqual(files.media_of('notes.txt', b'hello'), 'text/plain')
        self.assertEqual(files.media_of('blob', b'\0\1'), 'application/octet-stream')

    def test_the_limits_are_the_daemons(self):
        from src.engine import own
        self.assertEqual((files.MOST_BYTES, files.PIECE), (own.MOST_UPLOAD_BYTES, own.PIECE))
        self.assertLessEqual(files.PIECE, own.PIECE_MOST)

    def test_where_o_points(self):
        output = self.output()
        self.assertEqual(files.target(self.folder, output), files.Target(self.folder))
        self.assertEqual(files.target(os.path.join(self.folder, 'a.png'), output),
                         files.Target(self.folder, 'a.png'))
        self.assertIsNone(files.target(None, output))
        self.assertEqual(files.target(None, self.output(terminal=True)), files.Target(''))
        self.assertIsNone(files.target('', output))
        os.chmod(self.folder, 0o500)
        if os.geteuid() != 0:
            self.assertIsNone(files.target(self.folder, output))
            self.assertIn('Files cannot be written in the folder', self.err.getvalue())

    def test_a_name_is_the_commands_own_with_the_extension_by_the_media_type_and_numbered_when_taken(self):
        target = files.Target(self.folder)
        path, number = files.write(target, b'a', 'image/jpeg; q=1', 'tureen-image', 'D')
        self.assertEqual((os.path.basename(path), number), ('tureen-image-D.jpg', 1))
        path, number = files.write(target, b'b', 'image/jpeg', 'tureen-image', 'D')
        self.assertEqual((os.path.basename(path), number), ('tureen-image-D-2.jpg', 2))
        path, number = files.write(target, b'c', 'x/unknown', 'tureen-image', 'D', after=2)
        self.assertEqual((os.path.basename(path), number), ('tureen-image-D-3.bin', 3))
        self.assertEqual(Path(self.folder, 'tureen-image-D.jpg').read_bytes(), b'a')

    def test_a_write_that_fails_or_is_stopped_leaves_no_file(self):
        class Failing:
            def __init__(self, error):
                self.error = error

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def write(self, _data):
                raise self.error

        for error in (OSError(28, 'No space left on device'), files.Interrupted(signal.SIGINT)):
            with self.subTest(error=type(error).__name__), patch.object(files.os, 'fdopen',
                                                                     side_effect=lambda fd, mode, e=error: (
                                                                         os.close(fd), Failing(e))[1]):
                with self.assertRaises(type(error)):
                    files.write(files.Target(self.folder), b'data', 'image/png', 'p', 'D')
                self.assertEqual(os.listdir(self.folder), [])

    def test_a_stop_while_files_are_read_back_ends_with_the_signals_status_and_keeps_what_was_whole(self):
        pieces = {'n': 0}
        said = io.StringIO()

        class Service:
            output = Output(io.StringIO(), said)

            def call(self, make):
                pieces['n'] += 1
                if pieces['n'] > 1:
                    raise files.Interrupted(signal.SIGTERM)
                return {'data': base64.b64encode(PNG).decode(), 'size': len(PNG), 'sha256': sha(PNG),
                        'mediaType': 'image/png'}
        urls = ['tureen:artifact/' + str(uuid.uuid4()) for _ in range(2)]
        status = files.write_results(Service(), {'artifactUrls': urls}, files.Target(self.folder), 'p')
        self.assertEqual(status, 128 + signal.SIGTERM)
        self.assertEqual(len(os.listdir(self.folder)), 1)
        self.assertIn('Stopped before every file was written.', said.getvalue())

    def test_bytes_that_do_not_match_are_not_written(self):
        class Service:
            output = Output(io.StringIO(), io.StringIO())

            def call(self, make):
                return {'data': base64.b64encode(PNG[:10]).decode(), 'size': 10, 'sha256': '0' * 64,
                        'mediaType': 'image/png'}
        status = files.write_results(Service(), {'artifactUrl': 'tureen:artifact/' + str(uuid.uuid4())},
                                     files.Target(self.folder), 'p')
        self.assertEqual(status, statuses.FAILED)
        self.assertEqual(os.listdir(self.folder), [])

    def test_the_handlers_raise_within_and_are_put_back_after(self):
        before = signal.getsignal(signal.SIGINT)
        with files.interruptible():
            self.assertNotEqual(signal.getsignal(signal.SIGINT), before)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)


if __name__ == '__main__':
    unittest.main()
