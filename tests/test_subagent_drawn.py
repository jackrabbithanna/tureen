"""A run's sub-agents as the window draws them (step 10, WP-262), from the run of three agents written by hand as the
loop writes it (`subagent_log`, which `test_subagent_views` holds against the same scene played through a real
engine): on the timeline the Agents tab and the Activity window share (`agent_view.AgentRows`), each agent one group
under the call that started it, its name, state and turns, Stop while it works, its reply its own model's; the
message that told the parent drawn as a small note, a sub-agent's task as the run's words, never the person's
bubble; a question's card naming the agent that asks once, a limit's naming nobody; and the Activity window's list of
a run's agents. Needs a display."""
import unittest

from gi.repository import Gdk, Gtk

import subagent_log
from src import run_words
from src.engine import events as ev
from src.engine import records as rec
from src.widgets import agent_view, timeline as tl
from src.widgets.approval_card import ApprovalRow
from test_timeline import MemoryEngine, MemoryStore, shown
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 15
T, S = 't', 's'


def texts(widget):
    """The text of every label under `widget` that is shown, in order."""
    found = []

    def walk(node):
        if not node.get_visible():
            return
        if isinstance(node, Gtk.Label) and node.get_text():
            found.append(node.get_text())
        elif isinstance(node, Gtk.Button) and node.get_label():
            found.append(node.get_label())
            return
        child = node.get_first_child()
        while child is not None:
            walk(child)
            child = child.get_next_sibling()
    walk(widget)
    return found


class Directory:
    """No host and no tool known: the rows say what the run's record holds."""

    def host(self, host_id):
        return None

    def tool(self, name):
        return None


def working(task_id=T, session_id=S):
    """The run while its three agents work: cut before the first of them ends."""
    rows = subagent_log.rows(task_id, session_id)
    cut = next(index for index, row in enumerate(rows) if row['type'] == ev.SUBAGENT_FINISHED)
    return {'id': task_id, 'state': rec.WORKING, 'events': rows[:cut]}


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class DrawnTests(unittest.TestCase):
    def draw(self, run):
        self.engine = MemoryEngine(MemoryStore({S: [run]}))
        self.engine.stop_subagent = lambda params: self.stopped.append(params)
        # The task as the run's own state says, where the memory engine's would say it failed.
        self.engine.get_task = lambda params: {'id': params['id'], 'status': {'state': run['state']}}
        self.stopped: list = []
        rows = self.rows = agent_view.AgentRows(self.engine, Directory(), lambda work: work() or True)
        timeline = self.timeline = rows.make_timeline(vexpand=True)
        self.addCleanup(timeline.close)

        def changed(*_args):
            rows.runs_changed()
            timeline.relabel()
        timeline.connect('run-changed', changed)
        timeline.connect('loaded', changed)
        timeline.connect('stop-subagent', lambda _timeline, task_id, agent: self.engine.stop_subagent(
            {'taskId': task_id, 'subagentRunId': agent}))
        shown(self, timeline, height=4000)
        timeline.open(self.engine, S)
        pump_until(lambda: timeline.complete and timeline.rows(), WAIT)
        changed()
        return timeline

    def widget(self, row_id):
        """The widget drawing a row, brought into view."""
        self.assertTrue(self.timeline.show_row(row_id), row_id)
        pump_until(lambda: self.timeline.row_widget(row_id) is not None and texts(self.timeline.row_widget(row_id)),
                   WAIT)
        return self.timeline.row_widget(row_id)

    def heading(self, name):
        """The id of the one subagent row shown for the agent `name`."""
        found = [row_id for row_id, kind in self.timeline.rows() if kind == tl.SUBAGENT
                 and row_id.endswith(':' + subagent_log.agent_id(T, name))]
        self.assertEqual(len(found), 1, self.timeline.rows())
        return found[0]

    def test_each_agent_is_one_group_under_its_call_with_its_name_state_and_turns(self):
        timeline = self.draw(subagent_log.run(T, S))
        said = {name: texts(self.widget(self.heading(name))) for name in subagent_log.NAMES}
        self.assertEqual(said, {'a': ['a · two', 'Waiting for an answer', '1 turn'], 'b': ['b · two', 'Waiting', '1 turn'],
                                'c': ['c · two', 'Ended', '1 turn']})
        # Under the call that started it: a's heading follows the call's row, its rows one level in.
        rows = timeline.rows()
        place = rows.index((self.heading('a'), tl.SUBAGENT))
        self.assertEqual(rows[place - 1], (f'{T}/{tl.rd.TOOL_CALL}:{T}-spawn-a', tl.TOOL))
        # c's answer is a reply as any, its own model's, under it.
        reply = f'{T}/{tl.rd.MESSAGE}:{T}-rc1'
        self.assertIn((reply, tl.ASSISTANT), rows)
        self.assertEqual(self.rows.labels(self.timeline_row(reply))['model'], subagent_log.CHILD_TARGET['model'])
        # Each sub-agent's task is the run's words, never the person's bubble.
        task = f'{T}/{tl.rd.MESSAGE}:{T}-task-a'
        self.assertIn((task, tl.RUN_WORDS), rows)
        self.assertEqual(texts(self.widget(task)), ['a: Task A.'])
        self.assertEqual([row_id for row_id, kind in rows if kind == tl.USER], [f'{T}/{tl.rd.MESSAGE}:{T}-u'])

    def timeline_row(self, row_id):
        return next(row for row in self.timeline.store if row.id == row_id)

    def test_an_agent_announced_again_is_one_group_its_rows_in_order_and_the_telling_a_note(self):
        timeline = self.draw(subagent_log.run(T, S, carried=True))
        rows = timeline.rows()
        # a's second item is left out; its rows follow the first's, at the same depth.
        further = [row.id for row in timeline.store if row.kind == tl.SUBAGENT and row.id not in dict(rows)]
        self.assertEqual(len(further), 2, further)  # a's and b's
        said = {name: texts(self.widget(self.heading(name))) for name in subagent_log.NAMES}
        self.assertEqual(said, {'a': ['a · two', 'Ended', '2 turns'], 'b': ['b · two', 'Ended', '2 turns'],
                                'c': ['c · two', 'Ended', '1 turn']})
        ids = [row_id for row_id, _kind in rows]
        # a's call in the first stretch, its reply in the second.
        first, second = ids.index(f'{T}/{tl.rd.TOOL_CALL}:{T}-write'), ids.index(f'{T}/{tl.rd.MESSAGE}:{T}-ra2')
        start = ids.index(self.heading('a'))
        self.assertTrue(start < first < second < ids.index(self.heading('b')), rows)
        depth = {row.id: row.depth for row in timeline.store}
        # Each in its turn's group, one level under a's heading.
        self.assertEqual(depth[ids[first]], depth[ids[second]])
        self.assertEqual(depth[ids[first]], depth[self.heading('a')] + 2)
        for uid, name in (('told-c', 'c'), ('told-a', 'a')):
            row_id = f'{T}/{tl.rd.MESSAGE}:{T}-{uid}'
            self.assertIn((row_id, tl.RUN_WORDS), rows)
            self.assertEqual(texts(self.widget(row_id)), [f'{name} ended and the agent was told.'])
        self.assertEqual([row_id for row_id, kind in rows if kind == tl.USER], [f'{T}/{tl.rd.MESSAGE}:{T}-u'])
        # The run's note and its answer are the first agent's: its last reply.
        self.assertIsNone(agent_view.run_note(timeline.session.runs[T]))

    def test_stop_on_a_working_agent_s_heading_stops_that_agent(self):
        self.draw(working())
        widget = self.widget(self.heading('b'))
        self.assertEqual(texts(widget), ['b · two', 'Working', 'Stop', '1 turn'])
        widget.cancel.emit('clicked')
        self.assertEqual(self.stopped, [{'taskId': T, 'subagentRunId': subagent_log.agent_id(T, 'b')}])
        self.assertFalse(widget.cancel.get_sensitive())  # one press asks

    def test_an_ended_agent_has_no_stop(self):
        self.draw(subagent_log.run(T, S, carried=True))
        self.assertNotIn('Stop', texts(self.widget(self.heading('a'))))

    def test_a_recipe_s_agent_shows_the_recipe_beside_its_name(self):
        self.draw(subagent_log.run(T, S, recipe='Summarise'))
        self.assertEqual(texts(self.widget(self.heading('b')))[0], 'b · Summarise · two')

    def test_an_agent_s_heading_says_its_model_and_its_thinking(self):
        self.draw(subagent_log.run(T, S, recipe='Summarise', thinking={'a': 'high', 'b': False}))
        self.assertEqual([texts(self.widget(self.heading(name)))[0] for name in subagent_log.NAMES],
                         ['a · two · Thinking: High', 'b · Summarise · two · Thinking: Off', 'c · two'])

    def test_a_cut_reply_is_drawn_stopped(self):
        run = subagent_log.run(T, S, carried=True)
        for row in run['events']:
            if row['type'] == ev.TEXT_MESSAGE_END and row['event']['messageId'] == f'{T}-ra2':
                row['event'] = ev.text_message_end(f'{T}-ra2', subagent_run_id=subagent_log.agent_id(T, 'a'),
                                                   metadata=ev.tureen_metadata(status='stopped', interrupted=True))
        self.draw(run)
        self.assertIn('Stopped', texts(self.widget(f'{T}/{tl.rd.MESSAGE}:{T}-ra2')))

    def test_a_name_with_marks_is_drawn_plain(self):
        run = subagent_log.run(T, S)
        for row in run['events']:
            if row['type'] == ev.SUBAGENT_STARTED and row['event']['subagentRunId'] == subagent_log.agent_id(T, 'b'):
                row['event']['name'] = 'b\u202ex'
        self.draw(run)
        found = [row_id for row_id, kind in self.timeline.rows() if kind == tl.SUBAGENT
                 and row_id.endswith(':' + subagent_log.agent_id(T, 'b'))]
        self.assertEqual(texts(self.widget(found[0]))[0], 'b\ufffdx · two')

    def ended_with(self, name, nth, message):
        """The run carried to its end, the `nth` end of `name` (0 the first) a failure in `message`'s words."""
        run = subagent_log.run(T, S, carried=True)
        agent = subagent_log.agent_id(T, name)
        ends = [row for row in run['events'] if row['type'] == ev.SUBAGENT_FINISHED
                and row['event']['subagentRunId'] == agent]
        ends[nth]['type'] = ev.SUBAGENT_ERROR
        ends[nth]['event'] = ev.subagent_error(agent, message)
        return run

    def test_the_heading_says_the_state_and_the_failure_of_the_agent_s_last_item(self):
        # a failed where it asked, and was then sent more and ended: the heading says it ended, with no failure.
        self.draw(self.ended_with('a', 0, 'First failure.'))
        said = texts(self.widget(self.heading('a')))
        self.assertEqual(said[:2], ['a · two', 'Ended'])
        self.assertNotIn('First failure.', said)
        self.timeline.close()
        # b failed in its last: the heading says so, with its words.
        self.draw(self.ended_with('b', 1, 'Second failure.'))
        said = texts(self.widget(self.heading('b')))
        self.assertEqual(said[:2], ['b · two', 'Failed'])
        self.assertIn('Second failure.', said)

    def test_under_a_run_cancelled_while_it_waited_no_agent_works_or_waits(self):
        run = subagent_log.run(T, S)
        run['state'] = rec.CANCELED
        self.draw(run)
        said = {name: texts(self.widget(self.heading(name)))[:2] for name in subagent_log.NAMES}
        self.assertEqual(said, {'a': ['a · two', 'Stopped'], 'b': ['b · two', 'Stopped'], 'c': ['c · two', 'Ended']})
        self.assertEqual(run_words.agents_words(list(self.rows.agents_of(self.timeline.session.runs[T]).values())),
                         '3 sub-agents, 0 working')

    def test_a_pooled_heading_s_stop_is_fresh_for_the_row_it_is_bound_to(self):
        self.draw(working())
        widget = self.widget(self.heading('b'))
        widget.cancel.emit('clicked')
        self.assertFalse(widget.cancel.get_sensitive())
        other = next(row for row in self.timeline.store if row.id == self.heading('a'))
        widget.unbind()
        widget.bind(other)
        self.assertTrue(widget.cancel.get_sensitive())
        self.assertEqual(texts(widget)[:2], ['a · two', 'Working'])

    def cards(self):
        return [(row_id, texts(self.widget(row_id))) for row_id, kind in self.timeline.rows() if kind == tl.INTERRUPT]

    def test_a_sub_agent_s_card_names_it_once_and_two_cards_each_their_own(self):
        self.draw(subagent_log.run(T, S, question='ab'))
        cards = self.cards()
        self.assertEqual(len(cards), 2)
        for (_row_id, said), name in zip(cards, 'ab'):
            self.assertIsInstance(self.timeline.row_widget(_row_id), ApprovalRow)
            self.assertEqual([text for text in said if f'Sub-agent {name}' in text],
                             [f'Sub-agent {name}: Allow Note to run?'], said)
            self.assertFalse([text for text in said if f'Sub-agent {"ba"[name == "b"]}' in text], said)

    def test_a_limit_s_card_names_no_agent(self):
        self.draw(subagent_log.run(T, S, question='limit'))
        (_row_id, said), = self.cards()
        self.assertIn(subagent_log.LIMIT, said)
        self.assertFalse([text for text in said if 'Sub-agent' in text], said)



def plan(pairs, owner=None, explanation=None):
    """An agent's plan (WP-265) as the loop writes it: the activity of its owner, `pairs` each (text, status)."""
    content = {'steps': [{'step': text, 'status': status} for text, status in pairs], 'callId': 'c'}
    if explanation is not None:
        content['explanation'] = explanation
    return ev.activity_snapshot('plan' if owner is None else f'plan-{owner}', 'plan', content,
                                subagent_run_id=owner)


def with_plans(run, *placed):
    """`run` with each event of `placed`, (the id of the message whose end it follows, the event), put after it, the
    rows numbered again."""
    events = [row['event'] for row in run['events']]
    contents = [row['content'] for row in run['events']]
    for after, event in placed:
        at = next(index for index, found in enumerate(events) if found['type'] == ev.TEXT_MESSAGE_END
                  and found['messageId'] == after) + 1
        events.insert(at, event)
        contents.insert(at, None)
    run['events'] = [{'sequence': number, 'type': event['type'], 'event': event, 'content': content}
                     for number, (event, content) in enumerate(zip(events, contents), 1)]
    return run


FIRST = (('Start the agents', 'completed'), ('Wait for them', 'in_progress'), ('Answer', 'pending'))
LATER = (('Start the agents', 'completed'), ('Wait for them', 'completed'), ('Answer', 'in_progress'))
CHILD = (('Look in the box', 'in_progress'),)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class PlanTests(unittest.TestCase):
    """An agent's plan (WP-265): one row at the head of its agent's work, after its first message, updated in place
    and kept after the run ends; a sub-agent's in its group; the calls themselves rows as any."""
    HEAD = f'plan:{T}/{tl.rd.ACTIVITY}:plan'
    draw, widget = DrawnTests.draw, DrawnTests.widget

    def plans(self):
        return [(row_id, kind) for row_id, kind in self.timeline.rows() if kind == tl.PLAN]

    def plan_widget(self, row_id):
        widget = self.widget(row_id)
        self.assertIsInstance(widget, tl.PlanRow)
        return widget

    def test_the_first_agent_s_plan_is_one_row_after_the_person_s_message_as_it_last_stood(self):
        a = subagent_log.agent_id(T, 'a')
        run = with_plans(subagent_log.run(T, S, carried=True), (f'{T}-p1', plan(FIRST, explanation='Three agents.')),
                         (f'{T}-p3', plan(LATER)), (f'{T}-task-a', plan(CHILD, a)))
        timeline = self.draw(run)
        child = f'plan:{T}/{tl.rd.ACTIVITY}:plan-{a}'
        self.assertEqual(self.plans(), [(self.HEAD, tl.PLAN), (child, tl.PLAN)])
        rows = timeline.rows()
        # At the head of the run, right after the person's message, however many times it was written.
        self.assertEqual(rows[rows.index((self.HEAD, tl.PLAN)) - 1], (f'{T}/{tl.rd.MESSAGE}:{T}-u', tl.USER))
        widget = self.plan_widget(self.HEAD)
        self.assertEqual(texts(widget), ['Plan', '2 of 3 done', '✓', 'Start the agents', '✓', 'Wait for them', '▶',
                                         'Answer'])
        self.assertEqual(widget.shown(), [('✓', 'Done', 'Start the agents'), ('✓', 'Done', 'Wait for them'),
                                          ('▶', 'In progress', 'Answer')])
        # The child's in its group, after its task, at its depth; never in the head's row.
        self.assertEqual(rows[rows.index((child, tl.PLAN)) - 1], (f'{T}/{tl.rd.MESSAGE}:{T}-task-a', tl.RUN_WORDS))
        depth = {row.id: row.depth for row in timeline.store}
        self.assertEqual(depth[child], depth[f'{T}/{tl.rd.MESSAGE}:{T}-task-a'])
        self.assertGreater(depth[child], depth[self.HEAD])
        self.assertEqual(texts(self.plan_widget(child)), ['Plan', '0 of 1 done', '▶', 'Look in the box'])
        # No note of the activity's own.
        self.assertFalse([row_id for row_id, kind in rows if kind == tl.NOTE and 'activity:plan' in row_id])

    def test_a_plan_written_live_stands_in_place_and_stays_after_the_run_ends(self):
        run = working()
        timeline = self.draw(run)
        reader = timeline.session.runs[T]
        sequence = len(run['events'])
        a = subagent_log.agent_id(T, 'a')

        def fed(event):
            nonlocal sequence
            sequence += 1
            timeline.apply(reader.feed(sequence, event))

        fed(plan(FIRST, explanation='Three agents.'))
        pump_until(lambda: self.plans() == [(self.HEAD, tl.PLAN)], WAIT)
        widget = self.plan_widget(self.HEAD)
        self.assertEqual(texts(widget)[:3], ['Plan', '1 of 3 done', 'Three agents.'])
        fed(plan(LATER))
        pump_until(lambda: texts(self.plan_widget(self.HEAD))[:2] == ['Plan', '2 of 3 done'], WAIT)
        self.assertNotIn('Three agents.', texts(self.plan_widget(self.HEAD)))
        self.assertEqual(self.plans(), [(self.HEAD, tl.PLAN)])
        # A sub-agent's, beside it in its own group.
        fed(plan(CHILD, a))
        child = f'plan:{T}/{tl.rd.ACTIVITY}:plan-{a}'
        pump_until(lambda: self.plans() == [(self.HEAD, tl.PLAN), (child, tl.PLAN)], WAIT)
        rows = timeline.rows()
        self.assertEqual(rows[rows.index((child, tl.PLAN)) - 1], (f'{T}/{tl.rd.MESSAGE}:{T}-task-a', tl.RUN_WORDS))
        # The plan's call is a row as any.
        fed(ev.tool_call_start(f'{T}-plan-call', 'update_plan', f'{T}-p2'))
        fed(ev.tool_call_end(f'{T}-plan-call'))
        pump_until(lambda: (f'{T}/{tl.rd.TOOL_CALL}:{T}-plan-call', tl.TOOL) in timeline.rows(), WAIT)
        # The run ends (stopped here): the plan stays as it last stood.
        timeline.apply(reader.know_task(rec.CANCELED))
        pump_until(lambda: texts(self.plan_widget(self.HEAD))[:2] == ['Plan', '2 of 3 done'], WAIT)
        self.assertEqual(self.plans(), [(self.HEAD, tl.PLAN), (child, tl.PLAN)])

    def test_a_plan_cleared_has_no_row_and_the_plan_a_run_was_given_has_none_either(self):
        """WP-282, WP-283: a call with no steps takes the plan's row away, a sub-agent's too, and the next plan is a
        row again, drawn whole, where it was; the session's plan the run was given, the model's words, is no row of
        its own."""
        run = working()
        timeline = self.draw(run)
        reader = timeline.session.runs[T]
        sequence = len(run['events'])
        a = subagent_log.agent_id(T, 'a')
        child = f'plan:{T}/{tl.rd.ACTIVITY}:plan-{a}'

        def fed(event):
            nonlocal sequence
            sequence += 1
            timeline.apply(reader.feed(sequence, event))

        fed(ev.custom(ev.PLAN_GIVEN, {'plan': {'plan': []}, 'taskId': 'earlier', 'done': 0, 'count': 1,
                                      'content': 'Your plan as you last wrote it'}))
        fed(ev.custom(ev.OWN_INSTRUCTIONS, {'content': 'Be brief.'}))  # the person's own (WP-373): no row either
        fed(ev.custom(ev.INSTRUCTIONS_NOT_KEPT, {'turn': 1, 'phase': 'working', 'model': 'one', 'hostName': 'Local'}))  # WP-448
        fed(ev.custom(ev.NOTES, {'notes': [], 'count': 0}))  # nor the notes a run is sent (WP-374)
        fed(plan(FIRST, explanation='Three agents.'))
        fed(plan(CHILD, a))
        pump_until(lambda: self.plans() == [(self.HEAD, tl.PLAN), (child, tl.PLAN)], WAIT)
        self.assertFalse([row_id for row_id, kind in timeline.rows() if kind == tl.NOTE and 'custom' in row_id])
        fed(plan(()))
        # No row, no bare heading.
        pump_until(lambda: self.plans() == [(child, tl.PLAN)], WAIT)
        self.assertNotIn(self.HEAD, [row.id for row in timeline.store])
        fed(plan((), a))
        pump_until(lambda: self.plans() == [], WAIT)
        fed(plan(LATER))
        pump_until(lambda: self.plans() == [(self.HEAD, tl.PLAN)], WAIT)
        rows = timeline.rows()
        self.assertEqual(rows[rows.index((self.HEAD, tl.PLAN)) - 1], (f'{T}/{tl.rd.MESSAGE}:{T}-u', tl.USER))
        pump_until(lambda: texts(self.plan_widget(self.HEAD))[:2] == ['Plan', '2 of 3 done'], WAIT)
        self.assertEqual(self.plan_widget(self.HEAD).shown(), [('✓', 'Done', 'Start the agents'),
                                                               ('✓', 'Done', 'Wait for them'),
                                                               ('▶', 'In progress', 'Answer')])
        fed(plan(CHILD, a))
        pump_until(lambda: self.plans() == [(self.HEAD, tl.PLAN), (child, tl.PLAN)], WAIT)
        rows = timeline.rows()
        self.assertEqual(rows[rows.index((child, tl.PLAN)) - 1], (f'{T}/{tl.rd.MESSAGE}:{T}-task-a', tl.RUN_WORDS))
        self.assertFalse([row_id for row_id, kind in timeline.rows() if kind == tl.NOTE and 'custom' in row_id])

    def test_a_stored_run_whose_plan_was_cleared_opens_with_no_row(self):
        a = subagent_log.agent_id(T, 'a')
        run = with_plans(subagent_log.run(T, S, carried=True), (f'{T}-p1', plan(FIRST)), (f'{T}-p3', plan(())),
                         (f'{T}-task-a', plan(CHILD, a)))
        self.draw(run)
        pump_until(lambda: self.plans() == [(f'plan:{T}/{tl.rd.ACTIVITY}:plan-{a}', tl.PLAN)], WAIT)
        self.assertNotIn(self.HEAD, [row.id for row in self.timeline.store])


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class AgentsListTests(unittest.TestCase):
    def test_the_list_names_each_agent_its_state_and_stop_for_one_working(self):
        stopped: list = []
        listed = agent_view.AgentsList(lambda task_id, agent, failed: (stopped.append((task_id, agent)), failed()))
        holder = Gtk.Box()
        holder.append(listed)
        shown(self, holder)
        engine = MemoryEngine(MemoryStore({S: [working()]}))
        from src.engine.reader import RunReader
        reader = RunReader(T)
        reader.feed_rows(engine.read_events({'taskId': T}))
        listed.show(reader)
        pump_until(lambda: listed.get_visible(), WAIT)
        said = texts(listed)
        for name in subagent_log.NAMES:
            self.assertIn(f'{name} · two', said)
        self.assertEqual(said.count('Stop'), 3)
        self.assertEqual(said.count('Working'), 3)
        listed.buttons[subagent_log.agent_id(T, 'c')].emit('clicked')
        self.assertEqual(stopped, [(T, subagent_log.agent_id(T, 'c'))])
        # The stop could not be asked: the button is given back.
        self.assertTrue(listed.buttons[subagent_log.agent_id(T, 'c')].get_sensitive())
        # Under a run that ended while they worked, none works: no Stop.
        reader = RunReader(T)
        reader.feed_rows(engine.read_events({'taskId': T}))
        reader.know_task(rec.CANCELED)
        listed.show(reader)
        said = texts(listed)
        self.assertEqual((said.count('Stop'), said.count('Stopped')), (0, 3))
        reader = RunReader(T)
        reader.feed_rows(subagent_log.rows(T, S, carried=True))
        listed.show(reader)
        said = texts(listed)
        self.assertEqual((said.count('Stop'), said.count('Ended')), (0, 3))
        reader = RunReader(T)
        reader.feed_rows(subagent_log.rows(T, S)[:3])
        listed.show(reader)
        self.assertFalse(listed.get_visible())  # a run with no sub-agent lists none
        self.assertEqual(run_words.agents(reader.root), [])


if __name__ == '__main__':
    unittest.main()
