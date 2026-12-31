"""What each run cost, on its row as it ends (step 23, WP-441, `run_costs`), with no host and no display: over the store alone, a
log written event by event for each way a cost is known, not known or on a ChatGPT plan, the start that closes a run cut off, the
upgrade of version 60, which works out the runs that had ended, once, that of version 62, which does so again for those whose cost was
said to be known whole (WP-447), and a project's sums, in one statement each over the index; and over the engine, what the runs of an
agent with a sub-agent and one stopped midway leave, and what a run of each kind leaves whose hosts give no figures at all. A ChatGPT
plan's own runs are in `test_chatgpt_plan_use`."""
import contextlib
import itertools
import sqlite3
import threading
from pathlib import Path
from unittest.mock import patch

from src import chat_run, comparison, database, generate_run, model_conversation, run_costs, tool_run
from src.agent import request
from src.agent.loop import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.providers import ProviderError
from src.records import ModelTarget, RequestSettings, WireOptions
from src.run_store import RunChange
from src.run_words import spending_words
from src.runtime import APP_KINDS
from provider_fixture import provider_patch
from test_agent_cost import priced
from test_agent_loop import TARGET
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, done, piece, waiting
from test_comparison_run import ComparisonCase
from test_project_store import StoreCase

LOCAL, PLAN, GONE = rec.target('local', 'one'), rec.target('plan', 'gpt'), rec.target('gone', 'gpt')
ON_PLAN = [{'provider': 'chatgpt', 'model': 'gpt', 'inputTokens': 5}]
KNOWN, UNKNOWN, ON_THE_PLAN = (0.0, 0, 0), (None, 1, 0), (None, 0, 1)
SESSION = {'kind': 'agent', 'title': 'A', 'settings': None}


def ours(**values):
    return ev.tureen_metadata(**values)


def money(amount):
    return {'cost': ev.cost(amount)}


def reply(name, owner=None, **figures):
    """A model's reply, with what its end says beside its counts; `metrics` None for a host that gives none."""
    return [ev.text_message_start(name, subagent_run_id=owner),
            ev.text_message_end(name, owner, ours(**{'metrics': {'eval_count': 1}, **figures}))]


def bare(name, owner=None):
    """A model's reply whose end says nothing: its host gave no figure, or the engine closed it."""
    return [ev.text_message_start(name, subagent_run_id=owner), ev.text_message_end(name, owner)]


def told(name, owner=None):
    """A message no model wrote."""
    return [ev.text_message_start(name, 'user', subagent_run_id=owner), ev.text_message_end(name, owner)]


def column(name, *events):
    return [ev.subagent_started(name, name), *events, ev.subagent_error(name, 'Stopped', 'cancelled')]


def turn(number, *events):
    return [ev.step_started(f'turn-{number}'), *events, ev.step_finished(f'turn-{number}')]


def result(name, tool='generate_text', **figures):
    return [ev.tool_call_start(name, tool), ev.tool_call_end(name), ev.tool_call_result('r-' + name, name, 'said', metadata=ours(**figures))]


def child(target):
    return [ev.subagent_started('child', 'a', metadata=ours(agent={'name': 'a', 'number': 1, 'target': target}))]


def summary(**value):
    return [ev.custom(ev.SUMMARY, value)]


class CostCase(StoreCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.numbers = itertools.count(1)
        for host_id, provider in (('local', 'ollama'), ('plan', 'chatgpt')):
            self.db.hosts.add_host(host_id, host_id, 'http://127.0.0.1:9', False, provider)

    def begin(self, events=(), kind='agent', target=LOCAL, project=None, session=None, at=None, **record):
        """A run at work with these events after its start; its id."""
        number = next(self.numbers)
        run, session = f'run-{number}', session or f'session-{number}'
        new = self.db.runs.get_session(session) is None
        self.db.runs.start_run(session, run, kind, {'kind': kind, 'target': target, **record}, {}, at=at,
                               session={**SESSION, 'project_id': project} if new else None)
        self.db.runs.record_change(run, RunChange({}, rec.WORKING), at=at)
        self.db.runs.append_event(run, run, ev.run_started(session, run, ev.run_input(session, run, run, {})))
        for event in events:  # a message's id is no other's
            self.db.runs.append_event(run, run, {**event, 'messageId': f"{run}-{event['messageId']}"} if 'messageId' in event else event)
        return run

    def close(self, run, last=None, usage=None, state=rec.COMPLETED):
        session = self.db.runs.get_run(run)['session_id']
        last = last or ev.run_finished(session, run, ev.success())
        self.db.runs.append_event(run, run, last, change=RunChange({}, state, usage=usage))
        return run

    def figures(self, run):
        return self.rows(self.db, 'SELECT cost, cost_unknown, on_plan FROM runs WHERE id=?', run)[0]

    def ran(self, events=(), usage=None, closing=None, code=None, **fields):
        run = self.begin(events, **fields)
        if code is not None:
            return self.close(run, ev.run_error('No.', code, metadata=closing), usage, rec.FAILED)
        return self.close(run, ev.run_finished('s', run, ev.success(), metadata=closing), usage)


class WorkedOutTests(CostCase):
    def assertFigures(self, expected, *args, **fields):
        cost, unknown, plan = self.figures(self.ran(*args, **fields))
        self.assertEqual((unknown, plan), expected[1:])
        if expected[0] is None:
            self.assertIsNone(cost)
        else:
            self.assertAlmostEqual(cost, expected[0])

    def test_a_run_has_none_until_it_ends(self):
        run = self.begin(reply('m', **money(0.5)))
        self.assertEqual(self.figures(run), (None, None, None))
        self.close(run)
        self.assertEqual(self.figures(run), (0.5, 0, 0))

    def test_an_agent_s_replies_tools_summaries_and_sub_agents_are_added_up_and_its_closing_is_not(self):
        events = [*reply('a', **money(0.5)), *child(LOCAL), *reply('b', 'child', **money(0.25)), *result('t', host='Paid', **money(0.125)),
                  *summary(reason='full', **money(1))]
        self.assertFigures((1.875, 0, 0), events, closing=ours(**money(1.75)))
        self.assertFigures((0.5, 1, 0), [*reply('a', **money(0.5)), *reply('b')])
        self.assertFigures((0.5, 1, 0), [*reply('a', **money(0.5)), *result('t', host='Local')])
        self.assertFigures((0.5, 1, 0), [*reply('a', **money(0.5)), *summary(reason='full')])
        self.assertFigures((0.5, 1, 0), [*reply('a', **money(0.5)), *child(LOCAL), *reply('b', 'child')])
        self.assertFigures((0.5, 0, 0), [*reply('a', **money(0.5)), *result('t', tool='read')])  # it asked no model

    def test_nothing_asked_cost_nothing_and_a_reply_with_no_cost_is_not_known(self):
        self.assertFigures(KNOWN)
        self.assertFigures(KNOWN, closing=ours(asked=False), code='refused')
        self.assertFigures(KNOWN, reply('m', **money(0)))
        self.assertFigures(UNKNOWN, reply('m'))
        self.assertFigures(UNKNOWN, reply('m'), kind='chat', usage=[{'provider': 'ollama', 'model': 'one', 'inputTokens': 1}])
        self.assertFigures(UNKNOWN, reply('m', cost={'amount': 1, 'currency': 'EUR'}))

    def test_a_reply_with_no_figures_is_a_model_s_and_a_person_s_message_is_not(self):
        self.assertFigures(UNKNOWN, bare('m'))
        self.assertFigures(UNKNOWN, reply('m', metrics=None, status='stopped'), code='cancelled')
        self.assertFigures((0.5, 1, 0), [*reply('m', **money(0.5)), *bare('n')])
        self.assertFigures((0.5, 1, 0), [*reply('m', **money(0.5)), *child(LOCAL), *bare('b', 'child')])
        self.assertFigures(ON_THE_PLAN, bare('m'), target=PLAN)
        self.assertFigures((0.5, 0, 1), [*reply('m', **money(0.5)), *child(PLAN), *bare('b', 'child')])
        self.assertFigures((0.5, 0, 0), [*told('p'), *reply('m', **money(0.5)), *child(LOCAL), *told('q', 'child')])
        self.assertFigures(KNOWN, [*told('p'), *result('t', tool='read')], kind='recipe', target=None)  # fixed steps ask no model

    def test_instructions_that_could_not_be_kept_are_no_model_s_answer_and_change_no_figure(self):
        unkept, childs = (ev.custom(ev.INSTRUCTIONS_NOT_KEPT, {'turn': 1, 'phase': 'working', 'model': 'gpt', 'hostName': 'Plan'}, owner)
                          for owner in (None, 'child'))
        self.assertFigures(KNOWN, [unkept])
        self.assertFigures((0.5, 0, 0), [unkept, *reply('m', **money(0.5)), unkept])
        self.assertFigures((0.75, 0, 0), [unkept, *reply('m', **money(0.5)), *child(LOCAL), childs, *reply('b', 'child', **money(0.25))])
        self.assertFigures(UNKNOWN, [unkept, *bare('m')])
        self.assertFigures(ON_THE_PLAN, [unkept, *reply('m')], target=PLAN)

    def test_reasoning_that_no_reply_followed_is_not_known(self):
        thought = [ev.reasoning_start('r', 'child'), ev.reasoning_message_start('r', 'child'), ev.reasoning_message_end('r', 'child'),
                   ev.reasoning_end('r', 'child')]
        self.assertFigures((0.5, 1, 0), [*reply('m', **money(0.5)), *child(LOCAL), *thought])
        self.assertFigures((0.75, 0, 0), [*reply('m', **money(0.5)), *child(LOCAL), *thought, *reply('b', 'child', **money(0.25))])

    def test_each_column_of_a_comparison_goes_by_its_own_model(self):
        def compared(expected, *targets, events, **more):
            self.assertFigures(expected, events, kind='comparison', target=None, targets=list(targets), **more)
        compared(UNKNOWN, LOCAL, LOCAL, events=[*column('a', *bare('m', 'a')), *column('b', *reply('n', 'b'))])
        compared(UNKNOWN, LOCAL, LOCAL, events=[*column('a'), *column('b')], code='cancelled')  # asked, and nothing said
        compared((None, 1, 1), LOCAL, PLAN, events=[*column('a', *bare('m', 'a')), *column('b', *bare('n', 'b'))])
        compared(ON_THE_PLAN, PLAN, PLAN, events=[*column('a', *bare('m', 'a')), *column('b')])
        compared(KNOWN, LOCAL, PLAN, events=[], code='refused')
        compared(ON_THE_PLAN, PLAN, PLAN, events=column('a'), code='interrupted')

    def test_each_turn_of_a_model_conversation_goes_by_its_own_model(self):
        def talked(expected, *targets, events, **more):
            self.assertFigures(expected, events, kind='conversation', target=None, participants=[{'target': each} for each in targets], **more)
        talked(UNKNOWN, LOCAL, LOCAL, events=[*turn(1, *bare('m')), *turn(2, *bare('n'))])
        talked(UNKNOWN, LOCAL, PLAN, events=[*turn(1, *bare('m')), *told('p')])
        talked(ON_THE_PLAN, LOCAL, PLAN, events=turn(2), code='cancelled')  # stopped before it said anything
        talked((None, 1, 1), LOCAL, PLAN, events=[*turn(1, *bare('m')), *turn(2, *bare('n'))])
        talked(KNOWN, LOCAL, PLAN, events=[], code='refused')
        talked((None, 1, 1), LOCAL, PLAN, events=[], code='interrupted')

    def test_a_request_the_run_was_ended_in_is_not_known(self):
        self.assertFigures(UNKNOWN, closing=ours(asked=True), code='cancelled')
        self.assertFigures((0.5, 1, 0), reply('m', **money(0.5)), closing=ours(asked=True, **money(0.5)), code='cancelled')
        self.assertFigures(ON_THE_PLAN, closing=ours(asked=True), code='cancelled', target=PLAN)

    def test_a_decision_and_an_image_say_it_as_they_close(self):
        for kind in ('decision', 'image'):
            with self.subTest(kind=kind):
                self.assertFigures((0.04, 0, 0), result('t'), closing=ours(**money(0.04)), kind=kind)
                self.assertFigures(UNKNOWN, result('t'), kind=kind)
                self.assertFigures(KNOWN, kind=kind, code='refused')  # refused before a host was asked

    def test_a_compact_says_it_as_it_closes_and_not_twice(self):
        self.assertFigures((0.3, 0, 0), summary(reason='asked', **money(0.2)), closing=ours(**money(0.3)), kind=rec.COMPACT, usage=ON_PLAN)
        self.assertFigures(UNKNOWN, summary(reason='asked'), kind=rec.COMPACT)
        self.assertFigures(UNKNOWN, kind=rec.COMPACT, usage=[{'provider': 'ollama', 'model': 'one', 'inputTokens': 1}])
        self.assertFigures(ON_THE_PLAN, summary(reason='asked'), kind=rec.COMPACT, target=PLAN, usage=ON_PLAN)
        self.assertFigures(KNOWN, kind=rec.COMPACT)  # nothing to compact

    def test_a_tool_run_goes_by_its_result(self):
        self.assertFigures((0.25, 0, 0), result('t', host='Paid', **money(0.25)), closing=ours(**money(0.25)), kind='tool')
        self.assertFigures(UNKNOWN, result('t', host='Local'), kind='tool')
        self.assertFigures(KNOWN, result('t', tool='read'), kind='tool')

    def test_what_a_chatgpt_plan_s_model_said_has_no_price_and_is_not_not_known(self):
        self.assertFigures(ON_THE_PLAN, reply('m'), target=PLAN, kind='chat', usage=ON_PLAN)
        self.assertFigures(ON_THE_PLAN, reply('m'), target=GONE, usage=ON_PLAN)  # its host was removed
        self.assertFigures(UNKNOWN, reply('m'), target=GONE)
        self.assertFigures((None, 1, 1), [*reply('m'), *child(PLAN), *reply('b', 'child')])
        self.assertFigures((0.5, 0, 1), [*reply('m', **money(0.5)), *result('t', host='gone', usage=ON_PLAN[0])])
        self.assertFigures((0.5, 0, 1), [*reply('m', **money(0.5)), *result('t', host='plan')])
        self.assertFigures((0.5, 0, 1), [*reply('m', **money(0.5)), *summary(reason='full', usage=ON_PLAN)])
        # A recipe names its model, or leaves it to the roles.
        self.assertFigures(ON_THE_PLAN, reply('m'), target=None, kind='recipe', usage=ON_PLAN)
        self.assertFigures(UNKNOWN, reply('m'), target=None, kind='recipe', usage=[*ON_PLAN, {'provider': 'ollama', 'model': 'one'}])
        self.assertFigures(UNKNOWN, reply('m'), target=None, kind='recipe')
        # A model that takes over from the one the run began with.
        moved = ev.custom(ev.STRETCH_MODEL, {'hostId': 'plan', 'model': 'gpt', 'why': 'planner'})
        self.assertFigures((None, 1, 1), [*reply('m'), moved, *reply('n')])

    def test_a_run_cut_off_at_work_is_not_known_and_one_never_begun_cost_nothing(self):
        cut, tool = self.begin(reply('m', **money(0.5))), self.begin(kind='tool')
        self.db.runs.start_run('waits', 'never', 'agent', {}, {}, session=SESSION)
        self.db.close()
        self.db = self.open()
        self.db.runs.close_interrupted()
        self.assertEqual([self.figures(run) for run in (cut, tool, 'never')], [(0.5, 1, 0), KNOWN, KNOWN])


class SumTests(CostCase):
    def setUp(self):
        super().setUp()
        self.one, self.two = (self.db.projects.put({'name': name})[0]['id'] for name in ('One', 'Two'))

    def sums(self, project, *since):
        return [tuple(each.values()) for each in self.db.projects.spending(project, since or (None,))]

    def test_each_project_has_what_the_runs_that_began_in_it_cost(self):
        run = self.ran(reply('m', **money(0.5)), project=self.one, session='s')
        self.db.projects.move('s', self.two)
        self.ran(reply('n', **money(0.25)), session='s')
        self.assertEqual((self.sums(self.one), self.sums(self.two)), ([(1, 1, 0.5, 0, 0)], [(1, 1, 0.25, 0, 0)]))
        self.ran(summary(reason='asked'), closing=ours(**money(0.125)), kind=rec.COMPACT, session='s')
        self.assertEqual(self.sums(self.two), [(2, 2, 0.375, 0, 0)])
        self.begin(reply('o', **money(9)), project=self.one)  # not ended: not counted yet
        self.assertEqual(self.sums(self.one), [(1, 1, 0.5, 0, 0)])
        self.assertIsNotNone(self.db.runs.get_run(run))
        self.db.runs.delete_session('s')
        self.assertEqual((self.sums(self.one), self.sums(self.two)), ([(0, 0, 0.0, 0, 0)], [(0, 0, 0.0, 0, 0)]))

    def test_the_time_is_when_a_run_began_and_the_sum_reads_the_index_alone_in_one_statement(self):
        for at, events, target in ((100, reply('a', **money(1)), LOCAL), (200, reply('b'), LOCAL), (300, reply('c'), PLAN),
                                   (400, reply('d', **money(2)), LOCAL)):
            self.ran(events, target=target, project=self.one, at=at)
        self.assertEqual(self.sums(self.one, 200, 201, None), [(3, 1, 2.0, 1, 1), (2, 1, 2.0, 0, 1), (4, 2, 3.0, 1, 1)])
        said: list = []
        with self.db._get_conn() as conn:
            conn.set_trace_callback(said.append)
            try:
                self.db.projects.spending(self.one, (200, None))
            finally:
                conn.set_trace_callback(None)
        said = [each for each in said if each.lstrip().startswith('SELECT')]
        self.assertEqual(len(said), 2)
        for each in said:
            plan = [row[3] for row in self.rows(self.db, 'EXPLAIN QUERY PLAN ' + each)]
            self.assertEqual(plan, ['SEARCH runs USING COVERING INDEX runs_of_project (project_id=? AND created_at>?)'])


class UpgradeTests(CostCase):
    def test_the_runs_that_had_ended_are_worked_out_once_by_the_upgrade(self):
        runs = [self.ran(reply('m', **money(0.5))), self.ran(reply('m')), self.ran(reply('m'), target=PLAN), self.ran()]
        waits = self.begin()
        self.db.runs.record_change(waits, RunChange({}, rec.INPUT_REQUIRED))
        expected = [(0.5, 0, 0), UNKNOWN, ON_THE_PLAN, KNOWN, (None, None, None)]
        # The file as version 60 had it.
        with self.db._get_conn() as conn:
            conn.execute('ALTER TABLE mcp_server_tool_list DROP COLUMN trusted')
            conn.execute('DROP TABLE run_instructions')
            conn.execute('DROP INDEX runs_of_project')
            for column in ('cost', 'cost_unknown', 'on_plan'):
                conn.execute(f'ALTER TABLE runs DROP COLUMN {column}')
            conn.execute('CREATE INDEX runs_of_project ON runs(project_id, created_at DESC)')
            conn.execute('PRAGMA user_version=60')
            conn.commit()
        self.db.close()
        with patch.object(run_costs, 'worked_out', wraps=run_costs.worked_out) as worked_out:
            self.db = self.open()
            self.assertEqual(self.db.upgraded_from, 60)
            self.assertEqual([self.figures(run) for run in (*runs, waits)], expected)
            self.assertEqual(worked_out.call_count, 7)  # and three again by version 63, of which nothing was not known
            with contextlib.closing(sqlite3.connect(self.db.backup_path)) as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 60)
            self.db.close()
            self.db = self.open()
            self.assertEqual((self.db.upgraded_from, self.db.backup_path), (None, None))
            self.assertEqual((worked_out.call_count, [self.figures(run) for run in (*runs, waits)]), (7, expected))
        self.assertEqual(len(list(Path(self.folder).glob('*.bak'))), 1)
        self.assertEqual(database.target_version(), 64)

    def test_the_runs_of_version_62_whose_cost_was_said_to_be_known_are_worked_out_again(self):
        def ran(expected, was, *args, **fields):
            run = self.ran(*args, **fields)
            self.assertEqual(self.figures(run), expected)
            made.append((run, was, expected))
            return run
        made: list = []
        two, talk = [LOCAL, LOCAL], [{'target': LOCAL}, {'target': PLAN}]
        ran(UNKNOWN, KNOWN, [*column('a', *bare('m', 'a')), *column('b', *bare('n', 'b'))], kind='comparison', target=None, targets=two)
        ran((None, 1, 1), KNOWN, [*turn(1, *bare('m')), *turn(2, *bare('n'))], kind='conversation', target=None, participants=talk)
        for kind in ('chat', 'agent', 'generate', 'recipe'):
            ran(UNKNOWN, KNOWN, bare('m'), kind=kind)
        ran((0.5, 1, 0), (0.5, 0, 0), [*reply('m', **money(0.5)), *bare('n')])
        ran(ON_THE_PLAN, KNOWN, bare('m'), target=PLAN)
        ran((0.5, 0, 0), (0.5, 0, 0), [*told('p'), *reply('m', **money(0.5))])
        ran(KNOWN, KNOWN, code='refused', closing=ours(asked=False))
        ran(UNKNOWN, UNKNOWN, reply('m'))  # known not to be known: left as it is
        self.db.hosts.add_host('gone', 'gone', 'http://127.0.0.1:9', False, 'chatgpt')
        ran(ON_THE_PLAN, ON_THE_PLAN, closing=ours(asked=True), code='cancelled', target=GONE)
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM hosts WHERE id='gone'")  # nothing says now that it was a plan's
            conn.executemany('UPDATE runs SET cost=?, cost_unknown=?, on_plan=? WHERE id=?', [(*was, run) for run, was, _now in made])
            conn.execute('ALTER TABLE mcp_server_tool_list DROP COLUMN trusted')
            conn.execute('PRAGMA user_version=62')
            conn.commit()
        waits = self.begin(bare('m'))
        self.db.close()
        with patch.object(run_costs, 'worked_out', wraps=run_costs.worked_out) as worked_out:
            self.db = self.open()
        self.assertEqual((self.db.upgraded_from, worked_out.call_count), (62, len(made) - 1))
        self.assertEqual([self.figures(run) for run, _was, _now in made], [now for _run, _was, now in made])
        self.assertEqual(self.figures(waits), (None, None, None))
        with contextlib.closing(sqlite3.connect(self.db.backup_path)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM runs WHERE cost_unknown=0').fetchone()[0], len(made) - 1)


class EngineTests(SubagentCase):
    """What real runs leave on their rows."""

    def open(self):
        runtime = super().open()
        catalog = runtime.context.services.catalog
        listed = catalog.models.side_effect
        catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            (name, priced() if name == self.priced else details) for name, details in listed(connection, cancel, refresh)]
        return runtime

    def setUp(self):
        self.priced = 'one'
        super().setUp()

    def figures(self, task):
        with self.db._get_conn() as conn:
            return tuple(conn.execute('SELECT cost, cost_unknown, on_plan FROM runs WHERE id=?', (task['id'],)).fetchone())

    def with_a_child(self):
        self.child('Task A.', answering(piece('A done.'), done(1000, 500)))
        return self.go([piece(calls=[spawn('Task A.', name='a')]), done(1000, 500)],
                       [piece(calls=[wait('a', seconds=30)]), done(1000, 500)], [piece('Done.'), done(1000, 500)])

    def test_an_agent_with_a_sub_agent_has_all_of_it_and_with_no_price_none(self):
        task = self.with_a_child()
        cost, unknown, plan = self.figures(task)
        self.assertAlmostEqual(cost, 4 * 0.002)
        self.assertEqual((unknown, plan), (0, 0))
        self.priced = None
        self.assertEqual(self.figures(self.with_a_child()), UNKNOWN)

    def test_a_run_stopped_as_its_host_answers_is_not_known(self):
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.sent(send_params('Do it.', TARGET))
        self.assertTrue(entered.wait(20))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(self.figures(task), UNKNOWN)


BARE = {'message': {'content': ''}, 'done': True}  # the end of a reply whose host says nothing of it


class NoFiguresTests(ComparisonCase):
    """Real runs of each kind whose hosts give neither prices, nor token counts, nor any other figure (WP-447)."""
    leave_out = tuple(kind.name for kind in APP_KINDS)

    def setUp(self):
        for name, scripted in (('generate', lambda host=None, **kwargs: iter([{'response': 'Blue.', 'done': False}, {'response': '', 'done': True}])),
                               ('running', lambda host=None, *args, **kwargs: [])):
            patcher = provider_patch(name, side_effect=scripted)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()
        for model in ('one', 'two', 'three'):
            self.answers[model] = lambda kwargs: iter([piece('Blue.'), dict(BARE)])
        self.project = self.engine.put_project({'name': 'Heron'})['project']['id']

    def listed(self, connection):
        return [(name, {'capabilities': ['completion', 'tools']}) for name, _none in super().listed(connection)]

    def figures(self, task):
        with self.db._get_conn() as conn:
            return tuple(conn.execute('SELECT cost, cost_unknown, on_plan FROM runs WHERE id=?', (task['id'],)).fetchone())

    def ended(self, task, state=rec.COMPLETED):
        self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.state(task['id']), state, self.task(task['id']))
        return self.figures(task)

    def compared(self, *models, project_id=None):
        return self.engine.send(comparison.send_params(self.settings(), self.targets(*models), 'Name a flower.', project_id=project_id))

    def talk(self):
        people = [RequestSettings(ModelTarget('a41d', None, model), WireOptions()) for model in ('one', 'two')]
        return self.engine.send(model_conversation.send_params(people, 1, 'Discuss.'))

    def test_a_comparison_of_two_models_is_not_known_on_the_project_s_page(self):
        self.ended(self.compared(project_id=self.project))
        spent = self.engine.project_overview({'id': self.project})['spending']
        self.assertEqual([spending_words(spent[part]) for part in ('days30', 'all')], ['Not known: its 1 run gave no cost'] * 2)

    def test_a_column_with_figures_makes_none_of_the_other_s(self):
        self.answers['two'] = lambda kwargs: iter([piece('Red.'), done(10, 5)])
        self.assertEqual(self.ended(self.compared('one', 'two')), UNKNOWN)

    def test_a_reply_with_no_figures_is_not_known_in_a_run_of_any_kind(self):
        self.db.settings.bind_role('writer', 'a41d', 'one')
        one = RequestSettings(ModelTarget('a41d', None, 'one'), WireOptions())
        recipe = {'format': 1, 'name': 'Asked', 'prompt': 'Do it.', 'roles': {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}}
        for kind, params in (('chat', chat_run.send_params(one, 'Why?')), ('generate', generate_run.send_params(one, 'Why?')),
                             ('agent', send_params('Do it.', TARGET, tools=[])), ('recipe', request.recipe_params(document=recipe)),
                             ('tool', tool_run.send_params('generate_text', {'prompt': 'Why?'}))):
            with self.subTest(kind=kind):
                self.assertEqual(self.ended(self.engine.send(params)), UNKNOWN)
        self.assertEqual(self.ended(self.talk()), UNKNOWN)

    def test_a_column_that_failed_or_was_stopped_is_not_known_with_words_and_without(self):
        def broken(*before):
            def chat(kwargs):
                yield from before
                raise ProviderError('No more.')
            return chat
        self.answers.update(one=broken(piece('Bl')), two=broken())
        self.assertEqual(self.ended(self.compared('one', 'two'), rec.FAILED), UNKNOWN)
        self.assertEqual(self.ended(self.compared('two', 'two'), rec.FAILED), UNKNOWN)
        entered = [threading.Event(), threading.Event()]
        self.answers.update(one=waiting(entered[0]), two=waiting(entered[1]))
        task = self.compared('one', 'two')
        self.assertTrue(all(each.wait(20) for each in entered))
        self.engine.cancel_task({'id': task['id']})
        self.assertEqual(self.ended(task, rec.CANCELED), UNKNOWN)

    def test_a_model_conversation_stopped_at_its_first_turn_is_not_known(self):
        entered = threading.Event()
        self.answers['one'] = waiting(entered)
        task = self.talk()
        self.assertTrue(entered.wait(20))
        self.engine.cancel_task({'id': task['id']})
        self.assertEqual(self.ended(task, rec.CANCELED), UNKNOWN)

    def test_a_run_refused_before_its_host_was_asked_cost_nothing(self):
        gone = RequestSettings(ModelTarget('a41d', None, 'no-such-model'), WireOptions())
        for params in (chat_run.send_params(gone, 'Why?'), send_params('Do it.', rec.target('a41d', 'no-such-model'), tools=[]),
                       comparison.send_params(self.settings(), self.targets('one', 'no-such-model'), 'Why?'),
                       model_conversation.send_params([gone, gone], 1, 'Discuss.')):
            with self.subTest(kind=params['metadata'][rec.EXT]['kind']):
                self.assertEqual(self.ended(self.engine.send(params), rec.FAILED), KNOWN)
        self.assertEqual(self.calls, [])
