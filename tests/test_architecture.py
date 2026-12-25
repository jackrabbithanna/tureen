"""Boundaries the architecture relies on, checked against the sources."""
import ast
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = sorted((ROOT / 'src').rglob('*.py'))
# Modules that may use the database object directly.
PERSISTENCE = {'storage.py', 'database.py', 'library_repository.py', 'history.py'}
# The modules that open a connection to a database: the stores' shared provider, the upgrade's read and backup,
# and the desktop search's reader, the one reader beside the stores, read-only (EP2, PM3).
CONNECTORS = {'connections.py', 'database.py', 'search_reader.py'}
# Modules that run without widgets, and import without the application entry point.
HEADLESS = ['agent/__init__.py', 'agent/ask_user.py', 'agent/blocks.py', 'agent/by_name.py', 'agent/compact_run.py', 'agent/context.py', 'agent/create_skill.py', 'agent/instructions.py', 'agent/loop.py', 'agent/owner.py', 'agent/plan.py', 'agent/plan_document.py', 'agent/plan_first.py', 'agent/player.py', 'agent/presets.py', 'agent/project_skills.py', 'agent/questions.py', 'agent/recipe.py', 'agent/request.py', 'agent/saved.py', 'agent/saving.py', 'agent/skill_list.py', 'agent/skill_scripts.py', 'agent/skill_tools.py', 'pdf_text.py', 'sent_files.py', 'agent/stuck.py', 'agent/subagents.py', 'agent/summary.py', 'skills/__init__.py', 'skills/check.py', 'skills/files.py', 'skills/github.py', 'skills/github_address.py', 'skills/installing.py', 'skills/making.py', 'skills/offered.py', 'skills/packing.py', 'skills/places.py', 'skills/project.py', 'skills/reaching.py', 'skills/reading.py', 'skills/skillsmp.py', 'skills/state.py', 'skills/trash.py', 'skills/unpacking.py', 'skills/words.py', 'app_context.py', 'artifact_ids.py', 'artifact_store.py', 'attach_failure.py',
            'cli/__init__.py', 'cli/agents.py', 'cli/approver.py', 'cli/bridge.py', 'cli/chat.py', 'cli/collections.py', 'cli/complete.py', 'cli/decide.py', 'cli/files.py', 'cli/folders.py', 'cli/form.py', 'cli/history.py', 'cli/hosts.py', 'cli/image.py',
            'cli/main.py', 'cli/model_options.py', 'cli/models.py',
            'cli/names.py', 'cli/options.py', 'cli/output.py', 'cli/recipe.py', 'cli/rules.py', 'cli/runner.py', 'cli/search.py',
            'cli/service.py', 'cli/settings.py', 'cli/skill_imports.py', 'cli/skills.py', 'cli/statuses.py',
            'cli/tools.py', 'chat_run.py', 'collections_store.py', 'comparison.py',
            'connections.py', 'context.py', 'credentials.py', 'daemon.py', 'database.py', 'decision.py', 'decision_run.py',
            'generate_run.py', 'host_store.py', 'image_generation.py', 'image_run.py', 'legacy_tables.py',
            'engine/__init__.py', 'engine/attach.py', 'engine/calls.py', 'engine/client.py', 'engine/connection.py', 'engine/engine.py', 'engine/errors.py',
            'engine/artifacts.py', 'engine/drafts.py', 'engine/events.py', 'engine/feed.py', 'engine/lock.py', 'engine/own.py',
            'engine/ordering.py', 'engine/peer.py', 'engine/sessions.py', 'engine/hosts.py', 'engine/models.py', 'engine/names.py',
            'engine/jobs.py', 'engine/notices.py', 'engine/settings.py', 'engine/settings_import.py', 'engine/rules.py', 'engine/recipes.py', 'engine/agents.py', 'engine/skills.py', 'engine/skill_imports.py', 'engine/skill_making.py', 'engine/skill_updates.py', 'engine/skillsmp.py', 'engine/roles.py', 'engine/servers.py', 'engine/folders.py', 'engine/changes.py', 'engine/tools.py', 'engine/library.py', 'engine/imports.py',
            'engine/upkeep.py', 'mcp/__init__.py', 'mcp/client.py', 'mcp/client_http.py', 'mcp/http.py', 'mcp/http_token.py', 'mcp/jsonrpc.py', 'mcp/server.py', 'knowledge_service.py', 'lanes.py', 'settings_registry.py', 'rule_words.py', 'allowed_entries.py', 'hidden_text.py', 'line_diff.py', 'plan_comments.py', 'plan_compare.py', 'skill_choice.py', 'too_long.py', 'window_context.py',
            'directory.py', 'keys.py', 'image_bounds.py', 'image_files.py',
            'engine/reaper.py', 'engine/reader.py',
            'engine/records.py', 'engine/run.py', 'engine/schema/__init__.py', 'engine/server.py', 'engine/wire.py',
            'tool_run.py', 'tools/__init__.py', 'tools/commands.py', 'tools/contain.py', 'tools/executor.py', 'tools/finding.py', 'tools/handles.py', 'tools/host_search.py', 'tools/files.py', 'tools/git.py', 'tools/mcp.py', 'tools/os.py', 'tools/os_shell.py', 'tools/os_write.py', 'tools/paths.py', 'tools/policy.py', 'tools/host.py', 'tools/portal.py', 'tools/questions.py', 'tools/registry.py', 'tools/runner.py', 'tools/running.py', 'tools/starting.py', 'tools/target.py', 'tools/tureen.py', 'tools/types.py', 'tools/web.py', 'tools/workspace.py',
            'drafts.py', 'export.py', 'history.py', 'search_provider.py', 'search_reader.py', 'run_words.py', 'image_convert.py', 'knowledge.py', 'notifications.py', 'global_shortcut.py', 'session_links.py', 'open_files.py', 'knowledge_store.py', 'library_repository.py',
            'model_conversation.py', 'model_summary.py', 'records.py', 'recipe_store.py', 'agent_store.py', 'skill_store.py', 'mcp_servers.py', 'agent_folders.py', 'file_changes.py', 'mcp_import.py', 'flatpak.py', 'rule_store.py', 'run_derived.py', 'runtime.py', 'run_store.py',
            'sending.py', 'services.py', 'settings_changes.py', 'import_words.py', 'settings_descriptors.py', 'settings_file.py', 'settings_policy.py', 'settings_store.py', 'storage.py', 'store_common.py', 'structured.py', 'tool_calling.py',
            'vectors.py', 'web_import.py', 'web_store.py', 'window_state.py', 'writer.py',
            'providers/__init__.py', 'providers/anthropic.py', 'providers/base.py', 'providers/gemini.py', 'providers/imaging.py', 'providers/inference_manager.py',
            'providers/lmstudio.py', 'providers/ollama.py',
            'providers/openai.py', 'providers/openai_platform.py', 'providers/openrouter.py', 'providers/registry.py', 'providers/systemone.py',
            'providers/transport.py', 'providers/vercel.py']
# The stores of the sessions before the engine, removed with their tables (version 19).
REMOVED_STORES = ('chat_store', 'workspace_store', 'decision_store', 'image_store', 'model_conversation_store')
# The only modules that start processes: the reaper's spawn, which names each child before the daemon's reaper can
# take its exit status, and the client's start of the daemon, which runs in the client, never in the daemon.
SPAWNERS = {'engine/reaper.py', 'engine/attach.py'}
SPAWNING = re.compile(r'^\s*(import|from)\s+(subprocess|multiprocessing|pty|asyncio\.subprocess)\b'
                      r'|\bos\.(fork|forkpty|spawn\w*|posix_spawn\w*|system|popen)\s*\('
                      r'|\b(Gio\.Subprocess\w*|GLib\.spawn_\w+|create_subprocess_\w+)\b', re.M)
# What sends a signal to a process, by whatever module it is reached: `os.kill`, `os.killpg`, `Popen.send_signal`,
# `terminate` and `kill`, `signal.pthread_kill` and `pidfd_send_signal`. The source sends one only in the reaper's
# `end` (step 6, decision 4), to the PID of a child it started and still holds.
SIGNALLING = {'kill', 'killpg', 'send_signal', 'terminate', 'pthread_kill', 'pidfd_send_signal', 'sigqueue', 'tgkill'}
SIGNALLER = ('engine/reaper.py', '_signal_held', 'end')
# The one other (WP-185, as the trial of 2026-12-06 settled): in the Flatpak, once the portal has said a command ended,
# one SIGKILL to its sandbox's first process, what it left; the portal's own calls start and signal the command.
PORTAL_SIGNALLER = ('tools/portal.py', '_end_left')
# What decodes an image's bytes or file whole: Gdk's and GdkPixbuf's loaders, and a picture or image made from a file,
# which loads it. A resource of Tureen's own (an icon, the style sheet) is no file's content and is not named here.
DECODING = re.compile(r'\b(Texture\.new_from_(?:bytes|file|filename|stream)|PixbufLoader|Pixbuf\.new_from_\w+'
                      r'|Picture\.new_for_(?:file|filename)|Image\.new_from_file|set_from_file|set_filename)\b')
# The only places that do: the one decoding of a file's image, behind the bound on its pixels (`image_files.texture`),
# GdkPixbuf's conversion to PNG for a host, behind the same bound (`image_files.bounded`), and the drawing of a
# formula, which decodes Tureen's own SVG.
DECODERS = {'image_files.py': {'Texture.new_from_bytes'}, 'image_convert.py': {'PixbufLoader'},
            'math_render.py': {'Texture.new_from_bytes'}}
# These open a dialog on request, importing GTK only inside that function.
LAZY_VIEWS = {'export.py'}
# These read an image with Gdk, which needs no display, only inside the function that does: the fallback for when
# GdkPixbuf cannot, and the image a knowledge document keeps.
LAZY_GDK = {'image_convert.py', 'image_files.py'}
# The view side: every module that is not headless, and the headless modules a view runs (its drafts, its send's
# input, its export dialog).
VIEW_SIDE = {'drafts.py', 'sending.py', 'export.py', 'directory.py'}
# What `ChatStorage` gave views of sessions, history, drafts and artifacts, replaced by Tureen's own calls (WP-53),
# and of settings (WP-54).
REPLACED = ('get_chat', 'conversation_page', 'export_snapshot', 'sidebar_snapshot', 'listed_sessions', 'get_draft',
            'save_draft', 'delete_draft', 'update_title', 'update_chat_pinned', 'chat_context', 'read_artifact',
            'attach', 'after_pending_writes', 'settings', 'set_setting', 'clear_setting')
# What `ChatStorage` gave views of hosts, replaced by the calls on hosts (WP-54), and of the knowledge library,
# replaced by the calls on it (WP-55): kept on the store for the engine and its kinds, and named by no view.
ENGINE_ONLY = ('get_host', 'get_all_hosts', 'save_host', 'delete_host', 'set_default_host', 'add_host',
               'update_host', 'credentials', 'hosts_changed', 'library', 'submit')
# What ChatStorage gave the window last, replaced by calls (WP-56): a write that failed and its retry
# (`notifications/storage/failed`, `storage/retry`), and what an upgrade owes the user (`notices/get`, `notices/settle`).
# No view reaches the store at all now: the window has none (`window_context`).
WINDOW_REPLACED = ('on_error', 'owed_notice', 'settle_notice', 'backup_path', 'writer')
# What a view may still use of the application's services (`context.services`), each with its owner. The models'
# registry, the catalog and the discovery lanes are the engine's, reached through its calls.
SERVICES_IN_VIEWS = {
    'control': "the window's worker pool, which its calls and its own reading run on (`WindowServices`)",
    'lookups': "the window's lane to each host, for the calls that may wait on one (directory.py)",
}
# What a view uses of the window's context (`window_context.WindowContext`): all of it. Its connections to hosts,
# their capabilities, its providers, its credentials and its store are the engine's, in the daemon.
CONTEXT_IN_VIEWS = {
    'engine': "the window's engine: the daemon's, or in process for tests and tools", 'directory': "the window's hosts",
    'services': 'As `SERVICES_IN_VIEWS`', 'idle': "the window's quit waits for its calls to the engine, not its reads",
    'runs_outlive': "the window's quit: whether runs carry on after it (PM7)", 'close': "the window's quit",
    'on_lost': 'a lost connection, said in the window (window_link.py)', 'reattach': 'and attached again',
    'lost': 'why the connection was lost', 'stopped': 'a connection made again and lost before it was used',
    'took_over': "the runs a take-over of an earlier daemon interrupted, said as the window opens (main.py)",
}
# A cairo context's drawing calls, which views make on a `context` of their own.
CAIRO = {'get_source', 'paint', 'rectangle', 'scale', 'set_line_width', 'set_source_rgba', 'set_source_surface',
         'stroke'}
# The names a view may import from `providers`: plain functions and records that ask no host and hold no key.
PURE_PROVIDER_NAMES = {'Capabilities', 'LOCAL_SERVER', 'ProviderError', 'RequestCancelled', 'decision_capabilities',
                       'generates', 'keeps_key', 'on_this_machine', 'same_address', 'supports', 'validate_url', 'bare',
                       'THINKING', 'thinking_values'}


def view_modules():
    """The modules of the view side (`VIEW_SIDE`)."""
    return [path for path in SOURCES
            if str(path.relative_to(ROOT / 'src')) not in HEADLESS or path.name in VIEW_SIDE and path.parent.name == 'src']


def _module_file(module):
    """The file of a module of the repository (`src.engine.records`), or None."""
    base = ROOT.joinpath(*module.split('.'))
    return next((path for path in (base.with_suffix('.py'), base / '__init__.py') if path.is_file()), None)


def _defined(path):
    """The names a module binds at its top level, also inside `if`, `try` and `with`."""
    names = set()

    def bind(target):
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                bind(element)

    def walk(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    bind(target)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                bind(node.target)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update((alias.asname or alias.name).partition('.')[0] for alias in node.names)
            for field in ('body', 'orelse', 'finalbody', 'handlers'):
                if isinstance(node, (ast.If, ast.Try, ast.With, ast.ExceptHandler)) and hasattr(node, field):
                    walk(getattr(node, field))
    walk(ast.parse(path.read_text()).body)
    return names


def _uses(tree):
    """What a script takes from `src` and `tests`: (module, name or None, line) for each import, each name
    imported from a module, and each attribute read from a name bound to one of their modules."""
    ours = ('src', 'tests')
    bound = {}  # a name in the script -> the module it is
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.partition('.')[0] in ours:
                    yield alias.name, None, node.lineno
                    if alias.asname:
                        bound[alias.asname] = alias.name
                    else:
                        root = alias.name.partition('.')[0]
                        bound[root] = root
        elif isinstance(node, ast.ImportFrom) and (node.module or '').partition('.')[0] in ours and not node.level:
            yield node.module, None, node.lineno
            for alias in node.names:
                yield node.module, alias.name, node.lineno
                if _module_file(node.module + '.' + alias.name):
                    bound[alias.asname or alias.name] = node.module + '.' + alias.name
    # A name the script also assigns may hold something else where it is read.
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.pop(node.id, None)

    def module_of(node):
        """The module an expression names (`chat_run`, `src.engine.records`), or None."""
        if isinstance(node, ast.Name):
            return bound.get(node.id)
        if isinstance(node, ast.Attribute):
            outer = module_of(node.value)
            if outer is not None and _module_file(outer + '.' + node.attr):
                return outer + '.' + node.attr
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            module = module_of(node.value)
            if module is not None:
                yield module, node.attr, node.lineno


class ArchitectureTests(unittest.TestCase):
    def test_headless_modules_do_not_import_widgets(self):
        for name in sorted(set(HEADLESS) - LAZY_VIEWS):
            with self.subTest(module=name):
                text = (ROOT / 'src' / name).read_text()
                toolkit = r'(Gtk|Adw)' if name in LAZY_GDK else r'(Gtk|Adw|Gdk)'
                self.assertIsNone(re.search(r'^\s*from gi\.repository import .*\b' + toolkit + r'\b', text, re.M))
                self.assertIsNone(re.search(r'^from gi\.repository import .*\bGdk\b', text, re.M))
                self.assertIsNone(re.search(r'^\s*(from|import) \S*widgets', text, re.M))

    def test_importing_what_a_tab_sends_does_not_load_gtk(self):
        code = ("import sys; import src.sending, src.chat_run, src.generate_run, src.app_context; "
                "sys.exit(any(m in sys.modules for m in ('gi.repository.Gtk', 'gi.repository.Adw')))")
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_headless_modules_import_without_installed_builtins_or_gtk(self):
        names = ['src.' + name[:-3].replace('/', '.').removesuffix('.__init__') for name in HEADLESS]
        code = ("import builtins, importlib, sys\n"
                "for name in sys.argv[1:]:\n"
                "    importlib.import_module(name)\n"
                "assert not hasattr(builtins, '_')\n"
                "loaded = [m for m in ('gi.repository.Gtk', 'gi.repository.Adw', 'gi.repository.Gdk') if m in sys.modules]\n"
                "assert not loaded, loaded\n"
                "views = [m for m in sys.modules if m == 'src.widgets' or m.startswith('src.widgets.')]\n"
                "assert not views, views\n")
        result = subprocess.run([sys.executable, '-c', code, *names], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_module_imports_the_translation_function_it_calls(self):
        for path in SOURCES:
            tree = ast.parse(path.read_text())
            calls = any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == '_'
                        for node in ast.walk(tree))
            imported = any(isinstance(node, ast.ImportFrom) and node.module == 'gettext'
                           and any(alias.asname == '_' for alias in node.names) for node in tree.body)
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertTrue(imported or not calls)

    def test_the_database_composes_its_repositories(self):
        from src.connections import ConnectionProvider
        from src.database import DatabaseManager
        self.assertEqual(DatabaseManager.__bases__, (object,))
        for name in ('database.py', 'host_store.py', 'knowledge_store.py', 'collections_store.py',
                     'web_store.py', 'run_store.py', 'artifact_store.py', 'settings_store.py', 'rule_store.py', 'recipe_store.py', 'agent_store.py', 'skill_store.py', 'mcp_servers.py', 'agent_folders.py', 'file_changes.py',
                     'legacy_tables.py', 'history.py'):
            with self.subTest(module=name):
                # Connections come from the shared provider, never from a repository.
                self.assertNotIn('sqlite3.connect(', (ROOT / 'src' / name).read_text().replace(
                    "sqlite3.connect(Path(self.db_path)", '').replace('sqlite3.connect(backup)', ''))
        self.assertTrue(callable(ConnectionProvider.close))

    def test_only_the_connectors_open_a_database_and_the_reader_only_to_read(self):
        found = {str(path.relative_to(ROOT / 'src')) for path in SOURCES if 'sqlite3.connect(' in path.read_text()}
        self.assertEqual(found, CONNECTORS)
        text = (ROOT / 'src' / 'search_reader.py').read_text()
        calls = re.findall(r'sqlite3\.connect\((.*?)\)\n', text, re.S)
        self.assertEqual(len(calls), 1)
        self.assertIn("'?mode=ro', uri=True", calls[0])
        for written in ('immutable', 'journal_mode', 'PRAGMA user_version=', 'PRAGMA user_version =', 'INSERT',
                        'UPDATE', 'DELETE', 'CREATE', 'DROP', 'IMMEDIATE', 'EXCLUSIVE', 'VACUUM', 'checkpoint'):
            with self.subTest(written=written):
                self.assertNotIn(written, text)

    def test_the_search_reader_loads_nothing_but_history_of_tureen_and_no_gi(self):
        code = ("import sys\n"
                "import src.search_reader\n"
                "print(sorted(m for m in sys.modules if m == 'gi' or m.startswith('gi.') or m == 'src' "
                "or m.startswith('src.')))\n")
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(['src', 'src.history', 'src.search_reader']))

    def test_the_search_provider_loads_the_reader_session_links_and_history_of_tureen_and_no_toolkit(self):
        code = ("import sys\n"
                "import src.search_provider\n"
                "print(sorted(m for m in sys.modules if m == 'src' or m.startswith('src.')))\n"
                "print(sorted(m for m in ('gi.repository.Gtk', 'gi.repository.Gdk', 'gi.repository.Adw') "
                "if m in sys.modules))\n")
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            str(['src', 'src.history', 'src.search_provider', 'src.search_reader', 'src.session_links']), '[]'])

    def test_only_the_one_decoding_decodes_an_image(self):
        found = {}
        for path in SOURCES:
            for name in DECODING.findall(path.read_text()):
                found.setdefault(str(path.relative_to(ROOT / 'src')), set()).add(name)
        self.assertEqual(found, DECODERS)

    def test_only_the_reapers_spawn_and_the_daemons_start_make_processes(self):
        found = {str(path.relative_to(ROOT / 'src')) for path in SOURCES if SPAWNING.search(path.read_text())}
        self.assertEqual(found, SPAWNERS)

    def test_only_the_reapers_end_sends_a_signal(self):
        found = set()
        for path in SOURCES:
            tree = ast.parse(path.read_text())
            within: dict = {}
            for function in ast.walk(tree):
                if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for node in ast.walk(function):
                        within.setdefault(node, function.name)  # the outermost function holding it
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    called = node.func.attr if isinstance(node.func, ast.Attribute) else \
                        node.func.id if isinstance(node.func, ast.Name) else None
                    if called in SIGNALLING or called == 'getattr' and any(
                            isinstance(arg, ast.Constant) and arg.value in SIGNALLING for arg in node.args):
                        found.add((str(path.relative_to(ROOT / 'src')), within.get(node)))
        module, function, caller = SIGNALLER
        self.assertEqual(found, {(module, function), PORTAL_SIGNALLER})
        # The function that signals is reached from the reaper's `end` alone.
        callers = {node.name for node in ast.walk(ast.parse((ROOT / 'src' / module).read_text()))
                   if isinstance(node, ast.FunctionDef) and any(
                       isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == function
                       for call in ast.walk(node))}
        self.assertEqual(callers, {caller})
        # And it sends by `os.kill` alone, to the child's own number: never a group, PID 0 or -1, or a negative one.
        held = next(node for node in ast.walk(ast.parse((ROOT / 'src' / module).read_text()))
                    if isinstance(node, ast.FunctionDef) and node.name == function)
        sends = [node for node in ast.walk(held) if isinstance(node, ast.Call) and (
            isinstance(node.func, ast.Attribute) and node.func.attr in SIGNALLING
            or isinstance(node.func, ast.Name) and node.func.id in SIGNALLING)]
        self.assertEqual(len(sends), 1)
        send, = sends
        self.assertEqual(ast.unparse(send.func), 'os.kill')
        self.assertEqual(ast.unparse(send.args[0]), 'child.pid')
        uses = [path for path in SOURCES if re.search(rf'\b{function}\b', path.read_text())
                and str(path.relative_to(ROOT / 'src')) != module]
        self.assertEqual(uses, [])

    def test_the_portal_s_calls_and_its_one_kill_are_in_its_module_alone(self):
        """WP-185: `Spawn` and `SpawnSignal` of the Flatpak portal are called from `tools/portal.py` alone, and its one
        signal is SIGKILL to the sandbox's first process (`relpid`) with SIGKILL, at one call site, in the function
        reached once the portal has said the command ended; sent by a pidfd, so that the process looked at is the one
        signalled."""
        named = re.compile(r"['\"](Spawn|SpawnSignal)['\"]")
        self.assertEqual([str(path.relative_to(ROOT / 'src')) for path in SOURCES if named.search(path.read_text())],
                         ['tools/portal.py'])
        module, function = PORTAL_SIGNALLER
        tree = ast.parse((ROOT / 'src' / module).read_text())
        sends = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and (
            isinstance(node.func, ast.Attribute) and node.func.attr in SIGNALLING
            or isinstance(node.func, ast.Name) and node.func.id in SIGNALLING)]
        self.assertEqual([(ast.unparse(send.func), [ast.unparse(arg) for arg in send.args]) for send in sends],
                         [('signal.pidfd_send_signal', ['handle', 'signal.SIGKILL'])])
        callers = [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and any(
            isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == function
            for call in ast.walk(node))]
        self.assertEqual(callers, ['_watch'])
        watch = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == '_watch')
        self.assertIn("if 'exited' in found:\n        self.code = _status(found['exited'])\n        self._end_left()",
                      ast.unparse(watch))

    def test_host_command_is_called_from_the_one_guarded_function(self):
        """WP-187 (CF8): `HostCommand` and `HostCommandSignal` of the Flatpak's session helper are named in
        `tools/host.py` alone, `HostCommand` in its function `start` alone, which builds bubblewrap's arguments itself
        and checks them with the environment (`refusal`: `arguments`, `_variables_fault`) and takes no program or
        command line; the one call with descriptors over the bus outside the
        portal's `Spawn` is there; no module sends a signal to a process group or to -1 or 0."""
        named = re.compile(r"['\"]HostCommand(Signal)?['\"]")
        self.assertEqual([str(path.relative_to(ROOT / 'src')) for path in SOURCES if named.search(path.read_text())],
                         ['tools/host.py'])
        service = re.compile(r"org\.freedesktop\.Flatpak\.Development|/org/freedesktop/Flatpak/Development")
        self.assertEqual([str(path.relative_to(ROOT / 'src')) for path in SOURCES if service.search(path.read_text())],
                         ['tools/host.py'])
        tree = ast.parse((ROOT / 'src' / 'tools' / 'host.py').read_text())
        holders = [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and any(
            isinstance(found, ast.Constant) and found.value == 'HostCommand' for found in ast.walk(node))]
        self.assertEqual(holders, ['start'])
        start = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'start')
        self.assertEqual([arg.arg for arg in start.args.args], ['bus', 'given', 'variables', 'fds'])
        self.assertIn('args = refusal(given, variables)', ast.unparse(start))
        refusal = ast.unparse(next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                                   and node.name == 'refusal'))
        self.assertIn('args = arguments(given)', refusal)
        self.assertIn('_variables_fault(variables)', refusal)
        sends = {str(path.relative_to(ROOT / 'src')): [node.func.attr for node in ast.walk(ast.parse(path.read_text()))
                                                        if isinstance(node, ast.Call) and isinstance(node.func,
                                                                                                      ast.Attribute)
                                                        and node.func.attr == 'call_with_unix_fd_list_sync']
                 for path in SOURCES}
        self.assertEqual({name: len(found) for name, found in sends.items() if found},
                         {'tools/host.py': 1, 'tools/portal.py': 1})
        arguments = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                         and node.name == 'arguments')
        self.assertEqual([arg.arg for arg in arguments.args.args], ['given'])
        group = re.compile(r'\bos\.killpg\b|\bos\.kill\(\s*(-1|0)\b|kill\s+-(KILL|9|TERM)?\s*-1\b')
        for path in SOURCES:
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertIsNone(group.search(path.read_text()))

    def test_no_module_imports_a_removed_store(self):
        named = re.compile(r'\b(' + '|'.join(REMOVED_STORES) + r')\b')
        for name in REMOVED_STORES:
            self.assertFalse((ROOT / 'src' / (name + '.py')).exists(), name)
        listed = [ROOT / 'src' / 'meson.build', ROOT / 'po' / 'POTFILES.in']
        for path in SOURCES + sorted((ROOT / 'tests').glob('*.py')) + listed:
            if path.name == 'test_architecture.py':
                continue
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertEqual(named.findall(path.read_text()), [])
        for path in SOURCES:
            for node in ast.walk(ast.parse(path.read_text())):
                modules = ([node.module or ''] + [f"{node.module or ''}.{a.name}" for a in node.names]
                           if isinstance(node, ast.ImportFrom) else
                           [a.name for a in node.names] if isinstance(node, ast.Import) else [])
                for module in modules:
                    with self.subTest(module=str(path.relative_to(ROOT)), imports=module):
                        self.assertNotIn(module.rpartition('.')[2], REMOVED_STORES)

    def test_only_the_runtime_builds_the_context(self):
        for path in SOURCES:
            if path == ROOT / 'src' / 'runtime.py':
                continue
            calls = [node for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)
                     and (getattr(node.func, 'id', None) == 'AppContext' or getattr(node.func, 'attr', None) == 'AppContext')]
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertEqual(calls, [])

    def test_only_persistence_modules_use_the_database_directly(self):
        for path in SOURCES:
            if path.name in PERSISTENCE or path.name.endswith('_store.py'):
                continue
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertNotIn('.db.', path.read_text())

    def test_views_use_no_storage(self):
        # A view reads and writes sessions, history, drafts and artifacts through the engine's calls alone: the
        # store has none of the methods that did it, and no view names the store at all (the window has none; what
        # it read last is calls, `WINDOW_REPLACED`). `test_window_imports` holds the window's process to it.
        from src.storage import ChatStorage
        self.assertEqual([name for name in REPLACED if hasattr(ChatStorage, name)], [])
        used = []
        for path in view_modules():
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Attribute) and 'storage' in (node.attr, ast.unparse(node.value).split('.')[-1])
                        or isinstance(node, ast.Name) and node.id == 'storage'):
                    used.append(f'{path.relative_to(ROOT)}:{node.lineno} {ast.unparse(node)}')
        self.assertEqual(used, [])
        from src.engine.client import EngineClient
        for name, call in (('on_error', 'notifications/storage/failed'), ('writer', 'retry_storage'),
                           ('owed_notice', 'get_notices'), ('settle_notice', 'settle_notices'),
                           ('backup_path', 'get_notices')):
            with self.subTest(replaced=name):
                self.assertIn(name, WINDOW_REPLACED)
                self.assertTrue(call.startswith('notifications/') or hasattr(EngineClient, call))
        # Kept for the engine: attributes of a store made, or its methods.
        self.assertEqual([name for name in ENGINE_ONLY if not hasattr(ChatStorage, name)],
                         ['credentials', 'hosts_changed', 'library'])

    def _view_attributes(self, base):
        used: dict = {}
        for path in view_modules():
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Attribute) and ast.unparse(node.value).split('.')[-1] == base:
                    used.setdefault(node.attr, []).append(f'{path.relative_to(ROOT)}:{node.lineno}')
        return used

    def test_views_use_only_the_listed_services_and_context(self):
        # A view reaches hosts, models and credentials through the engine's calls and the window's directory:
        # what it still uses of the services and the context is exactly the tables, each use with its owner.
        self.assertEqual(set(self._view_attributes('services')), set(SERVICES_IN_VIEWS))
        context = {name: uses for name, uses in self._view_attributes('context').items() if name not in CAIRO}
        self.assertEqual(set(context), set(CONTEXT_IN_VIEWS), context)
        for name in ('providers', 'credentials', 'connection', 'capabilities', 'transport', 'storage'):
            self.assertNotIn(name, context)
        # The tables are the window's context, whole: what it has, a view may use.
        from src.window_context import WindowContext, WindowServices
        made = WindowContext.__new__(WindowContext)
        for name in CONTEXT_IN_VIEWS:
            self.assertTrue(hasattr(WindowContext, name) or name in ('engine', 'directory', 'services', 'runs_outlive',
                                                                     'lost', 'took_over'),
                            name)
        self.assertFalse(hasattr(made, 'storage'))
        services = {name for name in vars(WindowServices) if not name.startswith('_')} | {'control', 'lookups'}
        self.assertEqual(services - {'idle', 'shutdown'}, set(SERVICES_IN_VIEWS))
        # The engine in process lends its workers as the window's, and nothing else of its services.
        from src.window_context import LentServices
        lent = {name for name in vars(LentServices) if not name.startswith('_')} | {'control', 'lookups'}
        self.assertEqual(lent, services)

    def test_views_import_no_provider_class_or_credentials(self):
        found = []
        for path in view_modules():
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.module:
                    module = node.module.lstrip('.')
                    names = {alias.name for alias in node.names}
                    if module.split('.')[-1] == 'credentials' or module.startswith('credentials'):
                        found.append(f'{path.relative_to(ROOT)}:{node.lineno} {module}')
                    elif module.split('.')[0] == 'providers' and not names <= PURE_PROVIDER_NAMES:
                        found.append(f'{path.relative_to(ROOT)}:{node.lineno} {sorted(names - PURE_PROVIDER_NAMES)}')
                elif isinstance(node, ast.Import):
                    found += [f'{path.relative_to(ROOT)}:{node.lineno} {alias.name}' for alias in node.names
                              if 'credentials' in alias.name or 'providers' in alias.name]
        self.assertEqual(found, [])

    def test_behaviour_follows_capabilities_not_provider_names(self):
        for path in SOURCES:
            text = path.read_text()
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertNotIn('is_cloud', text)
                self.assertNotIn('set_cloud', text)
                if 'providers' not in path.parts:
                    self.assertNotIn('OllamaCloudProvider', text)

    def test_views_do_not_reach_into_other_widgets(self):
        private = re.compile(r'\b(options_panel|panel|knowledge_control|chat_input)\._[a-z]')
        for path in SOURCES:
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertEqual(private.findall(path.read_text()), [])

    def test_tools_use_only_what_the_sources_define(self):
        # The scripts CI runs after the suite: each module they import from src or tests exists, and so does each
        # name they import from it or read from it as an attribute. Read, not run.
        tools = sorted((ROOT / 'tools').glob('*.py'))
        self.assertTrue(tools)
        for path in tools:
            for module, name, line in _uses(ast.parse(path.read_text())):
                with self.subTest(tool=path.name, line=line, uses=module + (':' + name if name else '')):
                    found = _module_file(module)
                    self.assertIsNotNone(found, 'no such module')
                    if name is not None:
                        self.assertTrue(_module_file(module + '.' + name) or name in _defined(found), 'not defined')

    def test_request_settings_are_typed_records_not_dictionaries(self):
        keyed = re.compile(r'\bstate\.settings(\[|\.get\(|\.items\()')
        for path in SOURCES:
            with self.subTest(module=str(path.relative_to(ROOT))):
                self.assertEqual(keyed.findall(path.read_text()), [])


if __name__ == '__main__':
    unittest.main()
