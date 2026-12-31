"""The Projects section (step 23, WP-433, `widgets.projects_view`, `project_page`, `project_dialogs`), from a real window over a
real engine, the host's chat scripted (no model is called), in folders the test made: a project made, edited, archived and
deleted, each seen in the list and on the page by its notice; its folders, one gone and one not granted among them; the list's
order, search and Archived; projects made of the folders used already; its sessions and collections; an archived one's run going on; the dialog that refuses a deletion;
and the section in the header and in a narrow window. Needs a display."""
from gettext import gettext as _
import contextlib
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gi.repository import Adw, Gdk, Gtk

import test_chat_view
from src.engine import records as rec
from src.widgets import other_sessions, project_page
from src.widgets.project_dialogs import CollectionChoice, ProjectDialog, UnfinishedRuns, folder_words
from src.widgets.used_folders import UsedFoldersDialog
from src.engine.errors import FolderRefusedError
from test_chat_view import answer, find
from test_engine import user
from test_project_store import add_collection
from test_ui import pump_until

WAIT = 15
MARKUP = '<b>&amp; “all”'


def titles(part):
    return [row.get_title() for row in part.rows.values()]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ProjectsViewCase(test_chat_view.ViewCase):
    """The Projects section of a real window, in folders the test made."""
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-projects-view-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home = self.folder('home')
        self.storage.db.folders.environ = {'HOME': self.home}

    # Helpers.

    def folder(self, name, granted=False):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        if granted:
            self.storage.db.folders.add(path, trust='ask')
        return path

    def put(self, **fields):
        return self.runtime.engine.put_project(fields)['project']['id']

    def section(self, size=None):
        """A window with the Projects section shown."""
        self.context.directory.load()
        window, _tab = self.window()
        if size is not None:
            window.set_default_size(*size)
        window.section_stack.set_visible_child_name('projects')
        opening = patch.object(other_sessions, 'open_session', window.open_session)  # as the app's `open-session` does
        opening.start()
        self.addCleanup(opening.stop)
        view = window.projects_view
        pump_until(view.get_mapped, timeout=WAIT)
        self.settle(view)
        return window, view

    def settle(self, view):
        pump_until(lambda: view.page.still() and not view.directory._projects_reading and self.context.services.idle,
                   timeout=WAIT)

    def listed(self, view):
        """The names in the list: the active, the archived."""
        return tuple([section.get_item(n).get_title() for n in range(section.get_items().get_n_items())]
                     for section in (view.active, view.archived))

    def lists(self, view, active, archived=()):
        pump_until(lambda: self.listed(view) == (list(active), list(archived)), timeout=WAIT)

    def dialog(self, view, kind):
        pump_until(lambda: any(isinstance(each, kind) for each in view.dialogs), timeout=WAIT)
        return next(each for each in view.dialogs if isinstance(each, kind))

    def answer(self, dialog, response):
        dialog.set_close_response(response)
        dialog.force_close()

    def opened(self, view, open_dialog):
        """The dialog that `open_dialog` opens, the granted folders read."""
        open_dialog()
        dialog = self.dialog(view, ProjectDialog)
        pump_until(lambda: dialog.granted is not None, timeout=WAIT)
        return dialog

    def save(self, view, dialog):
        self.click(dialog.save_button)
        pump_until(lambda: dialog not in view.dialogs, timeout=WAIT)
        self.settle(view)

    def choose(self, dialog, path, main=False):
        dialog.select = lambda _widget, chosen: chosen(path)
        dialog.choose(main)

    @contextlib.contextmanager
    def before_its_put(self, widget, other):
        """Another client's `other()`, written after all that `widget` reads for its next `projects/put` and before that put."""
        waiting, engine = [other], widget.engine

        class Engine:
            def __getattr__(self, name):
                if name == 'put_project' and waiting:
                    waiting.pop()()
                return getattr(engine, name)
        with patch.object(widget, 'engine', Engine()):
            yield
            pump_until(lambda: not waiting, timeout=WAIT)

    def message(self, project_id, text='Go'):
        host = self.storage.get_all_hosts()[0]
        message = {**user(text, str(uuid.uuid4())), 'metadata': rec.start_metadata(project_id=project_id)}
        return rec.send_params(message, rec.request_record('chat', target=rec.target(host['id'], 'test')))

    def held(self, project_id):
        """A run of the project at work in a new session until the test lets it go: its task, and what lets it end."""
        go = threading.Event()
        self.addCleanup(go.set)
        reply = answer('Done.')

        def held(**kwargs):
            if not go.wait(WAIT * 4):
                raise RuntimeError('the run was never let go')
            return reply(**kwargs)
        self.chat.side_effect = held
        engine = self.runtime.engine
        task = engine.send(self.message(project_id))

        def end():
            go.set()

            def state():
                return engine.get_task({'id': task['id']})['status']['state']
            pump_until(lambda: state() in rec.TERMINAL, timeout=WAIT)
            self.assertEqual(state(), rec.COMPLETED)
        return task, end

    def in_its_tab(self, window, session_id):
        """That the session is open in the Chats section, in the tab in view."""
        pump_until(lambda: window.section_stack.get_visible_child_name() == 'chats', timeout=WAIT)
        tab = window.tab_view.get_selected_page().get_child()
        self.assertEqual(tab.strategy.chat_id, session_id)
        self.tabs.append(tab)

    def stored(self, session_id, project_id, updated, pinned=False, kind='chat', title=None):
        """A session put in a project, last active at `updated`; nothing is told."""
        self.storage.db.runs.create_session(session_id, kind, title or session_id)
        with self.storage.db._get_conn() as conn:
            conn.execute('UPDATE sessions SET project_id=?, updated_at=?, is_pinned=? WHERE id=?',
                         (project_id, updated, pinned, session_id))
            conn.commit()


class ProjectsViewTests(ProjectsViewCase):
    # What the section does.

    def test_a_project_is_made_edited_archived_and_deleted_and_each_is_seen_by_its_notice(self):
        window, view = self.section()
        self.assertEqual((view.placeholder.get_title(), view.stack.get_visible_child_name()), (_('No Projects'), 'about'))
        self.assertIn('A project keeps together', view.about.get_description())
        dialog = self.opened(view, lambda: self.click(view.start_button))
        self.assertFalse(dialog.save_button.get_sensitive())
        dialog.name_row.set_text(f'  {MARKUP} ')
        dialog.description.get_buffer().set_text('One <i>line</i>\nand two')
        self.save(view, dialog)
        page = view.page
        self.lists(view, [MARKUP])
        self.assertEqual((view.selected, view.stack.get_visible_child_name()), (page.project_id, 'project'))
        self.assertEqual((page.name.get_text(), page.description.get_text()), (MARKUP, 'One <i>line</i>\nand two'))
        self.assertEqual((page.no_folder.get_mapped(), page.expander.get_visible()), (True, False))
        self.assertFalse(page.sessions.get_visible() or page.knowledge.get_visible() or page.archived.get_visible())

        dialog = self.opened(view, lambda: self.click(page.edit_button))
        self.assertEqual((dialog.name_row.get_text(), dialog.words()), (MARKUP, 'One <i>line</i>\nand two'))
        dialog.name_row.set_text('Heron')
        self.assertEqual(dialog.fields(), {'id': page.project_id, 'name': 'Heron'})  # what was not changed is not sent
        self.save(view, dialog)
        self.lists(view, ['Heron'])
        pump_until(lambda: page.name.get_text() == 'Heron', timeout=WAIT)

        page.actions['archive'].activate(None)
        self.lists(view, [], ['Heron'])
        pump_until(page.archived.get_mapped, timeout=WAIT)
        self.click(page.unarchive_button)
        self.lists(view, ['Heron'])
        pump_until(lambda: not page.archived.get_visible(), timeout=WAIT)

        self.stored('one', page.project_id, 5)
        page.actions['delete'].activate(None)
        question = self.dialog(view, Adw.AlertDialog)
        self.assertEqual(question.get_body().splitlines()[1:], ['1 session stays, in no project.'])
        self.answer(question, 'cancel')
        self.settle(view)
        self.lists(view, ['Heron'])
        page.actions['delete'].activate(None)
        self.answer(self.dialog(view, Adw.AlertDialog), 'delete')
        self.lists(view, [])
        pump_until(lambda: view.stack.get_visible_child_name() == 'about', timeout=WAIT)
        self.assertIsNone(self.runtime.engine.get_session({'contextId': 'one'})['projectId'])
        self.assertIsNone(view.selected)

    def test_a_name_with_markup_is_shown_as_it_is_in_every_sentence(self):
        folder = self.folder('<i>&amp;')
        project = self.put(name=MARKUP, folder=folder)
        _window, view = self.section()
        line = view.page.lines[folder]
        self.assertEqual((line.label.get_text(), line.label.get_use_markup()), (folder, False))
        self.assertFalse(view.page.name.get_use_markup() or view.page.description.get_use_markup())
        self.assertEqual(view.items[project].get_title(), MARKUP)
        self.assertEqual(view.items[project].get_tooltip(), '&lt;b&gt;&amp;amp; “all”')
        self.assertEqual(view.page.name.get_text(), MARKUP)
        view.page.actions['delete'].activate(None)
        question = self.dialog(view, Adw.AlertDialog)
        self.assertIn(MARKUP, question.get_body())
        self.assertFalse(question.get_body_use_markup())
        self.answer(question, 'cancel')
        busy = UnfinishedRuns(MARKUP, [{'taskId': 't', 'contextId': 's', 'title': MARKUP, 'state': rec.WORKING}], None)
        self.assertIn(MARKUP, busy.get_body())
        self.assertFalse(busy.get_body_use_markup() or busy.rows['t'][0].get_use_markup())
        self.assertFalse(busy.has_response('archive'))

    def test_a_name_another_project_has_is_said_in_the_dialog_which_stays_as_typed(self):
        self.put(name='Heron')
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.new_button))
        dialog.name_row.set_text('heron')
        dialog.description.get_buffer().set_text('Grey')
        self.click(dialog.save_button)
        pump_until(dialog.name_error.get_mapped, timeout=WAIT)
        self.assertEqual(dialog.name_error.get_text(), 'Another project is named “Heron”.')
        self.assertEqual((dialog.name_row.get_text(), dialog.words()), ('heron', 'Grey'))
        dialog.name_row.set_text('Egret')
        self.assertFalse(dialog.name_error.get_visible())
        self.save(view, dialog)
        self.lists(view, ['Egret', 'Heron'])
        dialog = self.opened(view, lambda: self.click(view.new_button))
        dialog.name_row.set_text('x' * 200)
        self.assertEqual(len(dialog.name_row.get_text()), 100)
        dialog.description.get_buffer().set_text('x' * 2001)
        self.assertTrue(dialog.description_error.get_visible())
        self.assertFalse(dialog.save_button.get_sensitive())

    # Folders.

    def test_folders_are_chosen_granted_or_left_and_taken_out(self):
        main, near, far = self.folder('main', granted=True), self.folder('near'), self.folder('far')
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.start_button))
        dialog.name_row.set_text('Folders')
        self.choose(dialog, main, main=True)
        self.assertEqual((dialog.folder, dialog.granting.question), (main, None))
        for path, response in ((near, 'grant'), (far, 'cancel')):
            self.choose(dialog, path)
            pump_until(lambda: dialog.granting.question is not None, timeout=WAIT)
            self.answer(dialog.granting.question, response)
            pump_until(lambda: not dialog.granting.busy, timeout=WAIT)
        pump_until(lambda: dialog._state(near) != _('Not granted'), timeout=WAIT)
        self.assertEqual((dialog.further, dialog._state(far)), ([near, far], _('Not granted')))  # the project's either way
        self.save(view, dialog)
        page = view.page
        pump_until(lambda: list(page.lines) == [main, near, far], timeout=WAIT)
        self.assertEqual(sorted(row['path'] for row in self.storage.db.folders.folders()), sorted([main, near]))
        self.assertEqual(page.expander.get_label(), 'and 2 further folders')
        # Opened by itself once the folders are read, for one asks for a look.
        pump_until(lambda: page.expander.get_expanded(), timeout=WAIT)
        self.assertEqual([line.button.get_visible() for line in page.lines.values()], [False, False, True])
        # Grant… asks the same question of the folder it is beside, with no folder dialog.
        self.click(page.lines[far].button)
        pump_until(lambda: page.granting.question is not None, timeout=WAIT)
        self.assertIn(far, page.granting.question.get_body())
        self.answer(page.granting.question, 'grant')
        pump_until(lambda: not page.lines[far].button.get_visible(), timeout=WAIT)
        self.assertIn(far, [row['path'] for row in self.storage.db.folders.folders()])

        dialog = self.opened(view, lambda: self.click(page.edit_button))
        self.click(dialog.removers[near])
        self.click(dialog.removers[main])
        self.assertEqual(dialog.main_row.get_title(), _('No Folder'))
        self.save(view, dialog)
        pump_until(lambda: list(page.lines) == [far], timeout=WAIT)
        self.assertEqual((page.main.get_visible(), page.expander.get_label()), (False, '1 further folder'))

    def test_a_folder_that_is_gone_is_shown_as_such_and_the_project_still_edits(self):
        gone, lost = self.folder('gone', granted=True), self.folder('lost')
        self.put(name='Heron', folder=gone, folders=[lost])
        for path in (gone, lost):
            shutil.rmtree(path)
        _window, view = self.section()
        lines = view.page.lines
        self.assertEqual([lines[path].state.get_text() for path in (gone, lost)], [_('Not there any more')] * 2)
        self.assertFalse(any(line.button.get_visible() for line in lines.values()))
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        dialog.name_row.set_text('Egret')
        self.save(view, dialog)
        self.lists(view, ['Egret'])
        self.assertEqual(project_page.folder_state(self.home, []), project_page.NOT_GRANTED)
        with patch.object(project_page.flatpak, 'in_flatpak', return_value=True):  # which may not see one that is there
            self.assertEqual(project_page.folder_state(lost, []), project_page.NOT_GRANTED)

    def test_the_home_folder_is_confirmed_and_a_refused_folder_said_in_words_of_the_project(self):
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.start_button))
        dialog.name_row.set_text('Home')
        self.choose(dialog, self.home, main=True)
        pump_until(lambda: dialog.granting.question is not None, timeout=WAIT)
        self.answer(dialog.granting.question, 'cancel')
        self.click(dialog.save_button)
        pump_until(lambda: dialog.question is not None, timeout=WAIT)
        self.answer(dialog.question, 'cancel')
        self.assertEqual(dialog.folder, self.home)
        self.click(dialog.save_button)
        pump_until(lambda: dialog.question is not None, timeout=WAIT)
        self.answer(dialog.question, 'use')
        self.lists(view, ['Home'])
        self.settle(view)
        self.assertEqual(self.storage.db.folders.folders(), [])
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        self.choose(dialog, '/')
        pump_until(lambda: dialog.granting.question is not None, timeout=WAIT)
        self.answer(dialog.granting.question, 'cancel')
        self.click(dialog.save_button)
        pump_until(dialog.folders_error.get_mapped, timeout=WAIT)
        self.assertEqual(dialog.folders_error.get_text(),
                         '/ is the whole file system, which cannot be a project’s folder. Choose a folder inside it.')
        self.assertEqual(folder_words(FolderRefusedError('cannot be granted', {'reason': 'own'}), '/own'),
                         '/own holds Tureen’s own data or settings, so it cannot be a project’s folder.')
        self.assertEqual(folder_words(FolderRefusedError('No.', {'reason': 'moved'}), '/there'), '/there\nNo.')

    def test_a_folder_another_client_adds_while_the_dialog_is_open_is_kept(self):
        first, second, third, fourth = (self.folder(name, granted=True) for name in 'abcd')
        project = self.put(name='Heron', folders=[first, second])
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        self.put(id=project, folders=[first, second, third])  # another client's
        self.click(dialog.removers[second])
        self.choose(dialog, fourth)
        self.save(view, dialog)
        self.assertEqual(self.runtime.engine.get_project({'id': project})['folders'], [first, third, fourth])

    def test_a_folder_another_client_adds_or_takes_out_as_the_dialog_saves_is_kept_so(self):
        first, second, third, fourth, fifth = (self.folder(name, granted=True) for name in 'abcde')
        project = self.put(name='Heron', folders=[first, second, fifth])
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        self.click(dialog.removers[second])
        self.choose(dialog, fourth)
        with self.before_its_put(dialog, lambda: self.put(id=project, folders=[first, second, third])):
            self.save(view, dialog)
        self.assertEqual(self.runtime.engine.get_project({'id': project})['folders'], [first, third, fourth])

    def test_a_folder_there_is_no_room_for_is_not_asked_about(self):
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.start_button))
        dialog.further = [f'/folder/{n}' for n in range(32)]
        self.choose(dialog, self.folder('one'))
        self.assertEqual(dialog.folders_error.get_text(), 'A project has at most 32 further folders.')
        self.assertTrue(dialog.folders_error.get_visible())
        self.assertEqual((len(dialog.further), dialog.granting.question, dialog.granting.busy), (32, None, False))

    def test_no_question_outlives_the_quit(self):
        self.put(name='Heron')
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.new_button))
        dialog.name_row.set_text('Home')
        dialog.folder = self.home
        self.click(dialog.save_button)
        pump_until(lambda: dialog.question is not None, timeout=WAIT)
        view.set_sensitive(False)  # as the window does as it quits
        view.close_dialogs()
        pump_until(lambda: dialog.closed and dialog.question is None, timeout=WAIT)
        dialog.act(True)
        self.assertFalse(dialog.busy)
        self.settle(view)
        self.assertEqual([each['name'] for each in self.runtime.engine.list_projects()['projects']], ['Heron'])
        view.set_sensitive(True)
        with patch.object(view.page, 'present') as presented:
            view.page.delete()
            view.set_sensitive(False)
            self.settle(view)
        presented.assert_not_called()

    # The list.

    def test_the_list_has_the_one_used_last_first_a_search_and_the_archived_by_name(self):
        ids = {name: self.put(name=name) for name in ('Égret nest', 'Heron', 'Auk', 'Stork', 'Crane')}
        for name in ('Stork', 'Crane'):
            self.put(id=ids[name], archived=True)
        with self.storage.db._get_conn() as conn:
            for at, name in enumerate(('Auk', 'Heron', 'Égret nest')):
                conn.execute('UPDATE projects SET updated_at=? WHERE id=?', (100 + at, ids[name]))
            conn.commit()
        self.stored('one', ids['Heron'], 200)
        _window, view = self.section()
        self.lists(view, ['Heron', 'Égret nest', 'Auk'], ['Crane', 'Stork'])
        self.assertEqual(view.selected, ids['Heron'])
        self.stored('two', ids['Auk'], 300)
        self.runtime.engine.update_session({'contextId': 'two', 'title': 'Told'})  # a session moves the order
        self.lists(view, ['Auk', 'Heron', 'Égret nest'], ['Crane', 'Stork'])
        self.assertEqual((view.selected, view.page.name.get_text()), (ids['Heron'], 'Heron'))  # the one shown stays
        for query, active, archived in (('egr NE', ['Égret nest'], []), ('st', [], ['Stork']), ('zz', [], [])):
            view.search.set_text(query)
            self.lists(view, active, archived)
        self.assertEqual(view.placeholder.get_title(), _('No Matching Projects'))
        view.search.set_text('')
        self.lists(view, ['Auk', 'Heron', 'Égret nest'], ['Crane', 'Stork'])
        view.sidebar.emit('activated', view.items[ids['Crane']].get_index())
        pump_until(view.page.archived.get_mapped, timeout=WAIT)
        self.assertEqual(view.page.name.get_text(), 'Crane')

    def test_a_search_reads_nothing_and_another_project_is_shown_from_its_top(self):
        heron, auk = (self.put(name=name) for name in ('Heron', 'Auk'))
        for project in (heron, auk):
            for number in range(10):
                self.stored(f'{project}-{number}', project, 100 + number)
        _window, view = self.section((900, 500))
        view.open_project(heron)
        self.settle(view)
        with patch.object(view.page, 'refresh') as refreshed:
            view.search.set_text('auk')
            self.lists(view, ['Auk'])
            view.search.set_text('')
            self.lists(view, *self.listed_now(view))
        refreshed.assert_not_called()
        self.assertEqual(view.page.project_id, heron)
        adjustment = view.scrolled.get_vadjustment()
        pump_until(lambda: adjustment.get_upper() > adjustment.get_page_size() + 100, timeout=WAIT)
        adjustment.set_value(100)
        view.open_project(heron)
        self.assertEqual(adjustment.get_value(), 100)
        view.open_project(auk)
        self.assertEqual(adjustment.get_value(), 0)
        self.settle(view)
        self.assertEqual(adjustment.get_value(), 0)

    def listed_now(self, view):
        active, archived = view._projects()
        return [each['name'] for each in active], [each['name'] for each in archived]

    def test_one_just_made_is_shown_before_the_list_is_read_and_let_go_where_it_is_gone(self):
        self.put(name='Heron')
        _window, view = self.section()
        with patch.object(view.directory, 'reload_projects'):  # the list not read again yet
            dialog = self.opened(view, lambda: self.click(view.new_button))
            dialog.name_row.set_text('Auk')
            self.save(view, dialog)
            self.assertEqual((view.page.name.get_text(), self.listed(view)), ('Auk', (['Auk', 'Heron'], [])))
            self.runtime.engine.delete_project({'id': view.selected})  # by another client
            self.settle(view)
        view.directory.reload_projects()
        self.lists(view, ['Heron'])
        self.assertEqual(view.page.name.get_text(), 'Heron')

    def test_the_deletion_says_all_that_stays_and_one_gone_meanwhile_leaves_no_dialog(self):
        for name in ('Atlas', 'Manuals'):
            add_collection(self.storage.db, name)
        project = self.put(name='Heron', collectionIds=['Atlas', 'Manuals'])
        self.stored('one', project, 5)
        self.runtime.engine.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'text': 'A', 'projectId': project}})
        _window, view = self.section()
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        view.page.delete()
        pump_until(lambda: len(view.dialogs) == 2, timeout=WAIT)
        question = view.dialogs[1]
        self.assertEqual(question.get_body().splitlines()[1:], [
            '1 session stays, in no project.', '1 draft stays, in no project.', '2 collections stay in the library.'])
        self.runtime.engine.delete_project({'id': project})  # by another client
        self.lists(view, [])
        self.answer(question, 'delete')
        self.settle(view)
        self.assertEqual(view.dialogs, [dialog])  # nothing more is said of it
        dialog.name_row.set_text('Egret')
        self.click(dialog.save_button)
        pump_until(dialog.notice.get_mapped, timeout=WAIT)  # the dialog says so, and stays as typed
        self.assertEqual((dialog.notice.get_text(), dialog.name_row.get_text()), ('There is no such project.', 'Egret'))

    # From Folders You Used…

    def worked(self, name, folder):
        """An agent's session in no project, `folder` the one its tab shows."""
        self.storage.db.runs.create_session(name, 'agent', name, settings={'request': {'kind': 'agent', 'folder': folder}})

    def used(self, view, open_dialog):
        """The dialog that `open_dialog` opens, its folders read, and its lines by their folders."""
        open_dialog()
        dialog = self.dialog(view, UsedFoldersDialog)
        pump_until(lambda: dialog.about.get_text() != _('Loading…'), timeout=WAIT)
        return dialog, {line.folder: line for line in dialog.lines}

    def test_used_folders_are_made_projects_and_seen_in_the_list_and_on_the_page_at_once(self):
        notes, inner = self.folder('notes'), self.folder('notes/inner')
        for name, folder in (('one', notes), ('two', notes), ('three', inner)):
            self.worked(name, folder)
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        self.assertEqual([(line.folder, line.count.get_text(), line.name()) for line in dialog.lines],
                         [(inner, '1 agent session', 'inner'), (notes, '2 agent sessions', 'notes')])
        self.assertFalse(dialog.ticked() or dialog.make_button.get_sensitive() or dialog.more.get_visible())
        self.assertFalse(any(line.gone.get_visible() for line in dialog.lines))
        lines[notes].entry.set_text(f' {MARKUP}')
        self.assertFalse(dialog.make_button.get_sensitive())  # a name changed ticks nothing
        lines[notes].check.activate()
        self.assertEqual(dialog.ticked(), [lines[notes]])
        self.click(dialog.make_button)
        pump_until(lambda: not view.dialogs, timeout=WAIT)
        self.lists(view, [MARKUP])
        pump_until(lambda: sorted(titles(view.page.sessions)) == ['one', 'two'], timeout=WAIT)
        self.assertEqual((view.page.name.get_text(), list(view.page.lines)), (MARKUP, [notes]))
        self.assertEqual([self.runtime.engine.get_session({'contextId': name})['projectId'] for name in ('one', 'three')],
                         [view.selected, None])
        self.assertEqual(self.storage.db.folders.folders(), [])

    def test_used_folders_with_one_name_or_none_are_not_made_and_a_refusal_is_said_at_its_line(self):
        first, second = self.folder('a/notes'), self.folder('b/notes')
        self.worked('one', first)
        self.worked('two', second)
        self.put(name='Heron')
        _window, view = self.section()
        dialog, lines = self.used(
            view, lambda: self.assertTrue(view.menu_button.activate_action('projects.from-folders', None)))
        self.assertEqual([line.name() for line in dialog.lines], ['notes', 'notes 2'])
        for line in dialog.lines:
            line.check.activate()
        self.assertTrue(dialog.make_button.get_sensitive())
        lines[first].entry.set_text('NOTES')
        self.assertFalse(dialog.make_button.get_sensitive())
        self.assertEqual(dialog.notice.get_text(), 'Two of the folders ticked have the same name.')
        lines[first].entry.set_text('  ')
        self.assertFalse(dialog.make_button.get_sensitive() or dialog.notice.get_visible())
        lines[first].entry.set_text('heron')
        self.click(dialog.make_button)
        pump_until(lambda: lines[first].error.get_mapped(), timeout=WAIT)
        self.assertEqual(lines[first].error.get_text(), 'Another project is named “Heron”.')
        self.assertEqual([(line.folder, line.name(), line.ticked()) for line in dialog.lines], [(first, 'heron', True)])
        self.assertEqual(view.dialogs, [dialog])
        pump_until(lambda: set(view.items) == {each['id'] for each in self.runtime.engine.list_projects()['projects']}
                   and len(view.items) == 2, timeout=WAIT)
        lines[first].entry.set_text('Auk')
        self.assertFalse(lines[first].error.get_visible())
        self.click(dialog.make_button)
        pump_until(lambda: not view.dialogs and len(view.items) == 3, timeout=WAIT)

    def test_used_folders_that_are_gone_or_the_home_folder_and_markup_in_a_path(self):
        gone = self.folder('<b>&amp;')
        for name, folder in (('one', gone), ('two', self.home)):
            self.worked(name, folder)
        shutil.rmtree(gone)
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        line = lines[gone]
        self.assertEqual((line.label.get_text(), line.label.get_use_markup(), line.name()), (gone, False, '<b>&amp;'))
        self.assertEqual((line.gone.get_visible(), lines[self.home].gone.get_visible()), (True, False))
        for each in dialog.lines:
            each.check.activate()
        self.click(dialog.make_button)
        pump_until(lambda: dialog.question is not None, timeout=WAIT)
        self.assertEqual([each.folder for each in dialog.lines], [self.home])
        self.answer(dialog.question, 'cancel')
        pump_until(lambda: dialog.question is None and lines[self.home].error.get_mapped(), timeout=WAIT)
        self.assertIn('whole home folder', lines[self.home].error.get_text())
        self.click(dialog.make_button)
        pump_until(lambda: dialog.question is not None, timeout=WAIT)
        self.answer(dialog.question, 'use')
        pump_until(lambda: not view.dialogs and len(view.items) == 2, timeout=WAIT)
        self.assertEqual({each['folder'] for each in self.runtime.engine.list_projects()['projects']}, {gone, self.home})

    def test_used_folders_made_by_a_call_that_failed_leave_the_list_and_the_rest_stays_as_typed(self):
        first, second = self.folder('first'), self.folder('second')
        self.worked('two', second)
        self.worked('one', first)
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        lines[second].entry.set_text('Auk')
        for line in dialog.lines:
            line.check.activate()
        engine = dialog.engine

        def part_way(params):
            engine.projects_from_folders({'folders': params['folders'][:1]})
            raise OSError('The disk is full.')
        dialog.engine = SimpleNamespace(projects_from_folders=part_way, used_folders=engine.used_folders)
        self.click(dialog.make_button)
        pump_until(lambda: dialog.notice.get_text() == 'The disk is full.' and not dialog.busy, timeout=WAIT)
        dialog.engine = engine
        self.assertEqual([(line.folder, line.name(), line.ticked()) for line in dialog.lines], [(second, 'Auk', True)])
        self.click(dialog.make_button)
        pump_until(lambda: not view.dialogs, timeout=WAIT)
        self.lists(view, *self.listed_now(view))
        pump_until(lambda: sorted(self.listed(view)[0]) == ['Auk', 'first'], timeout=WAIT)

    def test_used_folders_refused_out_of_sight_are_brought_into_view(self):
        for number in range(12):
            self.worked(str(number), self.folder(f'f{number}'))
        self.put(name='Heron')
        window, view = self.section((900, 500))
        dialog, _lines = self.used(view, lambda: view.menu_button.activate_action('projects.from-folders', None))
        first, last = dialog.lines[0], dialog.lines[-1]
        first.entry.set_text('heron')
        first.check.activate()
        last.check.activate()
        scrolled = dialog.list.get_ancestor(Gtk.ScrolledWindow)
        adjustment = scrolled.get_vadjustment()

        def in_view(widget):
            _known, bounds = widget.compute_bounds(scrolled)
            return bounds.get_y() >= 0 and bounds.get_y() + bounds.get_height() <= scrolled.get_height()
        pump_until(lambda: adjustment.get_upper() > adjustment.get_page_size() + 200, timeout=WAIT)
        adjustment.set_value(adjustment.get_upper())
        pump_until(lambda: not in_view(first.entry), timeout=WAIT)
        self.click(dialog.make_button)
        pump_until(lambda: first.error.get_mapped() and in_view(first.entry), timeout=WAIT)
        self.assertTrue(window.get_focus().is_ancestor(first.entry))

    def test_used_folders_that_lead_elsewhere_now_are_said_to(self):
        folder, elsewhere = self.folder('one'), self.folder('two')
        self.worked('one', folder)
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        os.rmdir(folder)
        os.symlink(elsewhere, folder)
        lines[folder].check.activate()
        self.click(dialog.make_button)
        pump_until(lines[folder].error.get_mapped, timeout=WAIT)
        self.assertEqual(lines[folder].error.get_text(),
                         f'{folder} leads to another folder now, so no project was made of it. Open the list again.')
        self.assertEqual(self.runtime.engine.list_projects()['projects'], [])

    def test_used_folders_pressed_twice_are_made_once(self):
        self.worked('one', self.folder('one'))
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        dialog.lines[0].check.activate()
        make = Mock(side_effect=dialog.engine.projects_from_folders)
        dialog.engine = SimpleNamespace(projects_from_folders=make)
        self.click(dialog.make_button)
        dialog.make_button.emit('clicked')
        pump_until(lambda: not view.dialogs, timeout=WAIT)
        self.settle(view)
        make.assert_called_once()
        self.lists(view, ['one'])

    def test_used_folders_where_there_is_none_are_said_to_be_none(self):
        self.stored('one', None, 5, kind='agent')
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        self.assertEqual((lines, dialog.list.get_visible(), dialog.make_button.get_sensitive()), ({}, False, False))
        self.assertIn('no folder to offer', dialog.about.get_text())

    def test_used_folders_ask_and_draw_nothing_once_the_window_quits(self):
        self.worked('one', self.home)
        _window, view = self.section()
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        lines[self.home].check.activate()
        dialog.act()
        self.assertTrue(dialog.busy)
        view.set_sensitive(False)  # as the window does as it quits
        view.close_dialogs()
        pump_until(lambda: dialog.closed and not dialog.busy, timeout=WAIT)
        self.assertIsNone(dialog.question)
        self.assertEqual(self.runtime.engine.list_projects()['projects'], [])
        view.new_project()
        view.use_folders()
        self.assertEqual(view.dialogs, [])
        view.set_sensitive(True)

    def test_used_folders_fit_a_narrow_window(self):
        self.worked('one', self.folder('y' * 200))
        window, view = self.section((360, 800))
        pump_until(lambda: view.folders_button.get_mapped() and window.get_width() <= 400, timeout=WAIT)
        dialog, lines = self.used(view, lambda: self.click(view.folders_button))
        line, = lines.values()
        pump_until(line.entry.get_mapped, timeout=WAIT)
        line.say('x' * 200)
        dialog._say('x ' * 100)
        self.assertLessEqual(dialog.get_child().measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)
        self.assertLessEqual(window.get_content().measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)

    # The page's parts.

    def test_the_sessions_are_the_pinned_then_the_newest_ten_at_first_and_open_in_their_section(self):
        project = self.put(name='Heron')
        for number in range(12):
            self.stored(f's{number}', project, 100 + number, pinned=number == 0, kind='image' if number == 11 else 'chat',
                        title=MARKUP if number == 11 else None)
        window, view = self.section()
        part = view.page.sessions
        self.assertEqual(list(part.rows), ['s0', 's11', *[f's{n}' for n in range(10, 2, -1)]])
        self.assertEqual(titles(part)[:2], ['s0', MARKUP])
        self.assertFalse(any(row.get_use_markup() for row in part.rows.values()))
        kept = part.rows['s0']
        self.click(view.page.more)
        pump_until(lambda: len(part.rows) == 12, timeout=WAIT)
        self.assertFalse(view.page.more.get_visible())
        self.assertIs(part.rows['s0'], kept)
        part.rows['s11'].emit('activated')
        pump_until(lambda: window.section_stack.get_visible_child_name() == 'images', timeout=WAIT)
        tab = window.sections['images'].tab_view.get_selected_page().get_child()
        self.assertEqual(tab.strategy.chat_id, 's11')
        pump_until(lambda: self.context.services.idle, timeout=WAIT)

    def test_collections_are_added_taken_out_and_gone_with_the_library_s(self):
        for name in ('Atlas', MARKUP, 'Manuals'):
            add_collection(self.storage.db, name)
        project = self.put(name='Heron')
        _window, view = self.section()
        page = view.page
        self.assertFalse(page.knowledge.get_visible())
        self.assertTrue(page.actions['collection'].get_enabled())  # the menu's, while the part has nothing in it
        for number, name in enumerate(('Manuals', MARKUP)):
            page.actions['collection'].activate(None) if number == 0 else self.click(page.add_button)
            choice = self.dialog(view, CollectionChoice)
            self.assertNotIn(name, page.knowledge.rows)
            self.assertFalse(any(row.get_use_markup() for row in choice.rows.values()))
            choice.rows[name].emit('activated')
            pump_until(lambda: name in page.knowledge.rows and not view.dialogs, timeout=WAIT)
        self.assertEqual(titles(page.knowledge), [MARKUP, 'Manuals'])
        self.runtime.engine.delete_collection({'id': 'Manuals'})
        pump_until(lambda: titles(page.knowledge) == [MARKUP], timeout=WAIT)
        row = page.knowledge.rows[MARKUP]
        self.assertFalse(row.get_use_markup())
        remove, = [each for each in find(row, Gtk.Button) if each.get_label() == _('Remove')]
        self.click(remove)
        pump_until(lambda: not page.knowledge.get_visible(), timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_project({'id': project})['collectionIds'], [])
        self.assertIn(MARKUP, [each['id'] for each in self.runtime.engine.list_collections()['collections']])

    def test_a_collection_another_window_adds_or_takes_out_at_the_same_moment_is_kept_so(self):
        for name in ('Atlas', 'Manuals', 'Papers'):
            add_collection(self.storage.db, name)
        project = self.put(name='Heron', collectionIds=['Papers'])
        _window, view = self.section()
        page = view.page
        with self.before_its_put(page, lambda: self.put(id=project, collectionIds=['Papers', 'Manuals'])):
            self.click(page.add_button)
            self.dialog(view, CollectionChoice).rows['Atlas'].emit('activated')
            pump_until(lambda: 'Atlas' in page.knowledge.rows and not view.dialogs, timeout=WAIT)
        self.settle(view)
        self.assertEqual(titles(page.knowledge), ['Atlas', 'Manuals', 'Papers'])
        with self.before_its_put(page, lambda: self.put(id=project, collectionIds=['Atlas', 'Papers'])):
            remove, = [each for each in find(page.knowledge.rows['Papers'], Gtk.Button) if each.get_label() == _('Remove')]
            self.click(remove)
            pump_until(lambda: 'Papers' not in page.knowledge.rows, timeout=WAIT)
        self.settle(view)
        self.assertEqual(self.runtime.engine.get_project({'id': project})['collectionIds'], ['Atlas'])

    # Runs.

    def test_a_run_of_an_archived_project_goes_on_and_its_session_is_opened(self):
        project = self.put(name='Heron')
        window, view = self.section()
        task, end = self.held(project)
        pump_until(lambda: task['contextId'] in view.page.progress.rows, timeout=WAIT)
        view.page.actions['archive'].activate(None)
        self.lists(view, [], ['Heron'])
        end()
        pump_until(lambda: task['contextId'] in view.page.sessions.rows, timeout=WAIT)
        view.page.sessions.rows[task['contextId']].emit('activated')
        self.in_its_tab(window, task['contextId'])

    def test_a_project_with_an_unfinished_run_is_not_deleted_and_the_run_is_led_to(self):
        project, other = self.put(name='Heron'), self.put(name='Egret')
        self.stored('moved', other, 5, title=MARKUP)
        with self.storage.db._get_conn() as conn:
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,project_id) "
                         "VALUES ('run','moved',1,'chat',?,'{}',1,2,?)", (rec.INPUT_REQUIRED, project))
            conn.commit()
        window, view = self.section()
        task, end = self.held(project)
        self.runtime.engine.update_session({'contextId': task['contextId'], 'projectId': other})
        view.open_project(project)
        self.settle(view)

        def refused():
            view.page.actions['delete'].activate(None)
            self.answer(self.dialog(view, Adw.AlertDialog), 'delete')
            return self.dialog(view, UnfinishedRuns)
        dialog = refused()
        row = dialog.rows['run'][0]
        self.assertEqual((row.get_title(), row.get_use_markup(), row.get_subtitle()), (MARKUP, False, _('Waiting')))
        row, button = dialog.rows[task['id']]
        self.assertEqual(row.get_subtitle(), _('Working'))
        self.click(button)
        self.in_its_tab(window, task['contextId'])
        self.assertEqual(view.dialogs, [])
        end()
        window.section_stack.set_visible_child_name('projects')
        self.assertIsNotNone(self.runtime.engine.get_project({'id': project}))
        self.answer(refused(), 'archive')
        self.lists(view, ['Egret'], ['Heron'])
        with self.storage.db._get_conn() as conn:
            conn.execute('UPDATE runs SET state=? WHERE id=?', (rec.CANCELED, 'run'))
            conn.commit()

    # The window.

    def test_projects_is_first_in_the_header_and_chats_in_view_at_the_start(self):
        self.put(name='Heron')
        self.context.directory.load()
        window, _tab = self.window()
        pages = window.section_stack.get_pages()
        self.assertEqual([pages.get_item(n).get_name() for n in range(pages.get_n_items())],
                         ['projects', 'chats', 'decisions', 'images', 'agents', 'knowledge'])
        self.assertEqual(window.section_stack.get_visible_child_name(), 'chats')
        self.assertEqual(self.listed(window.projects_view), (['Heron'], []))
        self.assertFalse(window.projects_view.page.still())  # nothing is read of a page that is not shown

    def test_a_narrow_window_shows_the_list_and_the_page_one_at_a_time(self):
        long = 'x' * 100
        project = self.put(name=long, folder=self.folder('main'), folders=[self.folder('y' * 200)])
        self.put(name='Archived one', archived=True)
        add_collection(self.storage.db, 'z' * 90)
        add_collection(self.storage.db, 'Manuals')
        self.put(id=project, collectionIds=['z' * 90])
        self.stored('one', project, 5, pinned=True, title=long)
        window, view = self.section((360, 800))
        pump_until(lambda: view.split.get_collapsed() and view.sidebar.get_mapped() and window.get_width() <= 400, timeout=WAIT)
        self.assertFalse(view.split.get_show_content())
        self.assertLessEqual(window.get_content().measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)
        view.sidebar.emit('activated', view.items[project].get_index())
        pump_until(lambda: view.page.edit_button.get_mapped() and view.bar.get_mapped()
                   and view.page.knowledge.get_mapped(), timeout=WAIT)
        self.settle(view)
        self.assertLessEqual(window.get_content().measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)
        self.assertTrue(view.split.activate_action('navigation.pop', None))
        pump_until(lambda: not view.split.get_show_content() and view.sidebar.get_mapped(), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
