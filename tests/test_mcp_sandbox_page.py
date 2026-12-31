"""A stdio server's sandbox tried as it is changed (step 24, WP-460; `widgets.mcp_servers`): the switch turned on with a
server that starts, one whose folders are missing ("Add and Try Again") and one that fails for another reason; changes made
one after another, and the page left meanwhile, with no job left working; and a server not saved yet, tested in the sandbox
it will run in. Over an engine in process and the scripted server, with a stand-in for bubblewrap that hides nothing and runs
the program after `--`: what is hidden is known by `tools.contain`'s rule alone, over folders under `/tmp`.

Every wait is for what it asserts. A dialog is answered once, by its close response."""
import os
import shlex
import tempfile
from unittest.mock import patch

from gi.repository import Adw

from src.tools import contain
from test_mcp_client_stdio import SCRIPT
from test_mcp_servers_page import WAIT, ServersPageCase
from test_ui import pump_until

STARTING = ('Starting it in the sandbox…', '')
STARTED = ('It started in the sandbox.', 'A tool may still need a folder that is not shown.')
NOT_STARTED = 'It did not start in the sandbox.'
OUTDATED = 'The sandbox was changed after the test. Test again to accept the tools.'


class SandboxPageCase(ServersPageCase):
    def setUp(self):
        super().setUp()
        outside = tempfile.TemporaryDirectory(prefix='tureen-sandbox-')  # outside Tureen's data folder
        self.addCleanup(outside.cleanup)
        self.outside = os.path.realpath(outside.name)
        stand_in = self.program('bwrap', 'while [ "$1" != -- ]; do shift; done\nshift\nexec "$@"')
        bwrap = patch.object(contain, 'BWRAP', stand_in)
        bwrap.start()
        self.addCleanup(bwrap.stop)
        self.holder.options['sandbox'] = lambda: contain.Check(contain.CONTAINED)
        self.engine.server_containment = contain.Check(contain.CONTAINED)
        self.page.refresh()
        pump_until(lambda: self.page.sandbox.get('available') is True)

    def made_folder(self, *parts) -> str:
        path = os.path.join(self.outside, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def program(self, *parts) -> str:
        """A shell script at the parts but the last, which is what it does."""
        path = os.path.join(self.made_folder(*parts[:-2]), parts[-2])
        with open(path, 'w', encoding='utf-8') as file:
            file.write(f'#!/bin/sh\n{parts[-1]}\n')
        os.chmod(path, 0o755)
        return path

    def environment(self, name) -> tuple:
        """A virtual environment in a folder the sandbox hides, whose program is the scripted server: (it, its program)."""
        top = self.made_folder(name)
        with open(os.path.join(top, 'pyvenv.cfg'), 'w', encoding='utf-8'):
            pass
        return top, self.program(name, 'bin', 'server', f'exec /usr/bin/python3 {shlex.quote(str(SCRIPT))} "$@"')

    def kept(self, command=None, **script) -> dict:
        """A saved server: the scripted one, or the program at `command`, with the script given."""
        path = self.script(**script)
        arguments = [path] if command else [str(SCRIPT), path]
        return self.storage.submit(self.store.add, {'name': 'scripted', 'transport': 'stdio', 'arguments': arguments,
                                                    'command': command or '/usr/bin/python3'}).result(5)

    def opened(self, server):
        self.engine.server_moved(server['id'])
        return self.editor(server['id'])

    @staticmethod
    def tried(editor) -> tuple:
        if not editor.try_row.get_visible():
            return ()
        return editor.try_row.get_title(), editor.try_row.get_subtitle()

    def until_tried(self, editor, *row):
        pump_until(lambda: self.tried(editor) == row, timeout=WAIT)

    def working(self) -> list:
        return [job['id'] for job in self.engine.list_jobs()['jobs'] if job['state'] in ('queued', 'working')]

    def jobs(self) -> list:
        return [job['state'] for job in self.engine.list_jobs()['jobs']]

    def leave(self):
        self.page.row.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None, timeout=WAIT)

    @staticmethod
    def reply(dialog, response):
        dialog.set_close_response(response)
        dialog.force_close()


class TryTests(SandboxPageCase):
    def test_the_switch_turned_on_starts_the_server_and_saving_accepts_nothing_it_found(self):
        server = self.kept()
        editor = self.opened(server)
        editor.command.set_text('/nonexistent/typed')  # the try is of the server as saved
        self.assertEqual(self.tried(editor), ())
        editor.sandbox.set_active(True)
        self.assertEqual(self.tried(editor), STARTING)
        self.until_tried(editor, *STARTED)
        self.assertTrue(self.store.get(server['id'])['contained'])
        self.assertEqual([(made.contained, made.trial) for made in self.holder.made], [(True, True)])
        self.assertEqual((self.jobs(), editor.test_job, editor.tested, editor.test_state), (['completed'], None, None, None))
        editor.command.set_text('/usr/bin/python3')
        editor.save_button.emit('clicked')
        pump_until(lambda: self.page.editor is None, timeout=WAIT)
        self.assertEqual(self.store.tool_list(server['id']), [])

    def test_a_server_whose_folders_are_missing_starts_once_they_are_added(self):
        top, program = self.environment('env <b>&')
        server = self.kept(program)
        editor = self.opened(server)
        editor.sandbox.set_active(True)
        pump_until(lambda: self.tried(editor)[:1] == (NOT_STARTED,), timeout=WAIT)
        self.assertIn(f'add {top} to its sandbox, read-only', self.tried(editor)[1])
        self.assertTrue(editor.try_add_row.get_visible())
        self.assertEqual((editor.try_add_row.get_title(), editor.try_add_row.get_subtitle()),
                         ('Add and Try Again', f'{top}: Read Only'))
        self.assertFalse(editor.test_add_row.get_visible())
        row = self.store.get(server['id'])
        self.assertEqual((row['contained'], row['contained_folders']), (True, []))  # nothing added, and the sandbox on
        editor.try_add_row.emit('activated')
        self.until_tried(editor, *STARTED)
        self.assertFalse(editor.try_add_row.get_visible())
        self.assertEqual(self.store.get(server['id'])['contained_folders'], [{'path': top, 'write': False}])
        self.assertEqual(list(editor.folder_rows), [top])

    def test_a_server_that_fails_for_another_reason_says_it_and_offers_no_folder(self):
        editor = self.opened(self.kept(exit=3))
        editor.sandbox.set_active(True)
        pump_until(lambda: self.tried(editor)[:1] == (NOT_STARTED,), timeout=WAIT)
        words = self.tried(editor)[1]
        self.assertIn('exit status 3', words)
        self.assertIn('It was started in a sandbox', words)
        self.assertNotIn('its log may say', words)  # a trial's log goes with it
        self.assertFalse(editor.try_add_row.get_visible())
        self.assertTrue(editor.sandbox.get_active())

    def test_a_folder_and_the_network_changed_try_it_again_and_neither_does_while_the_sandbox_is_off(self):
        docs = self.made_folder('docs')
        server = self.kept()
        editor = self.opened(server)
        editor.folder_chosen(docs)
        pump_until(lambda: docs in editor.folder_rows and not editor._changes, timeout=WAIT)
        self.assertEqual((self.tried(editor), self.jobs()), ((), []))
        editor.sandbox.set_active(True)
        self.until_tried(editor, *STARTED)
        editor.network.set_active(False)
        self.assertEqual(self.tried(editor), STARTING)
        self.until_tried(editor, *STARTED)
        editor.folder_rows[docs][1].set_selected(1)
        self.assertEqual(self.tried(editor), STARTING)
        self.until_tried(editor, *STARTED)
        row = self.store.get(server['id'])
        self.assertEqual((row['contained_network'], row['contained_folders']), (False, [{'path': docs, 'write': True}]))
        self.assertEqual(self.jobs(), ['completed'] * 3)

    def test_a_folder_s_row_that_goes_hands_the_focus_on(self):
        docs = self.made_folder('docs')
        editor = self.opened(self.kept())
        editor.folder_chosen(docs)
        pump_until(lambda: docs in editor.folder_rows, timeout=WAIT)
        remove = editor.folder_rows[docs][2]
        remove.grab_focus()
        remove.emit('clicked')
        pump_until(lambda: not editor.folder_rows, timeout=WAIT)
        self.assertTrue(editor.add_folder_row.has_focus())

    def test_a_change_refused_says_why_and_the_page_shows_what_is_saved(self):
        server = self.kept()
        editor = self.opened(server)
        editor.sandbox.set_active(True)
        self.until_tried(editor, *STARTED)
        editor.folder_chosen('/')
        pump_until(lambda: 'whole file system' in editor.notice.get_text(), timeout=WAIT)
        self.assertEqual((editor.folder_rows, self.tried(editor), editor._changes), ({}, (), []))
        self.assertTrue(editor.sandbox.get_active())


class InARowTests(SandboxPageCase):
    """Changes made before the last is answered, over a server that never answers: its try lasts until it is cancelled."""

    def hanging(self) -> tuple:
        server = self.kept(hang=True)
        return server, self.opened(server)

    def test_the_switch_turned_on_and_off_again_at_once_ends_off_with_nothing_left_starting(self):
        server, editor = self.hanging()
        editor.sandbox.set_active(True)
        editor.sandbox.set_active(False)  # before the first is answered: asked about, as ever
        self.assertEqual(editor.question.get_heading(), 'Run Without Sandbox?')
        self.reply(editor.question, 'unsandbox')
        pump_until(lambda: not editor._changes and not editor.sandbox.get_active(), timeout=WAIT)
        self.assertFalse(self.store.get(server['id'])['contained'])
        self.assertEqual(self.tried(editor), ())
        pump_until(lambda: self.working() == [] and self.context.services.idle, timeout=WAIT)
        self.assertEqual([state for state in self.jobs() if state != 'canceled'], [])

    def test_two_folders_added_at_once_are_both_kept_and_a_later_try_takes_the_earlier_one_s_place(self):
        one, two = self.made_folder('one'), self.made_folder('two')
        server, editor = self.hanging()
        editor.sandbox.set_active(True)
        pump_until(lambda: editor.try_job is not None, timeout=WAIT)
        first = editor.try_job
        editor.folder_chosen(one)
        editor.folder_chosen(two)
        pump_until(lambda: editor.try_job not in (None, first), timeout=WAIT)
        folders = [{'path': one, 'write': False}, {'path': two, 'write': False}]
        self.assertEqual(self.store.get(server['id'])['contained_folders'], folders)
        self.assertEqual(sorted(editor.folder_rows), [one, two])
        pump_until(lambda: self.working() == [editor.try_job], timeout=WAIT)
        self.assertEqual(self.tried(editor), STARTING)
        # What a read asked for before the last change says of the sandbox is not taken.
        editor.server_listed([dict(editor.server, contained=False, containedFolders=[])], fresh=False)
        self.assertEqual((editor.sandbox.get_active(), sorted(editor.folder_rows)), (True, [one, two]))
        self.leave()
        pump_until(lambda: self.working() == [], timeout=WAIT)

    def test_the_page_left_cancels_the_try_and_still_sends_what_was_changed(self):
        one = self.made_folder('one')
        server, editor = self.hanging()
        editor.sandbox.set_active(True)
        editor.folder_chosen(one)
        self.leave()
        pump_until(lambda: self.store.get(server['id'])['contained_folders'] == [{'path': one, 'write': False}], timeout=WAIT)
        pump_until(lambda: self.working() == [] and self.context.services.idle, timeout=WAIT)
        # A try that had begun before the page was left is cancelled, and one that had not never begins: which of the
        # two depends on how fast the first write answers (CI, 2026-12-31). No try is left at work, and none ended otherwise.
        self.assertEqual((self.store.get(server['id'])['contained'], [state for state in self.jobs() if state != 'canceled']),
                         (True, []))

    def test_a_test_and_a_try_go_on_beside_each_other(self):
        _server, editor = self.hanging()
        editor.test_button.emit('clicked')
        pump_until(lambda: editor.test_job is not None, timeout=WAIT)
        editor.sandbox.set_active(True)
        pump_until(lambda: editor.try_job is not None, timeout=WAIT)
        self.assertEqual(sorted(self.working()), sorted([editor.test_job, editor.try_job]))
        self.assertEqual(editor.test_state, 'working')
        self.leave()
        pump_until(lambda: self.working() == [], timeout=WAIT)


class NewServerTests(SandboxPageCase):
    def form(self, command='/usr/bin/python3', arguments=None):
        editor = self.editor()
        editor.name.set_text('scripted')
        editor.command.set_text(command)
        editor.arguments.set_text(shlex.join(arguments or [str(SCRIPT), self.script()]))
        return editor

    def test_a_new_server_is_tested_in_its_sandbox_given_what_it_lacked_and_saved_with_it(self):
        top, program = self.environment('env')
        editor = self.form(program, [self.script()])
        self.assertTrue(editor.sandbox_group.get_visible() and editor.sandbox.get_sensitive())
        self.assertFalse(editor.sandbox.get_active())
        editor.sandbox.set_active(True)
        pump_until(lambda: editor.network.get_visible())
        self.assertEqual((self.jobs(), self.tried(editor)), ([], ()))  # Test alone tries what is not saved
        self.assertEqual(self.run_test(editor), 'failed')
        self.assertIn(f'add {top} to its sandbox', editor.test_row.get_subtitle())
        self.assertTrue(editor.test_add_row.get_visible())
        self.assertFalse(editor.try_add_row.get_visible())
        editor.test_add_row.emit('activated')
        pump_until(lambda: editor.test_state == 'completed', timeout=WAIT)
        self.assertFalse(editor.test_add_row.get_visible())
        self.assertEqual(list(editor.folder_rows), [top])
        self.assertTrue(self.holder.made[-1].contained)
        server = self.saved(editor, 'scripted')
        self.assertEqual((server['contained'], server['contained_folders'], server['contained_network']),
                         (True, [{'path': top, 'write': False}], True))
        self.assertEqual([row['mark'] for row in self.store.tool_list(server['id'])], [None, None])

    def test_a_test_made_without_the_sandbox_is_not_accepted_for_a_server_saved_with_it(self):
        editor = self.form()
        self.assertEqual(self.run_test(editor), 'completed')
        self.assertFalse(self.holder.made[-1].contained)
        editor.sandbox.set_active(True)
        self.assertEqual((editor.test_row.get_subtitle(), editor.tested), (OUTDATED, None))
        server = self.saved(editor, 'scripted')
        self.assertTrue(server['contained'])
        self.assertEqual(self.store.tool_list(server['id']), [])

    def test_a_sandbox_switched_on_while_the_test_runs_makes_what_it_finds_outdated(self):
        editor = self.form()
        editor.test_button.emit('clicked')
        editor.sandbox.set_active(True)
        pump_until(lambda: editor.test_state == 'completed', timeout=WAIT)
        self.assertEqual((editor.test_row.get_subtitle(), editor.tested), (OUTDATED, None))

    def test_over_http_there_is_no_sandbox(self):
        editor = self.form()
        editor.sandbox.set_active(True)
        editor.transport.set_selected(1)
        self.assertFalse(editor.sandbox_group.get_visible())
        self.assertNotIn('contained', editor.fields())
