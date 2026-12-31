"""A tool of an outside MCP server a person trusts as read-only in chats (step 24, WP-463), headless: the one decision
(`tools.types.chat_use`) over each thing a definition may say; the choice as the store keeps it, bound to one accepted
definition and gone at its first change; the window's call (`servers/trustTool`), what it refuses and with which code; and
the choice at work, against the scripted server (`mcp_server_script.py`) with three tools it says nothing of, one it says is
not read-only and one it marks: in a chat at each asking level, sent directly and found by `find_tools`, refused once it is
taken back, also while an approval waits and after a restart; with `tureen chat --tool`; and in an agent's run, a typed call
and an outside client's, where nothing changes.

Every server ends by itself at its script's `life`; the tests end their connections and look at the end that no process of
theirs is left."""
import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_cli_chat
import test_mcp_agent_runs
import test_mcp_runs
import test_mcp_servers
from engine_kind import until
from mcp_client import SECOND
from src import mcp_import, tool_run
from src.agent import plan as plans
from src.agent.request import recipe_params
from src.called import CALL
from src.chat_run import ChatKind
from src.cli import statuses
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, ServerNotFoundError, ToolTrustRefusedError
from src.engine.artifacts import read_whole
from src.mcp import client
from src.mcp_servers import INELIGIBLE, STALE, UNAVAILABLE, ServerNotFound, TrustRefused
from src.settings_policy import MAX_TOOL_CALLS, PLAN_FIRST
from src.settings_registry import MCP_MAX_TOOLS
from src.tools import finding, policy, switched_off
from src.tools.types import CHAT_USES, MARKED, REFUSED, TRUSTED, UNACCEPTED, UNMARKED, WRITE, as_risk, chat_use
from test_call_tool import through
from test_chat_run import answering, done, piece
from test_cli_chat import MODEL
from test_mcp_client_forms import tool
from test_mcp_runs import WAIT, RunsCase, tearDownModule  # noqa: F401 -- no server is left running
from test_mcp_tools import script_of
from test_switched_off import Kept

SEARCH, FETCH, EXPAND, WRITER, LOOK = 'ddg__search', 'ddg__fetch', 'ddg__expand', 'ddg__writer', 'ddg__look'
TOOLS = [tool('search', 'Searches the web.'), tool('fetch', 'Fetches a page.'), tool('expand', 'Expands a link.'),
         tool('writer', 'Writes.', annotations={'readOnlyHint': False}),
         tool('look', 'Looks.', annotations={'readOnlyHint': True})]
NAMES = [each['name'] for each in TOOLS]


def scripted(record, **more):
    answer = {'result': {'content': [{'type': 'text', 'text': 'Herons, found.'}]}}
    return {**script_of(record, **more), 'tools': TOOLS, 'calls': {**{name: answer for name in NAMES}, 'fetch': {'hang': True}}}


def asks(name, **arguments):
    return {'id': 'call_1', 'function': {'name': name, 'arguments': arguments or {'q': 'herons'}}}


class DecisionTests(unittest.TestCase):
    def test_each_thing_a_definition_may_say_decides_whether_the_person_may_trust_it(self):
        rows = [({'readOnlyHint': True}, MARKED), ({'readOnlyHint': True, 'destructiveHint': True}, MARKED),
                (None, UNMARKED), ({}, UNMARKED), ({'title': 'Search', 'openWorldHint': True}, UNMARKED),
                ({'destructiveHint': False}, UNMARKED),
                *[({hint: None}, UNMARKED) for hint in ('readOnlyHint', 'destructiveHint')],
                ({'readOnlyHint': True, 'destructiveHint': None}, MARKED),
                ({'readOnlyHint': None, 'destructiveHint': True}, REFUSED),
                *[({'readOnlyHint': hint}, REFUSED) for hint in (False, 'true', 1, [], {})],
                *[({'destructiveHint': hint}, REFUSED) for hint in (True, 'false', 0)],
                ({'readOnlyHint': False, 'destructiveHint': False}, REFUSED),
                *[(annotations, REFUSED) for annotations in ([], '', 'readOnlyHint', True, False, 0)]]
        for annotations, use in rows:
            definition = tool('search', **({} if annotations is None else {'annotations': annotations}))
            with self.subTest(annotations=annotations):
                self.assertIn(use, CHAT_USES)
                self.assertEqual(chat_use(definition, 'f', 'f', None), use)
                # The person's word supplies what is missing, and overrides nothing that is said.
                self.assertEqual(chat_use(definition, 'f', 'f', 'f'), TRUSTED if use == UNMARKED else use)
                for accepted in (None, 'before'):
                    self.assertEqual(chat_use(definition, 'f', accepted, 'f'), UNACCEPTED)
        # A null says nothing, as in a tool's fingerprint.
        self.assertEqual([chat_use(tool('search', annotations=None), 'f', 'f', trusted) for trusted in (None, 'f')],
                         [UNMARKED, TRUSTED])
        self.assertEqual(chat_use('search', 'f', 'f', 'f'), REFUSED)
        # Trust of another definition is none, and no fingerprint at all is nothing accepted.
        self.assertEqual(chat_use(tool('search'), 'f', 'f', 'before'), UNMARKED)
        self.assertEqual(chat_use(tool('search'), None, None, None), UNACCEPTED)


class StoreTests(test_mcp_servers.StoreCase):
    def setUp(self):
        super().setUp()
        self.id = self.store.add({'name': 'ddg', 'transport': 'stdio', 'command': 'ddg-server'})['id']
        self.read()
        self.store.accept(self.id, NAMES)

    def read(self, **changed):
        """The server's list read again, the tools of `changed` as given there."""
        listed = {each['name']: dict(each, **changed.get(each['name'], {})) for each in TOOLS}
        self.store.keep_tool_list(self.id, {name: (each, client.fingerprint(each)) for name, each in listed.items()})

    def uses(self):
        return {kept['tool'] for kept in self.store.tool_list(self.id) if kept['trusted'] is not None}

    def trust(self, name='search', trusted=True, fingerprint=None):
        self.store.trust_for_chats(self.id, name, fingerprint or self.store.kept_tool(self.id, name)['fingerprint'], trusted)

    def code(self, **given):
        with self.assertRaises(TrustRefused) as refused:
            self.trust(**given)
        self.assertTrue(str(refused.exception))
        return refused.exception.code

    def test_it_is_kept_by_the_same_list_read_again_and_by_a_restart_and_is_one_tool_s(self):
        self.assertEqual(self.uses(), set())
        self.trust()
        self.read()
        self.assertEqual(self.uses(), {'search'})
        self.db.close()
        self.db = self.open()
        self.store = self.db.servers
        self.assertEqual(self.uses(), {'search'})
        self.store.accept(self.id, NAMES)  # Accept All: it neither takes the choice nor makes one
        self.store.set_tool(self.id, 'fetch', True, 'never_ask')
        self.store.update(self.id, {'trust': 'never_ask'})
        self.assertEqual(self.uses(), {'search'})
        self.trust(trusted=False)
        self.assertEqual(self.uses(), set())

    def test_the_first_change_takes_it_and_the_old_definition_come_back_does_not_give_it_back(self):
        for changed in ({'description': 'Searches more.'}, {'annotations': {'title': 'Search'}},
                        {'annotations': {'readOnlyHint': True}}):
            with self.subTest(changed=changed):
                self.trust()
                self.read(search=changed)
                self.assertEqual(self.uses(), set())
                self.read()  # as it was, and as it was accepted
                kept = self.store.kept_tool(self.id, 'search')
                self.assertEqual((kept['mark'], kept['trusted']), (None, None))
        # Accepted as it now is, it is to be trusted anew.
        self.trust()
        self.read(search={'description': 'Searches more.'})
        self.store.accept(self.id, ['search'])
        self.assertEqual(self.uses(), set())
        self.trust()
        self.assertEqual(self.uses(), {'search'})

    def test_it_goes_with_the_tool_the_server_and_another_program(self):
        self.trust()
        kept = {each['name']: (each, client.fingerprint(each)) for each in TOOLS}
        self.store.keep_tool_list(self.id, {name: one for name, one in kept.items() if name != 'search'})
        self.read()
        self.assertEqual(self.store.kept_tool(self.id, 'search')['trusted'], None)
        self.store.accept(self.id, ['search'])
        self.trust()
        self.store.update(self.id, {'command': 'another-server'})
        self.assertEqual(self.store.tool_list(self.id), [])
        self.read()
        self.store.accept(self.id, NAMES)
        self.assertEqual(self.uses(), set())
        self.trust()
        self.store.remove(self.id)
        self.id = self.store.add({'name': 'ddg', 'transport': 'stdio', 'command': 'ddg-server'})['id']
        self.read()
        self.store.accept(self.id, NAMES)
        self.assertEqual(self.uses(), set())

    def test_what_cannot_be_trusted_is_refused_with_its_code_and_to_take_it_back_never_is(self):
        self.assertEqual(self.code(name='writer'), INELIGIBLE)
        self.assertEqual(self.code(name='look'), INELIGIBLE)
        self.assertEqual(self.code(name='gone', fingerprint='f'), UNAVAILABLE)
        self.assertEqual(self.code(fingerprint='of another page'), STALE)
        old = self.store.kept_tool(self.id, 'search')['fingerprint']
        self.read(search={'description': 'Searches more.'})
        # Changed and not accepted: neither what was accepted nor what is now there.
        self.assertEqual((self.code(fingerprint=old), self.code()), (STALE, STALE))
        self.store.keep_tool_list(self.id, {'new': (tool('new'), 'n')})
        self.assertEqual(self.code(name='new'), UNAVAILABLE)  # never accepted
        self.read()
        self.store.accept(self.id, NAMES)
        self.store.leave_out(self.id, 'search', 'unfit')
        self.assertEqual(self.code(), UNAVAILABLE)
        self.read()
        for name in ('search', 'fetch'):
            self.trust(name)
        self.store.set_tool(self.id, 'search', False)
        self.assertEqual(self.code(), UNAVAILABLE)
        self.trust(trusted=False)
        self.store.update(self.id, {'is_enabled': False})
        self.assertEqual(self.code(name='expand'), UNAVAILABLE)
        self.trust('fetch', trusted=False, fingerprint='of another page')
        self.trust('gone', trusted=False, fingerprint='f')
        self.assertEqual(self.uses(), set())
        with self.assertRaises(ServerNotFound):
            self.store.trust_for_chats('gone', 'search', 'f', False)


class TrustCase(RunsCase):
    """The server `ddg` of the scripted program, never asking unless a test says so, its five tools accepted."""

    def setUp(self):
        made = patch.object(test_mcp_runs, 'script_of', scripted)
        made.start()
        self.addCleanup(made.stop)
        super().setUp()
        self.server_id = self.add('ddg', NAMES)

    def record(self, name='search'):
        return next(each for each in self.engine.get_server({'id': self.server_id})['tools'] if each['name'] == name)

    def trust(self, name='search', trusted=True):
        return self.engine.trust_server_tool({'id': self.server_id, 'tool': name, 'fingerprint': self.record(name)['fingerprint'],
                                              'trusted': trusted})

    def level(self, trust):
        self.engine.update_server({'id': self.server_id, 'trust': trust})

    def asked_of(self, *made, names=(SEARCH,), **more):
        """A chat's turn whose model makes the calls `made`, a reply each, and answers."""
        return self.turn(*[[piece(calls=[each]), done()] for each in made], [piece('Done.'), done()], names=names, **more)

    def lists(self, **changed):
        """The server's list read with the tools of `changed` as given there, as when its connection reads it."""
        made = {each['name']: dict(each, **changed.get(each['name'], {})) for each in TOOLS}
        self._keep(self.server_id, {name: (each, client.fingerprint(each)) for name, each in made.items()})

    def options(self, task):
        item, = self.closing(task['id'])['outcome']['interrupts']
        return [option['optionId'] for option in item['metadata'][ev.TUREEN]['options']]

    def last(self, task):
        event = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]
        return event['content'], self.ours(event)


class CallTests(TrustCase):
    def test_it_is_given_and_taken_by_the_window_alone_and_the_windows_are_told(self):
        told = []
        self.engine.listen_changes(told.append)
        self.assertEqual((self.record()['chat'], self.record()['readOnly']), (UNMARKED, False))
        self.assertEqual(self.trust(), {})
        self.assertEqual((self.record()['chat'], self.record()['readOnly']), (TRUSTED, False))
        until(lambda: 'tools/list_changed' in json.dumps(told), WAIT, 'The windows were not told')
        entry = {each['name']: each for each in self.engine.list_tools()['tools']}[SEARCH]['outside']
        self.assertEqual((entry['chat'], entry['readOnly']), (TRUSTED, False))
        del told[:]
        self.trust(trusted=False)
        self.assertEqual(self.record()['chat'], UNMARKED)
        until(lambda: 'tools/list_changed' in json.dumps(told), WAIT, 'The windows were not told')

    def test_the_refusals_have_words_and_a_code(self):
        given = {'id': self.server_id, 'tool': 'search', 'fingerprint': self.record()['fingerprint'], 'trusted': True}
        for change, code in (({'fingerprint': 'f'}, STALE), ({'tool': 'gone'}, UNAVAILABLE),
                             ({'tool': 'writer', 'fingerprint': self.record('writer')['fingerprint']}, INELIGIBLE)):
            with self.subTest(code=code), self.assertRaises(ToolTrustRefusedError) as refused:
                self.engine.trust_server_tool({**given, **change})
            self.assertEqual(refused.exception.data, {'id': self.server_id, 'code': code})
            self.assertTrue(refused.exception.message.startswith('This tool c'), refused.exception.message)
        with self.assertRaises(ServerNotFoundError):
            self.engine.trust_server_tool({**given, 'id': 'gone'})
        self.assertEqual(self.record()['chat'], UNMARKED)
        # Neither its switch nor its level is touched, and nothing is accepted.
        self.trust()
        self.assertEqual(self.db.servers.tool_switches(self.server_id), [])
        self.assertEqual((self.record()['isEnabled'], self.record()['trust']), (None, None))

    def test_neither_an_export_nor_the_settings_file_has_it(self):
        self.trust()
        mark = self.record()['fingerprint']
        server = self.engine.get_server({'id': self.server_id})
        written = mcp_import.export([server])
        file = read_whole(self.engine, self.engine.export_settings({})['artifactId'])[0].decode()
        for text in (written, file):
            self.assertIn('ddg', text)
            self.assertNotIn(mark, text)
            self.assertNotIn('trusted', text)


class ChatTests(TrustCase):
    def test_a_trusted_tool_is_offered_and_called_at_each_level_and_the_others_are_not(self):
        self.trust()
        for level, asked in (('ask', True), ('ask_writes', False), ('never_ask', False)):
            with self.subTest(level=level):
                self.level(level)
                self.script.clear()
                before = len(self.called())
                task = self.asked_of(asks(SEARCH))
                if asked:
                    self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                    item, = self.closing(task['id'])['outcome']['interrupts']
                    self.assertEqual(item['metadata'][ev.TUREEN]['risk'], 'network')
                    task = self.respond(task['id'], 'allow_once')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertIn('Herons, found.', self.last(task)[0])
                self.assertEqual(self.called()[before:], ['search'])
                self.assertEqual(self.offered(-1), [SEARCH])
        for name, words in ((FETCH, 'trust it for chats in Preferences'), (WRITER, 'so it may change things')):
            task = self.turn(names=(SEARCH, name))
            self.assertEqual(task['status']['state'], rec.REJECTED)
            self.assertIn(words, task['status']['message']['parts'][0]['text'])

    def test_a_rule_a_limit_and_a_switch_win_over_it(self):
        self.trust()
        self.db.rules.add('mcp_tool', 'deny', tool='search', server_id=self.server_id)
        self.assertEqual(self.last(self.asked_of(asks(SEARCH)))[1]['code'], policy.DENY)
        for rule in self.db.rules.rules():
            self.db.rules.remove(rule['id'])
        self.engine.set_setting({'key': MAX_TOOL_CALLS, 'value': 1})
        task = self.asked_of(asks(SEARCH), dict(asks(SEARCH), id='call_2'))
        self.assertEqual(self.called(), ['search'])  # the first alone
        question, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(question['metadata'][ev.TUREEN]['limit']['key'], MAX_TOOL_CALLS)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.engine.clear_setting({'key': MAX_TOOL_CALLS})
        self.script.clear()
        self.engine.set_server_tool({'id': self.server_id, 'tool': 'search', 'isEnabled': False, 'trust': None})
        self.assertEqual(self.turn(names=(SEARCH,))['status']['state'], rec.REJECTED)
        self.assertEqual(self.called(), ['search'])

    def test_over_the_limit_it_is_found_and_called_and_one_not_trusted_is_neither(self):
        self.trust()
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        find = {'id': 'call_0', 'function': {'name': finding.NAME, 'arguments': {'query': 'search fetch look'}}}

        def then_not(_kwargs):
            """The model's reply before its last: by then the person has taken the trust back."""
            self.trust(trusted=False)
            yield from (piece(calls=[dict(find, id='call_2')]), done())
        self.script += [answering(piece(calls=[find]), done()),
                        answering(piece(calls=[through(SEARCH, {'q': 'herons'})]), done()), then_not]
        task = self.turn([piece('Done.'), done()], names=(SEARCH, LOOK))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(0), [finding.NAME, CALL])
        first, called, second = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertIn(SEARCH, first)
        self.assertIn('Herons, found.', called)
        self.assertNotIn(SEARCH, second)
        self.assertIn(LOOK, second)
        self.assertEqual(self.called(), ['search'])

    def test_taken_back_it_is_refused_in_the_run_under_way_and_while_its_approval_waits_and_after_a_restart(self):
        self.trust()

        def taken(_kwargs):
            self.trust(trusted=False)
            yield from (piece(calls=[asks(SEARCH)]), done())
        self.script.append(taken)
        self.assertEqual(self.last(self.turn([piece('Done.'), done()], names=(SEARCH,)))[1]['code'], policy.CHAT)
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.trust()
                self.level('ask')
                self.script.clear()
                task = self.asked_of(asks(SEARCH))
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.trust(trusted=False)
                if restart:
                    self.restart()
                task = self.respond(task['id'], 'allow_once')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertNotEqual(self.last(task)[1]['ending'], 'ok')
        self.assertEqual(self.called(), [])

    def test_taken_back_once_the_call_is_allowed_it_is_not_sent(self):
        self.trust()
        outside = self.runtime.context.outside_tools
        found = self.context.tools.get(SEARCH)
        real, reached = outside._connection, []

        def connected(*args, **options):
            made = real(*args, **options)
            reached.append(made)
            if len(reached) == 2:  # the first is the start as the turn begins, the second the call's, once it is allowed
                self.trust(trusted=False)
            return made
        with patch.object(outside, '_connection', connected):
            content, _ours = self.last(self.asked_of(asks(SEARCH)))
        self.assertIn('The user no longer trusts the tool ddg__search of the MCP server ddg as read-only in chats.', content)
        self.assertEqual(self.called(), [])
        self.assertIs(self.context.tools.get(SEARCH), found)

    def test_found_and_then_taken_back_it_is_refused_through_call_tool(self):
        self.trust()
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        find = {'id': 'call_0', 'function': {'name': finding.NAME, 'arguments': {'query': 'search'}}}

        def taken(_kwargs):
            self.trust(trusted=False)
            yield from (piece(calls=[through(SEARCH, {'q': 'herons'})]), done())
        self.script += [answering(piece(calls=[find]), done()), taken]
        task = self.turn([piece('Done.'), done()], names=(SEARCH, LOOK))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        found, _refused = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertIn(SEARCH, found)
        self.assertEqual((self.last(task)[1]['ending'], self.last(task)[1]['code']), (ev.ENDED_REFUSED, policy.CHAT))
        self.assertEqual(self.called(), [])

    def test_a_question_about_it_offers_no_lasting_allow_and_one_about_a_marked_tool_does(self):
        self.trust()
        self.level('ask')
        lasting = [policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.ALLOW_ALWAYS, policy.REJECT_ONCE, policy.REJECT_ALWAYS]
        once = [option for option in lasting if option != policy.ALLOW_ALWAYS]
        for name, offered in ((SEARCH, once), (LOOK, lasting)):
            with self.subTest(name=name):
                self.script.clear()
                task = self.asked_of(asks(name), names=(name,))
                self.assertEqual(self.options(task), offered)
                if name == SEARCH:  # an answer not offered is not taken
                    with self.assertRaises(InvalidParamsError):
                        self.respond(task['id'], policy.ALLOW_ALWAYS)
                task = self.respond(task['id'], policy.ALLOW_RUN)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((self.called(), self.db.rules.rules()), (['search', 'look'], []))
        # "Never" lasts, and holds for agents too.
        self.script.clear()
        self.respond(self.asked_of(asks(SEARCH))['id'], policy.REJECT_ALWAYS)
        rule, = self.db.rules.rules()
        self.assertEqual((rule['kind'], rule['effect'], rule['tool']), ('mcp_tool', 'deny', 'search'))

    def test_a_lasting_allow_answered_on_an_older_card_runs_the_call_and_reaches_no_agent(self):
        self.trust()
        self.level('ask')
        with patch.object(policy, 'lasting_allow', lambda _kind, _tool: True):
            task = self.asked_of(asks(SEARCH))
        self.assertIn(policy.ALLOW_ALWAYS, self.options(task))
        task = self.respond(task['id'], policy.ALLOW_ALWAYS)
        self.assertEqual((task['status']['state'], self.last(task)[1]['ending']), (rec.COMPLETED, 'ok'))
        self.assertEqual((self.called(), self.db.rules.rules()), (['search'], []))
        for level in ('ask', 'ask_writes'):
            with self.subTest(level=level):
                self.level(level)
                self.script.clear()
                task = self.run_agent([piece(calls=[asks(SEARCH)]), done()], tools=[SEARCH])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.assertIn(policy.ALLOW_ALWAYS, self.options(task))  # an agent's own question is as it was
                self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.called(), ['search'])

    def test_a_marked_tool_changed_during_the_turn_is_refused_in_true_words(self):
        def changed(_kwargs):
            self.lists(look={'description': 'Looks twice.'})
            yield from (piece(calls=[asks(LOOK)]), done())
        self.script.append(changed)
        content, ours = self.last(self.turn([piece('Done.'), done()], names=(LOOK,)))
        self.assertIn('The tool ddg__look of the MCP server ddg is no longer the one the user accepted', content)
        self.assertEqual((ours['ending'], ours.get('code')), (ev.ENDED_ERROR, None))
        self.assertEqual(self.called(), [])

    def test_a_marked_tool_whose_server_is_removed_during_the_turn_is_never_said_to_be_unmarked(self):
        def removed(_kwargs):
            self.engine.remove_server({'id': self.server_id})
            yield from (piece(calls=[asks(LOOK)]), done())
        self.script.append(removed)
        # A server that is gone has no level, so its tool's call is asked about; allowed, there is no such tool.
        task = self.turn([piece('Done.'), done()], names=(LOOK,))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['metadata'][ev.TUREEN]['risk'], 'network')
        content, _ours = self.last(self.respond(task['id'], policy.ALLOW_ONCE))
        self.assertTrue(content.startswith('Unknown tool: ddg__look.'), content)
        self.assertEqual(self.called(), [])

    def test_a_marked_tool_whose_server_is_removed_as_its_call_begins_is_told_so(self):
        outside, real = self.runtime.context.outside_tools, self.runtime.context.outside_tools.call

        def call(*given):
            self.engine.remove_server({'id': self.server_id})
            return real(*given)
        with patch.object(outside, 'call', call):
            content, _ours = self.last(self.asked_of(asks(LOOK), names=(LOOK,)))
        self.assertIn('The MCP server ddg was removed, so ddg__look cannot be called.', content)
        self.assertEqual(self.called(), [])

    def test_a_trusted_tool_changed_before_its_call_or_while_its_approval_waits_is_refused(self):
        changed = {'description': 'Searches more.'}

        def late(_kwargs):
            self.lists(search=changed)
            yield from (piece(calls=[asks(SEARCH)]), done())
        self.trust()
        self.script.append(late)
        task = self.turn([piece('Done.'), done()], names=(SEARCH,))
        self.assertEqual((self.last(task)[1]['ending'], self.last(task)[1]['code']), (ev.ENDED_REFUSED, policy.CHAT))
        self.assertIsNone(self.db.servers.kept_tool(self.server_id, 'search')['trusted'])
        self.lists()
        self.trust()
        self.level('ask')
        self.script.clear()
        task = self.asked_of(asks(SEARCH))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.lists(search=changed)
        task = self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotEqual(self.last(task)[1]['ending'], 'ok')
        self.assertIsNone(self.db.servers.kept_tool(self.server_id, 'search')['trusted'])
        self.assertEqual(self.called(), [])

    def test_a_turn_that_begins_as_a_marked_tool_is_no_longer_accepted_is_told_so(self):
        found = self.context.tools.get(LOOK)
        self.lists(look={'description': 'Looks twice.'})
        with patch.object(self.context.tools, 'get', lambda name: found if name == LOOK else None), \
                patch.object(self.context.tools, 'listed', lambda *_given: [LOOK]):
            words = ChatKind.refuse(SimpleNamespace(app=self.context), {'toolNames': [LOOK]}, {})
        self.assertEqual(words, 'The outside tool ddg__look is not accepted: it is new or changed, and waits to be looked at '
                                'in Preferences.')

    def test_what_the_model_is_told_is_off_counts_what_a_chat_may_choose(self):
        def off():
            tools = SimpleNamespace(names=lambda: [])
            return [each['off'] for each in switched_off.counted(self.context, tools, chat=True)]
        self.assertEqual(off(), [1])
        self.trust()
        self.assertEqual(off(), [2])


@contextmanager
def classes(name):
    """The class the policy's check is given of each call of the tool `name`, meanwhile."""
    found, real = [], policy.check

    def check(call):
        if call.tool.name == name:
            found.append(as_risk(call.risk).risk_class)
        return real(call)
    with patch.object(policy, 'check', check):
        yield found


class OtherKindTests(TrustCase):
    """Nothing changes where the run is no chat."""

    def test_a_recipe_s_step_and_a_run_that_plans_first_give_it_the_class_of_a_write(self):
        self.level('ask_writes')
        document = {'format': 1, 'name': 'Look it up', 'steps': [{'tool': SEARCH, 'args': {'q': 'herons'}}]}
        for trusted in (False, True):
            self.trust(trusted=trusted)
            with self.subTest(run='recipe', trusted=trusted), classes(SEARCH) as found:
                task = self.sent(recipe_params(document=document, session_settings={'request': {'tools': [SEARCH]}}))
                self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.AUTH_REQUIRED)
                self.assertEqual(set(found), {WRITE})
                self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], rec.CANCELED)
            with self.subTest(run='planning', trusted=trusted), classes(SEARCH) as found:
                self.db.settings.set(PLAN_FIRST, True)
                self.script.clear()
                task = self.run_agent([piece(calls=[asks(SEARCH)]), done()], [piece('Done.'), done()],
                                      tools=[SEARCH, plans.NAME])
                self.assertEqual(set(found), {WRITE})
                self.assertEqual((self.last(task)[1]['ending'], self.last(task)[1]['code']),
                                 (ev.ENDED_REFUSED, policy.PLANNING))
                self.db.settings.set(PLAN_FIRST, False)
        self.assertEqual(self.called(), [])

    def test_an_agent_s_run_asks_about_it_as_a_write_whether_trusted_or_not(self):
        self.level('ask_writes')
        for trusted in (False, True):
            with self.subTest(trusted=trusted):
                self.trust(trusted=trusted)
                self.script.clear()
                task = self.run_agent([piece(calls=[asks(SEARCH)]), done()], tools=[SEARCH])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.assertEqual(self.asked(task['id'])['metadata'][ev.TUREEN]['risk'], 'write')
                self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.called(), [])

    def test_an_agent_s_call_under_way_goes_on_as_the_trust_changes(self):
        self.script += [answering(piece(calls=[asks(FETCH)]), done())]
        task = self.sent(test_mcp_runs.send_params('Do it.', test_mcp_runs.TARGET, tools=[FETCH]))
        until(lambda: self.called() == ['fetch'], WAIT, 'The call did not reach the server')
        found = self.context.tools.get(FETCH)
        for trusted in (True, False):
            self.trust('fetch', trusted)
            self.assertIs(self.context.tools.get(FETCH), found)
        self.assertEqual(self.state(task['id']), rec.WORKING)
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_RESULT), [])
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)

    def test_a_typed_call_and_an_outside_client_s_are_as_they_were(self):
        for trusted in (False, True):
            with self.subTest(trusted=trusted):
                self.trust(trusted=trusted)
                self.level('ask')
                before = len(self.called())
                with classes(SEARCH) as found:
                    task = self.sent(tool_run.send_params(SEARCH, {'q': 'x'}), 'cli')
                    self.reach(task['id'], rec.COMPLETED)
                self.assertEqual((self.called()[before:], set(found)), (['search'], {WRITE}))
                with classes(SEARCH) as found:
                    task = self.sent(tool_run.send_params(SEARCH, {'q': 'x'}), 'mcp')
                    self.assertEqual(self.reach(task['id'], rec.FAILED)['status']['state'], rec.FAILED)
                self.assertEqual(set(found), {WRITE})
                self.assertEqual(len(self.called()), before + 1)


class ClientRunTests(Kept, test_mcp_agent_runs.Case):
    FORM = SECOND

    def test_a_saved_agent_s_run_for_an_outside_client_gives_it_the_class_of_a_write(self):
        server_id = self.serve('ddg', TOOLS[0], trust='ask_writes')
        self.allow(self.agent(tools=[SEARCH]))
        client_, states = self.client(), []
        for trusted in (False, True):
            self.engine.write(lambda: self.db.servers.trust_for_chats(server_id, 'search', 'ddg-search', trusted))
            self.assertEqual(self.db.servers.kept_tool(server_id, 'search')['trusted'], 'ddg-search' if trusted else None)
            with self.subTest(trusted=trusted), classes(SEARCH) as found, \
                    patch.object(test_mcp_agent_runs.agent_runs, 'WAIT_SECONDS', 0.05):
                self.script[:] = [answering(piece(calls=[asks(SEARCH)]), done()), answering(piece('Done.'), done())]
                run_id = self.run_it(client_)['structuredContent']['runId']
                task = self.reach(run_id, *rec.TERMINAL, *rec.WAITING)
                self.assertEqual(set(found), {WRITE})
                states.append((task['status']['state'], self.ended(run_id)))
                if task['status']['state'] in rec.WAITING:
                    self.engine.cancel_task({'id': run_id})
                    self.reach(run_id, rec.CANCELED)
        self.assertEqual(states[0], states[1])
        self.assertNotEqual(states[0], (rec.COMPLETED, []))


class Answering:
    """Stands in for the daemon's connections: each server running, each call answered."""
    sign_ins = SimpleNamespace(state=lambda _row: None, forget=lambda _id: None)

    def __init__(self):
        self.calls: list = []

    def state(self, _server_id):
        return (client.CONNECTED, None)

    def start_seconds(self):
        return 30.0

    def connection(self, _row):
        return self

    def tools(self, seconds=None):
        return {}

    def call(self, _method, params, _seconds, **_more):
        self.calls.append(params['name'])
        return {'content': [{'type': 'text', 'text': 'Herons, found.'}]}

    def end(self, *_args, **_more):
        pass


class CommandTests(test_cli_chat.Case):
    """`tureen chat --tool`, over the socket as a command."""

    @classmethod
    def setUpClass(cls):
        test_cli_chat.setUpModule()
        cls.addClassCleanup(test_cli_chat.tearDownModule)
        super().setUpClass()

    def test_a_command_s_chat_uses_a_trusted_tool_and_is_refused_another_and_cannot_grant_it(self):
        store, outside = self.db.servers, self.runtime.context.outside_tools
        servers = Answering()
        outside.attach(servers)
        self.addCleanup(outside.attach, None)
        server_id = self.engine.write(lambda: store.add({'name': 'ddg', 'transport': 'stdio', 'command': 'absent-program',
                                                         'trust': 'ask_writes'}))['id']
        self.engine.write(lambda: store.keep_tool_list(server_id, {each['name']: (each, client.fingerprint(each)) for each in TOOLS}))
        self.engine.write(lambda: store.accept(server_id, NAMES))
        self.engine.write(lambda: store.trust_for_chats(server_id, 'search', client.fingerprint(TOOLS[0]), True))
        outside.refresh(server_id)
        with self.assertRaises(ClientNotPermittedError):
            self.command_client.trust_server_tool({'id': server_id, 'tool': 'fetch', 'fingerprint': client.fingerprint(TOOLS[1]),
                                                   'trusted': True})
        self.replies([piece(calls=[asks(SEARCH)]), done()], [piece('Found.'), done()])
        status, out, err = self.tureen('chat', *MODEL, '--tool', SEARCH, 'Look it up.')
        self.assertEqual((status, out, err), (statuses.OK, 'Found.\n', ''))
        self.assertEqual(servers.calls, ['search'])
        status, out, err = self.tureen('chat', *MODEL, '--tool', FETCH, 'Look it up.')
        self.assertNotEqual(status, statuses.OK)
        self.assertEqual(out, '')
        self.assertIn('trust it for chats in Preferences', err)
        self.assertEqual(servers.calls, ['search'])


if __name__ == '__main__':
    unittest.main()
