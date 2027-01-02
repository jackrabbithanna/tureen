"""The plan document and `write_plan` (step 14, WP-330), without widgets: the store's versions, numbered and never reused,
the oldest removed past 50 but one in `keep`, their bound, gone with the session; the tool whole and
by one passage, in words where it does not fit, over a restart; a version whose turn was made again, kept and marked but
no longer the session's document; a sub-agent, a recipe, a chat and an outside client without it; the plan's one switch;
never asked about, not counted, run while planning, refused by a deny rule; an activity without the text; the definition's
size; `sessions/planDocument` and the export; and the person's own clearing, `sessions/clearPlanDocument` (WP-322b), who
cleared it, and a version restored, `sessions/restorePlanDocument` (WP-418)."""
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

import engine_modes
from engine_kind import WAIT, until
from src import run_store, run_words, tool_run
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import presets, subagents
from src.agent.loop import send_params
from src.database import DatabaseManager
from src.directory import Directory
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import SessionNotFoundError, UnsupportedOperationError
from src.engine.names import SESSION_BUSY
from src.export import export_markdown
from src.settings_policy import ASKING, PLAN_FIRST
from src.tools import READ, ToolContext, ToolError
from src.tools.executor import Executor
from src.tools.policy import BY_OWN, DENY, Allow, Refuse, check
from test_agent_loop import TARGET
from test_agent_plan import FIRST, PlanCase, planning
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import LoopCase, answering, call, done, piece
from test_recipe_run import RecipeCase, prompted
from test_tool_policy import PROFILES, call as policy_call, rule, settings

WHOLE = '# Tidy the notes\n\nGoal: one list.\n\n## Open\n\nNothing.\n'
SECOND = WHOLE.replace('one list', 'two lists')
BUSY = 'A run of this session is at work or waits for an answer. Stop it or answer it first, then clear the plan.'
RESTORE_BUSY = BUSY.replace('clear the plan', 'restore the version')


def writing(content):
    return call(documents.NAME, content=content)


def passage(old, new):
    return call(documents.NAME, old_text=old, new_text=new)


def whole(text):
    """A `make` (`RunStore.write_plan_document`) that writes `text`."""
    return lambda newest: text


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')
        self.db = self.open()
        self.runs = self.db.runs
        self.session('s', 'r1')

    def open(self):
        db = DatabaseManager(self.path)
        self.addCleanup(db.close)
        return db

    def session(self, name, *runs):
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'agent','T',1,1)", (name,))
            conn.commit()
        for ordinal, run in enumerate(runs):
            self.run_row(name, run, ordinal)

    def run_row(self, session, run, ordinal, current=True):
        with self.db._get_conn() as conn:
            conn.execute('INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) '
                         "VALUES (?,?,?,'agent',?,'{}',1,1)", (run, session, ordinal, rec.COMPLETED))
            conn.execute('INSERT INTO messages(uid,session_id,run_id,position,is_current,role) VALUES (?,?,?,?,?,?)',
                         (f'm-{run}', session, run, ordinal, int(current), 'user'))
            conn.commit()

    def numbers(self, session='s'):
        return [row['version'] for row in self.runs.plan_document_versions(session)]

    def test_versions_are_numbered_from_one_in_their_session_and_kept_over_a_reopening(self):
        self.assertIsNone(self.runs.plan_document('s'))
        self.assertEqual(self.runs.write_plan_document('s', 'r1', whole('One é'), at=5.0),
                         ({'version': 1, 'run_id': 'r1', 'at': 5.0, 'size': 6, 'superseded': False}, True))
        self.runs.write_plan_document('s', 'r1', lambda newest: newest['text'] + ', two', at=6.0)
        self.session('other', 'r9')
        self.assertEqual(self.runs.write_plan_document('other', 'r9', whole('Its own'))[0]['version'], 1)
        self.db.close()
        self.runs = self.open().runs
        two = {'version': 2, 'run_id': 'r1', 'at': 6.0, 'size': 11, 'superseded': False}
        self.assertEqual(self.runs.plan_document('s'), dict(two, text='One é, two'))
        self.assertEqual(self.runs.plan_document('s', 1)['text'], 'One é')
        self.assertIsNone(self.runs.plan_document('s', 3))
        self.assertEqual(self.runs.plan_document_versions('s')[0], two)
        self.assertEqual(self.numbers(), [2, 1])

    def test_past_fifty_the_oldest_goes_but_one_to_keep_and_no_number_comes_back(self):
        self.assertEqual(run_store.MOST_DOCUMENT_VERSIONS, 50)
        for number in range(1, 51):
            self.runs.write_plan_document('s', 'r1', whole(f'Text {number}'))
        self.assertEqual(self.numbers(), list(range(50, 0, -1)))
        self.runs.write_plan_document('s', 'r1', whole('Text 51'))
        self.assertEqual(self.numbers(), list(range(51, 1, -1)))
        self.runs.write_plan_document('s', 'r1', whole('Text 52'), keep={2})
        self.assertEqual(self.numbers(), [*range(52, 3, -1), 2])
        self.runs.write_plan_document('s', 'r1', whole('Text 53'), keep=set(range(1, 60)))
        self.assertEqual(self.numbers(), [*range(53, 3, -1), 2])

    def test_a_text_over_the_bound_or_what_make_raises_writes_nothing(self):
        self.assertEqual(run_store.MOST_DOCUMENT_BYTES, 256 * 1024)
        self.runs.write_plan_document('s', 'r1', whole('é' * 131072))
        with self.assertRaises(run_store.DocumentTooLarge) as raised:
            self.runs.write_plan_document('s', 'r1', whole('é' * 131072 + 'x'))
        self.assertEqual(raised.exception.size, 262145)

        def fail(newest):
            raise ValueError(newest['version'])
        with self.assertRaisesRegex(ValueError, '^1$'):
            self.runs.write_plan_document('s', 'r1', fail)
        self.assertEqual(self.numbers(), [1])
        self.assertEqual(self.runs.write_plan_document('s', 'r1', whole('After'))[0]['version'], 2)

    def test_the_same_text_again_in_one_run_is_the_same_version(self):
        self.runs.write_plan_document('s', 'r1', whole('Same'))
        row, written = self.runs.write_plan_document('s', 'r1', whole('Same'))
        self.assertEqual((row['version'], written, 'text' in row), (1, False, False))
        self.run_row('s', 'r2', 1)
        self.assertEqual(self.runs.write_plan_document('s', 'r2', whole('Same'))[0]['version'], 2)

    def test_a_version_of_a_run_no_longer_current_is_listed_marked_and_is_not_the_newest(self):
        self.runs.write_plan_document('s', 'r1', whole('Kept'))
        self.run_row('s', 'r2', 1, current=False)
        self.runs.write_plan_document('s', 'r2', whole('Replaced'))
        self.assertEqual(self.runs.plan_document('s')['version'], 1)
        self.assertEqual([(row['version'], row['superseded']) for row in self.runs.plan_document_versions('s')],
                         [(2, True), (1, False)])
        self.assertTrue(self.runs.plan_document('s', 2)['superseded'])

    def test_a_version_with_no_text_clears_the_document_and_a_run_replaced_takes_its_clearing_with_it(self):
        self.assertFalse(self.runs.plan_document_cleared('s'))
        self.runs.write_plan_document('s', 'r1', whole('Kept'))
        self.assertFalse(self.runs.plan_document_cleared('s'))
        self.run_row('s', 'r2', 1)
        row, written = self.runs.write_plan_document('s', 'r2', whole(''))
        self.assertEqual((row['version'], row['size'], written), (2, 0, True))
        self.assertIsNone(self.runs.plan_document('s'))
        self.assertTrue(self.runs.plan_document_cleared('s'))
        self.assertEqual([(row['version'], row['size']) for row in self.runs.plan_document_versions('s')], [(2, 0), (1, 4)])
        self.assertEqual(self.runs.plan_document('s', 2)['text'], '')
        seen = []
        self.runs.write_plan_document('s', 'r2', lambda newest: seen.append(newest) or 'Kept')  # the text of before, again
        self.assertEqual((seen, self.runs.plan_document('s')['version']), ([None], 3))
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM plan_documents WHERE version=3")
            conn.execute("UPDATE messages SET is_current=0 WHERE run_id='r2'")
            conn.commit()
        self.assertEqual(self.runs.plan_document('s')['version'], 1)
        self.assertFalse(self.runs.plan_document_cleared('s'))

    def test_a_session_removed_leaves_no_row(self):
        self.runs.write_plan_document('s', 'r1', whole('Text'))
        self.runs.delete_session('s')
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM plan_documents').fetchone()[0], 0)


class WordsTests(unittest.TestCase):
    def make(self, args, text=None):
        return documents.changed(args)(None if text is None else {'text': text})

    def refused(self, words, args, text=None):
        with self.subTest(args=args), self.assertRaises(ToolError) as raised:
            self.make(args, text)
        self.assertEqual(str(raised.exception), words)

    def test_one_form_or_the_other_and_what_does_not_fit_in_words(self):
        for args in ({}, {'content': 'x', 'old_text': 'a', 'new_text': 'b'}, {'content': 'x', 'new_text': 'b'},
                     {'old_text': 'a'}, {'new_text': 'b'}):
            self.refused(documents.FORMS, args, 'a')
        self.refused(documents.NONE_TO_CLEAR, {'content': ' \n'})
        self.assertEqual(self.make({'content': ' \n'}, 'a'), '')
        self.refused(documents.EMPTY, {'old_text': 'a', 'new_text': ''}, 'a\n')
        self.refused(documents.NONE_YET, {'old_text': 'a', 'new_text': 'b'})
        self.refused(documents.MISSING, {'old_text': 'A  b', 'new_text': 'c'}, 'A b')  # no leeway in spaces
        self.refused(documents.TWICE.format(2, '1, 3'), {'old_text': 'a', 'new_text': 'b'}, 'a\n\na')
        self.refused(documents.TWICE.format(2, '1, 1'), {'old_text': 'xx', 'new_text': 'y'}, 'xxx')
        self.refused(documents.TWICE.format(7, '1, 2, 3, 4, 5, …'), {'old_text': 'a', 'new_text': 'b'}, 'a\n' * 7)
        self.refused('old_text is empty: give the exact passage to replace.', {'old_text': '', 'new_text': 'b'}, 'a')
        self.refused('old_text and new_text are the same, so nothing would change.',
                     {'old_text': 'a', 'new_text': 'a'}, 'a')

    def test_the_text_is_cleaned_as_a_step_s_is_and_so_is_a_passage(self):
        dirty = 'Read\x1b[2J the ‮notes'
        self.assertEqual(self.make({'content': dirty}), plans.cleaned(dirty))
        self.assertNotIn('\x1b', plans.cleaned(dirty))
        self.assertEqual(self.make({'old_text': dirty, 'new_text': 'Go\x07'}, plans.cleaned(dirty) + '.'),
                         plans.cleaned('Go\x07') + '.')

    def test_the_title_is_the_first_heading_else_the_first_line(self):
        for text, title in ((WHOLE, 'Tidy the notes'), ('Intro.\n\n##  A   plan ##\n', 'A plan'),
                            ('\n  First line\nSecond', 'First line'), ('#\n\n#tag', '#'), ('# On C#', 'On C#'),
                            ('# ' + 'x' * 300, 'x' * 119 + '…')):
            with self.subTest(title=title):
                self.assertEqual(documents.title_of(text), title)
                self.assertLessEqual(len(documents.title_of(text)), documents.TITLE_CHARS)

    def test_the_definition_is_short_and_says_what_the_store_holds(self):
        tool = documents.WritePlan()
        wire = {'type': 'function', 'function': {'name': tool.name, 'description': tool.description,
                                                 'parameters': tool.input_schema}}
        self.assertLessEqual(len(json.dumps(wire)), 1100)
        self.assertIsNone(re.search(r'\d', json.dumps(wire)))  # no figure a model could take for a length to reach

    def test_the_placeholder_ends_in_words(self):
        placeholder, = documents.document_tools()
        with self.assertRaises(ToolError) as raised:
            placeholder.risk({'content': WHOLE}, ToolContext())
        self.assertEqual(str(raised.exception), documents.placeholder())

    def test_never_asked_in_any_profile_but_a_deny_refuses_each_tool_of_the_plan(self):
        for tool in (documents.WritePlan(), plans.UpdatePlan(object())):
            for profile in PROFILES:
                with self.subTest(tool=tool.name, profile=profile):
                    self.assertEqual(check(policy_call(READ, tool=tool, profile=profile, kind='agent', can_ask=False,
                                                       values=settings(), tool_calls=1000)), Allow(BY_OWN))
            refused = check(policy_call(READ, tool=tool, kind='agent', values=settings(), rules=[rule('r1', 'deny')]))
            self.assertIsInstance(refused, Refuse)
            self.assertEqual(refused.code, DENY)

    def test_the_switch_is_one(self):
        self.assertEqual(presets.tool_names(['ls', 'write_plan', 'draw_diagram', 'update_plan']), ['ls', 'update_plan'])
        self.assertEqual(presets.with_document(['update_plan', 'ls']), ['update_plan', 'write_plan', 'draw_diagram', 'ls'])
        self.assertEqual(presets.with_document(['ls']), ['ls'])
        self.assertNotIn(documents.NAME, presets.OWN_TOOLS)

    def test_the_line_and_the_title_a_person_reads(self):
        fields = {'activityType': documents.TYPE, 'content': {'version': 2, 'size': 9, 'title': 'Tidy', 'callId': 'c'}}
        self.assertEqual(run_words.plan_written_words(fields), 'Plan written, version 2: Tidy')
        self.assertIsNone(run_words.plan_written_words({'activityType': plans.TYPE, 'content': {}}))
        fields['content'].update(size=0, title='')
        self.assertEqual(run_words.plan_written_words(fields), 'Plan document cleared')
        self.assertEqual(run_words.PLAN_DOCUMENT, documents.TYPE)
        listing = Directory.tool(type('Stand', (), {'tools': []})(), documents.NAME)
        self.assertEqual(listing, {'name': documents.NAME, 'title': documents.WritePlan().title})


class DocumentCase(PlanCase):
    def written(self, task_id):
        return [event for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT) if event['activityType'] == documents.TYPE]

    def results_of(self, task_id):
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']] == documents.NAME]

    def document(self, session, **params):
        return self.engine.session_plan_document({'contextId': session, **params})

    def made_again(self, session, *replies):
        """A run in place of every current turn of `session`, as one whose message was edited is started."""
        self.script += [answering(*chunks) for chunks in replies]
        params = send_params('Again.', TARGET, context_id=session)
        params['metadata'][rec.EXT]['supersedes'] = [row['uid'] for row in self.db.runs.context_messages(session)]
        return self.reach(self.sent(params)['id'], *rec.TERMINAL)

    def exported(self, session, form):
        made = self.engine.export_session({'contextId': session, 'format': form})
        return read_whole(self.engine, made['artifactId'])[0].decode('utf-8')


class RunTests(DocumentCase):
    def test_written_whole_changed_by_a_passage_and_refused_in_words_over_a_restart(self):
        task = self.run_agent([piece(calls=[passage('a', 'b')]), done()], [piece(calls=[writing(WHOLE)]), done()],
                              [piece(calls=[passage('one list', 'two lists')]), done()],
                              [piece(calls=[passage('three lists', 'x')]), done()],
                              [piece(calls=[passage('\n\n', '\n')]), done()], [piece('Planned.'), done()])
        task_id, session = task['id'], task['contextId']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Offered beside `update_plan`, in the same order in every request.
        names = self.offered(self.calls[0])
        self.assertEqual(names.count(documents.NAME), 1)
        self.assertIn(plans.NAME, names)
        results = self.results_of(task_id)
        self.assertIn(documents.NONE_YET, results[0])
        self.assertEqual(results[1:3], [documents.KEPT.format(1), documents.KEPT.format(2)])
        self.assertIn(documents.MISSING, results[3])
        self.assertIn(documents.TWICE.format(3, '1, 3, 5'), results[4])
        calls = [event['toolCallId'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)]
        self.assertEqual([(event['messageId'], event['content']) for event in self.written(task_id)],
                         [('planDocument', {'version': number, 'size': len(text), 'title': 'Tidy the notes', 'callId': made})
                          for number, text, made in ((1, WHOLE, calls[1]), (2, SECOND, calls[2]))])
        items = [item for item in rd.find_all(self.tree(task_id), rd.ACTIVITY)
                 if item['fields']['activityType'] == documents.TYPE]
        self.assertEqual([item['fields']['content']['version'] for item in items], [2])
        self.assertEqual(Executor._fold(self.db.runs.read_events(task_id)).made, 0)
        self.assertWellFormed(task_id)
        self.restart()
        found = self.document(session)
        self.assertEqual((found['document']['text'], found['document']['taskId']), (SECOND, task_id))
        self.assertEqual([(row['version'], row['size'], row['superseded'], 'text' in row) for row in found['versions']],
                         [(2, len(SECOND), False, False), (1, len(WHOLE), False, False)])
        self.assertEqual(self.document(session, version=1)['document']['text'], WHOLE)
        self.assertIsNone(self.document(session, version=9)['document'])
        self.assertEqual(self.document('no-such-session'), {'document': None, 'versions': []})
        # The export holds the newest.
        made = json.loads(self.exported(session, 'json'))['conversation']
        self.assertEqual({key: made['planDocument'][key] for key in ('version', 'taskId', 'text')},
                         {'version': 2, 'taskId': task_id, 'text': SECOND})
        self.assertEqual(set(made['planDocument']), {'version', 'at', 'taskId', 'text'})
        self.assertTrue(self.exported(session, 'markdown').endswith(f'## Plan document, version 2\n\n{SECOND}\n'))
        self.assertNotIn('Plan document', export_markdown({key: value for key, value in made.items() if key != 'planDocument'}))

    def test_two_calls_of_one_reply_run_in_their_order(self):
        task = self.run_agent([piece(calls=[writing(WHOLE), passage('one list', 'two lists'), passage('two lists', 'one')]),
                               done()], [piece('Planned.'), done()])
        self.assertEqual(self.results_of(task['id']), [documents.KEPT.format(number) for number in (1, 2, 3)])
        self.assertIn('Goal: one.', self.document(task['contextId'])['document']['text'])

    def test_too_long_or_in_no_form_is_the_call_s_error_and_nothing_is_written(self):
        task = self.run_agent([piece(calls=[writing('x' * 262145), writing('  '), passage('a', None)]), done()],
                              [piece('Fine.'), done()])
        for result, words in zip(self.results_of(task['id']), ('262145 bytes long; it may have at most 262144',
                                                               documents.NONE_TO_CLEAR, "None is not of type 'string'")):
            self.assertIn(words, result)
        self.assertEqual(self.written(task['id']), [])
        self.assertEqual(self.document(task['contextId']), {'document': None, 'versions': []})
        self.assertNotIn('planDocument', json.loads(self.exported(task['contextId'], 'json'))['conversation'])
        self.assertNotIn('Plan document', self.exported(task['contextId'], 'markdown'))

    def test_a_turn_made_again_supersedes_its_version_and_the_numbers_go_on(self):
        first = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])
        session = first['contextId']
        again = self.made_again(session, [piece(calls=[passage('one list', 'x')]), done()],
                                [piece(calls=[writing(SECOND), passage('two lists', 'three')]), done()],
                                [piece('Planned.'), done()])
        self.assertEqual(again['status']['state'], rec.COMPLETED)
        results = self.results_of(again['id'])
        self.assertIn(documents.NONE_YET, results[0])
        self.assertEqual(results[1:], [documents.KEPT.format(2), documents.KEPT.format(3)])
        found = self.document(session)
        self.assertEqual([(row['version'], row['superseded']) for row in found['versions']],
                         [(3, False), (2, False), (1, True)])
        self.assertEqual(found['document']['version'], 3)
        self.assertTrue(self.document(session, version=1)['document']['superseded'])
        # Made again by a run that writes none: the session has no document, and its versions are still listed.
        self.made_again(session, [piece('No plan.'), done()])
        found = self.document(session)
        self.assertIsNone(found['document'])
        self.assertEqual([row['superseded'] for row in found['versions']], [True] * 3)
        self.assertNotIn('planDocument', json.loads(self.exported(session, 'json'))['conversation'])

    def test_never_asked_not_counted_and_refused_by_a_deny_rule(self):
        for risk in ('read', 'write', 'execute', 'network', 'paid'):
            self.db.settings.set(f'approval.{risk}', ASKING[-1])
        self.db.settings.set('limits.max_tool_calls', 1)
        task = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece(calls=[writing(SECOND)]), done()],
                              [piece('Planned.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.written(task['id'])), 2)
        for name in (documents.NAME, plans.NAME):
            self.db.rules.add('tool', 'deny', tool=name)
        task = self.run_agent([piece(calls=[writing(WHOLE), planning(*FIRST)]), done()], [piece('Refused.'), done()])
        self.assertEqual(self.written(task['id']), [])
        self.assertEqual(self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT), [])
        self.assertIsNone(self.document(task['contextId'])['document'])

    def test_written_while_the_run_plans(self):
        self.db.settings.set(PLAN_FIRST, True)
        task = self.run_agent([piece(calls=[planning(*FIRST), writing(WHOLE)]), done()], [piece('The plan.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.results_of(task['id']), [documents.KEPT.format(1)])
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)

    def test_the_switch_off_has_neither_and_naming_either_has_both(self):
        self.run_agent([piece('Fine.'), done()], tools=['kit_read'])
        self.assertEqual(self.offered(self.calls[-1]), ['kit_read'])
        self.assertNotIn(documents.NAME, json.dumps([self.calls[-1][key] for key in ('messages', 'tools')]))
        both = [documents.NAME, plans.NAME, presets.DRAW_DIAGRAM]
        for named in (plans.NAME, documents.NAME):
            with self.subTest(named=named):
                self.run_agent([piece('Fine.'), done()], tools=['kit_read', named])
                self.assertEqual(sorted(self.offered(self.calls[-1])), sorted(['kit_read', *both]))
                rest = [message for message in self.calls[-1]['messages'] if documents.NAME in json.dumps(message)]
                self.assertEqual(rest, [])  # the definition alone says it

    def test_the_text_is_in_the_call_s_own_events_and_in_no_other(self):
        text = '# Large\n\n' + 'word ' * 12000
        notices = []
        self.engine.listen_sessions(notices.append)
        task = self.run_agent([piece(calls=[writing(text)]), done()], [piece('Planned.'), done()])
        self.assertEqual(self.document(task['contextId'])['document']['size'], len(text))
        for _s, event in self.stored(task['id']):
            if event['type'] not in (ev.TOOL_CALL_START, ev.TOOL_CALL_ARGS):
                self.assertNotIn('word word', json.dumps(event), event['type'])
        self.assertLess(len(json.dumps(self.written(task['id'])[0])), 1024)
        self.assertTrue(all(len(json.dumps(notice)) < 1024 for notice in notices))

    def test_a_tool_run_of_it_ends_in_the_placeholder_s_words(self):
        task = self.engine.send(tool_run.send_params(documents.NAME, {'content': WHOLE}))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertIn(documents.placeholder(), json.dumps(self.stored(task['id'])))
        self.assertEqual(self.written(task['id']), [])

    def test_no_list_of_tools_gives_it(self):
        for params in ({}, {'preset': presets.AGENT}):
            self.assertNotIn(documents.NAME, [tool['name'] for tool in self.engine.list_tools(params)['tools']])

    def cleared(self, session):
        return self.engine.clear_plan_document({'contextId': session})

    def assertBusy(self, session):
        with self.assertRaises(UnsupportedOperationError) as refused:
            self.cleared(session)
        self.assertEqual((refused.exception.message, refused.exception.data), (BUSY, {'reason': SESSION_BUSY}))

    def test_the_person_clears_it_by_the_run_that_wrote_it_and_every_connection_is_told(self):
        first = self.run_agent([piece(calls=[planning(*FIRST), writing(WHOLE)]), done()], [piece('Planned.'), done()])
        session = first['contextId']
        second = self.run_agent([piece('Fine.'), done()], prompt='Go on.', context_id=session)
        logs = [self.db.runs.read_events(task['id']) for task in (first, second)]
        steps = self.engine.session_plan({'contextId': session})['plan']
        told: list = []
        self.engine.listen_sessions(told.append)
        self.assertEqual(self.cleared(session), {'cleared': True})
        until(lambda: any(session in notice['contextIds'] for notice in told), WAIT)
        found = self.document(session)
        self.assertIsNone(found['document'])
        # By the run that wrote the newest version, not the session's newest run; the version before is kept.
        self.assertEqual([(row['version'], row['size'], row['taskId']) for row in found['versions']],
                         [(2, 0, first['id']), (1, len(WHOLE), first['id'])])
        self.assertEqual(self.document(session, version=1)['document']['text'], WHOLE)
        # No event of a run that has ended, and the checklist as it was.
        self.assertEqual([self.db.runs.read_events(task['id']) for task in (first, second)], logs)
        self.assertEqual(self.engine.session_plan({'contextId': session})['plan'], steps)
        self.assertNotIn('planDocument', json.loads(self.exported(session, 'json'))['conversation'])
        # Cleared already: nothing is written.
        self.assertEqual(self.cleared(session), {'cleared': False})
        self.assertEqual(self.document(session), found)
        self.restart()
        self.assertEqual(self.document(session), found)

    def test_the_person_s_clearing_goes_with_the_turn_that_wrote_the_document(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        self.assertEqual(self.cleared(session), {'cleared': True})
        self.made_again(session, [piece('Fine.'), done()])
        self.assertEqual([(row['version'], row['superseded']) for row in self.document(session)['versions']],
                         [(2, True), (1, True)])
        self.assertFalse(self.db.runs.plan_document_cleared(session))

    def test_with_no_document_there_is_nothing_to_clear_and_no_session_is_refused(self):
        session = self.run_agent([piece('Fine.'), done()])['contextId']
        self.assertEqual(self.cleared(session), {'cleared': False})
        self.assertEqual(self.document(session), {'document': None, 'versions': []})
        with self.assertRaises(SessionNotFoundError):
            self.cleared('no-such-session')

    def test_the_person_s_clearing_is_refused_while_a_run_works_or_waits(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        go = threading.Event()
        self.addCleanup(go.set)

        def held(_kwargs):
            go.wait(WAIT)
            return iter([piece('Fine.'), done()])
        self.script.append(held)
        working = self.sent(send_params('Go on.', TARGET, context_id=session))
        self.reach(working['id'], rec.WORKING)
        self.assertBusy(session)
        go.set()
        self.reach(working['id'], rec.COMPLETED)
        self.db.settings.set(PLAN_FIRST, True)
        waiting = self.run_agent([piece(calls=[writing(SECOND)]), done()], [piece('Ready.'), done()], prompt='Plan it.',
                                 context_id=session)
        self.assertEqual(waiting['status']['state'], rec.INPUT_REQUIRED)
        self.assertBusy(session)
        self.assertEqual([row['version'] for row in self.document(session)['versions']], [2, 1])
        self.engine.cancel_task({'id': waiting['id']})
        self.reach(waiting['id'], rec.CANCELED)
        self.assertEqual(self.cleared(session), {'cleared': True})
        self.assertEqual([(row['version'], row['taskId']) for row in self.document(session)['versions']][0],
                         (3, waiting['id']))

    def restored(self, session, version):
        return self.engine.restore_plan_document({'contextId': session, 'version': version})

    def assertNotRestored(self, session, version, words, data=None):
        before = self.document(session)
        with self.assertRaises(UnsupportedOperationError) as refused:
            self.restored(session, version)
        self.assertEqual(refused.exception.message, words)
        if data is not None:
            self.assertEqual(refused.exception.data, data)
        self.assertEqual(self.document(session), before)

    def test_it_says_who_cleared_the_document_while_it_is_cleared(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        self.assertNotIn('clearedBy', self.document(session))
        self.run_agent([piece(calls=[writing('')]), done()], [piece('Cleared.'), done()], context_id=session)
        self.assertEqual(self.document(session)['clearedBy'], 'agent')
        self.assertEqual(self.restored(session, 1), {'version': 3})
        self.assertNotIn('clearedBy', self.document(session))
        # The person's, by the same run as the agent's own clearing was.
        self.cleared(session)
        self.assertEqual(self.document(session)['clearedBy'], 'person')
        self.restart()
        self.assertEqual(self.document(session)['clearedBy'], 'person')

    def test_a_version_is_restored_as_the_newest_by_the_run_that_wrote_it_and_every_connection_is_told(self):
        first = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece(calls=[writing(SECOND)]), done()],
                               [piece('Planned.'), done()])
        session = first['contextId']
        second = self.run_agent([piece('Fine.'), done()], prompt='Go on.', context_id=session)
        self.cleared(session)
        logs = [self.db.runs.read_events(task['id']) for task in (first, second)]
        told: list = []
        self.engine.listen_sessions(told.append)
        self.assertEqual(self.restored(session, 1), {'version': 4})
        until(lambda: any(session in notice['contextIds'] for notice in told), WAIT)
        found = self.document(session)
        self.assertEqual((found['document']['version'], found['document']['text']), (4, WHOLE))
        self.assertEqual([(row['version'], row['size'], row['taskId']) for row in found['versions']],
                         [(4, len(WHOLE), first['id']), (3, 0, first['id']), (2, len(SECOND), first['id']),
                          (1, len(WHOLE), first['id'])])
        self.assertEqual([self.db.runs.read_events(task['id']) for task in (first, second)], logs)
        # The same text again: nothing is written.
        self.assertEqual((self.restored(session, 1), self.restored(session, 4)), ({'version': 4},) * 2)
        self.assertEqual(self.document(session), found)
        # In place of a document that stands, not only of a clearing.
        self.assertEqual(self.restored(session, 2), {'version': 5})
        self.assertEqual(self.document(session)['document']['text'], SECOND)

    def test_a_version_not_kept_or_with_no_text_is_not_restored_and_no_session_is_refused(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        self.cleared(session)
        self.assertNotRestored(session, 7, 'This version is no longer kept.')
        self.assertNotRestored(session, 2, 'The plan was cleared in this version, so it has no text to restore.')
        with self.assertRaises(SessionNotFoundError):
            self.restored('no-such-session', 1)

    def test_a_replaced_turn_s_version_is_restored_only_where_one_of_a_turn_that_stands_is_kept(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        self.made_again(session, [piece('Fine.'), done()])
        self.assertNotRestored(session, 1, 'The turns that wrote this plan were replaced since, so no version of it can '
                                           'be restored.')
        third = self.run_agent([piece(calls=[writing(SECOND)]), done()], [piece('Planned.'), done()], context_id=session)
        self.assertEqual(self.restored(session, 1), {'version': 3})
        found = self.document(session)
        self.assertEqual((found['document']['text'], found['document']['taskId']), (WHOLE, third['id']))
        self.assertEqual([(row['version'], row['superseded']) for row in found['versions']],
                         [(3, False), (2, False), (1, True)])

    def test_no_version_is_restored_while_a_run_works_or_waits(self):
        session = self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece('Planned.'), done()])['contextId']
        self.cleared(session)
        go = threading.Event()
        self.addCleanup(go.set)

        def held(_kwargs):
            go.wait(WAIT)
            return iter([piece('Fine.'), done()])
        self.script.append(held)
        working = self.sent(send_params('Go on.', TARGET, context_id=session))
        self.reach(working['id'], rec.WORKING)
        self.assertNotRestored(session, 1, RESTORE_BUSY, {'reason': SESSION_BUSY})
        go.set()
        self.reach(working['id'], rec.COMPLETED)
        self.db.settings.set(PLAN_FIRST, True)
        waiting = self.run_agent([piece(calls=[writing(SECOND)]), done()], [piece('Ready.'), done()], prompt='Plan it.',
                                 context_id=session)
        self.assertEqual(waiting['status']['state'], rec.INPUT_REQUIRED)
        self.assertNotRestored(session, 1, RESTORE_BUSY, {'reason': SESSION_BUSY})
        self.engine.cancel_task({'id': waiting['id']})
        self.reach(waiting['id'], rec.CANCELED)
        self.assertEqual(self.restored(session, 1), {'version': 4})


class RunTestsOverSocket(engine_modes.OverSocket, RunTests):
    pass


class ChildTests(SubagentCase):
    def test_a_child_is_not_offered_it_and_its_call_says_whose_the_document_is(self):
        self.child('Task A.', answering(piece(calls=[writing(WHOLE)]), done()), answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=['kit_read', plans.NAME, *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn(documents.NAME, self.offered(self.calls[0]))
        asked = self.asked['Task A.']
        self.assertIn(plans.NAME, self.offered(asked[0]))
        self.assertNotIn(documents.NAME, self.offered(asked[0]))
        self.assertIn(documents.PARENTS, asked[1]['messages'][-1]['content'])
        self.assertIsNone(self.engine.session_plan_document({'contextId': task['contextId']})['document'])


class RecipeTests(RecipeCase):
    def test_a_recipe_s_run_has_none_and_a_call_of_it_is_no_tool_s(self):
        self.script += [answering(piece(calls=[writing(WHOLE)]), done()), answering(piece('Fine.'), done())]
        task = self.play(prompted('Say hi.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}}))
        self.assertIn(task['status']['state'], rec.TERMINAL)
        self.assertIn('write_plan', json.dumps(self.stored_of(task['id'], ev.TOOL_CALL_RESULT)))
        self.assertNotIn(documents.NAME, json.dumps(self.calls[0].get('tools') or []))
        self.assertIsNone(self.engine.session_plan_document({'contextId': task['contextId']})['document'])


class ChatTests(LoopCase):
    def test_a_chat_is_not_offered_it_and_a_call_of_it_ends_in_words(self):
        task = self.turn([piece(calls=[writing(WHOLE)]), done()], [piece('Fine.'), done()])
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], ['kit_read'])
        result, = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
        self.assertIn(documents.NAME, result['content'])
        self.assertEqual(self.engine.session_plan_document({'contextId': task['contextId']}),
                         {'document': None, 'versions': []})
