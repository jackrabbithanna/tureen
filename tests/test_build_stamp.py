"""The stamp of a build (WP-383): how `tools/build_stamp.py` makes it, that `src/meson.build` gives it everything the
build installs under `tureen`, and how the launcher reads it and hands it on. No daemon, no display."""
import ast
import importlib.util
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('build_stamp', ROOT / 'tools' / 'build_stamp.py')
assert _spec is not None and _spec.loader is not None
build_stamp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_stamp)

BUILD_FILE = (ROOT / 'src' / 'meson.build').read_text(encoding='utf-8')
LAUNCHER = (ROOT / 'src' / 'tureen.in').read_text(encoding='utf-8')


def installed_lists() -> list:
    """The name of every list `src/meson.build` installs under `moduledir`."""
    return re.findall(r'^install_data\((\w+), install_dir: moduledir\b', BUILD_FILE, re.M)


def stamped_lists() -> list:
    target, = re.findall(r"^custom_target\('build-stamp',(.*?)^\)", BUILD_FILE, re.S | re.M)
    given, = re.findall(r'input: \[(.*?)\]', target, re.S)
    return re.findall(r'\w+', given)


def files_of(name) -> list:
    held, = re.findall(rf'^{name} = \[(.*?)^\]', BUILD_FILE, re.S | re.M)
    return re.findall(r"^\s*'([^']+)',", held, re.M)


class StampTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def stamp(self, files, folder='one', order=1):
        base = self.folder / folder
        for name, text in files.items():
            (base / name).parent.mkdir(parents=True, exist_ok=True)
            (base / name).write_text(text)
        return build_stamp.stamp(str(base), [str(base / name) for name in list(files)[::order]])

    def test_the_same_files_give_the_same_stamp_in_any_order_and_folder(self):
        files = {'a.py': 'one', 'inside/b.py': 'two', 'inside/c.md': ''}
        found = self.stamp(files)
        self.assertEqual(len(found), build_stamp.LENGTH)
        self.assertLessEqual(set(found), set(string.hexdigits.lower()))
        self.assertEqual(self.stamp(files, order=-1), found)
        self.assertEqual(self.stamp(files, folder='elsewhere'), found)

    def test_a_byte_a_name_or_a_file_more_gives_another(self):
        files = {'a.py': 'one', 'inside/b.py': 'two'}
        found = [self.stamp(files), self.stamp({**files, 'a.py': 'onf'}),
                 self.stamp({'z.py': 'one', 'inside/b.py': 'two'}), self.stamp({'a.py': 'one', 'b.py': 'two'}),
                 self.stamp({**files, 'c.py': ''}), self.stamp({'a.py': 'onetwo', 'inside/b.py': ''})]
        self.assertEqual(len(set(found)), len(found))

    def test_every_list_installed_under_the_module_folder_is_in_it(self):
        installed = installed_lists()
        # No file reaches the folder by a form the pattern does not read.
        self.assertEqual(len(re.findall(r'^install_data\(.*moduledir', BUILD_FILE, re.M)), len(installed))
        self.assertIn('tureen_sources', installed)
        self.assertEqual(sorted(stamped_lists()), sorted(installed))
        for name in installed:
            self.assertTrue(files_of(name), name)


class InstalledStampTests(unittest.TestCase):
    def test_an_install_has_the_stamp_of_its_sources_whatever_an_earlier_one_left(self):
        build = ROOT / '_build'
        if shutil.which('meson') is None or not (build / 'meson-info').is_dir():
            self.skipTest('no configured build folder (_build) and meson to install it with')
        options = json.loads(subprocess.run(['meson', 'introspect', str(build), '--buildoptions'], capture_output=True,
                                            text=True, timeout=120, check=True).stdout)
        value = {option['name']: option['value'] for option in options}
        files = [name for each in installed_lists() for name in files_of(each)]
        expected = build_stamp.stamp(str(ROOT / 'src'), [str(ROOT / 'src' / name) for name in files])
        with tempfile.TemporaryDirectory() as destination:
            module = Path(destination + value['prefix']) / value['datadir'] / 'tureen' / 'tureen'
            for stray in (False, True):
                with self.subTest(stray=stray):
                    if stray:
                        (module / 'removed.py').write_text('LEFT = True\n')  # as a module removed since
                    made = subprocess.run(['meson', 'install', '-C', str(build), '--destdir', destination,
                                           '--no-rebuild', '--quiet'], capture_output=True, text=True, timeout=600,
                                          cwd=ROOT, stdin=subprocess.DEVNULL)
                    self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
                    self.assertEqual((module / 'build-stamp').read_text(), expected)
            # The installed files, each at the path it was hashed by, give the same.
            self.assertEqual(build_stamp.stamp(str(module), [str(module / name) for name in files]), expected)
            # Nothing else is there but the stamp, the bytecode and the stray.
            others = {str(path.relative_to(module)) for path in module.rglob('*') if path.is_file()
                      and '__pycache__' not in path.parts} - set(files)
            self.assertEqual(others, {'build-stamp', 'removed.py'})
            self.assertTrue(list(module.rglob('*.pyc')))


# The modules the launcher reaches, each saying what it was handed; `gi` too, so that the window's branch needs none.
STUBS = {
    'tureen/__init__.py': '', 'tureen/cli/__init__.py': '', 'tureen/engine/__init__.py': '', 'gi/__init__.py': '',
    'tureen/engine/attach.py': 'LAUNCHER = BUILD = None\n',
    'tureen/daemon.py': 'def main(argv, version):\n    from .engine import attach\n    print("daemon", attach.BUILD)\n',
    'tureen/main.py': 'def main(version):\n    from .engine import attach\n    print("window", attach.BUILD)\n',
    'tureen/cli/main.py': 'def main(argv, version, launcher=None, build=None):\n    print("command", build)\n',
    'gi/repository/__init__.py': 'from types import SimpleNamespace as N\n'
                                 'Gio = N(Resource=N(load=lambda path: N(_register=lambda: None)))\n',
}


class LauncherStampTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_only_a_short_file_of_plain_hex_is_a_stamp(self):
        reading, = [node for node in ast.parse(LAUNCHER).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'read_build']
        names: dict = {}
        exec(compile(ast.Module([reading], []), 'tureen.in', 'exec'), names)
        read, path = names['read_build'], self.folder / 'build-stamp'
        self.assertIsNone(read(str(path)))
        for held, found in ((b'0123456789abcdef', '0123456789abcdef'), (b'a' * 128, 'a' * 128), (b'', None),
                            (b'a' * 129, None), (b'abc\n', None), (b'ab-cd', None), (b'\xff\xfe', None),
                            (b'0xab', None)):
            with self.subTest(held=held[:20]):
                path.write_bytes(held)
                self.assertEqual(read(str(path)), found)
        self.assertIsNone(read(str(self.folder)))

    def test_the_daemon_a_command_and_the_window_are_each_handed_the_stamp_or_none(self):
        for name, text in STUBS.items():
            (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / name).write_text(text)
        shutil.copy(ROOT / 'src' / 'cli' / 'names.py', self.folder / 'tureen' / 'cli' / 'names.py')
        text = LAUNCHER
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', '0.0-test'), ('@pkgdatadir@', str(self.folder)),
                           ('@localedir@', str(self.folder / 'locale')), ('@bindir@', str(self.folder / 'no-bin'))):
            text = text.replace(key, value)
        script = self.folder / 'launch'
        script.write_text(text)
        env = {**os.environ, **{name: str(self.folder / 'home') for name in (
            'HOME', 'XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME')}}
        for stamp in (None, 'abc123'):
            if stamp is not None:
                (self.folder / 'tureen' / 'build-stamp').write_text(stamp)
            for argv, who in ((['daemon'], 'daemon'), (['tools', 'list'], 'command'), ([], 'window')):
                with self.subTest(stamp=stamp, who=who):
                    ran = subprocess.run([sys.executable, str(script), *argv], stdin=subprocess.DEVNULL,
                                         capture_output=True, text=True, timeout=30, cwd=self.folder, env=env)
                    self.assertEqual((ran.returncode, ran.stdout), (0, f'{who} {stamp}\n'), ran.stderr)


if __name__ == '__main__':
    unittest.main()
