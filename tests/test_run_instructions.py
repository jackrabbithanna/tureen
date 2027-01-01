"""What instructions an agent's run sends (step 23, WP-444), below the window: a system prompt joined of its parts as it was before
it had any, word for word; what is kept of it beside the run, each prompt that differs from the one before; which reply was asked
with which; what `runs/instructions` gives of the newest run and those before, and `runs/instructionsPreview` of the next, made by
the run's own code with nothing written, asked or opened; and who may ask. No display, and no model."""
import contextlib
import json
import os
import sqlite3
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_tool_run
import test_plan_first
import test_project_models
import test_project_skills
from src import database, project_words, run_instructions, run_words
from src.agent import context as contexts
from src.agent import instructions, loop, notes, own_instructions, plan_first, subagents
from src.agent.request import send_params
from src.cli.runner import note_text
from src.engine import events as ev
from src.project_models import PART
from src.engine import instructions as calls
from src.engine import records as rec
from src.engine.errors import (ClientNotPermittedError, InvalidParamsError, ProjectModelsError, ProjectNotFoundError, ProjectRefusedError,
                               SessionNotFoundError, UnsupportedOperationError)
from src.engine.reader import RunReader
from src.providers import ProviderError, RequestCancelled
from src.providers.transport import Transport
from src.run_instructions import KINDS, Prompt
from src.settings_registry import OWN_INSTRUCTIONS
from test_agent_loop import TARGET, AgentCase
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_agent_summary import SummaryCase, summary
from test_compact_now import NowCase
from test_chat_run import answering, call, done, piece
from test_memory import Memory
from test_new_agent import NewAgentCase
from test_plan_first import PLANNER, WORKER
from test_project_store import add_collection
from test_upgrade import before_costs, before_trust

GIVEN = {'project': 'Heron', 'text': 'Speak of herons.'}
AGENTS = 'Use tabs.\nRun make check.\n'


def before(editable, roles, allowed, folder=None, part=None, project=None, planning=None, skills=None, own=None, kept_notes=None,  # noqa: F811
           given=None, collections=None, servers=None, plans_told=None):
    """The system prompt as `agent.loop.system_prompt` joined it before it had parts, written out."""
    lines = [loop.RULES, *(['', part] if part else [])]
    if roles is not None:
        lines += ['', 'Roles: a tool that asks a model takes a role, and uses the model bound to it.']
        for name, kind, bound in roles:
            lines.append(f'- {name} ({kind}): ' + (f'{bound[1]} on {bound[0]}' if bound else 'bound to no model'))
        lines += ['', 'A tool also takes a model by name, as {"model": {"host": ..., "name": ...}}. You may name '
                  + (', '.join('any model on any host' if host is None else f'any model on {host}' if model is None
                               else f'{model} on {host}' for host, model in allowed) if allowed else 'no model') + '.']
    for text in (folder, project, own, given, kept_notes, collections, plans_told, skills, servers, planning):
        if text:
            lines += ['', text]
    if editable.strip():
        lines += ['', editable.strip()]
    return '\n'.join(lines)


@contextlib.contextmanager
def refusing(db, when='1'):
    """The store refuses to keep the instructions that meet `when`, in SQL over the row, as a full disk would."""
    with db._get_conn() as conn:
        conn.execute(f"""CREATE TRIGGER refusing BEFORE INSERT ON run_instructions WHEN {when}
            BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END""")
        conn.commit()
    try:
        yield
    finally:
        with db._get_conn() as conn:
            conn.execute('DROP TRIGGER refusing')
            conn.commit()


class PromptTests(unittest.TestCase):
    ROLES = [('writer', 'chat', ('Local', 'one')), ('judge', 'decision', None)]
    EVERY = {'folder': 'The folder.\n\nIts rules.', 'part': 'Sub-agents.\n', 'project': '\nThe file.', 'planning': 'Plan.', 'skills': 'Skills.',
             'own': 'Mine.', 'kept_notes': 'Notes.', 'given': 'The project’s.', 'collections': 'Its collections.', 'servers': 'Two are off.',
             'plans_told': 'Its plans.'}

    def test_every_part_and_none_join_to_the_bytes_they_did(self):
        cases = [('  Be brief.\n\n', self.ROLES, [(None, None), ('Local', None), ('OpenRouter', 'two')], self.EVERY),
                 ('', None, [], {}), (' \n', [], [], {}), ('Be brief.', None, [], {'folder': '', 'skills': None})]
        cases += [('Be brief.', None, [], {name: text}) for name, text in self.EVERY.items()]
        for editable, roles, allowed, more in cases:
            with self.subTest(roles=roles, **more):
                made = loop.system_prompt(editable, roles, allowed, **more)
                self.assertEqual(made.encode(), before(editable, roles, allowed, **more).encode())
                self.assertEqual(made, '\n\n'.join(text for _kind, text in made.parts))
                kinds = [kind for kind, _text in made.parts]
                self.assertEqual(kinds, [kind for kind in KINDS if kind in kinds])
                self.assertTrue(all(text for _kind, text in made.parts))
        whole = loop.system_prompt(*cases[0][:3], **self.EVERY)
        self.assertEqual([kind for kind, _text in whole.parts], list(KINDS))
        self.assertEqual(dict(whole.parts)['agent'], 'Be brief.')
        self.assertEqual([kind for kind, _text in loop.system_prompt('', None, []).parts], ['rules'])

    def test_a_prompt_is_a_text_to_whoever_sends_it(self):
        made = Prompt.of([('rules', 'One “é”'), ('agent', 'Two')])
        self.assertEqual((json.dumps(made), made, hash(made)), (json.dumps('One “é”\n\nTwo'), 'One “é”\n\nTwo', hash('One “é”\n\nTwo')))


class KeptCase(AgentCase):
    """What the cases share."""

    def shown(self, session, **named):
        return self.engine.run_instructions({'contextId': session, **named})

    def kept_rows(self, run_id=None):
        with self.db._get_conn() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM run_instructions WHERE run_id=? OR ? ORDER BY rowid',
                                                      (run_id, run_id is None))]

    def numbers(self, run_id, owner=None):
        """The number each reply of an agent of the run says it was asked with."""
        return [self.ours(event).get(loop.INSTRUCTIONS) for event in self.stored_of(run_id, ev.TEXT_MESSAGE_END)
                if event.get('subagentRunId') == owner and self.ours(event).get('context')]

    def reader(self, run_id):
        made = RunReader(run_id)
        made.feed_rows(self.db.runs.read_events(run_id))
        return made

    def unkept(self, run_id, owner=None):
        """What the run's log says of the instructions of an agent of it that could not be kept."""
        return [event['value'] for event in self.stored_of(run_id, ev.CUSTOM)
                if event['name'] == ev.INSTRUCTIONS_NOT_KEPT and event.get('subagentRunId') == owner]

    def refused(self, when='1'):
        """`refusing`, and what the app's own log says of it is looked for."""
        made = contextlib.ExitStack()
        made.enter_context(self.assertLogs('src.agent.loop', 'ERROR'))
        made.enter_context(refusing(self.db, when))
        return made

    def counts(self):
        with self.db._get_conn() as conn:
            tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertIn('run_instructions', tables)
            return {table: sorted(repr(tuple(row)) for row in conn.execute(f'SELECT * FROM "{table}"')) for table in tables}

    def preview(self, ask=False, **fields):
        return self.engine.instructions_preview({**send_params('-', fields.pop('target', TARGET), **fields), **({'ask': True} if ask else {})})

    def quiet(self, **fields):
        """A preview made by itself, which writes nothing, starts nothing and makes no request of any kind: what it gives."""
        before, asked, engine = self.counts(), len(self.calls), self.runtime.engine
        services, never, working = self.context.services, AssertionError('asked'), dict(engine._runs)
        with patch.object(engine, 'write', side_effect=AssertionError('written')), \
                patch.object(services.catalog, 'models', side_effect=never) as models, \
                patch.object(services.catalog, '_request', side_effect=never) as request, \
                patch.object(services.discovery, 'submit', side_effect=never) as lane, \
                patch.object(Transport, 'response', side_effect=never) as sent:
            found = self.preview(**fields)
        self.assertEqual([each.call_count for each in (models, request, lane, sent, self.running)], [0] * 4 + [self.running.call_count])
        self.assertEqual((self.counts(), len(self.calls)), (before, asked))
        self.assertEqual(engine._runs, working)
        return found

    def holds(self, name, details, age=0.0, host_id='a41d'):
        """The catalogue holds the details of a model, asked `age` seconds ago."""
        catalog, connection = self.context.services.catalog, self.context.connection(self.storage.get_host(host_id))
        catalog._cache[(catalog.connection_key(connection), 'details', name, '')] = (time.monotonic() - age, details)

    @staticmethod
    def texts(shown):
        return {part['kind']: part['text'] for part in shown['parts']}

    @staticmethod
    def joined(shown):
        return '\n\n'.join(part['text'] for part in shown['parts'])

    @staticmethod
    def prompt(request):
        return request['messages'][0]['content']


class SentTests(Memory, KeptCase, NewAgentCase):
    """A run in a granted folder, with or without a project."""

    def filled(self):
        """A session's params with every part but the planning instructions, all read unasked; the project's id."""
        self.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': 'Answer in British English.'})
        self.agents_file('yes')
        add_collection(self.db, 'Manuals')
        project = self.engine.put_project({'name': 'Heron', 'collectionIds': ['Manuals']})['project']['id']
        self.note('Tests run with make check.', project=project)
        return {'project_id': project, 'context_id': str(uuid.uuid4()), 'folder': self.work, 'system': 'Be brief.',
                'tools': ['read', 'search_collection', 'generate_text', 'recall', *ON],
                'session_settings': {'request': {project_words.FIELD: GIVEN}}}, project

    def agents_file(self, setting, text=AGENTS):
        folder, = self.db.folders.folders()
        self.engine.update_folder({'id': str(folder['id']), 'instructions': setting})
        with open(os.path.join(self.work, instructions.NAME), 'w', encoding='utf-8') as stream:
            stream.write(text)

    def test_the_preview_is_what_the_run_then_sends_and_each_part_is_kept_with_where_it_came_from(self):
        fields, _project = self.filled()
        preview = self.quiet(**fields)
        task = self.run_agent([piece('Done.'), done()], **fields)
        sent = self.prompt(self.calls[-1])
        self.assertEqual(self.joined(preview), sent)
        self.assertEqual((preview['phase'], preview['model'], preview['host']), ('working', TARGET['model'], 'Local'))
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['runId'], shown['number'], shown['phase'], shown['model'], shown['host'], shown['earlier']),
                         (task['id'], 1, 'working', TARGET['model'], 'Local', []))
        self.assertEqual((shown['parts'], self.joined(shown)), (preview['parts'], sent))
        self.assertEqual([part['kind'] for part in shown['parts']], [kind for kind in KINDS if kind not in ('plans', 'skills', 'servers', 'planning')])
        texts = self.texts(shown)
        self.assertEqual((texts['rules'], texts['agent'], texts['project']),
                         (loop.RULES, 'Be brief.', project_words.block(GIVEN)))
        for kind, words in (('subagents', subagents.PARENT_TOOLS), ('roles', 'Roles: '), ('folder', self.work), ('agentsFile', AGENTS.strip()),
                            ('own', own_instructions.WORDS), ('notes', notes.WORDS), ('collections', '- Manuals')):
            self.assertIn(words, texts[kind])
        whole = contexts.estimate([{'role': 'system', 'content': sent}])
        self.assertLess(abs(sum(part['tokens'] for part in shown['parts']) - whole), 4 * len(KINDS))
        self.assertEqual(self.numbers(task['id']), [1])
        # The next run of the session, as it is stored.
        later = {'context_id': task['contextId']}
        preview = self.quiet(**later)
        self.run_agent([piece('Done.'), done()], **later)
        self.assertEqual(self.joined(preview), self.prompt(self.calls[-1]))
        self.assertEqual(len(self.shown(task['contextId'])['earlier']), 1)

    def test_the_fewest_parts(self):
        preview = self.quiet(tools=[], system='')
        task = self.run_agent([piece('Done.'), done()], tools=[], system='')
        shown = self.shown(task['contextId'])
        self.assertEqual(([part['kind'] for part in shown['parts']], self.prompt(self.calls[-1])), (['rules'], loop.RULES))
        self.assertEqual(preview['parts'], shown['parts'])

    def test_a_file_a_run_asks_about_is_marked_and_never_opened(self):
        self.agents_file('ask')
        fields = {'folder': self.work, 'tools': ['read'], 'system': 'Be brief.', 'context_id': str(uuid.uuid4())}
        with patch.object(instructions, 'read', side_effect=AssertionError('read')), \
                patch.object(instructions.paths, 'open_checked', side_effect=AssertionError('opened')):
            found = self.quiet(**fields)
        self.assertEqual([part['kind'] for part in found['parts']], ['rules', 'folder', 'agentsFile', 'agent'])
        self.assertEqual(found['parts'][2], {'kind': 'agentsFile', 'text': '', 'tokens': 0, 'asksFirst': True})
        self.assertNotIn('Use tabs', json.dumps(found))
        # What the run then asks, and what it sends with a yes, is what the next preview has.
        task = self.run_agent([piece('Done.'), done()], **fields)
        self.assertEqual((task['status']['state'], self.calls, self.kept_rows()), (rec.INPUT_REQUIRED, [], []))
        self.assertEqual(self.shown(task['contextId']), {'earlier': []})
        self.respond(task['id'], instructions.READ)
        found = self.quiet(context_id=task['contextId'], folder=self.work, tools=['read'], system='Be brief.')
        self.assertEqual((self.joined(found), [part for part in found['parts'] if 'asksFirst' in part]), (self.prompt(self.calls[-1]), []))
        self.assertIn('Use tabs', self.texts(found)['agentsFile'])
        # Never read, or not there, or with nothing in it: no part.
        for setting, text in (('no', AGENTS), ('ask', '')):
            self.agents_file(setting, text)
            self.assertNotIn('agentsFile', self.texts(self.quiet(folder=self.work, tools=['read'])))

    def test_ten_requests_are_one_row_and_what_was_sent_stays_as_everything_behind_it_changes(self):
        fields, project = self.filled()
        turns = [[piece(calls=[call('kit_read', key=str(number))]), done()] for number in range(9)]
        task = self.run_agent(*turns, [piece('Done.'), done()], **fields)
        self.assertEqual((task['status']['state'], len(self.calls), len(self.kept_rows()), self.numbers(task['id'])),
                         (rec.COMPLETED, 10, 1, [1] * 10))
        shown = self.shown(task['contextId'])
        self.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': 'Answer in verse.'})
        self.engine.set_role({'name': 'writer', 'hostId': 'b52e', 'model': 'two'})
        self.engine.put_project({'id': project, 'name': 'Bittern', 'collectionIds': []})
        with self.db._get_conn() as conn:
            conn.execute('DELETE FROM notes')
        self.agents_file('no', 'Use spaces.')
        self.engine.update_session({'contextId': task['contextId'], 'settings': {'request': {'system': 'Be long.'}}})
        self.restart()
        self.assertEqual(self.shown(task['contextId']), shown)
        self.assertNotEqual(self.joined(self.preview(context_id=task['contextId'])), self.joined(shown))

    def test_a_long_part_is_kept_whole(self):
        long = 'é“<b>' * (64 * 1024 // 9)
        task = self.run_agent([piece('Done.'), done()], system=long, tools=[])
        self.assertEqual(self.texts(self.shown(task['contextId']))['agent'], long)

    def test_the_rows_go_with_their_session(self):
        one, two = (self.run_agent([piece('Done.'), done()], tools=[]) for _ in range(2))
        self.assertEqual([row['run_id'] for row in self.kept_rows()], [one['id'], two['id']])
        self.engine.delete_session({'contextId': one['contextId']})
        self.assertEqual([row['run_id'] for row in self.kept_rows()], [two['id']])
        with self.assertRaises(SessionNotFoundError):
            self.shown(one['contextId'])
        self.engine.delete_all_sessions({})
        self.assertEqual(self.kept_rows(), [])

    def test_a_host_that_does_not_answer_refresh_is_let_go_at_the_deadline(self):
        def models(_connection, cancel=None, refresh=False):
            gone = threading.Event()
            cancel.connect(lambda *_args: gone.set())
            self.assertTrue(gone.wait(20))
            raise RequestCancelled()
        with patch.object(calls, 'HOST_SECONDS', 0.3), patch.object(self.context.services.catalog, 'models', side_effect=models):
            found = self.preview(ask=True, tools=[])
        self.assertEqual(found, {'refused': 'The host did not answer within 0 seconds.'})

    def test_a_folder_not_granted_is_refused_in_the_words_of_a_run(self):
        found = self.quiet(folder=self.elsewhere, tools=['read'])
        self.assertEqual(list(found), ['refused'])
        task = self.run_agent(folder=self.elsewhere, tools=['read'])
        self.assertIn(found['refused'], json.dumps(task['status'], ensure_ascii=False))
        self.assertEqual(self.shown(task['contextId']), {'earlier': []})


    def test_a_session_removed_from_the_activity_takes_its_rows_along(self):
        task = self.run_agent([piece('Done.'), done()], tools=[], profile='cli')
        self.assertEqual(len(self.kept_rows()), 1)
        self.engine.set_setting({'key': 'activity.keep_days', 'value': 1})
        later = time.time() + 3 * 86400
        with patch('time.time', return_value=later):
            self.runtime.engine.sweep_activity()
        self.assertEqual((self.engine.get_session({'contextId': task['contextId']}), self.kept_rows()), (None, []))

    def test_a_preview_beside_a_run_at_work_changes_nothing_of_it(self):
        found = []

        def chat(_kwargs):
            found.append(self.quiet(context_id=session, tools=['kit_read'], system='Now be long.'))
            yield from [piece(calls=[call('kit_read', key='a')]), done()]
        session = self.run_agent([piece('Done.'), done()], tools=['kit_read'], system='Be brief.')['contextId']
        self.script.append(chat)
        task = self.run_agent([piece('Done.'), done()], context_id=session, tools=['kit_read'], system='Be brief.')
        self.assertEqual((task['status']['state'], self.texts(found[0])['agent']), (rec.COMPLETED, 'Now be long.'))
        self.assertEqual((self.prompt(self.calls[-1]), self.prompt(self.calls[-2])), (self.prompt(self.calls[0]),) * 2)
        self.assertEqual((len(self.kept_rows(task['id'])), self.numbers(task['id'])), (1, [1, 1]))

    def test_a_project_archived_or_gone_is_refused_in_the_engine_s_words(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.assertIn('parts', self.quiet(project_id=project, tools=[]))
        self.engine.put_project({'id': project, 'archived': True})
        for named in (project, str(uuid.uuid4())):
            with self.subTest(project=named):
                found = self.quiet(project_id=named, tools=[])
                with self.assertRaises((ProjectNotFoundError, ProjectRefusedError)) as caught:
                    self.engine.send(send_params('Go.', TARGET, project_id=named, tools=[]))
                self.assertEqual(found, {'refused': str(caught.exception)})


class LedTests(test_project_models.Guarded, KeptCase):
    def test_what_would_be_asked_about_the_project_s_models_is_said_and_the_preview_shown(self):
        settings = {PART: test_project_models.part()}
        self.assertNotIn('asks', self.quiet(tools=[], session_settings=settings))
        self.host_is()
        found = self.quiet(tools=[], session_settings=settings)
        with self.assertRaises(ProjectModelsError) as caught:
            self.engine.send(send_params('Go.', TARGET, tools=[], session_settings=settings))
        self.assertEqual((found['asks'], [part['kind'] for part in found['parts']][0]), (str(caught.exception), 'rules'))


class SkilledTests(KeptCase, test_project_skills.SkillsCase):
    def compared(self, model='one', **fields):
        """What a run was then sent is what the preview said, and what is kept: the preview."""
        fields = {'target': rec.target('a41d', model), 'tools': [], 'context_id': str(uuid.uuid4()), **fields}
        preview = self.quiet(**fields)
        task = self.run_agent([piece('Done.'), done()], **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        shown = self.shown(task['contextId'])
        self.assertEqual((self.joined(preview), self.joined(shown)), (self.prompt(self.calls[-1]),) * 2)
        self.assertEqual(shown['parts'], preview['parts'])
        return preview

    def test_the_list_is_the_run_s_whole_and_cut_by_the_model_s_context(self):
        for number in range(20):
            self.add(f'skill-{number}', 'What it does. ' * 20)
        seen = []
        for length in (200_000, 70_000, 55_000):
            self.small(length)
            self.holds('small', self.extra['small'], age=100_000.0)  # however old
            with self.subTest(length=length):
                preview = self.compared('small', folder=self.work)
                self.assertNotIn('unknown', preview)
                seen.append(len(self.texts(preview)['skills']))
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertGreater(len(set(seen)), 2, seen)

    def test_with_details_not_held_it_is_made_without_and_says_so_and_refresh_asks_the_host_for_them_alone(self):
        self.add('sums')
        self.small(2100)
        for number in range(30):
            self.add(f'skill-{number}', 'What it does. ' * 20)
        fields = {'target': rec.target('a41d', 'small'), 'tools': []}
        without = self.quiet(**fields)
        self.assertIs(without['unknown'], True)
        models, asked = self.context.services.catalog.models, len(self.calls)
        models.reset_mock()
        found = self.preview(ask=True, **fields)
        self.assertEqual((models.call_count, len(self.calls)), (1, asked))
        self.assertNotIn('unknown', found)
        self.assertNotEqual(self.texts(found)['skills'], self.texts(without)['skills'])
        # No skill to offer: nothing of it goes by the details.
        self.assertNotIn('unknown', self.quiet(**fields, skills={'on': False}))

    def test_a_host_that_lists_the_model_and_fails_at_its_details_stops_neither(self):
        self.add('sums')
        with patch.object(self.context.services.catalog, 'models', side_effect=lambda *_args, **_kwargs: [('one', None)]), \
                patch.object(self.context.services.catalog, 'details', side_effect=ProviderError('no')) as details:
            found = self.preview(ask=True, tools=[])
            details.assert_called_once()
            task = self.run_agent([piece('Done.'), done()], tools=[])
        self.assertEqual((task['status']['state'], self.joined(found)), (rec.COMPLETED, self.prompt(self.calls[-1])))
        self.assertIn('skills', self.texts(found))

    def test_the_project_s_skills_a_run_asks_about_are_marked_and_not_in_it(self):
        self.project('sums')
        for others in ((), ('letters',)):
            for name in others:
                self.add(name)
            with self.subTest(others=others):
                fields = {'folder': self.work, 'tools': [], 'context_id': str(uuid.uuid4())}
                found = self.quiet(**fields)
                part, = [part for part in found['parts'] if part['kind'] == 'skills']
                self.assertIs(part['asksFirst'], True)
                self.assertNotIn('sums', part['text'])
                self.assertEqual(bool(part['text']), bool(others))
                kinds = [part['kind'] for part in found['parts']]
                self.assertEqual(kinds, sorted(kinds, key=KINDS.index))
                self.assertEqual(self.run_agent(**fields)['status']['state'], rec.INPUT_REQUIRED)
        self.switch('yes')
        self.assertIn('sums', self.texts(self.compared(folder=self.work))['skills'])
        self.switch('no')
        self.assertNotIn('sums', self.texts(self.compared(folder=self.work))['skills'])

    def test_a_skill_named_at_the_head_of_the_task_changes_no_instruction(self):
        self.add('sums')
        for choices in ({}, {'choices': {'sums': 'off'}}):
            with self.subTest(choices=choices):
                preview = self.quiet(tools=[], skills=choices)
                task = self.run_agent([piece('Done.'), done()], prompt='/sums Add these.', tools=[], skills=choices)
                self.assertEqual((task['status']['state'], self.prompt(self.calls[-1])), (rec.COMPLETED, self.joined(preview)))
                self.assertIn('BODY-TEXT', json.dumps(self.calls[-1]['messages'][1:]))


class PlannedTests(KeptCase, test_plan_first.PlannerTests):
    """A run that plans first with a model of its own. (The planner's own tests are not run again here.)"""

    def test_the_two_prompts_of_a_run_that_plans_and_then_works(self):
        self.db.settings.bind_role('planner', *PLANNER)
        params = send_params('-', WORKER, tools=['update_plan', 'kit_read'])
        preview = self.engine.instructions_preview(params)
        self.assertEqual((preview['phase'], preview['model']), ('planning', 'plans'))
        task = self.planned_by(tools=['update_plan', 'kit_read'])
        self.assertEqual(self.joined(preview), self.prompt(self.calls[0]))
        first = self.shown(task['contextId'])
        self.assertEqual((first['number'], first['phase'], first['model'], first['earlier']), (1, 'planning', 'plans', []))
        self.assertIn('planning', self.texts(first))
        self.script += [answering(piece('Done.'), done(1000, 500))]
        task = self.respond(task['id'], plan_first.APPROVE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], shown['phase'], shown['model']), (2, 'working', 'works'))
        self.assertNotIn('planning', self.texts(shown))
        self.assertEqual(self.joined(shown), self.prompt(self.calls[-1]))
        self.assertEqual(shown['earlier'], [{key: first[key] for key in ('runId', 'number', 'at', 'phase', 'model', 'host')}])
        again = self.shown(task['contextId'], runId=task['id'], number=1)
        self.assertEqual((again['parts'], again['earlier']), (first['parts'], shown['earlier']))
        self.assertEqual(self.numbers(task['id']), [1, 1, 2])
        # Approved: the next plans no more.
        self.assertEqual(self.engine.instructions_preview(send_params('-', WORKER, tools=['update_plan', 'kit_read'],
                                                                      context_id=task['contextId']))['phase'], 'working')

    def test_the_instructions_of_the_work_that_could_not_be_kept_are_said_to_be_unavailable(self):
        self.db.settings.bind_role('planner', *PLANNER)
        task = self.planned_by(tools=['update_plan', 'kit_read'])
        first = self.shown(task['contextId'])
        self.script += [answering(piece('Done.'), done(1000, 500))]
        with self.refused("NEW.phase='working'"):
            task = self.respond(task['id'], plan_first.APPROVE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        shown = self.shown(task['contextId'])
        self.assertNotIn('parts', shown)
        self.assertNotIn('kept', shown)
        failed = shown['failed']
        self.assertEqual({key: failed[key] for key in failed if key != 'at'},
                         {'runId': task['id'], 'turn': 3, 'phase': 'working', 'model': 'works', 'host': 'Local'})
        self.assertGreater(failed['at'], first['at'])
        self.assertEqual(shown['earlier'], [{key: first[key] for key in ('runId', 'number', 'at', 'phase', 'model', 'host')}])
        self.assertEqual((first['phase'], first['model']), ('planning', 'plans'))
        self.assertEqual(self.unkept(task['id']), [{'turn': 3, 'phase': 'working', 'model': 'works', 'hostName': 'Local'}])
        self.assertEqual(self.numbers(task['id']), [1, 1, None])
        self.assertEqual([note_text(event) for event in self.stored_of(task['id'], ev.CUSTOM)
                          if event['name'] == ev.INSTRUCTIONS_NOT_KEPT], [None])  # no note of a command's either
        # Those of the planning can still be read, and the log outlives the engine.
        again = self.shown(task['contextId'], runId=task['id'], number=1)
        self.assertEqual((again['parts'], again['earlier']), (first['parts'], shown['earlier']))
        self.restart()
        self.assertEqual(self.shown(task['contextId']), shown)


for _name in dir(test_plan_first.PlannerTests):
    if _name.startswith('test_') and _name not in vars(PlannedTests):
        setattr(PlannedTests, _name, None)


class SubagentTests(KeptCase, SubagentCase):
    def test_a_sub_agent_s_prompt_is_its_own_and_not_among_the_session_s(self):
        self.child('Look.', answering(piece('Looked.'), done()))
        task = self.go([piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece('Done.'), done()])
        rows = self.kept_rows()
        self.assertEqual([(row['number'], row['owner'] is None) for row in sorted(rows, key=lambda row: row['number'])], [(1, True), (2, False)])
        child, = [row for row in rows if row['owner'] is not None]
        self.assertEqual('\n\n'.join(text for _kind, text in json.loads(child['parts'])), self.prompt(self.asked['Look.'][0]))
        self.assertEqual((self.numbers(task['id']), self.numbers(task['id'], child['owner'])), ([1] * 3, [2]))
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], shown['earlier'], self.joined(shown)), (1, [], self.prompt(self.calls[-1])))
        with self.assertRaises(InvalidParamsError):
            self.shown(task['contextId'], runId=task['id'], number=2)

    def test_a_sub_agent_s_that_could_not_be_kept_are_in_the_log_and_not_shown(self):
        self.child('Look.', answering(piece('Looked.'), done()))
        with self.refused('NEW.owner IS NOT NULL'):
            task = self.go([piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                           [piece('Done.'), done()])
        child, = {event['subagentRunId'] for event in self.stored_of(task['id'], ev.SUBAGENT_STARTED)}
        self.assertEqual([(value['turn'], value['phase']) for value in self.unkept(task['id'], child)], [(1, 'working')])
        self.assertEqual((self.unkept(task['id']), [row['owner'] for row in self.kept_rows()]), ([], [None]))
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], self.joined(shown)), (1, self.prompt(self.calls[-1])))
        self.assertEqual(run_words.instructions_number(self.reader(task['id'])), 1)

    def test_the_parts_come_and_go_with_what_makes_them(self):
        found = {name: self.engine.instructions_preview(send_params('-', TARGET, tools=tools, system='')) for name, tools in (
            ('none', []), ('agents', ON), ('models', ['generate_text']))}
        self.assertEqual({name: [part['kind'] for part in each['parts']] for name, each in found.items()},
                         {'none': ['rules'], 'agents': ['rules', 'subagents', 'roles'], 'models': ['rules', 'roles']})


class CompactTests(KeptCase, SummaryCase):
    def test_a_compact_between_runs_keeps_none_and_is_passed_over(self):
        task = self.run_agent([piece('Done.'), done()], tools=[])
        with self.db._get_conn() as conn:
            conn.execute("""INSERT INTO runs(id, session_id, ordinal, kind, state, request, created_at, updated_at)
                SELECT 'c', session_id, ordinal + 1, 'compact', state, '{}', created_at, updated_at FROM runs WHERE id=?""", (task['id'],))
        self.assertEqual(self.shown(task['contextId'])['runId'], task['id'])
        self.assertNotIn('compact', run_instructions.RUN_KINDS)


class CompactedTests(KeptCase, NowCase):
    def test_a_compact_s_own_run_keeps_none_and_the_next_run_s_are_the_last(self):
        session = self.begun()
        before = self.kept_rows()
        self.script.append(answering(*summary()))
        made = self.ask(session)['taskId']
        self.reach(made, *rec.TERMINAL)
        self.assertEqual(self.db.runs.get_run(made)['kind'], 'compact')
        self.assertEqual((self.kept_rows(), self.shown(session)['runId']), (before, before[-1]['run_id']))


class StoreTests(KeptCase):
    def keep(self, run, text, owner=None, at=None):
        return self.db.instructions.keep(run, owner, [('rules', text)], 'working', 'a41d', 'Local', 'one', at)

    def test_each_prompt_that_differs_from_the_one_before_is_kept_and_the_same_again_writes_nothing(self):
        task = self.run_agent([piece('Done.'), done()], tools=[])
        self.assertEqual([self.keep(task['id'], text) for text in 'AABAB'], [2, 2, 3, 4, 5])
        for number, (host_id, model) in enumerate((('a41d', 'two'), ('b52e', 'two'), ('a41d', 'one')), 1):  # the same words, asked elsewhere
            with self.subTest(host=host_id, model=model):
                self.assertEqual([self.db.instructions.keep(task['id'], 'other', [('rules', 'A')], 'working', host_id, 'Local', model)
                                  for _ in range(2)], [5 + number] * 2)
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM run_instructions WHERE owner='other'")
            conn.commit()
        self.assertEqual([self.keep(task['id'], 'A', 'child') for _ in range(2)], [6, 6])
        self.assertEqual(self.keep(task['id'], 'B'), 5)  # the last of its own agent
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], [each['number'] for each in shown['earlier']]), (5, [4, 3, 2, 1]))
        for number in range(80):
            self.keep(task['id'], f'{number}', at=1000.0 + number)
        shown = self.shown(task['contextId'])
        self.assertEqual((len(shown['earlier']), self.joined(shown), shown['at']), (run_instructions.MOST_EARLIER, '79', rec.timestamp(1079.0)))

    def test_what_cannot_be_kept_stops_no_run_and_says_no_number_and_the_next_request_tries_again(self):
        turns = [[piece(calls=[call('kit_read', key=str(number))]), done()] for number in range(2)]
        with self.refused():
            task = self.run_agent(*turns, [piece('Done.'), done()], tools=['kit_read'])
        self.assertEqual((task['status']['state'], self.numbers(task['id']), self.kept_rows()), (rec.COMPLETED, [None] * 3, []))
        self.assertEqual([value['turn'] for value in self.unkept(task['id'])], [1, 2, 3])
        shown = self.shown(task['contextId'])
        self.assertEqual((set(shown), shown['earlier'], shown['failed']['turn']), ({'failed', 'earlier'}, [], 3))
        # The next run's are kept, and are the last.
        later = self.run_agent([piece('Done.'), done()], context_id=task['contextId'], tools=[])
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['runId'], shown['number'], shown['earlier']), (later['id'], 1, []))
        # And those of a run after it are not: what is kept is an earlier run's, none of it the last.
        with self.refused():
            last = self.run_agent([piece('Done.'), done()], context_id=task['contextId'], tools=[])
        again = self.shown(task['contextId'])
        self.assertEqual((again['failed']['runId'], [each['runId'] for each in again['earlier']]), (last['id'], [later['id']]))

    def test_once_a_later_request_s_are_kept_they_are_the_last_of_the_run(self):
        real, tries = run_instructions.InstructionsDatabase.keep, []

        def keep(*args, **kwargs):
            tries.append(args)
            if len(tries) == 1:
                raise sqlite3.OperationalError('disk')
            return real(*args, **kwargs)
        with patch.object(run_instructions.InstructionsDatabase, 'keep', keep), self.assertLogs('src.agent.loop', 'ERROR'):
            task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()], tools=['kit_read'])
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], shown['earlier'], self.numbers(task['id'])), (1, [], [None, 1]))
        self.assertEqual(len(self.unkept(task['id'])), 1)
        self.assertEqual(run_words.instructions_number(self.reader(task['id'])), 1)

    def test_the_same_as_those_kept_last_are_kept_again_after_others_that_could_not_be(self):
        task = self.run_agent([piece('Done.'), done()], tools=[], system='')
        run = task['id']
        with self.db._get_conn() as conn:
            ordinal, last, name = conn.execute("""SELECT ordinal, max(sequence), stretch_id FROM run_events
                WHERE session_id=?""", (task['contextId'],)).fetchone()
            for number, owner in enumerate((None, 'child'), 1):
                event = ev.custom(ev.INSTRUCTIONS_NOT_KEPT, {'turn': 2, 'phase': 'working', 'model': 'one', 'hostName': 'Local'}, owner)
                conn.execute('INSERT INTO run_events(session_id, ordinal, sequence, stretch_id, type, at, event) VALUES(?, ?, ?, ?, ?, ?, ?)',
                             (task['contextId'], ordinal, last + number, name, ev.CUSTOM, time.time(), json.dumps(event)))
            conn.commit()
        self.assertEqual(self.shown(task['contextId'])['failed']['turn'], 2)
        self.assertEqual([self.keep(run, loop.RULES) for _ in range(2)], [2, 2])
        shown = self.shown(task['contextId'])
        self.assertEqual((shown['number'], [each['number'] for each in shown['earlier']]), (2, [1]))
        self.assertEqual([self.keep(run, 'A', 'child') for _ in range(2)], [3, 3])

    def test_a_run_from_before_they_were_kept_says_so_after_the_upgrade(self):
        task = self.run_agent([piece('Done.'), done()], tools=[])
        path = self.db.db_path
        with self.db._get_conn() as conn:
            before_trust(conn)
            conn.execute('DROP TABLE run_instructions')
            conn.execute('PRAGMA user_version=61')
            conn.commit()
        self.restart()
        self.assertEqual((self.db.upgraded_from, database.target_version()), (61, 69))
        self.assertEqual(len(list(Path(path).parent.glob('*.pre-v69-*.bak'))), 1)
        self.assertEqual(self.shown(task['contextId']), {'runId': task['id'], 'kept': False, 'earlier': []})
        later = self.run_agent([piece('Done.'), done()], context_id=task['contextId'], tools=[])
        self.assertEqual((self.shown(task['contextId'])['runId'], self.shown(task['contextId'])['earlier']), (later['id'], []))
        with contextlib.closing(sqlite3.connect(path)) as conn:
            before_costs(conn)  # what the tests of older versions take away

    def test_they_are_in_no_file_of_the_settings_and_no_export_of_the_session(self):
        task = self.run_agent([piece('Done.'), done()], tools=[], system='Say heron.')
        from src.engine.artifacts import read_whole
        made = [self.engine.export_settings({}), *(self.engine.export_session({'contextId': task['contextId'], 'format': form})
                                                   for form in ('json', 'markdown'))]
        for each in made:
            text = read_whole(self.engine, each['artifactId'])[0].decode()
            self.assertNotIn(loop.RULES[:40], text)
            self.assertNotIn('run_instructions', text)


class AccessTests(engine_modes.OverSocket, KeptCase):
    """Over the socket: a window alone, and every member of an answer through the checks of the wire."""

    def test_a_window_reads_and_a_command_does_not(self):
        params = send_params('-', TARGET, tools=[], system='Be brief.')
        preview = self.engine.instructions_preview(params)
        self.assertEqual(self.engine.instructions_preview({**params, 'ask': True}), preview)
        task = self.run_agent([piece('Done.'), done()], tools=[], system='Be brief.')
        shown = self.shown(task['contextId'])
        self.assertEqual((preview['parts'], self.joined(shown)), (shown['parts'], self.prompt(self.calls[-1])))
        command = test_tool_run.ToolCase.client_of(self, 'command')
        for ask in (lambda: command.run_instructions({'contextId': task['contextId']}), lambda: command.instructions_preview(params)):
            with self.assertRaises(ClientNotPermittedError):
                ask()

    def test_a_window_is_told_of_instructions_that_could_not_be_kept(self):
        with self.refused():
            task = self.run_agent([piece('Done.'), done()], tools=[])
        shown = self.shown(task['contextId'])
        self.assertEqual((set(shown), shown['failed']['model']), ({'failed', 'earlier'}, TARGET['model']))

    def test_what_is_no_agent_s_next_run_is_refused(self):
        chat = {'message': rec.message('m', rec.ROLE_USER, [rec.text_part('-')]),
                'metadata': {rec.EXT: rec.request_record('chat', target=TARGET)}}
        for params, error in ((chat, UnsupportedOperationError), ({'message': {}, 'metadata': {}}, InvalidParamsError)):
            with self.subTest(error=error), self.assertRaises(error):
                self.engine.instructions_preview(params)
        with self.assertRaises(InvalidParamsError):
            self.engine.run_instructions({'contextId': 'x', 'runId': 'y'})


if __name__ == '__main__':
    unittest.main()
