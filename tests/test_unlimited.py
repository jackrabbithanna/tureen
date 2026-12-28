"""A run with no limit of turns, tool calls or a chat's rounds (step 14, WP-325), without widgets: None is no limit at
every layer and nothing else is; a long run is never asked, a run that repeats itself is still stopped, an outside
client is not stopped at the 51st call; and a recipe or an agent from elsewhere may not bring it. And the defaults of
the limits as they suit larger models (WP-327): a value set, by hand or by a saved agent or a recipe, is not theirs."""
import copy
import unittest
import uuid
from types import SimpleNamespace

from src import settings_changes, settings_file
from src.chat_run import _round_limit
from src.cli import agents
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import RecipeRefusedError
from src.import_words import details
from src.settings_policy import (CHAT_TOOL_ROUNDS, COST_BUDGET, DEFAULT_HOST_SEARCHES, HOST_SEARCHES, MAX_MINUTES,
                                 MAX_TOOL_CALLS, MAX_TURNS, RUNNING_COMMANDS, UNLIMITED, unstopped, unstopped_words)
from src.settings_registry import default_registry
from src.settings_descriptors import LAYERS
from src.settings_store import LooserValue
from src.tools import host_search, policy
from src.tools.executor import PARALLEL, Executor
from test_agent_loop import AgentCase
from test_chat_run import LoopCase, answering, call, done, piece
from test_mcp_server import McpCase
from test_recipe_calls import PROMPT, RecipeCase
from test_recipe_run import RecipeCase as RecipeRunCase
from test_recipe_run import prompted
from test_saved_agent import AGENT, Fixture, changed
from tool_kit import LIMITS

# A run well past the defaults, 50 turns and 100 calls, and an outside client's 50; not 200 turns, as a run's
# time grows with the square of its turns (two calls a turn: 40 turns 3 s, 80 turns 12 s, 120 turns 27 s).
LONG_TURNS, LONG_CALLS = 80, 200


def reading(keys, text=''):
    """A reply that reads each key of the kit's."""
    return [piece(text, calls=[call('kit_read', key=str(key)) for key in keys]), done()]


class PolicyTests(unittest.TestCase):
    """What the check and the readers make of each value a limit might have."""

    # Neither a number nor None: never read as no limit, but as the default.
    ODD = ('', False, 'many', float('nan'), [])

    def test_none_alone_is_no_limit_and_0_allows_no_call(self):
        def left(settings, made=0, profile='tab'):
            context = SimpleNamespace(settings=settings, profile=profile)
            reader = SimpleNamespace(_read=lambda _context: SimpleNamespace(raised_calls=0, made=made))
            reader.call_limit = lambda context: Executor.call_limit(reader, context)  # type: ignore[arg-type]
            return reader.call_limit(context), Executor.calls_left(reader, context)  # type: ignore[arg-type]
        self.assertEqual(left({MAX_TOOL_CALLS: None}, 1000), (None, None))
        self.assertEqual(left({MAX_TOOL_CALLS: 0}), (0, 0))
        self.assertEqual(left({}, 3), (None, None))  # the window's default (WP-410)
        self.assertEqual(left({}, 3, 'cli'), (100, 97))
        self.assertEqual(left({}, 3, 'mcp'), (50, 47))
        for odd in self.ODD:
            with self.subTest(odd=odd):
                self.assertEqual(left({MAX_TOOL_CALLS: odd}, profile='cli'), (100, 100))
                self.assertEqual(policy.limit_of({MAX_TURNS: odd}, 'cli', MAX_TURNS), 50)

    def test_the_turns_have_no_limit_with_none_alone(self):
        self.assertIsNone(policy.turn_limit({MAX_TURNS: None}, 'tab', 10 ** 6, 0))
        self.assertIsNone(policy.turn_limit({}, 'tab', 10 ** 6, 0))
        self.assertIsNone(policy.turn_limit({}, 'cli', 49, 0))
        for settings in ({}, *({MAX_TURNS: odd} for odd in self.ODD)):
            with self.subTest(settings=settings):
                reached = policy.turn_limit(settings, 'cli', 50, 0)
                self.assertEqual((reached.key, reached.value), (MAX_TURNS, 50))

    def test_a_chat_s_rounds_have_no_limit_with_none_alone(self):
        def limit(settings):
            return _round_limit(SimpleNamespace(settings=settings, profile='tab'))
        self.assertIsNone(limit({CHAT_TOOL_ROUNDS: None}))
        self.assertEqual((limit({}), limit({CHAT_TOOL_ROUNDS: 50})), (20, 50))
        for odd in (0, *self.ODD):
            with self.subTest(odd=odd):
                self.assertEqual(limit({CHAT_TOOL_ROUNDS: odd}), 20)

    def test_the_host_s_search_keeps_its_number_for_one_request(self):
        self.assertEqual(host_search.entry(None, None)['max_uses'], DEFAULT_HOST_SEARCHES)

    def warned(self, key, profile, hides, stays):
        """The rule of one place: shown while a person's empty value stands, hidden by each of `hides`, and by none of
        `stays`; never for an empty value that is Tureen's own default (WP-410)."""
        def shown(values, layer='global'):
            return unstopped(key, {name: {'value': value, 'layer': layer if name == key else 'default'}
                                   for name, value in values.items()}, profile)
        empty = {key: None, COST_BUDGET: None}
        for other in stays:
            self.assertTrue(shown({**empty, **other}), other)
        empty[MAX_MINUTES] = None
        for layer in LAYERS:
            self.assertEqual(shown(empty, layer), layer not in ('default', 'profile_default'), layer)
        for other in ({key: 0}, {key: 5}, *hides):
            self.assertFalse(shown({**empty, **other}), other)
        self.assertFalse(shown({key: None}))  # the budget not known yet
        self.assertFalse(unstopped(key, {}, profile))

    def test_a_run_s_limit_warns_with_neither_a_budget_nor_a_time_limit(self):
        for key in (MAX_TURNS, MAX_TOOL_CALLS):
            with self.subTest(key=key):
                self.warned(key, None, [{COST_BUDGET: 2.5}, {COST_BUDGET: 0}, {MAX_MINUTES: 30}], [])
                self.assertFalse(unstopped(key, {name: {'value': None, 'layer': 'global'}
                                                 for name in (key, COST_BUDGET)}))  # the time limit not known yet
                self.assertEqual(unstopped_words(key), (
                    'Neither a cost budget nor a run time limit is set. With no limit here, a run ends only by its '
                    'answer, another limit, the rules for stuck runs or Stop. A cost budget counts nothing on a host '
                    'that gives no price.'))
        self.assertFalse(unstopped(COST_BUDGET, {name: {'value': None, 'layer': 'global'}
                                                 for name in (COST_BUDGET, MAX_MINUTES)}))

    def test_a_chat_s_rounds_warn_with_no_budget_whatever_the_time_limit(self):
        self.warned(CHAT_TOOL_ROUNDS, None, [{COST_BUDGET: 2.5}, {COST_BUDGET: 0}], [{}, {MAX_MINUTES: 30}])
        self.assertEqual(unstopped_words(CHAT_TOOL_ROUNDS), (
            'No cost budget is set. With no limit here, a chat’s turn ends only by its answer, Maximum tool calls or '
            'Stop. A cost budget counts nothing on a host that gives no price.'))

    def test_an_outside_client_s_calls_warn_with_no_budget_whatever_the_time_limit(self):
        self.warned(MAX_TOOL_CALLS, 'mcp', [{COST_BUDGET: 2.5}, {COST_BUDGET: 0}], [{}, {MAX_MINUTES: 30}])
        self.assertEqual(unstopped_words(MAX_TOOL_CALLS, 'mcp'), (
            'No cost budget is set. With no limit here, nothing stops an outside program’s calls. A cost budget counts '
            'nothing on a host that gives no price.'))


class LayerTests(Fixture):
    """How each layer holds an explicit empty, apart from not set there."""

    def test_an_empty_limit_is_told_from_one_not_set_at_every_layer(self):
        own = {MAX_TOOL_CALLS: 50}
        for key in (MAX_TURNS, MAX_TOOL_CALLS):  # the window's default is no limit itself, and told from one set (WP-410)
            self.assertEqual(tuple(self.settings.resolve(key, 'agent')), (None, 'default'))
        for key, default in ((MAX_TURNS, 50), (MAX_TOOL_CALLS, 100), (CHAT_TOOL_ROUNDS, 20)):
            with self.subTest(key=key):
                empty = {'overrides': {key: None}}
                resolve = self.settings.resolve
                self.assertEqual(tuple(resolve(key, 'cli')), (default, 'default' if key == CHAT_TOOL_ROUNDS else 'profile_default'))
                self.assertEqual(tuple(resolve(key, 'cli', session=empty)), (None, 'session'))
                self.assertTrue(self.settings.set(key, None))
                self.assertEqual(tuple(resolve(key, 'cli')), (None, 'global'))
                # For every profile, an outside client's too, as a number set there is.
                self.assertEqual(tuple(resolve(key, 'mcp')), (None, 'global'))
                self.assertEqual([row['value'] for row in self.settings.rows(key)], [None])
                self.assertEqual(self.settings.resolve_all('cli')[key], {'value': None, 'layer': 'global'})
                # A session's number is its own over it; a recipe's lowers it, and one that says none changes nothing.
                self.assertEqual(resolve(key, 'cli', session={'overrides': {key: 5}}).value, 5)
                self.assertEqual(tuple(resolve(key, 'cli', recipe={'overrides': {key: 3}})), (3, 'recipe'))
                self.assertIsNone(resolve(key, 'cli', recipe=empty).value)
                self.assertTrue(self.settings.clear(key))
                self.assertEqual(resolve(key, 'cli').value, default)
                self.settings.set(key, None, 'mcp')
                self.assertEqual(tuple(resolve(key, 'mcp')), (None, 'profile'))
                self.assertEqual(resolve(key, 'cli').value, default)
                self.settings.clear(key, 'mcp')
                self.assertEqual(resolve(key, 'mcp').value, own.get(key, default))
                for layer in ('recipe', 'request'):
                    with self.assertRaises(LooserValue):
                        resolve(key, 'cli', **{layer: empty})

    def test_a_person_s_agent_carries_it_and_one_from_elsewhere_may_not_bring_it(self):
        for key in UNLIMITED:
            with self.subTest(key=key):
                document = changed(AGENT, settings={key: None})
                self.assertEqual(self.found(document), [])
                self.assertEqual(self.found(document, imported=True), [
                    {'field': f'settings.{key}', 'message': f'settings.{key}: {key} can only be made stricter here.'}])
                kept, _created = self.db.agents.put(document)
                self.assertEqual(self.db.agents.get(kept['id'])['document']['settings'], {key: None})
                self.db.agents.delete(kept['id'])
                # Refused where one of the two profiles its runs may have has a number; taken where neither has.
                self.settings.set(key, None, 'agent')
                self.assertEqual(len(self.found(document, imported=True)), 1)
                self.settings.set(key, None, 'cli')
                self.assertEqual(self.found(document, imported=True), [])

    def test_an_agent_from_elsewhere_may_only_lower_a_limit_new_on_the_tab(self):
        # WP-328: the agent tab has rows for them, so a saved agent carries them.
        for key, lower, higher in ((HOST_SEARCHES, 2, 6), (RUNNING_COMMANDS, 1, 5)):
            with self.subTest(key=key):
                self.assertEqual(self.found(changed(AGENT, settings={key: higher})), [])
                self.assertEqual(self.found(changed(AGENT, settings={key: higher}), imported=True), [
                    {'field': f'settings.{key}', 'message': f'settings.{key}: {key} can only be made stricter here.'}])
                self.assertEqual(self.found(changed(AGENT, settings={key: lower}), imported=True), [])

    def test_the_settings_file_holds_null_and_an_import_of_it_waits(self):
        registry = default_registry()
        self.settings.set(MAX_TURNS, None)
        row, = self.settings.rows(MAX_TURNS)
        made = settings_file.setting(row, registry.get(MAX_TURNS), {})
        self.assertEqual(made, {'key': MAX_TURNS, 'profile': '', 'value': None})
        apply: list = []
        here = SimpleNamespace(settings={}, hosts={})
        change = settings_changes._setting(here, registry, 0, made, apply)  # type: ignore[arg-type]
        self.assertEqual((change.kind, change.becomes, apply), ('setting', {'value': None}, []))
        self.assertEqual(change.given, {'key': MAX_TURNS, 'profile': '', 'value': None})
        said = details({'kind': 'setting', 'action': change.action, 'named': change.named, 'now': None,
                        'becomes': change.becomes}, registry)
        self.assertEqual(said[0], 'Unlimited, was Unlimited')


class DefaultTests(Fixture):
    """The four defaults of WP-327, two of them no limit in the window (WP-410), and who has a value of their own."""
    DEFAULTS = {MAX_TURNS: None, MAX_TOOL_CALLS: None, PARALLEL: 4, CHAT_TOOL_ROUNDS: 20}
    OWN = {(MAX_TURNS, 'cli'): 50, (MAX_TOOL_CALLS, 'cli'): 100, (MAX_TURNS, 'mcp'): 50, (MAX_TOOL_CALLS, 'mcp'): 50}
    BEFORE = {MAX_TURNS: 12, MAX_TOOL_CALLS: 20, PARALLEL: 2, CHAT_TOOL_ROUNDS: 8}

    def test_with_nothing_set_each_profile_has_the_defaults_and_a_terminal_and_an_outside_client_their_own_limits(self):
        for key, default in self.DEFAULTS.items():
            for profile in ('tab', 'agent', 'cli', 'mcp'):
                own = self.OWN.get((key, profile))
                with self.subTest(key=key, profile=profile):
                    self.assertEqual(tuple(self.settings.resolve(key, profile)),
                                     (own, 'profile_default') if own else (default, 'default'))

    def test_a_value_set_stays_also_the_default_it_was(self):
        for key, before in self.BEFORE.items():
            self.settings.set(key, before)
        self.settings.set(MAX_TOOL_CALLS, 50, 'mcp')
        self.db.close()
        self.db = DatabaseManager(self.path)  # opened again, as after an upgrade: no row is written anew
        self.addCleanup(self.db.close)
        for key, before in self.BEFORE.items():
            with self.subTest(key=key):
                self.assertEqual(tuple(self.db.settings.resolve(key, 'agent')), (before, 'global'))
        self.assertEqual(tuple(self.db.settings.resolve(MAX_TOOL_CALLS, 'mcp')), (50, 'profile'))


class NamedLimitTests(RecipeRunCase):
    """A saved agent and a recipe that name the turns run with them, and one that names none with the default."""

    def test_a_saved_agent_s_and_a_recipe_s_own_turns_are_the_run_s(self):
        for number, settings, expected in ((1, {MAX_TURNS: 12}, 12), (2, None, 50)):
            with self.subTest(settings=settings):
                kept = self.engine.put_agent({'document': {'format': 1, 'name': f'Reader {number}',
                                                           **({'settings': settings} if settings else {})}})['agent']
                given = agents.laid(None, self.engine.get_agent({'id': kept['id']})).session
                self.script += [answering(piece('Done.'), done())]
                task = self.sent(rec.send_params(
                    rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')],
                                metadata=rec.start_metadata(session_settings=given)),
                    rec.request_record('agent', target=rec.target('a41d', 'one'))))
                self.ran(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING), expected)
                self.script += [answering(piece('Done.'), done())]
                self.ran(self.play(prompted('Look.', roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}},
                                            **({'settings': settings} if settings else {}))), expected)

    def ran(self, task, turns):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(self.record(task['id'])['settings'][MAX_TURNS]['value'], turns)


class RunTests(AgentCase):
    def unlimited(self):
        self.db.settings.set(MAX_TURNS, None)
        self.db.settings.set(MAX_TOOL_CALLS, None)

    def test_a_run_far_past_the_defaults_is_asked_nothing_and_ends_by_its_answer(self):
        self.unlimited()
        # The last turn answers; the others call three tools and two in turn.
        turns, number = [], 0
        for turn in range(LONG_TURNS - 1):
            count = 3 if turn % 2 == 0 else 2
            turns.append(reading(range(number, number + count)))
            number += count
        turns[0] = reading(['first', *range(3), 'last'])  # two more
        number += 2
        self.assertGreaterEqual(number, LONG_CALLS)
        self.long = True
        task = self.run_agent(*turns, [piece('Read them all.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Read them all.')])
        self.assertEqual((len(self.calls), len(self.kit['kit_read'].calls)), (LONG_TURNS, number))
        figures = self.ours(self.closing(task['id']))
        self.assertIsNone(figures.get('limit'))
        self.assertIsNone(figures.get('stuck'))

    def reach(self, task_id, *states):
        """The long run has more than one run's wait."""
        for _more in range(5 if getattr(self, 'long', False) else 0):
            try:
                return super().reach(task_id, *states)
            except AssertionError:
                pass
        return super().reach(task_id, *states)

    def test_a_run_that_repeats_itself_is_stopped_whatever_the_limits(self):
        self.unlimited()
        task = self.run_agent(*[reading(['a'], 'Again.')] * 8)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNotNone(self.ours(self.closing(task['id'])).get('stuck'))
        self.assertLess(len(self.calls), 8)

    def test_0_calls_still_allows_none_with_the_turns_unlimited(self):
        self.db.settings.set(MAX_TURNS, None)
        self.db.settings.set(MAX_TOOL_CALLS, 0)
        task = self.run_agent(reading(['a'], 'Reading.'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': MAX_TOOL_CALLS, 'value': 0})
        self.assertEqual(self.kit['kit_read'].calls, [])


class ChatTests(LoopCase):
    def test_a_chat_with_no_limit_of_rounds_goes_on_to_the_calls_limit_and_with_neither_to_its_answer(self):
        self.db.settings.set(CHAT_TOOL_ROUNDS, None)
        self.db.settings.set(MAX_TOOL_CALLS, 9)
        rounds = [reading([number]) for number in range(10)]
        task = self.turn(*rounds)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], self.ours(item)['limit']['key']), (ev.LIMIT, MAX_TOOL_CALLS))
        self.db.settings.set(MAX_TOOL_CALLS, None)
        task = self.turn(*[reading([number]) for number in range(100, 125)], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNone(self.ours(self.closing(task['id'])).get('limit'))
        self.assertEqual(len(self.kit['kit_read'].calls), 9 + 25)


class OutsideClientTests(McpCase):
    def test_an_outside_client_with_no_limit_is_not_stopped_at_the_51st_call(self):
        self.db.settings.set(MAX_TOOL_CALLS, None, profile='mcp')
        client = self.client()
        for number in range(53):
            self.assertFalse(client.tool('kit_read', {'key': str(number)})['result']['isError'], number)
        self.assertEqual(len(self.kit['kit_read'].calls), 53)


class ImportedRecipeTests(RecipeCase):
    def test_an_imported_recipe_that_says_unlimited_is_refused_in_words_where_there_is_a_limit(self):
        for key in (MAX_TURNS, MAX_TOOL_CALLS):  # none by the window's default, so it loosens nothing (WP-410)
            document = dict(copy.deepcopy(PROMPT), settings={key: None})
            self.assertEqual(self.call('import_recipe', {'document': document, 'dryRun': True})['findings'], [])
            self.db.settings.set(key, LIMITS[key])
        for key in UNLIMITED:
            with self.subTest(key=key):
                document = dict(copy.deepcopy(PROMPT), settings={key: None})
                finding = {'field': f'settings.{key}',
                           'message': f'settings.{key}: {key} can only be made stricter here.'}
                self.assertEqual(self.call('import_recipe', {'document': document, 'dryRun': True})['findings'],
                                 [finding])
                self.assertEqual(self.call('import_recipe', {'document': document})['findings'], [finding])
                with self.assertRaises(RecipeRefusedError):
                    self.engine.put_recipe({'document': document})
        self.assertEqual(self.call('list_recipes'), {'recipes': []})


if __name__ == '__main__':
    unittest.main()
