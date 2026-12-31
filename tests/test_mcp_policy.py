"""The policy for outside MCP servers' tools (step 6, WP-155): the trust level in the place of `approval.*` (L5), the
class from the accepted definition (decision 2), a typed call never asked about (decision 6), a chat refusing a tool
not marked read-only, the `mcp` profile reaching none, and the rules and answers an approval makes for them.

One table of the check alone: each trust level against a read-only tool and an unmarked one, in a chat, an agent run,
a window's tool run and a command's, typed and not. Then through the executor of a real engine, with outside tools of
a server kept in the store and called by a stand-in for their connection: the trust level read live, a tool's own
winning over its server's, "always" writing an `mcp_tool` rule the next call matches and S21 removes, "for this run",
the question's words naming the server, a deny rule over `never_ask`. Last, typed calls of the real `tool` run kind
against the scripted server under each trust level."""
import time
import unittest
import uuid

from engine_kind import until
from src import mcp_servers
from src.rule_words import rule_words
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import ASKING
from src.tools import NETWORK, READ, WRITE, ToolContext, ToolResult, policy
from src.tools import mcp as outside
from src.tools.policy import (ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_RUN, BY_RULE, BY_TRUST, BY_TYPED, BY_YES, CHAT, DENY,
                              MAX_TOOL_CALLS, NOBODY, REJECT_ALWAYS, REJECT_ONCE, SWITCHED_OFF, TERMINAL_OPTIONS, Allow,
                              Answer, Ask, Call, Limit, Refuse, check)
from test_mcp_client_forms import tool
from test_mcp_client_stdio import LIFE, STARTED, gone
from test_engine import TOOL, user
from test_mcp_tools import OutsideCase
from test_tool_executor import ExecutorCase, call as model_call, ours
from tool_kit import Look

NEVER, ONCE_PER_RUN, ALWAYS = ASKING
TRUST = policy.TRUST
PLAIN = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
READ_ONLY = {'readOnlyHint': True}
SERVER = {'id': 'srv-1', 'name': 'files'}


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


class Owner:
    """What an outside tool is called through, in place of `tools.mcp.OutsideTools`: the real store of servers
    (`store`, set once the engine is open), and calls that answer at once, kept."""

    def __init__(self):
        self.store = None
        self.calls: list = []

    def call(self, tool, args, ctx, cancel):
        self.calls.append(tool.real_name)
        return ToolResult(summary=f'{tool.real_name} ran')

    def holds_secret(self, server_id, text):
        return False  # the server's row marks no value secret


def made(owner, real, annotations=None, server=SERVER):
    """An outside tool as the registry holds it: `server__part`, the server's own name kept."""
    part = real.replace('.', '_')
    return outside.OutsideTool(owner, server, f'{server["name"]}__{part}', tool(real, annotations=annotations or {}))


class Trusting(Owner):
    """An owner whose store gives every tool of the server one trust level, and `store.kept` as each kept tool, for the
    check alone."""

    def __init__(self, trust):
        super().__init__()
        level = trust

        class Store:
            kept = None

            def tool_switches(self, server_id):
                return []

            def get(self, server_id):
                return {'id': server_id, 'trust': level}

            def kept_tool(self, server_id, name):
                return self.kept
        self.store = Store()


# The check alone.

def settings(**asking):
    """Every class at `always`, or as given; 20 calls."""
    values = {f'approval.{risk}': ALWAYS for risk in ('read', 'write', 'network', 'paid', 'execute')}
    values.update({f'approval.{risk}': value for risk, value in asking.items()})
    values.update({MAX_TOOL_CALLS: 20, 'limits.cost_budget': None})
    return values


# Where a call is made: (kind, profile, typed, somebody to ask).
PLACES = {'a chat': ('chat', 'tab', False, True), 'an agent run': ('agent', 'tab', False, True),
          'a window\'s tool run': ('tool', 'tab', False, True),
          'a command\'s agent run': ('agent', 'cli', False, True),
          'a command\'s tool run, not typed': ('tool', 'cli', False, True),
          'a command\'s tool run, typed': ('tool', 'cli', True, False)}


def outside_call(trust, marked, place, values=None, trusted=None, **facts):
    kind, profile, typed, can_ask = PLACES[place]
    owner = Trusting(trust)
    tool_ = made(owner, 'look' if marked else 'change', READ_ONLY if marked else None)
    owner.store.kept = {'definition': tool_.definition, 'fingerprint': 'f', 'accepted': 'f', 'trusted': trusted}
    given = dict({'kind': kind, 'profile': profile, 'typed': typed, 'can_ask': can_ask}, **facts)
    return Call(tool_, tool_.risk({}, ToolContext(kind=kind)), {}, settings=settings() if values is None else values,
                trust=tool_.trust(), **given)


def expected(trust, marked, place):
    kind, profile, typed, _can_ask = PLACES[place]
    if kind == 'chat' and not marked:
        return ('refuse', CHAT)
    if typed:
        return ('allow', BY_TYPED)
    if trust == 'never_ask' or trust == 'ask_writes' and marked:
        return ('allow', BY_TRUST)
    return ('ask', NETWORK if marked else WRITE, TERMINAL_OPTIONS if profile == 'cli' else PLAIN)


def seen(verdict):
    if isinstance(verdict, Allow):
        return ('allow', verdict.by)
    if isinstance(verdict, Ask):
        return ('ask', verdict.risk_class, verdict.options)
    if isinstance(verdict, Refuse):
        return ('refuse', verdict.code)
    assert isinstance(verdict, Limit)
    return ('limit', verdict.key)


class CheckTests(unittest.TestCase):
    def test_each_trust_level_against_a_read_only_and_an_unmarked_tool_in_each_place(self):
        # `approval.*` says the opposite of each level, both ways: it is not read for an outside tool.
        for values in (settings(network=NEVER, write=NEVER), settings()):
            for trust in TRUST:
                for marked in (True, False):
                    for place in PLACES:
                        with self.subTest(trust=trust, read_only=marked, place=place, never=values['approval.write']):
                            self.assertEqual(seen(check(outside_call(trust, marked, place, values))),
                                             expected(trust, marked, place))

    def test_the_class_is_the_accepted_definition_s_and_the_levels_are_the_store_s(self):
        self.assertEqual(TRUST, mcp_servers.TRUST)
        self.assertEqual(made(Owner(), 'look', READ_ONLY).risk({}, ToolContext()), NETWORK)
        for annotations in (None, {'readOnlyHint': False}, {'destructiveHint': False}):
            self.assertEqual(made(Owner(), 'change', annotations).risk({}, ToolContext()), WRITE)

    def test_a_tool_trusted_for_chats_is_of_the_network_in_a_chat_alone(self):
        """WP-463: by the kind of run the class is asked for; one nobody trusts, or trusted as it was before, writes."""
        for trust in TRUST:
            for place in PLACES:
                for trusted in (None, 'before', 'f'):
                    with self.subTest(trust=trust, place=place, trusted=trusted):
                        counts = place == 'a chat' and trusted == 'f'
                        want = expected(trust, counts, place)
                        if counts and want[0] == 'ask':  # but no "always", which would hold for agents
                            want = (*want[:2], tuple(option for option in want[2] if option != 'allow_always'))
                        self.assertEqual(seen(check(outside_call(trust, False, place, trusted=trusted))), want)
        never = {'id': 'r1', 'kind': 'mcp_tool', 'effect': 'deny', 'tool': 'change', 'serverId': SERVER['id']}
        self.assertEqual(seen(check(outside_call('never_ask', False, 'a chat', trusted='f', rules=(never,)))), ('refuse', DENY))

    def test_always_is_offered_in_a_chat_for_a_marked_tool_alone_in_a_project_too(self):
        for project in (None, {'id': 'p1', 'name': 'Herons', 'folders': []}):
            for place in ('a chat', 'an agent run'):
                for marked in (True, False):
                    with self.subTest(project=project, place=place, marked=marked):
                        offered = check(outside_call('ask', marked, place, trusted='f', project=project)).options
                        self.assertEqual({option for option in offered if option in ('allow_always', 'allow_project')},
                                         set() if place == 'a chat' and not marked else
                                         {'allow_always', 'allow_project'} if project else {'allow_always'})
                        self.assertLessEqual({'allow_once', 'allow_run', 'reject_once', 'reject_always'}, set(offered))

    def test_a_level_not_known_asks_and_tureen_s_own_tools_never_read_one(self):
        for trust in (None, 'always', ''):
            with self.subTest(trust=trust):
                self.assertEqual(seen(check(outside_call(trust, True, 'an agent run'))), ('ask', NETWORK, PLAIN))
        # Tureen's own tool: `approval.read` decides, whatever a trust level says.
        own = Call(Look(), READ, {}, 'agent', 'tab', settings(read=ALWAYS), can_ask=True, trust='never_ask')
        self.assertEqual(seen(check(own)), ('ask', READ, PLAIN))
        own = Call(Look(), READ, {}, 'agent', 'tab', settings(read=NEVER), can_ask=True, trust='ask')
        self.assertEqual(seen(check(own)), ('allow', 'setting'))

    def test_the_rest_of_the_order_around_the_trust_level(self):
        rule = {'id': 4, 'kind': 'mcp_tool', 'effect': 'deny', 'profile': ''}
        allow = dict(rule, id=5, effect='allow')
        rows = [
            ('a deny rule beats never_ask', outside_call('never_ask', True, 'an agent run', rules=(rule,)),
             ('refuse', DENY)),
            ('a deny rule beats a typed call', outside_call('never_ask', False, 'a command\'s tool run, typed',
                                                            rules=(rule,)), ('refuse', DENY)),
            ('a limit beats never_ask', outside_call('never_ask', True, 'an agent run', tool_calls=20),
             ('limit', MAX_TOOL_CALLS)),
            ('switched off beats never_ask and typing', outside_call('never_ask', True, 'a command\'s tool run, typed',
                                                                     switched_off=True), ('refuse', SWITCHED_OFF)),
            ('an allow rule under ask', outside_call('ask', False, 'an agent run', rules=(allow,)), ('allow', BY_RULE)),
            ('for this run under ask', outside_call('ask', False, 'an agent run',
                                                    answers=(Answer(ALLOW_RUN, 'files__change', WRITE),)),
             ('allow', 'answer')),
            ('for this run of another tool does not cover it',
             outside_call('ask', False, 'an agent run', answers=(Answer(ALLOW_RUN, 'files__other', WRITE),)),
             ('ask', WRITE, PLAIN)),
            ('once_per_run is approval.*\'s, not read', outside_call(
                'ask', False, 'an agent run', settings(write=ONCE_PER_RUN),
                answers=(Answer(ALLOW_ONCE, 'kit_write', WRITE),)), ('ask', WRITE, PLAIN)),
            ('--yes for the class in a command\'s run', outside_call('ask', False, 'a command\'s agent run',
                                                                    yes=frozenset({WRITE})), ('allow', BY_YES)),
            ('--yes for another class', outside_call('ask', False, 'a command\'s agent run', yes=frozenset({NETWORK})),
             ('ask', WRITE, TERMINAL_OPTIONS)),
            ('nobody to ask under ask', outside_call('ask', True, 'an agent run', can_ask=False), ('refuse', NOBODY)),
            ('nobody to ask under never_ask', outside_call('never_ask', False, 'an agent run', can_ask=False),
             ('allow', BY_TRUST)),
            ('a chat runs a read-only tool its level allows', outside_call('never_ask', True, 'a chat'),
             ('allow', BY_TRUST)),
            ('a chat refuses an unmarked tool under never_ask and an allow rule',
             outside_call('never_ask', False, 'a chat', rules=(allow,)), ('refuse', CHAT)),
        ]
        for name, given, want in rows:
            with self.subTest(name):
                self.assertEqual(seen(check(given)), want)

    def test_the_mcp_profile_reaches_no_outside_tool(self):
        # The executor marks every outside tool off for an outside client's run (`Executor._check`): refused first.
        for trust in TRUST:
            with self.subTest(trust=trust):
                given = outside_call(trust, True, 'a window\'s tool run', profile='mcp', switched_off=True)
                self.assertEqual(seen(check(given)), ('refuse', SWITCHED_OFF))

    def test_a_rule_for_an_outside_tool_is_said_in_step_2_s_words_by_its_name_on_its_server(self):
        # Never looked up among Tureen's own tools' titles, which may hold the same name.
        titles = {'look.up': 'A tool of Tureen\'s own'}
        for effect, words in (('allow', 'Always allow look.up of an outside server'),
                              ('deny', 'Never allow look.up of an outside server')):
            with self.subTest(effect=effect):
                rule = {'kind': 'mcp_tool', 'effect': effect, 'tool': 'look.up', 'serverId': SERVER['id']}
                self.assertEqual(rule_words(rule, lambda name: titles.get(name, name), str), words)
        # Given the servers' names (Preferences and `tureen rules`, WP-156), the server is named; one not known is not.
        names = {SERVER['id']: 'files'}
        for effect, words in (('allow', 'Always allow look.up of the server files'),
                              ('deny', 'Never allow look.up of the server files')):
            with self.subTest(effect=effect, named=True):
                rule = {'kind': 'mcp_tool', 'effect': effect, 'tool': 'look.up', 'serverId': SERVER['id']}
                self.assertEqual(rule_words(rule, lambda name: titles.get(name, name), str, str, names.get), words)
        rule = {'kind': 'mcp_tool', 'effect': 'allow', 'tool': 'look.up', 'serverId': 'gone'}
        self.assertEqual(rule_words(rule, lambda name: name, str, str, names.get),
                         'Always allow look.up of an outside server')

    def test_a_chat_s_refusal_says_the_tool_works_in_an_agent_run(self):
        verdict = check(outside_call('never_ask', False, 'a chat'))
        self.assertEqual(verdict.reason, 'The tool files__change is from the outside MCP server files, which does not '
                                         'mark it read-only, so it may change things, which a chat does not do. Such '
                                         'tools run in an agent run, in the Agents section, not in a chat.')


# Through the executor of a real engine.

class ExecutorTests(ExecutorCase):
    """Outside tools of the server `files`, kept in the store, beside the kit's: `files__look_up` marked read-only,
    `files__change` not; called through `Owner`."""

    def open(self):
        if not hasattr(self, 'owner'):
            self.owner = Owner()
            self.look = made(self.owner, 'look.up', READ_ONLY)
            self.change = made(self.owner, 'change')
            self.kit.update({self.look.name: self.look, self.change.name: self.change})
        runtime = super().open()
        store = runtime.context.storage.db.servers
        self.owner.store = store
        if store.get(SERVER['id']) is None:
            store.add({'name': SERVER['name'], 'transport': 'stdio', 'command': 'not-run'}, server_id=SERVER['id'])
            store.keep_tool_list(SERVER['id'], {each.real_name: (each.definition, each.name) for each in (self.look, self.change)})
            store.accept(SERVER['id'], [self.look.real_name, self.change.real_name])
        return runtime

    def outcome(self, name, record=None, profile='tab'):
        """One call of `name` in a run of `record` from `profile`: ('ran', allowedBy), ('asked', the question) or
        ('refused', code)."""
        context_id = str(uuid.uuid4())
        record = record or TOOL
        self.kinds[record['kind']].script(context_id, self.asking_script([model_call(name, {'q': 'x'})]))
        engine = self.engine if profile == 'tab' else getattr(self.engine, 'inner', self.engine)
        task_id = engine.send(rec.send_params(user('Go', context_id), record), profile=profile)['id']
        if self.reach(task_id, rec.COMPLETED, rec.AUTH_REQUIRED)['status']['state'] == rec.AUTH_REQUIRED:
            (item,) = self.asked(task_id)
            self.engine.cancel_task({'id': task_id})
            self.reach(task_id, rec.CANCELED)
            return ('asked', item)
        ((_call_id, _words, metadata),) = self.results(task_id)
        if metadata['ending'] == 'ok':
            return ('ran', metadata['allowedBy'])
        return ('refused', metadata.get('code'))

    def trust(self, level, tool=None):
        store = self.db.servers
        if tool is None:
            store.update(SERVER['id'], {'trust': level})
        else:
            store.set_tool(SERVER['id'], tool, trust=level)

    def test_each_trust_level_in_a_chat_an_agent_run_and_a_window_s_tool_run(self):
        places = {'chat': {'kind': 'chat', 'target': rec.target('a41d', 'one')}, 'agent': {'kind': 'agent'},
                  'tool': None}
        for level in TRUST:
            self.trust(level)
            for marked, tool_ in ((True, self.look), (False, self.change)):
                for place, record in places.items():
                    with self.subTest(trust=level, read_only=marked, place=place):
                        got = self.outcome(tool_.name, record)
                        if place == 'chat' and not marked:
                            self.assertEqual(got, ('refused', CHAT))
                        elif level == 'never_ask' or level == 'ask_writes' and marked:
                            self.assertEqual(got, ('ran', BY_TRUST))
                        else:
                            self.assertEqual((got[0], got[1]['metadata'][ev.TUREEN]['risk']),
                                             ('asked', NETWORK if marked else WRITE))

    def test_a_command_s_run_is_asked_by_the_level_and_refused_with_nobody_to_answer(self):
        self.trust('ask_writes')
        self.assertEqual(self.outcome(self.look.name, {'kind': 'agent'}, 'cli'), ('ran', BY_TRUST))
        self.assertEqual(self.outcome(self.change.name, {'kind': 'agent'}, 'cli'), ('refused', NOBODY))
        self.trust('never_ask')
        self.assertEqual(self.outcome(self.change.name, {'kind': 'agent'}, 'cli'), ('ran', BY_TRUST))

    def test_the_level_is_read_live_and_a_tool_s_own_wins_over_its_server_s(self):
        self.assertEqual(self.db.servers.get(SERVER['id'])['trust'], 'ask')  # a new server asks every call
        self.assertEqual(self.outcome(self.look.name)[0], 'asked')
        self.trust('never_ask')
        self.assertEqual(self.outcome(self.look.name), ('ran', BY_TRUST))
        self.trust('ask', 'look.up')  # the tool's own, by its name on the server
        self.assertEqual(self.outcome(self.look.name)[0], 'asked')
        self.assertEqual(self.outcome(self.change.name), ('ran', BY_TRUST))  # the server's still
        self.trust('ask')
        self.trust('never_ask', 'change')
        self.assertEqual(self.outcome(self.change.name), ('ran', BY_TRUST))
        self.db.servers.clear_tool(SERVER['id'], 'change')
        self.assertEqual(self.outcome(self.change.name)[0], 'asked')
        # Read as each call is checked: a change between two calls of one run bites at the second.
        self.db.servers.clear_tool(SERVER['id'], 'look.up')
        task_id = self.run_script([[self.calling([model_call(self.look.name, {'q': 'one'})])],
                                   [self.resuming(), self.calling([model_call(self.look.name, {'q': 'two'})])],
                                   [self.resuming()]], state=rec.AUTH_REQUIRED)
        self.trust('never_ask')
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        # The first, answered once the level no longer asks, is let through by the level as a setting would; the
        # answer is kept beside it. The second is not asked.
        self.assertEqual([(metadata['allowedBy'], metadata.get('answer')) for _c, _w, metadata in self.results(task_id)],
                         [(BY_TRUST, 'allow_once'), (BY_TRUST, None)])

    def test_the_question_names_the_tool_and_its_server_and_says_it_comes_from_outside(self):
        task_id = self.run_script(self.asking_script([model_call(self.change.name, {'q': 'x'})]),
                                  state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        self.assertEqual(item['message'], 'Allow change of the outside server files to run? This tool comes from '
                                          'outside Tureen.')
        facts = item['metadata'][ev.TUREEN]
        self.assertEqual({key: facts[key] for key in ('tool', 'risk', 'serverId', 'server', 'serverTool')},
                         {'tool': 'files__change', 'risk': WRITE, 'serverId': SERVER['id'], 'server': 'files',
                          'serverTool': 'change'})
        self.assertEqual([option['optionId'] for option in facts['options']], list(PLAIN))
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.owner.calls, [])

    def test_always_writes_an_mcp_tool_rule_the_next_call_matches_and_s21_removes(self):
        task_id = self.run_script(self.asking_script([model_call(self.look.name, {'q': 'x'})]),
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.rule_rows(), [{'kind': 'mcp_tool', 'effect': 'allow', 'profile': '', 'tool': 'look.up',
                                             'host_id': None, 'model': None, 'server_id': SERVER['id'],
                                             'prefix': None, 'site': None, 'added_by': 'approval',
                                             'added_ref': task_id, 'added_profile': 'tab'}])
        (rule,) = self.db.rules.rules()
        self.assertEqual(self.outcome(self.look.name), ('ran', BY_RULE))
        self.assertIsNotNone(self.db.rules.get(rule['id'])['last_used_at'])
        self.assertEqual(self.outcome(self.change.name)[0], 'asked')  # another tool of the server is not covered
        # Another tool of Tureen's own with the same name is not covered either.
        self.assertEqual(self.db.rules.matching('tab', tool='look.up'), [])
        # S21: the server's command changed, it is another program; its rules go with it.
        _row, reset = self.db.servers.update(SERVER['id'], {'command': 'not-run-either'})
        self.assertTrue(reset)
        self.assertEqual(self.db.rules.rules(), [])
        self.assertEqual(self.outcome(self.look.name)[0], 'asked')

    def test_never_writes_a_deny_rule_that_beats_never_ask(self):
        task_id = self.run_script(self.asking_script([model_call(self.change.name, {'q': 'x'})]),
                                  state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'reject_always')
        self.reach(task_id, rec.COMPLETED)
        (rule,) = self.db.rules.rules()
        self.assertEqual((rule['kind'], rule['effect'], rule['tool'], rule['server_id']),
                         ('mcp_tool', 'deny', 'change', SERVER['id']))
        self.trust('never_ask')
        self.trust('never_ask', 'change')
        self.assertEqual(self.outcome(self.change.name), ('refused', DENY))
        self.assertEqual(self.owner.calls, [])

    def test_allow_for_this_run_covers_the_tool_s_later_calls_in_the_run(self):
        later = [model_call(self.change.name, {'q': 'two'}), model_call(self.look.name, {'q': 'three'})]
        task_id = self.run_script([[self.calling([model_call(self.change.name, {'q': 'one'})])],
                                   [self.resuming(), self.calling(later)], [self.resuming()]],
                                  state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        self.assertIn(ALLOW_RUN, [option['optionId'] for option in item['metadata'][ev.TUREEN]['options']])
        self.respond(task_id, 'allow_run')
        until(lambda: len(self.rounds) == 3, message='The second reply was not settled')
        self.reach(task_id, rec.AUTH_REQUIRED)
        covered, = self.rounds[2].settled
        self.assertEqual((covered.name, covered.metadata['allowedBy']), (self.change.name, 'answer'))
        (asked,) = self.asked(task_id)  # another tool is asked about
        self.assertEqual(asked['metadata'][ev.TUREEN]['tool'], self.look.name)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.owner.calls, ['change', 'change'])
        self.assertEqual(self.rule_rows(), [])

    def test_an_outside_client_s_run_reaches_no_outside_tool(self):
        self.trust('never_ask')
        for name in (self.look.name, self.change.name):
            with self.subTest(name=name):
                (settled,), stored, _items = self.one([model_call(name, {'q': 'x'})], profile='mcp')
                self.assertEqual((settled.ending, settled.code), ('refused', SWITCHED_OFF))
        self.assertEqual(self.owner.calls, [])


# Typed calls of the real `tool` run kind, against the scripted server.

class TypedTests(OutsideCase):
    def test_a_typed_call_runs_unasked_at_every_level_and_a_window_s_tool_run_is_asked_by_it(self):
        server_id, record = self.add()
        for level in TRUST:
            self.engine.update_server({'id': server_id, 'trust': level})
            for name, marked in (('scripted__echo', True), ('scripted__change', False)):
                with self.subTest(trust=level, name=name):
                    task = self.ran(name, {'q': 'hi'}, profile='cli')
                    self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], BY_TYPED)
                    task = self.call(name, {'q': 'hi'})  # a window's tool run: not typed
                    if level == 'never_ask' or level == 'ask_writes' and marked:
                        self.reach(task['id'], rec.COMPLETED)
                        self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], BY_TRUST)
                    else:
                        self.reach(task['id'], rec.AUTH_REQUIRED)
                        self.respond(task['id'], 'reject_once')
                        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.called(record).count('change'), len(TRUST) + 1)  # each typed, and never_ask's

if __name__ == '__main__':
    unittest.main()
