"""The window's process holds no engine: started as the application starts, it imports no store, no database, no
provider class, no credential store, no service of the engine's, and nothing that makes an `AppContext`.

A process of its own imports the application's entry point and every module of the view side, with each forbidden
module refused by an import hook that records who asked, and each provider class the providers' package loads late
(`providers.__getattr__`) recorded with who asked for it; it then makes the application as its start does, and the
test reads what it recorded and which modules it holds. Imports made inside a function, which loading a module does
not run, are read from the sources of every module that process loaded, as are `importlib.import_module` and
`__import__`, which no module of the window's side may call but the providers' package itself.

`runtime.Runtime.window_context`, the engine in process that tests and tools use, lends the views its workers as a
`window_context.LentServices`, which has `control` and `lookups` alone (`SERVICES_IN_VIEWS`)."""
import ast
import json
import os
import subprocess
import sys
import unittest

import test_architecture as architecture

ROOT = architecture.ROOT
# What the window's process must never import: the engine's side.
FORBIDDEN = ('src.storage', 'src.database', 'src.connections', 'src.writer', 'src.legacy_tables',
             'src.library_repository', 'src.credentials', 'src.knowledge_service', 'src.services', 'src.runtime',
             'src.app_context', 'src.engine.engine', 'src.daemon', 'src.providers.anthropic',
             'src.providers.gemini', 'src.providers.inference_manager',
             'src.providers.lmstudio', 'src.providers.ollama', 'src.providers.openai', 'src.providers.openai_platform',
             'src.providers.openrouter', 'src.providers.registry', 'src.providers.vercel')
# Imports inside a function of the window's side that do reach a forbidden module, each with why.
LATE = {
    ('src/comparison.py', 'provider_class'): "a host type's rules, to check a request before it is sent: a "
                                             'connection with no transport and no key (`EngineTargets.connection`)',
    ('src/providers/base.py', 'PROVIDERS'): "`Provider.keeps_key`, a provider class's own: reached only through a "
                                            'class, as the one above',
}
# The modules the application's start imports, and the window's: its entry point, then the view side whole.
STARTS = ['src.main', 'src.window_context', 'src.window_link', 'src.engine.client', 'src.startup']
# What opening quick ask loads that the application's start has not: its own module and `chat_run`, whose request it
# sends, with what that imports (the run's kinds, the tools' targets and questions, what an outside tool's question names
# (`subject`), the command line's output for a tool's words: the start has the command line's package already, for its names, `cli.names`; and the model's context,
# `agent.context`, for the model manager's row of it, WP-323); no tab of the main window's and no view.
QUICK_ASK_LOADS = ['src.chat_run', 'src.cli.output', 'src.engine.run', 'src.quick_ask', 'src.quick_model',
                   'src.run_derived', 'src.tools.executor', 'src.tools.questions', 'src.tools.running', 'src.tools.shared',
                   'src.tools.subject', 'src.tools.target', 'src.tools.tureen']

SCRIPT = r'''
import importlib, importlib.abc, json, sys, traceback
forbidden, starts = set(json.loads(sys.argv[1])), json.loads(sys.argv[2])
refused, lazy = [], []

class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name in forbidden or name.rpartition('.')[2].endswith('_store') and name.startswith('src.'):
            asked = [frame.filename for frame in traceback.extract_stack()[:-1] if '/src/' in frame.filename]
            refused.append([name, asked[-1] if asked else ''])
            raise ImportError(name + ' is the engine\'s, not the window\'s')
        return None

sys.meta_path.insert(0, Refuse())
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gio
Gio.Resource.load(sys.argv[3])._register()
import src.providers as providers
late = providers.__getattr__

def recorded(name):
    asked = [frame.filename for frame in traceback.extract_stack()[:-1] if '/src/' in frame.filename]
    lazy.append([name, asked[-1] if asked else ''])
    return late(name)
providers.__getattr__ = recorded
failed = []
for name in starts:
    try:
        importlib.import_module(name)
    except Exception as error:
        failed.append([name, repr(error)])
# The application as its start makes it, before it attaches.
try:
    from src.main import TureenApplication
    TureenApplication('0.0-imports', open_context=lambda: None)
except Exception as error:
    failed.append(['TureenApplication', repr(error)])
loaded = sorted(name for name in sys.modules if name == 'src' or name.startswith('src.'))
print(json.dumps({'refused': refused, 'lazy': lazy, 'failed': failed, 'loaded': loaded}))
'''


def _module(name):
    return 'src.' + name[:-3].replace('/', '.').removesuffix('.__init__')


def _dynamic_imports(path):
    """The lines of each call of `importlib.import_module` or `__import__`, which no reading of imports sees."""
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Call):
            called = node.func
            name = called.attr if isinstance(called, ast.Attribute) else getattr(called, 'id', None)
            if name in ('import_module', '__import__'):
                found.append(node.lineno)
    return found


def _late_imports(path, package):
    """Each import made inside a function: (module, name or None)."""
    found = []
    for function in ast.walk(ast.parse(path.read_text())):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.ImportFrom):
                base = package.split('.')[:len(package.split('.')) - node.level + 1] if node.level else []
                module = '.'.join(base + ([node.module] if node.module else []))
                found += [(module, alias.name) for alias in node.names]
            elif isinstance(node, ast.Import):
                found += [(alias.name, None) for alias in node.names]
    return found


@unittest.skipUnless(os.environ.get('TUREEN_TEST_RESOURCE'), 'needs the built resources (tests/run.py)')
class WindowImportTests(unittest.TestCase):
    def run_window_imports(self, forbidden=FORBIDDEN):
        starts = STARTS + [_module(str(path.relative_to(ROOT / 'src'))) for path in architecture.view_modules()]
        result = subprocess.run([sys.executable, '-c', SCRIPT, json.dumps(forbidden), json.dumps(starts),
                                 os.environ['TUREEN_TEST_RESOURCE']], cwd=ROOT, capture_output=True, text=True,
                                timeout=120, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def test_the_window_imports_nothing_of_the_engine(self):
        found = self.run_window_imports()
        self.assertEqual(found['refused'], [], 'the window\'s process asked for these, and who asked')
        self.assertEqual(found['lazy'], [], 'the window\'s process asked the providers for these, and who asked')
        self.assertEqual(found['failed'], [])
        self.assertIn('src.window', found['loaded'])
        self.assertIn('src.widgets.chat_view', found['loaded'])
        for name in found['loaded']:
            self.assertNotIn(name, FORBIDDEN)
        # What its modules would import later, inside a function, or by name.
        late, dynamic = [], []
        for name in found['loaded']:
            path = architecture._module_file(name)
            if path is None:
                continue
            if name != 'src.providers':
                dynamic += [f'{path.relative_to(ROOT)}:{line}' for line in _dynamic_imports(path)]
            package = name if path.name == '__init__.py' else name.rpartition('.')[0]
            for module, imported in _late_imports(path, package):
                reached = module + '.' + imported if imported and architecture._module_file(module + '.' + imported) \
                    else module
                lazy = imported if module == 'src.providers' else None
                key = (str(path.relative_to(ROOT)), imported)
                if (reached in FORBIDDEN or reached.endswith('_store') or lazy in ('provider_class', 'PROVIDERS')
                        or lazy and lazy.endswith('Provider')) and key not in LATE:
                    late.append(f'{key[0]}: {module} {imported or ""}')
        self.assertEqual(late, [])
        self.assertEqual(dynamic, [], 'a module imported by name, which no reading of the imports finds')

    def test_quick_ask_loads_none_of_the_main_window_s_tabs(self):
        # Quick ask (WP-209) is a window of its own: opening it beside the application's start loads its module and the
        # few it needs, and no tab of the main window's.
        script = ('import json, sys\nimport gi\ngi.require_version("Gtk", "4.0")\ngi.require_version("Adw", "1")\n'
                  'from gi.repository import Gio\nGio.Resource.load(sys.argv[1])._register()\n'
                  'from src.main import TureenApplication\nTureenApplication("0.0-imports", open_context=lambda: None)\n'
                  'before = set(sys.modules)\nimport src.quick_ask\n'
                  'print(json.dumps(sorted(name for name in set(sys.modules) - before if name.startswith("src"))))')
        result = subprocess.run([sys.executable, '-c', script, os.environ['TUREEN_TEST_RESOURCE']], cwd=ROOT,
                                capture_output=True, text=True, timeout=120,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.splitlines()[-1]), QUICK_ASK_LOADS)

    def test_what_packs_a_folder_and_what_checks_a_skill_load_nothing_of_the_daemon_s(self):
        """`skills/packing.py`, which the window packs a chosen folder with, and `skills/check.py` (WP-307). And the address of
        a skill on GitHub loads nothing that fetches (WP-308)."""
        script = 'import json, sys; import {0}; print(json.dumps(sorted(n for n in sys.modules if n.startswith("src"))))'
        for name, expected in (
                ('src.skills.packing', ['src', 'src.skills', 'src.skills.packing']),
                ('src.skills.check', ['src', 'src.flatpak', 'src.hidden_text', 'src.skill_choice', 'src.skills', 'src.skills.check',
                                      'src.skills.files', 'src.skills.places', 'src.skills.reading', 'src.structured',
                                      'src.tool_calling', 'src.tools', 'src.tools.paths', 'src.tools.registry',
                                      'src.tools.types']),
                ('src.skills.github_address', ['src', 'src.flatpak', 'src.hidden_text', 'src.skill_choice', 'src.skills',
                                               'src.skills.files', 'src.skills.github_address', 'src.skills.places',
                                               'src.skills.reading', 'src.skills.unpacking', 'src.structured',
                                               'src.tool_calling', 'src.tools', 'src.tools.paths', 'src.tools.registry',
                                               'src.tools.types'])):
            result = subprocess.run([sys.executable, '-c', script.format(name)], cwd=ROOT, capture_output=True, text=True,
                                    timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout.splitlines()[-1]), expected)

    def test_a_provider_class_asked_late_is_found(self):
        # The recording itself: asking the providers' package for a class, as a view's code could, is named.
        script = SCRIPT.replace("print(json.dumps(", "try:\n    providers.OllamaProvider\nexcept ImportError:\n"
                                "    pass\nprint(json.dumps(")
        result = subprocess.run([sys.executable, '-c', script, json.dumps(FORBIDDEN), json.dumps(STARTS),
                                 os.environ['TUREEN_TEST_RESOURCE']], cwd=ROOT, capture_output=True, text=True,
                                timeout=120, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout.splitlines()[-1])
        self.assertIn('OllamaProvider', [name for name, _who in found['lazy']])
        self.assertIn(['src.providers.ollama', ''], [[name, ''] for name, _who in found['refused']])

    def test_a_store_imported_at_start_is_found(self):
        # The hook itself: a module the start does import, refused, is named with the module that asked.
        found = self.run_window_imports(FORBIDDEN + ('src.directory',))
        asked = {name: who for name, who in found['refused']}
        self.assertIn('src.directory', asked)
        self.assertTrue(asked['src.directory'].endswith('.py'))


# What a client of the daemon, such as a command, does not import: the engine's calls and what they bring.
CLIENT_SPARES = ('jsonschema', 'referencing', 'src.knowledge', 'src.providers', 'src.history', 'src.engine.calls',
                 'src.engine.own', 'src.engine.sessions', 'gi.repository.Gio')


class ClientImportTests(unittest.TestCase):
    def test_the_client_imports_none_of_the_engines_calls(self):
        script = ('import json, sys\nimport src.engine.client\n'
                  'print(json.dumps(sorted(name for name in sys.modules if name in json.loads(sys.argv[1]))))')
        result = subprocess.run([sys.executable, '-c', script, json.dumps(CLIENT_SPARES)], cwd=ROOT,
                                capture_output=True, text=True, timeout=60,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.splitlines()[-1]), [])


if __name__ == '__main__':
    unittest.main()
