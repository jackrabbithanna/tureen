"""What Is Sent, in an agent's tab's Instructions panel (step 23, WP-444), from a real window over a real engine: the last request
as it was sent and the next as it would be, the switch between them, those before the last, each part opened and its button
followed to where it is changed, a run from before they were kept, a last request whose instructions could not be kept (WP-448), what is said to be left out, a narrow panel and one from
right to left, a request sent while it is open, and the keyboard's focus in a row that goes. What the two calls give is in
`test_run_instructions`. Needs a display."""
import threading
import unittest
from gettext import gettext as _
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gtk

from src import run_words
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.run_instructions import KINDS
from src.run_words import when
from src.settings_policy import PLAN_FIRST
from src.settings_registry import DELEGATING_INSTRUCTIONS, OWN_INSTRUCTIONS, PLANNING_INSTRUCTIONS
from src.widgets import timeline as tl
from src.widgets.plan_question import plan_question
from src.widgets.project_parts import holds_focus
from src.widgets.what_is_sent import PARTS, TEXT_HEIGHT
from src.window_state import PANE_LEAST
from test_agent_view import WAIT, made
from test_chat_view import answer, calls, silent
from test_plan_page import plan_call
from test_run_instructions import refusing
from test_session_words import WordsCase
from test_ui import pump_until

NEXT = 'What the next run would begin with, under the settings as they are now.'
OLD = 'The instructions of this run were not kept.'
UNKNOWN = 'Made without asking the host for the model’s details. Refresh asks it.'
SKILLS_ASKED = 'A run asks before it offers this folder’s skills. They are not in this preview.'
LEFT_OUT = 'The tools’ definitions, the conversation and what tools gave back take context too. They are not shown here.'
NOTHING = 'No request was sent yet.'
UNAVAILABLE = 'Last request unavailable'
WORKED_UNKEPT = 'Sent to {model} on {time}, at work. Its instructions could not be stored.'
PLANNED_UNKEPT = 'Sent to {model} on {time}, while planning. Its instructions could not be stored.'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class WhatIsSentTests(WordsCase):
    def shown(self, tab):
        """What Is Sent, in view and read."""
        self.show_panel(tab, 'instructions')
        view = tab.what_is_sent
        self.read(view)
        return view

    def read(self, view, reads=0):
        pump_until(lambda: view.still() and view.reads > reads and view.head.get_text() != _('Loading…'), timeout=WAIT)

    def until(self, view, met):
        try:
            pump_until(lambda: view.still() and met(), timeout=WAIT)
        except AssertionError:
            self.fail(f'{view.head.get_text()} {list(view.rows)}')

    def run_again(self, tab, words='Go on.'):
        before = tab._newest().task_id
        self.begin(tab, words, answer('Done.'))
        pump_until(lambda: tab._newest().task_id != before, timeout=WAIT)
        self.settled(tab)

    def open_part(self, view, kind):
        row = view.rows[kind]
        row.set_expanded(True)
        pump_until(lambda: row.view is not None and row.view.get_parent().get_parent().get_mapped(), timeout=WAIT)
        return row

    @staticmethod
    def words(row):
        buffer = row.view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def answered(self, view, answer):
        """The view drawn from `answer`, whichever call it makes."""
        view.engine = Mock(run_instructions=Mock(return_value=answer))
        view._next_run = lambda: (0, lambda _ask: answer)
        reads = view.reads
        view.read()
        self.read(view, reads)

    @staticmethod
    def answer_of(*kinds, **more):
        return {'runId': 'r', 'number': 1, 'at': 1_800_000_000, 'phase': 'working', 'model': 'test', 'host': 'Local', 'earlier': [],
                'parts': [{'kind': kind, 'text': f'<b>{kind}</b> & more', 'tokens': 1234} for kind in kinds], **more}

    def test_a_tab_with_no_session_says_nothing_was_sent_and_previews_what_run_would_send(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        self.show_panel(tab, 'instructions')
        view = tab.what_is_sent
        self.assertEqual((view.head.get_text(), view.list.get_visible(), view.foot.get_visible()), (_(NOTHING), False, False))
        self.assertEqual(view.reads, 0)
        view.next.set_active(True)
        self.until(view, lambda: 'agent' in view.rows)
        self.assertEqual((view.head.get_text(), view.foot.get_text(), view.refresh.get_visible()), (_(NEXT), _(LEFT_OUT), True))
        tab.instructions.get_buffer().set_text('Be brief.')
        row = self.open_part(view, 'agent')
        self.until(view, lambda: self.words(row) == 'Be brief.')
        # Another setting it shows, written elsewhere: the notice of it alone has it made again.
        self.elsewhere(OWN_INSTRUCTIONS, 'Answer in British English.')
        self.until(view, lambda: 'own' in view.rows)
        self.assertIn('Answer in British English.', self.words(self.open_part(view, 'own')))
        self.assertIsNone(tab.strategy.chat_id)
        # And the run that is then sent began with it, byte for byte.
        parts = [(kind, each.part['text']) for kind, each in view.rows.items()]
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.settled(tab)
        self.assertEqual('\n\n'.join(text for _kind, text in parts), self.chat.call_args.args[2][0]['content']
                         if len(self.chat.call_args.args) > 2 else self.chat.call_args.kwargs['messages'][0]['content'])

    def test_a_request_sent_while_it_is_open_is_the_last_and_the_one_before_is_chosen_by_its_time(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.until(view, lambda: 'agent' in view.rows)
        first = view.engine.run_instructions({'contextId': tab.strategy.chat_id})
        self.assertEqual(view.head.get_text(), _('Sent to {model} since {time}, at work').format(model='test', time=when(first['at'])))
        self.assertFalse(view.earlier.get_visible())
        before = view.rows['agent'].part['text']
        tab.instructions.get_buffer().set_text('Now be brief.')
        pump_until(lambda: self.quiet(tab), timeout=WAIT)
        self.assertEqual(view.rows['agent'].part['text'], before)  # what was sent stays as it was
        row = self.open_part(view, 'agent')
        self.run_again(tab)
        self.until(view, lambda: self.words(row) == 'Now be brief.')
        self.assertIs(view.rows['agent'], row)
        self.assertTrue(row.get_expanded())
        self.assertTrue(view.earlier.get_visible())
        self.assertEqual([view.earlier.get_model().get_string(at) for at in range(view.earlier.get_model().get_n_items())],
                         [_('Last Request Sent'), _('Earlier: at work, {time}').format(time=when(first['at']))])
        view.earlier.set_selected(1)
        self.until(view, lambda: 'agent' in view.rows and self.words(view.rows['agent']) == before)
        # A further run leaves the one chosen in view, and lists the one it follows.
        self.run_again(tab, 'And again.')
        self.until(view, lambda: view.earlier.get_model().get_n_items() == 3)
        self.assertEqual((view.earlier.get_selected(), self.words(view.rows['agent'])), (2, before))
        view.earlier.set_selected(0)
        self.until(view, lambda: 'agent' in view.rows and self.words(view.rows['agent']) == 'Now be brief.')

    def test_a_run_that_plans_first_says_so_and_shows_the_planning_instructions(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        view = self.shown_next(tab)
        self.assertNotIn('planning', view.rows)
        tab.guards.plan_first.row.set_active(True)
        self.until(view, lambda: 'planning' in view.rows)
        self.assertLess(list(view.rows).index('planning'), list(view.rows).index('agent'))
        self.assertIn(PLAN_FIRST, tab.guards.own_overrides)

    def shown_next(self, tab):
        self.show_panel(tab, 'instructions')
        view = tab.what_is_sent
        view.next.set_active(True)
        self.until(view, lambda: 'rules' in view.rows)
        return view

    def test_each_part_opens_at_its_words_as_they_are_and_leads_to_where_it_is_changed(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.answered(view, self.answer_of(*KINDS, phase='planning'))
        self.assertEqual(view.head.get_text(), _('Sent to {model} since {time}, while planning').format(model='test', time=when(1_800_000_000)))
        self.assertEqual((list(view.rows), set(PARTS)), (list(KINDS), set(KINDS)))
        self.assertEqual([row.get_title() for row in view.rows.values()], [PARTS[kind][0]() for kind in KINDS])
        tab.project.put('p')
        for kind, row in view.rows.items():
            with self.subTest(kind=kind):
                self.assertTrue(row.get_subtitle().endswith(_('about {n} tokens').format(n='1,234')))
                self.assertFalse(row.get_use_markup())
                self.open_part(view, kind)
                self.assertEqual(self.words(row), f'<b>{kind}</b> & more')
                self.assertEqual((row.view.get_editable(), row.view.get_monospace()), (False, True))
        self.assertIsNone(view.rows['rules'].lead)
        granted = {'id': 'f', 'path': '/work'}
        with patch.object(window, 'show_own_instructions') as own, patch.object(window, 'show_folder') as folder, \
                patch.object(window, 'show_skill_manager') as skills, patch.object(window, 'open_project') as project, \
                patch.object(tab.folders, 'holder', return_value=granted):
            view.read()
            self.until(view, lambda: view.rows['folder'].lead.get_visible())
            for kind, told in (('folder', folder), ('agentsFile', folder), ('own', own), ('project', project),
                               ('collections', project), ('plans', project), ('skills', skills)):
                with self.subTest(kind=kind):
                    self.click(view.rows[kind].lead)
                    told.assert_called_once_with(*{folder: ['f'], project: ['p']}.get(told, []))
                    told.reset_mock()
        for kind, panel in (('roles', 'models'), ('notes', 'memory'), ('servers', 'tools')):
            with self.subTest(kind=kind):
                self.click(view.rows[kind].lead)
                self.assertEqual(tab.side.chosen, panel)
                self.show_panel(tab, 'instructions')
        for kind, field in (('subagents', tab.guards.words[DELEGATING_INSTRUCTIONS].field),
                            ('planning', tab.guards.words[PLANNING_INSTRUCTIONS].field), ('agent', tab.instructions)):
            with self.subTest(kind=kind):
                self.click(view.rows[kind].lead)
                pump_until(lambda: holds_focus(field), timeout=WAIT)
        window.set_focus(None)
        tab.project.put(None)
        self.until(view, lambda: view.read() or True)
        self.until(view, lambda: not view.rows['project'].lead.get_visible())  # nowhere to go

    def test_a_file_a_run_asks_about_first_a_run_that_would_not_begin_and_an_old_run_say_so(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.answered(view, {'runId': 'r', 'kept': False, 'earlier': []})
        self.assertEqual((view.head.get_text(), view.list.get_visible(), view.foot.get_visible()), (_(OLD), False, False))
        preview = self.answer_of('rules', 'agentsFile')
        preview['parts'][1].update(text='', tokens=0, asksFirst=True)
        view.next.set_active(True)
        self.answered(view, preview)
        row = self.open_part_asked(view)
        self.assertEqual(row.get_subtitle(), _('A run asks before it reads this file.'))
        self.assertFalse(row.frame.get_visible())
        # What else a preview says of itself: over the parts, and in the part of skills.
        asked = self.answer_of('rules', 'skills', asks='Use <b>one</b>?', unknown=True)
        asked['parts'][1]['asksFirst'] = True
        self.answered(view, asked)
        self.assertEqual(view.notes.get_text(), '\n'.join((_('A run asks before it begins: {0}').format('Use <b>one</b>?'), _(UNKNOWN))))
        self.assertTrue(view.notes.get_visible())
        self.assertEqual(view.rows['skills'].get_subtitle().split('\n')[1:], [_(SKILLS_ASKED)])
        asked['parts'][1].update(text='', tokens=0)
        self.answered(view, asked)
        self.assertEqual(view.rows['skills'].get_subtitle(), _(SKILLS_ASKED))
        self.answered(view, {'refused': 'No <host> configured.'})
        self.assertFalse(view.notes.get_visible())
        self.assertEqual((view.head.get_text(), view.rows), (_('A run would not begin now: {0}').format('No <host> configured.'), {}))

    def test_the_instructions_of_the_work_that_could_not_be_stored_are_unavailable_and_the_planning_s_are_an_earlier_one(self):
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        self.begin(tab, 'Count.', calls(plan_call(('Count', 'in_progress'))), answer('The plan: count.'), answer('Counted.'))
        pump_until(lambda: any(plan_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        self.settled(tab)
        view = self.shown(tab)
        self.until(view, lambda: 'planning' in view.rows)
        session = tab.strategy.chat_id
        first = view.engine.run_instructions({'contextId': session})
        window.set_focus(self.open_part(view, 'planning').view)
        with refusing(self.storage.db, "NEW.phase='working'"), self.assertLogs('src.agent.loop', 'ERROR'):
            row = next(row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields))
            card = self.widget(tab, row).planned
            pump_until(lambda: card.buttons[0].get_mapped() and card.buttons[0].get_sensitive(), timeout=WAIT)
            card.buttons[0].emit('clicked')
            self.reach(tab, rec.COMPLETED)
        # The panel, in view all along, finds it by itself.
        self.until(view, lambda: view.head.get_text() == _(UNAVAILABLE))
        failed = view.engine.run_instructions({'contextId': session})['failed']
        self.assertEqual((view.notes.get_text(), view.notes.get_visible()),
                         (_(WORKED_UNKEPT).format(model='test', time=when(failed['at'])), True))
        self.assertEqual((view.rows, view.list.get_visible(), view.foot.get_visible()), ({}, False, False))
        self.assertTrue(holds_focus(view.last))
        listed = view.earlier.get_model()
        self.assertEqual([listed.get_string(at) for at in range(listed.get_n_items())],
                         [_('Last Request Sent'), _('Earlier: planning, {time}').format(time=when(first['at']))])
        self.assertFalse([row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.INSTRUCTIONS_NOT_KEPT])
        view.earlier.set_selected(1)
        self.until(view, lambda: 'planning' in view.rows)
        self.assertEqual((view.head.get_text(), view.notes.get_visible()),
                         (_('Sent to {model} since {time}, while planning').format(model='test', time=when(first['at'])), False))
        view.earlier.set_selected(0)
        self.until(view, lambda: view.head.get_text() == _(UNAVAILABLE))
        # The next request's are stored: they are the last again.
        self.settled(tab)
        self.run_again(tab)
        self.until(view, lambda: 'agent' in view.rows)
        self.assertFalse(view.notes.get_visible())
        self.assertNotIn('planning', view.rows)

    def test_a_request_unavailable_is_told_from_a_run_whose_instructions_were_not_kept(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        failed = {'runId': 'r', 'turn': 1, 'at': 1_800_000_000, 'phase': 'planning', 'model': 'a<b>', 'host': 'Local'}
        self.answered(view, {'failed': failed, 'earlier': []})
        self.assertEqual((view.head.get_text(), view.notes.get_text()),
                         (_(UNAVAILABLE), _(PLANNED_UNKEPT).format(model='a<b>', time=when(1_800_000_000))))
        self.assertFalse(view.earlier.get_visible() or view.list.get_visible())
        self.assertLessEqual(view.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST - 24)
        self.answered(view, {'runId': 'r', 'kept': False, 'earlier': []})
        self.assertEqual((view.head.get_text(), view.notes.get_visible()), (_(OLD), False))

    def open_part_asked(self, view):
        row = view.rows['agentsFile']
        row.set_expanded(True)
        self.assertIsNotNone(row.view)
        return row

    def test_a_long_part_scrolls_in_a_narrow_panel_in_either_direction(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        long = self.answer_of(*KINDS, earlier=[{'runId': 'q', 'number': 1, 'at': 1_700_000_000, 'phase': 'planning', 'model': 'test'}])
        long['parts'][-1]['text'] = 'w' * 5000 + '\nשלום\n' * 2000
        self.answered(view, long)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            with self.subTest(direction=direction):
                Gtk.Widget.set_default_direction(direction)
                self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
                view.set_direction(direction)
                row = self.open_part(view, 'agent')
                self.assertEqual(self.words(row), long['parts'][-1]['text'])
                least = view.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                self.assertLessEqual(least, PANE_LEAST - 24)
                self.assertLessEqual(row.frame.measure(Gtk.Orientation.VERTICAL, PANE_LEAST).natural, TEXT_HEIGHT + 24)
        self.assertEqual(view.earlier.get_model().get_string(1), _('Earlier: planning, {time}').format(time=when(1_700_000_000)))

    def test_the_focus_in_a_part_that_goes_is_on_the_views_button_and_in_one_that_stays_stays(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.answered(view, self.answer_of('rules', 'own', 'agent'))
        row = self.open_part(view, 'own')
        window.set_focus(row.view)
        self.answered(view, self.answer_of('rules', 'own', 'notes', 'agent'))
        self.assertIs(window.get_focus(), row.view)
        self.assertEqual([view.list.get_row_at_index(at).kind for at in range(4)], ['rules', 'own', 'notes', 'agent'])
        self.answered(view, self.answer_of('rules', 'agent'))
        self.assertTrue(holds_focus(view.last))
        self.assertIsNone(row.get_parent())

    def test_an_answer_to_what_was_asked_before_never_lands_last_and_none_is_read_out_of_view(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        lasts, nexts = [], []
        view._call, view._call_apart = (lambda work, then: lasts.append(then)), (lambda work, then: nexts.append(then))
        view.read()
        view.next.set_active(True)
        self.assertEqual((len(lasts), len(nexts)), (1, 1))  # neither waits for the other
        view.read()
        self.assertEqual(len(nexts), 1)  # one of each at a time
        lasts.pop()(self.answer_of('rules', 'own'), None)
        self.assertEqual((view.rows, view.head.get_text()), ({}, _('Loading…')))
        nexts.pop()(self.answer_of('rules', 'notes'), None)
        self.assertEqual((list(view.rows), len(nexts)), (['rules', 'notes'], 1))
        nexts.pop()(self.answer_of('rules', 'agent'), None)
        self.assertEqual((list(view.rows), nexts), (['rules', 'agent'], []))
        self.show_panel(tab, 'models')
        reads = view.reads
        view.again()
        view.read()
        self.assertEqual((view.reads, view._later), (reads, 0))

    def held(self, tab):
        """The tab's previews wait until the event given is set; those asked, as whether the host may be."""
        gate, asked, real = threading.Event(), [], tab.engine.instructions_preview

        def wait(params, *args):
            asked.append(params.get('ask', False))
            gate.wait(WAIT)
            return real(params, *args)
        patched = patch.object(self.runtime.engine, 'instructions_preview', wait)
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(gate.set)
        return gate, asked

    def test_a_preview_that_hangs_holds_up_neither_the_last_request_nor_the_panel(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.until(view, lambda: 'agent' in view.rows)
        gate, asked = self.held(tab)
        view.next.set_active(True)
        self.assertEqual((view.rows, view.head.get_text(), view.foot.get_visible()), ({}, _('Loading…'), False))
        pump_until(lambda: asked == [False], timeout=WAIT)
        view.last.set_active(True)
        self.assertEqual((view.rows, view.head.get_text()), ({}, _('Loading…')))
        self.until(view, lambda: 'agent' in view.rows)
        self.assertIn('Sent', view.head.get_text())
        view.next.set_active(True)
        self.assertEqual((view.rows, view.head.get_text()), ({}, _('Loading…')))
        gate.set()
        self.until(view, lambda: view.head.get_text() == _(NEXT) and 'agent' in view.rows)
        # Refresh alone has the host asked, and what it takes is not waited for either.
        gate.clear()
        self.assertNotIn(True, asked)
        self.click(view.refresh)
        self.assertEqual((view.rows, view.head.get_text()), ({}, _('Loading…')))
        pump_until(lambda: asked[-1], timeout=WAIT)
        self.assertTrue(view.last.get_sensitive() and view.refresh.get_sensitive() and tab.instructions.get_sensitive())
        with patch.object(view, '_next_run', lambda: (0, lambda _ask: {'refused': 'The host did not answer within 30 seconds.'})):
            gate.set()
            view.read()
            self.until(view, lambda: 'within 30 seconds' in view.head.get_text())

    def test_two_previews_that_hang_leave_stop_its_worker(self):
        window, _first = self.window()
        tabs = [self.session_tab(window) for _number in range(3)]
        gate, asked = self.held(tabs[0])
        for tab in tabs[:2]:
            window.select_tab(tab)
            self.show_panel(tab, 'instructions')
            tab.what_is_sent.next.set_active(True)
            self.click(tab.what_is_sent.refresh)
        pump_until(lambda: len(asked) == 2, timeout=WAIT)
        window.select_tab(tabs[2])
        before = tabs[2]._newest().task_id
        self.begin(tabs[2], 'Stop me.', silent(threading.Event()))
        pump_until(lambda: tabs[2]._newest().task_id != before and tabs[2].stop_button.get_visible(), timeout=WAIT)
        self.click(tabs[2].stop_button)
        self.reach(tabs[2], rec.CANCELED)
        self.assertFalse(gate.is_set())
        gate.set()
        pump_until(lambda: all(tab.what_is_sent.still() for tab in tabs), timeout=WAIT)

    def test_ten_requests_with_one_prompt_are_one_read(self):
        window, _first = self.window()
        tab = self.session_tab(window)
        view = self.shown(tab)
        self.until(view, lambda: 'agent' in view.rows)
        reads, before = view.reads, tab._newest().task_id
        turns = [calls(made('kit_read', key=str(number))) for number in range(9)]
        self.begin(tab, 'Read them.', *turns, answer('Done.'), tools=('kit_read',))
        pump_until(lambda: tab._newest().task_id != before, timeout=WAIT)
        self.settled(tab)
        self.until(view, lambda: view.earlier.get_visible())
        self.assertEqual((sum(item.kind == rd.STEP for item in run_words.walk(tab._newest().root)),
                          run_words.instructions_number(tab._newest())), (10, 1))
        self.assertEqual(view.reads, reads + 1)


if __name__ == '__main__':
    unittest.main()
