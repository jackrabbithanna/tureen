"""A plan the agent keeps (step 10, WP-265), without widgets: `update_plan`'s bounds, its activity (one for each call
that fits, one id for each agent, the content cleaned), the model's result, never asked in any profile at any setting
and never counted toward Maximum tool calls, run while that limit is asked about; on by default for both presets
where the run's kind offers the loop's own tools, off where a session's stored tools leave it out, never a recipe's;
a sub-agent's own plan; a summary that keeps the plan word for word and never changes once sent; and how `tureen
run`, `tureen history show` and the export say it."""
import io
import json
import time
import unittest
from unittest.mock import patch

import engine_modes
import test_agent_summary
from src import tool_run
from src.agent import plan as plans
from src.agent import loop, own_plan, presets, subagents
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
from src.tools.types import PLAN_GIVEN
from test_agent_loop import AgentCase
from test_agent_subagents import SubagentCase, spawn, wait
from test_recipe_run import RecipeCase, prompted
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
                ({'plan': 'Look'}, 'The plan is a list of steps.'),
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
        # No steps: the plan cleared, its explanation kept (WP-282).
        self.assertEqual(plans.checked({'plan': []}), {'steps': []})
        self.assertEqual(plans.checked({'plan': [], 'explanation': 'Done with that.'}),
                         {'steps': [], 'explanation': 'Done with that.'})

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

    def test_tureen_run_says_nothing_of_a_plan_cleared_and_the_next_whole(self):
        err = io.StringIO()
        steps_ = runner.Steps(Output(io.StringIO(), err), {}, False)

        def said(event):
            before = len(err.getvalue())
            steps_.take(event['type'], event, {})
            return [line[len('tureen: '):] for line in err.getvalue()[before:].splitlines()]

        self.assertEqual(said(self.snapshot(FIRST)), ['Plan:', '[>] Read the notes', '[ ] Write the answer'])
        self.assertEqual(said(self.snapshot(())), [])
        self.assertEqual(said(self.snapshot(SECOND)), ['Plan:', '[x] Read the notes', '[>] Write the answer'])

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
                                            call(plans.NAME, plan=[{'step': 'Go', 'status': 'begun'}])]), done()],
                              [piece('Stopped planning.'), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        results = self.plan_results(task_id)
        self.assertEqual(results[0], plans.UPDATED)
        # A status not of the three is the schema's (the call's input is checked against it first).
        for result, words in zip(results[1:], ('51 steps; it may have at most 50', 'at most 500',
                                               "'begun' is not one of")):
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
            # The plan first among the loop's own, the question (WP-290), a project's plans (WP-466), the five of sub-agents and the skill it writes
            # (WP-422) after it in the New Agent's.
            self.assertEqual(presets.PRESETS[presets.AGENT].own, (plans.NAME, presets.ASK, presets.PROJECT_PLANS,
                                                                    *presets.AGENT_TOOLS, presets.CREATE_SKILL))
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
        # Named tools narrowed to kit_read: the plan with them, the run having it, and the diagrams under its switch.
        self.assertEqual(self.offered(self.asked[a][0]), sorted(['kit_read', plans.NAME, 'draw_diagram']))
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


def kept_plan(pairs, explanation=None):
    """A plan as written (`agent.plan.written`)."""
    made = {'plan': steps(*pairs)}
    if explanation is not None:
        made['explanation'] = explanation
    return made


def given_words(pairs, explanation=None):
    """The note a later run is given of the plan `pairs`, written out (WP-282, point 36)."""
    plan = kept_plan(pairs, explanation)
    done_ = sum(1 for _text, status in pairs if status == plans.COMPLETED)
    return (f'Your plan as you last wrote it with update_plan, in an earlier run of this session:\n'
            f'{json.dumps(plan, ensure_ascii=False, separators=(",", ":"))}\n'
            f'Steps not completed: {len(pairs) - done_} of {len(pairs)}.')


def given_of(case, task_id):
    """The values of the run's `events.PLAN_GIVEN`."""
    return [event['value'] for event in case.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.PLAN_GIVEN]


def times(messages, text):
    """How many times `text` is in a request's messages."""
    return json.dumps(messages).count(json.dumps(text)[1:-1])


class ClearTests(PlanCase):
    """A call with no steps clears the plan (WP-282, point 26)."""

    def test_the_plan_is_cleared_the_model_told_so_and_no_reader_shows_a_plan(self):
        task = self.run_agent([piece(calls=[planning(*FIRST)]), done()],
                              [piece(calls=[call(plans.NAME, plan=[], explanation='The task changed.')]), done()],
                              [piece('Cleared.'), done()])
        task_id = task['id']
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.plan_results(task_id), [plans.UPDATED, plans.CLEARED])
        self.assertEqual(self.calls[2]['messages'][-1], {'role': 'tool', 'content': 'Plan cleared.',
                                                         'tool_name': plans.NAME})
        written = self.snapshots(task_id)
        self.assertEqual([event['content']['steps'] for event in written], [steps(*FIRST), []])
        self.assertEqual(written[1]['content']['explanation'], 'The task changed.')
        # The reader's plan is none: `tureen history show` gives no plan, nor the export.
        from src import run_words
        tree = self.tree(task_id)
        self.assertIsNone(run_words.plan_of(tree['children']))
        row = self.db.runs.get_run(task_id)
        lines = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines([(row, tree)])
        self.assertNotIn('Plan:', [line.strip() for line in lines])
        made = self.engine.export_session({'contextId': task['contextId'], 'format': 'json'})
        messages = json.loads(read_whole(self.engine, made['artifactId'])[0])['conversation']['messages']
        self.assertNotIn('plan', [message['role'] for message in messages])
        # The session has no plan.
        self.assertEqual(self.engine.session_plan({'contextId': task['contextId']}),
                         {'plan': None, 'taskId': None, 'current': False, 'done': 0, 'count': 0, 'agents': [],
                          'text': None, 'approval': None})
        self.assertWellFormed(task_id)

    def test_the_calls_of_one_reply_are_written_one_after_another_in_the_order_they_came(self):
        # Each plan stands in place of the one before: run at once, the plan left would be whichever call ended last
        # (seen on CI, 2026-12-25: a plan cleared in the reply that wrote it was given to the next run).
        real, begun = plans.UpdatePlan.run, []

        def run(tool, args, ctx, cancel):
            begun.append(args)
            if len(begun) == 1:
                time.sleep(0.3)  # at once, the two calls after it would be written before it
            return real(tool, args, ctx, cancel)
        with patch.object(plans.UpdatePlan, 'run', run):
            task = self.run_agent([piece(calls=[planning(*FIRST), planning(*SECOND), call(plans.NAME, plan=[])]), done()],
                                  [piece('Cleared.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([event['content']['steps'] for event in self.snapshots(task['id'])],
                         [steps(*FIRST), steps(*SECOND), []])
        self.assertEqual(self.plan_results(task['id']), [plans.UPDATED, plans.UPDATED, plans.CLEARED])
        self.assertIsNone(self.engine.session_plan({'contextId': task['contextId']})['plan'])

    def test_written_and_newest_tell_a_plan_cleared_from_none(self):
        content = {'steps': [], 'callId': 'c'}
        history_ = [(1, ev.activity_snapshot('plan', plans.TYPE, {'steps': steps(*FIRST), 'callId': 'b'})),
                    (2, ev.activity_snapshot('plan', plans.TYPE, content))]
        self.assertEqual(plans.newest(history_), {'plan': []})
        self.assertTrue(plans.cleared(plans.newest(history_)))
        self.assertEqual(plans.newest(history_, through=1), {'plan': steps(*FIRST)})
        self.assertIsNone(plans.newest([]))
        self.assertFalse(plans.cleared(None))


class SessionCase(PlanCase):
    def later(self, context_id, *replies, prompt='Again.', **fields):
        """A later run of the session `context_id` whose model gives `replies`: (its task, the requests it made)."""
        start = len(self.calls)
        task = self.run_agent(*replies, prompt=prompt, context_id=context_id, **fields)
        return task, self.calls[start:]


class GivenTests(SessionCase):
    """The plan is the session's (WP-282): a later run is given it once, as it begins."""

    def holds(self, before, after):
        """Whether request `after` begins with what request `before` was sent, word for word."""
        return after['messages'][:len(before['messages'])] == before['messages']

    def test_a_second_run_is_given_the_first_s_plan_once_and_a_third_the_second_s(self):
        first = self.run_agent([piece('Planning.', calls=[planning(*FIRST, explanation='Two steps.')]), done()],
                               [piece('Stopped for now.'), done()])
        session = first['contextId']
        before = self.calls[-1]
        # A session stored before this package reads as it did: nothing of a plan given in it.
        self.assertEqual(given_of(self, first['id']), [])
        context = self.engine.session_context({'contextId': session})['messages']
        self.assertEqual(times(context, plans.GIVEN), 0)
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
            [(self.db.runs.get_run(first['id']), self.tree(first['id']))])
        second, sent = self.later(session, [piece('Reading.', calls=[call('kit_read', key='a')]), done()],
                                  [piece('Again.', calls=[planning(*SECOND), call('kit_read', key='b')]), done()],
                                  [piece('Read both.'), done()])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(len(sent), 3)
        words = given_words(FIRST, 'Two steps.')
        self.assertEqual(plans.note_words(kept_plan(FIRST, 'Two steps.')), words)
        self.assertTrue(words.endswith('\nSteps not completed: 2 of 2.'))
        self.assertEqual(given_of(self, second['id']), [{'plan': kept_plan(FIRST, 'Two steps.'), 'taskId': first['id'],
                                                          'done': 0, 'count': 2, PLAN_GIVEN: [own_plan.whole_steps(steps(*FIRST))], 'content': words}])
        # Once in each request, with the person's message, joined to it; the same bytes in each, and each request
        # the one before it up to what is new; before it, the first run's history as that run last sent it.
        for request in sent:
            self.assertEqual(times(request['messages'], plans.GIVEN), 1)
        asked = [message for message in sent[0]['messages'] if message['role'] == 'user']
        self.assertEqual(asked[-1]['content'], 'Again.\n\n' + words)
        self.assertTrue(self.holds(before, sent[0]))
        self.assertEqual(sent[0]['messages'][len(before['messages']) + 1], asked[-1])
        for one, other in zip(sent, sent[1:]):
            self.assertTrue(self.holds(one, other))
        # The first run reads as it did.
        self.assertEqual(history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
            [(self.db.runs.get_run(first['id']), self.tree(first['id']))]), shown)
        # A third run is given the plan as the second left it, not the first's; the second's note stays in its place.
        third, sent = self.later(session, [piece('Done.'), done()], prompt='Once more.')
        self.assertEqual(third['status']['state'], rec.COMPLETED)
        later_words = given_words(SECOND)
        self.assertTrue(later_words.endswith('\nSteps not completed: 1 of 2.'))
        self.assertEqual([value['taskId'] for value in given_of(self, third['id'])], [second['id']])
        request, = sent
        self.assertTrue(self.holds(self.calls[-2], request))
        self.assertEqual(times(request['messages'], words), 1)
        self.assertEqual(times(request['messages'], later_words), 1)
        self.assertEqual(request['messages'][-1]['content'], 'Once more.\n\n' + later_words)
        self.assertWellFormed(second['id'])
        self.assertWellFormed(third['id'])

    def test_a_run_that_writes_its_own_plan_is_given_none_again(self):
        first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Later.'), done()])
        second, sent = self.later(first['contextId'], [piece(calls=[planning(*SECOND)]), done()],
                                  [piece('Halfway.'), done()])
        self.assertEqual(len(given_of(self, second['id'])), 1)
        self.assertEqual([times(request['messages'], plans.GIVEN) for request in sent], [1, 1])

    def test_a_plan_completed_or_cleared_is_not_given(self):
        for name, last in (('completed', [piece(calls=[planning(*THIRD)]), done()]),
                           ('cleared', [piece(calls=[call(plans.NAME, plan=[])]), done()])):
            with self.subTest(plan=name):
                first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], last, [piece('Over.'), done()])
                second, sent = self.later(first['contextId'], [piece('Fine.'), done()])
                self.assertEqual(second['status']['state'], rec.COMPLETED)
                self.assertEqual(given_of(self, second['id']), [])
                self.assertEqual(times(sent[0]['messages'], plans.GIVEN), 0)

    def test_a_run_whose_update_plan_a_deny_rule_refuses_is_given_none(self):
        # The note tells of a tool the model may call; a deny rule refuses `update_plan` at every call, so a run with
        # one is given no note and no `PLAN_GIVEN` (WP-282, fix round F2), though the tool is still among its tools.
        first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Later.'), done()])
        self.db.rules.add('tool', 'deny', tool=plans.NAME)
        second, sent = self.later(first['contextId'], [piece('Fine.'), done()])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertIn(plans.NAME, [tool['function']['name'] for tool in sent[0]['tools']])
        self.assertEqual(given_of(self, second['id']), [])
        self.assertEqual(times(sent[0]['messages'], plans.GIVEN), 0)
        # The session's plan is the first run's still.
        self.assertEqual(self.engine.session_plan({'contextId': first['contextId']})['taskId'], first['id'])

    def test_a_run_with_the_plan_off_is_given_none_and_the_session_still_has_its_plan(self):
        first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Later.'), done()])
        second, sent = self.later(first['contextId'], [piece('Fine.'), done()], tools=['kit_read'])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(given_of(self, second['id']), [])
        self.assertEqual(times(sent[0]['messages'], plans.GIVEN), 0)
        found = self.engine.session_plan({'contextId': first['contextId']})
        self.assertEqual((found['plan'], found['taskId'], found['current']),
                         ({'steps': steps(*FIRST)}, first['id'], False))


class RecipeGivenTests(RecipeCase):
    """A recipe's run in an agent's session is given no plan: a recipe names its tools, and the plan is not one."""

    def test_a_recipe_s_run_is_given_none(self):
        first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Later.'), done()],
                               tools=['kit_read', plans.NAME])
        self.assertEqual(len(self.snapshots_of(first['id'])), 1)
        self.script.append(answering(piece('Hi.'), done()))
        task = self.play(prompted('Say hi.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}}),
                         context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(given_of(self, task['id']), [])
        self.assertEqual(times(self.calls[-1]['messages'], plans.GIVEN), 0)

    def snapshots_of(self, task_id):
        return [event for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT) if event['activityType'] == plans.TYPE]


class SessionPlanTests(SessionCase):
    """`sessions/plan` (WP-282, point 35), in process and over the socket."""

    def test_the_session_s_plan_where_it_was_written_none_for_a_new_session_and_none_once_cleared(self):
        self.assertEqual(self.engine.session_plan({'contextId': 'no-such-session'}),
                         {'plan': None, 'taskId': None, 'current': False, 'done': 0, 'count': 0, 'agents': [],
                          'text': None, 'approval': None})
        first = self.run_agent([piece(calls=[planning(*SECOND, explanation='Halfway.')]), done()],
                               [piece('Later.'), done()])
        session = first['contextId']
        mine = {'plan': {'steps': steps(*SECOND), 'explanation': 'Halfway.'}, 'taskId': first['id'], 'current': True,
                'done': 1, 'count': 2, 'agents': [], 'text': None, 'approval': None}
        self.assertEqual(self.engine.session_plan({'contextId': session}), mine)
        # A later run that writes none: the plan of the first, from an earlier run.
        second, _sent = self.later(session, [piece('Fine.'), done()])
        self.assertEqual(self.engine.session_plan({'contextId': session}), dict(mine, current=False))
        # Cleared: none.
        third, _sent = self.later(session, [piece(calls=[call(plans.NAME, plan=[])]), done()], [piece('Over.'), done()])
        self.assertEqual(third['status']['state'], rec.COMPLETED)
        self.assertEqual(self.engine.session_plan({'contextId': session}),
                         {'plan': None, 'taskId': None, 'current': False, 'done': 0, 'count': 0, 'agents': [],
                          'text': None, 'approval': None})


class SessionPlanTestsOverSocket(engine_modes.OverSocket, SessionPlanTests):
    pass


class ChildGivenTests(SubagentCase):
    """A sub-agent is never given the session's plan, and `sessions/plan` gives the newest run's sub-agents' plans."""

    def test_a_child_is_given_none_and_its_plan_is_given_by_the_newest_run_alone(self):
        tools = ['kit_read', plans.NAME, *subagents.NAMES]
        first = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece('Later.'), done()], tools=tools)
        a = 'Task A.'
        self.child(a, answering(piece(calls=[planning(('Look in the box', 'in_progress'))]), done()),
                   answering(piece('A.'), done()))
        second = self.run_agent([piece(calls=[spawn(a, name='a', tools=['kit_read'])]), done()],
                                [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                                tools=tools, prompt='Again.', context_id=first['contextId'])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(len(given_of(self, second['id'])), 1)
        self.assertTrue(self.asked[a])
        for request in self.asked[a]:
            self.assertEqual(times(request['messages'], plans.GIVEN), 0)
        child = self.child_id(second['id'], 'a')
        found = self.engine.session_plan({'contextId': first['contextId']})
        self.assertEqual((found['plan'], found['taskId'], found['current']),
                         ({'steps': steps(*FIRST)}, first['id'], False))
        self.assertEqual(found['agents'], [{'id': child, 'name': 'a', 'state': 'ended',
                                            'plan': {'steps': steps(('Look in the box', 'in_progress'))},
                                            'done': 0, 'count': 1}])
        self.assertWellFormed(second['id'])


class ChildGivenTestsOverSocket(engine_modes.OverSocket, ChildGivenTests):
    pass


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

    def given_session(self, *replies):
        """A session whose first run wrote `FIRST` and whose second, given it, reads three keys and then gives
        `replies`, its fourth request not fitting: (the second run's task, its requests)."""
        def first():
            return self.go([piece('Planning.', calls=[planning(*FIRST)]), done()], [piece('Later.'), done()])

        self.unknown()
        session = first()['contextId']
        start = len(self.calls)
        probe = self.agent('small', *self.script_of(), [piece('Done.'), done()], tools=self.TOOLS,
                           context_id=session, prompt='Again.')
        sizes = [ours[loop.CONTEXT]['tokens'] for ours in self.ends(probe['id'])]
        self.assertEqual(len(self.calls) - start, 4)
        self.kept(self.between(sizes, 3))
        session = first()['contextId']
        start = len(self.calls)
        task = self.agent('small', *self.script_of(), *replies, tools=self.TOOLS, context_id=session,
                          prompt='Again.')
        return task, self.calls[start:]

    def script_of(self):
        return self.readings

    def test_a_summary_in_a_later_run_that_takes_the_note_in_keeps_the_plan_it_gave(self):
        self.readings = (test_agent_summary.reading(1), test_agent_summary.reading(2), test_agent_summary.reading(3))
        task, made = self.given_session(test_agent_summary.summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        given_, = given_of(self, task['id'])
        value, = self.summaries(task['id'])
        self.assertEqual(value['plan'], kept_plan(FIRST))
        self.assertEqual(value['plan'], given_['plan'])
        summarising, after = made[3], made[4]
        self.assertIn('Note from Tureen: ' + given_words(FIRST).split('\n')[0], summarising['messages'][1]['content'])
        # After it, the summary's note gives the plan word for word, and the note it took in is not sent again.
        self.assertEqual(after['messages'][1], summaries.note(test_agent_summary.SAID, plan=kept_plan(FIRST)))
        self.assertEqual(times(after['messages'], plans.GIVEN), 0)
        self.assertWellFormed(task['id'])

    def test_a_summary_after_the_later_run_wrote_its_own_plan_keeps_that_one(self):
        self.readings = (self.planned(1, *SECOND), test_agent_summary.reading(2), test_agent_summary.reading(3))
        task, made = self.given_session(test_agent_summary.summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        value, = self.summaries(task['id'])
        self.assertEqual(value['plan'], kept_plan(SECOND))
        self.assertEqual(made[4]['messages'][1], summaries.note(test_agent_summary.SAID, plan=kept_plan(SECOND)))

    # A summary made in a later run keeps the newest plan of the part it takes in, whichever run wrote it (WP-282,
    # fix round F1). Each summary here follows a request the host refused as too long, which needs no measuring.

    def scripted(self, *scripted, **fields):
        """A run of the small model whose chats are `scripted` (chunks, or a scripted chat): the task once it waits or
        ends."""
        self.script += [item if callable(item) else test_agent_summary.answering(*item) for item in scripted]
        return self.reach(self.sent(loop.send_params(fields.pop('prompt', 'Do it.'), rec.target('a41d', 'small'),
                                                     tools=self.TOOLS, **fields))['id'], *rec.TERMINAL, *rec.WAITING)

    def refusing(self, *readings, after=()):
        """Turns `readings`, a refusal as too long, the summary, `after`, then the end."""
        return (*readings, test_agent_summary.broken(message=test_agent_summary.TOO_LONG),
                test_agent_summary.summary('Second summary.'), *after, [piece('Done.'), done()])

    def three_runs(self, last):
        """A first run that writes `FIRST` and whose summary keeps it, a second that writes `last`, and a third whose
        summary takes in all of the second: (the first, second and third tasks, the third's requests)."""
        self.unknown()
        first = self.scripted(self.planned(1, *FIRST), test_agent_summary.reading(2),
                        test_agent_summary.broken(message=test_agent_summary.TOO_LONG),
                        test_agent_summary.summary('First summary.'), [piece('Stopped.'), done()])
        self.assertEqual(first['status']['state'], rec.COMPLETED, self.closing(first['id']))
        one, = self.summaries(first['id'])
        self.assertEqual(one['plan'], kept_plan(FIRST))
        session = first['contextId']
        second = self.agent('small', [piece('Planning.', calls=[planning(*last)]), done()], [piece('Later.'), done()],
                            tools=self.TOOLS, context_id=session, prompt='Go on.')
        self.assertEqual(second['status']['state'], rec.COMPLETED, self.closing(second['id']))
        start = len(self.calls)
        third = self.scripted(*self.refusing(
            test_agent_summary.reading(3), test_agent_summary.reading(4),
            after=([piece('Next.', calls=[call('kit_read', key='k5')]), done()],)), context_id=session,
            prompt='Once more.')
        self.assertEqual(third['status']['state'], rec.COMPLETED, self.closing(third['id']))
        return first, second, third, self.calls[start:]

    def assert_kept_after(self, third, made, plan):
        """The third run's summary takes in all of the second run and keeps `plan`, its note the same bytes in every
        request from the summary on."""
        two, = self.summaries(third['id'])
        self.assertEqual(two['plan'], plan)
        after = made[4:]
        self.assertEqual(len(after), 2)  # the refused turn tried again, then one more
        note = summaries.note('Second summary.', plan=plan)
        self.assertEqual([asked['messages'][1] for asked in after], [note] * 2)
        self.assertEqual(after[1]['messages'][:len(after[0]['messages'])], after[0]['messages'])
        self.assertEqual(times(after[-1]['messages'], given_words(FIRST)), 0)
        return two

    def test_a_summary_in_a_later_run_keeps_the_plan_an_earlier_run_completed_not_the_one_before_it(self):
        _first, second, third, made = self.three_runs(THIRD)
        # The plan was completed: the third run is given no note.
        self.assertEqual(given_of(self, third['id']), [])
        two = self.assert_kept_after(third, made, kept_plan(THIRD))
        self.assertIn(second['id'], two['runs'])
        self.assertWellFormed(third['id'])

    def test_a_summary_in_a_later_run_keeps_the_plan_the_run_is_given_too(self):
        _first, second, third, made = self.three_runs(SECOND)
        given_, = given_of(self, third['id'])
        self.assertEqual((given_['plan'], given_['taskId']), (kept_plan(SECOND), second['id']))
        two = self.assert_kept_after(third, made, kept_plan(SECOND))
        self.assertIn(second['id'], two['runs'])
        # No other plan stands beside it: the summary's and the note's are the same.
        for asked in made[4:]:
            self.assertEqual(times(asked['messages'], json.dumps(kept_plan(FIRST), ensure_ascii=False,
                                                                 separators=(',', ':'))), 0)
        self.assertWellFormed(third['id'])

    def test_a_summary_in_a_later_run_that_takes_in_an_earlier_run_s_note_keeps_the_plan_it_gave(self):
        self.unknown()
        first = self.go([piece('Planning.', calls=[planning(*FIRST)]), done()], [piece('Later.'), done()])
        session = first['contextId']
        second = self.agent('small', [piece('Nothing new.'), done()], tools=self.TOOLS, context_id=session,
                            prompt='Go on.')
        given_, = given_of(self, second['id'])
        self.assertEqual(given_['plan'], kept_plan(FIRST))
        start = len(self.calls)
        third = self.scripted(*self.refusing(
            test_agent_summary.reading(3), test_agent_summary.reading(4),
            after=([piece('Next.', calls=[call('kit_read', key='k5')]), done()],)), context_id=session,
            prompt='Once more.')
        self.assertEqual(third['status']['state'], rec.COMPLETED, self.closing(third['id']))
        made = self.calls[start:]
        two, = self.summaries(third['id'])
        self.assertIn(second['id'], two['runs'])
        self.assertEqual(two['plan'], given_['plan'])
        after = made[4:]
        self.assertEqual(len(after), 2)
        note = summaries.note('Second summary.', plan=kept_plan(FIRST))
        self.assertEqual([asked['messages'][1] for asked in after], [note] * 2)
        self.assertEqual(after[1]['messages'][:len(after[0]['messages'])], after[0]['messages'])
        self.assertWellFormed(third['id'])


# A plan of five steps, two of them completed; and the same finished.
FIVE = (('Read', 'completed'), ('Count', 'completed'), ('Sort', 'in_progress'), ('Write', 'pending'),
        ('Check', 'pending'))
FIVE_DONE = tuple((text, 'completed') for text, _status in FIVE)
LEFT = 'Ended with 2 of 5 steps done.'


def plain(state, *children, **fields):
    """A run as `RunReader.tree()` gives it, its state `state`, its stretch holding `children`."""
    stretch = {'kind': 'stretch', 'id': 's', 'fields': {'state': state}, 'children': list(children)}
    return {'kind': 'run', 'id': 'r', 'fields': {'state': state, **fields}, 'children': [stretch]}


def plan_item(pairs, owner=None):
    return {'kind': 'activity', 'id': f'a{owner}', 'children': [],
            'fields': {'activityType': plans.TYPE, 'owner': owner, 'content': {'steps': steps(*pairs), 'callId': 'c'}}}


def given_item(pairs, owner=None):
    return {'kind': 'custom', 'id': f'g{owner}', 'children': [],
            'fields': {'name': ev.PLAN_GIVEN, 'owner': owner, 'value': {'plan': kept_plan(pairs)}}}


class EndedWordsTests(unittest.TestCase):
    """The words of a run that ends with its plan's steps left (WP-286), from a run as the reader folds it."""

    def test_the_first_agent_s_plan_at_the_end_its_own_else_the_one_it_was_given(self):
        from src import run_words
        self.assertEqual(run_words.plan_ended_words(plain('finished', plan_item(FIVE))), LEFT)
        self.assertEqual(run_words.plan_ended_words(plain('finished', given_item(FIVE))), LEFT)
        # Its own, written after the one it was given, stands; finished or cleared, nothing is said.
        self.assertEqual(run_words.plan_ended_words(plain('finished', given_item(FIVE), plan_item(FIVE_DONE))), '')
        self.assertEqual(run_words.plan_ended_words(plain('finished', given_item(FIVE), plan_item(()))), '')
        self.assertEqual(run_words.plan_ended_words(plain('finished')), '')
        # One step: its singular.
        self.assertEqual(run_words.plan_ended_words(plain('finished', plan_item((('Go', 'pending'),)))),
                         'Ended with 0 of 1 step done.')
        # A sub-agent's plan, given or written, is not the run's.
        self.assertEqual(run_words.plan_ended_words(plain('finished', plan_item(FIVE, 't-a'), given_item(FIVE, 't-a'))),
                         '')

    def test_said_once_a_run_has_ended_however_it_ended(self):
        from src import run_words
        for state in ('finished', 'cancelled', 'failed'):
            with self.subTest(state=state):
                self.assertEqual(run_words.plan_ended_words(plain(state, plan_item(FIVE))), LEFT)
        for state in ('working', 'waiting', 'pending', 'new'):
            with self.subTest(state=state):
                self.assertEqual(run_words.plan_ended_words(plain(state, plan_item(FIVE))), '')
        # Waiting for an answer and then cancelled: its task says it ended.
        self.assertEqual(run_words.plan_ended_words(plain('waiting', plan_item(FIVE),
                                                          taskState='TASK_STATE_CANCELED')), LEFT)

    def test_history_show_says_it_last_after_why_the_run_did_not_complete(self):
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact)
        lines = shown.run(1, {}, plain('failed', plan_item(FIVE), error='The host failed.'))
        self.assertEqual(lines[-2:], ['  Why: The host failed.', '  ' + LEFT])
        lines = shown.run(1, {}, plain('cancelled', plan_item(FIVE)))
        self.assertTrue(lines[0].endswith(' · cancelled'), lines)
        self.assertEqual(lines[-1], '  ' + LEFT)
        self.assertFalse([line for line in shown.run(1, {}, plain('finished', plan_item(FIVE_DONE)))
                          if 'Ended with' in line])


class EndedTests(SessionCase):
    """A run that ends with its plan's steps left says so (WP-286); the next run is given the steps left (WP-282)."""

    def shown(self, task_id):
        return history.Shown({'kind': 'agent'}, lambda artifact: artifact).lines(
            [(self.db.runs.get_run(task_id), self.tree(task_id))])

    def test_two_of_five_said_again_by_a_later_run_that_wrote_none_and_not_once_finished(self):
        from src import run_words
        first = self.run_agent([piece('Planning.', calls=[planning(*FIVE)]), done()],
                               [piece('Stopping here.'), done()])
        session = first['contextId']
        self.assertEqual(first['status']['state'], rec.COMPLETED)
        self.assertEqual(run_words.plan_ended_words(self.tree(first['id'])), LEFT)
        self.assertEqual(self.shown(first['id'])[-1], '  ' + LEFT)
        # The next run writes no plan: the plan is the session's, and its note named the three left.
        second, sent = self.later(session, [piece('Not yet.'), done()])
        given_, = given_of(self, second['id'])
        self.assertTrue(given_['content'].endswith('\nSteps not completed: 3 of 5.'))
        self.assertEqual(sent[0]['messages'][-1]['content'], 'Again.\n\n' + given_words(FIVE))
        self.assertEqual(run_words.plan_ended_words(self.tree(second['id'])), LEFT)
        self.assertEqual(self.shown(second['id'])[-1], '  ' + LEFT)
        # One that finishes the plan says nothing more; nor does the run after it, which is given none.
        third, _sent = self.later(session, [piece(calls=[planning(*FIVE_DONE)]), done()], [piece('All done.'), done()])
        fourth, _sent = self.later(session, [piece('Hello.'), done()])
        for task in (third, fourth):
            self.assertEqual(run_words.plan_ended_words(self.tree(task['id'])), '')
            self.assertFalse([line for line in self.shown(task['id']) if 'Ended with' in line])

    def test_a_run_with_no_plan_or_one_cleared_says_nothing(self):
        from src import run_words
        none = self.run_agent([piece('Hello.'), done()])
        cleared = self.run_agent([piece(calls=[planning(*FIVE)]), done()],
                                 [piece(calls=[call(plans.NAME, plan=[])]), done()], [piece('Over.'), done()])
        for task in (none, cleared):
            self.assertEqual(run_words.plan_ended_words(self.tree(task['id'])), '')
            self.assertFalse([line for line in self.shown(task['id']) if 'Ended with' in line])


if __name__ == '__main__':
    unittest.main()
