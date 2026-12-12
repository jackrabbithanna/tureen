"""Every history category remains reachable, searchable, and independently sized."""
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from gi.repository import Gtk, Gdk
from src.app_context import AppContext
from src.history import CATEGORIES
from src.widgets.history_sidebar import ICONS
import test_ui
from test_ui import pump_until
import store_reads
import window_modes


def seed(storage, count=9):
    # Every session and draft is the run store's. Pinned ones are chats.
    with storage.db._get_conn() as conn:
        for key in CATEGORIES[1:]:
            for index in range(count):
                id = f'{key}-{index}'
                title = ('Solar ' if index < 7 else 'Lunar ') + id
                kind = 'chat' if key == 'pinned' else key
                stamp = index + (10000 if key == 'chat' else 0)
                conn.execute('''INSERT INTO sessions(id,kind,title,created_at,updated_at,is_pinned) VALUES (?,?,?,?,?,?)''',
                             (id, kind, title, index, stamp, int(key == 'pinned')))
                conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (id, title))
        conn.commit()
    for index in range(count):
        store_reads.keep_draft(storage.db.runs, dict(id=f'draft-{index}', mode='chat', text=('Solar ' if index < 7 else 'Lunar ') + str(index),
                                        settings={}, targets=[], revision=1))


class SidebarStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name)
        self.storage = self.context.storage
        seed(self.storage)

    def tearDown(self):
        self.storage.writer.flush().result(4)
        self.context.shutdown()
        self.context.services.shutdown()
        self.context.knowledge.shutdown()
        self.temp.cleanup()

    def test_each_category_gets_its_own_limit_and_full_expansion(self):
        collapsed = store_reads.sidebar_snapshot(self.storage)['groups']
        self.assertEqual({key: len(rows) for key, rows in collapsed.items()}, dict.fromkeys(CATEGORIES, 6))
        expanded = store_reads.sidebar_snapshot(self.storage, expanded={'comparison'})['groups']
        self.assertEqual(len(expanded['comparison']), 9)
        self.assertEqual(len(expanded['chat']), 6)
        self.assertEqual([r['id'] for r in expanded['comparison']], [f'comparison-{i}' for i in range(8, -1, -1)])
        self.assertNotIn('options', expanded['comparison'][0])

    def test_filtering_precedes_limits_and_includes_every_category(self):
        result = store_reads.sidebar_snapshot(self.storage, 'solar')['groups']
        self.assertEqual(set(result), set(CATEGORIES))
        self.assertTrue(all(len(rows) == 6 for rows in result.values()))
        self.assertTrue(all('Solar' in r['title'] for rows in result.values() for r in rows))
        result = store_reads.sidebar_snapshot(self.storage, 'lunar')['groups']
        self.assertTrue(all(len(rows) == 2 for rows in result.values()))

    def test_searches_message_bodies_and_full_draft_text_with_literal_prefixes(self):
        with self.storage.db._get_conn() as conn:
            conn.execute('INSERT INTO message_search(session_id,message_uid,content) VALUES (?,?,?)',
                         ('chat-1', 'body-match', 'Distinctive aardvark result'))
            conn.commit()
        store_reads.keep_draft(self.storage.db.runs, dict(id='long', mode='chat', text='Opening text ' * 40 + 'AARDVARK', settings={}, targets=[], revision=1))
        result = store_reads.sidebar_snapshot(self.storage, 'aardv')['groups']
        self.assertEqual(result['chat'][0]['match_uid'], 'body-match')
        self.assertIn('aardvark', result['chat'][0]['snippet'])
        self.assertEqual([r['id'] for r in result['drafts']], ['long'])
        self.assertFalse(any(store_reads.sidebar_snapshot(self.storage, '"aardv" OR --')['groups'].values()))
        self.assertFalse(any(store_reads.sidebar_snapshot(self.storage, '%')['groups'].values()))

    def test_completions_cover_hidden_titles_without_loading_full_messages(self):
        self.storage.db.runs.rename_session('chat-1', 'Unique autocomplete title')
        self.storage.db.runs.rename_session('chat-0', 'Unique autocomplete title')
        result = store_reads.sidebar_snapshot(self.storage, 'uniq')
        self.assertEqual([r['title'] for r in result['suggestions']], ['Unique autocomplete title'])
        self.assertLessEqual(len(store_reads.sidebar_snapshot(self.storage, 'solar')['suggestions']), 8)
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, '')['suggestions'], [])

    def test_a_draft_without_text_is_named_by_its_questions(self):
        def save(draft):
            store_reads.keep_draft(self.storage.db.runs, draft)
        save(dict(id='asked', mode='decision', text=' ', revision=1, targets=[],
                  settings=dict(questions={'billing': {'type': 'noul'}, 'tone': {'type': 'choice'}})))
        save(dict(id='stated', mode='decision', text='A state', revision=1, targets=[],
                  settings=dict(questions={'billing': {'type': 'noul'}})))
        titles = {row['id']: row['title'] for row in store_reads.sidebar_snapshot(self.storage, expanded={'drafts'})['groups']['drafts']}
        self.assertEqual((titles['asked'], titles['stated'], titles['draft-0']), ('billing, tone', 'A state', 'Solar 0'))

    def test_a_section_lists_only_its_own_kinds_pins_drafts_and_suggestions(self):
        store_reads.keep_draft(self.storage.db.runs, dict(id='decision-draft', mode='decision', text='Solar decision draft', settings={},
                                             targets=[], revision=1))
        store_reads.update_chat_pinned(self.storage, 'decision-0', True).result(4)
        result = store_reads.sidebar_snapshot(self.storage, 'solar', (), ('decision',), ('decision',))
        self.assertEqual(set(result['groups']), {'drafts', 'pinned', 'decision'})
        self.assertEqual([r['id'] for r in result['groups']['pinned']], ['decision-0'])
        self.assertEqual([r['id'] for r in result['groups']['drafts']], ['decision-draft'])
        self.assertTrue(all(r['id'].startswith('decision') for r in result['groups']['decision']))
        self.assertTrue(result['suggestions'])
        self.assertTrue(all(s['kind'] in ('decision', 'drafts') for s in result['suggestions']))
        chats = store_reads.sidebar_snapshot(self.storage, '', (), ('chat', 'comparison', 'conversation'), ('chat',))
        self.assertNotIn('decision-0', [r['id'] for r in chats['groups']['pinned']])
        self.assertNotIn('decision-draft', [r['id'] for r in chats['groups']['drafts']])

    def test_the_sessions_of_a_kind_are_named_by_the_engine_s_kind(self):
        from src.history import sessions_of
        self.assertEqual(sorted(sessions_of(self.storage.db.connections, 'chat')),
                         sorted([f'chat-{i}' for i in range(9)] + [f'pinned-{i}' for i in range(9)]))
        self.assertEqual(len(sessions_of(self.storage.db.connections, 'conversation')), 9)
        self.assertEqual(sessions_of(self.storage.db.connections, 'generate'), [])

    def test_a_single_response_s_session_is_never_listed_found_completed_pinned_cleared_or_exported(self):
        runs = self.storage.db.runs
        runs.create_session('single', 'generate', 'Solar single response')
        with self.storage.db._get_conn() as conn:
            conn.execute('INSERT INTO message_search(session_id,message_uid,content) VALUES (?,?,?)',
                         ('single', 'single-body', 'Distinctive aardvark answer'))
            conn.commit()
        store_reads.keep_draft(runs, dict(id='single-draft', mode='generate', text='Solar draft of one response', settings={},
                             targets=[], revision=1))
        listed = [row['id'] for rows in store_reads.sidebar_snapshot(self.storage, expanded=set(CATEGORIES))['groups'].values()
                  for row in rows]
        self.assertNotIn('single', listed)
        self.assertIn('single-draft', listed)
        found = store_reads.sidebar_snapshot(self.storage, 'aardv')['groups']
        self.assertEqual([row['id'] for rows in found.values() for row in rows], [])
        self.assertNotIn('Solar single response', [s['title'] for s in store_reads.sidebar_snapshot(self.storage, 'solar single')['suggestions']])
        # Asked for by name, it is still not listed.
        asked = store_reads.sidebar_snapshot(self.storage, '', set(CATEGORIES), ('generate', 'chat'), ('generate',))['groups']
        self.assertEqual(set(asked), {'drafts', 'pinned', 'chat'})
        self.assertEqual([row['id'] for row in asked['drafts']], ['single-draft'])
        self.assertFalse(store_reads.update_chat_pinned(self.storage, 'single', True).result(4))
        self.assertEqual(runs.get_session('single')['is_pinned'], 0)
        self.assertNotIn('single', store_reads.listed_sessions(self.storage).result(4))
        self.assertIsNone(store_reads.get_chat(self.storage, 'single'))
        self.assertIsNone(store_reads.conversation_page(self.storage, 'single'))
        self.assertIsNone(store_reads.export_snapshot(self.storage, 'single'))
        self.assertIsNotNone(store_reads.export_snapshot(self.storage, 'chat-1'))

    def test_draft_search_is_case_and_accent_insensitive(self):
        store_reads.keep_draft(self.storage.db.runs, dict(id='accent', mode='chat', text='Café Überprüfung', settings={}, targets=[], revision=1))
        self.assertEqual([r['id'] for r in store_reads.sidebar_snapshot(self.storage, 'CAFE uber')['groups']['drafts']], ['accent'])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SidebarUITests(unittest.TestCase):
    setUp = test_ui.UITests.setUp
    tearDown = test_ui.UITests.tearDown
    make_window = test_ui.UITests.make_window

    def sidebar(self, count=9):
        window, first = self.make_window()
        def settled():
            return not any(section.history.pending for section in window.sections.values())
        pump_until(lambda: store_reads.settled(self.storage) and settled())
        seed(self.storage, count)
        window.load_history_sidebar()
        pump_until(settled)
        return window, first

    @staticmethod
    def history(window, key):
        """The sidebar that lists a group: decisions, images and agent runs have their own sections."""
        return window.sections[{'decision': 'decisions', 'image': 'images', 'agent': 'agents'}.get(key, 'chats')].history

    def rows(self, window, key):
        history = self.history(window, key)
        source = history.draft_rows if key == 'drafts' else history.chat_rows
        return sorted((r for r in source.values() if r.get_section() == history.sections[key]),
                      key=lambda r: r.get_section_index())

    def query(self, window, text):
        window.history_search.set_text(text)
        pump_until(lambda: not window.history.pending and window.history._suggestion_query == text)

    def test_decisions_have_their_own_section_title_and_icon(self):
        window, _ = self.sidebar()
        self.assertIn('decision', CATEGORIES)
        section = window.recent_decisions_section
        self.assertIs(section, window.sections['decisions'].history.sections['decision'])
        self.assertEqual(section.get_title(), 'Recent decisions')
        rows = self.rows(window, 'decision')
        self.assertEqual([row.chat_id for row in rows], [f'decision-{index}' for index in range(8, 3, -1)])
        self.assertEqual({row.get_icon_name() for row in rows}, {ICONS['decision']})
        self.assertEqual(ICONS['decision'], 'tureen-decision-symbolic')
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        self.assertTrue(theme.has_icon(ICONS['decision']))
        self.assertEqual(window.sections['decisions'].history.footers['decision'].get_tooltip(),
                         'Recent decisions · Show more')

    def test_images_have_their_own_section_title_and_icon(self):
        window, _ = self.sidebar()
        self.assertIn('image', CATEGORIES)
        section = window.recent_images_section
        self.assertIs(section, window.sections['images'].history.sections['image'])
        self.assertEqual(section.get_title(), 'Recent images')
        rows = self.rows(window, 'image')
        self.assertEqual([row.chat_id for row in rows], [f'image-{index}' for index in range(8, 3, -1)])
        self.assertEqual({row.get_icon_name() for row in rows}, {ICONS['image']})
        self.assertEqual(ICONS['image'], 'tureen-image-symbolic')
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        self.assertTrue(theme.has_icon(ICONS['image']))
        self.assertEqual(window.sections['images'].history.footers['image'].get_tooltip(), 'Recent images · Show more')

    def test_decisions_and_images_have_their_own_sections_sidebars_and_tabs(self):
        window, first = self.sidebar()
        names = [page.get_name() for page in window.section_stack.get_pages()]
        self.assertEqual(names, ['chats', 'decisions', 'images', 'agents', 'knowledge'])
        self.assertEqual([window.section_stack.get_page(window.sections[n].split_view).get_title() for n in names[:4]],
                         ['Chats', 'Decisions', 'Images', 'Agents'])
        self.assertEqual(window.history.categories, ('drafts', 'pinned', 'chat', 'comparison', 'conversation'))
        self.assertEqual(window.sections['decisions'].history.categories, ('drafts', 'pinned', 'decision'))
        self.assertEqual(window.sections['images'].history.categories, ('drafts', 'pinned', 'image'))
        self.assertEqual(window.sections['agents'].history.categories, ('drafts', 'pinned', 'agent'))
        # A pinned decision moves to the decisions sidebar's own Pinned group.
        item = self.rows(window, 'decision')[0]
        window.pin_chat(item.chat_id)
        decisions = window.sections['decisions'].history
        pump_until(lambda: store_reads.settled(self.storage) and item.get_section() == decisions.sections['pinned']
                   and not decisions.pending and not window.history.pending)
        self.assertNotIn(item.chat_id, window.history.chat_rows)
        # New tabs open in their own section, which is then shown.
        decision = window.new_decision_tab()
        self.assertEqual(window.section_stack.get_visible_child_name(), 'decisions')
        self.assertEqual(window.sections['decisions'].tabs(), [decision])
        image = window.new_image_tab()
        self.assertEqual(window.section_stack.get_visible_child_name(), 'images')
        self.assertEqual(window.sections['images'].tabs(), [image])
        self.assertEqual(window.sections['chats'].tabs(), [first])
        self.assertEqual(window.tabs(), [first, decision, image])
        # Close Tab acts on the section shown; a section with no tab says so and offers a new one.
        window.close_selected_tab()
        pump_until(lambda: not window.sections['images'].tabs())
        self.assertEqual(window.sections['images'].content.get_visible_child_name(), 'empty')
        self.assertEqual(window.tabs(), [first, decision])
        window.select_tab(decision)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'decisions')
        window.close_tab(decision)
        pump_until(lambda: not window.sections['decisions'].tabs())

    def test_a_session_opened_from_a_sidebar_shows_in_its_own_section(self):
        window, first = self.sidebar()
        window.section_stack.set_visible_child_name('images')
        item = self.rows(window, 'image')[0]
        window._open_history_item(item)
        pump_until(lambda: window.sections['images'].tabs())
        tab = window.sections['images'].tabs()[0]
        self.assertEqual((tab.mode, tab.strategy.chat_id), ('image', item.chat_id))
        self.assertEqual(window.section_stack.get_visible_child_name(), 'images')
        window.section_stack.set_visible_child_name('chats')
        window._open_history_item(item)
        pump_until(lambda: window.section_stack.get_visible_child_name() == 'images')
        self.assertEqual(window.sections['images'].tabs(), [tab])
        window.close_tab(tab)
        pump_until(lambda: not window.sections['images'].tabs())

    def test_five_rows_and_footer_in_each_section(self):
        window, _ = self.sidebar()
        for key in ICONS:  # each category the window draws
            history = self.history(window, key)
            self.assertEqual(len(self.rows(window, key)), 5)
            footer = history.footers[key]
            self.assertEqual(footer.get_title(), 'Show more')
            self.assertEqual(footer.get_section_index(), 5)
            history.sidebar.emit('setup-menu', footer)
            self.assertEqual(history.sidebar.get_menu_model().get_n_items(), 0)

    def test_show_more_reveals_full_list_beyond_old_global_page_and_show_less_returns_five(self):
        window, _ = self.sidebar(count=121)
        footer = window.history.footers['comparison']
        window.history_sidebar.emit('activated', footer.get_index())
        pump_until(lambda: not window.history.pending)
        self.assertEqual(len(self.rows(window, 'comparison')), 121)
        self.assertEqual(footer.get_title(), 'Show less')
        self.assertEqual(footer.get_section_index(), 121)
        self.assertEqual(len(self.rows(window, 'chat')), 5)
        window.history_sidebar.emit('activated', footer.get_index())
        pump_until(lambda: not window.history.pending)
        self.assertEqual(len(self.rows(window, 'comparison')), 5)
        self.assertEqual(footer.get_section_index(), 5)

    def test_live_filter_preserves_categories_and_restores_browse_expansion(self):
        window, _ = self.sidebar()
        window.history.toggle('comparison')
        pump_until(lambda: not window.history.pending)
        self.query(window, 'solar')
        for key in window.history.categories:
            self.assertEqual(len(self.rows(window, key)), 5)
            self.assertTrue(all('Solar' in r.get_title() for r in self.rows(window, key)))
        window.history.toggle('drafts')
        pump_until(lambda: not window.history.pending)
        self.assertEqual(len(self.rows(window, 'drafts')), 7)
        self.query(window, 'lunar')
        self.assertTrue(all(len(self.rows(window, key)) == 2 for key in window.history.categories))
        self.assertTrue(all(footer.get_section() is None for footer in window.history.footers.values()))
        self.query(window, '')
        self.assertEqual(len(self.rows(window, 'comparison')), 9)
        self.assertEqual(len(self.rows(window, 'drafts')), 5)

    def test_empty_results_and_stale_search_delivery(self):
        window, _ = self.sidebar()
        original = self.runtime.engine.sessions_overview
        entered, release = threading.Event(), threading.Event()
        def delayed(params):
            result = original(params)
            if params.get('query') == 'solar':
                entered.set()
                release.wait(3)
            return result
        with patch.object(self.runtime.engine, 'sessions_overview', side_effect=delayed):
            window.history_search.set_text('solar')
            pump_until(entered.is_set)
            self.query(window, 'lunar')
            release.set()
            pump_until(lambda: self.context.services.idle)
            self.assertTrue(all('Lunar' in r.get_title() for r in window.history.chat_rows.values()))
        self.query(window, 'nonexistent keyword')
        self.assertEqual(window.history.chat_rows, {})
        self.assertEqual(window.history.draft_rows, {})
        self.assertEqual(window.history.placeholder.get_title(), 'No matching conversations')

    def test_keyboard_completion_fills_filter_without_opening_conversations(self):
        window, _ = self.sidebar()
        window.present()
        window.split_view.set_show_sidebar(True)
        pump_until(lambda: window.history_search.get_mapped())
        window.history_search.grab_focus()
        self.query(window, 'solar')
        pump_until(lambda: window.history.popover.get_visible())
        count = window.tab_view.get_n_pages()
        history = window.history
        self.assertTrue(history._key_pressed(None, Gdk.KEY_Down, 0, Gdk.ModifierType(0)))
        title = history.suggestion_list.get_selected_row().title
        self.assertTrue(history._key_pressed(None, Gdk.KEY_Return, 0, Gdk.ModifierType(0)))
        pump_until(lambda: not history.pending)
        self.assertEqual(window.history_search.get_text(), title)
        self.assertEqual(window.tab_view.get_n_pages(), count)
        self.assertFalse(history.popover.get_visible())

    def test_rapid_changes_coalesce_reads_and_only_apply_the_latest_filter(self):
        window, _ = self.sidebar()
        jobs = []
        with patch.object(self.context.services.control, 'submit', side_effect=jobs.append):
            for query in ('solar', 'lunar', 'pinned', 'chat', 'comparison'):
                window.history_search.set_text(query)
                window.history.reload()
            self.assertEqual(len(jobs), 2)
            jobs[0]()
            pump_until(lambda: len(jobs) == 3)
            jobs[1]()
            jobs[2]()
            pump_until(lambda: not window.history.pending)
        self.assertEqual(len(jobs), 3)
        self.assertEqual(window.history._inflight, 0)
        self.assertEqual(len(window.history.chat_rows), 5)
        self.assertTrue(all(row.get_section() == window.recent_comparisons_section
                            for row in window.history.chat_rows.values()))

    def test_pin_moves_rows_and_preserves_category_limits_and_menus(self):
        window, _ = self.sidebar()
        item = self.rows(window, 'comparison')[0]
        window.pin_chat(item.chat_id)
        pump_until(lambda: store_reads.settled(self.storage) and item.get_section() == window.pinned_section and not window.history.pending)
        self.assertEqual(item.get_icon_name(), ICONS['pinned'])
        self.assertEqual(len(self.rows(window, 'comparison')), 5)
        self.assertEqual(len(self.rows(window, 'pinned')), 5)
        window.history_sidebar.emit('setup-menu', item)
        self.assertEqual(window.history_sidebar.get_menu_model().get_item_attribute_value(0, 'label', None).get_string(), 'Unpin Chat')
        window.pin_chat(item.chat_id)
        pump_until(lambda: store_reads.settled(self.storage) and item.get_section() == window.recent_comparisons_section and not window.history.pending)
        self.assertEqual(item.get_icon_name(), ICONS['comparison'])

    def test_clear_history_deletes_the_sessions_there_were_when_it_was_confirmed(self):
        window, _ = self.sidebar(count=2)
        runs = self.storage.db.runs
        runs.create_session('single', 'generate', 'A single response, its tab open')
        # A session made before the confirmation existed then; one made after it did not, though it is stored
        # before the clear reads what there is (the writer is held until then).
        gate = threading.Event()
        self.storage.submit(gate.wait, 5)
        runs.create_session('before', 'chat', 'Made just before')
        presented = []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.activate_action('win.clear_history', None)  # the menu's Clear History
        dialog, = presented
        dialog.emit('response', 'delete')  # its Delete history button
        time.sleep(0.01)  # a later moment than the confirmation's, on any clock
        runs.create_session('after', 'chat', 'Made just after')
        gate.set()
        pump_until(lambda: runs.get_session('before') is None and runs.get_session('chat-0') is None, timeout=10)
        pump_until(lambda: self.context.services.idle and store_reads.settled(self.storage), timeout=10)
        with self.storage.db._get_conn() as conn:
            left = sorted(row[0] for row in conn.execute('SELECT id FROM sessions'))
        self.assertEqual(left, ['after', 'single'])

    def test_a_reload_after_the_window_s_workers_shut_down_submits_nothing(self):
        from src.lanes import WorkerPool
        window, _ = self.sidebar()
        shut = WorkerPool(1, 'Shut')
        shut.shutdown()
        with patch.object(window.context.services, 'control', shut):
            window.link._reload()  # as the notice's timeout would, at the window's teardown
            for section in window.sections.values():
                section.history.reload()
            self.assertFalse(any(section.history._inflight for section in window.sections.values()))

    def test_each_category_has_a_unique_bundled_icon(self):
        window, _ = self.sidebar()
        self.assertEqual(len(set(ICONS.values())), 8)
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        for key, name in ICONS.items():
            self.assertEqual(self.rows(window, key)[0].get_icon_name(), name)
            for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
                icon = theme.lookup_icon(name, None, 16, 1, direction, Gtk.IconLookupFlags.FORCE_SYMBOLIC)
                self.assertIn('/io/github/jackrabbithanna/Tureen/icons/', icon.get_file().get_uri())

# The tests run again with no database connection (`window_modes`): the window's calls over a socket, the store
# guarded. Those of history, drafts, artifacts and sessions; `test_window_modes` holds the tables to the tests.
NO_DATABASE = {'SidebarUITests': window_modes.ALL}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)
