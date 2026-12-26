"""A cache kept for an hour, on Anthropic (WP-350): the type's markers, all of a request's or none; what a reply wrote for
an hour; the host's switch in the store, the upgrade that adds it, the calls and the settings file; and an agent's run,
which goes to its end by the switch as it was when it began, where a chat and a summary keep five minutes. No GTK."""
import contextlib
import json
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import patch

from src import chat_run, database
from src.agent import request
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.providers import LOCAL_SERVER, PROVIDERS, OllamaProvider, anthropic
from src.providers.anthropic import CACHED, CACHED_HOUR, AnthropicProvider, mark_history
from src.providers.registry import ProviderRegistry
from src.records import METRIC_KEYS, ModelTarget
from src.search_reader import SCHEMA_VERSION
from test_agent_loop import AgentCase
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_agent_summary import SummaryCase
from test_anthropic import (BY_ID, HAIKU, KEPT_USAGE, TOOLS, USER, Keys, Loopback, block, carried_history, delta, end,
                            error_body, said, start, stop)
from test_chat_run import answering, call, done, piece
from test_settings_import import ImportCase
from test_upgrade import UpgradeCase

SYSTEM = {'role': 'system', 'content': 'Be brief.'}
CARRY_REFUSED = (400, error_body('invalid_request_error', 'messages.1.content.0: Invalid `signature` in `thinking` block.'))
# An hour's writing, of the shape measured: the flat count is the sum of the two.
HOUR_USAGE = {'input_tokens': 2, 'cache_creation_input_tokens': 3779, 'cache_read_input_tokens': 0,
              'cache_creation': {'ephemeral_5m_input_tokens': 0, 'ephemeral_1h_input_tokens': 3779}, 'output_tokens': 4}
HOUR = 'prompt_eval_cache_write_hour_count'
WRITTEN = 'prompt_eval_cache_write_count'


def markers(value):
    """Every cache marker in a request, wherever it is."""
    if isinstance(value, dict):
        return [found for key, item in value.items()
                for found in ([item] if key == 'cache_control' else markers(item))]
    return [found for item in value for found in markers(item)] if isinstance(value, list) else []


def calls(name, **arguments):
    """The stream of a reply that calls one tool."""
    return [start(HOUR_USAGE), block(0, type='tool_use', id=f'toolu_{name}', name=name, input={}),
            delta(0, type='input_json_delta', partial_json=json.dumps(arguments)), stop(0)] + end('tool_use')


class TypeTests(Loopback):
    def ask(self, messages, on=True, **kwargs):
        provider = AnthropicProvider(self.url, 'host', 'reference', credentials=Keys(), cache_hour=on)
        return list(provider.chat(HAIKU, messages, **kwargs))[-1]

    def bodies(self):
        return [received[2] for received in self.server.received if received[1] == '/v1/messages']

    def test_every_marker_holds_the_hour_where_the_switch_is_on_and_the_request_is_an_agent_s_turn(self):
        for messages, tools in (([SYSTEM] + USER, TOOLS), (USER, TOOLS), (USER, None)):
            with self.subTest(messages=len(messages), tools=bool(tools)):
                del self.server.received[:]
                self.ask(messages, tools=tools, agent_turn=True)
                self.ask(messages, tools=tools)
                self.ask(messages, on=False, tools=tools, agent_turn=True)
                self.ask(messages, on=False, tools=tools)
                hour, *others = self.bodies()
                self.assertEqual(markers(hour), [{'type': 'ephemeral', 'ttl': '1h'}] * (2 if tools else 1))
                # The three others are the same bytes, and the hour's differ from them by its markers alone.
                self.assertEqual(len({json.dumps(body) for body in others}), 1)
                self.assertEqual(markers(others[0]), [{'type': 'ephemeral'}] * (2 if tools else 1))
                self.assertEqual(json.dumps(hour).replace(json.dumps(CACHED_HOUR), json.dumps(CACHED)),
                                 json.dumps(others[0]))

    def test_the_history_s_marker_is_five_minutes_unless_said(self):
        sent = [{'role': 'user', 'content': 'Hi'}]
        mark_history(sent)
        self.assertEqual(markers(sent), [{'type': 'ephemeral'}])

    def test_a_request_sent_again_without_what_it_carried_keeps_the_hour(self):
        self.server.replies = [CARRY_REFUSED]
        self.ask([SYSTEM] + carried_history(), tools=TOOLS, thinking='high', agent_turn=True)
        first, second = self.bodies()
        self.assertNotEqual(first['messages'], second['messages'])
        self.assertEqual((markers(first), markers(second)), ([CACHED_HOUR] * 2, [CACHED_HOUR] * 2))

    def test_a_paused_reply_goes_on_with_the_hour_and_its_figures_are_summed(self):
        self.server.replies = [(200, said(reason='pause_turn', usage=HOUR_USAGE)), (200, said(usage=HOUR_USAGE))]
        last = self.ask([SYSTEM] + USER, agent_turn=True)
        self.assertEqual([markers(body) for body in self.bodies()], [[CACHED_HOUR] * 2] * 2)
        self.assertEqual((last[WRITTEN], last[HOUR]), (7558, 7558))

    def test_what_was_written_for_an_hour_is_a_figure_only_where_there_was_any(self):
        self.assertIn(HOUR, METRIC_KEYS)
        self.server.lines = said(usage=HOUR_USAGE)
        last = self.ask(USER, agent_turn=True)
        self.assertEqual((last['prompt_eval_count'], last[WRITTEN], last[HOUR]), (3781, 3779, 3779))
        # It is a part of what was written, and changes nothing of the usage.
        usage = chat_run.usage_of('anthropic', HAIKU, last)
        self.assertEqual(usage, chat_run.usage_of('anthropic', HAIKU, {k: v for k, v in last.items() if k != HOUR}))
        self.assertNotIn(HOUR, anthropic.counts(KEPT_USAGE, 0, 0))
        for odd in (None, 5, {}, {'ephemeral_1h_input_tokens': True}, {'ephemeral_1h_input_tokens': -1}):
            with self.subTest(odd=odd):
                self.assertNotIn(HOUR, anthropic.counts(dict(KEPT_USAGE, cache_creation=odd), 0, 0))

    def test_anthropic_s_own_type_alone_can_and_the_switch_missing_is_off(self):
        self.assertEqual([kind for kind, cls in PROVIDERS.items() if cls.capabilities.cache_hour], ['anthropic'])
        self.assertEqual(AnthropicProvider.__subclasses__(), [])
        host = {'provider': 'anthropic', 'hostname': self.url, 'id': 'h', 'credential_id': 'c'}
        registry = ProviderRegistry(None, Keys())
        self.assertIs(registry.connection(host).cache_hour, False)
        self.assertIs(registry.connection(dict(host, cache_hour=True)).cache_hour, True)
        self.assertIs(AnthropicProvider(self.url).cache_hour, False)


class StoreTests(UpgradeCase):
    def test_a_host_added_keeps_five_minutes_until_that_is_switched_on(self):
        db = self.open()
        db.hosts.add_host('h1', 'Claude', 'https://api.anthropic.com', False, 'anthropic')
        self.assertIs(db.hosts.get_host('h1')['cache_hour'], False)
        self.assertTrue(db.settings.set_cache_hour('h1', True))
        self.assertFalse(db.settings.set_cache_hour('h1', True))
        self.assertIs(db.hosts.get_host('h1')['cache_hour'], True)
        with self.assertRaises(KeyError):
            db.settings.set_cache_hour('gone', True)
        with self.assertRaises(ValueError):
            db.settings.set_cache_hour('h1', 1)

    def test_a_database_at_47_is_backed_up_and_its_hosts_come_out_off(self):
        at = database.MIGRATIONS.index(database.migrate_engine) + 1
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:at]):
            old = DatabaseManager(str(self.path))
            old.hosts.add_host('h1', 'Claude', 'https://api.anthropic.com', False, 'anthropic')
            old.settings.set_refusal_fallback('h1', False)
            old.close()
        self.assertEqual(self.version(self.path), 47)
        db = self.open()
        self.assertEqual((self.version(self.path), db.upgraded_from, db.removed_old_sessions), (SCHEMA_VERSION, 47, False))
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', db.backup_path)
        with contextlib.closing(sqlite3.connect(db.backup_path)) as backup:
            self.assertNotIn('cache_hour', [row[1] for row in backup.execute('PRAGMA table_info(hosts)')])
        host = db.hosts.get_host('h1')
        self.assertEqual((host['name'], host['refusal_fallback'], host['cache_hour']), ('Claude', False, False))


class CallTests(ImportCase):
    def test_the_calls_take_it_give_it_and_it_reaches_the_provider(self):
        plain = self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        given = self.engine.add_host({'name': 'Set', 'url': 'http://127.0.0.1:9', 'provider': 'ollama', 'cacheHour': True})
        self.assertEqual((plain['cacheHour'], given['cacheHour']), (False, True))
        self.assertIs(plain['capabilities']['cache_hour'], False)
        kind, = [kind for kind in self.engine.list_hosts()['types'] if kind['provider'] == 'anthropic']
        self.assertIs(kind['capabilities']['cache_hour'], True)
        changed = self.engine.update_host({'id': plain['id'], 'cacheHour': True})
        self.assertEqual((changed['cacheHour'], changed['refusalFallback']), (True, True))
        self.assertIs(self.engine.get_host({'id': plain['id']})['cacheHour'], True)
        self.assertIs(self.engine.update_host({'id': plain['id'], 'name': 'Desk 2'})['cacheHour'], True)
        self.assertIs(self.runtime.context.connection(self.db.hosts.get_host(plain['id'])).cache_hour, True)
        for value in (None, 1, 'yes'):
            with self.subTest(value=value), self.assertRaises(InvalidParamsError):
                self.engine.update_host({'id': plain['id'], 'cacheHour': value})

    def test_a_settings_file_carries_it_and_one_without_it_leaves_it_or_adds_a_host_with_it_off(self):
        ids = self.base()
        document = self.document()
        entry = next(host for host in document['hosts'] if host['name'] == 'Plain')
        self.assertIs(entry['cacheHour'], False)
        entry['cacheHour'] = True
        made = self.imported(document)
        change, = made['waiting']
        self.assertEqual((change['now'], change['becomes']), ({'cacheHour': False}, {'cacheHour': True}))
        self.confirmed(made['importId'], [change['id']])
        self.assertIs(self.engine.get_host({'id': ids['Plain']})['cacheHour'], True)
        document = self.document()
        self.assertIs(next(host for host in document['hosts'] if host['name'] == 'Plain')['cacheHour'], True)
        for host in document['hosts']:
            del host['cacheHour']
        self.assertEqual(self.imported(document)['waiting'], [])
        self.assertIs(self.engine.get_host({'id': ids['Plain']})['cacheHour'], True)
        new = {'provider': 'lmstudio', 'shortName': None, 'url': 'http://127.0.0.1:8', 'isDefault': False, 'paid': False}
        document['hosts'] += [dict(new, name='Silent'), dict(new, name='Said', cacheHour=True)]
        made = self.imported(document)
        self.confirmed(made['importId'], [change['id'] for change in made['waiting']])
        found = {host['name']: host['cacheHour'] for host in self.engine.list_hosts()['hosts']}
        self.assertEqual((found['Silent'], found['Said']), (False, True))


class RunTests(AgentCase):
    """Runs and chats on a host of Anthropic's own type, its requests as they are sent."""
    HOST = 'f0a2'
    TARGET = rec.target(HOST, HAIKU)

    def setUp(self):
        Loopback.setUp(self)
        super().setUp()

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(self.HOST) is None:
            self.db.hosts.add_host(self.HOST, 'Claude', self.url, False, provider='anthropic')
        catalog = patch.object(runtime.context.services.catalog, 'models',
                               side_effect=lambda connection, cancel=None, refresh=False: [
                                   (HAIKU, anthropic.describe(BY_ID[HAIKU]))])
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def switch(self, on):
        self.db.settings.set_cache_hour(self.HOST, on)

    def replies(self, *replies):
        self.server.replies += [(200, lines) for lines in replies]

    def go(self, *replies, tools=('kit_read', 'kit_network'), **fields):
        self.replies(*replies)
        return self.run_agent(target=self.TARGET, tools=list(tools), **fields)

    def marks(self):
        return [markers(received[2]) for received in self.server.received if received[1] == '/v1/messages']

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']

    def test_every_marker_of_a_run_holds_the_hour_and_none_of_a_chat_does(self):
        self.switch(True)
        task = self.go(calls('kit_read', key='a'), calls('kit_read', key='b'), said('Done.', usage=HOUR_USAGE))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.marks(), [[CACHED_HOUR] * 2] * 3)
        self.assertEqual(self.record(task)['cacheHourHosts'], [self.HOST])
        self.assertEqual(self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1])['metrics'][HOUR], 3779)
        del self.server.received[:]
        self.replies(calls('kit_read', key='c'), said('Yes.'))
        settings = replace(self.settings(system='Be brief.'), target=ModelTarget(self.HOST, None, HAIKU))
        chat = self.made('Why?', None, settings, tool_names=['kit_read'])
        self.assertEqual(chat['status']['state'], rec.COMPLETED)
        self.assertEqual(self.marks(), [[CACHED] * 2] * 2)
        self.assertNotIn('cacheHourHosts', self.record(chat))

    def test_with_the_switch_off_a_run_marks_and_keeps_what_it_did(self):
        task = self.go(calls('kit_read', key='a'), said('Done.'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.marks(), [[CACHED] * 2] * 2)
        self.assertNotIn('cacheHourHosts', self.record(task))

    def test_a_run_that_waits_goes_on_as_it_began_whatever_the_switch_says_by_then_and_after_a_restart(self):
        for began in (False, True):
            with self.subTest(began=began):
                del self.server.received[:]
                marker = CACHED_HOUR if began else CACHED
                self.switch(began)
                task = self.go(calls('kit_network', url='https://example.org'))
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.switch(not began)
                self.replies(calls('kit_network', url='https://example.com'))
                task = self.respond(task['id'], 'allow_once')
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.restart()
                self.replies(said('Done.'))
                task = self.respond(task['id'], 'allow_once')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.marks(), [[marker] * 2] * 3)
                # The next run goes by the switch as it is.
                self.go(said('Done.'))
                self.assertEqual(self.marks()[-1], [CACHED if began else CACHED_HOUR] * 2)

    def test_a_client_may_not_say_it(self):
        for kind in ('agent', 'recipe'):
            with self.subTest(kind=kind), self.assertRaisesRegex(rec.InvalidRequest, 'the daemon writes'):
                rec.check_request({'kind': kind, 'cacheHourHosts': [self.HOST]})


class Hours:
    """The scripted host as one of a type that may keep its cache an hour, its switch on; `turns` holds, for each
    request, whether the provider's switch was on and whether the request was said to be an agent's turn."""

    def setUp(self):
        self.turns = []
        able = patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, cache_hour=True))
        able.start()
        self.addCleanup(able.stop)
        super().setUp()
        self.db.settings.set_cache_hour('a41d', True)

    def answer(self, host=None, **kwargs):
        self.turns.append((host.cache_hour, kwargs.get('agent_turn')))
        return super().answer(host, **kwargs)


class ChildTests(Hours, SubagentCase):
    def test_a_sub_agent_s_turns_ask_for_it_as_its_run_s_do_though_the_switch_went_off(self):
        def spawning(kwargs):
            self.db.settings.set_cache_hour('a41d', False)
            yield from (piece(calls=[spawn('Look.', name='a')]), done())
        self.child('Look.', answering(piece('Seen.'), done()))
        self.script += [spawning, answering(piece(calls=[wait('a')]), done()), answering(piece('Done.'), done())]
        task = self.sent(request.send_params('Do it.', rec.target('a41d', 'one'), tools=ON))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.asked['Look.']), 1)
        self.assertEqual(self.turns, [(True, True)] * 4)


class SummaryTests(Hours, SummaryCase):
    def test_a_summary_made_in_such_a_run_does_not_ask_for_it(self):
        task, _fourth = self.filled([piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([bool(sent['tools']) for sent in self.calls[self.first:]], [True, True, True, False, True])
        self.assertEqual([turn for _on, turn in self.turns[self.first:]], [True, True, True, None, True])


class RecipeTests(Hours, AgentCase):
    leave_out = ('chat', 'agent', 'recipe')

    def test_a_prompt_recipe_s_run_asks_for_it(self):
        self.script.append(answering(piece('Summed.'), done()))
        played = self.sent(request.recipe_params(document={
            'format': 1, 'name': 'Asked', 'prompt': 'Sum it up.',
            'roles': {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}}))
        self.assertEqual(self.reach(played['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.turns, [(True, True)])
        self.assertEqual(self.db.runs.get_run(played['id'])['request']['cacheHourHosts'], ['a41d'])


class OtherTypeTests(AgentCase):
    def test_a_type_that_cannot_is_never_handed_the_word(self):
        self.db.settings.set_cache_hour('a41d', True)
        self.run_agent([piece('Looking.', calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse([sent for sent in self.calls if 'agent_turn' in sent])


if __name__ == '__main__':
    unittest.main()
