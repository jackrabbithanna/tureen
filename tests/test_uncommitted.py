"""The warning of uncommitted changes as a New Agent run starts (C10, step 7, WP-182): `Git.uncommitted` looks with
the git tool's own hardened, pinned start, bounded, and says nothing where the tool would refuse, there is no
repository or no git; `AgentKind` says it once, as a `CUSTOM` event `events.UNCOMMITTED` that never goes to the model,
for a run whose working folder's repository has uncommitted changes, and not for a clean one, none, or a Conductor run.

Every repository is one the test made under a temporary folder, pinned as `test_os_git` pins it (`GIT_DIR`,
`GIT_WORK_TREE`, the ceiling above the test's folder, no global or system configuration, no hooks, no fsmonitor); the
project's own repository is never a subject. The model is the chat's scripted host; no network."""
import os
import subprocess
import time
import unittest
from unittest.mock import patch

from src.agent import presets
from src.agent.loop import uncommitted_words
from src.engine import events as ev
from src.engine import records as rec
from src.tools import git as git_tool
from src.tools import paths
from src.tools.types import ToolError
from test_chat_run import call, done, piece
from test_new_agent import NewAgentCase
from test_os_git import GIT, NO_GIT, PROJECT

SETUP_SECONDS = 20


@unittest.skipIf(GIT is None, NO_GIT)
class UncommittedCase(NewAgentCase):
    """A New Agent's working folder the test made, granted, with a repository at its top the test made (one commit
    of `notes.txt`) and recorded by the window's call."""

    def setUp(self):
        super().setUp()
        self.assertFalse(paths.within(self.root, PROJECT) or paths.within(PROJECT, self.root), self.root)
        environ = patch.dict(os.environ, {'HOME': self.home, 'XDG_CONFIG_HOME': os.path.join(self.home, '.config')})
        environ.start()
        self.addCleanup(environ.stop)
        self.folder_id = self.db.folders.folders()[0]['id']
        self.db.folders.update(self.folder_id, {'environment': {
            'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null',
            'GIT_CONFIG_NOSYSTEM': '1'}})

    def git(self, *args):
        """The test's own git, pinned to the repository at the top of the working folder."""
        assert paths.within(self.work, self.root)
        variables = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': self.home, 'LANG': 'C',
                     'GIT_DIR': os.path.join(self.work, '.git'), 'GIT_WORK_TREE': self.work,
                     'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null',
                     'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0', 'GIT_PAGER': 'cat',
                     'GIT_EDITOR': 'true'}
        subprocess.run([GIT, '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', *args], cwd=self.work,
                       env=variables, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=SETUP_SECONDS, check=True)

    def repository(self):
        self.git('init', '-q')
        self.git('symbolic-ref', 'HEAD', 'refs/heads/main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('add', 'notes.txt')
        self.git('commit', '-q', '-m', 'first')
        self.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})

    def folders(self):
        store = self.db.folders
        return paths.run_folders(self.work, (), store.grants(), store.own())

    def tool(self):
        found = self.runtime.context.tools.get('git')
        self.assertIsInstance(found, git_tool.Git)
        return found

    def warnings(self, task_id):
        return [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.UNCOMMITTED]

    def run_once(self, **fields):
        task = self.new_agent([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Done.'), done()],
                              **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task


class LookTests(UncommittedCase):
    def test_a_clean_repository_has_none_and_a_changed_or_new_file_makes_it_dirty(self):
        self.repository()
        self.assertIs(self.tool().uncommitted(self.folders()), False)
        self.write('notes.txt', 'changed\n')
        self.assertIs(self.tool().uncommitted(self.folders()), True)
        self.git('checkout', '--', 'notes.txt')
        self.write('new.txt', 'new\n')
        self.assertIs(self.tool().uncommitted(self.folders()), True)

    def test_no_repository_no_git_and_a_repository_not_recorded_say_nothing(self):
        self.assertIsNone(self.tool().uncommitted(self.folders()))
        self.git('init', '-q')  # not yet in the folder's record: the tool would refuse
        self.write('new.txt', 'new\n')
        self.assertIsNone(self.tool().uncommitted(self.folders()))
        self.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})
        self.assertIs(self.tool().uncommitted(self.folders()), True)
        with patch.object(git_tool, 'program', side_effect=ToolError('There is no git.')):
            self.assertIsNone(self.tool().uncommitted(self.folders()))

    def test_a_look_that_takes_too_long_says_nothing_within_its_bound(self):
        self.repository()
        self.write('new.txt', 'new\n')
        stopped = []

        def slow(tool, folders, seconds, cancel):
            deadline = time.monotonic() + 5
            while not cancel.is_cancelled() and time.monotonic() < deadline:
                time.sleep(0.01)
            stopped.append(cancel.is_cancelled())
            return True
        with patch.object(git_tool.Git, '_uncommitted', side_effect=slow, autospec=True):
            began = time.monotonic()
            self.assertIsNone(self.tool().uncommitted(self.folders(), seconds=0.2))
            self.assertLess(time.monotonic() - began, 2)
        deadline = time.monotonic() + 5
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(stopped, [True])


class RunTests(UncommittedCase):
    def test_a_run_in_a_dirty_repository_is_warned_once_and_the_model_never_reads_it(self):
        self.repository()
        self.write('new.txt', 'new\n')
        task = self.run_once()
        self.assertEqual(self.warnings(task['id']), [{'folder': self.work, 'text': uncommitted_words(self.work)}])
        for index in range(len(self.calls)):
            self.assertNotIn('uncommitted', str(self.given(index)))
        # The warning comes before the first turn.
        kinds = [(event['type'], event.get('name') or event.get('stepName')) for _sequence, event in self.stored(task['id'])]
        self.assertLess(kinds.index((ev.CUSTOM, ev.UNCOMMITTED)), kinds.index((ev.STEP_STARTED, 'turn 1')))

    def test_a_run_whose_edit_is_asked_about_is_still_warned_once(self):
        self.repository()
        self.write('new.txt', 'new\n')
        self.db.folders.update(self.folder_id, {'trust': 'ask'})
        task = self.new_agent([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]),
                               done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.warnings(task['id'])), 1)

    def test_a_clean_repository_no_repository_and_no_git_are_not_warned(self):
        task = self.run_once()
        self.assertEqual(self.warnings(task['id']), [])
        self.repository()
        self.assertEqual(self.warnings(self.run_once()['id']), [])
        self.write('new.txt', 'new\n')
        with patch.object(git_tool, 'program', side_effect=ToolError('There is no git.')):
            self.assertEqual(self.warnings(self.run_once()['id']), [])

    def test_a_conductor_run_does_not_look(self):
        self.repository()
        self.write('new.txt', 'new\n')
        with patch.object(git_tool.Git, 'uncommitted') as looked:
            task = self.run_agent([piece('Done.'), done()], preset=presets.CONDUCTOR, folder=self.work)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        looked.assert_not_called()
        self.assertEqual(self.warnings(task['id']), [])

    def test_a_look_that_fails_does_not_fail_the_run(self):
        self.repository()
        with patch.object(git_tool.Git, 'uncommitted', side_effect=RuntimeError('broken')):
            task = self.run_once()
        self.assertEqual(self.warnings(task['id']), [])


if __name__ == '__main__':
    unittest.main()
