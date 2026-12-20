"""A plan the agent keeps (step 10, WP-265), without widgets: `update_plan`'s bounds, its activity (one for each call
that fits, one id for each agent, the content cleaned), the model's result, never asked in any profile at any setting
and never counted toward Maximum tool calls, run while that limit is asked about; on by default for both presets
where the run's kind offers the loop's own tools, off where a session's stored tools leave it out, never a recipe's;
a sub-agent's own plan; a summary that keeps the plan word for word and never changes once sent; and how `tureen
run`, `tureen history show` and the export say it."""
import io
import json
import unittest
from unittest.mock import patch

import test_agent_summary
from src import tool_run
from src.agent import plan as plans
from src.agent import loop, presets, subagents
from src.agent import summary as summaries
from src.cli import history, runner
from src.cli.output import Output
from src.engine import events as ev
from src.engine.artifacts import read_whole
from src.engine import reader as rd
from src.engine import records as rec
from src.settings_policy import ASKING
from src.tools import READ, ToolContext, ToolError
from src.tools.executor import Executor
from src.tools.policy import BY_OWN, DENY, Allow, Refuse, check
from test_agent_loop import AgentCase
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_tool_policy import PROFILES, call as policy_call, rule, settings

# The presets as the product has them, before a test's harness puts the kit's source in Conductor's.
REAL = dict(presets.PRESETS)
_NEVER, _ONCE, ALWAYS = ASKING


def steps(*pairs):
    return [{'step': text, 'status': status} for text, status in pairs]


def planning(*pairs, explanation=None):
    """A call of `update_plan` with the steps `pairs`, each (text, status)."""
    arguments = {'plan': steps(*pairs)}
    if explanation is not None:
        arguments['explanation'] = explanation
    return call(plans.NAME, **arguments)


FIRST = (('Read the notes', 'in_progress'), ('Write the answer', 'pending'))
SECOND = (('Read the notes', 'completed'), ('Write the answer', 'in_progress'))
THIRD = (('Read the notes', 'completed'), ('Write the answer', 'completed'))


class BoundsTests(unittest.TestCase):
    def test_a_plan_that_does_not_fit_is_the_call_s_error_in_words_that_say_which_bound(self):
        one = steps(('Look', 'pending'))
        for arguments, words in (
                ({'plan': []}, 'The plan has no step: give at least one.'),
                ({'plan': steps(*((f'Step {n}', 'pending') for n in range(51)))},
                 'The plan has 51 steps; it may have at most 50.'),
                ({'plan': steps(('x' * 501, 'pending'))},
                 'Step 1 is 501 characters long; a step may have at most 500.'),
                ({'plan': [*one, {'step': 'Go', 'status': 'started'}]},
                 "Step 2 has the status 'started'; a step is pending, in_progress, completed."),
                ({'plan': steps(('   ', 'pending'))}, 'Step 1 has no text.'),
                ({'plan': one, 'explanation': 'y' * 1001},
                 'The explanation is 1001 characters long; it may have at most 1000.')):
            with self.subTest(words=words), self.assertRaises(ToolError) as raised:
                plans.checked(arguments)
            self.assertEqual(str(raised.exception), words)
        # At the bounds it fits: 50 steps, 500 characters once stripped, an explanation of 1000.
        made = plans.checked({'plan': steps(*((f'Step {n}', 'pending') for n in range(50)))})
        self.assertEqual(len(made['steps']), 50)
        self.assertEqual(plans.checked({'plan': steps(('  ' + 'x' * 500 + '  ', 'completed'))})['steps'],
                         steps(('x' * 500, 'completed')))
        self.assertEqual(plans.checked({'plan': one, 'explanation': 'y' * 1000})['explanation'], 'y' * 1000)

    def test_text_is_cleaned_as_outside_text_and_the_id_is_the_agent_s(self):
        made = plans.checked({'plan': steps(('Read\x1b[2J the ‮notes', 'pending')), 'explanation': 'Why\x07'})
        self.assertNotIn('\x1b', made['steps'][0]['step'])
        self.assertNotIn('‮', made['steps'][0]['step'])
        self.assertNotIn('\x07', made['explanation'])
        self.assertEqual((plans.activity_id(None), plans.activity_id('t-a')), ('plan', 'plan-t-a'))

    def test_the_placeholder_ends_in_words(self):
        placeholder = plans.plan_tools()[0]
        with self.assertRaises(ToolError) as raised:
            placeholder.risk({'plan': steps(('Look', 'pending'))}, ToolContext())
        self.assertEqual(str(raised.exception), plans.placeholder())


class PolicyTests(unittest.TestCase):
    def test_never_asked_in_any_profile_at_any_setting_nor_held_by_the_limits_but_a_deny_refuses_it(self):
        tool = plans.UpdatePlan(object())
        asking = settings()  # every class at `always`, the setting that asks the most
        for profile in PROFILES:
            for can_ask in (True, False):
                with self.subTest(profile=profile, can_ask=can_ask):
                    verdict = check(policy_call(READ, tool=tool, profile=profile, kind='agent', can_ask=can_ask,
                                                values=asking, tool_calls=1000))
                    self.assertEqual(verdict, Allow(BY_OWN))
        refused = check(policy_call(READ, tool=tool, kind='agent', values=asking, rules=[rule('r1', 'deny')]))
        self.assertIsInstance(refused, Refuse)
        self.assertEqual(refused.code, DENY)


class WordsTests(unittest.TestCase):
    """How `tureen run` and `tureen history show` say a plan."""

    @staticmethod
    def snapshot(pairs, owner=None, explanation=None):
        content = {'steps': steps(*pairs), 'callId': 'c'}
        if explanation is not None:
            content['explanation'] = explanation
        return ev.activity_snapshot(plans.activity_id(owner), plans.TYPE, content, subagent_run_id=owner)

    def test_tureen_run_says_the_whole_plan_first_then_only_what_changed(self):
        err = io.StringIO()
        steps_ = runner.Steps(Output(io.StringIO(), err), {}, False)

        def said(event):
            before = len(err.getvalue())
            steps_.take(event['type'], event, {})
            lines = err.getvalue()[before:].splitlines()
            self.assertTrue(all(line.startswith('tureen: ') for line in lines), lines)
            return [line[len('tureen: '):] for line in lines]

        self.assertEqual(said(self.snapshot(FIRST)), ['Plan:', '[>] Read the notes', '[ ] Write the answer'])
        self.assertEqual(said(self.snapshot(SECOND)), ['[x] Read the notes', '[>] Write the answer'])
        self.assertEqual(said(self.snapshot(SECOND)), [])  # nothing changed
        # A step's text changed (or one added): the whole again.
        changed = (('Read the notes', 'completed'), ('Write the answer', 'in_progress'), ('Check it', 'pending'))
        self.assertEqual(said(self.snapshot(changed)),
                         ['Plan:', '[x] Read the notes', '[>] Write the answer', '[ ] Check it'])
        # A sub-agent's, after its name, its own first time whole.
        started = ev.subagent_started('t-a', 'a', parent_tool_call_id='c1',
                                      metadata=ev.tureen_metadata(agent={'name': 'a', 'number': 1}))
        said(started)
        self.assertEqual(said(self.snapshot(FIRST, 't-a')), ['a: Plan:', 'a: [>] Read the notes',
                                                             'a: [ ] Write the answer'])
        self.assertEqual(said(self.snapshot(THIRD, 't-a')), ['a: [x] Read the notes', 'a: [x] Write the answer'])
        # A text that would move the terminal is shown, not obeyed.
        self.assertEqual(said(self.snapshot((('Go\x1b[2J', 'pending'),))), ['Plan:', '[ ] Go�[2J'])

    def test_history_show_gives_the_plan_as_it_last_stood_under_its_heading(self):
        content = {'steps': steps(*SECOND), 'explanation': 'Read first.', 'callId': 'c'}
        self.assertEqual(history.Shown.plan(content, '  '), ['  Plan:', '    [x] Read the notes',
                                                              '    [>] Write the answer'])
        self.assertEqual(history.Shown.plan(None, '  '), [])


class PlanCase(AgentCase):
    """The agent's run with the default holding the plan, as the product's does (and the tools of sub-agents
    beside it, which these tests leave out)."""

    def setUp(self):
        super().setUp()
        agent = presets.PRESETS[presets.AGENT]
        kept = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            agent.name, agent.sources, agent.prompt, (presets.PLAN,))})
        kept.start()
        self.addCleanup(kept.stop)

    def snapshots(self, task_id):
        return [event for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT)
                if event['activityType'] == plans.TYPE]

    def plan_results(self, task_id):
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']] == plans.NAME]

    def offered(self, request):
        return [tool['function']['name'] for tool in request.get('tools') or ()]


class LoopTests(PlanCase):
    def test_a_plan_written_changed_and_finished_is_one_activity_that_stands_in_place(self):
        task = self.run_agent([piece('Planning.', calls=[planning(*FIRST, explanation='Two steps.')]), done()],
                              [piece(calls=[planning(*SECOND), call('kit_read', key='a')]), done()],
                              [piece(calls=[planning(*THIRD)]), done()], [piece('All done.'), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # On by default: Conductor's default has it, after the preset's own.
        self.assertIn(plans.NAME, self.offered(self.calls[0]))
        # The model reads the words alone, never the plan again.
        self.assertEqual(self.plan_results(task_id), [plans.UPDATED] * 3)
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'tool', 'content': plans.UPDATED,
                                                         'tool_name': plans.NAME})
        written = self.snapshots(task_id)
        self.assertEqual([event['messageId'] for event in written], ['plan'] * 3)
        self.assertNotIn('subagentRunId', written[0])
        calls = [event['toolCallId'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)
                 if event['toolCallName'] == plans.NAME]
        self.assertEqual([event['content'] for event in written],
                         [{'steps': steps(*FIRST), 'explanation': 'Two steps.', 'callId': calls[0]},
                          {'steps': steps(*SECOND), 'callId': calls[1]}, {'steps': steps(*THIRD), 'callId': calls[2]}])
        # The reader keeps one item, as it last stood.
        tree = self.tree(task_id)
        found = [item for item in rd.find_all(tree, rd.ACTIVITY) if item['fields']['activityType'] == plans.TYPE]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['fields']['content']['steps'], steps(*THIRD))
        # Not counted toward Maximum tool calls: only kit_read is.
        self.assertEqual(Executor._fold(self.db.runs.read_events(task_id)).made, 1)
        # The export: the plan as it last stood, once, after the run's messages.
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'json'})
        messages = json.loads(read_whole(self.engine, made['artifactId'])[0])['conversation']['messages']
        self.assertEqual(messages[-1], {'role': 'plan', 'content': '[x] Read the notes\n[x] Write the answer',
                                        'plan': {'plan': steps(*THIRD)}})
        self.assertEqual([message['role'] for message in messages].count('plan'), 1)
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'markdown'})
        text = read_whole(self.engine, made['artifactId'])[0].decode('utf-8')
        self.assertIn('## Plan\n\n- [x] Read the notes\n- [x] Write the answer\n', text)
        self.assertLess(text.index('All done.'), text.index('## Plan'))
        self.assertWellFormed(task_id)

    def test_a_plan_too_long_is_the_call_s_error_and_nothing_is_written(self):
        many = [(f'Step {n}', 'pending') for n in range(51)]
        task = self.run_agent([piece(calls=[planning(*FIRST)]), done()],
                              [piece(calls=[planning(*many), planning(('x' * 501, 'pending')),
                                            call(plans.NAME, plan=[{'step': 'Go', 'status': 'begun'}]),
                                            call(plans.NAME, plan=[])]), done()],
                              [piece('Stopped planning.'), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        results = self.plan_results(task_id)
        self.assertEqual(results[0], plans.UPDATED)
        # A status not of the three is the schema's (the call's input is checked against it first).
        for result, words in zip(results[1:], ('51 steps; it may have at most 50', 'at most 500',
                                               "'begun' is not one of", 'no step')):
            self.assertIn(words, result)
        self.assertEqual(len(self.snapshots(task_id)), 1)  # the plan as it stood before
        self.assertEqual(self.snapshots(task_id)[0]['content']['steps'], steps(*FIRST))
        self.assertWellFormed(task_id)

    def test_never_asked_where_every_class_asks(self):
        for risk in ('read', 'write', 'execute', 'network', 'paid'):
            self.db.settings.set(f'approval.{risk}', ALWAYS)
        task = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Planned.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('interrupts', self.closing(task['id'])['outcome'])
        self.assertEqual(len(self.snapshots(task['id'])), 1)
        self.assertWellFormed(task['id'])

    def test_not_counted_toward_maximum_tool_calls_and_run_while_the_limit_is_asked_about(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        task = self.run_agent([piece(calls=[planning(*FIRST), call('kit_read', key='a')]), done()],
                              [piece(calls=[planning(*SECOND)]), done()],
                              [piece(calls=[call('kit_read', key='b'), planning(*THIRD)]), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task_id)['outcome']['interrupts']
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, 'limits.max_tool_calls'))
        # The second read waits on the answer; the plan after it ran.
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual([event['content']['steps'] for event in self.snapshots(task_id)],
                         [steps(*FIRST), steps(*SECOND), steps(*THIRD)])
        self.assertEqual(self.plan_results(task_id), [plans.UPDATED] * 3)
        self.assertEqual(Executor._fold(self.db.runs.read_events(task_id)).made, 1)
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, *rec.TERMINAL)
        self.assertWellFormed(task_id)

    def test_a_tool_run_of_it_ends_in_the_placeholder_s_words(self):
        task = self.engine.send(tool_run.send_params(plans.NAME, {'plan': steps(('Look', 'pending'))}))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertIn(plans.placeholder(), json.dumps(self.stored(task['id'])))
        self.assertEqual(self.snapshots(task['id']), [])

    def test_tools_named_without_it_leave_it_out(self):
        task = self.run_agent([piece('Fine.'), done()], tools=['kit_read'])
        self.assertEqual(self.offered(self.calls[0]), ['kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)


class DefaultTests(PlanCase):
    def test_on_by_default_for_both_presets_where_the_loop_s_own_tools_are_offered_never_a_recipe_s(self):
        registry = self.context.tools
        with patch.dict(presets.PRESETS, REAL):
            for name in (presets.CONDUCTOR, presets.AGENT):
                with self.subTest(preset=name):
                    found = presets.PRESETS[name]
                    self.assertIn(plans.NAME, found.own)
                    self.assertIn(plans.NAME, presets.default_tools(found, registry, agents=True))
                    # A recipe's run (no loop's own tools) never has it.
                    self.assertNotIn(plans.NAME, presets.default_tools(found, registry))
                    listed = [tool['name'] for tool in self.engine.list_tools({'preset': name})['tools']]
                    self.assertIn(plans.NAME, listed)
            # The plan first among the loop's own, the five of sub-agents after it in the New Agent's.
            self.assertEqual(presets.PRESETS[presets.AGENT].own, (plans.NAME, *presets.AGENT_TOOLS))
            self.assertEqual(presets.PRESETS[presets.CONDUCTOR].own, (plans.NAME,))
        # Never listed to an outside MCP client, as the five are not.
        self.assertIn(plans.NAME, registry.names(presets.AGENTS))

    def test_a_session_that_stored_its_tools_without_it_keeps_them(self):
        first = self.run_agent([piece('One.'), done()])
        session = first['contextId']
        self.assertIn(plans.NAME, self.offered(self.calls[-1]))
        self.engine.update_session({'contextId': session, 'settingsChange': {
            'request': {'kind': 'agent', 'tools': ['kit_read']}}})
        again = self.run_agent([piece('Two.'), done()], context_id=session)
        self.assertEqual(again['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(self.calls[-1]), ['kit_read'])


class ChildTests(SubagentCase):
    def test_a_child_has_it_when_the_run_has_it_and_its_plan_is_its_own(self):
        a = 'Task A.'
        self.child(a, answering(piece(calls=[planning(('Look in the box', 'in_progress'))]), done()),
                   answering(piece(calls=[planning(('Look in the box', 'completed'))]), done()),
                   answering(piece('A.'), done()))
        task = self.go([piece(calls=[planning(*FIRST), spawn(a, name='a', tools=['kit_read'])]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=['kit_read', 'kit_write', plans.NAME, *subagents.NAMES])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Named tools narrowed to kit_read: the plan with them, the run having it.
        self.assertEqual(self.offered(self.asked[a][0]), sorted(['kit_read', plans.NAME]))
        child = self.child_id(task_id, 'a')
        written = [event for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT)
                   if event['activityType'] == plans.TYPE]
        mine = [event for event in written if not event.get('subagentRunId')]
        theirs = [event for event in written if event.get('subagentRunId') == child]
        self.assertEqual([event['messageId'] for event in mine], ['plan'])
        self.assertEqual([event['messageId'] for event in theirs], [f'plan-{child}'] * 2)
        tree = self.tree(task_id)
        from src import run_words
        self.assertEqual(run_words.plan_of(tree['children'])['steps'], steps(*FIRST))
        agent, = run_words.agents(tree)
        self.assertEqual(run_words.plan_of(agent.items, agent.id)['steps'], steps(('Look in the box', 'completed')))
        # `tureen history show`: each plan as it last stood, once, under its agent's heading.
        row = self.db.runs.get_run(task_id)
        lines = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines([(row, self.tree(task_id))])
        head = next(index for index, line in enumerate(lines) if line.strip() == 'Plan:')
        self.assertEqual([line.strip() for line in lines[head:head + 3]],
                         ['Plan:', '[>] Read the notes', '[ ] Write the answer'])
        self.assertTrue(lines[head - 1].strip().startswith('Model'), lines[head - 1])
        heading = next(index for index, line in enumerate(lines) if line.strip().startswith('Sub-agent a:'))
        self.assertEqual([line.strip() for line in lines[heading + 1:heading + 3]], ['Plan:', '[x] Look in the box'])
        self.assertEqual(sum(line.strip() == 'Plan:' for line in lines), 2)
        # The export: the child's after its last message, marked with its name; the run's after the run's.
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'json'})
        messages = json.loads(read_whole(self.engine, made['artifactId'])[0])['conversation']['messages']
        planned = [message for message in messages if message['role'] == 'plan']
        self.assertEqual(planned, [{'role': 'plan', 'agent': 'a', 'content': '[x] Look in the box',
                                    'plan': {'plan': steps(('Look in the box', 'completed'))}},
                                   {'role': 'plan', 'content': '[>] Read the notes\n[ ] Write the answer',
                                    'plan': {'plan': steps(*FIRST)}}])
        child_last = max(index for index, message in enumerate(messages)
                         if message.get('agent') == 'a' and message['role'] != 'plan')
        self.assertEqual(messages[child_last + 1], planned[0])
        self.assertEqual(messages[-1], planned[1])
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'markdown'})
        text = read_whole(self.engine, made['artifactId'])[0].decode('utf-8')
        self.assertIn('## Sub-agent a · Plan\n\n- [x] Look in the box\n', text)
        self.assertWellFormed(task_id)

    def test_a_run_without_it_gives_a_child_none(self):
        a = 'Task A.'
        self.child(a, answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn(a, name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn(plans.NAME, self.offered(self.asked[a][0]))


class KeptTests(test_agent_summary.SummaryCase):
    """A summary keeps the newest plan of its range, word for word, the same in every later request."""
    TOOLS = [*test_agent_summary.TOOLS, plans.NAME]

    def sizes(self, *replies, **fields):
        self.unknown()
        first = len(self.calls)
        task = self.agent('small', *replies, tools=self.TOOLS, **fields)
        return [ours[loop.CONTEXT]['tokens'] for ours in self.ends(task['id'])], self.calls[first:]

    def go(self, *replies, **fields):
        return self.agent('small', *replies, tools=self.TOOLS, **fields)

    def planned(self, number, *pairs):
        """A reading turn that writes the plan `pairs` too."""
        return [piece(test_agent_summary.long(number), calls=[planning(*pairs), call('kit_read', key=f'k{number}')]),
                done()]

    def test_the_plan_follows_the_note_word_for_word_and_never_changes_once_sent(self):
        script = (self.planned(1, *FIRST), test_agent_summary.reading(2), test_agent_summary.reading(3))
        sizes, _sent = self.sizes(*script, [piece('Done.'), done()])
        self.kept(self.between(sizes, 3))
        self.first = len(self.calls)
        task = self.go(*script, test_agent_summary.summary(), [piece('Next.', calls=[planning(*SECOND)]), done()],
                       [piece('Done.'), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        value, = self.summaries(task_id)
        kept = {'plan': steps(*FIRST)}
        self.assertEqual(value['plan'], kept)
        note = summaries.note(test_agent_summary.SAID, plan=kept)
        self.assertTrue(note['content'].endswith(
            '\n\n' + summaries.PLAN + '\n' + json.dumps(kept, ensure_ascii=False, separators=(',', ':'))))
        made = self.calls[self.first:]
        after = [asked for asked in made[4:] if asked['tools']]
        self.assertEqual(len(after), 2)
        # The same bytes in both requests after the summary, the later plan written between them.
        self.assertEqual([asked['messages'][1] for asked in after], [note, note])
        self.assertIn('"Read the notes","status":"in_progress"', after[1]['messages'][1]['content'])
        self.assertEqual(len(self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT)), 2)
        self.assertWellFormed(task_id)

    def test_a_summary_with_no_plan_before_it_adds_nothing(self):
        script = (test_agent_summary.reading(1), test_agent_summary.reading(2), test_agent_summary.reading(3))
        sizes, _sent = self.sizes(*script, [piece('Done.'), done()])
        self.kept(self.between(sizes, 3))
        self.first = len(self.calls)
        task = self.go(*script, test_agent_summary.summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        value, = self.summaries(task['id'])
        self.assertNotIn('plan', value)
        made = self.calls[self.first:]
        self.assertEqual(made[4]['messages'][1], summaries.note(test_agent_summary.SAID))
        self.assertNotIn(summaries.PLAN, made[4]['messages'][1]['content'])


if __name__ == '__main__':
    unittest.main()
