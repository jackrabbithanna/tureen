"""A project's approval rules without a card (step 23, WP-439), below the window: `rules/addNever`, which can only refuse, by what it
writes, what it refuses to write and what a run then does; and the words for a change to a project's folders, each count beside
what a run of a scripted model then does in those folders. No display."""
import json
import os
import subprocess

from src.engine import own
from src.engine import records as rec
from src.engine.errors import InvalidParamsError, ProjectNotFoundError, ProjectRefusedError
from src.rule_words import change_words, folder_lines
from src.tools.commands import NEVER_CHARACTERS, NEVER_WORDS
from src.agent.request import send_params
from engine_kind import until
from test_agent_loop import TARGET
from test_chat_run import answering, call, done, piece
from test_project_rules import ASKED, END, LINE, RAN, REFUSED, WORDS, RuleCase, fetch, shell, visit

STOPS = '{}: 1 command this project allows stops there.'
AGAIN = '{}: 1 command this project allows holds there again.'
NARROWS = '{}: 1 command this project allows holds only in the project’s folders inside it.'
NOWHERE = '1 command this project allows holds nowhere until a folder is put back.'


class NeverCase(RuleCase):
    def setUp(self):
        super().setUp()
        self.heron = self.project('Heron', self.a)

    def never(self, project=None, **given) -> dict:
        found = self.engine.add_never({'project': project or self.heron, 'from': given})
        own.result('rules/addNever', found)
        return found

    def every(self) -> list:
        """Each rule there is, for everywhere and of every project."""
        return [*self.db.rules.rules(), *self.db.rules.of_projects()]

    def allowances(self) -> list:
        return [rule for rule in self.every() if rule['effect'] == 'allow']


class AddNeverTests(NeverCase):
    def test_a_never_is_made_of_an_allowance_for_everywhere_of_each_kind(self):
        server = self.db.servers.add({'name': 'docs', 'transport': 'stdio', 'command': 'not-run'})['id']
        self.db.hosts.add_host('other', 'Other', 'http://localhost:9', False, 'ollama')
        for named in (dict(kind='tool', tool='kit_network'), dict(kind='tool', tool='kit_paid', host_id='other', model='m'),
                      dict(kind='mcp_tool', tool='look.up', server_id=server), dict(kind='command', prefix=['npm', 'a b']),
                      dict(kind='site', tool='kit_site', site='example.org')):
            with self.subTest(named=named):
                everywhere = self.db.rules.add(**named)
                kept, heard = self.allowances(), self.notices()
                found = self.never(rule=str(everywhere))
                self.assertFalse(found['replaced'])
                made = self.db.rules.get(int(found['rule']['id']))
                self.assertEqual({**made, **named}, made)
                self.assertEqual((made['effect'], made['project_id'], made['profile'], made['folders'], made['added_by']),
                                 ('deny', self.heron, '', None, 'preferences'))
                self.assertEqual(found['rule'], own.rule(made))
                self.assertEqual(self.allowances(), kept)
                until(lambda: {'rules': [found['rule']['id']]} in [each['params'] for each in heard
                                                                  if each['method'] == own.SETTINGS_CHANGED])
                # Once more it is the same row.
                self.assertEqual(self.never(rule=str(everywhere)), found)
        self.assertEqual(len(self.db.rules.of_projects()), 5)

    def test_it_refuses_there_alone(self):
        other = self.project('Egret', self.a)
        for named, reply in ((dict(kind='command', prefix=WORDS), shell()), (dict(kind='tool', tool='kit_network'), fetch()),
                             (dict(kind='site', tool='kit_site', site='example.org'), visit())):
            with self.subTest(kind=named['kind']):
                rule = self.db.rules.add(**named)
                self.assertEqual(self.came(self.heron, reply=reply), RAN)
                self.never(rule=str(rule))
                self.assertEqual([self.came(each, reply=reply) for each in (self.heron, other, None)], [REFUSED, RAN, RAN])
        self.assertEqual(self.came(self.heron, self.b), REFUSED)  # in any folder

    def test_over_the_project_s_allowance_it_is_one_row_and_counts_from_the_next_call_of_a_run_that_works(self):
        other = self.project('Egret', self.a)
        self.allows()
        kept = [self.allows(self.heron, [self.a]), self.allows(other, [self.a])]
        found: list = []

        def then(*chunks):
            def reply(kwargs):
                found.append(self.never(command=WORDS))
                yield from answering(*chunks)(kwargs)
            return reply
        self.script += [answering(*shell()), then(*shell()), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, folder=self.a, tools=['shell'], project_id=self.heron))
        self.assertEqual(self.reach(task['id'], *rec.WAITING, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual([one[1] for one in self.ended(task['id'])], ['ok', 'refused'])
        self.assertEqual((found[0]['replaced'], found[0]['rule']['id'], 'folders' in found[0]['rule']), (True, str(kept[0]), False))
        self.assertEqual((self.kept(self.heron), self.kept(other)), ([('command', 'deny', None)], [('command', 'allow', [self.a])]))
        self.assertEqual([self.came(each) for each in (self.heron, other, None)], [REFUSED, RAN, RAN])
        self.assertFalse(self.never(command=WORDS)['replaced'])

    def test_what_it_refuses_writes_nothing_and_no_call_makes_an_allowance(self):
        archived, other = self.project('Old', self.a), self.project('Egret', self.a)
        self.engine.put_project({'id': archived, 'archived': True})
        rule, never = self.allows(), self.db.rules.add('tool', 'deny', tool='kit_network')
        clients = self.db.rules.add('tool', tool='kit_site', profile='mcp')
        theirs, mine = self.allows(other, [self.a]), self.db.rules.add('tool', tool='kit_paid', project_id=self.heron)
        kept = self.every()
        for given, error, reason in (
                *(({'rule': str(each)}, ProjectRefusedError, 'rule') for each in (never, clients, theirs, mine)),
                ({'rule': '999'}, ProjectRefusedError, 'unknown'),
                *(({'command': words}, ProjectRefusedError, 'command') for words in (
                    [], [''], ['make', ''], ['X=1', 'make'], ['if'], ['a\0'], ['make', 'a\nb'], ['a\r'])),
                *((given, InvalidParamsError, None) for given in (
                    {}, {'command': 'make'}, {'command': [1]}, {'command': None}, {'rule': rule}, {'rule': '0'},
                    {'rule': str(rule), 'command': ['make']}, {'rule': str(rule), 'effect': 'allow'},
                    {'command': ['make'], 'folders': [self.a]}, {'command': ['a'] * (NEVER_WORDS + 1)},
                    {'command': ['make', 'a' * (NEVER_CHARACTERS + 1)]}))):
            with self.subTest(given=given), self.assertRaises(error) as raised:
                self.never(**given)
            if reason is not None:
                self.assertEqual(raised.exception.data, {'field': 'from', 'reason': reason})
            self.assertEqual(self.every(), kept)
        for params in ({'project': self.heron, 'from': {'rule': str(rule)}, 'effect': 'allow'}, {'from': {'rule': str(rule)}},
                       {'project': None, 'from': {'rule': str(rule)}}, {'project': self.heron}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.add_never(params)
        for project, error in (('gone', ProjectNotFoundError), (archived, ProjectRefusedError)):
            for given in ({'rule': str(rule)}, {'command': ['make']}):
                with self.subTest(project=project, given=given), self.assertRaises(error):
                    self.never(project, **given)
        self.assertEqual(self.every(), kept)
        # And what it takes leaves every allowance as it was, but the project's own that it replaced.
        self.never(rule=str(rule))
        self.never(command=['rm', '$HOME', '&&'])  # as words, none of them a sign
        self.assertEqual(self.allowances(), [each for each in kept if each['effect'] == 'allow'])

    def test_the_bounds_are_the_ones_the_window_goes_by(self):
        most = own.DEFS['rules/addNever#params']['properties']['from']['oneOf'][1]['properties']['command']
        self.assertEqual((most['maxItems'], most['items']['maxLength']), (NEVER_WORDS, NEVER_CHARACTERS))
        words = ['a' * NEVER_CHARACTERS] * NEVER_WORDS
        self.assertEqual(self.never(command=words)['rule']['prefix'], words)

    def test_words_no_card_offers_refuse_the_command_however_it_is_run(self):
        kept = os.path.join(self.a, 'x')
        with open(kept, 'w', encoding='utf-8') as stream:
            stream.write('kept')
        lines = ('rm x', '/bin/rm x', 'env rm x', "sh -c 'rm x'")
        self.assertEqual([self.came(self.heron, reply=shell(line)) for line in lines], [ASKED] * 4)
        self.never(command=['rm'])
        self.assertEqual([self.came(self.heron, reply=shell(line)) for line in lines], [REFUSED] * 4)
        self.assertEqual(self.came(reply=shell('rm x')), ASKED)
        self.assertEqual((self.started, os.path.exists(kept)), ([], True))

    def test_a_never_for_git_as_a_command_leaves_the_git_tool_as_it_was(self):
        environ = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': self.home, 'GIT_CONFIG_GLOBAL': '/dev/null',
                   'GIT_CONFIG_NOSYSTEM': '1'}
        for args in (('init', '-q', '-b', 'main'), ('config', 'user.name', 'Test'), ('config', 'user.email', 'test@example.invalid'),
                     ('commit', '-q', '--allow-empty', '-m', 'first')):
            subprocess.run(['git', *args], cwd=self.a, env=environ, stdin=subprocess.DEVNULL, check=True, timeout=30)
        folder, = [each for each in self.engine.list_folders()['folders'] if each['path'] == self.a]
        self.engine.update_folder({'id': folder['id'], 'repositories': 'rescan', 'trust': 'ask'})

        def came(**arguments):
            return self.came(self.heron, tools=['git', 'shell'], reply=[piece(calls=[call('git', **arguments)]), done()])
        stash = {'operation': 'stash', 'action': 'push'}
        self.assertEqual(came(**stash), ASKED)
        self.never(command=['git', 'stash'])
        self.never(command=['git'])
        self.assertEqual(came(**stash), ASKED)
        self.assertEqual(self.came(self.heron, reply=shell('git status')), REFUSED)
        self.db.rules.add('tool', 'deny', tool='git', project_id=self.heron)  # what the tool goes by
        self.assertEqual(came(**stash), REFUSED)

    def test_every_project_s_rules_are_listed_apart_from_those_for_everywhere(self):
        other = self.project('Egret', self.b)
        everywhere, ours = self.allows(), self.allows(self.heron, [self.a, self.b])
        tool = self.db.rules.add('tool', 'deny', tool='kit_network', project_id=other)

        def ids(**params):
            found = self.engine.list_rules(params)
            own.result('rules/list', found)
            return [(rule['id'], rule['projectId']) for rule in found['rules']]
        self.assertEqual(ids(ofProjects=True), [(str(ours), self.heron), (str(tool), other)])
        self.assertEqual(ids(ofProjects=True, kind='tool'), [(str(tool), other)])
        self.assertEqual((ids(ofProjects=True, profile='mcp'), ids(ofProjects=False), ids()),
                         ([], [(str(everywhere), None)], [(str(everywhere), None)]))
        with self.assertRaises(InvalidParamsError):
            self.engine.list_rules({'ofProjects': True, 'project': other})


class FolderWordsTests(NeverCase):
    """What is said of a change to a project's folders, beside what the match then does."""

    def rules(self) -> list:
        return self.engine.list_rules({'project': self.heron, 'kind': 'command'})['rules']

    def changed(self, *folders) -> str:
        """The words for the change, as it is made."""
        had = self.engine.get_project({'id': self.heron})
        now = [path for path in (had['folder'], *had['folders']) if path is not None]
        said = change_words(self.rules(), now, list(folders))
        self.folders_of(self.heron, *folders)
        return said

    def test_each_change_says_what_runs_then_do(self):
        self.allows(self.heron, [self.a])
        self.db.rules.add('command', 'deny', prefix=['true'], project_id=self.heron)  # a Never holds through all of it
        self.db.rules.add('tool', tool='kit_site', project_id=self.heron)
        self.assertEqual([self.came(self.heron, folder) for folder in (self.a, self.b)], [RAN, ASKED])
        for folders, said, came in (
                ((self.a, self.b), '', [RAN, ASKED]),  # added: it does not hold there
                ((self.b,), STOPS.format(self.a), [ASKED, ASKED]),
                ((self.b, self.a), AGAIN.format(self.a), [RAN, ASKED]),
                ((self.a,), '', [RAN, ASKED]),
                ((), NOWHERE, [ASKED, ASKED]),
                ((self.b,), '', [ASKED, ASKED]),
                ((), '', [ASKED, ASKED]),
                ((self.a,), AGAIN.format(self.a), [RAN, ASKED])):
            with self.subTest(folders=folders):
                self.assertEqual(self.changed(*folders), said)
                self.assertEqual([self.came(self.heron, folder) for folder in (self.a, self.b)], came)

    def test_the_folder_that_holds_it_and_one_inside_it(self):
        middle = os.path.join(self.a, 'middle')
        inner = os.path.join(middle, 'in')
        for folder in (middle, inner):
            os.mkdir(folder)
            self.scripted(folder)
        self.folders_of(self.heron, middle)
        self.allows(self.heron, [middle])
        for folders, said, came in (
                ((inner,), NARROWS.format(middle), [ASKED, RAN]),
                ((middle, inner), AGAIN.format(middle), [RAN, RAN]),
                ((self.a,), '', [RAN, RAN]),  # the one that holds it: neither wider nor narrower
                ((inner, self.b), NARROWS.format(middle), [ASKED, RAN]),
                ((self.b,), STOPS.format(inner), [ASKED, ASKED])):
            with self.subTest(folders=folders):
                self.assertEqual(self.changed(*folders), said)
                self.assertEqual([self.came(self.heron, folder) for folder in (middle, inner)], came)

    def test_the_counts_are_of_the_commands_that_change(self):
        for number, folders in enumerate(([self.a], [self.a, self.b], [self.b])):
            self.db.rules.add('command', prefix=[f'./{number}.sh'], project_id=self.heron, folders=folders)

        def holding(folder):
            return sum(bool(self.db.rules.matching('agent', command=[f'./{number}.sh'], project_id=self.heron, folder=folder))
                       for number in range(3))
        self.folders_of(self.heron, self.a, self.b)
        self.assertEqual((holding(self.a), holding(self.b)), (2, 2))
        self.assertEqual(self.changed(self.b), f'{self.a}: 2 commands this project allows stop there.')
        self.assertEqual((holding(self.a), holding(self.b)), (0, 2))
        self.assertEqual(self.changed(self.a), f'{self.b}: 2 commands this project allows stop there.\n'
                                               f'{self.a}: 2 commands this project allows hold there again.')
        self.assertEqual((holding(self.a), holding(self.b)), (2, 0))
        self.assertEqual(self.changed(), NOWHERE.replace('1 command', '2 commands').replace('holds', 'hold'))
        self.assertEqual((holding(self.a), holding(self.b)), (0, 0))

    def test_a_rule_says_where_it_holds_and_which_folder_is_the_project_s_no_more(self):
        rule = self.allows(self.heron, [self.a, self.b])
        gone = f'{self.b}: No longer a folder of the project'
        nowhere = 'Holds nowhere: none of its folders is a folder of the project now.'
        for folders, said in (((self.a, self.b), [f'Holds in {self.a}', f'Holds in {self.b}']), ((self.a,), [f'Holds in {self.a}', gone]),
                              ((), [nowhere, gone.replace(self.b, self.a), gone])):
            self.folders_of(self.heron, *folders)
            with self.subTest(folders=folders):
                self.assertEqual(folder_lines(self.rules()[0]), said)
        with self.db._get_conn() as conn:  # a row that keeps no folder at all
            conn.execute('UPDATE approval_rules SET folders=? WHERE id=?', (json.dumps([1]), rule))
            conn.commit()
        self.assertEqual(folder_lines(self.rules()[0]), [nowhere])
        self.never(command=[LINE])
        self.assertEqual(folder_lines(self.rules()[0]), [])


if __name__ == '__main__':
    import unittest
    unittest.main()
