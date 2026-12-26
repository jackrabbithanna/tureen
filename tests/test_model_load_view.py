"""A model loaded and unloaded in the model manager, on an LM Studio host (WP-355), over the socket and a scripted server
(`test_model_load.Studio`): the page of what is loaded, with a row for each copy; the row In Memory on a model's page,
with Load, Reload and what is said of each; a load left and found again; and nothing to press on an old server."""
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

import test_ui
from provider_fixture import provider_patch
from src.model_manager import ModelDetailsView, ModelManagerDialog
from test_model_load import DEFAULT, GEMMA, MOST, OTHER, TOO_LARGE, TOO_OLD, Served
from test_ui import pump_until

LOADING = 'This can take minutes. The load goes on if you close this page.'
HOST_SIZE = 'Load uses the host’s own context size.'


def rows(manager):
    """The page of what is loaded: each row's title, subtitle, its button's label and whether it can be pressed."""
    return [(row.get_title(), row.get_subtitle(), button.get_label(), button.get_sensitive())
            for row, _host, _model, button, _busy in manager._running_rows]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class LoadTests(Served, unittest.TestCase):
    tearDown = test_ui.UITests.tearDown

    def setUp(self):
        test_ui.UITests.setUp(self)
        self.serve_studio()
        self.host = self.storage.save_host('Studio', self.studio.url, True, provider='lmstudio')
        self.context.directory.load()
        self.models = self.context.services.models

    def give(self, size):
        self.storage.db.settings.set_model_setting(self.host['id'], GEMMA, 'context_size', size)

    def manager(self, page='installed'):
        window = Adw.Window(content=Gtk.Box())
        window.present()
        manager = ModelManagerDialog(self.context)
        manager.present(window)
        self.windows.append(window)
        self.addCleanup(manager.force_close)
        manager.model_stack.set_visible_child_name(page)
        return manager

    def page(self, manager, name=GEMMA):
        """The page of the model `name`, once its row has been read."""
        views, present = [], ModelDetailsView.present
        with patch.object(ModelDetailsView, 'present', lambda view, parent: (views.append(view), present(view, parent))):
            manager.on_model_info_clicked(None, {'name': name})
        view, = views
        self.addCleanup(view.force_close)
        pump_until(lambda: view.load.get_visible() and not view.load.spinner.get_visible() or view.load.loading)
        return view

    def said(self, view):
        load = view.load
        return load.row.get_title(), load.row.get_subtitle(), load.button.get_label() if load.button.get_visible() else None

    def settled(self, view, title):
        pump_until(lambda: view.load.row.get_title() == title and self.context.services.idle)
        return self.said(view)

    def test_a_model_is_loaded_at_the_host_s_size_then_reloaded_at_the_one_given(self):
        manager = self.manager()
        view = self.page(manager)
        self.assertEqual((view.load.get_title(), self.said(view)), ('In Memory', ('Not loaded', HOST_SIZE, 'Load')))
        words = view.context_words.get_text()
        self.assertIn('Load loads the model at this size.', words)
        self.assertNotIn('does not load', words)
        view.load.button.emit('clicked')
        self.assertEqual(self.said(view), ('Loading…', LOADING, None))
        self.assertEqual(self.settled(view, 'Loaded'), ('Loaded', f'Context: {DEFAULT}', None))
        # What the host reports is read again with it.
        pump_until(lambda: f'The host reports {DEFAULT}.' in view.context_words.get_text())
        view.context_size.row.set_text('32768')
        view.context_size.row.emit('apply')
        self.assertEqual(self.settled(view, 'Loaded with another context size'), (
            'Loaded with another context size', f'It is loaded with {DEFAULT}, and you gave it 32768. Reload unloads it, '
            'for whoever else uses it on this server too, and loads it with 32768.', 'Reload'))
        self.assertEqual(len(self.studio.sent), 1)  # nothing is reloaded by the size alone
        view.load.button.emit('clicked')
        self.assertEqual(self.settled(view, 'Loaded'), ('Loaded', 'Context: 32768', None))
        self.assertEqual(([action for action, _body in self.studio.sent], self.studio.copies[GEMMA]),
                         (['load', 'unload', 'load'], [(GEMMA, 32768)]))
        pump_until(lambda: 'The host reports 32768.' in view.context_words.get_text())

    def test_the_size_given_is_named_and_one_over_the_most_offers_nothing(self):
        self.give(32768)
        manager = self.manager()
        self.assertEqual(self.said(self.page(manager)), (
            'Not loaded', 'Load uses the context size you gave this model: 32768.', 'Load'))
        self.give(MOST + 1)
        over = f'The context size you gave this model, {MOST + 1}, is more than the {MOST} it takes.'
        self.assertEqual(self.said(self.page(manager)), ('Not loaded', over, None))
        self.studio.copies[GEMMA] = [(GEMMA, 4096)]
        self.assertEqual(self.said(self.page(manager)), ('Loaded with another context size', over, None))
        self.assertEqual(self.studio.sent, [])

    def test_a_load_goes_on_when_the_page_and_the_manager_close_and_is_shown_when_opened_again(self):
        self.studio.free.clear()
        manager = self.manager()
        view = self.page(manager)
        view.load.button.emit('clicked')
        pump_until(lambda: bool(self.studio.sent))
        view.force_close()
        manager.force_close()
        pump_until(lambda: self.context.services.idle)
        self.assertTrue(self.models.loading)
        again = self.page(self.manager())
        self.assertEqual(self.said(again), ('Loading…', LOADING, None))
        self.studio.free.set()
        self.assertEqual(self.settled(again, 'Loaded'), ('Loaded', f'Context: {DEFAULT}', None))
        self.assertEqual(len(self.studio.sent), 1)

    def test_a_load_that_fails_says_the_server_s_words_and_can_be_asked_again(self):
        self.studio.refusal = (500, 'model_load_failed', TOO_LARGE)
        view = self.page(self.manager())
        view.load.button.emit('clicked')
        failed = ('Not loaded', f'Could not load the model: {TOO_LARGE}\n{HOST_SIZE}', 'Load')
        self.assertEqual(self.settled(view, 'Not loaded'), failed)
        # One at work in Tureen is refused by the engine, in its words.
        claim = self.models.claim(self.host, GEMMA)
        view.load.button.emit('clicked')
        pump_until(lambda: 'is using this model in Tureen' in view.load.row.get_subtitle()
                   and view.load.row.get_title() == 'Not loaded')
        claim.release()
        self.studio.refusal = None
        view.load.button.emit('clicked')
        self.assertEqual(self.settled(view, 'Loaded'), ('Loaded', f'Context: {DEFAULT}', None))

    def test_the_page_of_what_is_loaded_has_a_row_for_each_copy_and_unloads_the_one_pressed(self):
        self.studio.copies[GEMMA] = [(GEMMA, 4096), (GEMMA + ':2', 8192)]
        self.studio.copies[OTHER] = [(OTHER, 2048)]
        claim = self.models.claim(self.host, OTHER)
        manager = self.manager('running')
        self.assertTrue(manager.model_stack.get_page(manager.model_stack.get_child_by_name('running')).get_visible())
        self.assertFalse(manager.pull_button.get_visible())
        shown = [(GEMMA, 'Context: 4096', 'Unload', True), (GEMMA, f'Copy: {GEMMA}:2\nContext: 8192', 'Unload', True),
                 (OTHER, 'Context: 2048', 'Unload', False)]
        pump_until(lambda: rows(manager) == shown)
        manager._running_rows[1][3].emit('clicked')
        self.assertEqual([(label, pressed) for _title, _said, label, pressed in rows(manager)],
                         [('Unload', False), ('Unloading…', False), ('Unload', False)])
        pump_until(lambda: rows(manager) == [shown[0], shown[2]])
        self.assertEqual(self.studio.sent, [('unload', {'instance_id': GEMMA + ':2'})])
        claim.release()

    def test_an_old_server_has_nothing_to_press(self):
        self.studio.old = 404
        manager = self.manager('running')
        pump_until(lambda: TOO_OLD in manager.running_status.get_text())
        self.assertEqual(rows(manager), [])
        self.assertEqual(self.said(self.page(manager)), ('Not known', TOO_OLD, None))

    def test_ollama_s_pages_are_as_they_were(self):
        self.stack.enter_context(provider_patch('running', return_value=[{'name': 'test', 'context_length': 4096}]))
        ollama = next(host for host in self.storage.get_all_hosts() if host['id'] != self.host['id'])
        manager = self.manager('running')
        manager.host_dropdown.set_selected([host['id'] for host in manager.host_list].index(ollama['id']))
        manager.model_stack.set_visible_child_name('running')
        pump_until(lambda: len(rows(manager)) == 1)
        self.assertEqual(rows(manager), [('test', 'Memory: Unavailable · VRAM: Unavailable\nContext: 4096 · Expires: '
                                          'Unavailable', 'Unload', True)])
        views = []
        with patch.object(ModelDetailsView, 'present', lambda view, parent: views.append(view)):
            manager.on_model_info_clicked(None, {'name': 'test'})
        pump_until(lambda: self.context.services.idle)
        self.assertIsNone(views[0].load)
        views[0].force_close()


if __name__ == '__main__':
    unittest.main()
