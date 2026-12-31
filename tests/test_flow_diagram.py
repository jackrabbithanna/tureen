"""The AgentFlow diagrams Tureen writes of a saved agent and of a run that has ended (step 20, WP-402), with no model asked:
the source of each, read from a real engine (`diagrams.agentflow`, `runs/outline`), and drawn by the real renderer with no
fault. A run is the loop's own with a scripted host, or, where the loop never makes one so (a sub-agent of a sub-agent) or
it would take long, one a scripted kind writes. Needs JavaScriptCore, and no display."""
import html
import json
import re
import time
import unittest
import uuid
from types import SimpleNamespace

import test_engine
from src.agent import saved
from src.diagrams import agentflow
from src.diagrams.renderer import Renderer
from src.diagrams.settings import SOURCE_LIMIT
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import TaskNotFoundError
from src.tools.mcp import OutsideTool
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_new_agent import BY_RULE

MARK = 'zqmark'  # in every place whose words no diagram may hold
NAMES = ('style', 'end', 'flow', 'global', 'He said "stop"', 'a]b[c{d}(e)', 'one; two', 'first\nsecond', '<b>bold</b><br/>',
         'a &amp; #quot; #59;', '%%{init: {}}%%', '@{ shape: tool }', '`code`', 'C:\\new', '$$x$$ | *y*', 'باحث', '研究员',
         '🙂 finder', ' ')


class DrawnCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.renderer = Renderer()
        cls.addClassCleanup(cls.renderer.close)

    def drawn(self, source):
        """The words of each label of the diagram, in no order, with no white space (a long one is broken into lines)."""
        self.assertLessEqual(len(source), SOURCE_LIMIT)
        made = self.renderer.draw(source, 'light')
        self.assertNotIn('error', made, source)
        self.assertEqual(made['type'], 'agentflow')
        return [re.sub(r'\s', '', html.unescape(re.sub(r'<[^>]+>', '', text)))
                for text in re.findall(r'<text.*?</text>', made['svg'], re.DOTALL)]


class AgentTests(DrawnCase, test_engine.EngineCase):
    def setUp(self):
        super().setUp()
        self.engine.containment = BY_RULE

    def outside(self, *servers):
        """Tools of outside servers, `(server's name, (tool's name, read-only)…)` each, as accepted ones register."""
        registry = self.runtime.context.tools
        made = []
        # The tools' list asks each outside tool's owner's store whether a chat may use it (WP-463): one that keeps none.
        owner = SimpleNamespace(store=SimpleNamespace(kept_tool=lambda _server, _tool: None))
        for number, (server, *tools) in enumerate(servers):
            registry.register(f'mcp:{number}', [OutsideTool(owner, {'id': f's{number}', 'name': server}, f's{number}__t{index}', {
                'name': name, 'description': MARK, 'inputSchema': {'type': 'object'},
                'annotations': {'readOnlyHint': only}}) for index, (name, only) in enumerate(tools)])
            made += [f's{number}__t{index}' for index in range(len(tools))]
        return made

    def put(self, **document):
        return self.engine.put_agent({'document': {'format': 1, **document}})['agent']['id']

    def test_the_built_in_agents_and_one_with_nothing(self):
        name, source = agentflow.read_agent(self.engine, None)
        words = self.drawn(source)
        self.assertEqual(name, 'Agent')
        self.assertIn('StartaSub-agent', words)
        self.assertNotIn('more', source, 'every tool of the default is drawn')
        name, source = agentflow.read_agent(self.engine, saved.SMALL_ID)
        self.assertEqual((name, len([line for line in source.splitlines() if re.match(r'\s+t\d+\[', line)])), ('Small Model', 5))
        self.drawn(source)
        name, source = agentflow.read_agent(self.engine, self.put(name='Bare', tools=[]))
        self.assertEqual(source, 'agentflow LR\nflow a1["Bare"]\n'
                                 '  m1["The model bound to the role orchestrator"]@{ shape: refdoc }\nend\n')
        self.assertEqual(self.drawn(source)[0], 'Bare')
        self.assertIsNone(agentflow.read_agent(self.engine, 'none'))

    def test_a_saved_agent_with_servers_and_agents_it_may_start_names_alone_and_the_same_twice(self):
        outside = self.outside(('Mail', ('send', False), ('search', True)), ('Calendar', ('find day', True)))
        for name in ('Writer', 'Checker'):
            self.engine.put_recipe({'document': {'format': 1, 'name': name, 'prompt': f'{MARK} it.'}})
        host = self.db.hosts.get_all_hosts()[0]['id']
        document = {'name': 'Researcher', 'description': MARK, 'system': f'{MARK} /home/{MARK}', 'tools': [
            *outside, 'update_plan', 'spawn_agent', 'wait_agent', 'shell', 'read', 'generate_text'],
            'agentRecipes': ['Writer', 'Checker'], 'target': {'hostId': host, 'model': f'/models/{MARK}/qwen3.gguf'}}
        agent_id = self.put(**document)
        name, source = agentflow.read_agent(self.engine, agent_id)
        self.assertEqual(agentflow.read_agent(self.engine, agent_id), (name, source))
        self.assertNotIn(MARK, source)
        self.assertNotIn(host, source)
        print('\nSAVED AGENT\n' + source)
        words = self.drawn(source)
        for shown in ('Researcher', 'Mail', 'Calendar', 'Writer', 'Checker', 'Model:qwen3.gguf', 'send', 'findday'):
            self.assertIn(shown, words)
        # Its own tools, then each server's by the server's name, then the sub-agents' and the plan's; a writer is an action.
        order = [json.loads(line.partition('[')[2].partition(']')[0]) for line in source.splitlines()
                 if re.match(r'\s+t\d+\[', line)]
        self.assertEqual(order[3:6], ['find day', 'send', 'search'])
        self.assertIn('t5["send"]@{ shape: action, connectorRef: "c2.t5" }', source)
        self.assertIn('t6["search"]@{ shape: tool, connectorRef: "c2.t6" }', source)
        self.assertIn('t6 -.- c2', source)
        # What the agent names and there is no more is left out: a server taken away, a recipe deleted.
        self.runtime.context.tools.remove('mcp:0')
        writer = next(row for row in self.engine.list_recipes()['recipes'] if row['name'] == 'Writer')
        self.engine.delete_recipe({'id': writer['id']})
        source = agentflow.read_agent(self.engine, agent_id)[1]
        self.assertNotIn('Mail', source)
        self.assertNotIn('Writer', source)
        self.assertIn('"Checker"', source)

    def test_any_name_is_shown_as_itself(self):
        names = [name for name in NAMES if name.strip()]
        tools = [{'name': f'x{number}', 'title': name, 'outside': {'serverId': str(number), 'server': name, 'readOnly': True}}
                 for number, name in enumerate(names)]
        for number, name in enumerate(names):
            source = agentflow.of_agent({'name': name, 'target': {'hostId': 'h', 'model': 'm'}},
                                        [{'name': 'spawn_agent'}, tools[number]], [name])
            words = self.drawn(source)
            wanted = re.sub(r'\s', '', agentflow.visible_line(name))
            self.assertEqual(words.count(wanted), 4, (name, words))  # the agent, the tool, the server, the other agent
        self.assertEqual(agentflow.label(' '), '"…"')
        self.assertEqual(agentflow.label('x' * 61), '"' + 'x' * 59 + '…"')

    def test_past_its_bounds_it_says_how_many_more_and_is_a_source_mermaid_takes(self):
        tools = [{'name': f'x{number}', 'title': '"' * 200, 'outside': {'serverId': str(number % 40), 'server': '"' * 200}}
                 for number in range(300)]
        source = agentflow.of_agent({'name': '"' * 200}, [*tools, {'name': 'spawn_agent', 'title': 'Start'}],
                                    ['"' * 90 + str(number) for number in range(100)])
        words = self.drawn(source)
        self.assertIn('241moretools', words)
        self.assertIn('76moresub-agents', words)


class Script:
    """A run a scripted kind writes: an agent is `(name, tools, end, children)`, a tool `(name, how its call ended)`."""

    def __init__(self, tools=(), agents=(), outcome=None, recipe=None):
        self.tools, self.agents, self.outcome, self.recipe = tools, agents, outcome, recipe

    def __call__(self, context):
        self.work(context, None, self.tools, self.agents)
        return self.outcome(context) if self.outcome is not None else context.finish()

    def used(self, context, owner, name, ending):
        made = context.tool_call(name, json.dumps({'path': f'/home/{MARK}', 'task': MARK}), subagent=owner)
        if ending is not None:
            context.tool_result(made, f'{MARK} result', subagent=owner, metadata=ev.tureen_metadata(ending=ending))
        return made

    def work(self, context, owner, tools, agents):
        for name, ending in tools:
            self.used(context, owner, name, ending)
        for number, (name, used, end, children) in enumerate(agents, 1):
            begun = self.used(context, owner, 'spawn_agent', 'ok')
            agent_id = str(uuid.uuid4())
            record = {'name': name, 'number': number, 'target': {'hostId': MARK, 'model': 'two', 'hostName': MARK}, 'tools': []}
            if self.recipe:
                record['recipe'] = {'id': 'r', 'name': self.recipe, 'updatedAt': 1.0}
            context.emit(ev.subagent_started(agent_id, name, parent_tool_call_id=begun,
                                             metadata=ev.tureen_metadata(agent=record)))
            self.work(context, agent_id, used, children)
            if end in ('cancelled', 'closed', 'failed'):
                context.emit(ev.subagent_error(agent_id, f'{MARK} went wrong', end))
            else:
                context.emit(ev.subagent_finished(agent_id, result={'handle': MARK}, metadata=ev.tureen_metadata(
                    **({'limit': {'key': MARK, 'value': 1}} if end == 'limit' else {}))))


class RunTests(DrawnCase, test_engine.EngineCase):
    def play(self, script, *states):
        target = {'hostId': 'a41d', 'model': 'one', 'hostName': MARK}
        task = self.start([[script]], {'kind': 'agent', 'target': target, 'system': MARK}, text=f'{MARK} it.')
        return self.reach(task['id'], *(states or rec.TERMINAL))['id']

    def source(self, task_id):
        outline = self.engine.run_outline({'taskId': task_id})
        self.assertNotIn(MARK, json.dumps(outline))
        source = agentflow.of_run(outline)
        self.assertEqual(agentflow.of_run(self.engine.run_outline({'taskId': task_id})), source)
        self.assertNotIn(MARK, source)
        return source

    def test_agents_inside_agents_the_counts_what_failed_and_how_each_ended(self):
        task = self.play(Script([('read', 'ok')] * 12 + [('shell', 'ok'), ('shell', 'error'), ('shell', 'invalid')], [
            ('finder', [('grep', 'ok')], 'ok', [('inner', [('read', 'refused')], 'limit', [])]),
            ('checker', [], 'cancelled', []), ('writer', [('write', 'error')], 'failed', [])]))
        source = self.source(task)
        self.assertEqual(source, '''agentflow LR
flow a1["Agent"]
  i1["Task"]@{ shape: input }
  t1["read ×12"]@{ shape: tool }
  t2["shell ×3, 2 failed"]@{ shape: tool }
  t3["spawn_agent ×3"]@{ shape: tool }
  f1["Failed calls"]@{ shape: task }
  flow a2["finder"]
    t4["grep ×1"]@{ shape: tool }
    t5["spawn_agent ×1"]@{ shape: tool }
    flow a3["inner"]
      t6["read ×1"]@{ shape: tool }
      e1["stopped at a limit"]@{ shape: task }
    end
    e2["completed"]@{ shape: task }
  end
  flow a4["checker"]
    e3["cancelled"]@{ shape: task }
  end
  flow a5["writer"]
    t7["write ×1, 1 failed"]@{ shape: tool }
    f2["Failed calls"]@{ shape: task }
    e4["failed"]@{ shape: task }
  end
  e5["completed"]@{ shape: task }
end
t2 --x f1
t6 --> e1
t5 --> a3
t4 --> e2
t5 --> e2
t3 --> a2
t3 --> a4
t7 --x f2
t7 --> e4
t3 --> a5
i1 --> t1
t1 --> e5
i1 --> t2
t2 --> e5
i1 --> t3
t3 --> e5
''')
        self.assertIn('shell×3,2failed', self.drawn(source))

    def test_a_run_stopped_one_that_failed_and_one_at_a_limit(self):
        ends = {'cancelled': (lambda context: self.engine.cancel_task({'id': context.task_id}) and None),
                'failed': lambda context: context.fail(f'{MARK} went wrong', 'oops'),
                'stopped at a limit': lambda context: context.finish(metadata=ev.tureen_metadata(limit={'key': MARK}))}
        for words, outcome in ends.items():
            with self.subTest(words):
                source = self.source(self.play(Script([('read', 'ok')], outcome=outcome)))
                self.assertIn(f'e1["{words}"]', source)
                self.assertIn(words.replace(' ', ''), self.drawn(source))
        task = self.play(Script())
        source = self.source(task)
        self.assertIn('i1 --> e1', source)
        self.drawn(source)
        # Its first agent has the name of the saved agent its session took its settings from.
        self.engine.update_session({'contextId': self.task(task)['contextId'], 'settingsChange': {
            'agent': {'id': 'x', 'name': 'Researcher', 'updatedAt': '1'}}})
        self.assertIn('flow a1["Researcher"]', self.source(task))

    def test_a_run_at_work_says_so_and_none_is_refused(self):
        gate = test_engine.kit.Gate()
        self.addCleanup(gate.open)
        task = self.start([[gate]], {'kind': 'agent', 'target': {'hostId': 'a41d', 'model': 'one'}})
        gate.wait_reached()
        self.assertFalse(self.engine.run_outline({'taskId': task['id']})['ended'])
        with self.assertRaises(TaskNotFoundError):
            self.engine.run_outline({'taskId': 'none'})

    def test_any_name_a_model_gives(self):
        names = [name for name in NAMES if name.strip()]
        for start in range(0, len(names), 9):  # whole, not joined
            part = names[start:start + 9]
            words = self.drawn(self.source(self.play(Script([(name, 'ok') for name in part if name.strip()], [
                (name, [], 'ok', []) for name in part]))))
            for name in part:
                shown = re.sub(r'\s', '', agentflow.visible_line(name))
                self.assertIn(shown, words)
                self.assertIn(shown + '×1', words)

    def test_sixty_sub_agents_are_joined_where_they_are_equal_and_bounded_where_not(self):
        kinds = [('Researcher', [('read', 'ok'), ('web', 'error')], 'ok'), ('Checker', [('grep', 'ok')], 'failed'),
                 ('agent', [], 'ok')]
        agents = [(f'{name}-{number}', tools, end, []) for number in range(20) for name, tools, end in kinds]
        source = self.timed(self.play(Script([('read', 'ok')], agents)), 'equal')
        words = self.drawn(source)
        for shown in ('Researcher×20', 'Checker×20', 'agent×20', 'web×20,20failed'):
            self.assertIn(shown, words)
        self.assertEqual(source.count('flow a'), 4)
        # Sixty that are not equal: the first of them, then how many more.
        agents = [('Worker ' + chr(97 + number % 26) * (number // 26 + 1),
                   [(f'tool_{index}', 'error') for index in range(20)], 'ok', []) for number in range(60)]
        source = self.timed(self.play(Script([('read', 'ok')], agents)), 'different')
        words = self.drawn(source)
        self.assertIn('36moresub-agents', words)
        self.assertEqual((source.count('flow a'), words.count('9moretools')), (1 + agentflow.CHILDREN, agentflow.CHILDREN))

    def timed(self, task_id, what):
        started = time.monotonic()
        source = self.source(task_id)  # twice
        made = (time.monotonic() - started) / 2
        started = time.monotonic()
        drawn = self.renderer.draw(source, 'light')
        print(f"\nSIXTY {what}: source {made:.2f} s, {len(source)} characters; drawn {time.monotonic() - started:.2f} s, "
              f"{drawn.get('width')} by {drawn.get('height')}")
        return source


class LoopTests(DrawnCase, SubagentCase):
    def test_a_real_run_with_three_sub_agents(self):
        self.child(f'{MARK} A.', answering(piece(calls=[call('kit_read', key=MARK)]), done()), answering(piece(MARK), done()))
        self.child(f'{MARK} B.', answering(piece(calls=[call('kit_read', wrong=MARK)]), done()), answering(piece(MARK), done()))
        task = self.go([piece(calls=[
            *(spawn(f'{MARK} {name}.', name=name) for name in 'AB'),
            spawn(f'{MARK} C.', name='C', model={'host': 'a41d', 'name': 'gone'})]), done()],
                       [piece(calls=[wait(seconds=600)]), done()], [piece(calls=[wait(seconds=600)]), done()],
                       [piece(calls=[wait(seconds=600)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        outline = self.engine.run_outline({'taskId': task['id']})
        source = agentflow.of_run(outline)
        self.assertNotIn(MARK, source)
        print('\nREAL RUN\n' + source)
        self.assertEqual({agent['name']: (agent['ending']['state'], agent['tools']) for agent in outline['agents']}, {
            'A': ('finished', [{'name': 'kit_read', 'count': 1, 'failed': 0}]),
            'B': ('finished', [{'name': 'kit_read', 'count': 1, 'failed': 1}]), 'C': ('failed', [])})
        words = self.drawn(source)
        for shown in ('Agent', 'spawn_agent×3', 'A', 'B', 'C', 'kit_read×1', 'kit_read×1,1failed', 'Failedcalls', 'completed',
                      'failed'):
            self.assertIn(shown, words)


if __name__ == '__main__':
    unittest.main()
