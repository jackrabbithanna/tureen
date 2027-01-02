"""The shells' completion (WP-91): the hidden helper `tureen complete WHAT [PREFIX]`, the scripts for bash, zsh and
fish kept in step with the parsers, the manual page, and where `meson install` puts them.

The helper is run in this process (`cli.main`) and through the real launcher, against a daemon of the application's
kinds (`daemon_child.py --app`) the test started in its own folders, and against none: then it prints nothing, at
once, and starts nothing; every way it could start or take over a daemon is a recorder that fails the test. No test
falls back to the user's runtime folder: every one names its own, or patches `/run/user` to one of its own. A
script is run only in a `bash --norc` child of the test, with a stub `tureen` on its PATH; a shell that is not
installed is said in the skip. Every process a test starts ends at a deadline, and is ended by its exact id."""
import argparse
import io
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from skill_kit import write_skill
from src.cli import complete, main as cli, names, skills, statuses
from src.engine import attach as attaching
from src.engine import lock as locks
from src.engine.connection import Connection, hello
from src.settings_policy import SKIPPABLE
from src.settings_store import BUILTIN_ROLES
from test_cli_commands import BASES, WAIT, Case, setUpModule, tearDownModule  # noqa: F401
from test_daemon import ours, signal_exactly
from mcp_client import McpClient

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
SCRIPTS = ROOT / 'data' / 'completions'
BASH, ZSH, FISH = SCRIPTS / 'tureen', SCRIPTS / '_tureen', SCRIPTS / 'tureen.fish'
MAN = ROOT / 'data' / 'tureen.1'
# How long the helper may take with nothing to ask, and with a daemon that does not answer.
QUICK = 1.0
BOUNDED = complete.CONNECT_SECONDS + complete.SECONDS + 1.0


def run(argv, version=VERSION, **options):
    """`tureen ARGV` of `version` in this process: (status, standard output, standard error, seconds taken)."""
    out, err = io.StringIO(), io.StringIO()
    began = time.monotonic()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main(list(argv), version, **options)
    return status, out.getvalue(), err.getvalue(), time.monotonic() - began


def files_under(folder) -> set:
    return {os.path.join(path, name) for path, folders, found in os.walk(folder) for name in folders + found}


class NeverStarted:
    """Every way a daemon could be started, attached to or taken over, recorded: a call fails the test."""

    def __init__(self, case):
        self.called = []
        for name in ('attach', 'start', 'take_over'):
            patcher = patch.object(attaching, name, lambda *args, name=name, **named: self.record(name))
            patcher.start()
            case.addCleanup(patcher.stop)
        case.addCleanup(lambda: case.assertEqual(self.called, [], 'a daemon was started, attached or taken over'))

    def record(self, name):
        self.called.append(name)
        raise AssertionError(f'attach.{name} was called')


# The parsers, as their help prints them.

def parsers() -> dict:
    """Each command's path ('' for tureen itself, 'collections add') and its parser."""
    found = {}

    def walk(parser, path):
        found[path] = parser
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    walk(child, f'{path} {name}'.strip())
    walk(cli.parser(VERSION), '')
    return found


def helped(path: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main([*path.split(), '--help'], VERSION)
    assert status == statuses.OK, err.getvalue()
    return out.getvalue()


def options_of(help_text: str) -> set:
    """The options a help lists: on its lines that begin, two spaces in, with an option."""
    found = set()
    for line in help_text.splitlines():
        if re.match(r'^  -', line):
            head = re.split(r'\s{2,}', line.strip())[0]
            found.update(re.findall(r'(?<![\w-])(--?[a-z][a-z-]*)', head))
    return found


def tree() -> dict:
    """Each path: its options (from its help) and its commands (`actions`) and the choices of its options."""
    made = {}
    for path, parser in parsers().items():
        actions = [name for action in parser._actions if isinstance(action, argparse._SubParsersAction)
                   for name in action.choices]
        choices = {action.option_strings[-1]: list(action.choices) for action in parser._actions
                   if action.option_strings and action.choices}
        made[path] = {'options': options_of(helped(path)), 'actions': actions, 'choices': choices}
    return made


def with_bridge(found: dict) -> dict:
    """The tree as the scripts and the manual page have it: with `tureen mcp`, which the launcher sends to the bridge
    before the parser is loaded (`names.BRIDGE`), so no help names it: a command with no options and none of its
    own (WP-142); and with `tureen quick-ask`, which it sends to the window (`names.QUICK_ASK`, WP-210), likewise."""
    made = dict(found)
    made[''] = {**found[''], 'actions': sorted([*found['']['actions'], names.MCP, names.QUICK_ASK])}
    for word in (names.MCP, names.QUICK_ASK):
        made[word] = {'options': set(), 'actions': [], 'choices': {}}
    return made


# The scripts, read as the tests read them.

def function_body(text: str, name: str) -> str:
    """The body of a shell function written `name()` at the start of a line, to its `}` at the start of a line."""
    found = re.search(rf'^{re.escape(name)}\(\)\s*\n?\s*{{\n(.*?)^}}', text, re.M | re.S)
    assert found, f'no function {name}'
    return found.group(1)


def bash_table(name: str) -> dict:
    """`_tureen_options` or `_tureen_actions` of the bash script: path to its words."""
    text = BASH.read_text()
    body = function_body(text, name)
    run_words = re.search(r"local run='([^']*)'", body)
    table = {}
    for path, words in re.findall(r"^\s+'([a-z -]*)'\) echo [\"']([^\"']*)[\"'] ;;$", body, re.M):
        table[path] = set(words.replace('$run', run_words.group(1) if run_words else '').split())
    return table


def zsh_function(path: str) -> str:
    return '_tureen' if not path else '_tureen__' + path.replace(' ', '_')


def zsh_table() -> dict:
    """Each path: the options its function's specs define, and the words of its commands."""
    text = ZSH.read_text()
    run_body = re.search(r'^_tureen_run=\((.*?)^\)', text, re.M | re.S).group(1)
    table = {}
    for path in with_bridge(tree()):
        name = zsh_function(path)
        if not re.search(rf'^{name}\(\)', text, re.M):
            continue
        body = function_body(text, name).replace('$_tureen_run', run_body)
        group = re.search(r'_tureen_group \S+ (.*)$', body, re.M)
        if group:  # a group's own options are those `_tureen_group` gives it
            body += function_body(text, '_tureen_group')
        options = set(re.findall(r"'(?:\([^)]*\))?\*?(--?[a-z][a-z-]*)", body))
        actions = group.group(1).split() if group else re.findall(r"^\s+'([a-z-]+):", body, re.M)
        table[path] = {'options': options, 'actions': set(actions)}
    return table


def fish_table() -> dict:
    """Each path: the options its `complete` lines give (`-l`, `-s`), and the plain words they offer (`-a`) when
    no count of arguments is asked for: its commands. The loops over commands are unrolled."""
    lines, unrolled, loop = FISH.read_text().splitlines(), [], None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('for command in '):
            loop = (shlex.split(stripped[len('for command in '):]), [])
        elif loop is not None and stripped == 'end':
            unrolled.extend(inner.replace('$command', each) for each in loop[0] for inner in loop[1])
            loop = None
        elif loop is not None:
            loop[1].append(stripped)
        else:
            unrolled.append(stripped)
    table: dict = {}
    for line in unrolled:
        if not line.startswith('complete -c tureen -n '):
            continue
        words = shlex.split(line)
        condition = shlex.split(words[words.index('-n') + 1])
        assert condition[0] == '__tureen_at', line
        path, counted = condition[1], len(condition) > 2
        entry = table.setdefault(path, {'options': set(), 'actions': set()})
        for flag, prefix in (('-l', '--'), ('-s', '-')):
            entry['options'].update(prefix + words[number + 1] for number, word in enumerate(words) if word == flag)
        if '-a' in words and not counted and '-l' not in words and '-s' not in words:
            entry['actions'].update(words[words.index('-a') + 1].split())
    return table


class KeptInStepTests(unittest.TestCase):
    """Every command, command of a group and option of the parsers is in each script and in the manual page, and no
    script offers one the parsers do not have."""

    @classmethod
    def setUpClass(cls):
        cls.tree = with_bridge(tree())

    def test_the_tree_is_read_from_the_help(self):
        self.assertEqual(tree()['']['actions'], list(names.COMMANDS))
        self.assertEqual(self.tree['']['actions'], sorted([*names.COMMANDS, names.MCP, names.QUICK_ASK]))
        self.assertEqual(self.tree['chat']['options'] >= {'-h', '--help', '--host', '--continue', '--ask-window', '--no-log'},
                         True)
        self.assertIn('-o', self.tree['image']['options'])
        self.assertNotIn(names.COMPLETE, self.tree['']['actions'])

    def test_the_search_provider_is_in_no_script_and_not_in_the_manual_page(self):
        self.assertNotIn(names.SEARCH_PROVIDER, self.tree['']['actions'])
        for path in (BASH, ZSH, FISH, MAN):
            with self.subTest(path=path.name):
                self.assertNotIn('search-provider', path.read_text().replace('\\-', '-'))

    def test_bash_has_each_command_and_option(self):
        options, actions = bash_table('_tureen_options'), bash_table('_tureen_actions')
        self.assertEqual(set(options), set(self.tree))
        for path, found in self.tree.items():
            with self.subTest(path=path):
                self.assertEqual(options[path], found['options'])
                self.assertEqual(actions.get(path, set()), set(found['actions']))

    def test_zsh_has_each_command_and_option(self):
        table = zsh_table()
        self.assertEqual(set(table), set(self.tree))
        for path, found in self.tree.items():
            with self.subTest(path=path):
                self.assertEqual(table[path]['options'], found['options'])
                self.assertEqual(table[path]['actions'], set(found['actions']))

    def test_fish_has_each_command_and_option(self):
        table = fish_table()
        for path, found in self.tree.items():
            with self.subTest(path=path):
                entry = table.get(path, {'options': set(), 'actions': set()})
                self.assertEqual(entry['options'], found['options'])
                self.assertEqual(entry['actions'], set(found['actions']))
        self.assertEqual(set(table) - set(self.tree), set())

    def test_each_script_offers_the_fixed_values_the_parsers_take(self):
        roles = [name for name, kind in BUILTIN_ROLES if kind in ('chat', 'decision', 'image')]
        for script in (BASH, ZSH, FISH):
            text = script.read_text()
            with self.subTest(script=script.name):
                for path, found in self.tree.items():
                    for option, choices in found['choices'].items():
                        self.assertIn(' '.join(choices), text, f'{path} {option}')
                self.assertIn(' '.join(SKIPPABLE), text)
                self.assertIn(' '.join(skills.PLACES), text)
                self.assertNotIn('execute', text)
                for role in roles:
                    self.assertIn(role, text)

    def test_each_script_calls_the_helper_with_its_errors_discarded(self):
        for script in (BASH, ZSH, FISH):
            text = script.read_text()
            with self.subTest(script=script.name):
                calls = [line for line in text.splitlines()
                         if 'tureen complete' in line and not line.lstrip().startswith('#')]
                self.assertTrue(calls)
                for call in calls:
                    self.assertIn('2>/dev/null', call)
                for what in ('hosts', 'collections', 'tools', 'sessions', 'settings', 'recipes', 'agents', 'skills'):
                    self.assertTrue(re.search(rf'names {what}\b', text), what)
                for kind in ('chat', 'decision', 'image'):
                    self.assertTrue(re.search(rf'(names {kind}-roles|roles {kind}\b)', text), kind)
                self.assertNotIn('names models', text)

    def test_the_manual_page_names_each_command_and_long_option(self):
        text = MAN.read_text().replace('\\-', '-')
        for path, found in self.tree.items():
            with self.subTest(path=path):
                self.assertIn(f'tureen {path}'.strip(), text)
                for option in found['options']:
                    if option.startswith('--'):
                        self.assertRegex(text, rf'(?<![\w-]){re.escape(option)}(?![\w-])')
        for section in ('NAME', 'SYNOPSIS', 'DESCRIPTION', 'COMMANDS', 'APPROVAL', '"EXIT STATUS"', 'OUTPUT',
                        '"THE ACTIVITY"', 'FILES', 'ENVIRONMENT', 'EXAMPLES', '"SEE ALSO"'):
            self.assertIn(f'.SH {section}\n', text)
        for status in (statuses.OK, statuses.FAILED, statuses.USAGE, statuses.REFUSED, statuses.LIMIT,
                       statuses.NO_SERVICE, statuses.INTERRUPTED):
            self.assertIn(f'.B {status}\n', text)
        for word in ('XDG_RUNTIME_DIR', 'TUREEN_DEBUG', 'activity.keep_days', 'activity.record_commands'):
            self.assertIn(word, text)

    @unittest.skipUnless(shutil.which('groff'), 'groff is not installed')
    def test_the_manual_page_renders_without_a_warning(self):
        made = subprocess.run(['groff', '-man', '-Tutf8', '-ww', '-z', str(MAN)], capture_output=True, text=True,
                              timeout=60)
        self.assertEqual((made.returncode, made.stderr), (0, ''))


class SyntaxTests(unittest.TestCase):
    """Each script read by its own shell, without running it."""

    def check(self, shell, *argv):
        if shutil.which(shell) is None:
            self.skipTest(f'{shell} is not installed, so its script was not checked')
        made = subprocess.run([shell, *argv], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual((made.returncode, made.stderr), (0, ''))

    def test_bash(self):
        self.check('bash', '-n', str(BASH))

    def test_zsh(self):
        self.check('zsh', '-n', str(ZSH))

    def test_fish(self):
        self.check('fish', '--no-execute', str(FISH))


# A stand-in for `tureen` on the PATH of the bash child: `complete` records its arguments and prints names.
STUB = '''#!/bin/sh
[ "$1" = complete ] || exit 9
printf '%s\\n' "$*" >> "$STUB_LOG"
case $2 in
    hosts) printf '%s\\n' 'Lab Box' 'lab' "it's \\$HOME" ;;
    collections) printf '%s\\n' 'Notes' ;;
    tools) printf '%s\\n' 'list_models' ;;
    sessions) printf '%s\\n' 'abc-123' ;;
    settings) printf '%s\\n' 'activity.keep_days' ;;
    chat-roles) printf '%s\\n' 'poet' ;;
    recipes) printf '%s\\n' 'Weekly report' ;;
    agents) printf '%s\\n' 'Code review' ;;
    projects) printf '%s\\n' 'Garden survey' ;;
    skills) printf '%s\\n' 'sums' 'summary' ;;
    library-skills) printf '%s\\n' 'mine' ;;
    variables) [ "$3" = 'Weekly report' ] && printf '%s\\n' 'topic=' 'tone=' ;;
esac
'''

# Runs in the bash child: each case's words, the last the one completed, and what COMPREPLY then holds.
DRIVER = '''source "$1"
shift
while IFS= read -r line; do
    eval "COMP_WORDS=($line)"
    COMP_CWORD=$(( ${#COMP_WORDS[@]} - 1 ))
    COMPREPLY=()
    _tureen
    for reply in "${COMPREPLY[@]}"; do
        printf '%s\\x1f' "$reply"
    done
    printf '\\n'
done
'''


@unittest.skipUnless(shutil.which('bash'), 'bash is not installed')
class BashTests(unittest.TestCase):
    """The bash script's function, called as bash-completion calls it, in a `bash --norc` child."""

    def complete(self, *cases):
        """For each case (the command line's words, the last being completed): what COMPREPLY holds, and what the
        stub was asked."""
        with tempfile.TemporaryDirectory(dir=BASES[0]) as base:
            folder = os.path.join(base, 'bin')
            os.makedirs(folder)
            stub = os.path.join(folder, 'tureen')
            Path(stub).write_text(STUB)
            os.chmod(stub, 0o755)
            log = os.path.join(base, 'asked')
            Path(log).touch()
            driver = os.path.join(base, 'driver.sh')
            Path(driver).write_text(DRIVER)
            lines = ''.join(' '.join(shlex.quote(word) for word in case) + '\n' for case in cases)
            made = subprocess.run(['bash', '--norc', '--noprofile', driver, str(BASH)], input=lines,
                                  capture_output=True, text=True, timeout=60, cwd=base,
                                  env={'PATH': f'{folder}:/usr/bin:/bin', 'STUB_LOG': log, 'HOME': base})
            self.assertEqual((made.returncode, made.stderr), (0, ''))
            replies = [line.split('\x1f')[:-1] for line in made.stdout.splitlines()]
            return replies, Path(log).read_text().splitlines()

    def test_commands_options_and_fixed_values(self):
        replies, asked = self.complete(['tureen', ''], ['tureen', 'co'], ['tureen', 'collections', ''],
                                       ['tureen', 'collections', 'create', '--'], ['tureen', 'chat', '--yes', 'p'],
                                       ['tureen', 'models', '--kind', ''], ['tureen', 'image', '--role', ''],
                                       ['tureen', 'chat', '--system', ''], ['tureen', 'chat', '--model', ''],
                                       ['tureen', 'mcp', ''], ['tureen', 'mcp', '-'], ['tureen', 'qu'],
                                       ['tureen', 'quick-ask', ''], ['tureen', 'quick-ask', '-'])
        self.assertEqual(replies[0], sorted([*names.COMMANDS, names.MCP, names.QUICK_ASK]))
        self.assertEqual(replies[1], ['collections'])
        self.assertEqual(replies[2], ['list', 'create', 'add', 'build', 'delete'])
        self.assertEqual(replies[3], ['--help', '--host', '--model', '--json'])
        self.assertEqual(replies[4], ['paid'])
        self.assertEqual(replies[5], ['chat', 'decision', 'image', 'embedding'])
        self.assertEqual(replies[6], ['illustrator'])  # and the image roles the user added, of which the stub has none
        # Free text, a model, which is not completed, and after `mcp`, which takes nothing.
        self.assertEqual(replies[7:11], [[], [], [], []])
        # The word the window takes (WP-210), which takes nothing after it either.
        self.assertEqual(replies[11:], [['quick-ask'], [], []])
        self.assertEqual(asked, ['complete image-roles '])  # nothing else asks Tureen

    def test_names_come_from_the_helper_each_quoted_as_one_word(self):
        replies, asked = self.complete(['tureen', 'chat', '--host', 'La'], ['tureen', 'chat', '--host', '=', ''],
                                       ['tureen', 'search', ''], ['tureen', 'search', 'Notes', ''],
                                       ['tureen', 'tools', 'call', ''], ['tureen', 'chat', '--continue', ''],
                                       ['tureen', 'settings', 'get', ''], ['tureen', 'hosts', 'test', "'La"],
                                       ['tureen', 'decide', '--state', 'x', '--host', 'La\\ B'],
                                       ['tureen', 'chat', '--role', ''], ['tureen', 'chat', '--role', 'p'])
        self.assertEqual(replies[0], ['Lab\\ Box', 'lab', "it\\'s\\ \\$HOME"])
        self.assertEqual(replies[1], replies[0])
        self.assertEqual(replies[2], ['Notes'])
        self.assertEqual(replies[3], [])  # the query
        self.assertEqual(replies[4:7], [['list_models'], ['abc-123'], ['activity.keep_days']])
        self.assertEqual(asked, ['complete hosts La', 'complete hosts ', 'complete collections ',
                                 'complete tools ', 'complete sessions ', 'complete settings ',
                                 'complete hosts La', 'complete hosts La B', 'complete chat-roles ',
                                 'complete chat-roles p'])
        # The built-in roles of the kind and those the user added; the planner is built in from WP-289.
        self.assertEqual(replies[9:], [['writer', 'orchestrator', 'planner', 'poet'], ['planner', 'poet']])
        # Each reply, read back by bash as a word, is the name itself.
        for quoted, name in zip(replies[0], ['Lab Box', 'lab', "it's $HOME"]):
            made = subprocess.run(['bash', '--norc', '--noprofile', '-c', f'printf %s {quoted}'], capture_output=True,
                                  text=True, timeout=60, env={'PATH': '/usr/bin:/bin'})
            self.assertEqual(made.stdout, name)

    def test_recipes_their_variables_and_files(self):
        replies, asked = self.complete(['tureen', 'recipe', ''], ['tureen', 'recipe', 'run', ''],
                                       ['tureen', 'recipe', 'run', 'Weekly\\ report', '--var', ''],
                                       ['tureen', 'recipe', 'run', "'Weekly report'", '--var', 'x=1', '--var', 't'],
                                       ['tureen', 'recipe', 'run', '--file', 'dri'],
                                       ['tureen', 'recipe', 'run', '--file', 'driver.sh', '--var', ''],
                                       ['tureen', 'recipe', 'import', 'dri'],
                                       ['tureen', 'recipe', 'export', 'Weekly\\ report', '-o', 'dri'],
                                       ['tureen', 'recipe', 'show', 'W'], ['tureen', 'recipe', 'run', '--'])
        self.assertEqual(replies[0], ['list', 'show', 'run', 'import', 'export'])
        self.assertEqual(replies[1], ['Weekly\\ report'])
        self.assertEqual(replies[2:4], [['topic=', 'tone='], ['topic=', 'tone=']])
        self.assertEqual(replies[4:8], [['driver.sh'], [], ['driver.sh'], ['driver.sh']])
        self.assertEqual(replies[8], ['Weekly\\ report'])
        self.assertEqual(replies[9], ['--help', '--file', '--name', '--var', '--explain', '--folder',
                                      '--allow-folder', '--project', '--json', '--trace', '--no-stream', '--yes', '--ask-window',
                                      '--save', '--no-log'])
        self.assertEqual(asked, ['complete recipes ', 'complete variables Weekly report ',
                                 'complete variables Weekly report t', 'complete variables driver.sh ',
                                 'complete recipes W'])

    def test_saved_agents_their_commands_and_run_s_agent(self):
        replies, asked = self.complete(['tureen', 'agents', ''], ['tureen', 'agents', 'show', ''],
                                       ['tureen', 'agents', 'export', 'C'], ['tureen', 'agents', 'delete', ''],
                                       ['tureen', 'agents', 'import', 'dri'], ['tureen', 'agents', 'delete', '--'],
                                       ['tureen', 'run', '--agent', ''], ['tureen', 'run', '--agent', '=', ''])
        self.assertEqual(replies[0], ['list', 'show', 'import', 'export', 'delete'])
        self.assertEqual(replies[1:4], [['Code\\ review']] * 3)
        self.assertEqual(replies[4], ['driver.sh'])
        self.assertEqual(replies[5], ['--help', '--yes-delete'])
        self.assertEqual(replies[6:], [['Code\\ review']] * 2)
        self.assertEqual(asked, ['complete agents ', 'complete agents C', 'complete agents ', 'complete agents ',
                                 'complete agents '])

    def test_projects_and_the_commands_that_make_a_session_in_one(self):
        named = [['tureen', *command, '--project', ''] for command in (('chat',), ('decide',), ('image',), ('run',), ('recipe', 'run'))]
        replies, asked = self.complete(['tureen', 'projects', ''], ['tureen', 'projects', 'list', '--'], *named,
                                       ['tureen', 'run', '--project', '=', 'G'])
        self.assertEqual(replies, [['list', 'plans', 'plan'], ['--help', '--json'], *[['Garden\\ survey']] * 6])
        self.assertEqual(asked, [*['complete projects '] * 5, 'complete projects G'])
        replies, asked = self.complete(*(['tureen', 'projects', action, ''] for action in ('plans', 'plan')),
                                       ['tureen', 'projects', 'plan', 'Heron', ''], ['tureen', 'projects', 'plans', '--'], ['tureen', 'projects', 'plan', '--'])
        self.assertEqual(replies, [*[['Garden\\ survey']] * 2, [], ['--help', '--all', '--json'], ['--help', '--version', '--json']])
        self.assertEqual(asked, ['complete projects '] * 2)

    def test_skills_their_commands_and_places(self):
        replies, asked = self.complete(['tureen', 'skills', ''], ['tureen', 'skills', 'show', ''],
                                       ['tureen', 'skills', 'on', 's'], ['tureen', 'skills', 'off', ''],
                                       ['tureen', 'skills', 'on', '--place', 'claude', ''],
                                       ['tureen', 'skills', 'on', '--place', ''],
                                       ['tureen', 'skills', 'list', '--place', 'c'], ['tureen', 'skills', 'show', '--'],
                                       ['tureen', 'skills', 'list', ''], ['tureen', 'skills', 'on', 'sums', ''],
                                       ['tureen', 'skills', 'show', '--place', ''],
                                       ['tureen', 'skills', 'list', '--place', 'p'], ['tureen', 'skills', 'list', '--'],
                                       ['tureen', 'run', '--skill', 'summ'], ['tureen', 'run', '--skill', '=', ''])
        self.assertEqual(replies[0], ['list', 'show', 'on', 'off', 'add', 'update', 'remove', 'check', 'search'])
        self.assertEqual(replies[1:5], [['sums', 'summary']] * 4)
        self.assertEqual(replies[5:7], [list(skills.PLACES), ['claude', 'codex']])
        self.assertEqual(replies[7], ['--help', '--place', '--folder', '--no-text', '--json'])
        self.assertEqual(replies[8:10], [[], []])
        self.assertEqual(replies[10:13], [[*skills.PLACES, skills.PROJECT], ['project'],
                                          ['--help', '--place', '--folder', '--json']])
        self.assertEqual(replies[13:], [['sums', 'summary']] * 2)  # the stand-in gives every name
        self.assertEqual(asked, ['complete skills ', 'complete skills s', 'complete skills ', 'complete skills ',
                                 'complete skills summ', 'complete skills '])

    def test_skills_brought_in_updated_and_removed(self):
        """WP-311: `--yes` takes no value there, as it does in every command that starts a run."""
        replies, asked = self.complete(
            ['tureen', 'skills', 'add', 'dri'], ['tureen', 'skills', 'add', '--yes', 'dri'], ['tureen', 'skills', 'add', '--from', ''],
            ['tureen', 'skills', 'add', '--skill', ''], ['tureen', 'skills', 'add', '--skill', 'a', 'dri'],
            ['tureen', 'skills', 'add', '--'], ['tureen', 'skills', 'update', '--yes', ''], ['tureen', 'skills', 'remove', '--yes', '--d'],
            ['tureen', 'skills', 'remove', ''], ['tureen', 'skills', 'remove', '--yes', 'mine', ''], ['tureen', 'skills', 'check', 'mine', 'm'],
            ['tureen', 'skills', 'search', '--sort', ''], ['tureen', 'skills', 'search', '--page', ''], ['tureen', 'skills', 'search', ''],
            ['tureen', 'run', '--yes', 'p'])
        self.assertEqual(replies[:5], [['driver.sh'], ['driver.sh'], ['zip', 'folder', 'github'], [], ['driver.sh']])
        self.assertEqual(replies[5], ['--help', '--from', '--skill', '--yes', '--replace', '--no-text', '--json'])
        self.assertEqual(replies[6:11], [['mine'], ['--delete'], ['mine'], [], ['mine']])
        self.assertEqual(replies[11:], [['stars', 'recent'], [], [], ['paid']])
        self.assertEqual(asked, ['complete library-skills '] * 2 + ['complete library-skills m'])

    def test_files_where_an_option_takes_a_file(self):
        replies, asked = self.complete(['tureen', 'chat', '--image', 'dri'],
                                       ['tureen', 'tools', 'call', 'x', '--args', '@dri'],
                                       ['tureen', 'collections', 'add', 'Notes', 'dri'])
        self.assertEqual(replies, [['driver.sh'], ['@driver.sh'], ['driver.sh']])
        self.assertEqual(asked, [])

    def test_the_settings_file_s_commands_their_options_and_files(self):
        replies, asked = self.complete(['tureen', 'settings', ''], ['tureen', 'settings', 'ex'],
                                       ['tureen', 'settings', 'export', '-'],
                                       ['tureen', 'settings', 'export', '-o', 'dri'],
                                       ['tureen', 'settings', 'import', '-'], ['tureen', 'settings', 'import', 'dri'],
                                       ['tureen', 'settings', 'import', 'driver.sh', ''])
        self.assertEqual(replies[:2], [['list', 'get', 'model', 'export', 'import'], ['export']])
        self.assertEqual(replies[2:], [['-h', '--help', '-o', '--output'], ['driver.sh'], ['-h', '--help', '--json'],
                                       ['driver.sh'], []])
        self.assertEqual(asked, [])  # nothing of the settings file asks Tureen

    def test_a_model_s_settings_complete_their_options_and_the_word_that_removes_the_size(self):
        replies, asked = self.complete(['tureen', 'settings', 'model', '-'],
                                       ['tureen', 'settings', 'model', '--context-size', ''],
                                       ['tureen', 'settings', 'model', '--fallback', ''])
        self.assertEqual(replies, [['-h', '--help', '--host', '--model', '--context-size', '--fallback', '--json'],
                                   ['none'], ['none']])
        self.assertEqual(asked, [])


class HelperTests(Case):
    """`tureen complete` against a daemon the test started: one name a line, each kind from its Read call."""

    def complete(self, *argv):
        status, out, err, seconds = run(['complete', *argv], **self.options())
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertLess(seconds, BOUNDED)
        return out.splitlines()

    def test_each_kind_of_name(self):
        self.add_host('Lab Box', shortName='lab')
        self.add_host('Spare', 'http://127.0.0.2:11434')
        self.client().connection.call('test/collection', {'name': 'Notes'}, WAIT)
        status, _out, err, _seconds = run(['tools', 'call', 'list_models', '--args', '{"kind": "collections"}'],
                                          **self.options())
        self.assertEqual(status, statuses.OK, err)
        client = self.client()
        hosts = client.list_hosts()['hosts']
        self.assertEqual(self.complete('hosts'), list(dict.fromkeys(
            name for host in hosts for name in (host.get('shortName'), host['name']) if name)))
        self.assertIn('Lab Box', self.complete('hosts'))
        self.assertEqual(self.complete('collections'), ['Notes'])
        self.assertEqual(self.complete('tools'), [tool['name'] for tool in client.list_tools()['tools']])
        # An outside client's session (WP-138), made by a call of a scripted MCP client through the door.
        outside = McpClient(attaching.socket_path(self.runtime), name='Editor')
        try:
            outside.initialize(name='Editor')
            outside.tool('list_models', {})
        finally:
            outside.close()
        mcp = [session['contextId'] for session in client.list_sessions({'origin': 'mcp'})['sessions']]
        self.assertEqual(len(mcp), 1)
        listed = [session['contextId'] for origin in ('window', 'cli', 'mcp')
                  for session in client.list_sessions({'origin': origin, 'limit': 100})['sessions']]
        self.assertTrue(set(listed) - set(mcp))
        self.assertEqual(self.complete('sessions'), listed)
        self.assertIn(mcp[0], self.complete('sessions'))
        self.assertEqual(self.complete('settings'), list(client.get_settings({})['values']))
        self.assertIn('activity.keep_days', self.complete('settings'))
        # The roles the user added, of each kind; the built-in ones are the scripts' own.
        self.assertEqual(self.complete('chat-roles'), [])
        client.connection.call('test/role', {'name': 'poet', 'kind': 'chat'}, WAIT)
        self.assertEqual((self.complete('chat-roles'), self.complete('decision-roles')), (['poet'], []))

    def test_recipes_and_a_recipe_s_variables(self):
        client = self.client()
        self.assertEqual(self.complete('recipes'), [])
        for name in ('Weekly report', 'Wider'):
            client.put_recipe({'document': {'format': 1, 'name': name, 'prompt': 'Say {{topic}} {{tone}}.',
                                            'variables': [{'name': 'topic', 'type': 'text'},
                                                          {'name': 'tone', 'type': 'text', 'default': 'plain'}]}})
        self.assertEqual(sorted(self.complete('recipes')), ['Weekly report', 'Wider'])
        self.assertEqual(self.complete('recipes', 'Wee'), ['Weekly report'])
        self.assertEqual(self.complete('variables', 'weekly report'), ['topic=', 'tone='])
        self.assertEqual(self.complete('variables', 'Weekly report', 'to'), ['topic=', 'tone='])
        self.assertEqual(self.complete('variables', 'Weekly report', 'top'), ['topic='])
        self.assertEqual(self.complete('variables', 'Nothing'), [])
        self.assertEqual(self.complete('variables'), [])

    def test_saved_agents(self):
        client = self.client()
        self.assertEqual(self.complete('agents'), [])
        for name in ('Code review', 'Copy editor'):
            client.put_agent({'document': {'format': 1, 'name': name}})
        self.assertEqual(sorted(self.complete('agents')), ['Code review', 'Copy editor'])
        self.assertEqual(self.complete('agents', 'Code'), ['Code review'])

    def test_projects_that_are_active(self):
        client = self.client()
        self.assertEqual(self.complete('projects'), [])
        for name in ('Garden survey', 'Gate', 'Gone'):
            made = client.put_project({'name': name})['project']['id']
        client.put_project({'id': made, 'archived': True})  # none is started in an archived one
        self.assertEqual(sorted(self.complete('projects')), ['Garden survey', 'Gate'])
        self.assertEqual(self.complete('projects', 'Gar'), ['Garden survey'])

    def test_a_project_whose_name_begins_with_a_dash_is_not_offered_and_the_error_says_how_it_is_given(self):
        client = self.client()
        for name in ('-x', '--json', 'x-ray'):
            client.put_project({'name': name})
        self.assertEqual((self.complete('projects'), self.complete('projects', '-')), (['x-ray'], []))
        words = 'tureen: A name that begins with a dash is given with an equals sign: --project=-x\n'
        for argv in (['chat', 'Hi.', '--project', '-x'], ['recipe', 'run', 'Asked', '--project', '--json']):
            with patch.object(sys, 'stderr', io.StringIO()) as err:
                self.assertEqual(cli.main(argv, '0.0-test'), 2)
            self.assertTrue(err.getvalue().endswith(words), err.getvalue())
        with patch.object(sys, 'stderr', io.StringIO()) as err:
            self.assertEqual(cli.main(['chat', 'Hi.', '--host'], '0.0-test'), 2)
        self.assertNotIn(words, err.getvalue())

    def test_skills(self):
        self.assertEqual(self.complete('skills'), [])
        for name in ('sums', 'summary', 'other'):
            write_skill(os.path.join(self.data, 'skills'), name, {'name': name, 'description': 'Does it.'})
        self.assertEqual(sorted(self.complete('skills')), ['other', 'summary', 'sums'])
        self.assertEqual(sorted(self.complete('skills', 'sum')), ['summary', 'sums'])
        self.assertEqual(sorted(self.complete('library-skills', 'sum')), ['summary', 'sums'])

    def test_a_prefix_keeps_the_names_that_begin_with_it(self):
        self.add_host('Lab Box', shortName='lab')
        self.add_host('Spare', 'http://127.0.0.2:11434')
        self.assertEqual(self.complete('hosts', 'La'), ['Lab Box'])
        self.assertEqual(self.complete('hosts', 'l'), ['lab'])
        self.assertEqual(self.complete('hosts', 'x'), [])
        self.assertEqual(self.complete('tools', 'list_'), ['list_models'])

    def test_what_it_does_not_complete_prints_nothing(self):
        for argv in ((), ('models',), ('nothing',), ('hosts', 'L', 'more')):
            with self.subTest(argv=argv):
                self.assertEqual(self.complete(*argv), [])

    def test_a_name_that_would_work_a_terminal_is_left_out_not_changed(self):
        for name in ('Notes', 'Evil\x1b[31m', 'Two\nlines', 'Tab\tbed', 'Turned‮names'):
            self.client().connection.call('test/collection', {'name': name}, WAIT)
        self.assertEqual(self.complete('collections'), ['Notes'])

    def test_a_command_tureens_agent_started_completes_too(self):
        said = self.client().connection.call('test/command', {'version': VERSION, 'argv': ['complete', 'tools']},
                                             WAIT)
        self.assertEqual((said['status'], said['err']), (statuses.OK, ''))
        self.assertEqual(said['out'].splitlines(), [tool['name'] for tool in self.client().list_tools()['tools']])


class SafeTests(unittest.TestCase):
    """What the helper prints of what the daemon gave: only names a shell can take as they are."""

    def printed(self, given, encoding='utf-8'):
        out = io.TextIOWrapper(io.BytesIO(), encoding=encoding, newline='\n')
        with patch.object(complete, 'names', lambda *_args: list(given)):
            self.assertEqual(complete.main(['hosts'], VERSION, {}, out), 0)
        out.flush()
        return out.buffer.getvalue().decode(encoding).splitlines()

    def test_unsafe_names_are_dropped_and_safe_ones_kept_as_they_are(self):
        given = ['Lab Box', "it's $HOME", 'Café', 'Evil\x1b[31m', 'two\nlines', 'tab\tbed', 'bell\x07', 'del\x7f',
                 'c1\x85', 'sep ', 'turned‮', 'isolate⁦', 'lone\ud800', '', None, 7, 'Lab Box']
        self.assertEqual(self.printed(given), ['Lab Box', "it's $HOME", 'Café'])

    def test_a_name_the_output_cannot_hold_is_dropped(self):
        self.assertEqual(self.printed(['Café', 'plain'], 'ascii'), ['plain'])

    def test_a_failure_prints_nothing_and_is_status_0(self):
        def failing(*_args):
            raise OSError('gone')
        out = io.StringIO()
        with patch.object(complete, 'names', failing):
            self.assertEqual(complete.main(['tools'], VERSION, {}, out), 0)
        self.assertEqual(out.getvalue(), '')


class NoDaemonTests(unittest.TestCase):
    """With no daemon running, the helper prints nothing, within its bound, and starts, attaches to and takes over
    nothing: no socket, lock or database appears in the test's folders, and no process is started."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        NeverStarted(self)

    def complete(self, **options):
        before = files_under(self.base)
        status, out, err, seconds = run(['complete', 'tools'], command=['/nonexistent/recorder'], **options)
        self.assertEqual((status, out, err), (statuses.OK, '', ''))
        self.assertEqual(files_under(self.base), before)
        self.assertEqual(ours(self.base), [])
        return seconds

    def options(self):
        return {'runtime': self.runtime, 'data': self.data}

    def test_nothing_there(self):
        self.assertLess(self.complete(**self.options()), QUICK)
        self.assertEqual(os.listdir(self.base), [])

    def test_a_socket_left_behind_with_no_daemon(self):
        os.makedirs(self.runtime, 0o700)
        left = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        left.bind(attaching.socket_path(self.runtime))
        left.close()
        Path(attaching.lock_path(self.runtime)).touch()
        self.assertLess(self.complete(**self.options()), QUICK)

    def test_a_socket_systemd_listens_on_is_not_connected_to(self):
        # A daemon that is not running, whose socket systemd holds: a connection would start it.
        os.makedirs(self.runtime, 0o700)
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listening.close)
        listening.bind(attaching.socket_path(self.runtime))
        listening.listen(4)
        self.assertLess(self.complete(**self.options()), QUICK)
        listening.setblocking(False)
        with self.assertRaises(BlockingIOError):
            listening.accept()

    def test_a_daemon_that_does_not_answer_is_given_up_within_the_bound(self):
        os.makedirs(self.runtime, 0o700)
        held = locks.Lock(attaching.lock_path(self.runtime))
        self.assertTrue(held.take())
        self.addCleanup(held.release)
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listening.close)
        listening.bind(attaching.socket_path(self.runtime))
        listening.listen(4)
        seconds = self.complete(**self.options())
        self.assertLess(seconds, BOUNDED)
        self.assertGreaterEqual(seconds, complete.SECONDS - 0.2)

    def test_no_runtime_folder_and_none_of_the_users(self):
        users = os.path.join(self.base, 'users')
        with patch.dict(os.environ), patch.object(attaching, 'RUN_USER', users):
            os.environ.pop('XDG_RUNTIME_DIR', None)
            self.assertLess(self.complete(data=self.data), QUICK)
        self.assertFalse(os.path.exists(users))


class OtherVersionTests(unittest.TestCase):
    """A daemon of an earlier or a later version is neither asked to make way nor disturbed."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.addCleanup(self.end_processes)

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def serve(self, version):
        out = open(os.path.join(self.base, 'daemon.out'), 'w+')
        self.addCleanup(out.close)
        process = subprocess.Popen([sys.executable, str(CHILD), '--version', version, '--runtime', self.runtime,
                                    '--data', self.data, '--grace', '0.5'], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=out, cwd=ROOT)
        self.addCleanup(process.wait, WAIT)
        self.addCleanup(lambda: process.poll() is None and signal_exactly(process.pid, self.base, signal.SIGTERM))
        end = time.monotonic() + WAIT
        while True:
            try:
                connection = Connection.open(attaching.socket_path(self.runtime), hello('test', version, 'window'))
                break
            except OSError:
                self.assertLess(time.monotonic(), end, 'The daemon did not serve')
                time.sleep(0.05)
        self.addCleanup(connection.close)
        return process, connection

    def check(self, served, mine):
        process, connection = self.serve(served)
        with patch.object(attaching, 'take_over', lambda *_args, **_named: self.fail('a take-over was asked')):
            status, _out, err, seconds = run(['complete', 'tools'], mine, runtime=self.runtime, data=self.data)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertLess(seconds, BOUNDED)
        self.assertIsNone(process.poll())
        self.assertFalse(connection.closed.is_set())
        log = Path(self.data, 'daemon.log').read_text()
        self.assertNotIn('takes this daemon over', log)
        self.assertNotIn(attaching.EXIT, log)

    def test_an_earlier_daemon_is_not_taken_over(self):
        self.check('0.1-test', '0.2-test')

    def test_a_later_daemon_is_left_alone(self):
        self.check('0.9-test', '0.2-test')


class LauncherTests(unittest.TestCase):
    """`tureen complete` through the real launcher, built from `tureen.in`: the command line's branch, with no daemon
    and with one the test started."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        package = os.path.join(self.base, 'tureen-launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', VERSION), ('@pkgdatadir@', package),
                           ('@localedir@', os.path.join(package, 'locale')),
                           ('@bindir@', os.path.join(self.base, 'no-bin'))):
            text = text.replace(key, value)
        self.launcher = os.path.join(package, 'launch')
        Path(self.launcher).write_text(text)
        self.env = dict(os.environ)
        for name in ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME'):
            self.env[name] = os.path.join(self.base, name.lower())
            os.makedirs(self.env[name], 0o700)
        self.runtime = attaching.runtime_folder(self.env)
        self.data = attaching.data_folder(self.env)
        self.addCleanup(self.end_processes)

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def launch(self, *argv):
        began = time.monotonic()
        made = subprocess.run([sys.executable, self.launcher, *argv], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, cwd=self.base, env=self.env, timeout=WAIT)
        return made, time.monotonic() - began

    def test_with_no_daemon_nothing_is_printed_or_started(self):
        before = files_under(self.base)
        made, _seconds = self.launch('complete', 'tools')
        self.assertEqual((made.returncode, made.stdout, made.stderr), (0, '', ''))
        self.assertEqual(files_under(self.base), before)
        self.assertEqual(ours(self.base), [])

    def test_with_a_daemon_its_names_are_printed(self):
        from src.engine.client import attached
        engine = attached(VERSION, self.runtime, self.data,
                          [sys.executable, str(CHILD), '--app', '--grace', '0.5'], kind='window')
        self.addCleanup(engine.close)
        made, _seconds = self.launch('complete', 'tools', 'list')
        self.assertEqual((made.returncode, made.stderr), (0, ''))
        self.assertEqual(made.stdout.splitlines(), [tool['name'] for tool in engine.list_tools()['tools']
                                                    if tool['name'].startswith('list')])


class InstallTests(unittest.TestCase):
    """`meson install` of the build folder into a folder of the test's own (`--destdir`): each file where its shell
    looks, and the manual page in section 1. The scripts that run after an install are skipped with a destination."""

    def test_each_file_is_installed_where_its_shell_looks(self):
        build = ROOT / '_build'
        if shutil.which('meson') is None or not (build / 'meson-info').is_dir():
            self.skipTest('no configured build folder (_build) and meson to install it with')
        options = json.loads(subprocess.run(['meson', 'introspect', str(build), '--buildoptions'], capture_output=True,
                                            text=True, timeout=120, check=True).stdout)
        value = {option['name']: option['value'] for option in options}
        with tempfile.TemporaryDirectory(dir=BASES[0]) as destination:
            made = subprocess.run(['meson', 'install', '-C', str(build), '--destdir', destination, '--no-rebuild',
                                   '--quiet'], capture_output=True, text=True, timeout=600, cwd=ROOT,
                                  stdin=subprocess.DEVNULL)
            self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
            root = Path(destination + value['prefix'])
            data = root / value['datadir']
            expected = {data / 'bash-completion' / 'completions' / 'tureen': BASH,
                        data / 'zsh' / 'site-functions' / '_tureen': ZSH,
                        data / 'fish' / 'vendor_completions.d' / 'tureen.fish': FISH,
                        root / value['mandir'] / 'man1' / 'tureen.1': MAN}
            for installed, source in expected.items():
                with self.subTest(installed=str(installed)):
                    self.assertEqual(installed.read_bytes(), source.read_bytes())
            for path in files_under(destination):
                self.assertTrue(path.startswith(destination + value['prefix']), path)


if __name__ == '__main__':
    unittest.main()
