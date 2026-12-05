"""Containing commands (step 7, WP-170): the bubblewrap profile as data, and the start-up check: each cause of a
failure told apart by faked facts, with its mode and words; a check that outlasts its time ended through the reaper,
its one PID; and, where `/usr/bin/bwrap` starts (not inside `flatpak build`), the real profile run once.

The stand-ins for bubblewrap are Python or a script the test wrote, each ending by itself within seconds.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.engine import reaper
from src.tools import contain


class Facts(contain.System):
    """The system as a test says it is. The sandbox is a stand-in that writes `said` on standard error and exits with
    `code`, or the `program` given."""

    def __init__(self, flatpak=False, bwrap=True, sysctls=None, attaches=True, code=0, said='', program=None):
        self.flatpak, self.bwrap, self.attaches = flatpak, bwrap, attaches
        self.sysctls = {'user.max_user_namespaces': '63735', 'kernel.unprivileged_userns_clone': '1',
                        'kernel.apparmor_restrict_unprivileged_userns': '1', **(sysctls or {})}
        self.program = program or [sys.executable, '-c', f'import sys; sys.stderr.write({said!r}); sys.exit({code})']
        self.started: list = []
        self.children: list = []

    def in_flatpak(self):
        return self.flatpak

    def exists(self, path):
        return self.bwrap and path == contain.BWRAP

    def sysctl(self, name):
        return self.sysctls.get(name)

    def apparmor_attaches(self, path):
        return self.attaches

    def real_path(self, path):
        return path

    def spawn(self, args, **options):
        self.started.append(args)
        self.children.append(reaper.spawn(self.program, **options))
        return self.children[-1]


REFUSED = 'bwrap: setting up uid map: Permission denied\n'


class ProfileTests(unittest.TestCase):
    def test_the_profile_is_a_list_of_arguments_in_d2s_order(self):
        self.assertEqual(contain.profile('/work/project', '/home/someone'), [
            '/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
            '--tmpfs', '/run', '--tmpfs', '/home/someone', '--bind', '/work/project', '/work/project',
            '--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--new-session', '--die-with-parent',
            '--cap-drop', 'ALL', '--chdir', '/work/project', '--'])


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tureen-contain-')
        self.addCleanup(self.temp.cleanup)
        self.folder = os.path.join(self.temp.name, 'work')
        os.mkdir(self.folder)

    def check(self, facts, **options):
        return contain.check(self.folder, os.path.join(self.temp.name, 'home'), facts, **options)

    def test_it_runs_the_profile_with_true_and_answers_contained(self):
        facts = Facts()
        self.assertEqual(self.check(facts), contain.Check(contain.CONTAINED))
        self.assertEqual(facts.started, [contain.profile(self.folder, os.path.join(self.temp.name, 'home')) + ['true']])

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
        self.assertTrue(found.sentence.endswith('Until then, each command asks before it runs, by your rules.'))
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
        contain.check(None, os.path.join(self.temp.name, 'home'), facts)
        made = facts.started[0][facts.started[0].index('--chdir') + 1]
        self.assertNotEqual(made, self.folder)
        self.assertFalse(os.path.exists(made))
        self.check(facts)
        self.assertTrue(os.path.isdir(self.folder))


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
