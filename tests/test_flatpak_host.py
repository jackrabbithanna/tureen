"""Commands on this computer from the Flatpak with host access (step 7, WP-187, `tools.host`), against a fake session
bus: nothing is started on this computer and nothing is signalled. The guard (`host.start`, `host.arguments`): what
it builds for a command and for a git operation, each invariant's refusal, no way to give it a program; what
`HostCommand` is given (its working folder, arguments, descriptors, environment and flags); the ending (the limit
gives `HostCommandSignal` to the group with SIGKILL, the exit taken from `HostCommandExited`, a lost connection); the
start-up check's causes and words, the order of the cases (`contain.decide`) and the mode's record; the git tool's
second profile and its refusals; a folder of the file dialog; `agent.contain` off in the Flatpak; the prompt's limit.
`flatpak.FLATPAK_INFO` is faked where Tureen must take itself to be the Flatpak. The fix round (WP-187's review):
the Documents portal's version and a dialog folder's gate, the walk of the workspace's subfolders by the git tool,
the strict probe, the schema's kind, the guard's environment and Tureen's own folders, the bounded check, a
`HostCommand` without a number, the words, the git words' forms, the native install's folders."""
import os
import shutil
import signal
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from src import flatpak
from src.agent import loop, presets
from src.mcp_servers import DENIED
from src.context import estimate_tokens
from src.engine.folders import FolderCalls
from src.settings_registry import CONTAIN, DESCRIPTORS, HIDE_HOME
from src.tools import contain, host, paths, portal, runner
from src.tools import git as git_tool
from src.tools.types import ToolContext, ToolError
from test_new_agent import flatpak_faked

WAIT = 10.0
FACTS = host.Facts(snap=True, resolv='/run/systemd/resolve/stub-resolv.conf', python=True, git=(2, 43, 0),
                   landlock=6, documents=5)
PROBED = (b'snap=1\nresolv=/run/systemd/resolve/stub-resolv.conf\npython=1\nlandlock=6\ngit=git version 2.43.0\n'
          b'skills=none\nend=1\n')
HOST_MODE = contain.Check(contain.CONTAINED, sentence=host.sentence(FACTS), landlock=6, kind=contain.HOST,
                          facts=FACTS)


class FakeConnection:
    """`HostCommand` as `Gio.DBusConnection.call_with_unix_fd_list_sync` takes it: what it was given is kept, with the
    descriptors' targets; `bus.on_start(bus, pid, fds)` is what the 'command' does."""

    def __init__(self, bus):
        self.bus = bus

    def call_with_unix_fd_list_sync(self, name, path, interface, method, params, reply, flags, timeout, listed,
                                    cancellable):
        from gi.repository import GLib
        if self.bus.refuse is not None:
            raise self.bus.refuse
        cwd, argv, handles, envs, given = params.unpack()
        fds = {number: listed.get(index) for number, index in handles.items()}
        self.bus.next += 1
        pid = self.bus.next
        self.bus.started.append({'name': name, 'path': path, 'interface': interface, 'method': method,
                                 'cwd': bytes(cwd), 'argv': [bytes(word) for word in argv], 'fds': sorted(fds),
                                 'targets': {number: os.readlink(f'/proc/self/fd/{fd}') for number, fd in fds.items()},
                                 'env': dict(envs), 'flags': given, 'type': params.get_type_string()})
        self.bus.on_start(self.bus, pid, fds)
        return GLib.Variant('(u)', (pid,)), None


class FakeBus:
    """The host's connection, as `portal.Bus` is used for `host.HOST_SERVICE`."""

    def __init__(self, told, on_start=None, on_signal=None, owned=True, version=1, refuse=None, documents=5):
        self.told, self.on_start, self.on_signal = told, on_start or exits(0, b'done\n'), on_signal
        self.service = host.HOST_SERVICE
        self.connection = FakeConnection(self)
        self.started: list = []
        self.signals: list = []
        self.lost = False
        self.next = 500
        self.is_owned, self.number, self.refuse = owned, version, refuse
        self.documents, self.read = documents, []

    def say(self, name, *values, after=0.0):
        timer = threading.Timer(after, self.told, (name, values))
        timer.daemon = True
        timer.start()

    def closed(self):
        return self.lost

    def owned(self, name):
        if isinstance(self.is_owned, BaseException):
            raise self.is_owned
        return self.is_owned

    def version(self):
        if isinstance(self.number, BaseException):
            raise self.number
        return self.number

    def property(self, name, path, interface, key):
        self.read.append((name, path, interface, key))
        if isinstance(self.documents, BaseException):
            raise self.documents
        return self.documents

    def signal(self, pid, number, group):
        self.signals.append((pid, number, group))
        if self.on_signal is not None:
            self.on_signal(self, pid, number, group)

    def close(self):
        self.lost = True


def exits(status, output=b'', after=0.05):
    """A command that writes `output` and ends with the wait status `status`."""
    def started(bus, pid, fds):
        os.write(fds[1], output)
        for fd in fds.values():
            os.close(fd)
        bus.say('HostCommandExited', pid, status, after=after)
    return started


def holds(bus, pid, fds):
    """A command that runs until it is signalled (its output's descriptor held, as a child of it would)."""
    bus.kept = fds


def killed(bus, pid, number, group):
    for fd in getattr(bus, 'kept', {}).values():
        os.close(fd)
    bus.kept = {}
    bus.say('HostCommandExited', pid, number, after=0.05)


def holder(**given):
    made = {}

    def opener(told):
        made['bus'] = FakeBus(told, **given)
        return made['bus']
    found = portal.Portal(opener, host.HOST_EVENTS)
    found.made = made
    return found


class HostCase(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-host-tests-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = os.path.join(self.root, 'home')
        self.work = os.path.join(self.home, 'project')
        self.own = os.path.join(self.home, '.var', 'app', flatpak.APP_ID)
        for folder in (self.work, os.path.join(self.work, '.git'), self.own):
            os.makedirs(folder)
        self.addCleanup(paths.set_views, ())

    def folders(self, trust='trusted', network=False):
        return paths.Folders(self.work, (paths.Grant(self.work, trust, 1, network),), (self.own,))

    def contained(self, command='echo hi', network=False, found=contain.Scan(), rules=contain.Rules()):
        call = contain.Call(self.folders(network=network), self.home, self.work, network, True, rules=rules)
        return host.Contained(call, found, command, FACTS)


class GuardTests(HostCase):
    """The one guarded function (CF8): what it builds, and what it refuses."""

    def test_it_builds_the_profile_for_a_command_and_the_second_one_for_git(self):
        made = host.arguments(self.contained())
        self.assertEqual(made[0], '/usr/bin/bwrap')
        self.assertEqual(made[1:8], ['--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc'])
        for folder in ('/tmp', '/run', self.home, '/var/snap'):
            self.assertIn(['--tmpfs', folder], [made[index:index + 2] for index in range(len(made))])
        self.assertIn('--bind', made)
        self.assertEqual(made[made.index('--bind'):made.index('--bind') + 3], ['--bind', self.work, self.work])
        for flag in ('--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--new-session',
                     '--die-with-parent'):
            self.assertIn(flag, made)
        self.assertEqual(made[-4:], ['--', '/bin/sh', '-c', 'echo hi'])
        words = git_tool.front(host.GIT)[1:] + ['status', '--porcelain', '-z', '--ignore-submodules=all']
        made = host.arguments(host.GitCall(self.work, self.home, (self.own,), tuple(words), FACTS))
        tail = made[made.index('--') + 1:]
        self.assertEqual(tail[0], '/usr/bin/git')
        self.assertEqual(tail[1:], words)
        self.assertIn('--unshare-net', made)
        self.assertEqual([made[index + 1] for index, word in enumerate(made) if word == '--bind'], [self.work])
        self.assertNotIn('--ro-bind-try', made)

    def test_with_the_network_on_and_the_launcher_the_resolver_and_the_rules_come_in(self):
        rules = host.rules(6, [443], FACTS, (self.work, self.home))
        self.assertEqual(rules.python, '/usr/bin/python3')
        made = host.arguments(self.contained(network=True, rules=rules))
        self.assertNotIn('--unshare-net', made)
        self.assertIn(['--ro-bind-try', FACTS.resolv, FACTS.resolv],
                      [made[index:index + 3] for index in range(len(made))])
        tail = made[made.index('--') + 1:]
        self.assertEqual(tail[:4], ['/usr/bin/python3', '-I', '-S', '-c'])
        self.assertEqual(tail[-3:], ['/bin/sh', '-c', 'echo hi'])
        self.assertEqual(host.rules(6, [443], FACTS._replace(python=False), ()).python, None)

    def test_each_invariant_missing_is_refused_in_words(self):
        good = host.arguments(self.contained())
        writable = [self.work]

        def without(*words):
            made = list(good)
            for word in words:
                index = made.index(word)
                del made[index:index + (2 if word in ('--tmpfs',) else 1)]
            return made
        cases = {
            'not bwrap': (['/bin/sh'] + good[1:], 'is not /usr/bin/bwrap'),
            'pid': (without('--unshare-pid'), '--unshare-pid is missing'),
            'user': (without('--unshare-user'), '--unshare-user is missing'),
            'ipc': (without('--unshare-ipc'), '--unshare-ipc is missing'),
            'net': (without('--unshare-net'), 'the network is not unshared'),
            'parent': (without('--die-with-parent'), '--die-with-parent is missing'),
            'session': (without('--new-session'), '--new-session is missing'),
        }
        made = list(good)
        index = [i for i in range(len(made)) if made[i:i + 2] == ['--tmpfs', '/run']][0]
        del made[index:index + 2]
        cases['run'] = (made, '/run is not hidden')
        made = list(good)
        index = [i for i in range(len(made)) if made[i:i + 2] == ['--tmpfs', self.home]][0]
        del made[index:index + 2]
        cases['home'] = (made, f'{self.home} is not hidden')
        made = list(good)
        made[made.index('--')] = '--'
        made.insert(made.index('--'), '--share-net')
        cases['share'] = (made, 'not one of the profile')
        position = good.index('--')
        cases['home bound'] = (good[:position] + ['--ro-bind', self.home, self.home] + good[position:],
                               'would show the home folder')
        cases['ssh bound'] = (good[:position] + ['--ro-bind', '/srv/x', '/srv/x'] + good[position:],
                              'is not a folder of the run')
        cases['elsewhere'] = (good[:position] + ['--bind', self.work, '/srv'] + good[position:],
                              'bound at another place')
        cases['writable'] = (good[:position] + ['--bind', '/srv', '/srv'] + good[position:],
                             'not a writable folder of the run')
        cases['socket'] = (good[:position] + ['--ro-bind', '/run/user/1000', '/run/user/1000'] + good[position:],
                           'not a folder of the run')
        for name, (made, words) in cases.items():
            with self.subTest(case=name):
                why = host.invariants(made, self.home, False, writable, [])
                self.assertIsNotNone(why)
                self.assertIn(words, why)
        self.assertIsNone(host.invariants(good, self.home, False, writable, []))

    def test_with_no_skill_and_no_place_the_finished_profile_is_as_it_was(self):
        """Written before WP-301's second half."""
        call = contain.Call(self.folders(), self.home, self.work)
        # The test's folders are under /tmp, which the profile hides: another folder stands for it.
        with mock.patch.object(contain, 'HIDDEN', ('/run',)):
            sent, found, _where = host.prepared(call, FACTS)
        git = os.path.join(self.work, '.git')
        self.assertEqual(host.arguments(host.Contained(sent, found, 'ls', FACTS)), [
            '/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp', '--tmpfs',
            '/run', '--tmpfs', self.home, '--tmpfs', '/var/snap', '--bind', self.work, self.work, '--ro-bind', git, git,
            '--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--new-session', '--die-with-parent',
            '--cap-drop', 'ALL', '--chdir', self.work, '--', '/bin/sh', '-c', 'ls'])

    def test_a_shown_skill_a_place_and_a_project_s_skills_pass_the_guard_which_is_told_of_each(self):
        shown, project = os.path.join(self.own, 'skills', 'sums'), os.path.join(self.work, '.agents', 'skills')
        for folder in (shown, project):
            os.makedirs(folder)
        facts = FACTS._replace(skills='/etc/codex/skills')
        call = contain.Call(self.folders(), self.home, self.work, places=('/usr/share/skills',), skills=(shown,))
        with mock.patch.object(contain, 'HIDDEN', ('/run',)):
            sent, found, _where = host.prepared(call, facts)
        made = host.arguments(host.Contained(sent, found, 'ls', facts))
        print('\nThe host form with skills:', made)
        git, holds = os.path.join(self.work, '.git'), os.path.dirname(project)
        self.assertEqual(made[8:made.index('--unshare-user')], [
            '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', self.home, '--tmpfs', '/var/snap', '--tmpfs',
            '/etc/codex/skills', '--bind', self.work, self.work, '--bind', holds, holds, '--ro-bind', git, git, '--ro-bind', project, project,
            '--ro-bind', shown, shown])
        given = (made, self.home, False, [self.work], [])
        self.assertIsNone(host.invariants(*given, extra=[shown], own=[self.own]))
        self.assertIn(f'{shown} is bound, and is not a folder of the run', host.invariants(*given, own=[self.own]))
        # The library whole, or Tureen's data, is never one of them.
        for bad in (os.path.dirname(shown), self.own):
            wrong = [word if word != shown else bad for word in made]
            self.assertIsNotNone(host.invariants(wrong, self.home, False, [self.work], [], extra=[shown], own=[self.own]))
        os.rename(shown, shown + '-was')
        os.symlink(shown + '-was', shown)
        with mock.patch.object(contain, 'HIDDEN', ('/run',)), self.assertRaises(contain.Refused) as raised:
            host.prepared(call, facts)
        self.assertEqual(raised.exception.reason, contain.CHANGED)

    def test_the_runtime_s_own_folders_are_no_places_of_this_computer(self):
        system = host.HostSystem(FACTS._replace(skills='/srv/skills'))
        self.assertEqual([system.plain_folder(path) for path in ('/usr', '/usr/lib', '/etc', '/srv/skills', self.work)],
                         [False, False, False, True, True])

    def test_nothing_but_a_contained_call_or_a_git_operation_is_started(self):
        bus = FakeBus(lambda *_: None)
        for given in (['/bin/sh', '-c', 'true'], '/bin/true', None, {'argv': ['/usr/bin/bwrap']}):
            with self.subTest(given=given), self.assertRaises(contain.Refused) as raised:
                host.start(bus, given, {}, {})
            self.assertIn('Nothing but a contained command or a git operation', str(raised.exception))
        # What the walk found may not bind a place the run was not given, nor the home folder.
        for found in (contain.Scan(links=(os.path.join(self.home, '.ssh'),)), contain.Scan(gits=('/etc',))):
            with self.subTest(found=found), self.assertRaises(contain.Refused) as raised:
                host.start(bus, self.contained(found=found), {}, {})
            self.assertIn('would not hold', str(raised.exception))
        for words in (('fetch', 'origin'), ('push',), (*git_tool.front(host.GIT)[1:], 'push'),
                      (*git_tool.front(host.GIT)[1:], 'fetch'), (*git_tool.front(host.GIT)[1:], 'pull'),
                      ('--no-pager', 'config', '--file', '/x', '--list'), ('-c', 'core.hooksPath=/x', 'status')):
            with self.subTest(words=words), self.assertRaises(contain.Refused):
                host.start(bus, host.GitCall(self.work, self.home, (), words, FACTS), {}, {})
        self.assertEqual(bus.started, [])


class GuardFixTests(HostCase):
    """The guard's further checks (the fix round): the environment of the uncontained bubblewrap, Tureen's own folders
    in a bound folder, the git words' forms, this computer's tools in a writable folder, a read-only folder."""

    def test_the_environment_given_to_bwrap_is_checked_by_start_itself(self):
        bus = FakeBus(lambda *_: None)
        call = self.contained()

        class Text(str):
            pass
        for name in sorted(DENIED):  # the runner's own list, reused
            with self.subTest(name=name), self.assertRaises(contain.Refused) as raised:
                host.start(bus, call, {'PATH': host.HOST_PATH, name: 'x'}, {})
            self.assertIn('is never passed on to a command', str(raised.exception))
        for variables in ({'A': 1}, {b'A': 'x'}, {'A': None}, {'A': Text('x')}, {Text('A'): 'x'}, [('A', 'x')],
                          {'': 'x'}, {'A=B': 'x'}, {'A': 'x\0y'}):
            with self.subTest(variables=variables), self.assertRaises(contain.Refused):
                host.start(bus, call, variables, {})
        self.assertEqual(bus.started, [])
        self.assertIsNone(host._variables_fault(host.environment(None, None, self.home)[0]))

    def test_one_of_tureen_s_own_folders_in_a_bound_folder_needs_its_own_tmpfs_after_the_bind(self):
        inner = os.path.join(self.work, 'held')
        os.makedirs(inner)
        folders = paths.Folders(self.work, (paths.Grant(self.work, 'read_only', 1),), (self.own, inner))
        good = host.arguments(host.Contained(contain.Call(folders, self.home, self.work), contain.Scan(), 'ls', FACTS))
        bind = good.index('--ro-bind', 8)
        self.assertEqual(good[bind:bind + 3], ['--ro-bind', self.work, self.work])
        cover = [index for index in range(len(good)) if good[index:index + 2] == ['--tmpfs', inner]][0]
        self.assertGreater(cover, bind)
        self.assertIsNone(host.invariants(good, self.home, False, [], [self.work], own=[inner]))
        missing = good[:cover] + good[cover + 2:]
        self.assertIn('would show', host.invariants(missing, self.home, False, [], [self.work], own=[inner]))
        before = good[:8] + ['--tmpfs', inner] + missing[8:]
        self.assertIn('would show', host.invariants(before, self.home, False, [], [self.work], own=[inner]))
        # The guard is given them by the call: a list without the cover is never sent.
        with mock.patch.object(contain, 'arguments', return_value=missing[:missing.index('--') + 1]):
            with self.assertRaises(contain.Refused) as raised:
                host.arguments(host.Contained(contain.Call(folders, self.home, self.work), contain.Scan(), 'ls',
                                              FACTS))
        self.assertIn(f'{inner}, one of Tureen\'s own folders, would show', str(raised.exception))

    def test_the_git_words_are_the_tool_s_own_forms_alone(self):
        self.assertEqual(host.LOCAL, ('status', 'diff', 'log', 'show', 'add', 'commit', 'branch', 'switch', 'restore',
                                      'stash', 'ls-files'))
        front = git_tool.front(host.GIT)[1:]
        specs, left = [':(literal)a.txt', ':(literal)d/b'], list(git_tool.excludes())
        made = []
        for fields in ({'operation': 'status'}, {'operation': 'diff'}, {'operation': 'diff', 'staged': True},
                       {'operation': 'log'}, {'operation': 'log', 'count': 5, 'ref': 'main~2'},
                       {'operation': 'show'}, {'operation': 'show', 'ref': 'v1.0^2'}, {'operation': 'add'},
                       {'operation': 'commit', 'message': '-x starts with a dash'}, {'operation': 'branch'},
                       {'operation': 'branch', 'name': 'topic/a'}, {'operation': 'switch', 'name': 'b'},
                       {'operation': 'switch', 'name': 'b', 'create': True}, {'operation': 'restore'},
                       {'operation': 'restore', 'staged': True}, {'operation': 'stash', 'action': 'push'},
                       {'operation': 'stash', 'action': 'push', 'message': 'm'},
                       {'operation': 'stash', 'action': 'list'}, {'operation': 'stash', 'action': 'pop'},
                       {'operation': 'stash', 'action': 'apply'}):
            made.append(git_tool.arguments(fields, specs, left))
            listed = git_tool.listing(fields, specs)
            if listed is not None:
                made.append(listed)
        made += [['status', '--porcelain', '-z', '--ignore-submodules=all'],
                 ['diff', '--name-only', '-z', '--no-renames', *git_tool.PATCH, '--ignore-submodules=all', '--',
                  *specs],
                 ['status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', '--ignore-submodules=all',
                  '--', *specs, *left]]
        for words in made:
            with self.subTest(words=words):
                self.assertIsNone(host._git_words((*front, *words)))
        self.assertIsNone(host._git_words(host.CONFIG_LISTING))
        for words in (['version'], ['rev-parse', 'HEAD'], ['rev-list', '--count', 'HEAD'], ['ls-tree', 'HEAD'],
                      ['grep', 'x'], ['status', '--short', '--branch'], ['status', '--output=/tmp/x'],
                      ['diff', '--ext-diff', '--', ':(literal)a'], ['diff', *git_tool.PATCH, '--ignore-submodules=all',
                                                                    '--', 'a'],
                      ['diff', *git_tool.PATCH, '--ignore-submodules=all', '--', ':(attr:x)a'],
                      ['log', '--max-count=0', '--no-color', '--date=short', git_tool.LOG_FORMAT, '--'],
                      ['log', '--max-count=201', '--no-color', '--date=short', git_tool.LOG_FORMAT, '--'],
                      ['log', '--max-count=5', '--no-color', '--date=short', git_tool.LOG_FORMAT, 'a..b^{commit}',
                       '--'],
                      ['show', *git_tool.PATCH, '--ignore-submodules=all', git_tool.SHOW_FORMAT, 'HEAD', '--'],
                      ['show', *git_tool.PATCH, '--ignore-submodules=all', git_tool.SHOW_FORMAT, 'HEAD@{1}^{commit}',
                       '--'],
                      ['branch', '--no-track', '--', '-d'], ['branch', '-D', 'x'], ['switch', '-c', 'x'],
                      ['switch', '--no-guess', '--no-recurse-submodules', '--detach'],
                      ['commit', '--no-verify', '--no-gpg-sign', '--message='], ['commit', '--amend'],
                      ['restore', '--source=HEAD', '--no-recurse-submodules', '--', ':(literal)a'],
                      ['stash', 'drop'], ['stash', 'clear'], ['stash', 'list', '--no-color', '--format=%H'],
                      ['ls-files', '-z', '--', ':(literal)a'], ['add', '--', ':(literal)a', '--force'],
                      ['add', '-A']):
            with self.subTest(words=words):
                self.assertIsNotNone(host._git_words((*front, *words)))
        self.assertIn('own options', host._git_words(('-c', 'core.pager=x', 'status')))

    def test_git_is_refused_where_a_writable_folder_of_the_run_holds_this_computer_s_tools(self):
        words = (*git_tool.front(host.GIT)[1:], 'status', '--short', '--branch', '--ignore-submodules=all')
        for writable in (('/usr',), ('/usr/bin',), ('/usr/local/bin',), ('/',), ('/bin',)):
            with self.subTest(writable=writable), self.assertRaises(contain.Refused) as raised:
                host.arguments(host.GitCall(self.work, self.home, (), words, FACTS, writable=writable))
            self.assertIn('lies in a writable folder of the run', str(raised.exception))
        host.arguments(host.GitCall(self.work, self.home, (), words, FACTS, writable=(self.work, '/usr/share/x')))

    def test_a_read_only_folder_is_bound_read_only_in_git_s_profile(self):
        words = (*git_tool.front(host.GIT)[1:], 'status', '--short', '--branch', '--ignore-submodules=all')
        made = host.arguments(host.GitCall(self.work, self.home, (), words, FACTS, read_only=True))
        triples = [made[index:index + 3] for index in range(len(made))]
        self.assertIn(['--ro-bind', self.work, self.work], triples)
        self.assertNotIn('--bind', made)
        # Its head is the profile's own (`contain.head`), its end before git the profile's (`contain.tail`).
        self.assertEqual(made[:made.index('--ro-bind', 8)], contain.head(['/tmp', '/run', self.home, '/var/snap']))
        self.assertEqual(made[made.index('--unshare-user'):made.index('--') + 1], contain.tail(False, self.work))

    def test_a_native_install_s_folders_are_hidden_from_host_commands(self):
        self.assertEqual(host.native_folders('/home/u'), (
            '/home/u/.local/share/tureen', '/home/u/.config/tureen', '/home/u/.local/state/tureen',
            '/home/u/.cache/tureen'))
        share = os.path.join(self.home, '.local', 'share')
        data = os.path.join(share, 'tureen')
        os.makedirs(os.path.join(data, 'x'))
        folders = paths.Folders(share, (paths.Grant(share, 'read_only', 1),), (self.own,))
        made, found, _where = host.prepared(contain.Call(folders, self.home, share), FACTS)
        self.assertIn(data, made.folders.own)
        args = host.arguments(host.Contained(made, found, 'ls', FACTS))
        self.assertIn(['--tmpfs', data], [args[index:index + 2] for index in range(len(args))])
        self.assertGreater([index for index in range(len(args)) if args[index:index + 2] == ['--tmpfs', data]][0],
                           args.index(share))
        folders = paths.Folders(share, (paths.Grant(share, 'trusted', 1),), (self.own,))
        with self.assertRaises(contain.Refused) as raised:
            host.prepared(contain.Call(folders, self.home, share), FACTS)
        self.assertEqual(raised.exception.reason, contain.OWN)
        words = (*git_tool.front(host.GIT)[1:], 'status', '--short', '--branch', '--ignore-submodules=all')
        git = host.arguments(host.GitCall(share, self.home, (), words, FACTS, read_only=True))
        self.assertIn(['--tmpfs', data], [git[index:index + 2] for index in range(len(git))])

    def test_where_names_this_computer_s_sandbox_in_its_own_sentence(self):
        self.assertEqual(host.where(False), host.NO_NETWORK_WHERE)
        for rules in (contain.Rules(), host.rules(6, [443], FACTS, ()), host.rules(6, [443, 22], FACTS, ())):
            with self.subTest(rules=rules):
                said = host.where(True, rules)
                self.assertTrue(said.startswith(host.ON_HOST + ' with the network on'))
                self.assertEqual(said[len(host.ON_HOST):], contain.network_where(rules)[len(contain.SANDBOX):])


class HostCommandTests(HostCase):
    """What `HostCommand` is given, and how a command ends."""

    def run_command(self, found, command='echo hi', **given):
        call = self.contained(command)
        variables = host.environment(None, None, self.home)[0]
        return host.run(call, self.work, where=host.NO_NETWORK_WHERE, variables=variables, holder=found,
                        **{'seconds': 5, **given})

    def test_the_parameters_the_flags_and_the_environment(self):
        found = holder()
        ran = self.run_command(found)
        sent = found.made['bus'].started[0]
        self.assertEqual((sent['name'], sent['path'], sent['interface'], sent['method']),
                         ('org.freedesktop.Flatpak', '/org/freedesktop/Flatpak/Development',
                          'org.freedesktop.Flatpak.Development', 'HostCommand'))
        self.assertEqual(sent['type'], '(ayaaya{uh}a{ss}u)')
        self.assertEqual(sent['cwd'], b'/\0')
        self.assertEqual(sent['argv'][0], b'/usr/bin/bwrap\0')
        self.assertEqual(sent['argv'][-1], b'echo hi\0')
        self.assertEqual(sent['fds'], [0, 1, 2])
        self.assertEqual(sent['targets'][0], '/dev/null')
        self.assertTrue(sent['targets'][1].startswith('pipe:'))
        self.assertEqual(sent['targets'][1], sent['targets'][2])
        self.assertEqual(sent['flags'], host.CLEAR_ENV | host.WATCH_BUS)
        self.assertEqual(sent['flags'], 3)
        self.assertEqual(sent['env'], host.environment(None, None, self.home)[0])
        self.assertEqual(sent['env']['PATH'], '/usr/local/bin:/usr/bin:/bin')
        self.assertEqual(sent['env']['HOME'], self.home)
        self.assertEqual(sent['env']['PYTHONDONTWRITEBYTECODE'], '1')
        self.assertNotIn('DBUS_SESSION_BUS_ADDRESS', sent['env'])
        self.assertNotIn('FLATPAK_ID', sent['env'])
        self.assertEqual((ran.code, ran.tail.strip()), (0, 'done'))
        self.assertEqual(found.made['bus'].signals, [])

    def test_its_exit_comes_from_host_command_exited_not_from_the_end_of_its_output(self):
        def lingers(bus, pid, fds):
            os.write(fds[1], b'out\n')
            for fd in fds.values():
                os.close(fd)
            bus.say('HostCommandExited', pid, 3 << 8, after=0.6)
        began = time.monotonic()
        ran = self.run_command(holder(on_start=lingers))
        self.assertGreaterEqual(time.monotonic() - began, 0.5)
        self.assertEqual(ran.code, 3)

    def test_at_its_limit_the_group_is_sent_sigkill_and_the_exit_is_taken_from_the_signal(self):
        found = holder(on_start=holds, on_signal=killed)
        ran = self.run_command(found, seconds=0.5)
        bus = found.made['bus']
        self.assertEqual(bus.signals, [(501, signal.SIGKILL, True)])
        self.assertTrue(ran.timed_out)
        self.assertEqual(ran.signal, signal.SIGKILL)
        self.assertEqual(ran.stage, runner.KILLED)
        self.assertFalse(portal._still_unended(self.work))

    def test_a_signal_not_taken_holds_the_folder_until_tureen_starts_again(self):
        def refuses(bus, pid, number, group):
            raise RuntimeError('refused')
        found = holder(on_start=holds, on_signal=refuses)
        ran = self.run_command(found, seconds=0.3)
        self.addCleanup(portal._unended.pop, self.work, None)
        self.assertIn('This computer did not take the signal', ran.unended)
        self.assertTrue(portal._still_unended(self.work))
        with self.assertRaises(runner.NotRun) as raised:
            self.run_command(found)
        self.assertIn('may still be running on this computer', str(raised.exception))
        for fd in found.made['bus'].kept.values():
            os.close(fd)

    def test_a_start_with_no_number_closes_its_connection_and_the_next_has_a_new_one(self):
        made = []

        def opener(told):
            made.append(FakeBus(told, refuse=RuntimeError('Timeout was reached') if not made else None))
            return made[-1]
        found = portal.Portal(opener, host.HOST_EVENTS)
        with self.assertRaises(runner.NotRun) as raised:
            self.run_command(found)
        said = str(raised.exception)
        self.assertIn('This computer did not say it started the command (Timeout was reached)', said)
        self.assertIn('It may have started it, so the connection it was asked on was closed', said)
        self.assertIn('the Flatpak ends a command whose connection is gone', said)
        self.assertEqual(raised.exception.reason, runner.UNSTARTED)
        self.assertTrue(made[0].lost)
        ran = self.run_command(found)
        self.assertEqual((len(made), ran.code), (2, 0))
        self.assertFalse(made[1].lost)
        self.assertEqual(len(made[1].started), 1)

    def test_a_lost_connection_ends_the_command_and_holds_nothing(self):
        def loses(bus, pid, fds):
            bus.kept = fds
            def lose():
                bus.lost = True
                for fd in bus.kept.values():
                    os.close(fd)
            timer = threading.Timer(0.2, lose)
            timer.daemon = True
            timer.start()
        ran = self.run_command(holder(on_start=loses))
        self.assertEqual(ran.unended, host.LOST)
        self.assertIn('The Flatpak ends a command whose connection is gone; Tureen did not see this one end',
                      ran.unended)
        self.assertFalse(portal._still_unended(self.work))

    def test_a_start_refused_says_so(self):
        found = holder(refuse=RuntimeError('GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: no'))
        with self.assertRaises(runner.NotRun) as raised:
            self.run_command(found)
        self.assertIn('This computer did not say it started the command', str(raised.exception))
        self.assertTrue(found.made['bus'].lost)


class CheckTests(HostCase):
    """The start-up check: its causes, its words, the order of the cases."""

    def check(self, **given):
        return host.check(os.path.join(self.root, 'workspaces'), self.home, (self.own,), holder(**given), seconds=1)

    def test_it_passes_and_the_probe_says_what_this_computer_has(self):
        def started(bus, pid, fds):
            exits(0, PROBED if b'resolv' in bus.started[-1]['argv'][-1] else b'')(bus, pid, fds)
        given = holder(on_start=started)
        found = host.check(os.path.join(self.root, 'workspaces'), self.home, (self.own,), given, seconds=1)
        self.assertEqual((found.mode, found.kind, found.landlock), (contain.CONTAINED, contain.HOST, 6))
        self.assertEqual(found.facts, FACTS)
        # The Documents portal: its version alone, read once.
        self.assertEqual(given.made['bus'].read, [(*host.DOCUMENTS, 'version')])
        self.assertEqual(host.DOCUMENTS, ('org.freedesktop.portal.Documents', '/org/freedesktop/portal/documents',
                                          'org.freedesktop.portal.Documents'))
        for documents, version in ((RuntimeError('no'), 0), ('5', 0), (True, 0), (-1, 0), (4, 4), (6, 6)):
            with self.subTest(documents=documents):
                found = self.check(on_start=started, documents=documents)
                self.assertEqual((found.mode, found.facts.documents), (contain.CONTAINED, version))
        self.assertIn('Commands run in a sandbox on this computer', found.sentence)
        self.assertIn('fetch, pull and push are not offered', found.sentence)
        self.assertEqual(os.listdir(os.path.join(self.root, 'workspaces')), [])

    def test_its_causes_and_words(self):
        said = {
            host.NO_ACCESS: ({'owned': False}, ''),
            'refused property': ({'version': RuntimeError('AccessDenied')}, ''),
            host.MISSING: ({'refuse': RuntimeError('Failed to execute child process “/usr/bin/bwrap” (No such '
                                                   'file or directory)')}, 'bubblewrap is not installed'),
            host.APPARMOR: ({'on_start': exits(1 << 8, b'bwrap: setting up uid map: Permission denied\n')},
                            'does not let bubblewrap create user namespaces'),
            host.FOLDER: ({'on_start': exits(1 << 8, b'bwrap: Can\'t chdir to /x: No such file\n')},
                          'could not be given to the sandbox'),
            host.OTHER: ({'on_start': exits(1 << 8, b'bwrap: something else\n')}, 'the sandbox failed with'),
            host.TIMED_OUT: ({'on_start': holds, 'on_signal': killed}, 'did not start within 1 seconds'),
        }
        def probe(status, output=b'', hold=False):
            def started(bus, pid, fds):
                if b'resolv' not in bus.started[-1]['argv'][-1]:
                    return exits(0)(bus, pid, fds)
                return holds(bus, pid, fds) if hold else exits(status, output)(bus, pid, fds)
            return started
        for name, given in (('probe exits 1', probe(1 << 8, PROBED)), ('probe cut', probe(0, PROBED[:-6])),
                            ('probe hostile', probe(0, PROBED + b'snap=0\n')),
                            ('probe says nothing', probe(0, b'')),
                            ('probe never ends', probe(0, hold=True))):
            said[name] = ({'on_start': given, 'on_signal': killed}, 'what it has could not be found out')
        for cause, (given, words) in said.items():
            with self.subTest(cause=cause):
                found = self.check(**given)
                self.assertEqual(found.mode, contain.NO_SHELL)
                self.assertEqual(found.cause, host.NO_ACCESS if cause == 'refused property'
                                 else host.PROBE_FAILED if cause.startswith('probe') else cause)
                self.assertIn(words, found.sentence)

    def test_the_order_host_then_the_flatpak_s_sandbox_then_no_shell(self):
        inner = contain.Check(contain.CONTAINED, sentence='In the Flatpak.', kind=contain.FLATPAK_SANDBOX)
        failed = host._failed(host.APPARMOR, 'Not on this computer.', 'detail')
        with flatpak_faked(self), mock.patch.object(portal, 'check', return_value=inner) as inside:
            with mock.patch.object(host, 'check', return_value=HOST_MODE):
                self.assertEqual(contain.decide(True, workspaces='/w'), HOST_MODE)
                inside.assert_not_called()
            with mock.patch.object(host, 'check', return_value=host._failed(host.NO_ACCESS, '', 'no')):
                self.assertEqual(contain.decide(True, workspaces='/w'), inner)
            with mock.patch.object(host, 'check', return_value=failed):
                found = contain.decide(True, workspaces='/w')
                self.assertEqual(found.kind, contain.FLATPAK_SANDBOX)
                self.assertEqual(found.sentence, 'In the Flatpak. Not on this computer.')
            none = contain.Check(contain.NO_SHELL, portal.OTHER, 'No shell.', kind=contain.FLATPAK_SANDBOX)
            with mock.patch.object(host, 'check', return_value=failed), \
                    mock.patch.object(portal, 'check', return_value=none):
                self.assertEqual(contain.decide(True, workspaces='/w').mode, contain.NO_SHELL)
            probe = host._failed(host.PROBE_FAILED, 'Commands cannot run on this computer: what it has could not be '
                                 'found out, so its sandbox could not be made as it must be.', 'the probe: cut')
            with mock.patch.object(host, 'check', return_value=probe):
                found = contain.decide(True, workspaces='/w')
                self.assertEqual(found.kind, contain.FLATPAK_SANDBOX)
                self.assertIn('what it has could not be found out', found.sentence)

    def test_a_check_that_raises_or_never_answers_falls_to_the_flatpak_s_sandbox(self):
        inner = contain.Check(contain.CONTAINED, sentence='In the Flatpak.', kind=contain.FLATPAK_SANDBOX)
        self.assertEqual(host.CHECK_TOTAL, 30.0)
        with flatpak_faked(self), mock.patch.object(portal, 'check', return_value=inner):
            with mock.patch.object(host, 'check', side_effect=RuntimeError('broken')), \
                    self.assertLogs('src.tools.host', 'ERROR'):
                found = contain.decide(True, workspaces='/w')
            self.assertEqual(found.kind, contain.FLATPAK_SANDBOX)
            self.assertIn('their check failed (broken)', found.sentence)
            with mock.patch.object(host, 'bounded', side_effect=RuntimeError('worse')), \
                    self.assertLogs('src.tools.contain', 'ERROR'):
                found = contain.decide(True, workspaces='/w')
            self.assertEqual(found.kind, contain.FLATPAK_SANDBOX)
            self.assertIn('their check failed (worse)', found.sentence)
            release = threading.Event()
            self.addCleanup(release.set)
            seen = {}

            def waits(*_args, stop=None, **_given):
                seen['stop'] = stop
                release.wait(WAIT)
                return HOST_MODE
            began = time.monotonic()
            with mock.patch.object(host, 'check', side_effect=waits), mock.patch.object(host, 'CHECK_TOTAL', 0.3), \
                    mock.patch.object(host, 'close') as closed:
                found = contain.decide(True, workspaces='/w')
            self.assertLess(time.monotonic() - began, 5)
            self.assertEqual(found.kind, contain.FLATPAK_SANDBOX)
            self.assertIn('their check did not end within 0.3 seconds', found.sentence)
            self.assertTrue(seen['stop'].is_cancelled())
            closed.assert_called_once_with()

    def test_agent_contain_off_in_the_flatpak_gives_no_mode_without_a_sandbox(self):
        with flatpak_faked(self), mock.patch.object(host, 'check', return_value=HOST_MODE):
            self.assertEqual(contain.decide(False, workspaces='/w'), HOST_MODE)
        with flatpak_faked(self), mock.patch.object(host, 'check', return_value=host._failed(host.NO_ACCESS, '')), \
                mock.patch.object(portal, 'check', return_value=contain.Check(contain.NO_SHELL)):
            self.assertNotEqual(contain.decide(False, workspaces='/w').mode, contain.ASK_BY_RULE)
        row = next(found for found in DESCRIPTORS if getattr(found, 'key', None) == CONTAIN)
        with flatpak_faked(self):
            self.assertIn('In the Flatpak there is no mode without a sandbox', row.help())
        self.assertIn('Switched off, each command asks before it runs', row.help())
        hide = next(found for found in DESCRIPTORS if getattr(found, 'key', None) == HIDE_HOME)
        with flatpak_faked(self):
            self.assertIn('In the Flatpak the home folder is always hidden from commands, on this computer too',
                          hide.help())
        self.assertIn('Commands in the sandbox see an empty home folder', hide.help())

    def test_the_mode_s_record_names_its_kind_and_the_words_of_each_place(self):
        self.assertEqual(host.mode(HOST_MODE), FACTS)
        self.assertIsNone(host.mode(contain.Check(contain.CONTAINED)))
        seen = '/run/flatpak/doc/ab/project'
        paths.set_views([(self.work, seen)])
        with mock.patch.object(flatpak, 'place', return_value=flatpak.DIALOG):
            dialog = FolderCalls._place({'path': self.work, 'seen': seen}, '/w', False, FACTS)
            self.assertIn('Commands here run in a sandbox on this computer', dialog['placeSentence'])
            self.assertIn('chosen in the file dialog: commands run in it at its real place', dialog['placeSentence'])
            for facts, writable, words in (
                    (FACTS._replace(documents=4), (), 'document portal is too old to say surely where it really is'),
                    (FACTS, (self.home,), f'it lies inside {self.home}, another granted folder')):
                with self.subTest(words=words):
                    said = FolderCalls._place({'path': self.work, 'seen': seen}, '/w', False, facts,
                                              writable)['placeSentence']
                    self.assertIn('Commands and the git tool cannot run in this folder', said)
                    self.assertIn(words, said)
                    self.assertIn(flatpak.override_command(self.work), said)
                    self.assertNotIn('commands run in it at its real place', said)
            unknown = FolderCalls._place({'path': seen}, '/w', False, FACTS)['placeSentence']
            self.assertIn('its real place on this computer is not known', unknown)
            self.assertIn('--filesystem=FOLDER', unknown)
            self.assertNotIn('Commands here run in a sandbox', unknown)
        permission = FolderCalls._place({'path': self.work}, '/w', False, FACTS)
        self.assertEqual(permission['placeSentence'], host.tools_words())
        unseen = os.path.join(self.home, '.rustup')
        bound = FolderCalls._place({'path': self.work, 'binds': [unseen]}, '/w', False, FACTS)['placeSentence']
        self.assertEqual(bound, host.tools_words() + ' ' + host.unseen_binds_words([unseen]))
        self.assertIn(f'not seen by Tureen from the Flatpak, so commands on this computer do not get them: {unseen}.',
                      bound)

    def test_the_probe_s_output_is_read_as_facts_and_nothing_else_is(self):
        self.assertEqual(host.facts_of(PROBED), FACTS._replace(documents=0))
        none = b'snap=0\nresolv=/etc/resolv.conf\npython=0\nlandlock=0\ngit=none\nskills=none\nend=1\n'
        self.assertEqual(host.facts_of(none), host.Facts())
        self.assertEqual(host.facts_of(PROBED.replace(b'skills=none', b'skills=/srv/skills')).skills, '/srv/skills')
        for path in (b'/srv/comp\xc3\xa9tences', b'/srv/\xff', b'/srv/a b\\n'):
            found = host.facts_of(PROBED.replace(b'skills=none', b'skills=' + path)).skills
            self.assertEqual((os.fsencode(found), found), (path, os.fsdecode(path)))
        self.assertFalse(host.Facts(git=(2, 30, 1)).has_git)
        self.assertFalse(host.Facts().has_git)
        self.assertTrue(FACTS.has_git)
        lines = PROBED.split(b'\n')
        for name, data in (('empty', b''), ('cut', PROBED[:-1]), ('cut early', PROBED[:40]),
                           ('a line more', PROBED + b'x=1\n'), ('an error first', b'sh: 1: x\n' + PROBED),
                           ('a line twice', b'\n'.join(lines[:1] + lines[:-1]) + b'\n'),
                           ('out of order', b'\n'.join([lines[1], lines[0], *lines[2:-1]]) + b'\n'),
                           ('no end', PROBED.replace(b'end=1', b'end=0')),
                           ('snap 2', PROBED.replace(b'snap=1', b'snap=2')),
                           ('resolv relative', PROBED.replace(b'resolv=/run', b'resolv=run')),
                           ('resolv with ..', PROBED.replace(b'resolv=/run', b'resolv=/x/../run')),
                           ('landlock word', PROBED.replace(b'landlock=6', b'landlock=x')),
                           ('landlock negative', PROBED.replace(b'landlock=6', b'landlock=-1')),
                           ('landlock huge', PROBED.replace(b'landlock=6', b'landlock=600')),
                           ('landlock without python', PROBED.replace(b'python=1', b'python=0')),
                           ('skills relative', PROBED.replace(b'skills=none', b'skills=srv')),
                           ('skills on two lines', PROBED.replace(b'skills=none', b'skills=/a\n/b')),
                           ('skills with a control character', PROBED.replace(b'skills=none', b'skills=/a\x1bb')),
                           ('skills not named', PROBED.replace(b'skills=none', b'sk\xc3\xa9=/a')),
                           ('skills with ..', PROBED.replace(b'skills=none', b'skills=/x/../srv')),
                           ('git empty', PROBED.replace(b'git=git version 2.43.0', b'git=')),
                           ('git other', PROBED.replace(b'git=git version 2.43.0', b'git=fatal: x')),
                           ('a control character', PROBED.replace(b'2.43.0', b'2.43.0\x1b[0m')),
                           ('not text', PROBED.replace(b'2.43.0', b'2.43.0\xff')),
                           ('a NUL', PROBED.replace(b'end=1', b'end=1\0')),
                           ('too long', PROBED + b'x' * host.PROBE_BYTES)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                host.facts_of(data)


class GitTests(HostCase):
    """The git tool with host access: the second profile, local operations only, and its refusals."""

    def tool(self, mode=HOST_MODE, on_start=None, working=None, trust='trusted', rows=(), workspace=None):
        working = working or self.work
        row = {'id': 1, 'path': working, 'git_held': [], 'repositories': [os.path.join(working, '.git')],
               'trust': trust}
        store = mock.Mock()
        store.get.return_value = row
        store.folders.return_value = [row, *rows]
        store.own.return_value = (self.own,)
        found = holder(on_start=on_start) if on_start else holder()
        self.portal = found
        patcher = mock.patch.object(host, 'shared', return_value=found)
        patcher.start()
        self.addCleanup(patcher.stop)
        folders = paths.Folders(working, (paths.Grant(working, trust, 1),), (self.own,), workspace)
        return git_tool.Git(store, containment=lambda: mode), ToolContext(folders=folders)

    def test_fetch_pull_and_push_are_refused_in_words(self):
        with flatpak_faked(self):
            tool, ctx = self.tool()
            for operation in ('fetch', 'pull', 'push'):
                with self.subTest(operation=operation), self.assertRaises(ToolError) as raised:
                    tool.risk({'operation': operation}, ctx)
                self.assertIn(f'git {operation} is not offered in the Flatpak', str(raised.exception))
                self.assertIn('The user can run it in a terminal', str(raised.exception))
                self.assertIn('is not offered', tool.run({'operation': operation}, ctx, None).error)

    def test_no_git_on_this_computer_and_an_old_one_give_no_git_tool(self):
        with flatpak_faked(self):
            for facts in (FACTS._replace(git=None), FACTS._replace(git=(2, 30, 0))):
                mode = HOST_MODE._replace(facts=facts)
                tool, ctx = self.tool(mode)
                with self.subTest(facts=facts), self.assertRaises(ToolError) as raised:
                    tool.risk({'operation': 'status'}, ctx)
                self.assertIn('this computer has no git at /usr/bin/git, version 2.36 or later', str(raised.exception))
                self.assertFalse(presets.has_git(mode))
            self.assertTrue(presets.has_git(HOST_MODE))
            self.assertFalse(presets.has_git(contain.Check(contain.CONTAINED, kind=contain.FLATPAK_SANDBOX)))
            self.assertFalse(presets.has_git(None))
            tool, ctx = self.tool(contain.Check(contain.CONTAINED, kind=contain.FLATPAK_SANDBOX))
            with self.assertRaises(ToolError) as raised:
                tool.risk({'operation': 'status'}, ctx)
            self.assertIn('There is no git tool in the Flatpak', str(raised.exception))
        self.assertTrue(presets.has_git(None))

    def test_status_runs_this_computer_s_git_in_the_second_profile(self):
        def started(bus, pid, fds):
            exits(0, b'' if b'config\0' in bus.started[-1]['argv'] else b' M a\n')(bus, pid, fds)
        with flatpak_faked(self):
            tool, ctx = self.tool(on_start=started)
            result = tool.run({'operation': 'status'}, ctx, None)
        self.assertIsNone(result.error, result.error)
        sent = self.portal.made['bus'].started
        self.assertEqual([entry['argv'][entry['argv'].index(b'--\0') + 1:][:3] for entry in sent][0],
                         [b'/usr/bin/git\0', b'--no-pager\0', b'config\0'])
        status = [word.rstrip(b'\0').decode() for word in sent[1]['argv']]
        self.assertEqual(status[:8], ['/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc'])
        self.assertIn('--unshare-net', status)
        self.assertIn('status', status[status.index('--'):])
        self.assertEqual(sent[1]['env']['GIT_DIR'], os.path.join(self.work, '.git'))
        self.assertEqual(sent[1]['env']['GIT_WORK_TREE'], self.work)
        self.assertEqual(sent[1]['env']['PATH'], '/usr/local/bin:/usr/bin:/bin')
        for key, value in git_tool.D15_ENVIRONMENT:
            self.assertEqual(sent[1]['env'][key], value)

    def test_a_plant_in_the_configuration_is_refused(self):
        def started(bus, pid, fds):
            planted = b'include.path\n/tmp/x\0' if b'config\0' in bus.started[-1]['argv'] else b''
            exits(0, planted)(bus, pid, fds)
        with flatpak_faked(self):
            tool, ctx = self.tool(on_start=started)
            result = tool.run({'operation': 'status'}, ctx, None)
        self.assertIn('include.path', result.error)
        self.assertEqual(len(self.portal.made['bus'].started), 1)


def quiet(bus, pid, fds):
    """git as the tool's tests want it: an empty configuration, and `ok` for anything else."""
    exits(0, b'' if b'config\0' in bus.started[-1]['argv'] else b'ok\n')(bus, pid, fds)


class GitFixTests(HostCase):
    """The git tool with host access after the fix round: the workspace's subfolders walked, this computer's tools in a
    writable folder, a read-only folder, a folder of the file dialog."""

    def tool(self, mode=HOST_MODE, on_start=None, **given):
        return GitTests.tool(self, mode, on_start or quiet, **given)  # type: ignore[arg-type]

    def workspace(self):
        place = os.path.join(self.own, 'data', 'tureen', 'workspaces', 'default')
        os.makedirs(os.path.join(place, '.git'))
        return place

    def refusal(self, working, operation, native, **given):
        if native:
            with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):
                tool, ctx = self.tool(working=working, **given)
                return tool.run({'operation': operation, **({'paths': ['.']} if operation == 'add' else {})}, ctx,
                                None).error
        with flatpak_faked(self):
            tool, ctx = self.tool(working=working, **given)
            return tool.run({'operation': operation, **({'paths': ['.']} if operation == 'add' else {})}, ctx,
                            None).error

    def test_a_repository_and_a_filter_a_command_made_in_a_subfolder_of_the_workspace_are_found(self):
        place = self.workspace()
        os.makedirs(os.path.join(place, 'sub', '.git'))
        self.assertEqual(contain.git_entries(place, (self.own,))[0],
                         (os.path.join(place, '.git'), os.path.join(place, 'sub', '.git')))
        self.assertEqual(contain.repositories(place, (self.own, os.path.join(place, 'sub'))),
                         (os.path.join(place, '.git'),))  # an own folder inside it is still not entered
        error = self.refusal(place, 'status', False, workspace=place)
        self.assertIn(f'holds a repository it did not hold when it was granted or last looked at: '
                      f'{os.path.join(place, "sub", ".git")}', error)
        self.assertEqual(self.portal.made, {})  # refused before git ran: no connection was made
        os.makedirs(os.path.join(self.work, 'sub', '.git'))
        native = self.refusal(self.work, 'status', True)
        self.assertEqual(error.replace(place, 'W'), native.replace(self.work, 'W'))
        shutil.rmtree(os.path.join(place, 'sub'))
        shutil.rmtree(os.path.join(self.work, 'sub'))
        for folder in (place, self.work):
            os.makedirs(os.path.join(folder, 'sub'))
            with open(os.path.join(folder, 'sub', '.gitattributes'), 'w', encoding='utf-8') as file:
                file.write('*.bin filter=lfs\n')
        self.assertEqual(contain.git_entries(place, (self.own,))[1], (os.path.join(place, 'sub', '.gitattributes'),))
        error = self.refusal(place, 'add', False, workspace=place)
        self.assertIn(f'{os.path.join(place, "sub", ".gitattributes")} names a filter (filter=)', error)
        native = self.refusal(self.work, 'add', True)
        self.assertEqual(error.replace(place, 'W'), native.replace(self.work, 'W'))

    def test_it_is_refused_where_a_writable_folder_holds_this_computer_s_tools(self):
        for path in ('/usr', '/usr/local/bin', '/'):
            with self.subTest(path=path):
                error = self.refusal(self.work, 'status', False,
                                     rows=[{'id': 2, 'path': path, 'trust': 'trusted'}])
                self.assertIn('lies in a folder that a run may change, so the git tool does not run git there', error)
        self.assertIsNone(self.refusal(self.work, 'status', False, rows=[{'id': 2, 'path': '/usr', 'trust':
                                                                           'read_only'}]))

    def test_a_read_only_folder_is_bound_read_only_and_a_reading_runs(self):
        # A change there is refused by the policy for a `read_only` folder (a write), as natively.
        with flatpak_faked(self):
            tool, ctx = self.tool(trust='read_only')
            result = tool.run({'operation': 'log'}, ctx, None)
            self.assertIsNone(result.error, result.error)
        for entry in self.portal.made['bus'].started:
            argv = [word.rstrip(b'\0').decode() for word in entry['argv']]
            self.assertIn(['--ro-bind', self.work, self.work], [argv[index:index + 3] for index in range(len(argv))])
            self.assertNotIn('--bind', argv)

    def test_a_folder_of_the_file_dialog_has_the_git_tool_only_where_its_real_place_is_sure(self):
        doc = os.path.join(self.root, 'doc')
        seen = os.path.join(doc, 'ab12', 'project')
        os.makedirs(os.path.join(seen, '.git'))
        paths.set_views([(self.work, seen)])
        with mock.patch.object(flatpak, 'doc_mounts', return_value=(doc,)):
            for facts, words in ((FACTS._replace(documents=4), 'Documents portal is version 4, older than 5'),
                                 (FACTS._replace(documents=0), 'Documents portal is version 0')):
                with self.subTest(words=words), flatpak_faked(self):
                    tool, ctx = self.tool(HOST_MODE._replace(facts=facts))
                    error = tool.run({'operation': 'status'}, ctx, None).error
                    self.assertIn(f'Commands and the git tool cannot run in {self.work}: it was chosen in the file '
                                  'dialog, and this computer\'s ' + words, error)
            with flatpak_faked(self):
                tool, ctx = self.tool()
                self.assertIsNone(tool.run({'operation': 'status'}, ctx, None).error)


class DialogTests(HostCase):
    """A folder of the file dialog with host access: bound at its real place, walked through the dialog's view, where
    its real place is sure (`host.dialog_fault`); else as without host access."""

    def setUp(self):
        super().setUp()
        self.doc = os.path.join(self.root, 'doc')
        patcher = mock.patch.object(flatpak, 'doc_mounts', return_value=(self.doc,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def chosen(self, real, name='project', trust='trusted', more=()):
        seen = os.path.join(self.doc, 'ab12', name)
        os.makedirs(seen, exist_ok=True)
        if real is not None:
            paths.set_views([(real, seen)])
        path = real if real is not None else seen
        folders = paths.Folders(path, (paths.Grant(path, trust, 1), *more), (self.own,))
        return contain.Call(folders, self.home, path), path

    def test_it_is_refused_as_without_host_access_where_its_real_place_is_not_sure(self):
        cases = (('old portal', FACTS._replace(documents=4), '/srv/real/project', 'project',
                  "this computer's Documents portal is version 4, older than 5"),
                 ('no portal read', FACTS._replace(documents=0), '/srv/real/project', 'project',
                  "this computer's Documents portal is version 0"),
                 ('real path unknown', FACTS, None, 'project', 'its real place on this computer is not known'),
                 ('another name', FACTS, '/srv/real/other', 'project', 'its real place on this computer is not known'))
        for name, facts, real, shown, words in cases:
            with self.subTest(case=name):
                paths.set_views(())
                call, path = self.chosen(real, shown)
                with self.assertRaises(contain.Refused) as raised:
                    host.prepared(call, facts)
                said = str(raised.exception)
                self.assertIn(f'Commands and the git tool cannot run in {path}: it was chosen in the file dialog, '
                              f'and {words}', said)
                self.assertIn('The file tools work there.', said)
                self.assertIn(flatpak.override_command(real or 'FOLDER'), said)
                rules = loop.folder_rules(call.folders, HOST_MODE._replace(facts=facts))
                self.assertIn('There is no shell and no git tool in your working folder: it was chosen in the file '
                              'dialog', rules)
                self.assertNotIn(loop.GIT_HOST, rules)
                self.assertNotIn('shell runs a command line', rules)
        paths.set_views(())
        call, path = self.chosen('/srv/real/project')
        self.assertIsNone(host.dialog_fault(path, FACTS, ()))
        self.assertIn('shell runs a command line in the working folder, in a sandbox on this computer',
                      loop.folder_rules(call.folders, HOST_MODE))

    def test_one_inside_another_writable_folder_of_the_run_is_refused_or_left_out(self):
        outer = os.path.join(self.root, 'outer')
        os.makedirs(outer)
        call, path = self.chosen(os.path.join(outer, 'project'), more=(paths.Grant(outer, 'trusted', 2),))
        with self.assertRaises(contain.Refused) as raised:
            host.prepared(call, FACTS)
        self.assertIn(f'it lies inside {outer}, another folder of the run that commands may change, and the folders '
                      'above it cannot be checked through the file dialog\'s view', str(raised.exception))
        # Read-only, the folder holding it changes nothing; as a further folder, it is not given to the command.
        self.assertIsNone(host.dialog_fault(path, FACTS, ()))
        folders = paths.Folders(self.work, (paths.Grant(self.work, 'trusted', 1), paths.Grant(path, 'trusted', 2)),
                                (self.own,))
        kept, out = host.in_reach(folders, FACTS._replace(documents=4))
        self.assertEqual([grant.path for grant in kept.granted], [self.work])
        self.assertEqual([found for found, _why in out], [path])
        self.assertEqual(host.in_reach(folders, FACTS)[1], [])

    def test_where_it_runs_says_what_the_walk_changed_as_natively(self):
        os.makedirs(os.path.join(self.root, 'outside'))
        with open(os.path.join(self.root, 'outside', 'f'), 'w', encoding='utf-8') as file:
            file.write('x')
        os.makedirs(os.path.join(self.work, 'linked'))
        with open(os.path.join(self.work, 'mine'), 'w', encoding='utf-8') as file:
            file.write('mine')
        os.link(os.path.join(self.root, 'outside', 'f'), os.path.join(self.work, 'linked', 'f'))
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(os.path.join(self.work, 'sock'))
        call = contain.Call(self.folders(), self.home, self.work)
        made, found, where = host.prepared(call, FACTS)
        self.assertEqual(where, contain.found_words(host.NO_NETWORK_WHERE, made.folders, found))
        self.assertIn('read-only there, since they hold files that also have names outside: linked', where)
        self.assertIn('1 Unix socket in its folders covered, out of reach', where)
        self.assertTrue(where.startswith(host.NO_NETWORK_WHERE))

    def test_it_is_bound_at_its_real_path_and_walked_where_tureen_sees_it(self):
        seen = os.path.join(self.root, 'doc', 'ab12', 'project')
        os.makedirs(os.path.join(seen, '.git'))
        with open(os.path.join(seen, '.env'), 'w', encoding='utf-8') as file:
            file.write('X=1\n')
        real = '/srv/real/project'
        paths.set_views([(real, seen)])
        call = contain.Call(paths.Folders(real, (paths.Grant(real, 'trusted', 1),), (self.own,)), self.home, real)
        made, found, where = host.prepared(call, FACTS)
        self.assertEqual(found.gits, (os.path.join(real, '.git'),))
        self.assertEqual(found.guarded, (os.path.join(real, '.env'),))
        args = host.arguments(host.Contained(made, found, 'ls', FACTS))
        self.assertIn(['--bind', real, real], [args[index:index + 3] for index in range(len(args))])
        self.assertIn(['--ro-bind', '/dev/null', os.path.join(real, '.env')],
                      [args[index:index + 3] for index in range(len(args))])
        self.assertNotIn(seen, ' '.join(args))
        self.assertEqual(where, host.NO_NETWORK_WHERE)

    def test_one_tureen_cannot_see_now_is_refused(self):
        real = '/srv/real/gone'
        paths.set_views([(real, os.path.join(self.root, 'doc', 'gone'))])
        call = contain.Call(paths.Folders(real, (paths.Grant(real, 'trusted', 1),), ()), self.home, real)
        with self.assertRaises(contain.Refused) as raised:
            host.prepared(call, FACTS)
        self.assertIn('Tureen cannot see it now', str(raised.exception))

    def test_a_folder_the_flatpak_sees_read_only_is_read_only_to_commands(self):
        call = contain.Call(self.folders(), self.home, self.work)
        with mock.patch.object(flatpak, 'read_only', return_value=True):
            made, _found, _where = host.prepared(call, FACTS)
        args = host.arguments(host.Contained(made, contain.Scan(), 'ls', FACTS))
        self.assertIn(['--ro-bind', self.work, self.work], [args[index:index + 3] for index in range(len(args))])
        self.assertNotIn(['--bind', self.work, self.work], [args[index:index + 3] for index in range(len(args))])

    def test_the_workspace_in_tureen_s_data_is_walked_whole(self):
        workspace = os.path.join(self.own, 'data', 'tureen', 'workspaces', 'default')
        os.makedirs(os.path.join(workspace, 'sub', '.git'))
        with open(os.path.join(workspace, 'sub', '.env'), 'w', encoding='utf-8') as file:
            file.write('X=1\n')
        folders = paths.Folders(workspace, (paths.Grant(workspace, 'trusted', 1),), (self.own,), workspace)
        made, found, _where = host.prepared(contain.Call(folders, self.home, workspace), FACTS)
        self.assertEqual(found.gits, (os.path.join(workspace, 'sub', '.git'),))
        self.assertEqual(found.guarded, (os.path.join(workspace, 'sub', '.env'),))
        args = host.arguments(host.Contained(made, found, 'ls', FACTS))
        self.assertNotIn(['--tmpfs', self.own], [args[index:index + 2] for index in range(len(args))])

    def test_a_bound_back_folder_tureen_cannot_see_is_left_out_and_said_once(self):
        unseen = os.path.join(self.home, '.rustup')
        call = contain.Call(self.folders(), self.home, self.work, binds=(unseen,))
        with self.assertNoLogs('src.tools.host', 'INFO'):
            made, _found, _where = host.prepared(call, FACTS)
        self.assertEqual(made.binds, ())
        self.assertFalse(host.seeable(unseen))
        self.assertEqual(host.unseen_binds_words([unseen, '/x']),
                         'Bound back for this folder, but not seen by Tureen from the Flatpak, so commands on this '
                         f'computer do not get them: {unseen}, /x.')


class PromptTests(HostCase):
    def test_the_rules_say_this_computer_s_sandbox_and_local_git_within_the_limit(self):
        with flatpak_faked(self):
            for network in (False, True):
                folders = self.folders(network=network)
                made = loop.folder_rules(folders, HOST_MODE)
                count = estimate_tokens(made)
                self.assertLess(count, 330)
                self.assertIn('in a sandbox on this computer with its own programs', made)
                self.assertIn(loop.GIT_HOST, made)
                self.assertIn(loop.GUARDED_HIDDEN, made)
                for word in ('secret', 'credential', 'api_key', 'hostname', 'http://'):
                    self.assertNotIn(word, made.lower())
            made = loop.folder_rules(self.folders(), HOST_MODE._replace(facts=FACTS._replace(git=None)))
            self.assertIn(loop.NO_GIT_HOST, made)
            self.assertLess(estimate_tokens(made), 330)


if __name__ == '__main__':
    unittest.main()
