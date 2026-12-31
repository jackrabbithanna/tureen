"""Containing commands (step 7, WP-170 and WP-176), with no sandbox started: the bubblewrap arguments as data, for each
kind of folder (trusted, read-only, a further granted folder, one with `.git`, one inside the home folder) and each
switch (the network, the home folder hidden, `/var/snap`, bind-backs confirmed or only suggested, Tureen's own folders),
with the facts of the system faked; the walk that finds `.git` and files linked to outside, and the merge of the
linked files to read-only folders with its ceiling, on real files the test made, hard links included, under a
temporary folder; the contained form for the runner; the Landlock words; and the start-up check and decision: each
cause of a failure told apart by faked facts, with its mode and words; a check that outlasts its time ended through
the reaper, its one PID; and, where `/usr/bin/bwrap` starts (not inside `flatpak build`), the real profile run once.
A stdio MCP server's profile (WP-188) as data: with and without a working folder, further folders read-only and
writable, the folders refused, a command the sandbox would hide refused unless a folder shows it, and the folders
suggested for a command.

The stand-ins for bubblewrap are Python or a script the test wrote, each ending by itself within seconds.
"""
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from src.engine import reaper
from src.settings_descriptors import InvalidValue, validate
from src.settings_registry import HIDE_HOME, NETWORK_PORTS, default_registry
from src.tools import contain, runner
from src.tools.paths import Folders, Grant


class Facts(contain.System):
    """The system as a test says it is. The sandbox is a stand-in that writes `said` on standard error and exits with
    `code`, or the `program` given. Folders that exist are `dirs` (`/var/snap` among them unless `snap` is False);
    `links` says where a path leads."""

    def __init__(self, flatpak=False, bwrap=True, sysctls=None, attaches=True, code=0, said='', program=None,
                 dirs=(), snap=True, links=None, landlock=8, python='/usr/bin/python3.12',
                 runnable=('/usr/bin/python3.12', '/usr/bin/python3.11')):
        self.flatpak, self.bwrap, self.attaches = flatpak, bwrap, attaches
        self.sysctls = {'user.max_user_namespaces': '63735', 'kernel.unprivileged_userns_clone': '1',
                        'kernel.apparmor_restrict_unprivileged_userns': '1', **(sysctls or {})}
        self.program = program or [sys.executable, '-c', f'import sys; sys.stderr.write({said!r}); sys.exit({code})']
        self.dirs = set(dirs) | ({contain.SNAP_DATA} if snap else set())
        self.links = links or {}
        self.landlock = landlock
        self.python, self.runs = python, set(runnable)
        self.started: list = []
        self.children: list = []

    def in_flatpak(self):
        return self.flatpak

    def exists(self, path):
        return self.bwrap and path == contain.BWRAP or path in self.dirs

    def is_dir(self, path):
        return path in self.dirs

    def sysctl(self, name):
        return self.sysctls.get(name)

    def apparmor_attaches(self, path):
        return self.attaches

    def real_path(self, path):
        return self.links.get(path, path)

    def landlock_abi(self):
        return self.landlock

    def executable(self):
        return self.python

    def runnable(self, path):
        return path in self.runs

    def spawn(self, args, **options):
        self.started.append(args)
        self.children.append(reaper.spawn(self.program, **options))
        return self.children[-1]


REFUSED = 'bwrap: setting up uid map: Permission denied\n'
HOME = '/home/someone'
WORK = '/work/project'
START = ['/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp', '--tmpfs',
         '/run']
END = ['--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--new-session', '--die-with-parent',
       '--cap-drop', 'ALL', '--chdir', WORK, '--']


def call(*grants, working=WORK, own=(), **options):
    return contain.Call(Folders(working, grants or (Grant(WORK, 'trusted'),), own), options.pop('home', HOME),
                        **options)


class ArgumentTests(unittest.TestCase):
    """The profile as data, with the facts of the system faked: nothing here is started or walked."""

    def test_a_trusted_folder_with_the_network_off(self):
        self.assertEqual(contain.arguments(call(), system=Facts()), START + [
            '--tmpfs', HOME, '--tmpfs', '/var/snap', '--bind', WORK, WORK] + END)

    def test_var_snap_is_hidden_only_where_it_exists(self):
        self.assertEqual(contain.arguments(call(), system=Facts(snap=False)), START + [
            '--tmpfs', HOME, '--bind', WORK, WORK] + END)

    def test_an_ask_folder_is_writable_and_a_read_only_one_is_bound_read_only(self):
        for trust, bind in (('ask', '--bind'), ('trusted', '--bind'), ('read_only', '--ro-bind')):
            with self.subTest(trust=trust):
                args = contain.arguments(call(Grant(WORK, trust)), system=Facts(snap=False))
                self.assertEqual(args[args.index(WORK) - 1:args.index(WORK) + 2], [bind, WORK, WORK])

    def test_further_folders_shallow_first_and_the_working_folder_first_among_equals(self):
        found = contain.arguments(call(Grant('/srv/zeta', 'read_only'), Grant('/a/b/c/inner', 'trusted'),
                                       Grant('/srv/alpha', 'ask'), Grant(WORK, 'trusted'), working='/srv/zeta',
                                       cwd='/srv/zeta'), system=Facts(snap=False))
        binds = [found[at:at + 3] for at, arg in enumerate(found) if arg in ('--bind', '--ro-bind') and at > 4]
        self.assertEqual(binds, [['--ro-bind', '/srv/zeta', '/srv/zeta'], ['--bind', '/srv/alpha', '/srv/alpha'],
                                 ['--bind', WORK, WORK], ['--bind', '/a/b/c/inner', '/a/b/c/inner']])
        self.assertEqual(found[-3:], ['--chdir', '/srv/zeta', '--'])

    def test_a_folder_inside_the_home_folder_is_bound_after_the_home_folder_is_hidden(self):
        inside = HOME + '/code/app'
        found = contain.arguments(call(Grant(inside, 'trusted'), working=inside), system=Facts(snap=False))
        self.assertEqual(found, START + ['--tmpfs', HOME, '--bind', inside, inside] + END[:-2] + [inside, '--'])

    def test_with_the_home_folder_shown_it_is_read_only_and_bind_backs_are_not_needed(self):
        found = contain.arguments(call(hide_home=False, binds=(HOME + '/.rustup',)), system=Facts(snap=False))
        self.assertEqual(found, START + ['--bind', WORK, WORK] + END)

    def test_the_cwd_is_where_the_command_starts(self):
        found = contain.arguments(call(cwd=WORK + '/src'), system=Facts(snap=False))
        self.assertEqual(found[-3:], ['--chdir', WORK + '/src', '--'])

    def test_the_network_on_is_not_unshared_and_resolv_conf_s_hidden_target_is_bound_back(self):
        stub = '/run/systemd/resolve/stub-resolv.conf'
        found = contain.arguments(call(network=True), system=Facts(snap=False, links={contain.RESOLV_CONF: stub}))
        self.assertNotIn('--unshare-net', found)
        self.assertEqual(found[:found.index('--bind')], START + ['--tmpfs', HOME, '--ro-bind-try', stub, stub])
        for target in (contain.RESOLV_CONF, '/etc/resolvconf/resolv.conf'):
            with self.subTest(target=target):
                found = contain.arguments(call(network=True), system=Facts(snap=False,
                                                                           links={contain.RESOLV_CONF: target}))
                self.assertNotIn('--ro-bind-try', found)
        off = contain.arguments(call(), system=Facts(snap=False, links={contain.RESOLV_CONF: stub}))
        self.assertIn('--unshare-net', off)
        self.assertNotIn(stub, off)

    def test_only_confirmed_bind_backs_reach_the_arguments_read_only_after_the_home_folder_is_hidden(self):
        rustup, cargo = HOME + '/.rustup', HOME + '/.cargo/bin'
        found = contain.arguments(call(binds=(rustup, cargo)), system=Facts(snap=False))
        self.assertEqual(found[:found.index('--bind')], START + ['--tmpfs', HOME, '--ro-bind-try', rustup, rustup,
                                                                 '--ro-bind-try', cargo, cargo])
        self.assertNotIn('--ro-bind-try', contain.arguments(call(), system=Facts(snap=False)))

    def test_a_stored_bind_back_that_may_not_be_bound_is_skipped_with_a_line_in_the_log(self):
        # Point 7: rows written before agent_folders checked them, or edited by hand: each fails paths.bind_fault.
        data = HOME + '/.local/share/tureen'
        good = HOME + '/.rustup'
        for bad in (HOME + '/.cargo/bin/', HOME + '/a/../.ssh', 'relative', '/opt/tools', HOME, '/', data,
                    HOME + '/.local', data + '/x'):
            with self.subTest(bad=bad), self.assertLogs(contain.log, 'WARNING') as logged:
                found = contain.arguments(call(binds=(bad, good), own=(data,)), system=Facts(snap=False))
                self.assertEqual(found[:found.index('--bind')], START + ['--tmpfs', HOME, '--ro-bind-try', good, good])
                self.assertIn(repr(bad), logged.output[0])

    def test_tureens_own_folders_are_hidden_wherever_they_would_be_seen(self):
        data, config = HOME + '/.local/share/tureen', HOME + '/.config/tureen'
        inside, runtime, missing = WORK + '/state/tureen', '/run/user/1000/tureen', '/var/lib/none/tureen'
        own = (data, config, inside, runtime, missing)
        facts = Facts(snap=False, dirs=(data, config, inside, runtime))
        hidden = contain.arguments(call(own=own), system=facts)
        # Under the hidden home folder and /run they are out of sight already; inside the working folder they are not.
        self.assertEqual(hidden[hidden.index('--bind'):-len(END)], ['--bind', WORK, WORK, '--tmpfs', inside])
        shown = contain.arguments(call(own=own, hide_home=False), system=facts)
        self.assertEqual(shown[shown.index('--bind'):-len(END)], ['--bind', WORK, WORK, '--tmpfs', data,
                                                                 '--tmpfs', config, '--tmpfs', inside])
        # A read-only granted folder that holds one (a writable one is refused by `fit`, a bind-back by bind_fault).
        share = HOME + '/.local/share'
        held = contain.arguments(call(Grant(WORK, 'trusted'), Grant(share, 'read_only'), own=own), system=facts)
        self.assertEqual(held[held.index('--bind'):-len(END)], [
            '--bind', WORK, WORK, '--ro-bind', share, share, '--tmpfs', data, '--tmpfs', inside])

    def test_what_the_walk_found_is_bound_read_only_over_the_folders(self):
        found = contain.arguments(call(), contain.Scan(gits=(WORK + '/.git', WORK + '/sub/.git'),
                                                       links=(WORK + '/node_modules/.pnpm',)), Facts(snap=False))
        self.assertEqual(found[found.index('--bind'):-len(END)], [
            '--bind', WORK, WORK, '--ro-bind', WORK + '/node_modules/.pnpm', WORK + '/node_modules/.pnpm',
            '--ro-bind', WORK + '/.git', WORK + '/.git', '--ro-bind', WORK + '/sub/.git', WORK + '/sub/.git'])

    def test_hides_home_reads_the_setting(self):
        self.assertTrue(contain.hides_home(None))
        self.assertTrue(contain.hides_home({}))
        self.assertTrue(contain.hides_home({HIDE_HOME: True}))
        self.assertFalse(contain.hides_home({HIDE_HOME: False}))


class Tree(unittest.TestCase):
    """Real folders and files the test made under a temporary folder, hard links among them."""
    under = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-contain-', dir=self.under)
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.work = self.folder('work')
        self.store = self.folder('store')

    def folder(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def file(self, *parts, text='x'):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text(text)
        return path

    def linked(self, *parts, to=None):
        """A file in the store, and a second name for it at `parts`."""
        target = to or self.file('store', *parts)
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.link(target, path)
        return path

    def folders(self, *grants, own=()):
        return Folders(self.work, grants or (Grant(self.work, 'trusted'),), own)


class UnchangedTests(Tree):
    """Written before WP-301's second half: with no skill loaded, no folder of skills in the run's folders and no place in
    sight, the finished profile is the one it was, argument for argument."""

    def test_the_profile_of_folders_with_everything_the_walk_finds_is_as_it_was(self):
        home, data = self.folder('home'), self.folder('home', 'data')
        docs, state = self.folder('docs'), self.folder('docs', 'state')
        git, env, tool = self.folder('work', '.git'), self.file('work', '.env'), self.folder('home', '.rustup')
        self.linked('work', 'vendor', 'lib.js')
        self.file('work', 'mine.txt')
        held = socket.socket(socket.AF_UNIX)
        self.addCleanup(held.close)
        held.bind(os.path.join(self.work, 's.sock'))
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(docs, 'read_only')), (data, state))

        class System(Facts):
            def is_dir(self, path):
                return os.path.isdir(path) if path != contain.SNAP_DATA else False
        with mock.patch.object(contain, 'HIDDEN', ('/run',)):
            form, found = contain.prepared(contain.Call(folders, home, self.work, binds=(tool,)), System())
        vendor, sock = os.path.join(self.work, 'vendor'), os.path.join(self.work, 's.sock')
        self.assertEqual(list(form.front), [
            *START, '--tmpfs', home, '--ro-bind-try', tool, tool, '--bind', self.work, self.work, '--ro-bind', docs, docs,
            '--ro-bind', vendor, vendor, '--ro-bind', git, git, '--ro-bind', '/dev/null', sock,
            '--ro-bind', '/dev/null', env, '--tmpfs', state, *END[:-2], self.work, '--', '/bin/sh', '-c'])
        self.assertEqual((found.gits, found.links, found.sockets, found.guarded), ((git,), (vendor,), (sock,), (env,)))


class SkillTests(Tree):
    """What a contained command sees of skills (WP-301): the places hidden, the skills shown, the folders of skills in the
    run's writable folders read-only."""
    under = '/var/tmp'  # /tmp is hidden whole

    def setUp(self):
        super().setUp()
        self.home, self.data = self.folder('home'), self.folder('home', 'data')
        self.system = Facts(snap=False)
        # The folders the test made are real; `/var/snap`, which this computer may or may not have, is not there.
        self.system.is_dir = lambda path: path != contain.SNAP_DATA and os.path.isdir(path)

    def call(self, *grants, **options):
        folders = Folders(self.work, grants or (Grant(self.work, 'trusted'),), (self.data,))
        return contain.Call(folders, self.home, **options)

    def after_head(self, made):
        """The arguments between the head and the tail of the profile of `made`, finished as a command's is."""
        argv = list(contain.prepared(made, self.system)[0].front)
        return argv[argv.index('/run') + 1:argv.index('--unshare-user')]

    def test_the_finished_profile_with_a_library_skill_a_place_and_a_project_s_skills_in_order(self):
        etc, shown = self.folder('etc', 'codex', 'skills'), self.folder('home', 'data', 'skills', 'sums')
        self.folder('home', 'data', 'skills', 'other')
        git, project = self.folder('work', '.git'), self.folder('work', '.agents', 'skills')
        found = self.after_head(self.call(places=(etc, etc, os.path.join(self.root, 'none')), skills=(shown,)))
        print('\nThe profile with skills:', found)
        holds = os.path.dirname(project)
        self.assertEqual(found, ['--tmpfs', self.home, '--tmpfs', etc, '--bind', self.work, self.work,
                                 '--bind', holds, holds, '--ro-bind', git, git, '--ro-bind', project, project, '--ro-bind', shown, shown])

    def test_with_the_home_folder_shown_its_places_and_tureen_s_own_are_hidden_and_only_shown_skills_seen(self):
        places = [self.folder('home', first, 'skills') for first in ('.agents', '.claude', '.codex')]
        shown = [self.folder('home', '.claude', 'skills', 'a'), self.folder('home', 'data', 'skills', 'b')]
        found = self.after_head(self.call(hide_home=False, places=tuple(places), skills=tuple(shown)))
        self.assertEqual(found, [*(word for path in places for word in ('--tmpfs', path)), '--bind', self.work, self.work,
                                 '--tmpfs', self.data, *(word for path in shown for word in ('--ro-bind', path, path))])
        inside = [found[at + 1] for at, word in enumerate(found) if word.startswith(('--bind', '--ro-bind'))
                  and (found[at + 1] + '/').startswith(self.data + '/')]
        self.assertEqual(inside, shown[1:])

    def test_a_place_a_bind_back_would_show_is_hidden_after_it_and_one_in_the_run_s_folders_is_not(self):
        tools, place = self.folder('home', 'tools'), self.folder('home', 'tools', 'skills')
        inside, link = self.folder('work', 'shared'), os.path.join(self.root, 'link')
        os.symlink(self.store, link)
        found = self.after_head(self.call(binds=(tools,), places=(place, inside, link)))
        self.assertEqual(found, ['--tmpfs', self.home, '--ro-bind-try', tools, tools, '--tmpfs', place,
                                 '--bind', self.work, self.work, '--ro-bind', inside, inside])

    def test_a_folder_of_the_run_inside_a_place_is_shown_over_it(self):
        place, grant = self.folder('shared'), self.folder('shared', 'mine')
        found = self.after_head(self.call(Grant(self.work, 'trusted'), Grant(grant, 'read_only'), places=(place,)))
        self.assertLess(found.index(place), found.index(grant))

    def test_the_folder_that_holds_a_folder_of_skills_is_a_mount_too_among_the_grants_in_depth_order(self):
        holds, deep = self.folder('work', '.agents'), self.folder('work', 'a', 'b', '.claude')
        top, low = self.folder('work', '.agents', 'skills'), self.folder('work', 'a', 'b', '.claude', 'skills')
        kept, docs = self.folder('work', '.agents', 'docs'), self.folder('work', 'a')
        self.folder('work', '.agents', 'skills', 'x', '.agents', 'skills')  # in one found: read-only with it
        self.file('work', '.agents', 'mine.txt')
        linked = self.linked('work', '.agents', 'linked', 'lib.js')
        found = self.after_head(self.call(Grant(self.work, 'trusted'), Grant(kept, 'read_only')))
        self.assertEqual(found, ['--tmpfs', self.home, '--bind', self.work, self.work, '--bind', holds, holds,
                                 '--ro-bind', kept, kept, '--bind', deep, deep,
                                 '--ro-bind', os.path.dirname(linked), os.path.dirname(linked),
                                 '--ro-bind', top, top, '--ro-bind', low, low])
        # A mount or read-only already: the folder granted itself, and one in a read-only folder of the run.
        found = self.after_head(self.call(Grant(holds, 'trusted'), Grant(docs, 'read_only')))
        self.assertEqual([found[at + 1] for at, word in enumerate(found) if word == '--bind'], [holds])
        self.assertIsNone(contain.holder(low, self.folders(Grant(self.work, 'trusted'), Grant(docs, 'read_only')), ()))
        self.assertIsNone(contain.holder(self.store, self.folders(), ()))

    def test_a_link_in_place_of_the_folder_that_holds_one_refuses_the_command(self):
        project, holds = self.folder('work', '.agents', 'skills'), os.path.join(self.work, '.agents')
        os.rename(holds, holds + '-was')
        os.symlink(holds + '-was', holds)
        with self.assertRaises(contain.Refused) as raised:
            contain._still(self.call(), [], contain.Scan(skills=(project,)))
        self.assertIn(f'{holds} is no longer the folder', str(raised.exception))

    def test_a_skill_whose_folder_is_or_holds_a_place_is_not_shown(self):
        repo, place = self.folder('repo'), self.folder('repo', 'skills')
        for path in (repo, place):
            with self.subTest(path=path), self.assertLogs(contain.log, 'WARNING'):
                found = self.after_head(self.call(places=(place,), skills=(path,)))
                self.assertEqual(found, ['--tmpfs', self.home, '--tmpfs', place, '--bind', self.work, self.work])
        inner = self.folder('repo', 'skills', 'one')
        self.assertFalse(contain.skill_fault(inner, self.folders(), self.home, (place,)))

    def test_the_root_as_a_place_refuses_the_command_with_nothing_faked(self):
        system = contain.System()
        self.assertTrue(system.plain_folder('/'))
        with self.assertRaises(contain.Refused) as raised:
            contain.prepared(self.call(places=('/',)), system)
        self.assertIn('Commands cannot run: / is a folder skills are kept in', str(raised.exception))

    def test_a_place_every_command_needs_refuses_the_command(self):
        for path, needed in (('/usr', '/usr/bin'), ('/', '/bin'), ('/usr/bin', '/usr/bin')):
            with self.subTest(path=path), self.assertRaises(contain.Refused) as raised:
                contain.fit(self.call(places=(path,)), self.system)
            self.assertEqual(raised.exception.reason, contain.HIDES)
            self.assertIn(f'{path} is a folder skills are kept in, which the sandbox hides from a command, and it is or '
                          f'holds {needed}, which every command needs.', str(raised.exception))

    def test_a_skill_whose_folder_may_not_be_shown_is_left_out(self):
        library = self.folder('home', 'data', 'skills')
        for path in (self.home, self.root, self.data, library, self.folder('home', 'data', 'runs'), self.work, '/run',
                     '/proc/self', '/'):
            with self.subTest(path=path):
                made = self.call(skills=(path,))
                self.assertTrue(contain.skill_fault(path, made.folders, self.home))
                with self.assertLogs(contain.log, 'WARNING'):
                    self.assertNotIn(['--ro-bind', path, path], [contain.arguments(made, system=self.system)[at:at + 3]
                                                                 for at in range(8, 40)])
        for path in (os.path.join(library, 'x'), self.folder('home', '.agents', 'skills', 'x'), self.store):
            self.assertFalse(contain.skill_fault(path, self.call().folders, self.home))

    def test_the_walk_finds_folders_of_skills_at_any_depth_enters_them_and_follows_a_link_into_the_folder(self):
        top = self.folder('work', '.agents', 'skills')
        git, env = self.folder('work', '.agents', 'skills', 'x', '.git'), self.file('work', '.agents', 'skills', 'x', '.env')
        deep, kept = self.folder('work', 'pkg', '.Claude', 'Skills'), self.folder('work', 'kept')
        self.folder('work', '.codex')
        os.symlink(kept, os.path.join(self.work, '.codex', 'skills'))
        moved = self.folder('work', 'moved', 'skills')
        self.folder('work', 'other')
        os.symlink(os.path.dirname(moved), os.path.join(self.work, 'other', '.agents'))
        os.symlink(self.store, os.path.join(self.folder('work', 'far', '.agents'), 'skills'))  # leads out: not followed
        self.folder('work', 'skills')
        found = contain.scan(self.folders())
        self.assertEqual(sorted(found.skills), sorted([top, deep, kept, moved]))
        self.assertEqual((found.gits, found.guarded), ((git,), (env,)))
        self.assertEqual(contain.scan(self.folders(Grant(self.work, 'read_only'))).skills, ())

    def test_secrets_of_a_shown_skill_are_covered_after_it_is_bound(self):
        shown, env = self.folder('store', 'sums'), self.file('store', 'sums', '.env')
        found = self.after_head(self.call(skills=(shown,)))
        self.assertEqual(found[-6:], ['--ro-bind', shown, shown, '--ro-bind', '/dev/null', env])

    def test_a_shown_skill_or_a_folder_of_skills_a_link_took_the_place_of_refuses_the_command(self):
        shown = self.folder('store', 'sums')
        project = self.folder('work', '.agents', 'skills')
        for path, scan in ((shown, contain.Scan()), (project, contain.Scan(skills=(project,)))):
            made = self.call(skills=(shown,))
            contain._still(made, [], scan)
            os.rename(path, path + '-was')
            os.symlink(path + '-was', path)
            with self.subTest(path=path), self.assertRaises(contain.Refused) as raised:
                contain._still(made, [], scan)
            self.assertEqual(raised.exception.reason, contain.CHANGED)
            os.unlink(path)
            os.rename(path + '-was', path)


class WalkTests(Tree):
    def test_every_git_is_found_at_any_depth_and_never_entered(self):
        self.folder('work', '.git', 'hooks')
        self.file('work', '.git', 'objects', 'linked')
        self.file('work', 'vendor', 'lib', '.git', text='gitdir: ../../../work/.git/modules/lib\n')
        self.folder('work', 'deep', 'a', 'b', 'c', 'nested', '.GIT')
        self.folder('elsewhere', 'real')
        self.file('work', 'moved', '.git', text='gitdir: ../plain-folder\n')
        self.folder('work', 'plain-folder')
        os.symlink(os.path.join(self.root, 'elsewhere', 'real'), os.path.join(self.work, 'linked-out'))
        self.folder('work', 'link-in', 'target')
        os.symlink(os.path.join(self.work, 'link-in', 'target'), os.path.join(self.work, 'link-in', '.git'))
        found = contain.scan(self.folders())
        self.assertEqual(sorted(found.gits), sorted([
            os.path.join(self.work, '.git'), os.path.join(self.work, 'vendor', 'lib', '.git'),
            os.path.join(self.work, 'deep', 'a', 'b', 'c', 'nested', '.GIT'), os.path.join(self.work, 'moved', '.git'),
            os.path.join(self.work, 'plain-folder'), os.path.join(self.work, 'link-in', 'target')]))
        self.assertEqual(found.links, ())

    def test_a_bare_repository_found_or_recorded_is_bound_read_only(self):
        self.file('work', 'remote.git', 'HEAD', text='ref: refs/heads/main\n')
        self.folder('work', 'remote.git', 'objects')
        self.folder('work', 'remote.git', 'refs')
        # The control: a folder with only two of the three is an ordinary folder.
        self.file('work', 'half', 'HEAD')
        self.folder('work', 'half', 'objects')
        found = contain.scan(self.folders())
        bare = os.path.join(self.work, 'remote.git')
        self.assertEqual(found.gits, (bare,))
        # One the record holds is bound whatever the walk meets, and only inside a folder a command may change.
        recorded = self.folder('work', 'kept')
        found = contain.scan(self.folders(Grant(self.work, 'trusted', bare=(recorded, '/elsewhere/x.git'))))
        self.assertEqual(sorted(found.gits), sorted([bare, recorded]))
        args = contain.arguments(call(), found, system=Facts(snap=False))
        binds = [args[at:at + 3] for at, arg in enumerate(args) if arg == '--ro-bind' and at > 4]
        self.assertIn(['--ro-bind', bare, bare], binds)
        self.assertIn(['--ro-bind', recorded, recorded], binds)
        self.assertLess(args.index('--bind'), args.index(bare))  # bound over the folder, after it

    def test_a_read_only_folder_and_tureens_own_folders_are_not_walked(self):
        self.folder('work', 'docs', '.git')
        self.folder('work', 'data', '.git')
        found = contain.scan(self.folders(Grant(self.work, 'trusted'), Grant(self.folder('work', 'docs'),
                                                                               'read_only'),
                                          own=(self.folder('work', 'data'),)))
        self.assertEqual(found, contain.Scan())

    def test_a_link_out_is_found_and_one_whose_names_are_all_inside_is_an_ordinary_file(self):
        out = self.linked('work', 'src', 'out.js')
        self.file('work', 'src', 'mine.js')
        self.linked('work', 'b', 'a-again.txt', to=self.file('work', 'a.txt'))
        other = self.folder('other')
        os.link(self.file('other', 'shared.txt'), os.path.join(self.work, 'shared.txt'))
        found = contain.scan(self.folders())
        self.assertEqual(found.links, (os.path.join(self.work, 'shared.txt'), out))
        # Both names in the run's writable folders: nothing to protect.
        found = contain.scan(Folders(self.work, (Grant(self.work, 'trusted'), Grant(other, 'ask'))))
        self.assertEqual(found.links, (out,))
        # The other name in a read-only folder of the run is a link out: a write would change that folder's file.
        found = contain.scan(Folders(self.work, (Grant(self.work, 'trusted'), Grant(other, 'read_only'))))
        self.assertEqual(found.links, (os.path.join(self.work, 'shared.txt'), out))

    def test_folders_holding_only_linked_files_are_bound_whole_and_merged_upward(self):
        """pnpm's shape: a store of hard links under node_modules/.pnpm, with a built file in one package."""
        for package in range(6):
            for name in ('index.js', 'lib/a.js', 'lib/b.js'):
                self.linked('work', 'node_modules', '.pnpm', f'p{package}@1', 'node_modules', f'p{package}', name)
        built = self.file('work', 'node_modules', '.pnpm', 'p0@1', 'node_modules', 'p0', 'build', 'addon.node')
        self.file('work', 'node_modules', '.cache', 'x')
        self.file('work', 'src', 'main.js')
        pnpm = os.path.join(self.work, 'node_modules', '.pnpm')
        package = os.path.join(pnpm, 'p0@1', 'node_modules', 'p0')
        whole = contain.scan(self.folders())
        self.assertEqual(whole.links, tuple(sorted(
            [os.path.join(package, 'index.js'), os.path.join(package, 'lib')]
            + [os.path.join(pnpm, f'p{n}@1') for n in range(1, 6)])))
        self.assertEqual(whole.made_read_only, 0)
        merged = contain.scan(self.folders(), budget=2)
        self.assertEqual(merged.links, (pnpm,))
        self.assertEqual(merged.made_read_only, 1)
        self.assertTrue(os.path.exists(built))

    def test_over_the_ceiling_the_folder_is_refused_in_words(self):
        for name in ('a', 'b', 'c'):
            self.linked('work', name)
        self.file('work', 'mine')
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), budget=2)
        self.assertEqual(raised.exception.reason, contain.TOO_LINKED)
        self.assertIn(f'Commands cannot run in {self.work}', str(raised.exception))
        self.assertIn('Grant a smaller folder', raised.exception.sentence)
        self.assertEqual(len(contain.scan(self.folders(), budget=3).links), 3)

    def test_a_folder_of_nothing_but_linked_files_is_refused_rather_than_made_read_only_whole(self):
        self.linked('work', 'only')
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders())
        self.assertEqual(raised.exception.reason, contain.TOO_LINKED)

    def test_the_walk_is_bounded_and_stopped_by_a_cancel(self):
        for name in range(300):
            self.file('work', f'f{name}')
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), entries=100)
        self.assertEqual(raised.exception.reason, contain.TOO_LARGE)
        self.assertIn('too large to check for files linked to files outside it and for files that may hold secrets',
                      raised.exception.sentence)
        self.assertIn('went past 100 entries, and a command is not run with such files uncovered',
                      str(raised.exception))
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), seconds=-1)
        self.assertEqual(raised.exception.reason, contain.TOO_LARGE)
        self.assertIn('went past -1 seconds', str(raised.exception))
        self.assertEqual((contain.WALK_ENTRIES, contain.WALK_SECONDS), (200_000, 10.0))
        stop = threading.Event()
        stop.is_cancelled = stop.is_set  # type: ignore[attr-defined]
        stop.set()
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), cancel=stop)
        self.assertEqual(raised.exception.reason, contain.STOPPED)
        self.assertEqual(contain.scan(self.folders()), contain.Scan())


    def test_the_listing_is_read_entry_by_entry_under_the_bounds(self):
        for name in range(300):
            self.file('work', f'f{name}')
        taken = []
        real = os.scandir

        class Counted:
            def __init__(self, path):
                self.listing = real(path)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.listing.close()

            def __iter__(self):
                return self

            def __next__(self):
                taken.append(1)
                return next(self.listing)
        with mock.patch.object(contain.os, 'scandir', Counted), self.assertRaises(contain.Refused):
            contain.scan(self.folders(), entries=10)
        # Stopped at the eleventh entry: the listing is read entry by entry, never whole first.
        self.assertEqual(len(taken), 11)

    def test_a_folder_that_cannot_be_listed_is_refused_where_a_command_could_reach_it(self):
        closed = self.folder('work', 'closed')
        self.file('work', 'closed', 'inside')
        self.addCleanup(os.chmod, closed, 0o755)
        for mode in (0o000, 0o100, 0o300):
            os.chmod(closed, mode)
            if os.access(closed, os.R_OK):
                self.skipTest('This user can list any folder (root)')
            with self.subTest(mode=oct(mode)), self.assertRaises(contain.Refused) as raised:
                contain.scan(self.folders())
            self.assertEqual(raised.exception.reason, contain.UNREADABLE)
            self.assertIn(closed, str(raised.exception))
            self.assertIn(closed, raised.exception.sentence)
        # In a read-only folder, one that cannot be entered either is out of reach and left; one that can is not.
        os.chmod(closed, 0o000)
        read_only = Folders(self.work, (Grant(self.work, 'read_only'),))
        self.assertEqual(contain.scan(read_only), contain.Scan())
        os.chmod(closed, 0o100)
        with self.assertRaises(contain.Refused):
            contain.scan(read_only)


class FormTests(Tree):
    def test_the_form_is_the_profile_then_sh_c_with_where_it_runs_in_words(self):
        self.folder('work', '.git')
        made = contain.form(contain.Call(self.folders(), os.path.join(self.root, 'home')), Facts(snap=False))
        self.assertIsInstance(made, runner.Form)
        self.assertEqual(made.where, 'in a sandbox with no network')
        self.assertEqual(made.front[-3:], ('--', '/bin/sh', '-c'))
        self.assertIn(('--ro-bind', os.path.join(self.work, '.git')), list(zip(made.front, made.front[1:])))
        made = contain.form(contain.Call(self.folders(), os.path.join(self.root, 'home'), network=True),
                            Facts(snap=False))
        self.assertTrue(made.where.startswith('in a sandbox with the network on'))
        self.assertIn('services on this computer and on the local network', made.where)
        self.assertNotIn('--unshare-net', made.front)

    def test_read_only_linked_folders_are_named_and_a_run_without_a_folder_is_refused(self):
        for name in ('a', 'b'):
            self.linked('work', 'vendor', name)
        self.file('work', 'mine')
        made = contain.form(contain.Call(self.folders(), self.root), Facts(snap=False))
        self.assertIn('read-only there, since they hold files that also have names outside: vendor', made.where)
        with self.assertRaises(contain.Refused) as raised:
            contain.form(contain.Call(Folders(None, ()), self.root), Facts(snap=False))
        self.assertEqual(raised.exception.reason, contain.NO_FOLDER)

    def test_a_writable_folder_of_the_run_under_a_read_only_merged_folder_is_named(self):
        # Point 10: vendor holds only linked files and the further granted vendor/inner; merged, it covers that grant.
        for name in ('a', 'b'):
            self.linked('work', 'vendor', name)
        inner = self.folder('work', 'vendor', 'inner')
        self.file('work', 'mine')
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(inner, 'trusted')))
        made = contain.form(contain.Call(folders, self.root), Facts(snap=False))
        self.assertIn('read-only there, since they hold files that also have names outside: vendor', made.where)
        self.assertIn('; so these folders of the run are read-only for commands too: vendor/inner', made.where)
        self.assertLess(made.front.index(inner), made.front.index(os.path.join(self.work, 'vendor')))
        made = contain.form(contain.Call(self.folders(), self.root), Facts(snap=False))
        self.assertNotIn('read-only for commands too', made.where)


class FitTests(unittest.TestCase):
    """Points 1, 2b and 3: folders a command may not be given, refused before anything is walked or started."""

    def refused(self, *grants, own=(), dirs=()):
        with self.assertRaises(contain.Refused) as raised:
            contain.fit(call(*grants, working=grants[0].path, own=own), Facts(snap=False, dirs=dirs))
        return raised.exception

    def test_a_folder_that_is_holds_or_lies_inside_what_the_sandbox_hides_is_refused(self):
        for folder, hidden in (('/', '/tmp'), ('/tmp', '/tmp'), ('/run', '/run'), ('/run/user/1000', '/run'),
                               ('/run/user/1000/app', '/run'), ('/proc', '/proc'), ('/proc/self/cwd', '/proc'),
                               ('/dev', '/dev'), ('/dev/shm', '/dev'), ('/sys', '/sys'), ('/sys/fs', '/sys'),
                               ('/var', '/var/snap'), ('/var/snap', '/var/snap')):
            for trust in ('trusted', 'read_only'):
                with self.subTest(folder=folder, trust=trust):
                    refused = self.refused(Grant(WORK, 'trusted'), Grant(folder, trust))
                    self.assertEqual(refused.reason, contain.HIDES)
                    self.assertIn(f'with {folder} among their folders', str(refused))
                    self.assertIn(hidden, str(refused))
                    self.assertIn(folder, refused.sentence)
        self.assertEqual(set(contain.HIDDEN), {'/tmp', '/run', '/proc', '/dev', '/sys', '/var/snap'})

    def test_a_folder_inside_tmp_var_tmp_or_holding_the_home_folder_read_only_stays_allowed(self):
        for folder in ('/tmp/work', '/var/tmp/work', '/var/snap/app/common', '/home', HOME, WORK):
            with self.subTest(folder=folder):
                contain.fit(call(Grant(folder, 'trusted'), working=folder), Facts(snap=False))
        data = HOME + '/.local/share/tureen'
        contain.fit(call(Grant('/home', 'read_only'), working='/home', own=(data,)), Facts(snap=False, dirs=(data,)))

    def test_a_folder_that_is_or_lies_inside_a_git_is_refused(self):
        for folder in (WORK + '/.git', WORK + '/.git/hooks', '/srv/repo.git/x/.GIT/objects', WORK + '/.Git'):
            with self.subTest(folder=folder):
                refused = self.refused(Grant(WORK, 'trusted'), Grant(folder, 'read_only'))
                self.assertEqual(refused.reason, contain.GIT)
                self.assertIn(folder, refused.sentence)
                self.assertIn('.git', str(refused))
        contain.fit(call(Grant(WORK + '/.github', 'trusted'), working=WORK + '/.github'), Facts(snap=False))

    def test_a_writable_folder_holding_one_of_tureens_own_folders_that_exists_is_refused(self):
        data, gone = HOME + '/.local/share/tureen', HOME + '/.cache/tureen'
        for trust in ('trusted', 'ask'):
            with self.subTest(trust=trust):
                refused = self.refused(Grant(HOME, trust), own=(data, gone), dirs=(data,))
                self.assertEqual(refused.reason, contain.OWN)
                self.assertIn(HOME, refused.sentence)
                self.assertIn(data, refused.sentence)
                self.assertIn(data, str(refused))
        # One that does not exist, or a read-only folder that holds one (the tmpfs hides it), stays.
        contain.fit(call(Grant(HOME, 'trusted'), working=HOME, own=(gone,)), Facts(snap=False))
        contain.fit(call(Grant(HOME, 'read_only'), working=HOME, own=(data,)), Facts(snap=False, dirs=(data,)))


class StillTests(Tree):
    """Point 2a: just before the arguments are made, every path to be bound is looked at again, through no link."""

    def test_a_folder_of_the_run_that_a_link_stands_in_place_of_or_on_the_way_to_is_refused(self):
        nested = self.folder('work', 'a', 'x')
        outside = self.folder('outside')
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(nested, 'trusted')))
        contain._still(contain.Call(folders, self.root), [], contain.Scan())
        os.rename(os.path.join(self.work, 'a'), os.path.join(self.work, 'a-moved'))
        self.folder('work', 'a')
        os.symlink(outside, nested)
        with self.assertRaises(contain.Refused) as raised:
            contain.form(contain.Call(folders, self.root), Facts(snap=False))
        self.assertEqual(raised.exception.reason, contain.CHANGED)
        self.assertIn(nested, str(raised.exception))
        self.assertIn(nested, raised.exception.sentence)
        # A link on the way to it.
        os.unlink(nested)
        os.rmdir(os.path.join(self.work, 'a'))
        os.symlink(os.path.join(self.work, 'a-moved'), os.path.join(self.work, 'a'))
        with self.assertRaises(contain.Refused):
            contain._still(contain.Call(folders, self.root), [], contain.Scan())

    def test_a_bind_back_a_merged_folder_a_git_or_a_socket_turned_link_is_refused(self):
        home = self.folder('home')
        tools = self.folder('home', '.rustup')
        unit = self.folder('work', 'vendor')
        git = self.folder('work', '.git')
        outside = self.folder('outside')
        folders = self.folders()
        found = contain.Scan(gits=(git,), links=(unit,))
        contain._still(contain.Call(folders, home), [tools, os.path.join(home, '.cargo')], found)  # missing: fine
        for path in (tools, unit, git):
            with self.subTest(path=path):
                os.rename(path, path + '-moved')
                os.symlink(outside, path)
                with self.assertRaises(contain.Refused) as raised:
                    contain._still(contain.Call(folders, home), [tools], found)
                self.assertEqual((raised.exception.reason, str(raised.exception).split(': ')[1].split()[0]),
                                 (contain.CHANGED, path))
                os.unlink(path)
                os.rename(path + '-moved', path)
        with self.assertRaises(contain.Refused):  # gone
            contain._still(contain.Call(folders, home), [], contain.Scan(sockets=(os.path.join(self.work, 's'),)))


class SocketTests(Tree):
    """Point 5: Unix sockets in every folder of the run and the bind-backs, each covered by /dev/null."""

    def sock(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        made = socket.socket(socket.AF_UNIX)
        self.addCleanup(made.close)
        made.bind(path)
        return path

    def test_sockets_are_found_in_writable_and_read_only_folders_and_bind_backs_and_covered(self):
        docs = self.folder('docs')
        home = self.folder('home')
        tools = self.folder('home', '.rustup')
        found = [self.sock('work', 'run', 'a.sock'), self.sock('docs', 'b.sock'), self.sock('home', '.rustup', 'c')]
        self.sock('home', 'not-bound.sock')
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(docs, 'read_only')))
        self.assertEqual(sorted(contain.scan(folders, binds=[tools]).sockets), sorted(found))
        made = contain.form(contain.Call(folders, home, binds=(tools,)), Facts(snap=False))
        covered = [made.front[at - 1:at + 2] for at, arg in enumerate(made.front) if arg == '/dev/null']
        self.assertEqual(sorted(covered), sorted(('--ro-bind', '/dev/null', path) for path in found))
        self.assertTrue(all(made.front[made.front.index(path) - 2] == '--ro-bind' for path in found))
        self.assertIn('; 3 Unix sockets in its folders covered, out of reach', made.where)
        self.assertLess(made.front.index(docs), made.front.index(found[1]))

    def test_sockets_count_against_the_binds_and_over_them_the_run_is_refused(self):
        for name in range(3):
            self.sock('work', f's{name}')
        self.assertEqual(len(contain.scan(self.folders(), budget=3).sockets), 3)
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), budget=2)
        self.assertEqual(raised.exception.reason, contain.SOCKETS)
        self.assertIn('3 Unix sockets', str(raised.exception))
        self.assertIn(self.work, raised.exception.sentence)
        for name in ('a', 'b'):
            self.linked('work', 'vendor', name)
        self.file('work', 'mine')
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), budget=3)
        self.assertEqual(raised.exception.reason, contain.TOO_LINKED)
        self.assertEqual(len(contain.scan(self.folders(), budget=4).links), 1)


class SecretTests(Tree):
    """WP-191: the files that may hold secrets (`tools.os.secret`, the user's patterns beside Tureen's) found by the
    same walk and covered: `/dev/null` over each file, an empty read-only tmpfs over a folder everything under which
    matches, both after every other bind; a hard link's other name and a link's target too; each granted folder's
    switch deciding for the files the deepest grant holds; past the walk's bound and past `MOST_COVERS`, refused. Every
    file is one the test wrote, with made-up content."""

    def tree(self):
        """A `.env`, a key file, one in a sub-folder, a matching folder, a link named so, a link to one, a hard-linked
        pair, and an ordinary file beside them."""
        self.env = self.file('work', '.env', text='MADE_UP=1\n')
        self.key = self.file('work', 'server.key')
        self.deep = self.file('work', 'config', 'deploy', 'id_ed25519')
        self.ssh = self.folder('work', '.ssh')
        self.file('work', '.ssh', 'known_hosts')
        self.file('work', '.ssh', 'keys', 'id_rsa')
        self.target = self.file('work', 'settings.txt')
        os.symlink('settings.txt', os.path.join(self.work, 'link.env'))
        os.symlink('.env', os.path.join(self.work, 'env-link'))
        self.pem = self.file('work', 'cert.pem')
        self.copy = self.linked('work', 'notes', 'cert-copy.txt', to=self.pem)
        self.plain = self.file('work', 'plain.txt')

    def covers(self, args):
        """(files covered by /dev/null, folders covered by a read-only tmpfs) in `args`, in order."""
        files = [args[at + 2] for at, arg in enumerate(args) if arg == '--ro-bind' and args[at + 1] == '/dev/null']
        folders = [args[at + 1] for at, arg in enumerate(args) if arg == '--tmpfs'
                   and args[at + 2:at + 4] == ['--remount-ro', args[at + 1]]]
        return files, folders

    def test_each_kind_is_covered_after_the_folder_s_bind_and_an_ordinary_file_is_not(self):
        self.tree()
        found = contain.scan(self.folders())
        self.assertEqual(found.guarded, tuple(sorted([self.env, self.key, self.deep, self.pem, self.copy,
                                                      self.target])))
        self.assertEqual(found.guarded_folders, (self.ssh,))
        self.assertEqual(found.covered, 7)
        args = contain.arguments(call(Grant(self.work, 'trusted'), working=self.work), found, Facts(snap=False))
        print('\nWP-191 arguments:', args)
        files, folders = self.covers(args)
        self.assertEqual((files, folders), (list(found.guarded), [self.ssh]))
        bound = args.index('--bind')
        self.assertTrue(all(args.index(path) > bound for path in (*files, *folders)))
        self.assertNotIn(self.plain, args)
        self.assertNotIn(os.path.join(self.work, 'link.env'), args)  # its target, never the link
        self.assertNotIn(os.path.join(self.ssh, 'known_hosts'), args)  # under the folder covered whole
        self.assertLess(args.index(files[-1]), args.index(self.ssh))
        self.assertEqual(args[-len(END):-2], END[:-2])

    def test_after_git_merged_folders_and_sockets(self):
        self.folder('work', '.git')
        self.linked('work', 'vendor', 'lib.js')
        self.file('work', 'mine.js')
        self.file('work', 'vendor', 'mine.js')
        env = self.file('work', 'vendor', '.env')
        found = contain.scan(self.folders())
        args = contain.arguments(call(Grant(self.work, 'trusted'), working=self.work), found, Facts(snap=False))
        self.assertLess(args.index(os.path.join(self.work, '.git')), args.index(env))
        self.assertLess(args.index(found.links[0]), args.index(env))

    def test_the_user_s_patterns_count_too(self):
        made = self.file('work', 'private', 'notes.txt')
        self.assertEqual(contain.scan(self.folders()).guarded, ())
        self.assertEqual(contain.scan(self.folders(), guarded=['private/*']).guarded_folders,
                         (os.path.dirname(made),))
        self.assertEqual(contain.scan(self.folders(), guarded=['*.txt']).guarded, (made,))

    def test_an_example_environment_file_and_certificates_are_not_covered_unless_the_user_s_pattern_says(self):
        env = self.file('work', '.env.local')
        examples = [self.file('work', name) for name in ('.env.example', '.env.sample', '.env.template')]
        bundle = self.file('work', 'venv', 'certifi', 'cacert.pem')
        key = self.file('work', 'venv', 'server.pem')
        self.assertEqual(contain.scan(self.folders()).guarded, tuple(sorted([env, key])))
        self.assertEqual(contain.scan(self.folders(), guarded=['.env.example', 'cacert.pem']).guarded,
                         tuple(sorted([env, key, examples[0], bundle])))

    def test_the_folder_s_switch_on_covers_nothing(self):
        self.tree()
        found = contain.scan(self.folders(Grant(self.work, 'trusted', show_secrets=True)))
        self.assertEqual((found.guarded, found.guarded_folders, found.covered), ((), (), 0))

    def test_two_folders_with_different_switches_and_the_deepest_grant_decides(self):
        docs = self.folder('docs')
        mine = self.file('work', '.env')
        theirs = self.file('docs', '.env')
        inner = self.folder('work', 'shown')
        inside = self.file('work', 'shown', 'id_rsa')
        ssh_shown = self.folder('work', 'shown', '.ssh')
        self.file('work', 'shown', '.ssh', 'config')
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(docs, 'read_only', show_secrets=True),
                                      Grant(inner, 'trusted', show_secrets=True)))
        found = contain.scan(folders)
        self.assertEqual((found.guarded, found.guarded_folders), ((mine,), ()))
        self.assertNotIn(ssh_shown, found.guarded_folders)
        self.assertNotIn(inside, found.guarded)
        # Turned the other way, a read-only folder's files are covered too.
        folders = Folders(self.work, (Grant(self.work, 'trusted', show_secrets=True), Grant(docs, 'read_only')))
        self.assertEqual(contain.scan(folders).guarded, (theirs,))

    def test_a_folder_covered_whole_that_holds_a_granted_folder_is_covered_file_by_file(self):
        ssh = self.folder('work', '.ssh')
        key = self.file('work', '.ssh', 'id_rsa')
        nested = self.folder('work', '.ssh', 'granted')
        self.file('work', '.ssh', 'granted', 'shown')
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(nested, 'trusted', show_secrets=True)))
        found = contain.scan(folders)
        self.assertEqual((found.guarded, found.guarded_folders), ((key,), ()))
        self.assertNotIn(ssh, found.guarded_folders)

    def test_a_working_folder_that_itself_matches_is_covered_file_by_file_never_whole(self):
        inside = self.folder('work', '.gnupg')
        made = self.file('work', '.gnupg', 'pubring.kbx')
        sub = self.folder('work', '.gnupg', 'private-keys-v1.d')
        found = contain.scan(Folders(inside, (Grant(inside, 'trusted'),)))
        self.assertEqual((found.guarded, found.guarded_folders), ((made,), (sub,)))

    def test_a_hard_link_s_other_names_in_the_run_s_folders_are_covered(self):
        docs = self.folder('docs')
        key = self.file('work', 'deploy.key')
        same = self.linked('work', 'readme-copy.txt', to=key)
        there = self.linked('docs', 'also.txt', to=key)
        under = self.file('work', '.ssh', 'id_rsa')
        beside = self.linked('work', 'harmless.txt', to=under)
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(docs, 'read_only', show_secrets=True)))
        found = contain.scan(folders)
        self.assertEqual(found.guarded, tuple(sorted([key, same, there, beside])))
        self.assertEqual(found.guarded_folders, (os.path.join(self.work, '.ssh'),))

    def test_a_link_s_target_is_covered_only_inside_the_run_s_folders_that_cover_it(self):
        outside = self.file('elsewhere', 'prod.env')
        shown = self.folder('shown')
        theirs = self.file('shown', 'value.txt')
        os.symlink(outside, os.path.join(self.work, 'out.env'))
        os.symlink(theirs, os.path.join(self.work, 'shown.env'))
        os.symlink(os.path.join(self.root, 'missing'), os.path.join(self.work, 'gone.env'))
        os.symlink('.', os.path.join(self.work, 'self.env'))
        keys = self.folder('work', 'keys')
        os.symlink('keys', os.path.join(self.work, '.ssh'))
        folders = Folders(self.work, (Grant(self.work, 'trusted'), Grant(shown, 'ask', show_secrets=True)))
        found = contain.scan(folders)
        self.assertEqual((found.guarded, found.guarded_folders), ((), (keys,)))

    def test_past_the_walk_s_bound_the_command_is_refused_in_words(self):
        for name in range(300):
            self.file('work', f'f{name}.env')
        self.assertEqual(len(contain.scan(self.folders()).guarded), 300)
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), entries=100)
        self.assertEqual(raised.exception.reason, contain.TOO_LARGE)
        self.assertIn('files that may hold secrets went past 100 entries', str(raised.exception))
        self.assertIn('not run with such files uncovered', str(raised.exception))
        self.assertIn('and for files that may hold secrets', raised.exception.sentence)
        # Showing them changes nothing: the walk is the same, for links, .git and sockets.
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(Grant(self.work, 'trusted', show_secrets=True)), entries=100)
        self.assertEqual(raised.exception.reason, contain.TOO_LARGE)

    def test_past_the_most_covers_the_command_is_refused_in_words(self):
        for name in range(4):
            self.file('work', f'f{name}.key')
        self.assertEqual(contain.MOST_COVERS, 2000)
        self.assertEqual(contain.scan(self.folders(), most=4).covered, 4)
        with self.assertRaises(contain.Refused) as raised:
            contain.scan(self.folders(), most=3)
        self.assertEqual(raised.exception.reason, contain.TOO_GUARDED)
        self.assertIn(f'Commands cannot run with {self.work} among their folders: they hold 4 files',
                      str(raised.exception))
        self.assertIn('Turn on Let Commands Read Secret Files for this folder', raised.exception.sentence)
        self.assertEqual(contain.scan(self.folders(Grant(self.work, 'trusted', show_secrets=True)), most=3).covered, 0)

    def test_a_cover_turned_link_since_the_walk_is_refused(self):
        env = self.file('work', '.env')
        found = contain.scan(self.folders())
        os.remove(env)
        os.symlink(self.file('elsewhere', 'x'), env)
        call_ = contain.Call(self.folders(), self.root)
        with mock.patch.object(contain, 'scan', return_value=found), self.assertRaises(contain.Refused) as raised:
            contain.form(call_, Facts(snap=False))
        self.assertEqual(raised.exception.reason, contain.CHANGED)
        self.assertIn(env, str(raised.exception))

    def test_the_form_tells_what_it_covered(self):
        self.tree()
        made, found = contain.prepared(contain.Call(self.folders(), self.root), Facts(snap=False))
        self.assertEqual(found.covered, 7)
        self.assertEqual(self.covers(list(made.front))[0], list(found.guarded))
        self.assertEqual(made.where, contain.NO_NETWORK)
        made, found = contain.prepared(contain.Call(self.folders(Grant(self.work, 'trusted', show_secrets=True)),
                                                    self.root), Facts(snap=False))
        self.assertEqual(found.covered, 0)
        self.assertNotIn('/dev/null', made.front)


class GuardedTests(unittest.TestCase):
    """The patterns made ready for a walk (`tools.os.Guarded`) are `secret`'s one definition."""

    def test_a_folder_everything_under_which_matches(self):
        from src.tools.os import Guarded, secret
        guard = Guarded(('private/*',))
        for path, whole in (('/w/.ssh', True), ('/w/.ssh/sub', True), ('/w/.gnupg', True), ('/w/private', True),
                            ('/w/.aws', False), ('/w/.env', False), ('/w', False), ('/.ssh/x/y', True)):
            with self.subTest(path=path):
                self.assertEqual(guard.folder(path), whole)
                self.assertEqual(secret(path + '/anything', ('private/*',)), whole or secret(path + '/anything'))
        self.assertTrue(guard.name('/w/.aws/credentials'))
        self.assertFalse(guard.name('/w/credentials.txt'))
        self.assertTrue(guard.name('/w/Server.KEY'))


class BindBackTests(Tree):
    def test_a_toolchain_is_suggested_by_its_marker_and_its_folder_and_never_once_confirmed(self):
        home = self.folder('home')
        rustup, cargo = self.folder('home', '.rustup'), self.folder('home', '.cargo', 'bin')
        self.folder('home', '.nvm', 'versions')
        self.file('work', 'Cargo.toml')
        self.assertEqual(contain.suggest(self.work, home), (rustup, cargo))
        self.assertEqual(contain.suggest(self.work, home, [rustup]), (cargo,))
        self.file('work', 'package.json')
        self.assertEqual(contain.suggest(self.work, home, [rustup, cargo]), (os.path.join(home, '.nvm', 'versions'),))
        self.assertEqual(contain.suggest(self.folder('empty'), home), ())

    def test_no_bind_back_holds_credentials(self):
        """Folders that hold credentials, and folders that hold them, are never in the table."""
        refused = ('.ssh', '.gnupg', '.config', '.config/gh', '.netrc', '.aws', '.docker', '.npmrc', '.pypirc',
                   '.cargo', '.local/share/keyrings', '.mozilla', '.config/google-chrome', '.kube', '.m2', '.gradle',
                   '.git-credentials', '.config/pip', '.local/share', '')
        for _name, markers, under in contain.BIND_BACKS:
            with self.subTest(folder=under):
                self.assertTrue(markers)
                self.assertNotIn(under, refused)
                self.assertFalse(any(under.startswith(path + '/') for path in ('.ssh', '.gnupg', '.aws', '.docker',
                                                                               '.config/gh', '.kube')))


class ServerProfileTests(Tree):
    """A stdio MCP server's sandbox (WP-188): its arguments, on folders the test made, with the system's facts faked."""

    def setUp(self):
        super().setUp()
        self.home = self.folder('home')
        self.data = '/srv/tureen-test-data'  # Tureen's data folder, said to exist (the test's folders are in /tmp,
        # which the sandbox hides whole)
        self.docs = self.folder('docs')
        self.out = self.folder('out')
        self.facts = Facts(dirs=(self.data,), links={contain.RESOLV_CONF: '/run/resolve/stub-resolv.conf'})

    def made(self, working, folders=(), program='/usr/bin/python3', own=None, **given):
        return contain.server_arguments(working, list(folders), self.home, (self.data,) if own is None else own,
                                        program, self.facts, **given)

    def test_the_profile_of_a_server_with_its_working_folder_and_further_folders(self):
        working = self.folder('home', 'project')
        found = self.made(working, [{'path': self.docs, 'write': False}, {'path': self.out, 'write': True}])
        self.assertEqual(found, [
            contain.BWRAP, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
            '--tmpfs', '/run', '--tmpfs', self.home, '--tmpfs', contain.SNAP_DATA,
            '--ro-bind-try', '/run/resolve/stub-resolv.conf', '/run/resolve/stub-resolv.conf',
            '--ro-bind', self.docs, self.docs, '--bind', self.out, self.out, '--bind', working, working,
            '--tmpfs', self.data,
            '--unshare-user', '--unshare-pid', '--unshare-ipc', '--new-session', '--die-with-parent',
            '--cap-drop', 'ALL', '--chdir', working, '--'])
        # The network stays on, and no launcher comes before the program: no Landlock for a server.
        self.assertNotIn('--unshare-net', found)
        self.assertNotIn('-I', found)

    def test_with_its_network_switched_off_the_sandbox_has_no_network_and_nothing_else_differs(self):
        """WP-224: the switch off adds `--unshare-net` and nothing else, where `/etc/resolv.conf` is no link into a
        hidden folder; where it is one, its target is not bound back either, since nothing there can be reached."""
        working = self.folder('home', 'project')
        folders = [{'path': self.docs, 'write': False}, {'path': self.out, 'write': True}]
        self.facts.links.pop(contain.RESOLV_CONF)
        on, off = self.made(working, folders, network=True), self.made(working, folders, network=False)
        self.assertEqual(self.made(working, folders), on)  # on unless said
        self.assertNotIn('--unshare-net', on)
        self.assertEqual(off.count('--unshare-net'), 1)
        self.assertEqual([word for word in off if word != '--unshare-net'], on)
        self.assertEqual(off[off.index('--unshare-net') - 1:off.index('--unshare-net') + 2],
                         ['--unshare-pid', '--unshare-net', '--unshare-ipc'])
        self.facts.links[contain.RESOLV_CONF] = '/run/resolve/stub-resolv.conf'
        on, off = self.made(working, folders), self.made(working, folders, network=False)
        self.assertIn('/run/resolve/stub-resolv.conf', on)
        self.assertNotIn('/run/resolve/stub-resolv.conf', off)
        self.assertIn('--unshare-net', off)

    def test_with_no_working_folder_it_starts_in_the_sandbox_s_own_empty_tmp(self):
        found = self.made(None)
        self.assertEqual(found[found.index('--chdir') + 1], contain.SERVER_CWD)
        self.assertEqual([word for word in found if word in ('--bind', '--ro-bind')], ['--ro-bind'])  # the root only

    def test_tureens_own_folders_are_hidden_even_where_a_folder_shows_them(self):
        own = self.folder('home', '.local', 'share', 'tureen')
        working = self.folder('home', 'project')
        found = self.made(working, own=(own, self.data))
        self.assertEqual(found.count(self.data), 1)
        self.assertNotIn(own, found)  # inside the hidden home folder, and shown by no folder
        with self.assertRaises(contain.Refused) as refused:
            self.made(working, [{'path': self.folder('home', '.local'), 'write': False}], own=(own,))
        self.assertIn('which the sandbox keeps from the server', refused.exception.sentence)

    def test_a_folder_that_may_not_be_given_is_refused_in_words(self):
        own = self.folder('home', '.config', 'tureen')
        git = self.folder('work', '.git')
        for path, kept in (('/', None), (self.home, self.home), (self.root, self.home), (own, own),
                           (os.path.join(own, 'inside'), None), (self.folder('home', '.config'), own),
                           ('/proc/self', '/proc'), ('/run', '/run'), ('/var', None), (git, '.git'),
                           (os.path.join(self.root, 'missing'), None)):
            with self.subTest(path=path):
                fault = contain.server_folder_fault(path, self.home, (own,))
                self.assertIsNotNone(fault)
                if kept is not None:
                    self.assertIn(f'it is, holds or lies inside {kept}, which the sandbox keeps from the server', fault)
        self.assertIn('There is no folder at', contain.server_folder_fault(os.path.join(own, 'inside'), self.home,
                                                                           (own,)))
        self.assertIn('The whole file system', contain.server_folder_fault('/', self.home, ()))
        for path in (self.docs, self.folder('home', 'project'), self.folder('home', '.npm')):
            with self.subTest(path=path):
                self.assertIsNone(contain.server_folder_fault(path, self.home, (own,)))
        with self.assertRaises(contain.Refused):
            self.made(self.home)
        with self.assertRaises(contain.Refused):
            self.made(None, [{'path': os.path.join(self.root, 'missing'), 'write': False}])

    def test_a_command_the_sandbox_would_hide_is_refused_unless_a_folder_shows_it(self):
        tool = self.file('home', '.local', 'bin', 'tool')
        folder = os.path.dirname(tool)
        with self.assertRaises(contain.Refused) as refused:
            self.made(None, program=tool)
        self.assertEqual(refused.exception.reason, contain.UNSEEN)
        self.assertIn(f'lies in {folder}, which its sandbox hides; add {folder} to its sandbox, read-only',
                      refused.exception.sentence)
        self.assertIn('--chdir', self.made(None, [{'path': folder, 'write': False}], program=tool))
        # Where it leads counts too: a link in sight to a program in the hidden home folder.
        self.facts.links['/usr/local/bin/tool'] = tool
        with self.assertRaises(contain.Refused):
            self.made(None, program='/usr/local/bin/tool')
        for hidden in ('/tmp/tool', os.path.join(self.data, 'tool')):
            with self.subTest(program=hidden), self.assertRaises(contain.Refused):
                self.made(None, program=hidden)

    def test_what_is_suggested_for_a_command_and_nothing_bound_until_added(self):
        npm, versions = self.folder('home', '.npm'), self.folder('home', '.nvm', 'versions')
        uv = self.folder('home', '.cache', 'uv')
        system = Facts(dirs=(npm, versions, uv))
        self.assertEqual(contain.server_suggestions('npx', '/usr/bin:/bin', self.home, system=system),
                         [{'path': versions, 'write': False}, {'path': npm, 'write': True}])
        self.assertEqual(contain.server_suggestions('npx', '/usr/bin:/bin', self.home, [npm], system=system),
                         [{'path': versions, 'write': False}])
        self.assertEqual(contain.server_suggestions('uvx', '', self.home, system=system),
                         [{'path': uv, 'write': True}])
        tool = self.file('home', '.local', 'bin', 'tool')
        os.chmod(tool, 0o755)
        bin_folder = os.path.dirname(tool)
        system = Facts(dirs=(bin_folder,))
        self.assertEqual(contain.server_suggestions('tool', bin_folder, self.home, system=system),
                         [{'path': bin_folder, 'write': False}])
        self.assertEqual(contain.server_suggestions(tool, '', self.home, [bin_folder], system=system), [])
        self.assertEqual(contain.server_suggestions('python3', '/usr/bin', self.home, system=system), [])
        # A suggestion is not in the profile: only the folders given are bound.
        self.assertNotIn(npm, self.made(None))

    def test_no_folder_suggested_for_a_server_holds_credentials(self):
        refused = ('.ssh', '.gnupg', '.config', '.netrc', '.aws', '.docker', '.npmrc', '.pypirc', '.cargo',
                   '.local/share', '.local/share/keyrings', '.config/pip', '')
        for _commands, names, caches in contain.SERVER_BIND_BACKS:
            for under in caches:
                with self.subTest(folder=under):
                    self.assertNotIn(under, refused)
            self.assertTrue(set(names) <= {name for name, _markers, _under in contain.BIND_BACKS})

    def test_why_a_server_cannot_run_in_a_sandbox_here(self):
        self.assertIsNone(contain.server_sandbox_words(contain.Check(contain.CONTAINED)))
        self.assertIn('not known yet', contain.server_sandbox_words(None))
        self.assertIn('bubblewrap is not installed', contain.server_sandbox_words(
            contain.Check(contain.ASK_BY_RULE, contain.MISSING)))
        self.assertIn('the sandbox did not start', contain.server_sandbox_words(
            contain.Check(contain.ASK_BY_RULE, contain.APPARMOR)))


class ServerNeedsTests(Tree):
    """The folders a server's program needs shown (WP-460): one rule for what is suggested, for a refused start's words
    and for what a failed start lacked, over layouts made by hand of files and links."""
    PATH = '/usr/bin:/bin'

    def setUp(self):
        super().setUp()
        self.home = self.folder('home')
        self.own = (self.folder('data'),)

    def at(self, *parts):
        return os.path.join(self.home, *parts)

    def program(self, *parts, text='#!/bin/sh\n'):
        path = self.file('home', *parts, text=text)
        os.chmod(path, 0o755)
        return path

    def link(self, target, *parts):
        path = self.at(*parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(target, path)
        return path

    def interpreter(self, *top):
        """An installation of Python in the home folder, its libraries beside its `bin`; its program."""
        self.folder('home', *top, 'lib', 'python3.12')
        return self.program(*top, 'bin', 'python3.12')

    def environment(self, *top, python='/usr/bin/python3', config='', name='server'):
        """A virtual environment in the home folder, `python` a link; its program, a script."""
        self.file('home', *top, 'pyvenv.cfg', text=config)
        if python is not None:
            self.link(python, *top, 'bin', 'python')
        return self.program(*top, 'bin', name, text=f"#!{self.at(*top, 'bin', 'python')}\nimport server\n")

    def suggested(self, command, shown=(), search=PATH, own=None):
        found = contain.server_suggestions(command, search, self.home, shown, own=self.own if own is None else own)
        self.assertTrue(all(not item['write'] for item in found), found)
        self.assertEqual(found, contain.server_missing(command, search, self.home, self.own if own is None else own, shown))
        return [os.path.relpath(item['path'], self.home) for item in found]

    def refused(self, program, folders=(), own=None):
        with self.assertRaises(contain.Refused) as raised:
            contain.server_arguments(None, [{'path': path, 'write': False} for path in folders], self.home,
                                     self.own if own is None else own, program, search=self.PATH)
        self.assertEqual(raised.exception.reason, contain.UNSEEN)
        return raised.exception

    def test_a_program_of_a_virtual_environment_needs_the_environment_and_not_its_bin(self):
        program = self.environment('proj', '.venv')
        self.assertEqual(self.suggested(program), ['proj/.venv'])
        folder = self.at('proj', '.venv')
        refused = self.refused(program)
        self.assertIn(f'command {program} lies in {folder}, which its sandbox hides; add {folder} to its sandbox',
                      refused.sentence)
        self.assertEqual(refused.folders, [{'path': folder, 'write': False}])
        contain.server_arguments(None, refused.folders, self.home, self.own, program)
        self.assertEqual(self.suggested(program, [folder]), [])
        # With its `bin` alone the program is seen and is started; what it lacks is still known.
        contain.server_arguments(None, [{'path': os.path.join(folder, 'bin'), 'write': False}], self.home, self.own, program)
        self.assertEqual(self.suggested(program, [os.path.join(folder, 'bin')]), ['proj/.venv'])

    def test_a_bin_with_no_environment_above_it_is_suggested_as_it_was(self):
        self.assertEqual(self.suggested(self.program('proj', 'bin', 'server')), ['proj/bin'])

    def test_an_interpreter_in_a_hidden_folder_is_suggested_beside_the_environment(self):
        python = self.interpreter('.pyenv', 'versions', '3.12.4')
        program = self.environment('a', python=python)
        self.assertEqual(self.suggested(program), ['a', '.pyenv/versions/3.12.4'])
        refused = self.refused(program)
        self.assertIn(f"add {self.at('a')}, {self.at('.pyenv/versions/3.12.4')} to its sandbox", refused.sentence)
        self.assertEqual(len(refused.folders), 2)
        # One version of uv's, of several, and not all that uv keeps.
        self.interpreter('.local', 'share', 'uv', 'python', 'cpython-3.11.9')
        program = self.environment('b', python=self.interpreter('.local', 'share', 'uv', 'python', 'cpython-3.12.1'))
        self.assertEqual(self.suggested(program), ['b', '.local/share/uv/python/cpython-3.12.1'])
        # By a link of the minor version's name, beside it: the folder that holds both, since no link can be bound.
        self.link('cpython-3.12.1', '.local', 'share', 'uv', 'python', 'cpython-3.12')
        program = self.environment('c', python=self.at('.local/share/uv/python/cpython-3.12/bin/python3.12'))
        self.assertEqual(self.suggested(program), ['c', '.local/share/uv/python'])

    def test_an_interpreter_that_cannot_be_followed_is_found_by_the_environment_s_home_line(self):
        python = self.interpreter('pythons', 'one')
        config = f'include-system-site-packages = false\nhome = {os.path.dirname(python)}\n'
        self.assertEqual(self.suggested(self.environment('gone', python='/nonexistent/python', config=config)),
                         ['gone', 'pythons/one'])
        copied = self.environment('copied', python=None, config=config)
        self.program('copied', 'bin', 'python')
        self.assertEqual(self.suggested(copied), ['copied', 'pythons/one'])

    def test_an_environment_reached_by_a_link_needs_the_link_s_place_too(self):
        self.environment('proj', 'env')
        self.link(self.at('proj', 'env'), 'links', 'current')
        self.assertEqual(self.suggested(self.at('links', 'current', 'bin', 'server')), ['links', 'proj/env'])
        self.link('../proj/env/bin/server', 'bin', 'server')
        self.assertEqual(self.suggested(self.at('bin', 'server')), ['bin', 'proj/env'])

    def test_a_program_no_folder_may_show_is_said_to_need_a_folder_of_its_own(self):
        """Never the home folder, `~/.local` or `~/.local/share`, wherever Tureen's own data is."""
        config = self.environment()  # an environment that is the home folder itself
        cases = [(config, self.home), (self.program('server'), self.home),
                 (self.program('.local', 'server'), self.at('.local')),
                 (self.program('.local', 'share', 'server'), self.at('.local', 'share'))]
        self.environment('.local')
        cases.append((self.at('.local', 'bin', 'server'), self.at('.local')))
        for program, folder in cases:
            with self.subTest(program=program):
                self.assertEqual(self.suggested(program, own=()), [])
                refused = self.refused(program, own=())
                self.assertIn(f'command {program} lies in {folder}, which its sandbox hides and which cannot be added to it',
                              refused.sentence)
                self.assertIn('must lie in a folder of its own', refused.sentence)
                self.assertEqual(refused.folders, [])
        kept = self.file('data', 'tool')
        self.assertEqual(self.suggested(kept), [])
        self.assertEqual(self.refused(kept).folders, [])
        self.assertEqual(self.refused(self.at('no', 'tool')).sentence, f"There is no folder at {self.at('no')}.")

    def test_a_script_s_first_line_names_what_runs_it(self):
        python = self.interpreter('pythons', 'one')
        cases = [(f'#!{python} -s\n', ['tools', 'pythons/one']),
                 ('#!/usr/bin/env python3.12\n', ['tools', 'pythons/one']),
                 ('#!/usr/bin/env -S A=b python3.12 -u\n', ['tools', 'pythons/one']),
                 (f'#!{python}', ['tools', 'pythons/one']),  # no line's end, and no more of it
                 ('#!/usr/bin/env nothing-of-this-name\n', ['tools']), ('#!\n', ['tools']), ('', ['tools']),
                 ('#!python3.12\n', ['tools']),
                 (f"#!{python} {'x' * contain.FIRST_LINE}\n", ['tools'])]  # longer than the bound
        for text, folders in cases:
            with self.subTest(text=text[:60]):
                program = self.program('tools', 'server', text=text)
                self.assertEqual(self.suggested(program, search=os.path.dirname(python)), folders)
        for data in (b'#!' + os.fsencode(python) + b'\xff\n', b'#!' + os.fsencode(python) + b'\0x\n', bytes(300)):
            Path(program).write_bytes(data)
            self.assertEqual(self.suggested(program), ['tools'])
        os.unlink(program)
        os.mkfifo(program)  # never waited on: only a regular file is read
        self.assertEqual(self.suggested(program), ['tools'])

    def test_what_pipx_uv_tool_and_npm_with_a_prefix_lay_out(self):
        uv = self.interpreter('.local', 'share', 'uv', 'python', 'cpython-3.12.1')
        for tool, python in ((('.local', 'share', 'pipx', 'venvs', 'one'), '/usr/bin/python3'),
                             (('.local', 'share', 'uv', 'tools', 'two'), uv)):
            self.link(self.environment(*tool, python=python, name=tool[-1]), '.local', 'bin', tool[-1])
        self.assertEqual(self.suggested(self.at('.local/bin/one')), ['.local/bin', '.local/share/pipx/venvs/one'])
        self.assertEqual(self.suggested(self.at('.local/bin/two')),
                         ['.local/bin', '.local/share/uv/python/cpython-3.12.1', '.local/share/uv/tools/two'])
        for package in ('three', '@scope/four'):
            self.program('npm', 'lib', 'node_modules', package, 'dist', 'index.js', text='#!/usr/bin/env node\n')
            name = os.path.basename(package)
            self.link(f'../lib/node_modules/{package}/dist/index.js', 'npm', 'bin', name)
            self.assertEqual(self.suggested(self.at('npm', 'bin', name)), ['npm/bin', f'npm/lib/node_modules/{package}'])

    def test_a_toolchain_s_program_needs_the_toolchain_s_folder_as_before(self):
        self.folder('home', '.nvm', 'versions', 'node', 'v22', 'lib', 'node_modules')
        node = self.program('.nvm', 'versions', 'node', 'v22', 'bin', 'node')
        self.assertEqual(self.suggested(node), ['.nvm/versions'])
        self.assertEqual(self.suggested(self.program('.nvm', 'versions', 'node', 'v22', 'bin', 'server',
                                                     text='#!/usr/bin/env node\n'), search=os.path.dirname(node)),
                         ['.nvm/versions'])
        self.assertEqual(self.suggested(self.program('.pyenv', 'shims', 'python3')), ['.pyenv'])
        # Another place's script it runs needs the one version.
        self.assertEqual(self.suggested(self.program('js', 'server', text='#!/usr/bin/env node\n'),
                                        search=os.path.dirname(node)), ['js', '.nvm/versions/node/v22'])


class LandlockTests(unittest.TestCase):
    """The Landlock rules under bubblewrap with the network on (WP-192), as data: the launcher in the arguments by
    ABI, the spec, the interpreter chosen or refused, the record and the words in each case."""
    PYTHON = '/usr/bin/python3.12'
    PORTS = [22, 53, 80, 443]

    def rules(self, abi, ports=None, avoid=(WORK, HOME), **facts):
        return contain.network_rules(abi, ports, avoid, Facts(**facts))

    def launched(self, rules, network=True):
        found = contain.arguments(call(network=network, rules=rules), system=Facts(snap=False))
        tail = found[found.index('--') + 1:]
        return found[:found.index('--') + 1], tail

    def test_the_words_say_local_services_are_reachable(self):
        self.assertIn('services on this computer and on the local network', contain.local_services())
        self.assertIn('model', contain.local_services())

    def test_the_abi_is_a_whole_number_and_0_where_the_call_fails(self):
        self.assertGreaterEqual(contain.System().landlock_abi(), 0)
        with mock.patch.object(contain.ctypes, 'CDLL', side_effect=OSError('none')):
            self.assertEqual(contain.System().landlock_abi(), 0)

    def test_the_launcher_follows_bubblewrap_s_dashes_by_abi(self):
        base = contain.arguments(call(network=True), system=Facts(snap=False))
        for abi, spec in ((8, '3:22,53,80,443'), (6, '3:22,53,80,443'), (5, '0:22,53,80,443'), (4, '0:22,53,80,443')):
            with self.subTest(abi=abi):
                rules = self.rules(abi)
                front, tail = self.launched(rules)
                self.assertEqual(front, base)
                self.assertEqual(tail, [self.PYTHON, '-I', '-S', '-c', contain.LAUNCHER, spec, '--'])
                self.assertEqual(rules.spec(), spec)
        for abi in (3, 0):
            with self.subTest(abi=abi):
                self.assertEqual(self.launched(self.rules(abi)), (base, []))

    def test_the_argument_list_at_abi_8_printed(self):
        found = contain.arguments(call(network=True, rules=self.rules(8)), system=Facts(snap=False))
        shown = [('<LAUNCHER>' if word == contain.LAUNCHER else word) for word in found] + ['/bin/sh', '-c',
                                                                                             '<command>']
        print('\nWP-192 argument list at ABI 8:', shown)
        self.assertIn('<LAUNCHER>', shown)

    def test_with_the_network_off_nothing_is_added(self):
        for abi in (8, 6, 5, 4, 3, 0):
            with self.subTest(abi=abi):
                front, tail = self.launched(self.rules(abi), network=False)
                self.assertEqual(tail, [])
                self.assertIn('--unshare-net', front)

    def test_the_spec_is_made_from_the_setting_and_an_empty_list_has_no_port_rule(self):
        self.assertEqual(self.rules(8, [443, 8080]).spec(), '3:443,8080')
        self.assertEqual(self.rules(8, [8080, 443]).ports, (443, 8080))
        empty = self.rules(8, [])
        self.assertEqual((empty.scoped, empty.ports, empty.active, empty.spec()), (True, None, True, '3:'))
        self.assertEqual(self.launched(empty)[1][-2:], ['3:', '--'])
        # At ABI 4 or 5 an empty list leaves nothing to put on: no launcher, and the words say why.
        for abi in (4, 5):
            with self.subTest(abi=abi):
                rules = self.rules(abi, [])
                self.assertFalse(rules.active)
                self.assertEqual(self.launched(rules)[1], [])
                self.assertIn('The list of ports is empty', contain.local_services(rules))

    def test_a_value_the_setting_does_not_take_gives_the_default_never_fewer_rules(self):
        for value in ('443', [0], [70000], ['443'], [True], [443, 443], list(range(1, 101)), {'a': 1}, None):
            with self.subTest(value=value):
                self.assertEqual(contain.allowed_ports(value), tuple(self.PORTS))
        self.assertEqual(contain.allowed_ports([]), ())

    def test_the_setting_s_descriptor_refuses_a_hostile_value(self):
        descriptor = default_registry().get(NETWORK_PORTS)
        self.assertEqual(descriptor.default, self.PORTS)
        for value in ([], [1], [65535], self.PORTS, list(range(1, 65))):
            with self.subTest(value=value):
                self.assertEqual(validate(descriptor, value), value)
        for value in (['22'], [0], [70000], [-1], [22, 22], list(range(1, 101)), [1.5], [True], '22', (22,)):
            with self.subTest(value=value):
                with self.assertRaises(InvalidValue) as raised:
                    validate(descriptor, value)
                self.assertIn('at most 64 whole numbers from 1 to 65535', str(raised.exception))
        with self.assertRaises(InvalidValue):
            validate(descriptor, None)

    def test_the_interpreter_is_the_daemon_s_own_resolved_else_the_system_s(self):
        self.assertEqual(contain.interpreter((WORK, HOME), Facts()), self.PYTHON)
        found = contain.interpreter((WORK,), Facts(python='/usr/bin/python3', links={'/usr/bin/python3':
                                                                                    '/usr/bin/python3.12'}))
        self.assertEqual(found, '/usr/bin/python3.12')
        # In a folder of the run, in the home folder, in Tureen's own, hidden by the sandbox, or not to be run: the
        # system's, resolved.
        system = {contain.PYTHON: '/usr/bin/python3.11'}
        for given, avoid in ((WORK + '/venv/bin/python', (WORK,)), (HOME + '/.local/bin/python3', (HOME,)),
                             ('/var/data/tureen/python', ('/var/data/tureen',)), ('/tmp/python3', ()),
                             ('/opt/python-gone', ())):
            with self.subTest(given=given):
                runnable = {'/usr/bin/python3.11', given} - {'/opt/python-gone'}
                self.assertEqual(contain.interpreter(avoid, Facts(python=given, links=system, runnable=runnable)),
                                 '/usr/bin/python3.11')
        # Neither: no interpreter, no launcher, and the words say why.
        rules = self.rules(8, python=WORK + '/python', runnable=())
        self.assertEqual((rules.python, rules.active), (None, False))
        self.assertEqual(self.launched(rules)[1], [])
        self.assertIn('No Python of the system was found', rules.why)
        self.assertTrue(contain.local_services(rules).endswith(rules.why))
        self.assertEqual(contain.network_where(rules), contain.NETWORK)

    def test_the_record_by_abi(self):
        cases = {8: (True, self.PORTS, None), 6: (True, self.PORTS, None), 5: (False, self.PORTS, 'Landlock ABI 6'),
                 4: (False, self.PORTS, 'Landlock ABI 6'), 3: (False, None, 'Landlock ABI 4'),
                 0: (False, None, 'Landlock ABI 4')}
        for abi, (scoped, ports, why) in cases.items():
            with self.subTest(abi=abi):
                record = self.rules(abi).record()
                self.assertEqual((record['scoped'], record['ports']), (scoped, ports))
                if why is None:
                    self.assertIsNone(record['why'])
                else:
                    self.assertIn(why, record['why'])
        self.assertEqual(self.rules(8, []).record(), {'scoped': True, 'ports': None, 'why': None})

    def test_each_sentence(self):
        today = contain.local_services()
        both = contain.local_services(self.rules(8))
        self.assertEqual(both, 'With the network on, a command in this folder can connect to any computer, this one '
                               'included, on TCP ports 22, 53, 80, 443 only, and cannot reach this computer’s abstract '
                               'sockets; a local service on one of those ports is reachable, and so is anything over '
                               'UDP.')
        self.assertEqual(contain.local_services(self.rules(6, [443])),
                         'With the network on, a command in this folder can connect to any computer, this one '
                         'included, on TCP port 443 only, and cannot reach this computer’s abstract sockets; a local '
                         'service on that port is reachable, and so is anything over UDP.')
        self.assertEqual(contain.local_services(self.rules(8, [])),
                         'With the network on, commands in this folder can also reach services on this computer and '
                         'on the local network, a model server among them, but not this computer’s abstract sockets.')
        self.assertEqual(contain.local_services(self.rules(5)),
                         'With the network on, a command in this folder can connect to any computer, this one '
                         'included, on TCP ports 22, 53, 80, 443 only; a local service on one of those ports is '
                         'reachable, and so are this computer’s abstract sockets and anything over UDP.')
        for abi in (3, 0):
            with self.subTest(abi=abi):
                self.assertEqual(contain.local_services(self.rules(abi)), today)

    def test_the_model_is_told_once_which_ports_it_may_connect_to(self):
        where = contain.network_where(self.rules(8))
        self.assertTrue(where.startswith('in a sandbox with the network on, where a TCP connection may go only to '
                                         'ports 22, 53, 80, 443, on any computer (to any other it fails with '
                                         '"Permission denied")'))
        self.assertIn('abstract Unix sockets cannot be reached', where)
        self.assertIn('anything over UDP', where)
        self.assertEqual(where.count('22, 53, 80, 443'), 1)
        self.assertIn("this computer's abstract Unix sockets and anything over UDP can still be reached",
                      contain.network_where(self.rules(4)))
        self.assertEqual(contain.network_where(self.rules(8, [])),
                         contain.NETWORK + ", but not this computer's abstract Unix sockets")
        self.assertEqual(contain.network_where(self.rules(3)), contain.NETWORK)

    def test_the_form_says_where_with_the_rules_and_ends_in_the_launcher_then_sh(self):
        with tempfile.TemporaryDirectory(prefix='tureen-contain-') as temp:
            work = os.path.join(temp, 'work')
            os.mkdir(work)
            rules = self.rules(8, avoid=(work,))
            made = contain.form(contain.Call(Folders(work, (Grant(work, 'trusted'),)), os.path.join(temp, 'home'),
                                             network=True, rules=rules), Facts(snap=False))
            self.assertEqual(made.front[-10:], ('--', self.PYTHON, '-I', '-S', '-c', contain.LAUNCHER,
                                                '3:22,53,80,443', '--', '/bin/sh', '-c'))
            self.assertEqual(made.where, contain.network_where(rules))
            off = contain.form(contain.Call(Folders(work, (Grant(work, 'trusted'),)), os.path.join(temp, 'home'),
                                            rules=rules), Facts(snap=False))
            self.assertEqual(off.where, contain.NO_NETWORK)
            self.assertNotIn(contain.LAUNCHER, off.front)

    def test_the_launcher_is_plain_and_imports_four_modules(self):
        compile(contain.LAUNCHER, '<launcher>', 'exec')
        imported = [line for line in contain.LAUNCHER.splitlines() if 'import' in line]
        self.assertEqual(imported, ['import ctypes, os, struct, sys'])
        self.assertIn(contain.LAUNCHER_MARK, contain.LAUNCHER)
        self.assertIn('os._exit(125)', contain.LAUNCHER)
        self.assertEqual(contain.LAUNCHER_FAILED, 125)
        self.assertTrue(contain.failed_closed(125, contain.LAUNCHER_MARK + ', so the command was not run: x\n'))
        self.assertFalse(contain.failed_closed(125, 'something else\n'))
        self.assertFalse(contain.failed_closed(1, contain.LAUNCHER_MARK))


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tureen-contain-')
        self.addCleanup(self.temp.cleanup)
        self.folder = os.path.join(self.temp.name, 'work')
        os.mkdir(self.folder)
        self.home = os.path.join(self.temp.name, 'home')

    def check(self, facts, **options):
        return contain.check(self.folder, self.home, facts, **options)

    def profile(self, own=()):
        return contain.arguments(contain.Call(Folders(self.folder, (Grant(self.folder, 'trusted'),), own), self.home),
                                 system=Facts(snap=False))

    def test_it_runs_the_profile_with_true_and_answers_contained(self):
        facts = Facts(snap=False)
        self.assertEqual(self.check(facts), contain.Check(contain.CONTAINED))
        self.assertEqual(facts.started, [self.profile() + ['true']])
        own = os.path.join(self.folder, 'tureen')
        facts = Facts(snap=False, dirs=(own,))
        contain.check(self.folder, self.home, facts, own=(own,))
        self.assertEqual(facts.started, [self.profile((own,))[:-len(END)] + ['--tmpfs', own] + self.profile()[
            -len(END):] + ['true']])

    def test_in_the_flatpak_there_is_no_shell_and_nothing_is_started(self):
        facts = Facts(flatpak=True)
        found = self.check(facts)
        self.assertEqual((found.mode, found.cause), (contain.NO_SHELL, contain.FLATPAK))
        self.assertIn('no shell tool', found.sentence)
        self.assertNotIn('asks before it runs', found.sentence)
        self.assertEqual(facts.started, [])

    def test_bubblewrap_not_installed_at_its_one_path(self):
        facts = Facts(bwrap=False)
        found = self.check(facts)
        self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.MISSING))
        self.assertIn('bubblewrap is not installed at /usr/bin/bwrap', found.sentence)
        self.assertTrue(found.sentence.endswith('Until then, each command asks before it runs, by your rules. '
                                                + contain.readable()))
        self.assertEqual(facts.started, [])

    def test_user_namespaces_turned_off_by_either_sysctl(self):
        for name in ('user.max_user_namespaces', 'kernel.unprivileged_userns_clone'):
            with self.subTest(sysctl=name):
                found = self.check(Facts(sysctls={name: '0'}, code=1, said=REFUSED))
                self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.USERNS_OFF))
                self.assertIn('user namespaces turned off', found.sentence)
                self.assertEqual(found.detail, 'bubblewrap exited with 1: bwrap: setting up uid map: Permission denied')

    def test_apparmor_refusing_the_path_when_it_restricts_and_no_profile_attaches(self):
        found = self.check(Facts(attaches=False, code=1, said=REFUSED))
        self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.APPARMOR))
        self.assertIn('AppArmor does not allow /usr/bin/bwrap to create user namespaces', found.sentence)
        self.assertIn('Permission denied', found.detail)

    def test_anything_else_keeps_bubblewraps_last_line_for_the_log_only(self):
        for facts in (Facts(attaches=True, code=1, said='bwrap: first\nbwrap: Can\'t mount proc: Bad thing\n'),
                      Facts(sysctls={'kernel.apparmor_restrict_unprivileged_userns': '0'}, attaches=False, code=1,
                            said='bwrap: first\nbwrap: Can\'t mount proc: Bad thing\n')):
            found = self.check(facts)
            self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.OTHER))
            self.assertEqual(found.detail, "bubblewrap exited with 1: bwrap: Can't mount proc: Bad thing")
            self.assertNotIn('mount proc', found.sentence)
            self.assertIn('the sandbox did not start', found.sentence)

    def test_the_cause_comes_from_the_system_not_from_bubblewraps_message(self):
        said = 'bwrap: No permissions to create a new namespace, likely because the kernel does not allow ' \
               'non-privileged user namespaces.\n'
        causes = [self.check(Facts(code=1, said=said, **facts)).cause for facts in (
            {'sysctls': {'user.max_user_namespaces': '0'}}, {'attaches': False}, {'attaches': True})]
        self.assertEqual(causes, [contain.USERNS_OFF, contain.APPARMOR, contain.OTHER])

    def test_a_check_that_outlasts_its_time_is_ended_by_the_reaper_its_one_pid(self):
        script = Path(self.temp.name, 'slow.sh')
        script.write_text('#!/bin/sh\nexec sleep 3\n')
        script.chmod(0o755)
        facts = Facts(program=[str(script)])
        with mock.patch.object(contain.reaper, 'end', wraps=reaper.end) as end:
            found = self.check(facts, seconds=0.3)
        child, = facts.children
        end.assert_called_once_with(child, contain.ENDING_SECONDS, contain.KILL_SECONDS)
        self.assertIsNotNone(child.returncode)
        self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.OTHER))
        self.assertEqual(found.detail, 'bubblewrap did not end within 0.3 seconds')

    def test_a_sandbox_that_cannot_be_started_is_anything_else(self):
        found = self.check(Facts(program=[os.path.join(self.temp.name, 'missing')]))
        self.assertEqual((found.mode, found.cause), (contain.ASK_BY_RULE, contain.OTHER))
        self.assertIn('could not be started', found.detail)

    def test_a_folder_it_makes_is_removed_and_one_given_is_kept(self):
        facts = Facts()
        contain.check(None, self.home, facts)
        made = facts.started[0][facts.started[0].index('--chdir') + 1]
        self.assertNotEqual(made, self.folder)
        self.assertFalse(os.path.exists(made))
        self.check(facts)
        self.assertTrue(os.path.isdir(self.folder))


class DecideTests(CheckTests):
    """The daemon's decision as it starts: the check for each of its answers, with the Landlock ABI; the setting
    off."""

    def check(self, facts, **options):
        return contain.decide(True, self.folder, self.home, (), facts, **options)._replace(landlock=0)

    def test_the_landlock_abi_is_kept_with_every_answer(self):
        for facts in (Facts(landlock=8), Facts(landlock=9, flatpak=True), Facts(landlock=0, bwrap=False)):
            with self.subTest(landlock=facts.landlock):
                self.assertEqual(contain.decide(True, self.folder, self.home, (), facts).landlock, facts.landlock)

    def test_the_setting_off_chooses_ask_by_rule_and_says_so_without_starting_anything(self):
        facts = Facts()
        found = contain.decide(False, self.folder, self.home, (), facts)
        self.assertEqual((found.mode, found.cause, found.landlock), (contain.ASK_BY_RULE, contain.SWITCHED_OFF, 8))
        self.assertIn('containing them is switched off', found.sentence)
        self.assertIn('asks before it runs', found.sentence)
        self.assertTrue(found.sentence.endswith(contain.readable()))
        self.assertEqual(facts.started, [])

    def test_in_the_flatpak_the_setting_off_is_still_no_shell(self):
        facts = Facts(flatpak=True)
        found = contain.decide(False, self.folder, self.home, (), facts)
        self.assertEqual((found.mode, found.cause), (contain.NO_SHELL, contain.FLATPAK))
        self.assertEqual(facts.started, [])


class RealStartTests(unittest.TestCase):
    """The real profile, once, in a folder the test made, with a home-like folder of its own hidden."""

    def test_where_bubblewrap_starts_the_check_answers_contained(self):
        # The file itself, not `flatpak.in_flatpak`: the suite's runner points that at a file of its own.
        if os.path.exists('/.flatpak-info'):
            self.skipTest('Inside a Flatpak (as under flatpak build) bubblewrap cannot start (D2)')
        if not os.path.exists(contain.BWRAP):
            self.skipTest(f'{contain.BWRAP} is not installed')
        with tempfile.TemporaryDirectory(prefix='tureen-contain-real-') as temp:
            folder, home = os.path.join(temp, 'work'), os.path.join(temp, 'home')
            os.mkdir(folder)
            os.mkdir(home)
            found = contain.check(folder, home)
            if found.mode != contain.CONTAINED:
                self.skipTest(f'bubblewrap cannot start here ({found.cause}): {found.detail}')
            self.assertEqual(found, contain.Check(contain.CONTAINED))
            self.assertEqual(os.listdir(folder), [])


if __name__ == '__main__':
    unittest.main()
