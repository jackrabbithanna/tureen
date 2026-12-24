"""`tureen collections` (WP-90): list, create, add, build and delete, in words and in JSON, against `daemon_child.py
--app`, whose embedding host (`EMBED_HOST`) lists one embedding model and whose embedding is patched: it answers at
once, fails while the data folder holds `embed-fails`, waits at a gate while it holds `embed-gate` (or `embed-stuck`,
deaf to a cancel) until `embed-open` is made. No host, model or keyring is reached.

Most tests call `cli.main(argv)` in this process; the delete's question is asked on a pseudo-terminal the test opened
(`test_cli_approval.Screen`), never the test's own. A stop is a signal sent to a command the test started as its own
child, by its process id alone, its controlling terminal and standard error the test's pseudo-terminal
(`test_cli_approval.Child`). Every folder is the module's own, temporary; every process a test starts is ended by its
exact process id at a deadline."""
import errno
import io
import json
import os
import signal
import sys
import termios
import threading
import time
import tty
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.cli import approver, collections, statuses
from src.cli.output import MARK, Output
from src.engine.client import CallTimedOut, EngineClient
from src.engine.connection import ConnectionClosed
from test_cli import Terminal
from test_cli_approval import Child, Screen, within
from test_cli_commands import WAIT, Case, setUpModule, tearDownModule  # noqa: F401
from test_cli_run import COMMAND

ROOT = Path(__file__).resolve().parents[1]
EMBED_HOST = 'http://embed:11434'
EMBED_MODEL = 'embed:latest'
PROMPT = 'Type its name'
STOP_WORDS = 'tureen: The job was stopped.\n'
# A collection's and a file's name that would work a terminal: an escape sequence, a line break, a forged line.
HOSTILE = 'Evil\x1b[31m\ntureen: forged'




class NoScreen:
    """What `within` shows of a command run in this process, with no terminal of the test's: nothing."""

    def text(self):
        return ''


NO_SCREEN = NoScreen()


def fire(number):
    """What the signal `number` would do here and now: the handler the command has in place, called on this
    thread. No signal is sent."""
    signal.getsignal(number)(number, None)


class Gone(io.StringIO):
    """Standard error on a terminal that went: every write fails."""

    def isatty(self):
        return True

    def write(self, text):
        raise OSError(errno.EIO, 'Input/output error')


class CollectionCase(Case):
    def setUp(self):
        super().setUp()
        self.client().add_host({'name': 'Embedding host', 'url': EMBED_HOST, 'provider': 'ollama'})
        self.folder = os.path.join(self.base, 'files')
        os.makedirs(self.folder)
        Path(self.data).mkdir(parents=True, exist_ok=True)
        self.addCleanup(self.gate, 'embed-open')  # no job is left waiting at a gate

    def tureen(self, *argv, out=None, err=None):
        """`tureen ARGV` in this process, its standard input empty; standard error a terminal when `err` is one; ended
        at a deadline (`within`), which fails the test."""
        return within(self, lambda: self.unbounded(*argv, out=out, err=err), NO_SCREEN)

    def unbounded(self, *argv, out=None, err=None):
        out = out if out is not None else io.StringIO()
        err = err if err is not None else io.StringIO()
        from src.cli import main as cli
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b''), encoding='utf-8')), \
                patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
            status = cli.main(list(argv), '0.0-test', **self.options())
        return status, out.getvalue(), err.getvalue()

    def gate(self, name):
        Path(self.data, name).touch()

    def file(self, name, text='Alpha reference.\n\nBeta reference.\n') -> str:
        path = os.path.join(self.folder, name)
        Path(path).write_bytes(text.encode() if isinstance(text, str) else text)
        return path

    def create(self, name='Notes') -> str:
        status, out, err = self.tureen('collections', 'create', name, '--host', 'Embedding host', '--model',
                                       EMBED_MODEL)
        self.assertEqual((status, err), (statuses.OK, ''), err)
        return out.strip()

    def members(self, collection_id) -> list:
        return (self.client().get_collection({'id': collection_id}) or {}).get('documents') or []

    def collections(self) -> list:
        return self.client().list_collections()['collections']

    def settled(self, collection_id):
        """Wait until no document of the collection is being prepared."""
        end = time.monotonic() + WAIT
        while any(m['status'] == 'indexing' for m in self.members(collection_id)) and time.monotonic() < end:
            time.sleep(0.05)

    def job_states(self) -> list:
        return [job['state'] for job in self.client().list_jobs()['jobs'] if job['kind'] == 'embedding']

    def at_work(self) -> list:
        """The daemon's jobs not ended, of any kind."""
        return [job for job in self.client().list_jobs()['jobs'] if job['state'] not in collections.ENDED]

    def until(self, done, seconds=WAIT):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, 'It did not come in time')
            time.sleep(0.05)

    def prepared_later(self, *names):
        """Files of those names added to `Notes` while every embedding fails, so that a build prepares them again,
        each embedding then waiting at the gate (`embed-gate`)."""
        self.gate('embed-fails')
        status, _out, err = self.tureen('collections', 'add', 'Notes',
                                        *[self.file(name, f'The text of {name}.\n') for name in names])
        self.assertEqual(status, statuses.OK, err)
        self.settled(self.collection)
        os.remove(os.path.join(self.data, 'embed-fails'))
        self.gate('embed-gate')


class ListTests(CollectionCase):
    def test_an_empty_library_is_said_on_standard_error(self):
        status, out, err = self.tureen('collections', 'list')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertEqual(err, 'tureen: The library has no collection. Make one with tureen collections create.\n')
        status, out, err = self.tureen('collections', 'list', '--json')
        self.assertEqual((status, json.loads(out), err), (statuses.OK, {'collections': [], 'configs': []}, ''))

    def test_each_collection_is_a_row_in_words_and_json_is_the_calls_result(self):
        self.client().connection.call('test/collection', {'name': 'Notes'}, WAIT)
        made = self.create('Papers')
        status, out, err = self.tureen('collections', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        rows = [line.split('\t') for line in out.splitlines()]
        self.assertEqual([row[:4] for row in rows], [['Notes', '1', '1', EMBED_MODEL], ['Papers', '0', '0', EMBED_MODEL]])
        self.assertEqual(rows[1][4], made)
        status, out, err = self.tureen('collections', 'list', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual([c['name'] for c in json.loads(out)['collections']], ['Notes', 'Papers'])
        # On a terminal, under headings.
        status, out, err = self.tureen('collections', 'list', out=Terminal())
        self.assertEqual(out.splitlines()[0].split(), ['Name', 'Documents', 'Ready', 'Embedding', 'model', 'ID'])

    def test_a_hostile_name_is_cleaned_on_one_line(self):
        self.create(HOSTILE)
        status, out, err = self.tureen('collections', 'list')
        self.assertEqual(status, statuses.OK)
        self.assertNotIn('\x1b', out)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertTrue(out.startswith(f'Evil{MARK}[31m tureen: forged\t'), out)


class CreateTests(CollectionCase):
    def test_a_collection_is_made_over_the_hosts_embedding_model(self):
        made = self.create('Notes')
        uuid.UUID(made)
        collection, = self.collections()
        self.assertEqual((collection['id'], collection['name'], collection['host'], collection['model'],
                          collection['digest'], collection['preset']),
                         (made, 'Notes', EMBED_HOST, EMBED_MODEL, 'digest-one', 'plain'))
        status, out, err = self.tureen('collections', 'create', 'Other', '--host', 'Embedding host', '--model',
                                       'embed', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(set(json.loads(out)), {'id', 'jobId'})

    def test_a_name_taken_an_unknown_host_or_model_is_refused_with_nothing_made(self):
        self.create('Notes')
        self.client().add_host({'name': 'Local', 'url': 'http://127.0.0.1:11434', 'provider': 'ollama'})
        cases = [(('notes ', '--host', 'Embedding host', '--model', EMBED_MODEL),
                  'tureen: A collection named “notes” is there already. Choose another name.\n'),
                 (('   ', '--host', 'Embedding host', '--model', EMBED_MODEL), 'tureen: Enter a collection name.\n'),
                 (('Other', '--host', 'nowhere', '--model', EMBED_MODEL),
                  'tureen: There is no host “nowhere”. Run tureen hosts list for the hosts there are.\n'),
                 (('Other', '--host', 'Local', '--model', 'test'),
                  'tureen: Local has no embedding model “test”. tureen models --kind embedding lists them.\n')]
        for argv, words in cases:
            with self.subTest(argv=argv):
                status, out, err = self.tureen('collections', 'create', *argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', words))
        self.assertEqual(len(self.collections()), 1)

    def test_the_format_is_chosen_by_the_models_name_as_the_window_does(self):
        for name, preset in (('embeddinggemma:300m', 'embeddinggemma'), ('nomic-embed-text:v1.5', 'nomic'),
                             ('Qwen3-Embedding:0.6b', 'qwen3'), ('embed:latest', 'plain'),
                             # Google's own words for gemini-embedding-2 are EmbeddingGemma's; the older model has none.
                             ('gemini-embedding-2', 'embeddinggemma'), ('gemini-embedding-2-preview', 'embeddinggemma'),
                             ('gemini-embedding-001', 'plain')):
            self.assertEqual(collections.preset_for(name), preset)


class AddTests(CollectionCase):
    def setUp(self):
        super().setUp()
        self.collection = self.create('Notes')

    def test_one_file_and_several_are_added_each_printed_by_its_documents_id(self):
        status, out, err = self.tureen('collections', 'add', 'Notes', self.file('one.md'))
        self.assertEqual(status, statuses.OK, err)
        first = out.strip()
        self.assertEqual(err, f'tureen: Reading {self.folder}/one.md…\ntureen: Added {self.folder}/one.md.\n')
        status, out, err = self.tureen('collections', 'add', 'notes', self.file('two.txt', 'Two.\n'),
                                       self.file('three.txt', 'Three.\n'))
        self.assertEqual(status, statuses.OK, err)
        ids = out.split()
        self.assertEqual(len(ids), 2)
        self.settled(self.collection)
        members = self.members(self.collection)
        self.assertEqual(sorted(m['id'] for m in members), sorted([first, *ids]))
        self.assertEqual(sorted(m['title'] for m in members), ['one.md', 'three.txt', 'two.txt'])
        self.assertTrue(all(m['status'] == 'complete' and m['chunks'] for m in members), members)

    def test_a_file_that_fails_does_not_stop_the_next_and_the_status_is_1(self):
        large = self.file('large.txt', 'x' * 64)
        binary = self.file('binary.dat', b'\x00\x01\x02 not text')
        good = self.file('good.txt')
        missing = os.path.join(self.folder, 'missing.txt')
        with patch.object(collections, 'LIBRARY_BYTES', 40):
            status, out, err = self.tureen('collections', 'add', 'Notes', missing, large, binary, good)
        self.assertEqual(status, statuses.FAILED)
        self.assertEqual(len(out.split()), 1)
        self.assertIn(f'tureen: {missing} could not be read: No such file or directory\n', err)
        self.assertIn(f'tureen: {large} is larger than', err)
        self.assertIn(f'tureen: {binary} was not added: This appears to be a binary file, not a text document.\n',
                      err)
        self.assertIn(f'tureen: Added {good}.\n', err)
        self.assertIn(f'tureen: Reading {binary}…\n', err)
        self.assertTrue(err.endswith('tureen: 3 files of 4 were not added.\n'), err)
        self.assertNotIn('Traceback', err)
        self.settled(self.collection)
        self.assertEqual([m['title'] for m in self.members(self.collection)], ['good.txt'])

    def test_a_file_the_library_refuses_is_said_by_its_name_and_the_next_is_added(self):
        large = os.path.join(self.folder, 'large.txt')
        with open(large, 'wb') as made:
            made.truncate(collections.LIBRARY_BYTES + 1)  # sparse: nothing is written
        with patch.object(collections, 'LIBRARY_BYTES', collections.LIBRARY_BYTES + 1):  # the daemon refuses it
            status, out, err = self.tureen('collections', 'add', 'Notes', large, self.file('good.txt'))
        self.assertEqual(status, statuses.FAILED)
        self.assertEqual(len(out.split()), 1)
        self.assertIn(f'tureen: {large} was not added: Files must be no larger than 50 MiB.\n', err)
        self.assertTrue(err.endswith('tureen: 1 file of 2 was not added.\n'), err)

    def test_an_unknown_collection_is_bad_arguments_with_nothing_sent(self):
        status, out, err = self.tureen('collections', 'add', 'Nope', self.file('one.md'))
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: There is no collection “Nope”. Run tureen collections list for the '
                              'collections there are.\n')
        self.assertEqual(self.client().list_documents()['documents'], [])

    def test_two_collections_of_one_name_are_named_by_id(self):
        self.client().connection.call('test/collection', {'name': 'Twin'}, WAIT)
        self.client().connection.call('test/collection', {'name': 'twin'}, WAIT)
        status, out, err = self.tureen('collections', 'build', 'Twin')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('More than one collection is named “Twin”. Name one by its id: ', err)
        twin = next(c['id'] for c in self.collections() if c['name'] == 'Twin')
        status, out, err = self.tureen('collections', 'build', twin)
        self.assertEqual((status, err), (statuses.OK, 'tureen: Documents ready: 1 of 1\n'))


class BuildTests(CollectionCase):
    def setUp(self):
        super().setUp()
        self.collection = self.create('Notes')

    def add(self, *names):
        """Add files of those names, each its own text (one text is one document)."""
        status, out, err = self.tureen('collections', 'add', 'Notes',
                                       *[self.file(name, f'The text of {name}.\n') for name in names])
        self.assertEqual(status, statuses.OK, err)

    def later(self, name, seconds=1.0):
        timer = threading.Timer(seconds, self.gate, (name,))
        timer.start()
        self.addCleanup(timer.cancel)

    def test_a_build_on_a_pipe_says_how_many_are_ready_now_and_then_and_ends_with_0(self):
        self.gate('embed-gate')
        self.add('one.md', 'two.md')
        self.later('embed-open')
        status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out), (statuses.OK, ''), err)
        lines = err.splitlines()
        self.assertEqual(lines[0], 'tureen: Documents ready: 0 of 2')
        self.assertEqual(lines[-1], 'tureen: Documents ready: 2 of 2')
        self.assertTrue(all(line.startswith('tureen: Documents ready: ') for line in lines), err)
        self.assertNotIn('\r', err)
        self.assertTrue(all(m['status'] == 'complete' for m in self.members(self.collection)))

    def test_a_build_on_a_terminal_rewrites_one_line_of_the_programs_words_and_numbers(self):
        self.gate('embed-gate')
        self.add(HOSTILE.replace('\n', '_') + '.md')
        self.later('embed-open')
        err = Terminal()
        status, out, said = self.tureen('collections', 'build', 'Notes', err=err)
        self.assertEqual((status, out), (statuses.OK, ''), said)
        self.assertIn('\rtureen: Documents ready: 0 of 1', said)
        self.assertTrue(said.endswith('\rtureen: Documents ready: 1 of 1\n'), repr(said))
        self.assertNotIn('Evil', said)
        self.assertNotIn('\x1b', said)

    def test_a_build_with_nothing_to_do_ends_at_once(self):
        self.add('one.md')
        self.settled(self.collection)
        status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Documents ready: 1 of 1\n'))

    def test_a_failed_build_is_1_with_the_daemons_words_for_each_document(self):
        self.gate('embed-fails')
        self.add('one.md')
        status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('tureen: one.md is not ready: The embedding failed on purpose.\n', err)
        self.assertTrue(err.endswith('tureen: Documents ready: 0 of 1\n'), err)

    def test_an_embedding_model_no_longer_on_its_host_is_the_daemons_words(self):
        self.gate('embed-gone')
        self.add('one.md')
        status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('tureen: one.md is not ready: The embedding model is unavailable or its digest is missing. '
                      'Choose a compatible host and model.\n', err)

    def test_an_unknown_collection_is_bad_arguments(self):
        status, out, err = self.tureen('collections', 'build', 'Nope')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('There is no collection “Nope”.', err)


class StopTests(CollectionCase):
    """A build stopped by a signal sent to the test's own child, its standard error the test's pseudo-terminal."""

    def setUp(self):
        super().setUp()
        self.collection = self.create('Notes')

    def child(self, screen, *argv) -> Child:
        return Child(self, screen, ['-c', COMMAND, str(ROOT), json.dumps(self.options()), *argv])

    def stopped_build(self, gate) -> tuple:
        self.gate(gate)
        status, _out, err = self.tureen('collections', 'add', 'Notes',
                                        self.file(HOSTILE.replace('\n', '_') + '.md'))
        self.assertEqual(status, statuses.OK, err)
        screen = Screen(self)
        child = self.child(screen, 'collections', 'build', 'Notes')
        screen.wait_for('Documents ready: 0 of 1')
        return screen, child

    def test_ctrl_c_cancels_the_jobs_and_ends_with_130(self):
        screen, child = self.stopped_build('embed-gate')
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        status, out = child.wait()
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''))
        text = screen.text()
        self.assertTrue(text.endswith(STOP_WORDS), repr(text))
        self.assertIn('\rtureen: Documents ready: 0 of 1', text)
        self.assertNotIn('Evil', text)
        self.assertNotIn('\x1b', text)
        self.assertEqual(self.job_states(), ['canceled'])
        self.assertEqual([m['status'] for m in self.members(self.collection)], ['interrupted'])

    def test_a_terminate_is_128_and_its_number(self):
        _screen, child = self.stopped_build('embed-gate')
        child.process.send_signal(signal.SIGTERM)  # this test's own child, by its process id
        self.assertEqual(child.wait()[0], 128 + signal.SIGTERM)
        self.assertEqual(self.job_states(), ['canceled'])

    def test_a_hangup_is_129_with_the_jobs_cancelled(self):
        _screen, child = self.stopped_build('embed-gate')
        child.process.send_signal(signal.SIGHUP)  # this test's own child, by its process id
        self.assertEqual(child.wait()[0], 128 + signal.SIGHUP)
        self.assertEqual(self.job_states(), ['canceled'])

    def test_a_stop_while_a_file_is_added_says_it_was_added_and_not_the_rest(self):
        self.gate('import-gate')
        one = self.file('one.md', 'One.\n')
        screen = Screen(self)
        child = self.child(screen, 'collections', 'add', 'Notes', one, self.file('two.md', 'Two.\n'))
        self.until(lambda: Path(self.data, 'import-held').exists())  # written, its import held
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        self.gate('import-open')
        status, out = child.wait()
        self.assertEqual(status, statuses.INTERRUPTED, screen.text())
        text = screen.text()
        self.assertTrue(text.endswith(f'tureen: Added {one}.\ntureen: The files after it were not added.\n'), text)
        self.settled(self.collection)
        self.assertEqual([m['id'] for m in self.members(self.collection)], [out.strip()])

    def test_a_stop_while_a_collection_waits_to_be_made_says_it_was_not(self):
        self.gate('import-gate')  # an import holds the library's one preparation at a time
        holder = self.child(Screen(self), 'collections', 'add', 'Notes', self.file('one.md', 'One.\n'))
        self.until(lambda: Path(self.data, 'import-held').exists())
        screen = Screen(self)
        child = self.child(screen, 'collections', 'create', 'Fresh', '--host', 'Embedding host', '--model',
                           EMBED_MODEL)
        self.until(lambda: any(job['title'] == 'Create collection' and job['state'] == 'queued'
                               for job in self.client().list_jobs()['jobs']))
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        status, out = child.wait()
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''), screen.text())
        self.assertEqual(screen.text(), f'{STOP_WORDS}tureen: The collection was not made.\n')
        self.assertEqual([c['name'] for c in self.collections()], ['Notes'])
        self.gate('import-open')
        self.assertEqual(holder.wait()[0], statuses.OK)

    def test_a_second_signal_while_the_end_is_waited_for_ends_the_command(self):
        screen, child = self.stopped_build('embed-stuck')
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        self.until(lambda: Path(self.data, 'embed-cancelled').exists())  # the cancel came: the host does not heed it
        self.assertIsNone(child.process.poll())
        child.process.send_signal(signal.SIGINT)
        status, out = child.wait()
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''))
        self.assertNotIn('was stopped', screen.text())
        self.assertEqual(self.job_states(), ['working'])  # asked to stop; the host has not seen it
        self.gate('embed-open')


class DeleteTests(CollectionCase):
    def setUp(self):
        super().setUp()
        self.collection = self.create('Notes')
        status, _out, err = self.tureen('collections', 'add', 'Notes', self.file('one.md'))
        self.assertEqual(status, statuses.OK, err)

    def asked(self, screen, *steps, argv=('Notes',), before=b''):
        """`tureen collections delete ARGV` with standard error a terminal and the device `screen`: each step typed
        once the prompt has appeared; `before`, typed before the command starts. (status, out, err)."""
        failures: list = []
        if before:
            screen.type(before)

        def drive():
            try:
                for number, step in enumerate(steps, 1):
                    screen.wait_for(PROMPT, number)
                    screen.type(step)
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        with patch.object(approver, 'DEVICE', screen.path):
            made = within(self, lambda: self.unbounded('collections', 'delete', *argv, err=Terminal()), screen)
        thread.join(WAIT)
        if failures:
            raise failures[0]
        return made

    def kept(self):
        self.assertEqual([c['id'] for c in self.collections()], [self.collection])

    def test_the_right_name_deletes_it_and_its_documents_stay(self):
        screen = Screen(self)
        status, out, err = self.asked(screen, b'Notes\n')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Deleted the collection “Notes”.\n'))
        self.assertEqual(self.collections(), [])
        self.assertEqual(len(self.client().list_documents()['documents']), 1)
        self.assertEqual(screen.text(), 'tureen: Delete the collection “Notes”? This cannot be undone.\n'
                                        f'  ID: {self.collection}\n'
                                        '  Documents: 1. They stay in the library.\n'
                                        'Type its name, in capitals or not, or its ID to delete it, Enter to keep '
                                        'it: Notes\n')

    def test_its_name_in_other_capitals_deletes_it(self):
        status, _out, _err = self.asked(Screen(self), b'NOTES\n', argv=('notes',))
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.collections(), [])

    def test_a_collection_another_client_deleted_meanwhile_is_said_gone(self):
        remove = EngineClient.delete_collection

        def twice(engine, *args, **named):
            remove(engine, *args, **named)  # another client was first
            return remove(engine, *args, **named)
        with patch.object(EngineClient, 'delete_collection', twice):
            status, out, err = self.tureen('collections', 'delete', 'Notes', '--yes-delete')
        self.assertEqual((status, out, err), (statuses.FAILED, '', 'tureen: The collection was already gone.\n'))

    def test_its_id_deletes_it_too(self):
        status, _out, _err = self.asked(Screen(self), self.collection.encode() + b'\n')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.collections(), [])

    def test_a_wrong_name_enter_or_the_end_of_input_deletes_nothing(self):
        for step in (b'Other\n', b'\n', b'\x04', b'Not\x04'):
            with self.subTest(step=step):
                status, out, err = self.asked(Screen(self), step)
                self.assertEqual((status, out, err), (statuses.FAILED, '', 'tureen: Nothing was deleted.\n'))
                self.kept()

    def test_what_was_typed_before_the_question_is_dropped(self):
        screen = Screen(self)
        status, _out, err = self.asked(screen, b'\n', before=b'Notes\n')
        self.assertEqual((status, err), (statuses.FAILED, 'tureen: Nothing was deleted.\n'))
        self.kept()

    def test_a_hostile_name_is_shown_cleaned_on_one_line(self):
        hostile = self.create(HOSTILE)
        screen = Screen(self)
        status, _out, _err = self.asked(screen, hostile.encode() + b'\n', argv=(hostile,))
        self.assertEqual(status, statuses.OK)
        text = screen.text()
        self.assertNotIn('\x1b', text)
        self.assertIn(f'tureen: Delete the collection “Evil{MARK}[31m{MARK}tureen: forged”? This cannot be '
                      'undone.\n', text)
        self.assertFalse([line for line in text.splitlines() if line.startswith('tureen: forged')])
        self.kept()

    def test_without_a_terminal_it_needs_yes_delete(self):
        status, out, err = self.tureen('collections', 'delete', 'Notes')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: Deleting a collection is asked about on a terminal, and there is none here: '
                              'give --yes-delete to delete it without asking.\n')
        self.kept()
        status, out, err = self.tureen('collections', 'delete', 'notes', '--yes-delete')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Deleted the collection “Notes”.\n'))
        self.assertEqual(self.collections(), [])

    def test_yes_delete_on_a_terminal_asks_nothing(self):
        screen = Screen(self)
        status, _out, _err = self.asked(screen, argv=('Notes', '--yes-delete'))
        self.assertEqual(status, statuses.OK)
        self.assertEqual(screen.raw(), b'')

    def test_an_unknown_collection_is_bad_arguments(self):
        status, out, err = self.tureen('collections', 'delete', 'Nope', '--yes-delete')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('There is no collection “Nope”.', err)
        self.kept()

    def test_ctrl_c_at_the_question_deletes_nothing_and_puts_the_terminal_back(self):
        screen = Screen(self)
        tty.setraw(screen.slave)  # as another program might leave it
        before = screen.modes()
        child = Child(self, screen, ['-c', COMMAND, str(ROOT), json.dumps(self.options()), 'collections', 'delete',
                                     'Notes'])
        screen.wait_for(PROMPT)
        asking = screen.modes()
        self.assertTrue(asking[3] & termios.ICANON and asking[3] & termios.ECHO)
        child.process.send_signal(signal.SIGINT)  # this test's own child, by its process id
        status, out = child.wait()
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''))
        self.assertTrue(screen.text().endswith('Enter to keep it: \ntureen: Nothing was deleted.\n'),
                        repr(screen.text()))
        self.assertEqual(screen.modes(), before)
        self.kept()


class EarlyStopTests(CollectionCase):
    """Stops at the moments a signal is hard to send at, in this process: the handler the command has in place is
    called (`fire`), as the signal would have it called; no signal is sent."""

    def setUp(self):
        super().setUp()
        self.collection = self.create('Notes')

    def settled_jobs(self):
        """No job of the daemon's is left at work."""
        self.assertEqual(self.at_work(), [])
        self.assertFalse([m for m in self.members(self.collection) if m['status'] == 'indexing'])

    def test_a_stop_in_the_first_moments_of_a_build_leaves_no_embedding_job_at_work(self):
        self.prepared_later('one.md', 'two.md', 'three.md')
        got = collections.Jobs.get

        def first(jobs, job_id):
            fire(signal.SIGINT)  # as the build's first look begins: no embedding job is known yet
            return got(jobs, job_id)
        with patch.object(collections.Jobs, 'get', first):
            status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out), (statuses.INTERRUPTED, ''), err)
        self.assertEqual(err, STOP_WORDS)
        self.settled_jobs()

    def test_a_signal_while_a_build_is_begun_is_kept_until_its_job_is_known_and_cancelled(self):
        self.prepared_later('one.md')
        begin = EngineClient.build_collection

        def begun(engine, *args, **named):
            made = begin(engine, *args, **named)
            fire(signal.SIGINT)
            return made
        with patch.object(EngineClient, 'build_collection', begun):
            status, out, err = self.tureen('collections', 'build', 'Notes')
        self.assertEqual((status, out, err), (statuses.INTERRUPTED, '', STOP_WORDS))
        self.settled_jobs()

    def test_a_signal_while_a_collection_is_made_cancels_its_job_and_says_whether_it_was_made(self):
        begin = EngineClient.create_collection

        def begun(engine, *args, **named):
            made = begin(engine, *args, **named)
            fire(signal.SIGINT)
            return made
        with patch.object(EngineClient, 'create_collection', begun):
            status, out, err = self.tureen('collections', 'create', 'Fresh', '--host', 'Embedding host', '--model',
                                           EMBED_MODEL)
        made = [c['id'] for c in self.collections() if c['name'] == 'Fresh']
        if status == statuses.OK:  # its job had ended before the cancel came: a fast machine's case, as on CI's ARM
            self.assertEqual(len(made), 1, err)
            self.assertTrue(err.endswith('tureen: The job had already ended.\n'), err)
            self.assertEqual(self.at_work(), [])
            return
        self.assertEqual(status, statuses.INTERRUPTED, err)
        if made:  # its job had written it before the cancel came
            self.assertEqual(out, made[0] + '\n')
            self.assertTrue(err.endswith('tureen: The collection was made all the same.\n'), err)
        else:
            self.assertEqual(out, '')
            self.assertTrue(err.endswith('tureen: The collection was not made.\n'), err)
        self.assertEqual(self.at_work(), [])

    def test_a_signal_while_an_import_is_begun_says_whether_the_file_was_added_and_not_the_rest(self):
        begin = EngineClient.import_document

        def begun(engine, *args, **named):
            made = begin(engine, *args, **named)
            fire(signal.SIGINT)
            return made
        one = self.file('one.md', 'One.\n')
        with patch.object(EngineClient, 'import_document', begun):
            status, out, err = self.tureen('collections', 'add', 'Notes', one, self.file('two.md', 'Two.\n'))
        self.assertEqual(status, statuses.INTERRUPTED, err)
        self.settled(self.collection)
        members = [m['id'] for m in self.members(self.collection)]
        if out:
            self.assertEqual(out.split(), members)
            self.assertIn(f'tureen: Added {one}.\n', err)
        else:
            self.assertEqual(members, [])
            self.assertIn(f'tureen: {one} was not added.\n', err)
        self.assertTrue(err.endswith('tureen: The files after it were not added.\n'), err)

    def test_an_import_that_completed_as_the_signal_came_is_said_added(self):
        got = collections.Jobs.get

        def look(jobs, job_id):
            job = got(jobs, job_id)
            if job_id == jobs.importing and job['state'] == 'completed':
                fire(signal.SIGINT)  # the job had ended; the command has not seen it
            return job
        one, two = self.file('one.md', 'One.\n'), self.file('two.md', 'Two.\n')
        with patch.object(collections.Jobs, 'get', look):
            status, out, err = self.tureen('collections', 'add', 'Notes', one)
        self.assertEqual((status, len(out.split())), (statuses.OK, 1), err)  # every file was added
        self.assertEqual(err, f'tureen: Reading {one}…\ntureen: The job had already ended.\ntureen: Added {one}.\n')
        with patch.object(collections.Jobs, 'get', look):
            status, out, err = self.tureen('collections', 'add', 'Notes', two, one)
        self.assertEqual((status, len(out.split())), (statuses.INTERRUPTED, 1), err)
        self.assertTrue(err.endswith(f'tureen: Added {two}.\ntureen: The files after it were not added.\n'), err)
        self.settled(self.collection)
        self.assertEqual(len(self.members(self.collection)), 2)

    def test_an_import_cancelled_once_its_document_was_written_is_said_added_with_its_id(self):
        self.gate('import-gate')
        cancel = EngineClient.cancel_job

        def cancelled(engine, *args, **named):
            made = cancel(engine, *args, **named)
            self.gate('import-open')  # the cancel is in: the import, written, ends cancelled
            return made
        got = collections.Jobs.get

        def look(jobs, job_id):
            if job_id == jobs.importing and Path(self.data, 'import-held').exists():
                fire(signal.SIGINT)
            return got(jobs, job_id)
        one = self.file('one.md', 'One.\n')
        with patch.object(EngineClient, 'cancel_job', cancelled), patch.object(collections.Jobs, 'get', look):
            status, out, err = self.tureen('collections', 'add', 'Notes', one, self.file('two.md', 'Two.\n'))
        self.assertEqual(status, statuses.INTERRUPTED, err)
        self.assertTrue(err.endswith(f'{STOP_WORDS}tureen: Added {one}.\ntureen: The files after it were not '
                                     'added.\n'), err)
        imports = [job for job in self.client().list_jobs()['jobs'] if job['title'] == 'Add document: one.md']
        self.assertEqual([job['state'] for job in imports], ['canceled'])
        self.assertEqual(out, imports[0]['result']['id'] + '\n')
        self.settled(self.collection)
        self.assertEqual([m['id'] for m in self.members(self.collection)], [out.strip()])

    def test_a_hangup_with_standard_error_gone_still_cancels_the_jobs_and_is_129(self):
        self.prepared_later('one.md', 'two.md')
        show = collections.Progress.show

        def shown(progress, ready, total):
            show(progress, ready, total)  # written, and failed
            # Once the build has begun both its embedding jobs: a stop while it prepares rightly begins no more.
            if len([state for state in self.job_states() if state not in collections.ENDED]) == 2:
                fire(signal.SIGHUP)
        with patch.object(collections.Progress, 'show', shown):
            status, out, _err = self.tureen('collections', 'build', 'Notes', err=Gone())
        self.assertEqual((status, out), (128 + signal.SIGHUP, ''))
        self.settled_jobs()
        self.assertEqual(self.job_states().count('canceled'), 2)

    def test_a_failure_while_the_progress_line_is_up_is_said_on_a_line_of_its_own(self):
        self.prepared_later('one.md')
        listed, calls = EngineClient.list_jobs, []

        def lost(engine, *args, **named):
            calls.append(1)
            if len(calls) == 2:
                raise ConnectionClosed('The daemon went.')
            return listed(engine, *args, **named)
        err = Terminal()
        with patch.object(EngineClient, 'list_jobs', lost):
            status, out, said = self.tureen('collections', 'build', 'Notes', err=err)
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''), said)
        line = 'tureen: Documents ready: 0 of 1'
        self.assertEqual(said, f'\r{line}\r{" " * len(line)}\rtureen: The connection to Tureen’s background service '
                               'was lost before it answered.\n')

    def test_a_job_another_client_cancelled_is_a_failure_with_words(self):
        self.prepared_later('one.md')

        def other():
            end = time.monotonic() + WAIT
            while time.monotonic() < end:
                working = [job for job in self.client().list_jobs()['jobs']
                           if job['kind'] == 'embedding' and job['state'] == 'working']
                if working:
                    self.client().cancel_job({'id': working[0]['id']})
                    return
                time.sleep(0.05)
        thread = threading.Thread(target=other, daemon=True)
        thread.start()
        status, out, err = self.tureen('collections', 'build', 'Notes')
        thread.join(WAIT)
        self.assertEqual((status, out), (statuses.FAILED, ''), err)
        self.assertIn('tureen: one.md is not ready: ', err)
        output = Output(io.StringIO(), io.StringIO())
        self.assertEqual(collections.ended(output, {'state': 'canceled'}), statuses.FAILED)
        self.assertEqual(output.err.getvalue(), 'tureen: The job was stopped from elsewhere: in Tureen’s window, or '
                                                'by another command.\n')


class FakeEngine:
    """The calls a stop makes, answered here: each cancel recorded, then `on_cancel(count)`; every job ended."""

    def __init__(self, on_cancel):
        self.cancelled: list = []
        self.on_cancel = on_cancel

    def cancel_job(self, params, timeout=None):
        self.cancelled.append(params['id'])
        self.on_cancel(len(self.cancelled))
        return {'canceled': True}

    def get_job(self, params, timeout=None):
        return {'id': params['id'], 'state': 'canceled'}


class FakeService:
    def __init__(self, engine):
        self.output = Output(io.StringIO(), io.StringIO())
        self._engine = engine

    def engine(self):
        return self._engine


class StopSendingTests(unittest.TestCase):
    """`Jobs.stop`'s cancels: none more once the daemon did not answer one, or once a second signal came."""

    def stopped(self, on_cancel) -> tuple:
        engine = FakeEngine(on_cancel)
        service = FakeService(engine)
        jobs = collections.Jobs(service)
        jobs.working = ['a', 'b', 'c']
        status, completed = jobs.stop(signal.SIGINT)
        return status, completed, jobs, engine, service.output.err.getvalue()

    def test_a_cancel_not_answered_ends_the_cancels_said_once(self):
        def late(count):
            raise CallTimedOut('jobs/cancel', collections.CANCEL_SECONDS)
        status, completed, _jobs, engine, err = self.stopped(late)
        self.assertEqual((status, completed, engine.cancelled), (statuses.INTERRUPTED, False, ['a']))
        self.assertEqual(err, 'tureen: Tureen’s background service did not answer when asked to stop the job, so '
                              'whether it stopped is not known.\n')

    def test_a_second_signal_between_cancels_ends_the_stop_at_once(self):
        def again(count):
            fire(signal.SIGTERM)  # kept while this cancel goes out
        status, completed, jobs, engine, err = self.stopped(again)
        self.assertEqual((status, completed, engine.cancelled, err), (128 + signal.SIGTERM, False, ['a'], ''))
        self.assertTrue(jobs.hurried)

    def test_every_cancel_goes_and_their_end_is_said(self):
        status, completed, _jobs, engine, err = self.stopped(lambda count: None)
        self.assertEqual((status, completed, engine.cancelled, err),
                         (statuses.INTERRUPTED, False, ['a', 'b', 'c'], STOP_WORDS))


class WordsTests(unittest.TestCase):
    def test_the_library_limit_is_the_librarys(self):
        from src.knowledge import MAX_FILE
        self.assertEqual(collections.LIBRARY_BYTES, MAX_FILE)

    def test_a_collection_by_its_id_then_its_name_case_aside(self):
        rows = [{'id': 'a', 'name': 'Notes'}, {'id': 'b', 'name': 'b'}, {'id': 'c', 'name': 'Twin'},
                {'id': 'd', 'name': 'twin '}]
        self.assertEqual(collections.find(rows, 'b')[0]['id'], 'b')  # the id first
        self.assertEqual(collections.find(rows, ' NOTES')[0]['id'], 'a')
        self.assertIsNone(collections.find(rows, 'twin')[0])
        self.assertIsNone(collections.find(rows, 'nope')[0])


if __name__ == '__main__':
    unittest.main()
