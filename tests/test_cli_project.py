"""`--project` for `tureen chat`, `decide`, `image`, `run` and `recipe run`, and `tureen projects list` (step 23, WP-442). What a
command's new session takes from its project and what the command names itself in its place; which project a name finds; the project's
folders, asked about as `--folder`'s; a default model that is gone, moved away or paid, as it is sent and as a tool reaches its host;
where such a session is seen, how long it is kept and what it costs; what `--no-log` and Record commands keep, each by itself; and a
command an agent started. And `tureen projects plans` and `plan` (step 25, WP-473): which plan is meant, what is printed of it to a terminal,
to a pipe and as JSON, and what an agent's command is told.

`cli.main` in this process, its engine reached over a socket by a client of kind `command` (`test_cli_recipe.Case`). Every host is
scripted and nothing leaves the process (`test_project_models.Guarded`)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import test_cli_chat
import test_cli_recipe
import test_image_run
import test_project_models
import test_tool_run
from engine_kind import WAIT, until
from pdf_kit import pdf as a_pdf
from provider_fixture import provider_patch
from src import project_giving, project_models, project_words
from src.agent import saved
from src.agent.compact_run import Look
from src.chat_run import send_params as chat_params
from src.cli import approver, folders, in_project, recipe, run, statuses
from src.notes_store import PERSON, Place
from src.cli.service import marked_words
from src.history import ACTIVITY_KINDS, COMMAND, HISTORY, LISTED
from src.engine import names, own
from src.engine import records as rec
from src.engine.server import _Connection
from src.project_models import PART
from src.providers import OllamaProvider
from src.providers.transport import Transport
from src.settings_registry import KEEP_DAYS, RECORD_COMMANDS, SUMMARY_MODEL
from src.tools import contain
from src.tools import tureen as tools
from test_chat_run import call, done, piece
from test_cli import Terminal
from test_cli_activity import aged
from test_cli_approval import Screen
from test_cli_chat import BASES, MODEL, setUpModule, tearDownModule  # noqa: F401
from test_project_store import add_collection
from test_project_models import AWAY, FACTS, FAR, NEAR, PAID, Guarded
from test_recipe_run import prompted, steps

ONE, TWO = {'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'}
OTHER = ('--host', 'b52e', '--model', 'two')
DECIDE = ('decide', '--state', 'Charged twice.', '--question', 'billing=noul')
ASKED = 'This is not what the project’s default was saved with. Nothing has been sent.'
ESCAPE = 'Heron\x1b[31m “x”'
DECIDED = json.loads((test_cli_chat.ROOT / 'tests' / 'fixtures' / 'systemone_ollama.json').read_text())
DRAWN = test_image_run.ANSWER
# What a project's page asks for (`project_page.LISTING`, which needs GTK; `test_cli_project_window` holds the two together).
LISTING = {'origin': [HISTORY, COMMAND], 'kinds': [*LISTED, *ACTIVITY_KINDS]}
COUNTED = ('sessions', 'runs', 'run_instructions', 'artifacts', 'messages', 'run_events')
LISTED_BY_HOST = project_giving.listed  # what `Case` puts its own answer in place of


class Case(Guarded, test_cli_recipe.Case):
    def setUp(self):
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.home, self.work, self.other = (os.path.join(self.root, name) for name in ('home', 'work', 'other'))
        for path in (self.home, self.work, self.other):
            os.makedirs(path)
        self.db.folders.environ = {'HOME': self.home}
        self.runtime.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.there = {'one', 'two', 'small', 'priced'}  # the models the hosts say they have, as a default is looked at
        self.enterContext(patch.object(project_giving, 'listed', side_effect=lambda _engine, host, model, _kind:
                                       False if host is None else model in self.there))
        self.enterContext(patch.object(OllamaProvider, 'capabilities', test_image_run.IMAGING))
        self.enterContext(provider_patch('list_image_models', return_value=[
            {'name': name, 'capabilities': ['image_generation']} for name in ('one', 'two', 'small')]))
        self.decide = self.enterContext(provider_patch('decide', return_value=DECIDED))
        self.image = self.enterContext(provider_patch('generate_image', return_value=DRAWN))

    def put(self, name='Heron', **fields) -> str:
        return self.engine.put_project({'name': name, **fields})['project']['id']

    @staticmethod
    def agent_of(document, agent_id=None, **more):
        name = saved.BUILT_IN if agent_id is None else 'Den'
        return {'agentId': agent_id, 'preset': None if agent_id else saved.BUILT_IN,
                'document': {'format': saved.FORMAT, 'name': name, **document}, **more}

    def models(self, **models) -> dict:
        return {'models': {kind: dict(model) for kind, model in models.items()}}

    def made(self) -> tuple:
        """(the newest run's session, its run's row with the project it began in)."""
        task = self.last()
        with self.db._get_conn() as conn:
            began = conn.execute('SELECT project_id FROM runs WHERE id=?', (task['id'],)).fetchone()[0]
        return self.engine.get_session({'contextId': task['contextId']}), {**self.db.runs.get_run(task['id']), 'project_id': began}

    def rows(self) -> list:
        with self.db._get_conn() as conn:
            return [conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in COUNTED]

    def on_page(self, project) -> list:
        return self.engine.list_sessions({'projectId': project, **LISTING})['sessions']

    def asked_hosts(self) -> tuple:
        """What the hosts were sent of the person's: not the look at what a model can do, which `tureen run` makes before it sends."""
        return (len(self.calls), self.decide.call_count, self.image.call_count, [url for url in self.left if not url.endswith('/api/show')])

    def touched(self) -> list:
        """From now on, everything a host is asked, by the catalogue, a provider's call or a transport, with the look of a default as it is."""
        asked: list = []
        self.enterContext(patch.object(project_giving, 'listed', LISTED_BY_HOST))
        catalog = self.context.services.catalog

        def noting(name, call):
            def noted(*args, **named):
                asked.append(name)
                return call(*args, **named)
            return noted
        for name in dir(catalog):
            if name in ('models', 'details') or name.startswith('request_'):
                self.enterContext(patch.object(catalog, name, noting(name, getattr(catalog, name))))
        for mock, name in ((self.decide, 'decide'), (self.image, 'generate_image')):
            mock.side_effect = noting(name, lambda *_args, _given=mock.return_value, **_named: _given)

        original = Transport.response

        def response(transport, url, *args, **named):
            asked.append(url() if callable(url) else url)
            return original(transport, url, *args, **named)
        self.enterContext(patch.object(Transport, 'response', response))
        return asked

    def nothing(self, before, *argv, status=statuses.REFUSED, **named) -> str:
        """`tureen ARGV`, refused, with nothing kept and nothing sent; what it said."""
        calls = self.asked_hosts()
        found, out, err = self.tureen(*argv, **named)
        self.assertEqual((found, out), (status, ''), err)
        self.assertEqual((self.rows(), self.asked_hosts()), (before, calls))
        return err

    @staticmethod
    def asked_model(mock) -> str:
        """The model the host was asked for, the last time."""
        return next(value for value in (*mock.call_args.args, *mock.call_args.kwargs.values()) if value in ('one', 'two', 'small'))

    def picture(self, *more):
        return ('image', 'An owl.', '-o', self.home, *more)

    def answers(self, count=1):
        self.replies(*[[piece('Done.'), done()] for _each in range(count)])


class DefaultsTests(Case):
    def test_a_chat_has_the_model_and_the_instructions_and_what_the_command_names_wins(self):
        project = self.put(defaults={**self.models(chat=TWO), 'instructions': 'Use metric units.'})
        self.answers(3)
        status, out, err = self.tureen('chat', 'Hi.', '--project', 'heron')
        self.assertEqual((status, out, err), (statuses.OK, 'Done.\n', ''))
        session, row = self.made()
        self.assertEqual((session['projectId'], row['project_id'], session['origin']), (project, project, 'cli'))
        self.assertEqual((row['request']['target'], row['request']['system']), (TWO, 'Use metric units.'))
        self.assertEqual(self.calls[-1]['messages'][0], {'role': 'system', 'content': 'Use metric units.'})
        self.assertEqual(session['settings'][PART], {'project': project, 'target': {**TWO, **FACTS}})
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', project, *MODEL)[0], statuses.OK)  # by its id
        session, row = self.made()
        self.assertEqual((row['request']['target'], row['project_id']), (ONE, project))
        self.assertNotIn(PART, session['settings'])
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', 'Heron', '--system', 'Be brief.')[0], statuses.OK)
        self.assertEqual((self.request()['system'], self.request()['target']), ('Be brief.', TWO))

    def test_a_decision_and_an_image_have_their_models(self):
        project = self.put(defaults=self.models(decision=TWO, image={**TWO, 'model': 'small'}, chat=ONE))
        for argv, name, model, mock in ((DECIDE, 'decide', 'two', self.decide), (self.picture(), 'generate_image', 'small', self.image)):
            with self.subTest(name=name):
                status, _out, err = self.tureen(*argv, '--project', 'Heron')
                self.assertEqual(status, statuses.OK, err)
                session, row = self.made()
                self.assertEqual((session['projectId'], row['project_id'], row['kind']), (project, project, 'tool'))
                self.assertEqual(row['request']['arguments']['model'], {'host': 'b52e', 'name': model})
                self.assertEqual(self.asked_model(mock), model)
                status, _out, err = self.tureen(*argv, '--project', 'Heron', *MODEL)
                self.assertEqual(status, statuses.OK, err)
                session, row = self.made()
                self.assertEqual((self.asked_model(mock), row['project_id'], session['settings']), ('one', project, {}))
                # With no default of the project's the tool uses its own role, as with no project.
                self.put('Bare ' + name)
                self.assertEqual(self.tureen(*argv, '--project', 'Bare ' + name)[0], statuses.FAILED)
                self.assertNotIn('model', self.request()['arguments'])

    def test_a_run_has_the_agent_the_folders_the_instructions_the_collections_the_notes_and_the_rules(self):
        for path in (self.work, self.other):
            self.db.folders.add(path, trust='ask')
        with open(os.path.join(self.work, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write('one\n')
        add_collection(self.db, 'papers')
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'system': 'Be brief.', 'target': ONE,
                                                   'settings': {'limits.max_turns': 9}}})['agent']
        project = self.put(folder=self.work, folders=[self.other], collectionIds=['papers'], defaults={
            'agent': self.agent_of({'target': TWO, 'tools': ['read', 'write', 'kit_network', 'search_collection'], 'settings': {'limits.max_turns': 5}}, kept['id']),
            'instructions': 'Use metric units.'})
        self.db.notes.add('Tests run with make check.', Place(None, project), PERSON)
        everywhere = self.db.rules.add(kind='tool', tool='kit_network')
        self.engine.add_never({'project': project, 'from': {'rule': str(everywhere)}})
        self.replies([piece(calls=[call('read', path='notes.txt'), call('kit_network', url='https://a.invalid')]), done()],
                     [piece('Done.'), done()])
        status, out, err = self.tureen('run', 'Look.', '--project', 'Heron')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        session, row = self.made()
        request = row['request']
        self.assertEqual((session['projectId'], row['project_id']), (project, project))
        self.assertEqual((request['target'], request['folder'], request['allowedFolders'], request['system'], request['tools']),
                         (TWO, self.work, [self.other], 'Be brief.', ['read', 'write', 'kit_network', 'search_collection']))
        self.assertEqual(session['settings']['overrides'], {'limits.max_turns': 5})
        self.assertEqual(session['settings']['agent']['id'], kept['id'])
        system = self.calls[0]['messages'][0]['content']
        self.assertIn(project_words.block({'project': 'Heron', 'text': 'Use metric units.'}), system)
        self.assertIn('Tests run with make check.', system)
        self.assertIn('papers', str(self.calls[0]))
        self.assertEqual([each[:2] for each in self.ended(self.last()['id'])], [('read', 'ok'), ('kit_network', 'refused')])


class NameTests(Case):
    def test_none_of_that_name_an_archived_one_and_an_empty_one(self):
        self.put('Heron survey')
        self.put('Herons')
        archived = self.put('Old heron')
        self.engine.put_project({'id': archived, 'archived': True})
        before = self.rows()
        err = self.nothing(before, 'chat', 'Hi.', '--project', 'heron', status=statuses.USAGE)
        self.assertEqual(err, 'tureen: There is no project named heron. tureen projects list gives the projects.\n'
                              'tureen: Near that name: Heron survey, Herons\n')
        err = self.nothing(before, 'chat', 'Hi.', '--project', 'Zebra', status=statuses.USAGE)
        self.assertEqual(err, 'tureen: There is no project named Zebra. tureen projects list gives the projects.\n')
        err = self.nothing(before, 'chat', 'Hi.', '--project', 'OLD HERON')
        self.assertEqual(err, 'tureen: The project Old heron is archived. Make it active again first.\n')
        self.nothing(before, 'chat', 'Hi.', '--project', ' ', status=statuses.USAGE)

    def test_a_continued_session_keeps_its_project_archived_or_deleted_since_and_takes_none_beside(self):
        project = self.put(defaults=self.models(chat=TWO))
        self.answers(4)
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', 'Heron')[0], statuses.OK)
        session = self.last()['contextId']
        before = self.rows()
        err = self.nothing(before, 'chat', 'And?', '--continue', session, '--project', 'Heron', status=statuses.USAGE)
        self.assertEqual(err, 'tureen: --project cannot be given with --continue: the session keeps its project. It is moved to another '
                              'in Tureen’s window.\n')
        self.assertEqual(self.tureen('chat', 'And?', '--continue', session)[0], statuses.OK)
        self.assertEqual(self.made()[1]['project_id'], project)
        self.engine.put_project({'id': project, 'archived': True})
        self.assertEqual(self.tureen('chat', 'And?', '--continue', session)[0], statuses.OK)
        self.assertEqual((self.made()[1]['project_id'], self.made()[1]['request']['target']), (project, TWO))
        self.engine.delete_project({'id': project})
        self.assertEqual(self.tureen('chat', 'And?', '--continue', session)[0], statuses.OK)
        self.assertEqual((self.made()[0]['projectId'], self.made()[1]['project_id']), (None, None))


class WonTests(Case):
    """What the command names itself is used in place of the default: the model, the agent, the folder, and more."""

    def setUp(self):
        super().setUp()
        for path in (self.work, self.other):
            self.db.folders.add(path, trust='ask')
        self.project = self.put(folder=self.work, folders=[self.other], defaults={
            'agent': self.agent_of({'target': TWO, 'tools': ['read', 'kit_read'], 'system': 'Be brief.', 'thinking': True,
                                    'settings': {'limits.max_turns': 5}}), 'instructions': 'Use metric units.'})

    def ran(self, *argv):
        self.answers()
        status, out, err = self.tureen('run', 'Look.', '--project', 'Heron', *argv)
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        session, row = self.made()
        self.assertEqual(session['projectId'], self.project)
        self.assertIn('Use metric units.', self.calls[-1]['messages'][0]['content'])
        return session, row['request']

    def test_the_model(self):
        session, request = self.ran(*MODEL)
        self.assertEqual((request['target'], request['tools'], request['system']), (ONE, ['read', 'kit_read'], 'Be brief.'))
        self.assertNotIn(PART, session['settings'])

    def test_the_agent(self):
        self.engine.put_agent({'document': {'format': 1, 'name': 'Kestrel', 'system': 'Be plain.', 'target': ONE, 'tools': ['kit_read']}})
        session, request = self.ran('--agent', 'Kestrel')
        self.assertEqual((request['target'], request['tools'], request['system'], request['folder']),
                         (ONE, ['kit_read'], 'Be plain.', self.work))
        self.assertEqual((session['settings']['agent']['name'], session['settings'].get('overrides')), ('Kestrel', None))
        self.assertNotIn(PART, session['settings'])

    def test_the_folder_the_further_ones_staying(self):
        own_folder = os.path.join(self.root, 'own')
        os.makedirs(own_folder)
        self.db.folders.add(own_folder, trust='ask')
        _session, request = self.ran('--folder', own_folder)
        self.assertEqual((request['folder'], request['allowedFolders']), (own_folder, [self.other]))

    def test_the_tools_and_the_system_prompt(self):
        _session, request = self.ran('--system', 'Be loud.', '--tools', 'kit_read,kit_store')
        self.assertEqual((request['system'], request['tools'], request['target']), ('Be loud.', ['kit_read', 'kit_store'], TWO))

    def test_a_default_never_has_a_command_ask_less_than_the_person_s_settings_for_one(self):
        self.db.settings.set('approval.read', 'always', profile='cli')
        lax = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'settings': {
            'approval.read': 'never', 'limits.max_turns': 5}}})['agent']
        self.put('Lax', defaults={'agent': self.agent_of({}, lax['id'])})
        self.answers()
        status, _out, err = self.tureen('run', 'Look.', '--project', 'Lax', *MODEL)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.made()[0]['settings']['overrides'], {'limits.max_turns': 5})
        self.assertIn('Not taken from the project’s default, because you would be asked less than your own settings say:', err)


class FolderTests(Case):
    def test_a_folder_not_granted_is_asked_about_on_the_terminal_and_a_no_starts_nothing(self):
        self.put(folder=self.work, folders=[self.other])
        before = self.rows()
        self.nothing(before, 'run', 'Look.', '--project', 'Heron', *MODEL)  # nobody to ask
        for screen in (Screen(self),):
            self.nothing(before, 'run', 'Look.', '--project', 'Heron', *MODEL, screen=screen, steps=(b'n\n',))
            self.assertIn(self.work, screen.text())
        self.assertEqual(self.db.folders.folders(), [])
        self.answers()
        screen = Screen(self)
        status, out, err = self.tureen('run', 'Look.', '--project', 'Heron', *MODEL, screen=screen, steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertEqual((self.request()['folder'], self.request()['allowedFolders']), (self.work, [self.other]))
        self.assertEqual([grant['path'] for grant in self.request()['runGrants']], [self.work, self.other])
        self.assertEqual(self.db.folders.folders(), [])  # for this run alone

    def test_a_folder_that_is_gone_is_said(self):
        for path in (self.work, self.other):
            self.db.folders.add(path, trust='ask')
        self.put(folder=self.work, folders=[self.other])
        os.rmdir(self.other)
        self.answers(2)
        status, _out, err = self.tureen('run', 'Look.', '--project', 'Heron', *MODEL)
        self.assertEqual(status, statuses.OK, err)
        self.assertIn(f'tureen: Left out, as it is not there any more: the project’s folder {self.other}\n', err)
        self.assertNotIn('allowedFolders', self.request())
        os.rmdir(self.work)
        err = self.nothing(self.rows(), 'run', 'Look.', '--project', 'Heron', *MODEL, status=statuses.USAGE)
        self.assertEqual(err, f'tureen: The project’s folder {self.work} is not there any more. Name another with --folder.\n')
        self.db.folders.add(self.other_home(), trust='ask')
        status, out, err = self.tureen('run', 'Look.', '--project', 'Heron', *MODEL, '--folder', self.other_home())
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertNotIn('Name another', err)
        self.assertEqual(self.request()['folder'], self.other_home())

    def other_home(self):
        path = os.path.join(self.root, 'named')
        os.makedirs(path, exist_ok=True)
        return path


class ModelTests(Case):
    """A default model that is gone, or whose host leads to a far or a paid place now. Nothing is passed to another by itself."""

    def commands(self):
        """Each command that takes a default model, with its project's name."""
        for kind, argv in (('chat', ('chat', 'Hi.')), ('decision', DECIDE), ('image', self.picture()), ('agent', ('run', 'Look.'))):
            self.put(f'{kind} project', defaults={'agent': self.agent_of({'target': ONE})} if kind == 'agent' else self.models(**{kind: ONE}))
            yield kind, (*argv, '--project', f'{kind} project')

    def goes(self, kind, argv):
        if kind in ('chat', 'agent'):
            self.answers()
        status, _out, err = self.tureen(*argv, *OTHER)
        self.assertEqual(status, statuses.OK, err)

    def test_one_that_is_gone_is_named_and_with_the_model_named_it_goes_on(self):
        commands = list(self.commands())
        self.there.discard('one')
        for kind, argv in commands:
            with self.subTest(kind=kind):
                err = self.nothing(self.rows(), *argv)
                self.assertEqual(err, 'tureen: The project’s model one on Local is gone.\n'
                                      'tureen: Name a model with --host and --model, or a role with --role, to go on.\n')
                self.goes(kind, argv)

    def test_one_whose_host_moved_away_or_is_paid_now_names_both_and_with_the_model_named_it_goes_on(self):
        commands = list(self.commands())
        for named, words, moved in (('away', AWAY, dict(address=FAR)), ('paid', PAID, dict(address=NEAR, paid=True))):
            self.host_is(**moved)
            for kind, argv in commands:
                with self.subTest(kind=kind, now=named):
                    err = self.nothing(self.rows(), *argv)
                    self.assertIn(f'one on Local, at {moved["address"]}', err)
                    self.assertIn(words, err)
                    if named == 'away':
                        self.assertIn(f'In place of the same model at {NEAR}.', err)
                    self.assertTrue(err.endswith('tureen: Name a model with --host and --model, or a role with --role, to go on.\n'), err)
                    self.goes(kind, argv)

    def test_one_moved_between_the_send_and_the_tool_s_call_is_not_asked(self):
        """The second check, as the tool reaches its host: what was sent was right when it was sent."""
        self.put(defaults=self.models(decision=ONE, image=ONE))
        touched = self.touched()
        for step in ('before_check', 'checked'):
            whole = getattr(tools._AsksAModel, step)

            def moved(tool, *args, _whole=whole, **named):
                self.host_is()
                touched.clear()
                return _whole(tool, *args, **named)
            for argv in (DECIDE, self.picture()):
                with self.subTest(argv=argv[0], step=step):
                    self.host_is(NEAR)
                    with patch.object(tools._AsksAModel, step, moved):
                        status, out, err = self.tureen(*argv, '--project', 'Heron')
                    self.assertEqual((status, out), (statuses.FAILED, ''))
                    self.assertTrue(err.endswith(
                        'one on Local is not what the project’s default was saved with, and you have not said yes to it. Nothing was sent to '
                        'it. Name a model with --model, or change the project’s defaults in Tureen’s window.\n'), err)
                    self.assertEqual(touched, [])

    def test_one_of_no_project_moved_so_says_to_send_it_again_which_then_goes(self):
        for argv in (DECIDE, self.picture()):
            whole = tools._AsksAModel.checked

            def moved(tool, *args, _whole=whole, **named):
                self.host_is()
                return _whole(tool, *args, **named)
            with self.subTest(argv=argv[0]):
                self.host_is(NEAR)
                with patch.object(tools._AsksAModel, 'checked', moved):
                    status, out, err = self.tureen(*argv, *MODEL)
                self.assertEqual((status, out), (statuses.FAILED, ''))
                self.assertTrue(err.endswith('one on Local is not what it was when this was sent. Nothing was sent to it. Send it again to use it as '
                                             'it is now.\n'), err)
                status, _out, err = self.tureen(*argv, *MODEL)
                self.assertEqual(status, statuses.OK, err)

    def test_no_host_is_asked_anything_before_one_that_moved_or_is_paid_is_refused(self):
        commands = [(kind, argv) for kind, argv in self.commands()]
        commands += [('chat with a tool', ('chat', 'Hi.', '--tool', 'kit_read', '--project', 'chat project')),
                     ('chat with a document', ('chat', 'Hi.', '--document', self.file('a.pdf', test_cli_chat.TWO_PAGES), '--project', 'chat project'))]
        touched = self.touched()
        for moved in (dict(address=FAR), dict(address=NEAR, paid=True)):
            self.host_is(**moved)
            for kind, argv in commands:
                with self.subTest(kind=kind, **moved):
                    self.nothing(self.rows(), *argv)
                    self.assertEqual(touched, [])
        self.host_is(NEAR)  # as it was: each is looked at, so what is counted is what is asked
        for kind, argv in commands:
            with self.subTest(kind=kind):
                if kind not in ('decision', 'image'):
                    self.answers()
                self.tureen(*argv)
                self.assertNotEqual(touched, [])
                touched.clear()

    def test_what_judges_them_loads_no_provider_and_no_toolkit(self):
        script = ('import json, sys\nimport src.cli.in_project, src.cli.runner, src.project_giving, src.engine.project_models\n'
                  'print(json.dumps(sorted(sys.modules)))')
        found = subprocess.run([sys.executable, '-c', script], cwd=test_cli_chat.ROOT, capture_output=True, text=True, timeout=60,
                               env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertEqual([name for name in json.loads(found.stdout) if name.startswith(
            ('src.providers.', 'src.engine.engine', 'gi.repository.Gio', 'gi.repository.Gtk', 'gi.repository.Soup'))], [])
        self.put(defaults=self.models(chat=ONE))  # nor as it judges
        self.host_is()
        with patch('src.engine.project_models.facts', side_effect=AssertionError('The engine\u2019s facts.')), \
                patch('src.engine.project_models.type_name', side_effect=AssertionError('The engine\u2019s names.')):
            self.nothing(self.rows(), 'chat', 'Hi.', '--project', 'Heron')

    def test_the_engine_judges_again_as_the_message_comes(self):
        self.put(defaults=self.models(chat=ONE))
        judged = in_project.judged

        def then_moved(*args):
            judged(*args)
            self.host_is()
        with patch.object(in_project, 'judged', then_moved):
            err = self.nothing(self.rows(), 'chat', 'Hi.', '--project', 'Heron')
        self.assertIn(AWAY, err)
        self.assertTrue(err.endswith('tureen: Name a model with --host and --model, or a role with --role, to go on.\n'), err)

    def test_with_a_model_named_the_default_agent_s_own_is_not_looked_at_judged_or_said(self):
        self.put(defaults={'agent': self.agent_of({'target': ONE})})
        self.there.discard('one')
        asked, judged = [], []
        listed, asks = project_giving.listed, project_models.asks
        for moved in (dict(address='http://localhost:9'), dict(address=FAR), dict(address=NEAR, paid=True)):
            self.host_is(**moved)
            self.answers()
            with self.subTest(**moved), \
                    patch.object(project_giving, 'listed', lambda engine, host, model, kind: asked.append(model) or listed(engine, host, model, kind)), \
                    patch('src.engine.project_models.asks', lambda entry, now: judged.append(entry) or asks(entry, now)):
                status, out, err = self.tureen('run', 'Look.', '--project', 'Heron', *OTHER)
            self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
            # The model named is looked at as what it is now, for the run to keep; nothing of the default agent's is.
            self.assertEqual((asked, {(entry['hostId'], entry['model']) for entry in judged}), ([], {('b52e', 'two')}))
            judged.clear()
            self.assertNotIn('was saved', err)
            self.assertNotIn('Local', err)

    def test_the_model_is_judged_before_a_folder_is_asked_about(self):
        self.put(folder=self.work, folders=[self.other], defaults={'agent': self.agent_of({'target': ONE})})
        self.host_is()
        screen = Screen(self)
        self.nothing(self.rows(), 'run', 'Look.', '--project', 'Heron', screen=screen)
        self.assertNotIn(self.work, screen.text())

    def test_a_role_named_is_used_in_place_of_a_default_moved_away(self):
        self.db.settings.bind_role('writer', 'b52e', 'two')
        self.db.settings.bind_role('illustrator', 'b52e', 'two')
        self.db.settings.bind_role('judge', 'b52e', 'two')
        commands = list(self.commands())
        self.host_is()
        for kind, argv in commands:
            with self.subTest(kind=kind):
                if kind in ('chat', 'agent'):
                    self.answers()
                status, _out, err = self.tureen(*argv, '--role', {'decision': 'judge', 'image': 'illustrator'}.get(kind, 'writer'))
                self.assertEqual(status, statuses.OK, err)
                session, row = self.made()
                self.assertNotIn(PART, session['settings'] or {})
                if kind in ('chat', 'agent'):
                    self.assertEqual(row['request']['target'], TWO)
                else:
                    self.assertEqual(self.asked_model(self.decide if kind == 'decision' else self.image), 'two')

    def test_a_call_with_no_project_is_judged_as_before_which_is_not_at_all(self):
        self.host_is(paid=True)
        for argv, mock in ((DECIDE, self.decide), (self.picture(), self.image)):
            self.assertEqual(self.tureen(*argv, *MODEL)[0], statuses.OK)
            self.assertEqual(mock.call_count, 1)
            # And in a project of which the call takes no default.
            self.engine.get_project({'name': 'Bare'}) or self.put('Bare')
            self.assertEqual(self.tureen(*argv, *MODEL, '--project', 'Bare')[0], statuses.OK)
            self.assertEqual(mock.call_count, 2)

    def test_a_role_s_model_that_is_gone_or_moved_is_refused_with_the_session_s_own_model_named_too(self):
        self.put(defaults={'agent': self.agent_of({'target': ONE, 'roles': {'writer': TWO}})})
        argv = ('run', 'Look.', '--project', 'Heron', *MODEL)
        self.answers()
        self.assertEqual(self.tureen(*argv)[0], statuses.OK)
        self.assertEqual(self.made()[0]['settings'][PART]['roles'], {'writer': {**TWO, **FACTS}})
        self.assertNotIn('target', self.made()[0]['settings'][PART])
        self.host_is(host_id='b52e', name='OpenRouter')
        err = self.nothing(self.rows(), *argv)
        self.assertIn('two on OpenRouter', err)
        self.assertTrue(err.endswith('tureen: Name an agent with --agent to go on, or change the project’s defaults in Tureen’s window.\n'), err)
        self.host_is(NEAR, 'b52e', 'OpenRouter')  # one far or paid is not asked whether it has the model
        self.there.discard('two')
        err = self.nothing(self.rows(), *argv)
        self.assertEqual(err.splitlines()[0], 'tureen: The project’s model for the role writer, two on OpenRouter, is gone.')

    def test_a_deleted_agent_s_model_is_not_passed_over(self):
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'target': TWO}})['agent']
        self.put(defaults={'agent': self.agent_of({}, kept['id'])})
        self.engine.delete_agent({'id': kept['id']})
        err = self.nothing(self.rows(), 'run', 'Look.', '--project', 'Heron')
        self.assertIn('tureen: The project’s agent “Den” is gone, and with it its model two on OpenRouter.\n', err)
        self.answers()
        self.assertEqual(self.tureen('run', 'Look.', '--project', 'Heron', *MODEL)[0], statuses.OK)


class ContinueTests(Case):
    """A session gone on with by `--continue`, whose host is another than it knew: judged by the engine, and said in a command's words. A
    model the command names goes on, as its host is now."""
    LAST = ('tureen: Name a model with --host and --model, or a role with --role, to go on.\n'
            'tureen: Or continue this session in Tureen’s window, where you are asked.\n')
    SENT = 'This is not what it was when the last message was sent. Nothing has been sent.'

    def refused_turn(self, session, *argv, first=ASKED):
        err = self.nothing(self.rows(), 'chat', 'And?', '--continue', session, *argv)
        self.assertIn(first, err)
        self.assertTrue(err.endswith(self.LAST), err)
        self.assertNotIn('Send a message', err)
        return err

    def begun(self, project=None):
        """A session of a command's, begun near, in a project with a model for chats or in none."""
        self.answers()
        status, _out, err = self.tureen('chat', 'Hi.', *(('--project', project) if project else MODEL))
        self.assertEqual(status, statuses.OK, err)
        return self.last()['contextId']

    def goes_on(self, session, *argv):
        self.answers()
        status, _out, err = self.tureen('chat', 'And?', '--continue', session, *argv)
        self.assertEqual((status, err), (statuses.OK, ''))
        return self.db.runs.get_run(self.last()['id'])['request'][project_models.SENT]

    def test_a_command_s_own_model_goes_on_and_the_session_s_is_refused(self):
        self.put(defaults=self.models(chat=ONE))
        self.answers(3)
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', 'Heron')[0], statuses.OK)
        session = self.last()['contextId']
        self.assertEqual(self.tureen('chat', 'And?', '--continue', session, *OTHER)[0], statuses.OK)  # as near as the default's
        self.assertEqual(self.request()['target'], TWO)
        self.assertEqual(self.tureen('chat', 'And?', '--continue', session, *MODEL)[0], statuses.OK)
        self.host_is()
        self.assertIn('one on Local', self.refused_turn(session, first=self.SENT))

    def test_a_window_s_ends_with_the_status_of_a_refusal(self):
        params = test_project_models.says(chat_params(self.settings('one'), 'Hello', [], None),
                                          {'project': self.put(), 'target': {**ONE, **FACTS}})
        self.answers()
        session = self.ends(params)['contextId']
        self.assertEqual(self.engine.get_session({'contextId': session})['origin'], HISTORY)
        self.host_is()
        self.refused_turn(session)

    def test_with_no_project_and_with_a_tool_too_no_host_is_asked_anything(self):
        self.put(defaults=self.models(chat=ONE))
        pdf = os.path.join(self.root, 'one.pdf')
        with open(pdf, 'wb') as file:
            file.write(a_pdf('Words.'))
        for project, first in ((None, self.SENT), ('Heron', ASKED)):
            with self.subTest(project=project):
                self.host_is(NEAR)
                session = self.begun(project)
                self.host_is()
                touched = self.touched()
                for more in ((), ('--tool', 'kit_read'), ('--document', pdf)):
                    self.refused_turn(session, *more, first=first)
                self.assertEqual(touched, [])

    def test_a_far_and_paid_model_named_goes_on_and_is_what_the_next_one_goes_by(self):
        self.put(defaults=self.models(chat=ONE))
        for project in (None, 'Heron'):
            with self.subTest(project=project):
                self.host_is(NEAR)
                session = self.begun(project)
                self.host_is(paid=True)
                self.refused_turn(session, first=self.SENT if project is None else ASKED)
                now = [{**ONE, **FACTS, 'address': FAR, 'near': False, 'paid': True}]
                self.assertEqual(self.goes_on(session, *MODEL), now)
                self.assertEqual(self.goes_on(session), now)
                self.assertEqual(self.goes_on(session, '--tool', 'kit_read'), now)
                self.host_is('https://third.invalid/v1', paid=True)
                self.refused_turn(session, first=self.SENT)
                self.refused_turn(session, '--tool', 'kit_read', first=self.SENT)

    def test_a_role_named_is_the_person_s_word_for_the_model_it_is_bound_to_now(self):
        session = self.begun()
        self.db.settings.bind_role('writer', 'a41d', 'one')
        self.host_is(paid=True)
        before, calls = self.rows(), self.asked_hosts()
        for more in ((), ('--tool', 'kit_read')):
            status, out, err = self.marked('chat', 'And?', '--continue', session, '--role', 'writer', *more)
            self.assertEqual((status, out), (statuses.REFUSED, ''), err)
        self.assertEqual((self.rows(), self.asked_hosts()), (before, calls))
        self.assertEqual(self.goes_on(session, '--role', 'writer'), [{**ONE, **FACTS, 'address': FAR, 'near': False, 'paid': True}])
        self.db.settings.bind_role('writer', 'b52e', 'two')  # another model since, whose host changed too
        self.host_is('https://third.invalid/v1', host_id='b52e', name='OpenRouter')
        self.assertEqual(self.goes_on(session, '--role', 'writer'), [{**TWO, **FACTS, 'address': 'https://third.invalid/v1', 'near': False}])

    def test_what_an_early_run_kept_is_found_behind_many_later_ones(self):
        """The engine's look goes over every run of the session, and the command goes by it."""
        session = self.begun()
        first = self.last()['id']
        for _each in range(24):  # runs from before a run kept where it was sent
            self.answers()
            self.ends(chat_params(self.settings('one'), 'And?', [], session))
        with self.db._get_conn() as conn:
            conn.execute("UPDATE runs SET request=json_remove(request, '$.sentFor') WHERE session_id=? AND id<>?", (session, first))
            conn.commit()
        self.host_is()
        touched = self.touched()
        for more in ((), ('--tool', 'kit_read')):
            self.refused_turn(session, *more, first=self.SENT)
        self.assertEqual(touched, [])

    def test_one_an_agent_started_names_no_model_for_the_person(self):
        session = self.begun()
        self.host_is(paid=True)
        before, calls = self.rows(), self.asked_hosts()
        for argv in ((), MODEL, ('--tool', 'kit_read', *MODEL)):
            with self.subTest(argv=argv):
                status, out, err = self.marked('chat', 'And?', '--continue', session, *argv)
                self.assertEqual((status, out), (statuses.REFUSED, ''), err)
        self.assertEqual((self.rows(), self.asked_hosts()), (before, calls))
        self.refused_turn(session, first=self.SENT)

    def test_a_compact_ends_with_the_status_of_a_refusal(self):
        session = self.begun()
        self.host_is()
        with patch.object(Look, 'worth', property(lambda _look: True)):
            before, calls = self.rows(), self.asked_hosts()
            status, _out, err = self.tureen('history', 'compact', session)
        self.assertEqual((status, self.rows(), self.asked_hosts()), (statuses.REFUSED, before, calls))
        self.assertIn(self.SENT, err)
        self.assertTrue(err.endswith('tureen: To go on, continue this session in Tureen’s window, where you are asked.\n'), err)

    def test_a_rebuild_whose_writer_s_host_moved_asks_it_nothing_and_ends_with_the_status_of_a_refusal(self):
        session = self.begun()
        for _each in range(4):
            self.goes_on(session)
        self.db.settings.set(SUMMARY_MODEL, TWO)
        with patch.object(Look, 'worth', property(lambda _look: True)):
            self.answers()
            status, _out, err = self.tureen('history', 'compact', session)
            self.assertEqual(status, statuses.OK, err)
            self.host_is(host_id='b52e', name='OpenRouter')
            touched = self.touched()
            for more, wanted in (('--dry-run', statuses.OK), (None, statuses.REFUSED)):
                status, _out, err = self.tureen('history', 'compact', session, '--rebuild', *([more] if more else []))
                self.assertEqual((status, touched), (wanted, []), err)
            self.assertIn('Model for Compact: two on OpenRouter', err)
            status, out, err = self.tureen('history', 'compact', session, '--rebuild', '--dry-run')
            self.assertEqual((status, touched), (statuses.OK, []), err)
            self.assertIn('Nothing is asked of it, and the compact is refused here', ' '.join((out + err).split()))
            status, out, err = self.tureen('history', 'compact', session, '--rebuild', '--dry-run', '--json')
            self.assertEqual((status, touched), (statuses.OK, []), err)
            look = json.loads(out)
            self.assertEqual((look['writerChanged'], 'requests' in look), (True, False))
            self.host_is(NEAR, host_id='b52e', name='OpenRouter')
            status, out, err = self.tureen('history', 'compact', session, '--rebuild', '--dry-run', '--json')
            look = json.loads(out)
            self.assertEqual((status, 'writerChanged' in look, 'requests' in look), (statuses.OK, False, True), err)

    def test_so_does_one_a_model_for_compact_is_to_write_where_the_session_s_own_would_in_its_place(self):
        session = self.begun()
        self.db.settings.set(SUMMARY_MODEL, TWO)
        self.host_is()  # the session's own
        with patch.object(Look, 'worth', property(lambda _look: True)):
            before, calls = self.rows(), self.asked_hosts()
            status, _out, err = self.tureen('history', 'compact', session)
        self.assertEqual((status, self.rows(), self.asked_hosts()), (statuses.REFUSED, before, calls))
        self.assertIn('The model of this session: one on Local', err)
        self.assertNotIn('OpenRouter', err)


class RecipeTests(Case):
    def test_a_recipe_s_run_is_the_project_s_and_takes_none_of_its_defaults(self):
        self.db.folders.add(self.work, trust='ask')
        add_collection(self.db, 'papers')
        project = self.put(folder=self.work, collectionIds=['papers'], defaults={
            'agent': self.agent_of({'target': TWO, 'settings': {'limits.max_turns': 5}}), 'instructions': 'Use metric units.'})
        self.db.notes.add('Tests run with make check.', Place(None, project), PERSON)
        everywhere = self.db.rules.add(kind='tool', tool='kit_network')
        self.engine.add_never({'project': project, 'from': {'rule': str(everywhere)}})
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.keep(prompted('Say it.', tools=['kit_read', 'search_collection']))
        self.keep(steps(('kit_network', {'url': 'https://a.invalid'}), name='Fetch'))
        self.replies([piece('Said.'), {**done(), 'cost': 0.25}])
        status, out, err = self.tureen('recipe', 'run', 'Asked', '--project', 'Heron')
        self.assertEqual((status, out), (statuses.OK, 'Said.\n'), err)
        session, row = self.made()
        self.assertEqual((session['projectId'], row['project_id'], row['kind']), (project, project, 'recipe'))
        self.assertNotIn('folder', row['request'])
        self.assertNotIn(PART, session['settings'] or {})
        self.assertNotIn(project_words.FIELD, str(session['settings']))
        sent = str(self.calls[-1])
        for words in ('Use metric units.', 'make check', self.work):
            self.assertNotIn(words, sent)
        self.assertIn('papers', sent)
        self.assertEqual(self.calls[-1]['model'], 'one')
        self.assertEqual([each['contextId'] for each in self.on_page(project)], [session['contextId']])
        self.assertAlmostEqual(self.engine.project_overview({'id': project})['spending']['all']['cost'], 0.25)
        status, _out, err = self.tureen('recipe', 'run', 'Fetch', '--project', 'Heron')  # the project's Never, over the rule for everywhere
        self.assertNotEqual(status, statuses.OK)
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.host_is()  # nor is it asked about a default's model
        self.replies([piece('Said.'), done()])
        self.assertEqual(self.tureen('recipe', 'run', 'Asked', '--project', 'Heron')[0], statuses.OK)


class SeenTests(Case):
    """The first table: what becomes of a command's session in a project."""

    def every(self):
        """Each command, so that it starts a session: (its name, argv)."""
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.keep(steps(('kit_read', {'key': 'a'})))
        for name, argv in (('chat', ('chat', 'Hi.', *MODEL)), ('decide', (*DECIDE, *MODEL)), ('image', self.picture(*MODEL)),
                           ('run', ('run', 'Look.', *MODEL)), ('recipe', ('recipe', 'run', 'Replay'))):
            if name in ('chat', 'run'):
                self.answers()
            yield name, (*argv, '--project', 'Heron')

    def sidebars(self):
        """What the history lists for the sidebars, by its groups' projects."""
        found = self.engine.sessions_overview({})
        return {**{row['contextId']: None for section in found['sections'] if section['name'] != 'drafts' for row in section['items']},
                **{row['contextId']: group['projectId'] for group in found['projects'] for row in group['sessions']}}

    def test_on_the_page_with_the_day_and_in_no_sidebar_until_it_is_saved(self):
        project = self.put()
        for name, argv in self.every():
            with self.subTest(name=name):
                self.assertEqual(self.tureen(*argv)[0], statuses.OK)
                session = self.last()['contextId']
                self.assertNotIn(session, self.sidebars())
                row, = [each for each in self.on_page(project) if each['contextId'] == session]
                self.assertEqual(row['origin'], 'cli')
                day = self.removal(row)
                self.assertAlmostEqual(day, time.time() + 30 * 86400, delta=WAIT * 3)
                before = self.rows()[0]
                if name in ('chat', 'run'):
                    self.answers()
                self.assertEqual(self.tureen(*argv, '--save')[0], statuses.OK)
                self.assertEqual(self.rows()[0], before + 1)
                saved_one = self.last()['contextId']
                row, = [each for each in self.on_page(project) if each['contextId'] == saved_one]
                self.assertNotIn('removedAt', row)
                # A saved decision or image, a call of one tool, is in no sidebar with a project as with none.
                self.assertEqual(self.sidebars().get(saved_one, 'none'), 'none' if name in ('decide', 'image') else project)

    def removal(self, row):
        return own.seconds(row['removedAt'])

    def test_the_cost_of_each_command_counts_until_the_sweep_takes_its_session(self):
        project = self.put()

        def spent():
            return self.engine.project_overview({'id': project}).get('spending', {}).get('all')
        for name, argv in self.every():
            if name in ('run', 'recipe'):
                continue  # `run`'s is the next test's, a recipe's `RecipeTests`'
            with self.subTest(name=name):
                if name == 'chat':  # its cost is one Tureen does not keep: counted as not known
                    self.replies([piece('Done.'), {**done(), 'cost': 0.5}])
                    self.script.pop(0)
                self.assertIsNone(spent())
                self.assertEqual(self.tureen(*argv)[0], statuses.OK)
                self.assertEqual((spent()['runs'], spent()['unknown']), (1, 1 if spent()['known'] == 0 else 0))
                aged(self.db, self.last()['contextId'], time.time() - 31 * 86400)
                self.assertEqual(self.runtime.engine.sweep_activity(time.time()), 1)
                self.assertEqual((self.on_page(project), spent()), ([], None))

    def test_the_day_is_the_sweep_s_own_and_it_takes_the_cost_with_the_session(self):
        project = self.put()
        self.replies([piece('Done.'), {**done(), 'cost': 0.5}])
        self.assertEqual(self.tureen('run', 'Look.', *MODEL, '--project', 'Heron')[0], statuses.OK)
        session = self.last()['contextId']
        self.assertAlmostEqual(self.engine.project_overview({'id': project})['spending']['all']['cost'], 0.5)
        at = time.time() - 3 * 86400
        aged(self.db, session, at)
        for days in (30, 4):
            self.db.settings.set(KEEP_DAYS, days)
            row, = self.on_page(project)
            day = self.removal(row)
            self.assertAlmostEqual(day, at + days * 86400, delta=1)
            self.assertEqual(self.runtime.engine.sweep_activity(day - 2), 0)
        self.assertEqual(self.runtime.engine.sweep_activity(day + 2), 1)
        self.assertEqual((self.on_page(project), self.engine.project_overview({'id': project})), ([], {}))
        self.answers()
        self.assertEqual(self.tureen('run', 'Look.', *MODEL, '--project', 'Heron')[0], statuses.OK)
        self.db.settings.set(KEEP_DAYS, 0)  # for ever
        self.assertNotIn('removedAt', self.on_page(project)[0])

    def test_a_project_changes_nothing_in_the_indicator(self):
        """There while it waits for the window, and not while it works."""
        self.put()
        attention = self.engine.sessions_attention
        for argv, more in ((argv, more) for argv in (('run', 'Fetch.'), ('chat', 'Fetch.', '--tool', 'kit_network')) for more in ((), ('--project', 'Heron'))):
            with self.subTest(argv=argv[0], more=more):
                working, waiting = [], []

                def reply(_kwargs, calls):
                    working.append(attention({})['sessions'])
                    return iter([piece(calls=calls) if calls else piece('Fetched.'), done()])
                self.script += [lambda kwargs: reply(kwargs, [call('kit_network', url='https://example.org/')]), lambda kwargs: reply(kwargs, [])]

                def window():
                    task = until(lambda: next((task for task in self.tasks() if task['status']['state'] in rec.WAITING), None), WAIT)
                    waiting.append((task['contextId'], attention({})))
                    self.respond(task['id'], 'allow_once')
                thread = threading.Thread(target=window, daemon=True)
                wait = approver.Window.answer

                def asked(self_, question):
                    thread.start()
                    return wait(self_, question)
                with patch.object(approver.Window, 'answer', asked):
                    status, _out, err = self.tureen(*argv, *MODEL, '--ask-window', *more)
                thread.join(WAIT)
                self.assertEqual(status, statuses.OK, err)
                (session, seen), = waiting
                self.assertEqual(([each['contextId'] for each in seen['sessions']], seen['waiting']), ([session], 1))
                self.assertEqual((working, attention({})['sessions']), ([[], []], []))


class KeptTests(Case):
    """The second table: what `--no-log`, and Record commands switched off, keep, each by itself."""

    def watched(self, project):
        """What there is while a command works: (its sessions on the page, runs, run_instructions). Spending counts a run once it has ended."""
        seen = []

        def look(*_args, **_named):
            self.assertEqual(self.engine.project_overview({'id': project}), self.spent)
            seen.append((len(self.on_page(project)), *self.rows()[1:3]))
        return seen, look

    def commands(self, look):
        def reply(_kwargs):
            look()
            return iter([piece('Done.'), {**done(), 'cost': 0.25}])

        def asked(answer):
            def ask(*_args, **_named):
                look()
                return answer
            return ask
        self.decide.side_effect = asked(DECIDED)
        self.image.side_effect = asked(DRAWN)
        for name, argv in (('chat', ('chat', 'Hi.')), ('decide', DECIDE), ('image', self.picture()), ('run', ('run', 'Look.')),
                           ('recipe run', ('recipe', 'run', 'Asked'))):
            if name in ('chat', 'run', 'recipe run'):
                self.script.append(reply)
            self.spent = self.engine.project_overview({'id': self.engine.get_project({'name': 'Heron'})['id']})  # as the command begins
            yield name, (*argv, *(() if name == 'recipe run' else MODEL))

    def files(self) -> list:
        """The files of artifacts there are."""
        return [name for _folder, _folders, names in os.walk(self.db.artifacts.folder) for name in names]

    def none_left(self):
        """The command gone, as its process is once it has ended: nothing of it is anywhere."""
        self.command_client.close()
        until(lambda: self.rows() == [0] * len(COUNTED), WAIT, f'Something was kept: {self.rows()}')
        until(lambda: not self.files(), WAIT, f'A file was kept: {self.files()}')
        self.command_client = test_tool_run.ToolCase.client_of(self, 'command')

    def test_no_log_keeps_nothing_of_a_chat_a_decision_and_an_image(self):
        project = self.put()
        seen, look = self.watched(project)
        for name, argv in self.commands(look):
            if name in ('run', 'recipe run'):
                self.script.clear()
                continue
            with self.subTest(name=name):
                self.assertEqual(self.engine.project_overview({'id': project}), {})
                status, _out, err = self.tureen(*argv, '--project', 'Heron', '--no-log')
                self.assertEqual(status, statuses.OK, err)
                self.none_left()
                self.assertEqual(seen.pop()[:2], (1, 1))
                self.assertEqual((self.on_page(project), self.engine.project_overview({'id': project})), ([], {}))

    def test_record_commands_off_keeps_nothing_of_any_command_and_save_keeps_it(self):
        self.engine.set_setting({'key': RECORD_COMMANDS, 'value': False})
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.keep(prompted('Say it.'))
        project = self.put()
        seen, look = self.watched(project)
        for more in ((), ('--project', 'Heron')):
            for name, argv in self.commands(look):
                with self.subTest(name=name, more=more):
                    status, _out, err = self.tureen(*argv, *more)
                    self.assertEqual(status, statuses.OK, err)
                    self.none_left()
                    # A run keeps what its model was sent while it is there, and nothing of it afterwards.
                    self.assertEqual(seen.pop(), (len(more) // 2, 1, 1 if name in ('run', 'recipe run') else 0))
                    self.assertEqual((self.on_page(project), self.engine.project_overview({'id': project})), ([], {}))
        for name, argv in self.commands(look):
            with self.subTest(saved=name):
                before = self.rows()[0]
                self.assertEqual(self.tureen(*argv, '--project', 'Heron', '--save')[0], statuses.OK)
                self.command_client.close()
                self.command_client = test_tool_run.ToolCase.client_of(self, 'command')
                self.assertEqual((self.rows()[0], len(self.on_page(project))), (before + 1, before + 1))

    def test_no_log_is_refused_for_a_run_and_a_recipe_with_a_project_or_none(self):
        self.keep(prompted('Say it.'))
        self.put()
        before = self.rows()
        for argv, words in ((('run', 'Look.', *MODEL), run.no_log_words()), (('recipe', 'run', 'Asked'), recipe.no_log_words())):
            for more in ((), ('--project', 'Heron')):
                self.assertEqual(self.nothing(before, *argv, '--no-log', *more, status=statuses.USAGE), f'tureen: {words}\n')


class ListTests(Case):
    def listed(self, *more):
        status, out, err = self.tureen('projects', 'list', *more)
        self.assertEqual(status, statuses.OK, err)
        return out, err

    def test_the_active_first_then_the_archived_marked_and_no_description(self):
        self.assertEqual(self.listed(), ('', 'tureen: There is no project. Projects are made in Tureen’s window.\n'))
        self.assertEqual(json.loads(self.listed('--json')[0]), {'projects': []})
        old = self.put('Old', description='SECRET words')
        self.engine.put_project({'id': old, 'archived': True})
        odd = self.put(ESCAPE, folder=self.work, folders=[self.other], description='SECRET words')
        self.answers()
        self.assertEqual(self.tureen('chat', 'Hi.', *MODEL, '--project', odd)[0], statuses.OK)
        out, err = self.listed()
        rows = [line.split('\t') for line in out.splitlines()]
        self.assertEqual((rows, err), ([['Heron⟨U+001B⟩[31m “x”', self.work, '1', odd], ['Old (archived)', '', '0', old]], ''))
        plain = json.loads(self.listed('--json')[0])['projects']
        self.assertEqual(plain, [
            {'id': odd, 'name': ESCAPE, 'archived': False, 'folder': self.work, 'folders': [self.other], 'sessions': 1},
            {'id': old, 'name': 'Old', 'archived': True, 'folder': None, 'folders': [], 'sessions': 0}])
        self.assertNotIn('SECRET', out + self.listed('--json')[0])

    def test_a_command_the_agent_started_lists_them_and_starts_nothing_in_one(self):
        self.put(defaults=self.models(chat=ONE))
        self.keep(prompted('Say it.'))
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        status, out, err = self.marked('projects', 'list')
        self.assertEqual((status, err, out.split('\t')[0]), (statuses.OK, '', 'Heron'))
        before = self.rows()
        for argv in (('chat', 'Hi.'), DECIDE, self.picture(), ('run', 'Look.', *MODEL), ('recipe', 'run', 'Asked')):
            with self.subTest(argv=argv[0]):
                self.assertEqual(self.marked(*argv, '--project', 'Heron'), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))
        self.assertEqual((self.rows(), self.calls), (before, []))
        status, out, err = self.marked('recipe', 'run', 'Asked', '--explain', '--project', 'Heron')  # it reads alone
        self.assertEqual((status, err), (statuses.OK, ''), out)

    def test_it_is_told_so_before_a_folder_a_model_or_a_question(self):
        gone = os.path.join(self.root, 'gone')
        self.put(folder=self.work, folders=[self.other], defaults={
            **self.models(chat=ONE, decision=ONE, image=ONE), 'agent': self.agent_of({'target': ONE})})
        self.keep(prompted('Say it.'))
        before, touched = self.rows(), self.touched()
        for moved in (NEAR, FAR):
            self.host_is(moved)
            with patch.object(folders, 'ask', side_effect=AssertionError('A question was asked.')):
                for argv in (('chat', 'Hi.', '--tool', 'kit_read'), DECIDE, self.picture(), ('run', 'Look.'), ('run', 'Look.', '--folder', self.other),
                             ('run', 'Look.', '--folder', gone), ('recipe', 'run', 'Asked'), ('recipe', 'run', 'Asked', '--folder', gone)):
                    with self.subTest(argv=argv, moved=moved):
                        self.assertEqual(self.marked(*argv, '--project', 'Heron'), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))
        self.assertEqual((self.rows(), touched), (before, []))


class PlanTests(Case):
    """A project's plans from a terminal. Nothing here starts a run: the runs are rows of their own."""
    TEXT = '# Tides\n\nThe \u200bmoon <b>pulls</b>.\n\n```mermaid name="flow"\n```\n'

    def setUp(self):
        super().setUp()
        self.project = self.put('Heron')

    def plan(self, name, text=None, tasks=(), project=None):
        plan_id = self.engine.put_project_plan({'projectId': project or self.project, 'name': name})['plan']['id']
        if text is not None:
            self.write(plan_id, text)
        if tasks:
            self.engine.change_plan_tasks({'id': plan_id, 'changes': [{'text': words} for words in tasks]})
        return plan_id

    def write(self, plan_id, text):
        newest = self.engine.get_project_plan({'id': plan_id})['newest']
        self.engine.write_plan_version({'id': plan_id, 'text': text, 'from': newest and newest['version']})

    def change(self, plan_id, number, **fields):
        task = next(task for task in self.engine.get_project_plan({'id': plan_id})['tasks'] if task['number'] == number)
        self.engine.change_plan_tasks({'id': plan_id, 'changes': [{'number': number, 'revision': task['revision'], 'state': task['state'], **fields}]})

    def said(self, *argv, status=statuses.OK, out=None):
        """What `tureen projects ARGV` printed and said."""
        found, printed, err = self.tureen('projects', *argv, out=out)
        self.assertEqual(found, status, err)
        return out.getvalue() if out is not None else printed, err

    def test_the_list_has_those_not_finished_and_with_all_the_finished_ones_marked(self):
        self.assertEqual(self.said('plans', 'heron'), ('', 'tureen: This project has no plan. Plans are written in Tureen’s window and by agents.\n'))
        both, listed, done = self.plan(ESCAPE, 'One', ['a', 'b']), self.plan('List', tasks=['a']), self.plan('Over', 'One')
        self.engine.approve_plan_version({'id': both, 'version': 1})
        self.write(both, 'Two')
        self.change(both, 2, status='done')
        self.engine.put_project_plan({'id': done, 'finished': True})
        rows = [['1', 'Heron⟨U+001B⟩[31m “x”', 'v2 Draft · v1 Approved', '1 of 2 done'], ['2', 'List', '', '0 of 1 done']]
        out, err = self.said('plans', 'Heron')
        self.assertEqual(([line.split('\t') for line in out.splitlines()], err), (rows, ''))
        out, _err = self.said('plans', self.project, '--all')
        self.assertEqual([line.split('\t') for line in out.splitlines()], [*rows, ['3', 'Over (finished)', 'v1 Draft', '']])
        for more, ids in (((), [both, listed]), (('--all',), [both, listed, done])):
            found = json.loads(self.said('plans', 'Heron', *more, '--json')[0])
            self.assertEqual(found, {'plans': [plan for plan in self.engine.list_project_plans({'projectId': self.project})['plans'] if plan['id'] in ids]})
        for plan_id in (both, listed):
            self.engine.put_project_plan({'id': plan_id, 'finished': True})
        self.assertEqual(self.said('plans', 'Heron'), ('', 'tureen: Every plan of this project is finished. --all lists them.\n'))
        self.engine.put_project({'id': self.project, 'archived': True})  # read as any
        self.assertEqual(len(self.said('plans', 'HERON', '--all')[0].splitlines()), 3)

    def test_a_project_and_a_plan_are_found_by_what_they_are_named_and_else_those_near_are_said(self):
        first, twelve, last = self.plan('Write the tides', 'first'), self.plan('1', 'by its name alone'), self.plan('012', 'third')
        for named, words in (('1', 'first'), ('2', 'by its name alone'), ('03', 'third'), (twelve, 'by its name alone'), ('WRITE the tides', 'first')):
            with self.subTest(named=named):
                self.assertEqual(self.said('plan', 'Heron', named), (words + '\n', ''))
        self.engine.put_project_plan({'id': last, 'finished': True})  # a finished one is found as any
        self.assertEqual(self.said('plan', 'Heron', '3')[0], 'third\n')
        self.engine.delete_project_plan({'id': first})
        self.assertEqual(self.said('plan', 'Heron', '1')[0], 'by its name alone\n')  # no number 1 any more: a name then
        self.plan('Write the tides', 'first')
        none = 'tureen: This project has no plan {0}. tureen projects plans --all gives its plans.\n'
        self.assertEqual(self.said('plan', 'Heron', 'tides', status=statuses.USAGE), ('', none.format('tides') + 'tureen: Near that name: Write the tides\n'))
        for named in ('99', '9' * 5000, '²', ''):
            self.assertEqual(self.said('plan', 'Heron', named, status=statuses.USAGE), ('', none.format(named)))
        self.engine.put_project({'id': self.put('Heronry'), 'archived': True})
        for action in (('plans', 'Heronri'), ('plan', 'Heronri', '1')):
            out, err = self.said(*action, status=statuses.USAGE)
            self.assertEqual(out, '')
            self.assertIn('There is no project named Heronri.', err)
            self.assertIn('Heronry', err.partition('Near that name: ')[2])  # an archived one too
        self.assertEqual(self.said('plans', ' ', status=statuses.USAGE)[1], 'tureen: PROJECT cannot be empty.\n')

    def test_a_plan_is_its_document_and_then_its_tasks_with_what_is_hidden_shown_to_a_terminal_alone(self):
        plan = self.plan('Tides', self.TEXT, ['Look\u200b at\nthe moon', 'Draw it', 'Later'])
        self.change(plan, 1, status='done', result='It is\nround\u200b.')
        self.change(plan, 2, status='in_progress')
        tasks = ('Tasks: 1 of 3 done\n[x] 1. Look\u200b at\n    the moon · Done\n    It is\n    round\u200b.\n[>] 2. Draw it · Interrupted\n[ ] 3. Later\n')
        self.assertEqual(self.said('plan', 'Heron', '1'), (f'{self.TEXT}\n{tasks}', ''))
        self.assertEqual(self.said('plan', 'Heron', '1', out=Terminal()), (f'{self.TEXT}\n{tasks}'.replace('\u200b', '⟨U+200B⟩'), ''))
        self.assertEqual(self.said('plan', 'Heron', str(self.plan('List', tasks=['One'])))[0], 'Tasks: 0 of 1 done\n[ ] 1. One\n')
        self.assertEqual(self.said('plan', 'Heron', str(self.plan('Text', 'One'))[:36])[0], 'One\n')
        self.plan('Bare')
        self.assertEqual(self.said('plan', 'Heron', 'bare'), ('', 'tureen: This plan has neither a document nor tasks.\n'))

    def test_a_version_is_printed_alone_and_one_that_is_not_kept_is_said(self):
        plan = self.plan('Tides', 'One', ['Look'])
        for text in ('Two', '', *(f'Text {number}' for number in range(60))):
            self.write(plan, text)
        kept = {row['version'] for row in self.engine.get_project_plan({'id': plan})['versions']}
        newest = max(kept)
        gone = next(number for number in range(1, newest) if number not in kept)
        self.assertEqual(self.said('plan', 'Heron', 'Tides', '--version', str(newest - 1)), ('Text 58\n', ''))
        for number in (gone, newest + 1, 0, -1, 10 ** 30):
            with self.subTest(number=number):
                self.assertEqual(self.said('plan', 'Heron', 'Tides', f'--version={number}', status=statuses.USAGE), ('', f'tureen: This plan keeps no version {number}.\n'))
        self.write(plan, '')
        self.assertEqual(self.said('plan', 'Heron', 'Tides', '--version', str(newest + 1)), ('', 'tureen: The plan was cleared in this version, so it has no text.\n'))
        self.assertEqual(self.said('plan', 'Heron', 'Tides')[0], 'Tasks: 0 of 1 done\n[ ] 1. Look\n')

    def test_json_is_the_calls_own_members_without_what_is_the_person_s_in_the_window(self):
        plan = self.plan('Tides', self.TEXT, ['Look'])
        self.write(plan, 'Two\x7f')
        self.engine.change_plan_comments({'id': plan, 'add': [{'version': 1, 'quote': '', 'heading': '', 'text': 'Why?', 'diagram': False, 'named': False}]})
        whole = self.engine.get_project_plan({'id': plan})
        out, err = self.said('plan', 'Heron', '1', '--json')
        self.assertEqual((json.loads(out), err), ({**{name: value for name, value in whole.items() if name not in names.PLAN_PERSON},
                                                   'document': self.engine.project_plan_version({'id': plan})}, ''))
        self.assertEqual(set(names.PLAN_PERSON), set(own.PLAN_FOR_A_PERSON))
        self.assertEqual(json.loads(self.said('plan', 'Heron', '1', '--version', '1', '--json')[0]),
                         {'document': self.engine.project_plan_version({'id': plan, 'version': 1})})

    def test_a_command_an_agent_started_reads_its_run_s_project_and_is_told_why_it_may_read_no_other(self):
        self.plan('Tides', 'One', ['Look'])
        other = self.put('Stork')
        self.plan('Secret', 'Two', project=other)
        self.answers()
        self.assertEqual(self.tureen('chat', 'Hi.', *MODEL, '--project', 'Heron')[0], statuses.OK)
        run = self.last()['id']
        elsewhere = 'This command was started by an agent of another project, and may read the plans of its own project alone.'
        for given, project, words in ((True, 'Heron', None), (True, 'Stork', elsewhere),
                                      (False, 'Heron', 'This command was started by an agent that is not given the plans of a project, so it may read none.'),
                                      (None, 'Stork', 'This command was started by Tureen, and it cannot be told for which agent, so it may read no plans.')):
            found = {'run': run, 'given_plans': given} if given is not None else {}
            with patch.object(_Connection, '_found', lambda _self, caller, found=found: caller._replace(**found)):
                for argv, printed in ((('plans', project), '1\tTides\tv1 Draft\t0 of 1 done\n'), (('plan', project, '1'), 'One\n\nTasks: 0 of 1 done\n[ ] 1. Look\n'),
                                      (('plan', project, 'Secre'), None)):
                    with self.subTest(given=given, argv=argv):
                        status, out, err = self.marked('projects', *argv)
                        if words is not None:  # and not of a plan that is near
                            self.assertEqual((status, out, err), (statuses.REFUSED, '', f'tureen: {words}\n'))
                        elif printed is not None:
                            self.assertEqual((status, out, err), (statuses.OK, printed, ''))
