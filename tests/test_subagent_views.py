"""What a person reads of a run's sub-agents (step 10, WP-262), with no window: a run of three agents played through a
real engine with a scripted host (`ThreeAgents`: a parent starts a, b and c; c answers at once; a asks to write while
b works, so the run waits with a's question; answered, a and b go on, the parent is told of each ending and answers),
and the same scene written by hand (`subagent_log`), which the window's tests draw: `run_words.agents` reads both
alike. Each agent once, its state and turns; the message that told the parent is the run's, never the user's, and is
not searched; `tureen history show`'s tree; the export, a sub-agent's messages under its call with its name and the
telling the run's; a search hit in a sub-agent's reply named by it; and its run's answer the first agent's."""
import io
import json
import threading
import unittest

import subagent_log
import test_engine
from engine_kind import WAIT
from src import export, history, run_words
from src.cli import history as cli_history
from src.cli import options, runner
from src.cli.output import Output
from src.engine import events as ev_types
from src.engine import reader as rd
from src.engine import records as rec
from src.export import session_snapshot
from src.run_derived import derive_run
from test_agent_stuck import gated
from test_agent_subagents import WRITE, QuestionCase, spawn, wait
from test_chat_run import answering, call, done, piece

INDENT = '  '


def summary(found):
    """(name, state, turns, how many items) of each agent `run_words.agents` gives."""
    return [(agent.name, agent.state, agent.turns, len(agent.items)) for agent in found]


def tree_of(rows, task_id):
    reader = rd.RunReader(task_id)
    reader.feed_rows(rows)
    assert reader.fault is None, reader.fault
    return reader.tree()


WAITING = [('a', run_words.ASKING, 1, 1), ('b', run_words.WAITING, 1, 1), ('c', run_words.ENDED, 1, 1)]
CARRIED = [('a', run_words.ENDED, 2, 2), ('b', run_words.ENDED, 2, 2), ('c', run_words.ENDED, 1, 1)]


class ThreeAgents(QuestionCase):
    """The scene, through the engine: `waiting()` leaves the run waiting with a's question; `carried(task)` answers
    it and plays the run to its end."""

    def waiting(self):
        entered, go, answered = threading.Event(), threading.Event(), threading.Event()

        def asks(kwargs):  # once b and c are in their requests
            if not entered.wait(WAIT):
                raise AssertionError('Child b never made its request')
            if not answered.wait(WAIT):
                raise AssertionError('Child c never made its request')
            yield from (piece(calls=[WRITE]), done())

        def answers(kwargs):
            # c, in its request, ends with this answer, which asks for nothing; a's question asked before c made it
            # would rest c at its safe point with no turn, as on a slow machine (`subagents.Agents.gate`).
            answered.set()
            yield from (piece('C found it.'), done())
        self.child('Task A.', asks, answering(piece('A wrote the lantern note.'), done()))
        self.child('Task B.', gated(entered, go, piece(calls=[call('kit_read', key='b')]), done()),
                   answering(piece('B read.'), done()))
        self.child('Task C.', answers)
        task = self.start([piece('Starting.', calls=[spawn('Task A.', name='a'), spawn('Task B.', name='b'),
                                                     spawn('Task C.', name='c')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()], [piece(calls=[wait(seconds=600)]), done()])
        self.assertTrue(entered.wait(WAIT))
        test_engine.until(lambda: self.hubs and self.hubs[-1].suspending)  # a asked
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertWellFormed(task['id'])
        return task

    def carried(self, task):
        self.script += [answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece(calls=[wait('b', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertWellFormed(task['id'])
        return task


class SceneTests(ThreeAgents):
    def test_each_agent_once_with_its_state_and_turns_as_the_log_written_by_hand(self):
        task = self.waiting()
        self.assertEqual(summary(run_words.agents(self.tree(task['id']))), WAITING)
        self.assertEqual(summary(run_words.agents(tree_of(subagent_log.rows('t', 's'), 't'))), WAITING)
        self.assertEqual(run_words.agents_words(run_words.agents(self.tree(task['id']))),
                         run_words.ngettext('{0} sub-agent, {1} working', '{0} sub-agents, {1} working', 3).format(3, 0))
        task = self.carried(task)
        tree = self.tree(task['id'])
        self.assertEqual(summary(run_words.agents(tree)), CARRIED)
        self.assertEqual(summary(run_words.agents(tree_of(subagent_log.rows('t', 's', carried=True), 't'))), CARRIED)
        ids = run_words.agent_names(tree)
        told = [ids[run_words.told(item['fields'])] for item in rd.find_all(tree, rd.MESSAGE)
                if run_words.told(item['fields'])]
        # Whether an ending is told or given by a wait is the scene's timing: those told are of its agents. The log
        # written by hand holds two tellings for certain.
        self.assertTrue(set(told) <= {'a', 'b', 'c'}, told)

    def test_history_show_heads_each_agent_once_under_its_call_and_the_telling_is_a_note(self):
        task = self.carried(self.waiting())
        row = self.db.runs.get_run(task['id'])
        tree = self.tree(task['id'])
        lines = cli_history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines([(row, tree)])
        names = run_words.agent_names(tree)
        for agent in run_words.agents(tree):
            heading = run_words.ngettext('{0} turn', '{0} turns', agent.turns).format(agent.turns)
            said = [line.strip() for line in lines if line.strip().startswith(f'Sub-agent {agent.name}:')]
            self.assertEqual(said, [f'Sub-agent {agent.name}: Ended · {heading}'], lines)
        # a's work in both stretches is under its one heading, under its call: both its replies follow it.
        start = next(index for index, line in enumerate(lines) if line.strip().startswith('Sub-agent a:'))
        lead = len(lines[start]) - len(lines[start].lstrip())
        under = []
        for line in lines[start + 1:]:
            if len(line) - len(line.lstrip()) <= lead:
                break
            under.append(line.strip())
        self.assertIn('A wrote the lantern note.', under)
        self.assertFalse(any('B read.' in line for line in under), under)
        told = [ids for ids in (run_words.told(item['fields']) for item in rd.find_all(tree, rd.MESSAGE)) if ids]
        for agent_id in told:
            self.assertIn(INDENT + f'Note: {names[agent_id]} ended and the agent was told.', lines)
        self.assertFalse(any('has ended. Its answer is kept' in line for line in lines), lines)
        self.assertFalse(any(line.strip() == 'Subagent a' for line in lines), lines)
        # Each sub-agent's task is sent to it, not the user's prompt: the run has one prompt, the user's.
        self.assertEqual([line.strip() for line in lines if line.strip() in ('Prompt:', 'Sent to a:')],
                         ['Prompt:', 'Sent to a:'])
        self.assertIn('Sent to a:', under)

    def test_the_export_puts_each_agent_s_messages_under_its_call_and_the_telling_is_the_run_s(self):
        task = self.carried(self.waiting())
        session = self.db.runs.get_session(task['contextId'])
        snapshot = session_snapshot(self.db.runs, self.db.artifacts.read, lambda host_id: None, session)
        messages = snapshot['messages']
        spawned = [index for index, message in enumerate(messages) if message.get('tool_name') == 'spawn_agent'
                   and '"name":"a"' in message['content'].replace(' ', '')]
        self.assertEqual(len(spawned), 1)
        # a's task, its call, its result and its answer follow the result of the call that started it, each named.
        after = messages[spawned[0] + 1:]
        own = []
        for message in after:
            if message.get('agent') != 'a':
                break
            own.append((message['role'], message['content']))
        self.assertEqual(own[0], ('user', 'Task A.'))
        self.assertIn(('assistant', 'A wrote the lantern note.'), own)
        self.assertEqual({message.get('agent') for message in messages if 'agent' in message}, {'a', 'b', 'c'})
        runs = [message for message in messages if message['role'] == 'run']
        tree = self.tree(task['id'])
        self.assertEqual(len(runs), len([item for item in rd.find_all(tree, rd.MESSAGE)
                                         if run_words.told(item['fields'])]))
        self.assertTrue(all(message['ended'] in ('a', 'b', 'c') and 'has ended' in message['content'] for message in runs))
        self.assertFalse([message for message in messages if message['role'] == 'user' and 'has ended' in
                          message['content']])
        # The parent's answer is the last reply, its own.
        last = [message for message in messages if message['role'] == 'assistant'][-1]
        self.assertEqual((last['content'], last.get('agent')), ('Done.', None))
        text = export.export_markdown(snapshot)
        self.assertIn('## Sub-agent a · Task\n\nTask A.', text)
        self.assertIn('## Sub-agent a · one\n\nA wrote the lantern note.', text)
        if runs:
            self.assertIn('## Run\n\nSub-agent', text)
        self.assertNotIn('## User\n\nSub-agent', text)

    def test_a_search_hit_in_a_sub_agent_s_reply_names_it_and_the_telling_is_not_found(self):
        task = self.carried(self.waiting())
        hits = self.engine.search_sessions({'query': 'lantern'})['hits']
        self.assertEqual([(hit['contextId'], hit['snippet']) for hit in hits],
                         [(task['contextId'], 'a: A wrote the lantern note.')])
        groups = history.sidebar_snapshot(self.db.connections, 'lantern')['groups']
        self.assertEqual([row['snippet'] for row in groups['agent']], ['a: A wrote the lantern note.'])
        self.assertFalse('agent' in groups['agent'][0])
        # The telling's words are the run's, not the user's: no search finds them.
        self.assertEqual(self.engine.search_sessions({'query': 'kept'})['hits'], [])
        # The parent's own reply is found with no name.
        found = self.engine.search_sessions({'query': 'Starting'})['hits']
        self.assertEqual([hit['snippet'] for hit in found], ['Starting.'])


class NoticeTests(ThreeAgents):
    def test_the_notification_of_a_sub_agent_s_question_says_who_asks(self):
        from src import notifications
        task = self.waiting()
        question = notifications.waiting_question(self.engine, task['id'])
        self.assertIsNotNone(question)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(question.words, item['message'])
        self.assertTrue(question.words.startswith('Sub-agent a: '), question.words)
        self.assertEqual(notifications.question_notice(question).body, question.words)


class TranscriptTests(unittest.TestCase):
    def test_the_log_written_by_hand_exports_each_agent_under_its_call_and_both_tellings_as_the_run_s(self):
        from src.chat_run import transcript
        tree = tree_of(subagent_log.rows('t', 's', carried=True), 't')
        messages = transcript(tree, lambda artifact: None,
                              lambda text, thinking, metadata: {'role': 'assistant', 'content': text, 'model': 'one'})
        said = [(message['role'], message.get('agent'), message.get('ended'), message['content']) for message in messages
                if message['role'] != 'tool' and message['content']]
        self.assertEqual(said, [
            ('user', None, None, 'Do it.'), ('assistant', None, None, 'Starting.'),
            ('user', 'a', None, 'Task A.'), ('assistant', 'a', None, 'A wrote.'),
            ('user', 'b', None, 'Task B.'), ('assistant', 'b', None, 'B read.'),
            ('user', 'c', None, 'Task C.'), ('assistant', 'c', None, 'C found it.'),
            ('run', None, 'c', subagent_log.TOLD_C), ('run', None, 'a', subagent_log.TOLD_A),
            ('assistant', None, None, 'Done.')])
        # A sub-agent's reply has its own model.
        self.assertEqual({message['model'] for message in messages if message.get('agent') and 'model' in message},
                         {subagent_log.CHILD_TARGET['model']})


class DerivedTests(unittest.TestCase):
    def test_the_telling_is_a_row_of_the_context_never_searched_and_a_sub_agent_s_reply_is_named(self):
        events = [(row['type'], row['event'], row['content']) for row in subagent_log.rows('t', 's', carried=True)]
        derived = derive_run('t', subagent_log.REQUEST, events, 0, [])
        by = {message.uid: message for message in derived.messages}
        for uid in ('t-told-c', 't-told-a'):
            self.assertEqual((by[uid].role, by[uid].told, by[uid].searched), ('user', True, False))
        self.assertEqual((by['t-ra2'].name, by['t-ra2'].searched), ('a', True))
        self.assertEqual((by['t-p4'].name, by['t-p4'].searched), (None, True))
        self.assertTrue(by['t-u'].searched)


class WordsTests(unittest.TestCase):
    def test_states_and_the_head_s_words(self):
        tree = tree_of(subagent_log.rows('t', 's'), 't')
        found = run_words.agents(tree)
        self.assertEqual([run_words.agent_state_words(agent.state) for agent in found],
                         ['Waiting for an answer', 'Waiting', 'Ended'])
        self.assertEqual(run_words.agents_words(found), '3 sub-agents, 0 working')
        self.assertEqual(run_words.agents_words([]), '')
        self.assertEqual(run_words.agent_state({'state': rd.FAILED, 'code': 'cancelled'}), run_words.STOPPED)
        self.assertEqual(run_words.agent_state({'state': rd.FAILED, 'code': 'closed'}), run_words.CLOSED)
        self.assertEqual(run_words.agent_state_words(run_words.CLOSED), 'Stopped')
        self.assertEqual(run_words.agent_state({'state': rd.FAILED, 'code': 'request_failed'}), run_words.FAILED)
        self.assertEqual(run_words.agent_state({'state': rd.ACTIVE}), run_words.WORKING)
        recipe = run_words.agents(tree_of(subagent_log.rows('t', 's', recipe='Summarise'), 't'))
        self.assertEqual([agent.recipe for agent in recipe], ['', 'Summarise', ''])

    def test_the_names_are_the_loop_s(self):
        from src.agent import presets, subagents
        self.assertEqual((run_words.AGENT_KEY, run_words.TOLD), (subagents.KEY, subagents.TOLD))
        self.assertEqual(presets.AGENT_TOOLS, subagents.NAMES)

    def test_why_a_recipe_cannot_run_as_a_sub_agent_by_the_recipe_and_the_run_s_record(self):
        from src.agent import presets, recipe
        prompt = {'format': 1, 'name': 'Sum', 'prompt': 'Sum it up.'}
        asked = []

        def findings(found=()):
            def check():
                asked.append(1)
                return list(found)
            return check
        unfit = recipe.unfit_as_subagent
        self.assertEqual(unfit({'format': 1, 'name': 'S', 'steps': []}, findings(), False, []),
                         (recipe.UNFIT_STEPS, None))
        self.assertEqual(asked, [])  # a list of steps is not checked
        self.assertEqual(unfit(prompt, findings([{'field': 'x', 'message': 'no'}]), False, []),
                         (recipe.UNFIT_CHECKS, None))
        # One that works in a folder, by its old preset or by a tool for files and commands it names, under a run
        # with none; under a run with one, it is fit.
        folder = {**prompt, 'preset': presets.AGENT}
        self.assertEqual(unfit(folder, findings(), False, ['shell']), (recipe.UNFIT_FOLDER, None))
        self.assertIsNone(unfit(folder, findings(), True, []))
        self.assertEqual(unfit({**prompt, 'tools': ['read']}, findings(), False, ['read']), (recipe.UNFIT_FOLDER, None))
        self.assertIsNone(unfit({**prompt, 'tools': ['read']}, findings(), True, ['read']))
        self.assertEqual(unfit({**prompt, 'tools': ['read', 'generate_text']}, findings(), True, ['read']),
                         (recipe.UNFIT_TOOL, 'generate_text'))
        checked = {**folder, 'check': {'command': 'make test'}}
        self.assertEqual(unfit(checked, findings(), True, []), (recipe.UNFIT_TOOL, 'shell'))
        self.assertIsNone(unfit(checked, findings(), True, ['shell']))
        self.assertIsNone(unfit(prompt, findings(), False, []))
        self.assertEqual(recipe.unfit_words(recipe.UNFIT_FOLDER),
                         'It works in a folder, and runs only where a working folder is chosen.')
        self.assertEqual(recipe.unfit_words(recipe.UNFIT_TOOL, 'shell'), 'It needs the tool shell, which is not on.')

    def test_the_state_and_the_failure_are_the_agent_s_last_item_s(self):
        # x asked, and in a later stretch failed; y failed, and was then sent more and works again.
        tree = plain_run('working', [
            sub('x', 1, 'suspended', outcome={'interruptIds': ['i-1']}),
            sub('y', 1, 'failed', error='First failure.'),
            sub('x', 2, 'failed', error='Second failure.'),
            sub('y', 2, 'active')])
        found = {agent.name: agent for agent in run_words.agents(tree)}
        self.assertEqual((found['x'].state, found['x'].error), (run_words.FAILED, 'Second failure.'))
        self.assertEqual((found['y'].state, found['y'].error), (run_words.WORKING, ''))
        lines = shown(tree)
        self.assertIn('Sub-agent x: Failed · 0 turns', lines)
        self.assertIn('Sub-agent y: Working · 0 turns', lines)
        self.assertEqual([line for line in lines if line.startswith('Why:')], ['Why: Second failure.'])

    def test_under_a_run_that_ended_an_agent_left_working_or_waiting_is_stopped(self):
        items = [sub('x', 1, 'suspended', outcome={'interruptIds': ['i-1']}), sub('y', 1, 'suspended'),
                 sub('z', 1, 'active'), sub('w', 1, 'finished')]
        live = {agent.name: agent.state for agent in run_words.agents(plain_run('waiting', items))}
        self.assertEqual(live, {'x': run_words.ASKING, 'y': run_words.WAITING, 'z': run_words.WORKING,
                                'w': run_words.ENDED})
        # Waiting for an answer, then cancelled: the task says so, no stretch does.
        for fields in ({'state': 'waiting', 'taskState': rec.CANCELED}, {'state': 'cancelled'},
                       {'state': 'failed'}, {'state': 'finished'}):
            tree = plain_run(fields.pop('state'), items, **fields)
            found = run_words.agents(tree)
            self.assertEqual({agent.name: agent.state for agent in found},
                             {'x': run_words.STOPPED, 'y': run_words.STOPPED, 'z': run_words.STOPPED,
                              'w': run_words.ENDED}, fields)
            self.assertEqual(run_words.agents_words(found), run_words.ngettext(
                '{0} sub-agent, {1} working', '{0} sub-agents, {1} working', 4).format(4, 0))
            self.assertIn('Sub-agent z: Stopped · 0 turns', shown(tree))
        # The log written by hand, waiting with a's question, then cancelled.
        reader = rd.RunReader('t')
        reader.feed_rows(subagent_log.rows('t', 's'))
        self.assertIn(run_words.ASKING, [agent.state for agent in run_words.agents(reader.root)])
        reader.know_task(rec.CANCELED)
        self.assertEqual({agent.state for agent in run_words.agents(reader.root)},
                         {run_words.STOPPED, run_words.ENDED})

    def test_a_name_the_model_chose_is_one_plain_line_in_the_export_s_heading(self):
        snapshot = {'title': 'Run', 'kind': 'agent', 'tools': [], 'messages': [
            {'role': 'assistant', 'model': 'two', 'agent': '# a *bold*\n## [x](y) \u202e`z`', 'content': 'Hi.'}]}
        lines = export.export_markdown(snapshot).split('\n')
        self.assertIn('## Sub-agent a bold xy \ufffdz · two', lines)

    def test_only_a_sub_agent_the_model_started_is_one(self):
        events = [ev for ev in subagent_log.events('t', 's')]
        reader = rd.RunReader('t')
        from src.engine import events as engine_events
        for number, (event, content) in enumerate(events, 1):
            if event['type'] == engine_events.RUN_FINISHED:
                # An outside server's start, a sub-agent with no record of the model's, before the stretch ends.
                reader.feed_rows([{'sequence': number, 'type': engine_events.SUBAGENT_STARTED,
                                   'event': engine_events.subagent_started('srv', 'notes'), 'content': None},
                                  {'sequence': number + 1, 'type': engine_events.SUBAGENT_FINISHED,
                                   'event': engine_events.subagent_finished('srv'), 'content': None}])
                number += 2
            reader.feed_rows([{'sequence': number + 2 if event['type'] == engine_events.RUN_FINISHED else number,
                               'type': event['type'], 'event': event, 'content': content}])
        self.assertIsNone(reader.fault)
        self.assertEqual([agent.name for agent in run_words.agents(reader.root)], ['a', 'b', 'c'])
        self.assertEqual(json.dumps(run_words.agent_names(reader.tree())), json.dumps({'t-a': 'a', 't-b': 'b',
                                                                                        't-c': 'c'}))


def sub(name, stretch, state, **fields):
    """A plain tree's item of the sub-agent `name`, announced in stretch `stretch`, in `state`."""
    from src.engine import events as engine_events
    record = {'name': name, 'number': 1, 'target': subagent_log.CHILD_TARGET, 'tools': []}
    return {'kind': 'subagent', 'id': f'sub-{name}-{stretch}', 'children': [],
            'fields': {'subagentRunId': f't-{name}', 'name': name, 'state': state,
                       'metadata': engine_events.tureen_metadata(agent=record), **fields}}


def plain_run(state, items, **fields):
    """A plain tree of a run in `state` whose spawn call holds `items`."""
    spawn_call = {'kind': 'tool_call', 'id': 'call', 'children': list(items),
                  'fields': {'name': 'spawn_agent', 'toolCallId': 'call', 'state': 'ended'}}
    return {'kind': 'run', 'id': 't', 'children': [spawn_call], 'fields': {'state': state, **fields}}


def shown(tree):
    """`tureen history show`'s lines of the plain tree `tree`, stripped."""
    lines = cli_history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
        [({'id': 't', 'created_at': None, 'status': 'completed'}, tree)])
    return [line.strip() for line in lines]


def printed(carried=True, json_lines=False, trace=False, more=()):
    """What `tureen run`'s printer writes of the run written by hand, `more` (event, content) after its first
    stretch's start: (the printer, standard output, standard error)."""
    out, err = io.StringIO(), io.StringIO()
    titles = {'kit_write': 'Note', 'kit_read': 'Look', 'spawn_agent': 'Start a Sub-agent',
              'wait_agent': 'Wait for Sub-agents'}
    printer = runner.Printer(Output(out, err), options.Options(json=json_lines, trace=trace), False, titles=titles)
    events = list(subagent_log.events('t', 's', carried))
    # After the three were announced: what the test adds.
    at = max(index for index, (event, _content) in enumerate(events)
             if event['type'] == ev_types.SUBAGENT_STARTED and event['subagentRunId'] == 't-c') + 1
    events[at:at] = list(more)
    for number, (event, content) in enumerate(events, 1):
        printer.take(number, event)
        if content and event['type'] == ev_types.TEXT_MESSAGE_START:
            printer.take(None, ev_types.text_message_content(event['messageId'], content,
                                                             subagent_run_id=event.get('subagentRunId')))
        elif content and event['type'] == ev_types.TOOL_CALL_START:
            printer.take(None, ev_types.tool_call_args(event['toolCallId'], content,
                                                       subagent_run_id=event.get('subagentRunId')))
    return printer, out.getvalue(), err.getvalue()


class RunPrintedTests(unittest.TestCase):
    def test_each_line_of_a_sub_agent_s_work_is_marked_with_its_name(self):
        printer, _out, err = printed()
        lines = err.splitlines()
        for line in ('tureen: Turn 1: Start a Sub-agent: done', 'tureen: c: Turn 1', 'tureen: c: Ended',
                     'tureen: b: Turn 1: Look: done', 'tureen: a: Waiting for an answer', 'tureen: a: Turn 1',
                     'tureen: a: Turn 1: Note: done', 'tureen: b: Turn 2', 'tureen: b: Ended', 'tureen: a: Turn 2',
                     'tureen: a: Ended', 'tureen: Turn 4'):
            self.assertIn(line, lines, err)
        # b at rest while the run waits says nothing; a's turn taken up again in the next stretch is said again.
        self.assertNotIn('tureen: b: Waiting', lines)
        self.assertEqual(lines.count('tureen: a: Turn 1'), 2, err)
        # Every line of a child's is marked: none of its calls is said as the run's.
        self.assertNotIn('tureen: Turn 1: Note: done', lines)
        self.assertNotIn('tureen: Turn 1: Look: done', lines)
        # The answer is the first agent's alone.
        self.assertEqual(''.join(printer.text), 'Starting.\nDone.')

    def test_with_trace_a_child_s_lines_are_marked_its_reasoning_apart_and_its_refusal_not_the_run_s(self):
        refused = ev_types.tureen_metadata(ending=ev_types.ENDED_REFUSED)
        more = [(ev_types.reasoning_message_start('r-run'), None),
                (ev_types.reasoning_message_content('r-run', 'The run thinks '), None),
                (ev_types.reasoning_message_start('r-b', subagent_run_id='t-b'), None),
                (ev_types.reasoning_message_content('r-b', 'b weighs it.', subagent_run_id='t-b'), None),
                (ev_types.reasoning_message_content('r-run', 'on.'), None),
                (ev_types.reasoning_message_end('r-b', subagent_run_id='t-b'), None),
                (ev_types.reasoning_message_end('r-run'), None),
                (ev_types.tool_call_start('t-refused', 'kit_write', 't-rb0', subagent_run_id='t-b'), '{"x": 1}'),
                (ev_types.tool_call_end('t-refused', subagent_run_id='t-b'), None),
                (ev_types.tool_call_result('t-refused-r', 't-refused', 'Refused.', subagent_run_id='t-b',
                                           metadata=refused), None)]
        printer, _out, err = printed(trace=True, more=more)
        lines = err.splitlines()
        self.assertIn('tureen: b: Calls kit_write with {"x": 1}', lines)
        self.assertIn('tureen: b: kit_write answered: Refused.', lines)
        self.assertIn('tureen: a: Calls kit_write with {"key": "k"}', lines)
        self.assertIn('tureen: a: kit_write answered: kit_write ran', lines)
        self.assertTrue(any(line.startswith('tureen: Calls spawn_agent with') for line in lines), err)
        # The run's reasoning whole on its lines; b's apart, after its name.
        self.assertIn(INDENT + 'The run thinks on.', lines)
        self.assertEqual(lines[lines.index('tureen: b: Thinking') + 1], INDENT + 'b weighs it.')
        # A child's refused call is its own result, not the run's refusal.
        self.assertIsNone(printer.refusal)
        _printer, _out, err = printed(trace=False, more=more)
        self.assertNotIn('b weighs it.', err)

    def test_with_json_the_events_are_written_as_they_are(self):
        printer, out, err = printed(json_lines=True)
        self.assertIsNone(printer.steps)
        events = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([event['type'] for event in events if event['type'] in ev_types.SUBAGENT_EVENTS],
                         [ev_types.SUBAGENT_STARTED] * 3 + [ev_types.SUBAGENT_FINISHED] * 3
                         + [ev_types.SUBAGENT_STARTED] * 2 + [ev_types.SUBAGENT_FINISHED] * 2)
        self.assertNotIn('tureen: a:', err)


if __name__ == '__main__':
    unittest.main()
