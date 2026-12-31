"""The person's calls on the notes agents keep (`engine.notes`, `cli.memory`, step 17, WP-375): what each lists, adds, corrects,
moves and forgets and what the next run is then sent; what each refuses; that a change and a forgetting act only while the
note reads as it was shown; that windows alone are told; and that neither a command an agent runs nor an MCP client, in
either form of the protocol, reads or changes a note by any of them. No model is called: the chat's is scripted."""
import json
import unittest
import uuid
from unittest.mock import patch

import test_mcp_agent_runs
from mcp_client import FIRST, SECOND
from src.cli import statuses
from src.cli.service import marked_words
from src.engine import own
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import EngineError, InvalidParamsError
from src.notes_store import AGENT, CHARACTERS, MOST, PERSON
from src.run_words import note_origin_words
from src.tools import policy
from engine_kind import until
from test_cli import Terminal
from test_cli_commands import setUpModule, tearDownModule  # noqa: F401 (the kit of the commands' daemon)
from test_cli_history import HistoryCase
from test_memory import END, Memory, place, remember
from test_new_agent import NewAgentCase
from test_skill_calls import SkillCase
from test_tool_run import calls_profile

SECRET = 'The heron sleeps at noon.'
CALLS = {'notes/list': {}, 'notes/add': {'words': 'Planted.'}, 'notes/change': {'id': '1', 'before': SECRET, 'words': 'Changed.'},
         'notes/forget': {'id': '1', 'before': SECRET}, 'notes/forgetAll': {'all': True}}


class CallTests(Memory, NewAgentCase):
    notices = SkillCase.notices

    def call(self, method, **params):
        made = getattr(self.engine, own.CALLS[method])(params)
        own.result(method, made)
        return made

    def add(self, words, folder=None) -> dict:
        return self.call('notes/add', words=words, **({'folder': folder} if folder else {}))['note']

    def words(self, **params) -> list:
        return [note['words'] for note in self.call('notes/list', **params)['notes']]

    def change(self, note, **fields) -> dict:
        return self.call('notes/change', id=note['id'], before=note['words'], **fields)

    def refused(self, method, said, **params):
        with self.assertRaises(InvalidParamsError) as caught:
            self.call(method, **params)
        self.assertIn(said, str(caught.exception))

    def test_a_note_corrected_is_what_the_next_run_is_sent_and_forget_all_leaves_none(self):
        task = self.new_agent(remember('Tests run with make check.'), END)
        self.respond(task['id'], policy.ALLOW_ONCE)
        note, = self.call('notes/list')['notes']
        self.assertEqual({key: note[key] for key in ('words', 'folder', 'author', 'agent', 'contextId', 'runId', 'sessionThere')},
                         {'words': 'Tests run with make check.', 'folder': self.work, 'author': AGENT, 'agent': None,
                          'contextId': task['contextId'], 'runId': task['id'], 'sessionThere': True})
        found = self.change(note, words=' Tests run\nwith ninja test. ')
        self.assertTrue(found['changed'])
        self.assertEqual({key: found['note'][key] for key in ('id', 'words', 'folder', 'author', 'contextId', 'runId',
                                                              'sessionThere')},
                         {'id': note['id'], 'words': 'Tests run with ninja test.', 'folder': self.work, 'author': PERSON,
                          'contextId': None, 'runId': None, 'sessionThere': False})
        self.new_agent(END)
        self.assertIn('Tests run with ninja test.', self.system(-1))
        self.assertNotIn('make check', self.system(-1))
        self.add('For all.')
        self.assertEqual(self.call('notes/forgetAll', all=True), {'forgotten': 2})
        self.assertEqual(self.call('notes/list'), {'notes': [], 'folders': [], 'projects': [], 'everywhere': 0})
        self.new_agent(END)
        self.assertNotIn('Notes kept', self.system(-1))

    def test_a_note_moved_reaches_the_runs_of_its_new_place_and_keeps_who_wrote_it(self):
        beside = self.place('beside')
        self.db.folders.add(beside, trust='trusted', home_confirmed=True)
        self.note('Sizes in cm.', self.work, author=AGENT)
        note, = self.call('notes/list')['notes']

        def readers():
            found = []
            for folder in (True, beside, False):
                self.new_agent(END, folder=folder)
                found.append('Sizes in cm.' in self.system(-1))
            return found
        self.assertEqual(readers(), [True, False, False])
        for folder, wanted in ((None, [True, True, True]), (beside, [False, True, False]), (self.work, [True, False, False])):
            with self.subTest(folder=folder):
                found = self.change(note, folder=folder)
                self.assertEqual((found['changed'], found['note']['folder'], found['note']['author'], found['note']['changed']),
                                 (True, folder, AGENT, note['changed']))
                self.assertEqual(readers(), wanted)

    def test_words_that_may_not_be_are_refused_in_words_and_nothing_is_kept(self):
        note = self.add('One.', self.work)
        for words, said in (('a\u202eb', 'The note holds a hidden character, U+202E. Remove it.'), (' \n ', 'The note is empty.'),
                            ('x' * (CHARACTERS + 1), 'The note has 501 characters, and a note may have 500.')):
            with self.subTest(said=said):
                self.refused('notes/add', said, words=words)
                self.refused('notes/change', said, id=note['id'], before='One.', words=words)
        for folder in (self.elsewhere, self.home, self.work + '/', self.root):
            with self.subTest(folder=folder):
                self.refused('notes/add', 'is not a granted folder.', words='Two.', folder=folder)
                self.refused('notes/change', 'is not a granted folder.', id=note['id'], before='One.', folder=folder)
        self.assertEqual(self.rows(), [('One.', self.work)])
        self.assertEqual(self.add('x' * CHARACTERS)['words'], 'x' * CHARACTERS)

    def test_the_two_hundred_and_first_is_refused_added_or_moved(self):
        for number in range(MOST):
            self.note(f'Of here {number}.', self.work)
            self.note(f'Of all {number}.')
        here = f'There are 200 notes for {self.work} already, the most there may be. Forget one first.'
        everywhere = 'There are 200 notes for every folder already, the most there may be. Forget one first.'
        self.refused('notes/add', here, words='More.', folder=self.work)
        self.refused('notes/add', everywhere, words='More.')
        first = self.call('notes/list', folder=self.work)['notes'][-1]
        self.refused('notes/change', everywhere, id=first['id'], before=first['words'], folder=None)
        self.assertTrue(self.change(first, words='Corrected.')['changed'])  # one that is full may still be corrected
        self.assertEqual(self.call('notes/list')['folders'], [{'folder': self.work, 'count': MOST, 'granted': True}])

    def test_nothing_is_done_to_a_note_that_reads_otherwise_by_now(self):
        note = self.add('One.', self.work)
        self.notes.change(int(note['id']), place(self.work), 'One.', 'Two.', AGENT)
        found = self.change(note, words='Three.')
        self.assertEqual((found['changed'], found['note']['words']), (False, 'Two.'))
        self.assertFalse(self.change(note, folder=None)['changed'])
        self.assertEqual(self.call('notes/forget', id=note['id'], before='One.'), {'forgotten': False})
        self.assertEqual(self.rows(), [('Two.', self.work)])
        self.assertEqual(self.call('notes/forget', id=note['id'], before='Two.'), {'forgotten': True})
        self.assertEqual(self.call('notes/forget', id=note['id'], before='Two.'), {'forgotten': False})
        self.assertEqual(self.change(note, words='Three.'), {'changed': False, 'note': None})

    def test_forget_all_is_of_one_place_and_of_what_was_shown(self):
        beside = self.place('beside')
        self.db.folders.add(beside, home_confirmed=True)
        for words, folder in (('Here.', self.work), ('Here too.', self.work), ('Beside.', beside), ('For all.', None)):
            self.add(words, folder)
        self.assertEqual(self.call('notes/forgetAll', folder=self.work), {'forgotten': 2})
        self.assertEqual(self.words(), ['For all.', 'Beside.'])
        self.assertEqual(self.call('notes/forgetAll', everywhere=True), {'forgotten': 1})
        shown = [{'id': note['id'], 'before': note['words']} for note in self.call('notes/list')['notes']]
        self.add('Saved since.', beside)
        changed = self.add('Shown.', beside)
        shown.append({'id': changed['id'], 'before': 'Shown.'})
        self.change(changed, words='Changed since.')
        self.assertEqual(self.call('notes/forgetAll', folder=beside, shown=shown), {'forgotten': 1})
        self.assertEqual(sorted(self.words()), ['Changed since.', 'Saved since.'])
        for params in ({}, {'folder': beside, 'all': True}, {'everywhere': False}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.call('notes/forgetAll', **params)
        self.assertEqual(len(self.words()), 2)

    def test_the_list_by_place_and_by_words_the_newest_first(self):
        self.note('Tests run with make.', self.work, at=1000.0)
        self.note('Make tea first.', None, at=3000.0)
        self.note('Run nothing at night.', self.work, at=2000.0)
        self.assertEqual(self.words(), ['Make tea first.', 'Run nothing at night.', 'Tests run with make.'])
        self.assertEqual(self.words(folder=self.work), ['Run nothing at night.', 'Tests run with make.'])
        self.assertEqual(self.words(everywhere=True), ['Make tea first.'])
        self.assertEqual(self.words(query='MAKE'), ['Make tea first.', 'Tests run with make.'])
        self.assertEqual(self.words(query='run make', folder=self.work), ['Tests run with make.'])
        found = self.call('notes/list', query='nothing such')
        self.assertEqual(found, {'notes': [], 'folders': [{'folder': self.work, 'count': 2, 'granted': True}], 'projects': [],
                                 'everywhere': 1})
        with self.assertRaises(InvalidParamsError):
            self.call('notes/list', folder=self.work, everywhere=True)

    def test_a_folder_no_longer_granted_keeps_its_notes_and_one_may_be_moved_from_it(self):
        beside = self.place('beside')
        granted = self.db.folders.add(beside, trust='trusted', home_confirmed=True)
        note = self.add('Of beside.', beside)
        self.engine.remove_folder({'id': str(granted['id'])})
        self.assertEqual(self.call('notes/list')['folders'], [{'folder': beside, 'count': 1, 'granted': False}])
        self.new_agent(END)
        self.assertNotIn('Of beside.', self.system(-1))
        self.refused('notes/add', f'{beside} is not a granted folder.', words='More.', folder=beside)
        note = self.change(note, words='Still of beside.')['note']
        self.assertEqual(note['folder'], beside)
        self.assertEqual(self.change(note, folder=self.work)['note']['folder'], self.work)
        self.new_agent(END)
        self.assertIn('Still of beside.', self.system(-1))

    def test_a_session_deleted_leaves_the_note_and_the_list_says_so(self):
        task = self.new_agent(remember('Kept on.'), END)
        self.respond(task['id'], policy.ALLOW_ONCE)
        self.engine.delete_session({'contextId': task['contextId']})
        note, = self.call('notes/list')['notes']
        self.assertEqual((note['words'], note['contextId'], note['sessionThere']), ('Kept on.', task['contextId'], False))

    def test_windows_are_told_of_every_change_whoever_makes_it(self):
        told = {'method': own.NOTES_CHANGED, 'params': {}}
        heard = self.notices()

        def after(work) -> int:
            # The notices of a listener come in the order they were told, on a thread of their own: a fence told after
            # the work parts what the work told from what comes later.
            fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': [f'test.fence.{uuid.uuid4()}']}}
            work()
            self.engine._changed(fence['method'], fence['params'])
            until(lambda: fence in heard)
            count = heard[:heard.index(fence)].count(told)
            del heard[:heard.index(fence) + 1]
            return count
        self.assertEqual(after(lambda: self.add('One.')), 1)
        note, = self.call('notes/list')['notes']
        self.assertEqual(after(lambda: self.change(note, words='Two.')), 1)
        self.assertEqual(after(lambda: self.change(note, words='Three.')), 0)  # nothing done
        self.assertEqual(after(lambda: self.call('notes/list')), 0)
        self.assertEqual(after(lambda: self.call('notes/forget', id=note['id'], before='Two.')), 1)
        self.assertEqual(after(lambda: self.call('notes/forgetAll', all=True)), 0)
        task = self.new_agent(remember('Of an agent.'), END)
        self.assertEqual(after(lambda: self.respond(task['id'], policy.ALLOW_ONCE)), 1)

    def test_who_wrote_it_in_words(self):
        note = {'author': AGENT, 'agent': 'Reviewer', 'made': '2026-12-20T12:00:00Z', 'changed': '2026-12-26T12:00:00Z'}
        self.assertEqual(note_origin_words(note), 'By the agent Reviewer · 2026-12-20 · changed 2026-12-26')
        self.assertEqual(note_origin_words({**note, 'agent': None, 'changed': note['made']}), 'By an agent · 2026-12-20')
        self.assertEqual(note_origin_words({**note, 'author': PERSON, 'changed': note['made']}), 'By you · 2026-12-20')


class NobodyElse(Memory):
    """Rulings 1, 9 and 10: over a real socket, by its true classes."""

    def connection(self, kind, marked) -> Connection:
        self.marked = marked
        try:
            made = Connection.open(self.path, hello('test', '0', kind))
        finally:
            self.marked = False
        self.addCleanup(made.close)
        return made

    def test_no_marked_connection_reads_or_changes_a_note(self):
        self.note(SECRET)
        for kind in ('window', 'command'):
            for method, params in CALLS.items():
                with self.subTest(kind=kind, method=method):
                    with self.assertRaises(EngineError) as caught:
                        self.connection(kind, True).call(method, params, 10)
                    self.assertEqual(type(caught.exception).__name__, 'ClientNotPermittedError')
                    self.assertNotIn('heron', str(caught.exception))
        self.assertEqual(self.rows(), [(SECRET, None)])
        # The person's terminal reads and changes nothing; the window does both.
        terminal, window = self.connection('command', False), self.connection('window', False)
        self.assertEqual(terminal.call('notes/list', {}, 10)['notes'][0]['words'], SECRET)
        for method in ('notes/add', 'notes/change', 'notes/forget', 'notes/forgetAll'):
            with self.subTest(method=method), self.assertRaises(EngineError):
                terminal.call(method, CALLS[method], 10)
        self.assertEqual(self.rows(), [(SECRET, None)])
        self.assertTrue(window.call('notes/change', CALLS['notes/change'], 10)['changed'])

    def test_no_marked_connection_and_no_terminal_is_told_that_a_note_changed(self):
        heard: dict = {}
        for name, kind, marked in (('window', 'window', False), ('command', 'command', False), ('marked', 'window', True)):
            self.marked = marked
            client = EngineClient(Connection.open(self.path, hello('test', '0', kind)), profile=calls_profile(kind))
            self.marked = False
            self.addCleanup(client.close)
            heard[name] = []
            try:
                client.listen_changes(heard[name].append)
            except EngineError:
                continue  # not permitted to listen at all
        self.engine.add_note({'words': SECRET})
        fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': ['test.fence']}}
        self.engine._changed(fence['method'], fence['params'])
        until(lambda: fence in heard['window'] and all(
            fence in found for name, found in heard.items() if name == 'command'), 10)
        self.assertEqual({name: [notice['method'] for notice in found].count(own.NOTES_CHANGED) for name, found in heard.items()},
                         {'window': 1, 'command': 0, 'marked': 0})

    def test_no_mcp_client_has_a_way_to_a_note(self):
        self.note(SECRET, self.work)
        client = self.client()
        self.assertFalse([name for name in self.names(client) if 'note' in name or 'memory' in name])
        for method, params in CALLS.items():
            for name, answer in (('method', client.call(method, params)), ('tool', client.tool(method, params)),
                                 ('named', client.tool(own.CALLS[method], params))):
                with self.subTest(method=method, by=name):
                    self.assertTrue('error' in answer or answer['result'].get('isError'), answer)
                    self.assertNotIn('heron', json.dumps(answer))
        self.assertEqual(self.rows(), [(SECRET, self.work)])


class FirstClientTests(NobodyElse, test_mcp_agent_runs.Case):
    FORM = FIRST


class SecondClientTests(NobodyElse, test_mcp_agent_runs.Case):
    FORM = SECOND


class CommandTests(HistoryCase):
    """`tureen memory list`, of a daemon's own process."""

    def setUp(self):
        super().setUp()
        self.client().add_folder({'path': self.folder, 'trust': 'ask'})
        self.path = self.client().list_folders()['folders'][0]['path']

    def test_the_notes_grouped_as_the_page_groups_them(self):
        client = self.client()
        self.assertEqual(self.tureen('memory', 'list'), (statuses.OK, '', 'tureen: No note is kept.\n'))
        client.add_note({'words': 'Of the folder.', 'folder': self.path})
        client.add_note({'words': 'For all.'})
        client.add_note({'words': 'For all too.'})
        day = client.list_notes()['notes'][0]['made'][:4]
        status, out, err = self.tureen('memory', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = [line.split('\t') for line in out.splitlines()]
        self.assertEqual([line[:2] for line in lines],
                         [[self.path, 'Of the folder.'], ['Everywhere', 'For all too.'], ['Everywhere', 'For all.']])
        self.assertTrue(all(line[2].startswith(f'By you · {day}-') for line in lines), lines)
        self.assertEqual([line.split('\t')[1] for line in self.tureen('memory', 'list', '--folder', self.folder)[1].splitlines()],
                         ['Of the folder.'])
        self.assertEqual(len(self.tureen('memory', 'list', '--everywhere')[1].splitlines()), 2)
        self.assertEqual(self.tureen('memory', 'list', '--folder', self.base),
                         (statuses.OK, '', f'tureen: No note is kept for {self.base}.\n'))
        self.assertEqual(self.tureen('memory', 'list', '--folder', self.folder, '--everywhere')[0], statuses.USAGE)
        for argv, params in (((), {}), (('--everywhere',), {'everywhere': True}), (('--folder', self.folder), {'folder': self.path})):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('memory', 'list', *argv, '--json')
                self.assertEqual((status, err, json.loads(out)), (statuses.OK, '', client.list_notes(params)))

    def test_a_project_s_notes_are_under_its_name_and_not_under_everywhere(self):
        """WP-438."""
        client = self.client()
        named, old = (client.put_project({'name': name})['project']['id'] for name in ('<b>Heron</b>', 'Everywhere'))
        for words, place_of_it in (('For all.', {}), ('Of Heron.', {'projectId': named}), ('Of the old.', {'projectId': old}),
                                   ('Of the folder.', {'folder': self.path})):
            client.add_note({'words': words, **place_of_it})
        client.put_project({'id': old, 'archived': True})
        self.assertEqual([line.split('\t')[:2] for line in self.tureen('memory', 'list')[1].splitlines()], [
            [self.path, 'Of the folder.'], ['Project: <b>Heron</b>', 'Of Heron.'],
            ['Project: Everywhere (archived)', 'Of the old.'], ['Everywhere', 'For all.']])
        self.assertEqual([line.split('\t')[1] for line in self.tureen('memory', 'list', '--everywhere')[1].splitlines()], ['For all.'])
        self.assertIn('\nProject: <b>Heron</b>\n', '\n' + self.tureen('memory', 'list', out=Terminal())[1])

    def test_on_a_terminal_the_words_are_whole_under_their_place(self):
        client, long = self.client(), 'word ' * 60 + 'end.'
        client.add_note({'words': long, 'folder': self.path})
        client.remove_folder({'id': client.list_folders()['folders'][0]['id']})
        with patch.dict('os.environ', {'COLUMNS': '60'}):
            status, out, _err = self.tureen('memory', 'list', out=Terminal())
        self.assertEqual(status, statuses.OK)
        self.assertEqual(out.splitlines()[0], self.path)
        said = ' '.join(out.split())
        self.assertIn('This folder is no longer granted. Its notes are kept and are sent to no agent.', said)
        self.assertIn(long, said)
        self.assertIn('By you · ', said)

    def test_a_command_an_agent_runs_is_refused_whatever_it_asks(self):
        self.client().add_note({'words': SECRET})
        for argv in ((), ('--json',), ('--everywhere',)):
            with self.subTest(argv=argv):
                found = self.client().connection.call('test/command', {'version': '0.0-test', 'argv': ['memory', 'list', *argv]}, 60)
                self.assertEqual((found['status'], found['out'], found['err']),
                                 (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))


if __name__ == '__main__':
    unittest.main()
