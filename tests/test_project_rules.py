"""A project's approval rules (step 23, WP-439), below the window: what the table refuses and how one made before is changed; which
rules reach a call; and, through runs of a scripted model that run a harmless script in folders the test made, the eight things
that always hold and each change to a project's folders. Then what a question keeps and an answer writes, a sub-agent's and a
recipe's calls, a run an outside MCP client started, the plan's own tool, a deletion, the settings file and an import, and
`rules/list`. And what of them reaches the other kinds of run (WP-439's review): an outside client's own call, a command's, a
chat's search, an outside server's tool and its resources. No display."""
import json
import os
import shutil
import sqlite3
import unittest
import uuid
from unittest.mock import patch

import test_host_search
import test_mcp_agent_runs
import test_read_resource
from src import rule_store, settings_file
from src.agent import plan as plans
from src.agent.loop import AgentKind
from src.agent.request import send_params
from src.engine import own
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import EngineError, InvalidParamsError
from src.rule_store import holds_in, verdict
from src.search_reader import SCHEMA_VERSION
from src.settings_policy import ASKING
from src.tools import commands, policy
from src.tools.commands import parse
from src.tools.executor import IN_PROJECT
from src.tools.policy import (ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_PROJECT, ALLOW_RUN, ALLOW_SITE, ALLOW_SITE_PROJECT, REJECT_ALWAYS,
                              REJECT_ONCE, REJECT_PROJECT)
from engine_kind import until
from test_agent_loop import TARGET
from test_agent_plan import FIRST, planning
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_new_agent import BY_RULE, NewAgentCase
from test_recipe_agent import Case as RecipeAgentCase, for_agent
from test_skill_calls import SkillCase
from test_tool_run import ToolCase, in_process
from test_upgrade import UpgradeCase, before_rules

LINE = './ok.sh'
WORDS = [LINE]
MARKUP = '<b>Heron</b> & Co'
END = [piece('Done.'), done()]
NEVER, ONCE, EVERY_TIME = ASKING
PLAIN = [ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS]
BOTH = [ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_PROJECT, REJECT_ONCE, REJECT_ALWAYS, REJECT_PROJECT]
RAN, REFUSED, ASKED = 'ran', 'refused', 'asked'
KIT_CALLS = {'kit_network': {'url': 'https://example.org/'}, 'kit_read': {'key': 'a'}}


def shell(line=LINE) -> list:
    return [piece(calls=[call('shell', command=line)]), done()]


def visit() -> list:
    return [piece(calls=[call('kit_site', url='https://example.org/')]), done()]


def fetch() -> list:
    return [piece(calls=[call('kit_network', url='https://example.org/')]), done()]


def tearDownModule():
    test_read_resource.tearDownModule()  # no outside server's process is left


class StoreCase(UpgradeCase):
    def filled(self):
        """A store with two projects, `/p/a` and `/p/b` the first's folders and `/q` the second's; a host and a server."""
        db = self.open()
        self.one, self.two = (db.projects.put(fields)[0]['id'] for fields in (
            {'name': 'One', 'folder': '/p/a', 'folders': ['/p/b']}, {'name': 'Two', 'folder': '/q'}))
        self.server = db.servers.add({'name': 'docs', 'transport': 'stdio', 'command': 'docs-server'})['id']
        self.host = 'h'
        db.hosts.add_host(self.host, 'Here', 'http://localhost:11434', False, 'ollama')
        return db

    def of_each_kind(self) -> list:
        return [dict(kind='tool', tool='kit'), dict(kind='tool', tool='draw', host_id=self.host, model='m'),
                dict(kind='mcp_tool', tool='read', server_id=self.server), dict(kind='command', prefix=['make', 'check']),
                dict(kind='site', tool='fetch', site='example.org')]


class TableTests(StoreCase):
    def test_a_database_of_version_59_keeps_each_rule_as_it_was(self):
        db = self.filled()
        for number, named in enumerate(self.of_each_kind()):
            for profile, effect in (('', 'allow'), ('mcp', 'deny')):
                db.rules.add(effect=effect, profile=profile, added_ref='run', added_profile='tab', at=1000.0 + number, **named)
        gone = db.rules.add('tool', tool='gone')
        db.rules.mark_used([1, 4, 7], at=2000.0)
        db.rules.remove(gone)
        kept = db.rules.rules()
        with db._get_conn() as conn:
            before_rules(conn)
            conn.execute('PRAGMA user_version=59')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (59, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        self.assertEqual((upgraded.rules.rules(), len(kept)), (kept, 10))
        self.assertEqual([(rule['last_used_at'], rule['project_id'], rule['folders']) for rule in kept if rule['id'] in (1, 4, 7)],
                         [(2000.0, None, None)] * 3)
        # The key holds as before for everywhere, and lets a project have the same rule.
        self.assertEqual(upgraded.rules.add('tool', tool='kit'), 1)
        self.assertNotIn(upgraded.rules.add('tool', tool='kit', project_id=self.one), [rule['id'] for rule in kept])
        with upgraded._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_the_table_refuses_each_row_that_would_allow_what_was_not_said(self):
        db = self.filled()

        def row(kind='command', effect='allow', profile='', project=None, folders=None):
            with db._get_conn() as conn:
                try:
                    conn.execute('''INSERT INTO approval_rules(kind, effect, profile, tool, prefix, added_by, added_at, project_id,
                                    folders) VALUES (?, ?, ?, ?, ?, 'approval', 1, ?, ?)''', (
                        kind, effect, profile, 't' if kind == 'tool' else None, '["x"]' if kind == 'command' else None, project,
                        folders))
                finally:
                    conn.rollback()
        some = '["/p/a"]'
        for given in (dict(project=self.one, folders=some), dict(project=self.one, effect='deny'),
                      dict(project=self.one, kind='tool'), dict(), dict(profile='mcp')):
            with self.subTest(good=given):
                row(**given)
        for given in (dict(project=self.one, profile='mcp', folders=some), dict(project=self.one, profile='mcp', kind='tool'),
                      dict(project=self.one), dict(project=self.one, folders='[]'), dict(project=self.one, folders='{}'),
                      dict(project=self.one, folders='"/p/a"'), dict(project=self.one, folders='not json'),
                      dict(project=self.one, folders=''), dict(project=self.one, effect='deny', folders=some),
                      dict(project=self.one, kind='tool', folders=some), dict(folders=some), dict(kind='tool', folders=some),
                      dict(project='none', folders=some), dict(project='none', kind='tool')):
            with self.subTest(refused=given), self.assertRaises(sqlite3.IntegrityError):
                row(**given)
        rule = db.rules.add('command', prefix=['x'], project_id=self.one, folders=['/p/a'])
        with db._get_conn() as conn:
            for change in ('project_id=NULL', 'folders=NULL', "folders='[]'", "effect='deny'", "profile='mcp'"):
                with self.subTest(change=change), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(f'UPDATE approval_rules SET {change} WHERE id=?', (rule,))
        self.assertEqual(db.rules.get(rule)['folders'], ['/p/a'])

    def test_what_add_refuses_writes_nothing(self):
        db = self.filled()
        command = dict(kind='command', prefix=['x'])
        for given in (dict(command, project_id=self.one), dict(command, project_id=self.one, folders=[]),
                      dict(command, project_id=self.one, folders='/p/a'), dict(command, project_id=self.one, folders=['a']),
                      dict(command, project_id=self.one, folders=[None]), dict(command, folders=['/p/a']),
                      dict(command, effect='deny', project_id=self.one, folders=['/p/a']),
                      dict(command, project_id=self.one, folders=['/p/a'], profile='mcp'),
                      dict(command, project_id='', folders=['/p/a']), dict(kind='tool', tool='t', project_id=self.one, folders=['/p/a']),
                      dict(kind='tool', tool='t', project_id=self.one, profile='mcp')):
            with self.subTest(given=given), self.assertRaises(ValueError):
                db.rules.add(**given)
        with self.assertRaises(KeyError):
            db.rules.add('tool', tool='t', project_id='none')
        self.assertEqual((db.rules.rules(), db.rules.rules(project_id=self.one), db.rules.in_projects()), ([], [], 0))

    def test_an_allowance_given_again_has_the_folders_of_both_and_a_never_stays_one(self):
        db, told = self.filled(), []
        self.addCleanup(db.settings.subscribe(told.append))

        def give(effect='allow', folders=None, **more):
            return db.rules.add('command', effect, prefix=['x'], project_id=self.one, folders=folders, **more)
        everywhere = db.rules.add('command', prefix=['x'])
        rule = give(folders=['/p/a'], added_ref='first', at=5.0)
        self.assertEqual([give(folders=['/p/a']), give(folders=['/p/b', '/p/a'], added_ref='second', at=9.0)], [rule] * 2)
        found = db.rules.get(rule)
        self.assertEqual((found['folders'], found['added_ref'], found['added_at']), (['/p/a', '/p/b'], 'first', 5.0))
        self.assertEqual(len(told), 3)  # each that wrote: not the one that gave what was there
        self.assertEqual(give('deny'), rule)
        self.assertEqual((db.rules.get(rule)['effect'], db.rules.get(rule)['folders'], db.rules.get(rule)['holds_in']), ('deny', None, None))
        self.assertEqual(give(folders=['/p/a'], keep_deny=True), rule)
        self.assertEqual(db.rules.get(rule)['effect'], 'deny')
        self.assertEqual(db.rules.get(everywhere)['effect'], 'allow')  # untouched by any of it
        db.rules.add('command', 'deny', prefix=['x'])
        self.assertEqual(give(folders=['/p/b']), rule)
        self.assertEqual((db.rules.get(rule)['effect'], db.rules.get(rule)['folders'], db.rules.get(everywhere)['effect']),
                         ('allow', ['/p/b'], 'deny'))


class MatchTests(StoreCase):
    def test_the_same_rule_stands_for_two_projects_and_for_everywhere_each_one_row(self):
        db = self.filled()
        for named in self.of_each_kind():
            facts = {('command' if key == 'prefix' else key): value for key, value in named.items() if key != 'kind'}
            command = named['kind'] == 'command'
            with self.subTest(kind=named['kind'], host=named.get('host_id')):
                everywhere = db.rules.add(**named)
                allowed = db.rules.add(project_id=self.one, folders=['/p/a'] if command else None, **named)
                denied = db.rules.add(effect='deny', project_id=self.two, **named)
                self.assertEqual(len({everywhere, allowed, denied}), 3)

                def matching(profile='tab', **more):
                    found = db.rules.matching(profile, **facts, **more)
                    return [rule['id'] for rule in found], verdict(found)
                self.assertEqual(matching(), ([everywhere], 'allow'))
                self.assertEqual(matching(project_id=self.one, folder='/p/a'), ([everywhere, allowed], 'allow'))
                self.assertEqual(matching(project_id=self.two, folder='/q'), ([everywhere, denied], 'deny'))
                self.assertEqual(matching(project_id=self.two), ([everywhere, denied], 'deny'))  # a Never, with no folder
                self.assertEqual(matching(project_id='none', folder='/p/a'), ([everywhere], 'allow'))
                for own_denies in (False, True):
                    self.assertEqual(matching('mcp', project_id=self.two, folder='/q', own_denies=own_denies), ([], None))
                db.rules.add(effect='deny', **named)
                self.assertEqual(matching(project_id=self.one, folder='/p/a'), ([everywhere, allowed], 'deny'))
        self.assertEqual([len(db.rules.rules(project_id=each)) for each in (None, self.one, self.two)], [5, 5, 5])
        self.assertEqual(db.rules.in_projects(), 10)

    def test_where_a_command_s_allowance_holds(self):
        for given, have, found in (
                (['/p/a'], ['/p/a', '/p/b'], ['/p/a']), (['/p/a'], ['/p'], ['/p/a']), (['/p'], ['/p/a'], ['/p/a']),
                (['/p/a'], ['/p/ab'], []), (['/p/a'], [], []), (['/'], ['/p'], ['/p']), (['/p/a', '/p/b'], ['/p/b'], ['/p/b']),
                (['/p'], ['/p/a', '/p/b'], ['/p/a', '/p/b'])):
            with self.subTest(given=given, have=have):
                self.assertEqual(holds_in(given, have), found)
        db = self.filled()
        rule = db.rules.add('command', prefix=['x'], project_id=self.one, folders=['/p/a'])

        def at(folder):
            return [each['id'] for each in db.rules.matching('tab', command=['x', 'y'], project_id=self.one, folder=folder)]
        self.assertEqual([at(folder) for folder in ('/p/a', '/p/a/in', '/p/b', '/p/ab', '/p', '/', None, '', 'p/a')],
                         [[rule], [rule], [], [], [], [], [], [], []])

    def test_a_row_that_keeps_what_is_no_folder_holds_nowhere_is_listed_and_is_logged_once(self):
        db = self.filled()
        rule_store._said.clear()  # what another test of the process logged, of a rule of the same number, is not this one's

        def written(kept):
            with db._get_conn() as conn:
                made = conn.execute("INSERT INTO approval_rules(kind, effect, prefix, added_by, added_at, project_id, folders) VALUES "
                                    "('command', 'allow', ?, 'approval', 1, ?, ?)", (json.dumps([kept]), self.one, kept)).lastrowid
                conn.commit()
            return made
        for kept, left in (('[1]', []), ('["p/a"]', []), ('[null, ["/p/a"], {"/p/a": 1}, ""]', []), ('[1, "/p/a"]', ['/p/a'])):
            with self.subTest(kept=kept):
                with self.assertLogs('src.rule_store', 'WARNING') as logged:
                    rule = written(kept)
                    for _again in range(2):
                        found, = [row for row in db.rules.rules(project_id=self.one) if row['id'] == rule]
                        self.assertEqual((found['folders'], found['holds_in']), (left, left))
                        self.assertEqual([[row['id'] for row in db.rules.matching('tab', command=[kept], project_id=self.one,
                                                                                  folder=folder)] for folder in ('/p/a', '/p/b', '/')],
                                         [[rule] if left else [], [], []])
                self.assertEqual(len(logged.output), 1)
                made, = own.result('rules/list', {'rules': [own.rule(found)]})['rules']
                self.assertEqual((made['folders'], made['holdsIn']), (left, left))
                # Given again, it is a rule as any other.
                self.assertEqual(db.rules.add('command', prefix=[kept], project_id=self.one, folders=['/p/b']), rule)
                self.assertEqual(db.rules.get(rule)['folders'], [*left, '/p/b'])

    def test_a_line_that_changes_its_folder_as_it_goes_is_told(self):
        for line, moves in (('make && ./x', False), ('cd ../b && ./x', True), ('./x; pushd /b; ./x', True), ('cd b', False),
                            ('command cd /b && ./x', True), ('echo cd && ./x', False), ('(cd /b; ./x)', True)):
            with self.subTest(line=line):
                self.assertEqual(commands.moves(parse(line)), moves)


class RuleCase(NewAgentCase):
    """Runs with the folders `work` (`a`) and `elsewhere` (`b`), both granted, each with a script that does nothing; every command
    is asked about each time, but by a rule."""
    notices = SkillCase.notices

    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)
        self.a, self.b = self.work, self.elsewhere
        self.db.folders.add(self.b, trust='trusted')
        for folder in (self.a, self.b):
            self.scripted(folder)
        for key in ('approval.execute', 'approval.network'):
            self.db.settings.set(key, EVERY_TIME)

    @staticmethod
    def scripted(folder):
        path = os.path.join(folder, 'ok.sh')
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write('#!/bin/sh\ntrue\n')
        os.chmod(path, 0o755)

    def project(self, name='Heron', *folders) -> str:
        return self.db.projects.put({'name': name, 'folder': folders[0] if folders else None, 'folders': list(folders[1:])})[0]['id']

    def folders_of(self, project, *folders):
        self.engine.put_project({'id': project, 'folder': folders[0] if folders else None, 'folders': list(folders[1:])})

    def allows(self, project=None, folders=(), effect='allow') -> int:
        return self.db.rules.add('command', effect, prefix=WORDS, project_id=project, folders=list(folders) or None)

    def came(self, project=None, folder=True, reply=None, **fields) -> str:
        """What came of the command in a run of a session of `project`: `ran`, `refused` or `asked`, which is then answered no."""
        if project is not None:
            fields['project_id'] = project
        fields.setdefault('tools', ['shell', 'kit_site', 'kit_network'])
        task = self.new_agent(reply or shell(), END, folder=folder, **fields)
        self.last = task
        if task['status']['state'] == rec.AUTH_REQUIRED:
            self.respond(task['id'], REJECT_ONCE)
            return ASKED
        self.assertEqual(task['status']['state'], rec.COMPLETED, (task['status'], self.results(task['id'])))
        ended, = self.ended(task['id'])
        return {'ok': RAN, 'refused': REFUSED}[ended[1]]

    def question(self, project=None, reply=None, folder=True, **fields):
        """A run that waits with the command's question: (its task, the question's facts, the answers offered)."""
        if project is not None:
            fields['project_id'] = project
        fields.setdefault('tools', ['shell', 'kit_site', 'kit_network'])
        task = self.new_agent(reply or shell(), END, folder=folder, **fields)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.results(task['id']))
        facts = self.ours(self.asked(task['id']))
        return task, facts, [option['optionId'] for option in facts['options']]

    def told(self, task, option):
        self.assertEqual(self.respond(task['id'], option)['status']['state'], rec.COMPLETED)

    def kept(self, project=None) -> list:
        return [(rule['kind'], rule['effect'], rule['folders']) for rule in self.db.rules.rules(project_id=project)]


class HoldsTests(RuleCase):
    def test_a_never_wins_over_an_always_whichever_is_the_project_s(self):
        """The first two of what always holds."""
        project = self.project('Heron', self.a)
        everywhere = self.allows(effect='deny')
        self.allows(project, [self.a])
        self.assertEqual(self.came(project), REFUSED)
        self.db.rules.remove(everywhere)
        self.assertEqual(self.came(project), RAN)
        self.allows()
        self.allows(project, effect='deny')
        self.assertEqual((self.came(project), self.came()), (REFUSED, RAN))
        self.assertEqual(self.came(project, reply=shell('nice ./ok.sh')), REFUSED)  # through a wrapper too
        self.assertEqual(self.came(project, reply=shell('cd . && ./ok.sh')), REFUSED)

    def test_an_allowance_holds_in_no_other_project_and_no_session_without_one(self):
        project, other = self.project('Heron', self.a), self.project('Egret', self.a)
        self.allows(project, [self.a])
        rules = [self.db.rules.add(project_id=project, **named) for named in (
            dict(kind='site', tool='kit_site', site='example.org'), dict(kind='tool', tool='kit_network'))]
        for reply in (shell(), visit(), fetch()):
            self.assertEqual([self.came(each, reply=reply) for each in (project, other, None)], [RAN, ASKED, ASKED])
        self.allows(other, effect='deny')
        self.assertEqual([self.came(each) for each in (project, other, None)], [RAN, REFUSED, ASKED])
        self.assertTrue(all(self.db.rules.get(rule)['last_used_at'] for rule in rules))

    def test_a_command_s_allowance_holds_in_its_folders_alone_and_while_they_are_the_project_s(self):
        """The fourth, and each row of what a change to the folders does."""
        project = self.project('Heron', self.a, self.b)
        rule, never = self.allows(project, [self.a]), self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)

        def holds(*folders):
            made, = [each for each in self.engine.list_rules({'project': project})['rules'] if each['id'] == str(rule)]
            self.assertEqual((made['folders'], made['holdsIn']), ([self.a], list(folders)))
            self.assertEqual(self.came(project, reply=fetch()), REFUSED)  # the Never, through all of them
        self.assertEqual((self.came(project), self.came(project, self.b)), (RAN, ASKED))
        self.assertEqual(self.came(project, False, tools=['kit_network'], reply=fetch()), REFUSED)
        holds(self.a)
        self.folders_of(project, self.b)  # taken out
        self.assertEqual((self.came(project), self.came(project, self.b)), (ASKED, ASKED))
        self.folders_of(project)  # the last
        self.assertEqual(self.came(project), ASKED)
        holds()
        self.folders_of(project, self.b, self.a)  # put back
        self.assertEqual((self.came(project), self.came(project, self.b)), (RAN, ASKED))
        holds(self.a)
        # A folder added: the next such command there asks, and its answer adds the folder to the one rule.
        task, facts, _options = self.question(project, folder=self.b)
        self.assertEqual(facts[IN_PROJECT], {'id': project, 'name': 'Heron', 'folders': [self.b, self.a]})
        self.told(task, ALLOW_PROJECT)
        self.assertEqual((self.came(project), self.came(project, self.b)), (RAN, RAN))
        found, = [each for each in self.db.rules.rules(project_id=project) if each['kind'] == 'command']
        self.assertEqual((found['id'], found['folders'], never in [each['id'] for each in self.db.rules.rules()]),
                         (rule, [self.a, self.b], False))

    def test_a_session_with_one_project_s_folder_in_another(self):
        project, other = self.project('Heron', self.a), self.project('Egret', self.b)
        self.allows(project, [self.a])
        self.allows(other, [self.b])
        self.assertEqual([self.came(other, self.a), self.came(other, self.b), self.came(project, self.b)], [ASKED, RAN, ASKED])
        # Moved, a session's working folder must pass as any other's.
        context = str(uuid.uuid4())
        self.assertEqual(self.came(other, context_id=context), ASKED)
        self.engine.update_session({'contextId': context, 'projectId': project})
        self.assertEqual(self.came(context_id=context), RAN)

    def test_a_line_that_goes_elsewhere_first_is_asked_about(self):
        project = self.project('Heron', self.a)
        self.allows(project, [self.a])
        self.db.rules.add('command', prefix=['cd'])
        line = f'cd {self.b} && ./ok.sh'
        self.assertEqual(self.came(project, allowed_folders=[self.b], reply=shell(line)), ASKED)
        self.assertEqual(self.started, [])
        self.allows()  # as before for everywhere
        self.assertEqual(self.came(project, allowed_folders=[self.b], reply=shell(line)), RAN)

    def test_a_folder_replaced_by_the_one_that_holds_it_a_link_and_one_gone(self):
        inner, beside = (os.path.join(self.a, name) for name in ('in', 'beside'))
        for folder in (inner, beside):
            os.mkdir(folder)
            self.scripted(folder)
            self.db.folders.add(folder, trust='trusted')
        project = self.project('Heron', inner)
        self.allows(project, [inner])
        self.folders_of(project, self.a)
        self.assertEqual([self.came(project, folder) for folder in (inner, beside, self.a)], [RAN, ASKED, ASKED])
        # A link to it is the folder it leads to; one that takes its place leads elsewhere, and is not.
        link = os.path.join(self.root, 'link')
        os.symlink(inner, link)
        self.assertEqual(self.came(project, link), RAN)
        shutil.rmtree(inner)
        task = self.new_agent(shell(), END, folder=inner, project_id=project, tools=['shell'])
        self.assertNotIn('ok', [one[1] for one in self.ended(task['id'])])  # with the folder gone it cannot start
        os.symlink(self.b, inner)
        self.assertEqual(self.came(project, inner), ASKED)

    def test_a_folder_replaced_by_one_inside_it(self):
        inner, beside = (os.path.join(self.a, name) for name in ('in', 'beside'))
        for folder in (inner, beside):
            os.mkdir(folder)
            self.scripted(folder)
        project = self.project('Heron', self.a)
        self.allows(project, [self.a])
        self.assertEqual([self.came(project, folder) for folder in (inner, beside)], [RAN, RAN])
        self.folders_of(project, inner)
        self.assertEqual([self.came(project, folder) for folder in (inner, beside, self.a)], [RAN, ASKED, ASKED])
        self.assertEqual(self.engine.list_rules({'project': project})['rules'][0]['holdsIn'], [inner])

    def test_a_line_of_two_pieces_runs_by_a_rule_of_each_and_not_where_a_pipe_feeds_the_project_s(self):
        with open(os.path.join(self.a, 'two.sh'), 'w', encoding='utf-8') as stream:
            stream.write('#!/bin/sh\ntrue\n')
        os.chmod(stream.name, 0o755)
        project = self.project('Heron', self.a)
        both, fed = f'{LINE} && ./two.sh', f'./two.sh | {LINE}'
        self.allows(project, [self.a])
        self.assertEqual(self.came(project, reply=shell(both)), ASKED)  # one piece alone has a rule
        self.db.rules.add('command', prefix=['./two.sh'])
        self.assertEqual([self.came(each, reply=shell(both)) for each in (project, None)], [RAN, ASKED])
        self.assertEqual(self.came(project, reply=shell(fed)), ASKED)
        self.assertEqual(self.started, [both])

    def test_an_archived_project_s_rules_hold_in_its_sessions(self):
        project, context = self.project('Heron', self.a), str(uuid.uuid4())
        self.assertEqual(self.came(project, context_id=context), ASKED)
        self.allows(project, [self.a])
        self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)
        self.engine.put_project({'id': project, 'archived': True})
        self.assertEqual([self.came(context_id=context, reply=reply) for reply in (shell(), fetch())], [RAN, REFUSED])

    def test_a_rule_taken_back_is_gone_from_the_next_call_of_a_run_that_works(self):
        project = self.project('Heron', self.a)
        rule = self.allows(project, [self.a])

        def then(work, *chunks):
            def reply(kwargs):
                work()
                yield from answering(*chunks)(kwargs)
            return reply
        self.script += [answering(*shell()), then(lambda: self.db.rules.remove(rule), *shell()), answering(*END)]

        def begun():
            return self.sent(send_params('Do it.', TARGET, folder=self.a, tools=['shell'], project_id=project))['id']
        task = self.reach(begun(), *rec.WAITING, *rec.TERMINAL)
        self.assertEqual((task['status']['state'], self.started), (rec.AUTH_REQUIRED, [LINE]))
        self.told(task, REJECT_ONCE)
        # So is a folder taken out, and a Never written meanwhile refuses.
        self.allows(project, [self.a])
        self.script += [answering(*shell()), then(lambda: self.db.projects.put({'folder': None}, project), *shell()),
                        answering(*END)]
        task = self.reach(begun(), *rec.WAITING, *rec.TERMINAL)
        self.assertEqual((task['status']['state'], len(self.started)), (rec.AUTH_REQUIRED, 2))
        self.db.projects.put({'folder': self.a}, project)
        self.told(task, REJECT_ONCE)
        self.script += [answering(*shell()), then(lambda: self.allows(project, effect='deny'), *shell()), answering(*END)]
        task = self.reach(begun(), *rec.WAITING, *rec.TERMINAL)
        self.assertEqual([one[1] for one in self.ended(task['id'])], ['ok', 'refused'])


class QuestionTests(RuleCase):
    def test_what_is_offered_in_a_project_and_out_of_one(self):
        project, bare = self.project(MARKUP, self.a), self.project('Bare')
        for how, folder, reply, options, named in (
                (None, True, shell(), PLAIN, None), (project, True, shell(), BOTH, [self.a]),
                (project, self.b, shell(), [each for each in BOTH if each != ALLOW_PROJECT], ()),
                (bare, True, shell(), [each for each in BOTH if each != ALLOW_PROJECT], ()),
                (bare, True, fetch(), BOTH, ()), (project, True, fetch(), BOTH, ()),
                (project, True, visit(), [ALLOW_ONCE, ALLOW_RUN, ALLOW_SITE, ALLOW_SITE_PROJECT, REJECT_ONCE, REJECT_ALWAYS,
                                          REJECT_PROJECT], ()),
                (project, True, shell('sh ok.sh'), [ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE], None),
                (project, True, shell(f'./ok.sh {self.home}'), [ALLOW_ONCE, REJECT_ONCE], None)):
            with self.subTest(project=how, folder=folder, reply=reply[0]):
                task, facts, offered = self.question(how, reply, folder)
                self.assertEqual(offered, options)
                self.assertEqual(facts.get(IN_PROJECT), None if named is None else {
                    'id': how, 'name': MARKUP if how == project else 'Bare', **({'folders': named} if named else {})})
                self.told(task, REJECT_ONCE)
        self.assertEqual((self.kept(), self.kept(project), self.kept(bare)), ([], [], []))

    def test_each_answer_writes_its_rule_for_the_project_alone(self):
        for reply, option, made in ((shell(), ALLOW_PROJECT, ('command', 'allow', [self.a, self.b])),
                                    (shell(), REJECT_PROJECT, ('command', 'deny', None)),
                                    (visit(), ALLOW_SITE_PROJECT, ('site', 'allow', None)),
                                    (visit(), REJECT_PROJECT, ('site', 'deny', None)),
                                    (fetch(), ALLOW_PROJECT, ('tool', 'allow', None)),
                                    (fetch(), REJECT_PROJECT, ('tool', 'deny', None))):
            with self.subTest(option=option, kind=made[0]):
                project = self.project(f'{option} {made[0]}', self.a, self.b)
                task, _facts, _options = self.question(project, reply)
                self.told(task, option)
                self.assertEqual((self.kept(project), self.kept()), ([made], []))
                rule, = self.db.rules.rules(project_id=project)
                self.assertEqual((rule['added_by'], rule['added_ref'], rule['added_profile'], rule['profile']),
                                 ('approval', task['id'], 'agent', ''))
                self.assertEqual(self.came(project, reply=reply), RAN if made[1] == 'allow' else REFUSED)

    def test_the_rule_is_for_the_project_asked_in_wherever_the_session_is_by_then(self):
        project, other = self.project('Heron', self.a), self.project('Egret', self.b)
        task, facts, _options = self.question(project)
        self.engine.update_session({'contextId': task['contextId'], 'projectId': other})
        self.engine.put_project({'id': project, 'name': 'Bittern'})
        self.folders_of(project, self.b, self.a)  # added since: the card did not name it
        self.assertEqual(facts[IN_PROJECT], {'id': project, 'name': 'Heron', 'folders': [self.a]})
        self.told(task, ALLOW_PROJECT)
        self.assertEqual((self.kept(project), self.kept(other), self.kept()), ([('command', 'allow', [self.a])], [], []))
        self.assertEqual((self.came(project), self.came(project, self.b), self.came(context_id=task['contextId'])),
                         (RAN, ASKED, ASKED))

    def test_the_folders_named_are_those_written_in_their_order_the_one_worked_in_first(self):
        more = [self.place(f'more{n}') for n in range(3)]
        inner = os.path.join(self.b, 'in')
        os.mkdir(inner)
        self.scripted(inner)
        project = self.project('Heron', self.a, *more, self.b)
        task, facts, _options = self.question(project, folder=inner)
        named = facts[IN_PROJECT]['folders']
        self.assertEqual(named, [self.b, self.a, *more])
        self.told(task, ALLOW_PROJECT)
        self.assertEqual(self.kept(project), [('command', 'allow', named)])

    def test_an_answer_in_a_project_that_was_not_offered_is_refused_and_writes_no_rule(self):
        project = self.project('Heron', self.a)
        for how, folder, reply, sent in ((None, True, shell(), ALLOW_PROJECT), (None, True, shell(), REJECT_PROJECT),
                                         (None, True, visit(), ALLOW_SITE_PROJECT), (project, self.b, shell(), ALLOW_PROJECT),
                                         (project, True, shell(), ALLOW_SITE_PROJECT)):
            with self.subTest(project=how, folder=folder, sent=sent):
                task, _facts, offered = self.question(how, reply, folder)
                self.assertNotIn(sent, offered)
                for option in (sent, 'no such answer'):
                    with self.assertRaisesRegex(InvalidParamsError, f"'{option}' is not one of"):
                        self.respond(task['id'], option)
                self.assertEqual(self.task(task['id'])['status']['state'], rec.AUTH_REQUIRED)  # it waits as before
                self.told(task, REJECT_ONCE)
        self.assertEqual((self.started, self.kept(), self.db.rules.in_projects()), ([], [], 0))
        self.assertEqual(self.kit['kit_site'].calls, [])

    def test_asked_once_per_run_a_yes_in_the_project_covers_what_the_plain_one_does(self):
        for key in ('approval.execute', 'approval.network'):
            self.db.settings.set(key, ONCE)
        later = 'sh ok.sh'  # no rule of either answer covers it
        came = {}
        for option in (ALLOW_ALWAYS, ALLOW_PROJECT):
            project = self.project(f'Heron {option}', self.a)
            self.started.clear()
            self.script += [answering(*shell()), answering(*shell(later)), answering(*fetch()), answering(*END)]
            task = self.sent(send_params('Do it.', TARGET, folder=self.a, tools=['shell', 'kit_network'], project_id=project))
            task = self.reach(task['id'], *rec.WAITING, *rec.TERMINAL)
            self.assertEqual(self.ours(self.asked(task['id'])).get('covers'), True)
            task = self.respond(task['id'], option)
            # The later command ran unasked; the network, another class, is asked about.
            self.assertEqual((task['status']['state'], self.started), (rec.AUTH_REQUIRED, [LINE, later]))
            self.told(task, REJECT_ONCE)
            came[option] = [one[:2] for one in self.ended(task['id'])]
            for rule in self.db.rules.rules():
                self.db.rules.remove(rule['id'])
        self.assertEqual(came[ALLOW_PROJECT], came[ALLOW_ALWAYS])
        self.assertEqual([one[1] for one in came[ALLOW_PROJECT]], ['ok', 'ok', 'refused'])

    def test_a_project_is_not_deleted_while_its_question_waits_and_one_gone_all_the_same_has_no_rule_written(self):
        project = self.project('Heron', self.a)
        self.allows(effect='deny')
        self.db.rules.remove(self.db.rules.rules()[0]['id'])
        task, _facts, _options = self.question(project)
        with self.assertRaises(EngineError):
            self.engine.delete_project({'id': project})
        with self.db._get_conn() as conn:  # past the engine, which refuses it
            conn.execute('DELETE FROM projects WHERE id=?', (project,))
            conn.commit()
        self.told(task, ALLOW_PROJECT)
        self.assertEqual((self.started, self.kept(), self.db.rules.in_projects()), ([LINE], [], 0))  # it holds for the call

    def test_an_always_does_not_undo_a_never_written_meanwhile(self):
        project = self.project('Heron', self.a)
        task, _facts, _options = self.question(project)
        self.allows(project, effect='deny')
        self.respond(task['id'], ALLOW_PROJECT)
        self.assertEqual((self.kept(project), self.kept(), self.started), ([('command', 'deny', None)], [], []))


class OtherRunsTests(RuleCase, RecipeAgentCase):
    def test_a_recipe_s_run_goes_by_its_session_s_project(self):
        project, context = self.project('Heron', self.a), str(uuid.uuid4())
        self.run_recipe(for_agent(), END, context_id=context)
        self.engine.update_session({'contextId': context, 'projectId': project})
        self.allows(project, [self.a])
        task = self.run_recipe(for_agent(), shell(), END, context_id=context)
        self.assertEqual((task['status']['state'], self.started), (rec.COMPLETED, [LINE]))
        self.engine.update_session({'contextId': context, 'projectId': None})
        task = self.run_recipe(for_agent(), shell(), END, context_id=context)
        self.assertEqual((task['status']['state'], self.started), (rec.AUTH_REQUIRED, [LINE]))

    def test_a_never_on_the_plan_s_tool_is_the_project_s_own(self):
        project, other = self.project('Heron'), self.project('Egret')
        self.db.rules.add('tool', 'deny', tool=plans.NAME, project_id=project)
        said, denied = [], AgentKind.plan_denied

        def heard(kind, context, *tool):
            found = denied(kind, context, *tool)
            said.append((tool, found))
            return found
        for each, expected in ((project, True), (other, False), (None, False)):
            with self.subTest(project=each), patch.object(AgentKind, 'plan_denied', heard):
                said.clear()
                update = [piece(calls=[planning(*FIRST)]), done()]
                self.came(each, False, update, tools=[plans.NAME])
                self.assertEqual({found for tool, found in said if tool in ((), (plans.NAME,))}, {expected})
                self.assertEqual(self.ended(self.last['id'])[0][1], 'refused' if expected else 'ok')


class ChildTests(RuleCase, SubagentCase):
    def test_a_sub_agent_s_calls_go_by_the_run_s_project(self):
        project = self.project('Heron', self.a)
        self.allows(project, [self.a])

        def ran(**fields):
            self.child('Look.', answering(*shell()), answering(piece('Looked.'), done()))
            self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()),
                            answering(piece(calls=[wait('a', seconds=30)]), done()), answering(*END)]
            task = self.sent(send_params('Do it.', TARGET, folder=self.a, tools=['spawn_agent', 'wait_agent', 'shell'], **fields))
            return self.reach(task['id'], *rec.WAITING, *rec.TERMINAL)
        self.assertEqual((ran(project_id=project)['status']['state'], self.started), (rec.COMPLETED, [LINE]))
        task = ran()
        self.assertEqual((task['status']['state'], self.started), (rec.AUTH_REQUIRED, [LINE]))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)


class OutsideTests(test_mcp_agent_runs.Case):
    def test_no_rule_of_a_project_reaches_a_run_an_outside_client_started(self):
        """Also where its record says it is in the project, which nothing makes it say."""
        project = self.db.projects.put({'name': 'Heron', 'folder': self.work})[0]['id']
        self.db.rules.add('tool', tool='kit_network', project_id=project)
        self.db.rules.add('tool', 'deny', tool='kit_read', project_id=project)
        self.allow(self.agent())
        client, projects = self.client(), self.db.projects.working_run

        def reply(kwargs):
            with self.db._get_conn() as conn:
                conn.execute('UPDATE runs SET project_id=?', (project,))
                conn.execute('UPDATE sessions SET project_id=?', (project,))
                conn.commit()
            yield from answering(piece('Now.', calls=[call('kit_network', url='https://example.org/'), call('kit_read', key='a')]),
                                 done())(kwargs)
        self.script += [reply, answering(piece('Done.'), done())]
        run_id = client.tool('run_agent', {'agent': 'Reviewer', 'task': 'Look.'})['result']['structuredContent']['runId']
        self.reach(run_id, rec.COMPLETED)
        self.assertEqual(projects(run_id)['id'], project)
        self.assertEqual([one[:2] for one in self.ended(run_id)], [('kit_network', 'refused'), ('kit_read', 'ok')])
        self.assertEqual(self.kit['kit_network'].calls, [])


class CommandTests(RuleCase):
    def test_a_command_s_run_goes_by_its_project_s_rules_and_is_offered_the_terminal_s_answers(self):
        """A run of profile `cli`, as `tureen run` starts one: the model's call."""
        project = self.project('Heron', self.a)

        def came(folder, of=project):
            record = rec.request_record('agent', target=TARGET, folder=folder, tools=['shell'], can_answer=True)
            message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')],
                                  metadata=rec.start_metadata(None, None, of))
            self.script += [answering(*shell()), answering(*END)]
            sent = in_process(self.engine).send(rec.send_params(message, record), 'cli')
            task = self.reach(sent['id'], *rec.TERMINAL, *rec.WAITING)
            if task['status']['state'] != rec.AUTH_REQUIRED:
                ended, = self.ended(task['id'])
                return ended[1]
            facts = self.ours(self.asked(task['id']))
            self.assertNotIn(IN_PROJECT, facts)
            in_process(self.engine).cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
            self.script.clear()
            return tuple(option['optionId'] for option in facts['options'])
        self.assertEqual(came(self.a), policy.TERMINAL_OPTIONS)
        self.allows(project, [self.a])
        self.assertEqual([came(self.a), came(self.b), came(self.a, None)], ['ok', policy.TERMINAL_OPTIONS, policy.TERMINAL_OPTIONS])
        self.allows(project, effect='deny')
        self.assertEqual([came(self.a), came(self.b), came(self.a, None)], ['refused', 'refused', policy.TERMINAL_OPTIONS])


class ToolRunTests(ToolCase):
    def of_project(self, name, profile, project, **fields):
        """A `tool` run of `name` from `profile`, its session made in `project` by the row alone, as no caller may ask for it."""
        with self.db._get_conn() as conn:
            conn.execute(f"""CREATE TRIGGER of_project AFTER INSERT ON runs BEGIN
                             UPDATE runs SET project_id='{project}' WHERE id=new.id; END""")
            conn.commit()
        try:
            sent = in_process(self.engine).send(self.params(name, KIT_CALLS[name], **fields), profile)
        finally:
            with self.db._get_conn() as conn:
                conn.execute('DROP TRIGGER of_project')
                conn.commit()
        self.reach(sent['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.db.projects.working_run(sent['id'])['id'], project)
        return sent['id']

    def ending(self, task_id) -> str:
        made, = self.tool_calls(task_id)
        return made['fields']['ending']

    def test_no_rule_of_a_project_reaches_an_outside_client_s_own_call_and_a_command_s_goes_by_them(self):
        project = self.db.projects.put({'name': 'Heron'})[0]['id']
        self.db.rules.add('tool', tool='kit_network', project_id=project)
        self.db.rules.add('tool', 'deny', tool='kit_read', project_id=project)
        # The call of a command is typed, so nothing asks about it but a Never (`CommandTests` has what a project allows one).
        for profile, network, read in (('mcp', 'refused', 'ok'), ('cli', 'ok', 'refused')):
            with self.subTest(profile=profile), patch.object(in_process(self.engine), 'window_reachable', lambda: False):
                self.assertEqual([self.ending(self.of_project(name, profile, project)) for name in ('kit_network', 'kit_read')],
                                 [network, read])


class ChatTests(test_host_search.SearchCase):
    ask, told, permit = (getattr(test_host_search.ChatAnswerTests, name) for name in ('ask', 'told', 'permit'))

    def test_a_chat_moved_out_of_the_project_is_asked_again(self):
        project = self.db.projects.put({'name': 'Heron'})[0]['id']
        for form, plain, ending in ((ALLOW_PROJECT, ALLOW_ALWAYS, 'ok'), (REJECT_PROJECT, REJECT_ALWAYS, 'refused')):
            for option, asked in ((form, True), (plain, False)):
                with self.subTest(option=option):
                    first = self.told(self.ask(project_id=project), option)
                    context = first['contextId']
                    second = self.ask(context)  # by the rule, and not by the answer before
                    self.assertEqual((second['status']['state'], self.permit(second)['ending'], 'goneBy' in self.permit(second)),
                                     (rec.COMPLETED, ending, False))
                    self.engine.update_session({'contextId': context, 'projectId': None})
                    third = self.ask(context)
                    self.assertEqual(third['status']['state'], rec.AUTH_REQUIRED if asked else rec.COMPLETED)
                    if asked:
                        self.told(third, REJECT_ONCE)
                    for rule in (*self.db.rules.rules(), *self.db.rules.rules(project_id=project)):
                        self.db.rules.remove(rule['id'])


class ServerTests(test_read_resource.RunCase):
    def test_an_outside_server_s_tool_and_its_resources_are_answered_in_a_project(self):
        project, other = (self.db.projects.put({'name': name})[0]['id'] for name in ('Heron', 'Egret'))
        server = self.offering(trust='ask')
        echo, page = [piece(calls=[call('scripted__echo', q='x')]), done()], test_read_resource.reads(
            server='scripted', uri=test_read_resource.PAGE)

        def came(reply, of=None):
            return self.run_agent(reply, END, tools=['scripted__echo', test_read_resource.READ_RESOURCE],
                                  **({'project_id': of} if of else {}))
        for reply, tool in ((echo, 'echo'), (page, test_read_resource.RESOURCE_RULE)):
            for option, effect, ending in ((ALLOW_PROJECT, 'allow', 'ok'), (REJECT_PROJECT, 'deny', 'refused')):
                with self.subTest(tool=tool, option=option):
                    task = came(reply, project)
                    self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                    self.assertEqual(self.respond(task['id'], option)['status']['state'], rec.COMPLETED)
                    rule, = self.db.rules.rules(project_id=project)
                    self.assertEqual((rule['kind'], rule['effect'], rule['tool'], rule['server_id'], self.db.rules.rules()),
                                     ('mcp_tool', effect, tool, server, []))
                    task = came(reply, project)
                    self.assertEqual((task['status']['state'], self.ended(task['id'])[0][1]), (rec.COMPLETED, ending))
                    for of in (other, None):
                        task = came(reply, of)
                        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                        self.respond(task['id'], REJECT_ONCE)
                    self.db.rules.remove(rule['id'])


class CallTests(RuleCase):
    def test_a_project_deleted_takes_its_rules_and_leaves_the_same_for_everywhere(self):
        project, other = self.project('Heron', self.a), self.project('Egret', self.a)
        everywhere, gone, stays = self.allows(), self.allows(project, [self.a]), self.allows(other, [self.a])
        never = self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)
        self.assertEqual([self.engine.get_project({'id': each})['counts']['rules'] for each in (project, other)], [2, 1])
        heard = self.notices()
        self.assertEqual(self.engine.delete_project({'id': project}), {'deleted': True})
        until(lambda: [each['params'] for each in heard if each['method'] == own.SETTINGS_CHANGED] == [
            {'rules': [str(gone), str(never)]}])
        self.assertEqual([self.db.rules.get(each) and each for each in (everywhere, gone, stays, never)], [everywhere, None, stays, None])
        self.assertEqual(self.engine.list_rules({'project': project}), {'rules': []})
        self.assertEqual(self.kept(self.project('Heron', self.a)), [])  # one made again under the name has none

    def test_rules_are_listed_for_everywhere_or_for_one_project(self):
        project = self.project('Heron', self.a, self.b)
        everywhere, command = self.allows(), self.allows(project, [self.a])
        tool = self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)
        for params in (None, {}, {'project': None}, {'kind': 'command'}, {'profile': ''}):
            with self.subTest(params=params):
                rule, = self.engine.list_rules(params)['rules']
                self.assertEqual((rule['id'], rule['projectId'], 'folders' in rule, 'holdsIn' in rule), (str(everywhere), None, False, False))
        found = self.engine.list_rules({'project': project})
        own.result('rules/list', found)
        self.assertEqual([(rule['id'], rule['projectId'], rule.get('folders'), rule.get('holdsIn')) for rule in found['rules']],
                         [(str(command), project, [self.a], [self.a]), (str(tool), project, None, None)])
        self.assertEqual([rule['id'] for rule in self.engine.list_rules({'project': project, 'kind': 'tool'})['rules']], [str(tool)])
        self.assertEqual(self.engine.list_rules({'project': 'none'}), {'rules': []})
        for params in ({'project': ''}, {'project': 7}):
            with self.assertRaises(InvalidParamsError):
                self.engine.list_rules(params)
        self.assertEqual(self.engine.delete_rule({'id': str(command)}), {'deleted': True})
        self.assertEqual(self.came(project), RAN)  # by the one for everywhere

    def test_the_settings_file_leaves_them_out_and_an_import_neither_sees_nor_writes_one(self):
        project = self.project('Heron', self.a)
        self.allows(project, [self.a])
        self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)
        kept = self.db.rules.rules(project_id=project)
        self.db.rules.add('tool', tool='kit_site')
        made = self.engine.export_settings()
        own.result('settings/export', made)
        self.assertEqual(made['projectRules'], 2)
        document = json.loads(read_whole(self.engine, made['artifactId'])[0])
        settings_file.check(document)
        self.assertEqual([rule['tool'] for rule in document['rules']], ['kit_site'])
        self.assertNotIn('Heron', json.dumps(document))
        # The same as a project's rule is not already there, and is written for everywhere alone.
        document['rules'] = [{'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': WORDS},
                             {'kind': 'tool', 'effect': 'deny', 'profile': '', 'tool': 'kit_network', 'host': None, 'model': None}]
        inner = getattr(self.engine, 'inner', self.engine)
        file = inner.artifact_store.write(json.dumps(document).encode(), settings_file.MEDIA_TYPE)
        stored = inner.write(lambda: inner.artifact_store.add(file))['id']
        found = self.engine.import_settings({'artifactId': stored, 'filename': 'mine.json'})
        self.assertEqual({change['kind'] for change in found['waiting']}, {'rule'})
        self.engine.confirm_import({'importId': found['importId'], 'accept': [change['id'] for change in found['waiting']]})
        self.assertEqual((self.db.rules.rules(project_id=project), len(self.db.rules.rules())), (kept, 3))


class PolicyTests(unittest.TestCase):
    def test_each_answer_in_a_project_has_the_kind_of_its_plain_form(self):
        for plain, there in policy.IN_PROJECT.items():
            self.assertEqual((policy.OPTION_KINDS[there], there in policy.ALLOWING), (policy.OPTION_KINDS[plain], plain in policy.ALLOWING))
        self.assertFalse({*policy.IN_PROJECT.values()} & {*policy.TERMINAL_OPTIONS})


if __name__ == '__main__':
    unittest.main()
