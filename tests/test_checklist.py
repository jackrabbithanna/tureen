"""RA2's checklist of what "moved onto the engine" means, walked for every kind of run the runtime registers.

Each point a kind does not meet is in `EXCEPTIONS`, with why; a test fails as much when a listed exception is met
as when an unlisted point fails, so closing one forces the table to be updated. Points proved by a type's own
tests are not proved again here (the paper walk names those tests).
"""
import ast
import inspect
import json
import re
import unittest
import uuid
from pathlib import Path

import test_agent_loop as agent_tests
import test_architecture as architecture
import test_chat_run as chat_tests
import test_comparison_run as comparison_tests
import test_decision_run as decision_tests
import test_generate_run as generate_tests
import test_image_run as image_tests
import test_model_conversation_run as conversation_tests
import test_recipe_run as recipe_tests
import test_tool_run as tool_tests
from src import chat_run, comparison, decision_run, generate_run, image_run, model_conversation, tool_run
from src.agent import loop as agent_loop
from src.agent import request as agent_request
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.engine.run import RunKind
from src.engine.schema import validate_event
from src.runtime import APP_KINDS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'

# (kind, point) -> why the point is not met, and what closes it.
EXCEPTIONS = {
    ('generate', 8): 'Does not apply (the user, 2026-11-29): a single response is Ollama\'s own endpoint, so it stays '
                     'a tab\'s kind; `generate_text` makes a chat turn (`chat_run.request_from_arguments`).',
    ('tool', 3): 'Not yet (WP-65): no view draws a tool session; the history lists none, and the window opens no tab '
                 'for one. Step 3\'s `tureen tools call` prints one and step 5\'s MCP server answers with one; the '
                 'package that first draws one from its events names its modules in VIEWS.',
    ('agent', 8): 'Does not apply (WP-100): no tool starts an agent. A window\'s tab sends the record '
                  '(`agent.loop.send_params`), and step 4\'s `tureen run` (WP-111) a command\'s.',
    ('recipe', 8): 'Does not apply (WP-114): no tool starts a recipe. The window (WP-115) and `tureen recipe` '
                   '(WP-116) send the record (`agent.request.recipe_params`).',
}

# The events Tureen emits (engine-protocol.md, "Events Tureen emits"). CUSTOM is allowed there but none is defined.
SHARED = frozenset({
    'RUN_STARTED', 'RUN_FINISHED', 'RUN_ERROR', 'STEP_STARTED', 'STEP_FINISHED',
    'TEXT_MESSAGE_START', 'TEXT_MESSAGE_CONTENT', 'TEXT_MESSAGE_END',
    'REASONING_START', 'REASONING_MESSAGE_START', 'REASONING_MESSAGE_CONTENT', 'REASONING_MESSAGE_END', 'REASONING_END',
    'REASONING_ENCRYPTED_VALUE', 'TOOL_CALL_START', 'TOOL_CALL_ARGS', 'TOOL_CALL_END', 'TOOL_CALL_RESULT',
    'SUBAGENT_STARTED', 'SUBAGENT_FINISHED', 'SUBAGENT_ERROR', 'ACTIVITY_SNAPSHOT', 'ACTIVITY_DELTA', 'CUSTOM'})

# The tables of the database as built (storage-schema.md): the run store's, which hold a run and its steps...
RUN_STORE = frozenset({'plan_documents', 'sessions', 'runs', 'run_events', 'run_changes', 'artifacts', 'messages', 'message_artifacts',
                       'title_search', 'message_search', 'drafts', 'draft_artifacts',
                       'file_changes'})  # what a run's `write` and `edit` changed, with its run (step 7)
# ...the settings tables, the tables outside the design (hosts, knowledge and collections; a vector table is made
# for each index), and the first-start warning owed since the upgrade.
OTHER_TABLES = frozenset({
    'settings', 'allowed_models', 'roles', 'approval_rules', 'agent_folders', 'agent_folder_binds', 'mcp_servers',
    'mcp_server_tools', 'model_settings', 'recipes', 'agents', 'skills', 'mcp_server_tool_list',
    'hosts', 'knowledge_documents', 'embedding_configs', 'knowledge_indexes', 'knowledge_chunks', 'knowledge_media',
    'knowledge_collections', 'knowledge_collection_documents', 'knowledge_web_sources',
    'removed_sessions_notice'})
# What SQLite makes for itself and for the full-text tables.
INTERNAL = re.compile(r'^(sqlite_.*|(title_search|message_search)_(data|idx|content|docsize|config))$')

# The path before the engine (0.21.0), from git: the controllers and what they ran on...
OLD_CLASSES = ('DecisionController', 'ImageController', 'ComparisonController', 'ModelConversationController',
               'ChatController', 'RequestRunner', 'StreamDelivery', 'ChatStrategy', 'GenerationStrategy',
               'RequestState', 'DecisionRequest', 'ImageRequest')
OLD_MODULES = ('chat_controller', 'request_runner', 'session')
# ...and what a view defined for its controller to call: the chat controller's calls on its view, and the
# `started`, `chunk` and `finished` the decision, image and conversation views handed theirs.
OLD_CALLBACKS = ('generation_started', 'generation_prepared', 'request_finished', 'request_changed',
                 'retrieval_started', 'retrieval_ended', 'retrieval_failed', 'history_loading', 'older_loaded',
                 'message_saved', 'title_changed', 'tools_changed', 'options_saved', 'context_estimated',
                 'attachments_pending', '_started', '_chunk', '_finished')
# The modules of each kind's tab.
VIEWS = {
    'decision': ('widgets/decision_view.py', 'widgets/decision_form.py', 'widgets/decision_answers.py',
                 'widgets/decision_images.py'),
    'image': ('widgets/image_view.py', 'widgets/image_results.py', 'widgets/image_settings.py'),
    'comparison': ('widgets/comparison_view.py',),
    'conversation': ('widgets/model_conversation_view.py', 'widgets/timeline.py'),
    'chat': ('widgets/chat_view.py', 'widgets/timeline.py', 'widgets/approval_card.py', 'tab.py'),
    'generate': ('widgets/chat_view.py', 'widgets/timeline.py', 'widgets/approval_card.py', 'tab.py'),
    'tool': (),  # none yet: see EXCEPTIONS
    'agent': ('widgets/agent_view.py', 'widgets/timeline.py', 'widgets/approval_card.py'),
    # A recipe's run is a run of an agent's session, drawn by the agent's views.
    'recipe': ('widgets/agent_view.py', 'widgets/timeline.py', 'widgets/approval_card.py'),
    # A compact between an agent's session's runs is a run of that session, drawn by the agent's views.
    'compact': ('widgets/agent_view.py', 'widgets/timeline.py'),
}
# What the run store reads of a run: its row, its log and the rows derived from it.
RUN_READS = frozenset({'get_run', 'read_events', 'read_session', 'read_changes', 'context_details', 'context_messages',
                       'runs_in_state', 'list_runs', 'used_ids', 'known_messages', 'current_turns'})


def excepted(test, kind, point, problems):
    """Fail unless `kind` fails `point` (has `problems`) exactly when EXCEPTIONS says so."""
    listed = (kind, point) in EXCEPTIONS
    if problems and not listed:
        test.fail(f'{kind} does not meet point {point}: {problems}')
    if listed and not problems:
        test.fail(f'{kind} now meets point {point}: take it out of EXCEPTIONS')


def module_file(cls):
    return Path(inspect.getsourcefile(cls)).resolve()


def _file(parts):
    base = SRC.joinpath(*parts)
    return next((path for path in (base.with_suffix('.py'), base / '__init__.py') if path.is_file()), None)


def src_imports(path):
    """(file, line) of each module of `src` that `path` imports, at its top or inside a function."""
    package = path.relative_to(SRC).parent.parts
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                parts = list(package[:len(package) - node.level + 1]) + (node.module.split('.') if node.module else [])
            elif (node.module or '').split('.')[0] == 'src':
                parts = node.module.split('.')[1:]
            else:
                continue
            for named in [parts] + [parts + [alias.name] for alias in node.names]:
                found = _file(named) if named else None
                if found is not None:
                    yield found, node.lineno
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split('.')[0] == 'src' and _file(alias.name.split('.')[1:]):
                    yield _file(alias.name.split('.')[1:]), node.lineno


def closure(start):
    """Every module of `src` that `start` reaches by its imports, each with the chain that reaches it."""
    chains = {start: [start.relative_to(SRC).as_posix()]}
    todo = [start]
    while todo:
        path = todo.pop()
        for found, line in src_imports(path):
            if found not in chains and found != SRC / '__init__.py':
                chains[found] = chains[path][:-1] + [f'{chains[path][-1]}:{line}', found.relative_to(SRC).as_posix()]
                todo.append(found)
    return chains


def storage_reads():
    """The methods of `ChatStorage` that read a run's row, log or derived rows from the run store."""
    tree = ast.parse((SRC / 'storage.py').read_text())
    storage, = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'ChatStorage']
    reads = set()
    for method in storage.body:
        if isinstance(method, ast.FunctionDef):
            for node in ast.walk(method):
                if (isinstance(node, ast.Attribute) and node.attr in RUN_READS and ast.unparse(node.value) == 'self.db.runs'):
                    reads.add(method.name)
    return reads


class Walk:
    """One kind's run through the engine with its provider replaced: a record made from a tool's plain arguments
    (`from_tool`; None where no tool makes one, and then `plain`, what its tab sends), sent as JSON."""
    kind = ''

    def from_tool(self):
        return None

    def plain(self):
        raise NotImplementedError

    def params(self):
        return self.from_tool() or self.plain()

    def ran(self):
        """The task, run to its end from params that have crossed JSON, the engine's calls made as JSON too."""
        params = self.params()
        wired = json.loads(json.dumps(params, ensure_ascii=False, allow_nan=False))
        self.assertEqual(wired, params)
        self.assertEqual(rec.check_request(rec.read_send(wired).request)['kind'], self.kind)
        self.engine.round_trip = True
        task = self.engine.send(wired)
        return self.reach(task['id'], *rec.TERMINAL)

    def test_point_1_2_8_a_plain_record_from_a_tool_crosses_json_and_runs(self):
        excepted(self, self.kind, 8, [] if self.from_tool() is not None else ['no tool makes its record'])
        task = self.ran()
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        self.assertEqual(self.db.runs.get_run(task['id'])['kind'], self.kind)

    def test_point_2_a_malformed_record_is_refused_by_the_engine(self):
        params = self.params()
        record = params['metadata'][rec.EXT]
        broken = [({**record, 'colour': 'blue'}, 'colour'), ({**record, 'settings': {}}, 'settings'),
                  ({**record, 'kind': 'unheard'}, 'kind')]
        broken += [({key: value for key, value in record.items() if key != required}, required)
                   for required in rec.KINDS[self.kind][1]]
        for made, field in broken:
            # As a client that checks nothing would send it.
            sent = dict(params, message=dict(params['message'], messageId=str(uuid.uuid4())), metadata={rec.EXT: made})
            with self.subTest(field=field):
                with self.assertRaises(InvalidParamsError) as raised:
                    self.engine.send(json.loads(json.dumps(sent)))
                self.assertEqual(raised.exception.code, -32602)
                self.assertIn(field, raised.exception.message)
        self.assertEqual(self.db.runs.list_runs()[1], 0)

    def test_point_3_the_run_stores_only_the_shared_events(self):
        task = self.ran()
        stored = [event for _sequence, event in self.stored(task['id'])]
        self.assertTrue(stored)
        problems = []
        for event in stored:
            validate_event(event)
            if event['type'] not in SHARED or event['type'] == ev.CUSTOM:
                problems.append(event['type'])
            if event['type'] in ev.PASSING:
                problems.append(f"{event['type']} stored")
        self.assertEqual(problems, [])

    def test_point_4_rows_go_only_to_the_run_store(self):
        def counts():
            with self.db.connections.connection() as conn:
                names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                return {name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names}
        before = counts()
        self.assertEqual(self.ran()['status']['state'], rec.COMPLETED)
        after = counts()
        self.assertEqual({name for name in after if not INTERNAL.match(name)}, RUN_STORE | OTHER_TABLES)
        grown = {name for name in after if after[name] != before.get(name) and not INTERNAL.match(name)}
        self.assertTrue(grown >= {'sessions', 'runs', 'run_events', 'run_changes'}, grown)
        self.assertEqual(grown - RUN_STORE, set())


class DecisionWalk(Walk, decision_tests.DecisionCase):
    kind = 'decision'

    def from_tool(self):
        return decision_run.request_from_decide({'state': 'Owls hoot.', 'questions': {'billing': {'type': 'noul'}}},
                                                ('a41d', 'seeing'))


class ImageWalk(Walk, image_tests.ImageCase):
    kind = 'image'

    def from_tool(self):
        return image_run.request_from_generate_image({'prompt': 'Owls hoot.'}, ('a41d', 'painter'))


class ComparisonWalk(Walk, comparison_tests.ComparisonCase):
    kind = 'comparison'

    def from_tool(self):
        return comparison.request_from_arguments({'prompt': 'Name a blue flower.', 'targets': [
            {'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'}]})


class ConversationWalk(Walk, conversation_tests.ConversationCase):
    kind = 'conversation'

    def from_tool(self):
        return model_conversation.request_from_arguments({'prompt': 'Discuss the best season.', 'rounds': 1, 'participants': [
            {'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'}]})


class ChatWalk(Walk, chat_tests.ChatCase):
    kind = 'chat'

    def from_tool(self):
        return chat_run.request_from_arguments({'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}})


class GenerateWalk(Walk, generate_tests.GenerateCase):
    kind = 'generate'

    def plain(self):
        return generate_run.send_params(self.settings(), 'Describe a lantern.')


class ToolWalk(Walk, tool_tests.ToolCase):
    kind = 'tool'

    def from_tool(self):
        # The record is the call itself: what step 3's command and step 5's MCP server send.
        return tool_run.send_params('kit_read', {'key': 'a'})


class AgentWalk(Walk, agent_tests.AgentCase):
    kind = 'agent'

    def plain(self):
        return agent_loop.send_params('Describe a lantern.', rec.target('a41d', 'one'))


class RecipeWalk(Walk, recipe_tests.RecipeCase):
    kind = 'recipe'

    def plain(self):
        return agent_request.recipe_params(document=recipe_tests.steps(('kit_read', {'key': 'a'})))


WALKS = (DecisionWalk, ImageWalk, ComparisonWalk, ConversationWalk, ChatWalk, GenerateWalk, ToolWalk, AgentWalk,
         RecipeWalk)


class KindsTests(unittest.TestCase):
    """What is checked of every registered kind from its sources."""

    def test_every_registered_kind_is_walked_and_every_exception_is_a_kind_s(self):
        names = {kind.name for kind in APP_KINDS}
        # A compact (WP-336) is walked by no record: the engine alone starts one (`Engine.compact`), in a session with
        # runs, and refuses one that is sent. `test_compact_run` holds what it stores.
        self.assertEqual({walk.kind for walk in WALKS}, names - {rec.COMPACT})
        self.assertEqual(set(VIEWS), names)
        self.assertLessEqual({kind for kind, _point in EXCEPTIONS}, names)
        self.assertLessEqual({point for _kind, point in EXCEPTIONS}, set(range(1, 9)))

    def test_point_3_a_view_reads_no_run_from_the_store(self):
        reads = storage_reads()
        # No method of `ChatStorage` reads a run any more (WP-53): a view reads through the engine's calls. The views
        # are still checked, against what the store reads and the methods WP-53 replaced.
        self.assertEqual(reads, set())
        reads = reads | set(architecture.REPLACED)
        for kind, names in VIEWS.items():
            found = [] if names else ['no view draws it']
            for name in names:
                for node in ast.walk(ast.parse((SRC / name).read_text())):
                    if (isinstance(node, ast.Attribute) and node.attr in reads
                            and ast.unparse(node.value).split('.')[-1] == 'storage'):
                        found.append(f'{name}:{node.lineno} storage.{node.attr}')
            with self.subTest(kind=kind):
                excepted(self, kind, 3, found)

    def test_point_5_no_old_controller_and_no_callback_into_a_view(self):
        for path in architecture.SOURCES:
            tree = ast.parse(path.read_text())
            named = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            named |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            named |= {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
            imported = {(node.module or '').rpartition('.')[2] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
            imported |= {alias.name.rpartition('.')[2] for node in ast.walk(tree) if isinstance(node, ast.Import)
                         for alias in node.names}
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertEqual(sorted(named & set(OLD_CLASSES)), [])
                self.assertEqual(sorted(imported & set(OLD_MODULES)), [])
        for name in OLD_MODULES:
            self.assertIsNone(_file([name]), name)
        views = sorted({*(SRC / 'widgets').glob('*.py'), SRC / 'tab.py', SRC / 'bubbles.py', SRC / 'window.py'})
        for path in views:
            methods = [item.name for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.ClassDef)
                       for item in node.body if isinstance(item, ast.FunctionDef)]
            with self.subTest(view=str(path.relative_to(ROOT))):
                self.assertEqual(sorted(set(methods) & set(OLD_CALLBACKS)), [])
        for kind in APP_KINDS:
            with self.subTest(kind=kind.name):
                # Made from the application's context alone, so nothing of a view can be handed to it.
                self.assertTrue(issubclass(kind, RunKind))
                self.assertEqual(list(inspect.signature(kind.__init__).parameters), ['self', 'context'])
                text = module_file(kind).read_text()
                self.assertIsNone(re.search(r'\bGLib\.(idle_add|timeout_add)', text))

    def test_point_7_every_kind_and_all_it_imports_is_headless(self):
        headless = set(architecture.HEADLESS)
        for kind in APP_KINDS:
            path = module_file(kind)
            with self.subTest(kind=kind.name):
                self.assertIn(path.relative_to(SRC).as_posix(), headless)
                outside = [' -> '.join(chain) for found, chain in closure(path).items()
                           if found.relative_to(SRC).as_posix() not in headless]
                excepted(self, kind.name, 7, outside)


if __name__ == '__main__':
    unittest.main()
