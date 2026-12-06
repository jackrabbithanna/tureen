"""The OS tools' steps in a New Agent's tab and in the Activity window (step 7, WP-182), from a real window over a real
engine, the host's chat scripted (no model is called): a file step's diff and its whole; Revert on a step and Revert
All on a run, each asked first, cancelled or confirmed, the later changes of the file named, a file changed since
offered Revert Anyway, each outcome's words, and the buttons off while the run is not over and for a change that
cannot be put back; a command's question and its output as it comes, in one view, then its result and its whole; the
warning of uncommitted changes, once; and a command's run in the Activity window drawn with the same steps.

Every folder and repository is one the test made under a temporary folder (the folder store's home folder the test's
own); the repository is pinned as `test_os_git` pins it. Every command is harmless and short (`echo`, `seq`, `sleep`
of less than a second) and ends by itself. Needs a display."""
from gettext import gettext as _, ngettext
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import store_reads
from src.agent.request import send_params as agent_params
from src.engine import client
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import CallTimedOut
from src.run_words import when
from src.tools import contain, paths
from src.widgets import reverting
from src.widgets import timeline as tl
from src.widgets.reverting import cannot_words, outcome_words
from test_agent_view import AgentCase, made, strings
from test_chat_view import answer, calls, script
from test_os_git import GIT, NO_GIT, PROJECT
from test_timeline import all_widgets, find_labels
from test_ui import pump_until

WAIT = 15
SETUP_SECONDS = 20
NOTES = 'one\ntwo\nthree\n'
BY_RULE = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Commands are not contained.')
LIVE = _('A change can be reverted once no run of this session is working or waiting for an answer.')
SLOW = 'for i in 1 2 3 4; do echo "line $i"; sleep 0.7; done'


def texts(widget):
    return [label.get_text() for label in find_labels(widget) if label.get_mapped() and label.get_text()]


class FolderCase(AgentCase):
    """A window over a real engine with a working folder the test made, granted `trusted` (so edits run unasked),
    holding notes.txt; questions shown over the window collected rather than shown."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-os-steps-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.assertFalse(paths.within(self.root, PROJECT) or paths.within(PROJECT, self.root), self.root)
        self.home, self.work = (os.path.join(self.root, name) for name in ('home', 'work'))
        for folder in (self.home, self.work):
            os.makedirs(folder)
        self.storage.db.folders.environ = {'HOME': self.home}
        self.storage.db.folders.add(self.work, trust='trusted')
        self.folder_id = self.storage.db.folders.folders()[0]['id']
        self.write('notes.txt', NOTES)
        self.presented: list = []
        presenting = patch.object(reverting.Adw.AlertDialog, 'present',
                                  lambda dialog, parent=None: self.presented.append(dialog))
        presenting.start()
        self.addCleanup(presenting.stop)

    def write(self, relative, content):
        with open(os.path.join(self.work, relative), 'w', encoding='utf-8') as stream:
            stream.write(content)

    def read(self, relative):
        path = os.path.join(self.work, relative)
        if not os.path.exists(path):
            return None
        with open(path, encoding='utf-8') as stream:
            return stream.read()

    def start(self, window, *replies, prompt='Tidy the notes.'):
        """A New Agent's tab in the working folder, its run started on `replies`."""
        tab = self.opened(window.new_agent_tab())
        choice = tab.folders.working_choice
        pump_until(lambda: strings(choice) == [_('No folder chosen'), f'{self.work} ({_("Write Without Asking")})'],
                   timeout=WAIT)
        choice.set_selected(1)
        self.begin(tab, prompt, *replies)
        return tab

    def ended(self, tab):
        task = self.reach(tab, *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        self.settled(tab)
        return task

    def step(self, tab, name, index=0):
        """The widget of the `index`-th call of `name` shown."""
        pump_until(lambda: len([row for row in self.rows(tab, tl.TOOL) if row.fields.get('name') == name]) > index,
                   timeout=WAIT)
        row = [row for row in self.rows(tab, tl.TOOL) if row.fields.get('name') == name][index]
        return self.widget(tab, row)

    def revertable(self, widget, can=True):
        pump_until(lambda: widget.revert_button.get_visible() and widget.revert_button.get_sensitive() == can,
                   timeout=WAIT)

    def question(self, count=1):
        """The confirmation shown last, once `count` have been."""
        pump_until(lambda: len(self.presented) >= count, timeout=WAIT)
        return self.presented[count - 1]

    def outcome(self, widget, words):
        pump_until(lambda: widget.reverted.get_visible() and words in widget.reverted.get_text(), timeout=WAIT)

    def changes(self, task_id):
        return self.runtime.engine.list_changes({'runId': task_id})['changes']

    def sentences(self, dialog):
        return dialog.get_body().split('\n\n')

    def again(self, tab, *replies):
        """Another run in the same tab, once it is the newest."""
        before = self.newest(tab)
        tab.chat_input.entry.restore_draft('Again.')
        tab.draft.changed()
        self.chat.side_effect = script(*replies)
        self.click(tab.run_button)
        pump_until(lambda: self.newest(tab) != before, timeout=WAIT)

    def edits(self, *pairs):
        """A reply of an edit of notes.txt for each (old, new), one after another, then Done."""
        return (*(calls(made('edit', path='notes.txt', old_text=old, new_text=new)) for old, new in pairs),
                answer('Done.'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class FileStepTests(FolderCase):
    def test_a_file_step_shows_its_diff_and_opens_the_whole_through_the_engine(self):
        window, _first = self.window()
        long = ''.join(f'line {index}\n' for index in range(400))
        tab = self.start(window, calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                         calls(made('write', path='long.txt', content=long)), answer('Done.'))
        self.ended(tab)
        widget = self.step(tab, 'edit')
        pump_until(lambda: any(label.get_text() == '+TWO' and label.has_css_class('diff-added')
                               for label in find_labels(widget.result)), timeout=WAIT)
        self.assertIn('-two', [label.get_text() for label in find_labels(widget.result)])
        # A diff past what a result shows is kept whole, and opens through the engine.
        written = self.step(tab, 'write')

        def whole():
            return [button for button in all_widgets(written.result) if isinstance(button, Gtk.Button)
                    and button.get_label() == _('Open Whole Diff')]
        pump_until(lambda: len(whole()) == 1, timeout=WAIT)
        button, = whole()
        button.emit('clicked')
        pump_until(lambda: getattr(button, 'dialog', None) is not None and button.dialog.loaded, timeout=WAIT)
        self.assertIn('+line 399', button.dialog.text)
        button.dialog.close()

    def test_revert_asks_first_and_cancel_changes_nothing_then_revert_puts_the_file_back(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        task = self.ended(tab)
        self.assertEqual(self.read('notes.txt'), 'one\nTWO\nthree\n')
        widget = self.step(tab, 'edit')
        self.revertable(widget)
        self.click(widget.revert_button)
        dialog = self.question()
        self.assertEqual(dialog.get_heading(), _('Revert This Change?'))
        self.assertEqual(self.sentences(dialog), [
            _('{0} is put back as it was before this change.').format(os.path.join(self.work, 'notes.txt')),
            cannot_words()])
        dialog.emit('response', 'cancel')
        pump_until(lambda: tab.rows.reverting.dialog is None, timeout=WAIT)
        self.assertEqual(self.read('notes.txt'), 'one\nTWO\nthree\n')
        self.assertFalse(any(change['reverted'] for change in self.changes(task['id'])))
        self.assertFalse(widget.reverted.get_visible())
        self.click(widget.revert_button)
        self.question(2).emit('response', 'revert')
        self.outcome(widget, outcome_words('putBack'))
        self.assertEqual(self.read('notes.txt'), NOTES)
        pump_until(lambda: widget.state.get_text() == _('Reverted') and not widget.revert_button.get_visible(),
                   timeout=WAIT)
        self.assertTrue(all(change['reverted'] for change in self.changes(task['id'])))

    def test_reverting_a_change_names_the_later_changes_of_its_file_and_puts_them_back_too(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO'), ('three', 'THREE'), ('one', 'ONE')))
        task = self.ended(tab)
        self.assertEqual(self.read('notes.txt'), 'ONE\nTWO\nTHREE\n')
        first = self.step(tab, 'edit')
        self.revertable(first)
        self.click(first.revert_button)
        dialog = self.question()
        self.assertIn(ngettext('{0} later change of this file in the run is put back with it.',
                               '{0} later changes of this file in the run are put back with it.', 2).format(2),
                      self.sentences(dialog))
        dialog.emit('response', 'revert')
        self.outcome(first, outcome_words('putBack'))
        self.assertEqual(self.read('notes.txt'), NOTES)
        self.assertTrue(all(change['reverted'] for change in self.changes(task['id'])))
        later = self.step(tab, 'edit', 2)
        pump_until(lambda: later.state.get_text() == _('Reverted'), timeout=WAIT)

    def test_a_file_changed_since_is_named_and_revert_anyway_puts_it_back(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        task = self.ended(tab)
        self.write('notes.txt', 'someone else wrote this\n')
        widget = self.step(tab, 'edit')
        self.revertable(widget)
        self.click(widget.revert_button)
        self.question().emit('response', 'revert')
        asked = self.question(2)
        self.assertEqual(asked.get_heading(), _('Files Changed Since'))
        path = os.path.join(self.work, 'notes.txt')
        self.assertEqual(self.sentences(asked)[0], ngettext(
            'This file changed after the run changed it: {0}. Revert Anyway puts it back and loses what changed '
            'since.', 'These files changed after the run changed them: {0}. Revert Anyway puts them back and loses '
            'what changed since.', 1).format(path))
        self.assertEqual(self.read('notes.txt'), 'someone else wrote this\n')
        self.outcome(widget, _('Not reverted: the file changed after the run changed it.'))
        asked.emit('response', 'force')
        self.outcome(widget, outcome_words('putBack'))
        self.assertEqual(self.read('notes.txt'), NOTES)
        self.assertTrue(all(change['reverted'] for change in self.changes(task['id'])))

    def test_revert_all_puts_back_every_file_of_the_run(self):
        window, _first = self.window()
        tab = self.start(window, calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                         calls(made('write', path='new.txt', content='new\n')), answer('Done.'))
        task = self.ended(tab)
        self.assertEqual((self.read('notes.txt'), self.read('new.txt')), ('one\nTWO\nthree\n', 'new\n'))
        pump_until(lambda: tab.revert_all_button.get_visible() and tab.revert_all_button.get_sensitive(),
                   timeout=WAIT)
        self.click(tab.revert_all_button)
        dialog = self.question()
        self.assertEqual(dialog.get_heading(), _('Revert All Changes of This Run?'))
        self.assertEqual(self.sentences(dialog), [
            _('The run “{0}”, started {1}.').format('Tidy the notes.', when(task['createdAt'])),
            ngettext('{0} change it made is put back.', '{0} changes it made are put back, the last first.',
                     2).format(2) + ' ' + ngettext('{0} file is affected.', '{0} files are affected.', 2).format(2),
            cannot_words()])
        dialog.emit('response', 'revert')
        pump_until(lambda: all(change['reverted'] for change in self.changes(task['id'])), timeout=WAIT)
        self.assertEqual((self.read('notes.txt'), self.read('new.txt')), (NOTES, None))
        for name in ('edit', 'write'):
            self.outcome(self.step(tab, name), outcome_words('putBack'))
        pump_until(lambda: not tab.revert_all_button.get_visible(), timeout=WAIT)

    def test_each_outcome_is_said_in_its_own_words(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        task = self.ended(tab)
        widget = self.step(tab, 'edit')
        self.revertable(widget)
        change_id = self.changes(task['id'])[0]['id']
        for reason in ('reverted', 'lost', 'protected', 'moved', 'kept', 'failed'):
            with self.subTest(reason=reason):
                tab.rows.reverting._answered({'id': change_id}, [change_id], {'reverted': [], 'changedSince': [],
                                                                              'refused': [{'id': change_id,
                                                                                           'path': 'p',
                                                                                           'reason': reason}]})
                tab.rows.reverting.refresh()
                self.outcome(widget, outcome_words(reason))
        self.assertEqual(len({outcome_words(reason) for reason in ('putBack', 'reverted', 'lost', 'protected',
                                                                   'moved', 'kept', 'failed')}), 7)

    def test_revert_is_off_while_the_run_waits_and_for_a_change_that_cannot_be_put_back(self):
        window, _first = self.window()
        self.write('.env', 'TOKEN=abc\n')
        tab = self.start(window, calls(made('write', path='made.txt', content='made\n')),
                         calls(made('edit', path='.env', old_text='abc', new_text='xyz')), answer('Done.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        widget = self.step(tab, 'write')
        self.revertable(widget, can=False)
        self.assertEqual(widget.revert_button.get_tooltip_text(), LIVE)
        self.assertEqual(tab.revert_all_button.get_tooltip_text(), LIVE)
        pump_until(lambda: tab.revert_all_button.get_visible(), timeout=WAIT)
        self.assertFalse(tab.revert_all_button.get_sensitive())
        self.press(self.question_card(tab).large, 'Allow Once')
        self.ended(tab)
        self.revertable(widget)
        # A file the run made that changed since cannot be put back (it would be removed): the button is off.
        self.write('made.txt', 'changed by someone\n')
        tab.rows.reverting.read()
        self.revertable(widget, can=False)
        self.assertEqual(widget.revert_button.get_tooltip_text(), _('This change cannot be reverted.'))

    def question_card(self, tab):
        return AgentCase.question(self, tab)

    def test_revert_anyway_puts_back_only_what_was_shown_and_names_a_file_changed_in_between(self):
        self.write('other.txt', 'bee\n')
        window, _first = self.window()
        tab = self.start(window, calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                         calls(made('edit', path='other.txt', old_text='bee', new_text='BEE')), answer('Done.'))
        task = self.ended(tab)
        self.write('notes.txt', 'someone else wrote this\n')
        pump_until(lambda: tab.revert_all_button.get_visible() and tab.revert_all_button.get_sensitive(),
                   timeout=WAIT)
        self.click(tab.revert_all_button)
        self.question().emit('response', 'revert')
        asked = self.question(2)
        self.assertIn(os.path.join(self.work, 'notes.txt'), self.sentences(asked)[0])
        self.assertNotIn('other.txt', asked.get_body())
        # Before Revert Anyway, other.txt changes too: it was not shown, so it is not overwritten but named.
        self.write('other.txt', 'their own\n')
        asked.emit('response', 'force')
        again = self.question(3)
        self.assertEqual(again.get_heading(), _('Files Changed Since'))
        self.assertIn(os.path.join(self.work, 'other.txt'), self.sentences(again)[0])
        pump_until(lambda: not tab.rows.reverting.busy, timeout=WAIT)
        self.assertEqual((self.read('notes.txt'), self.read('other.txt')),
                         ('someone else wrote this\n', 'their own\n'))
        self.assertFalse(any(change['reverted'] for change in self.changes(task['id'])))
        # Shown both, both are put back.
        again.emit('response', 'force')
        pump_until(lambda: all(change['reverted'] for change in self.changes(task['id'])), timeout=WAIT)
        self.assertEqual((self.read('notes.txt'), self.read('other.txt')), (NOTES, 'bee\n'))
        self.assertEqual(len(self.presented), 3)

    def test_revert_is_off_while_another_run_of_the_session_waits(self):
        self.write('.env', 'TOKEN=abc\n')
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        self.ended(tab)
        widget = self.step(tab, 'edit')
        self.revertable(widget)
        # A second run asks about a file that holds secrets: the first run's change cannot be put back meanwhile.
        self.again(tab, calls(made('edit', path='.env', old_text='abc', new_text='xyz')), answer('Done.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        self.revertable(widget, can=False)
        self.assertEqual(widget.revert_button.get_tooltip_text(), LIVE)
        self.press(self.question_card(tab).large, 'Allow Once')
        self.ended(tab)
        self.revertable(widget)
        self.assertIsNone(widget.revert_button.get_tooltip_text())

    def test_revert_all_names_the_run_and_counts_what_can_be_put_back_and_what_cannot(self):
        window, _first = self.window()
        tab = self.start(window, calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                         calls(made('write', path='made.txt', content='made\n')), answer('Done.'),
                         prompt='Tidy\u202e the   notes\n' + 'and more ' * 20)
        task = self.ended(tab)
        self.write('made.txt', 'changed by someone\n')
        tab.rows.reverting.read()
        pump_until(lambda: [change['canRevert'] for change in tab.rows.reverting.of_run(task['id'])]
                   == [True, False], timeout=WAIT)
        pump_until(lambda: tab.revert_all_button.get_sensitive(), timeout=WAIT)
        self.click(tab.revert_all_button)
        dialog = self.question()
        prompt = ('Tidy⟨U+202E⟩ the notes ' + 'and more ' * 20)[:reverting.PROMPT_CHARS - 1] + '…'
        self.assertEqual(self.sentences(dialog), [
            _('The run “{0}”, started {1}.').format(prompt, when(task['createdAt'])),
            ngettext('{0} change it made is put back.', '{0} changes it made are put back, the last first.',
                     1).format(1) + ' ' + ngettext('{0} file is affected.', '{0} files are affected.', 1).format(1),
            ngettext('{0} change cannot be put back: what its file held before was not kept, the file is in a '
                     'protected place or behind a link, or the run made the file and it has changed since.',
                     '{0} changes cannot be put back: what their files held before was not kept, the files are in a '
                     'protected place or behind a link, or the run made them and they have changed since.',
                     1).format(1),
            cannot_words()])
        dialog.emit('response', 'revert')
        # The file the run made changed since: named, as any is, and with Revert Anyway kept, as it cannot be put back.
        asked = self.question(2)
        self.assertEqual(asked.get_heading(), _('Files Changed Since'))
        self.assertIn(os.path.join(self.work, 'made.txt'), self.sentences(asked)[0])
        asked.emit('response', 'force')
        pump_until(lambda: self.read('notes.txt') == NOTES, timeout=WAIT)
        self.assertEqual(self.read('made.txt'), 'changed by someone\n')
        self.outcome(self.step(tab, 'write'), outcome_words('kept'))

    def test_a_revert_past_its_deadline_says_it_is_taking_long_and_reads_the_list_again(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        self.ended(tab)
        widget = self.step(tab, 'edit')
        self.revertable(widget)
        reads = tab.rows.reverting.reads
        late = CallTimedOut('changes/revert', client.REVERT_SECONDS)

        class Late:
            """The window's engine, whose revert outlasts its deadline."""

            def __init__(self, engine):
                self.engine = engine

            def __getattr__(self, name):
                return getattr(self.engine, name)

            def revert_changes(self, params, timeout=None):
                raise late
        with patch.object(tab.rows.reverting, 'engine', Late(tab.rows.reverting.engine)):
            self.click(widget.revert_button)
            self.question().emit('response', 'revert')
            self.outcome(widget, reverting.taking_long_words())
        pump_until(lambda: tab.rows.reverting.reads == reads + 1, timeout=WAIT)
        self.assertNotIn(_('Not reverted'), widget.reverted.get_text())
        self.assertEqual(client.TIMEOUTS['changes/revert'], client.REVERT_SECONDS)

    def test_the_list_is_read_once_when_a_run_ends_not_for_each_change(self):
        self.write('.env', 'TOKEN=abc\n')
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO'), ('three', 'THREE')))
        self.ended(tab)
        reverting_ = tab.rows.reverting
        pump_until(lambda: len(reverting_.of_run(tab._newest().task_id)) == 2, timeout=WAIT)
        self.again(tab, calls(made('edit', path='notes.txt', old_text='one', new_text='ONE')),
                   calls(made('edit', path='.env', old_text='abc', new_text='xyz')), answer('Done.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        self.settled(tab)
        reads = reverting_.reads
        self.press(self.question_card(tab).large, 'Allow Once')
        self.ended(tab)
        pump_until(lambda: len(reverting_.of_run(tab._newest().task_id)) == 2, timeout=WAIT)
        self.assertEqual(reverting_.reads, reads + 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CommandStepTests(FolderCase):
    def setUp(self):
        super().setUp()
        self.runtime.engine.containment = BY_RULE

    def test_a_command_is_asked_about_its_output_comes_in_one_view_then_its_result(self):
        window, _first = self.window()
        tab = self.start(window, calls(made('shell', command=SLOW, timeout=150)), answer('Done.'))
        card = AgentCase.question(self, tab).large
        command = next(label for label in find_labels(card.details) if label.has_css_class('monospace'))
        self.assertEqual(command.get_text(), SLOW)
        self.assertIn(_('Folder: {0}').format(self.work), card.facts.get_text().split('\n'))
        self.assertIn(ngettext('Time limit: {0} second', 'Time limit: {0} seconds', 150).format(150),
                      card.facts.get_text().split('\n'))
        stoppable = next(text for text in texts(card.details) if 'programs it started may keep running' in text)
        self.assertIn('warning', [name for label in find_labels(card.details) if label.get_text() == stoppable
                                  for name in ('warning',) if label.has_css_class(name)])
        self.press(card, 'Allow Once')
        # Its output as it comes: one row, its view showing each snapshot in place of the one before.
        seen = []

        def output_rows():
            rows = [row for row in self.rows(tab, tl.NOTE) if tl.progress_output(row.fields) is not None]
            for row in rows:
                if row.fields['content']['output'] not in seen:
                    seen.append(row.fields['content']['output'])
            return rows
        pump_until(lambda: len(output_rows()) == 1 and len(seen) >= 1, timeout=WAIT)
        row, = output_rows()
        note = self.widget(tab, row)

        def shown_output():
            return note.output.get_buffer().get_property('text') if note.output is not None else ''
        # A later snapshot takes the place of the one before in the same view: line 1 is there once.
        pump_until(lambda: 'line 2' in shown_output(), timeout=WAIT)
        self.assertEqual(shown_output().count('line 1\n'), 1)
        self.assertEqual(len(output_rows()), 1)
        self.assertTrue(note.output.get_monospace())
        # A snapshot whose call never got a result goes once the run has ended, as one whose call has.
        never = tl.Row(f'{row.task_id}/activity:never-progress', tl.NOTE, row.task_id,
                       {**row.fields, 'content': {**row.fields['content'], 'toolCallId': 'never'}})
        self.assertFalse(tab.rows._output_done(never))
        # Its result: the output row gone, the step saying how it ended.
        self.ended(tab)
        pump_until(lambda: not output_rows(), timeout=WAIT)
        self.assertTrue(tab.rows._output_done(never))
        widget = self.step(tab, 'shell')
        pump_until(lambda: _('Exit code {0}').format(0) in texts(widget.result), timeout=WAIT)
        self.assertIn(_('It ran on this computer, not contained.'), texts(widget.result))
        self.assertIn('line 4', ' '.join(texts(widget.result)))

    def test_a_long_output_opens_whole(self):
        window, _first = self.window()
        tab = self.start(window, calls(made('shell', command='seq 1 20000')), answer('Done.'))
        self.ended(tab)  # a listed reading command, run unasked
        widget = self.step(tab, 'shell')
        pump_until(lambda: any(isinstance(button, Gtk.Button) and button.get_label() == _('Open Whole Output')
                               for button in all_widgets(widget.result)), timeout=WAIT)
        button = next(button for button in all_widgets(widget.result) if isinstance(button, Gtk.Button)
                      and button.get_label() == _('Open Whole Output'))
        button.emit('clicked')
        pump_until(lambda: button.dialog.loaded, timeout=WAIT)
        self.assertTrue(button.dialog.text.startswith('1\n2\n3\n'))
        self.assertTrue(button.dialog.text.rstrip().endswith('20000'))
        button.dialog.close()


@unittest.skipIf(GIT is None, NO_GIT)
@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class UncommittedTests(FolderCase):
    def setUp(self):
        super().setUp()
        self.storage.db.folders.update(self.folder_id, {'environment': {
            'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null',
            'GIT_CONFIG_NOSYSTEM': '1'}})
        environ = patch.dict(os.environ, {'HOME': self.home, 'XDG_CONFIG_HOME': os.path.join(self.home, '.config')})
        environ.start()
        self.addCleanup(environ.stop)
        variables = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': self.home, 'LANG': 'C',
                     'GIT_DIR': os.path.join(self.work, '.git'), 'GIT_WORK_TREE': self.work,
                     'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null',
                     'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0', 'GIT_PAGER': 'cat', 'GIT_EDITOR': 'true'}
        for args in (('init', '-q'), ('symbolic-ref', 'HEAD', 'refs/heads/main'), ('config', 'user.name', 'Test'),
                     ('config', 'user.email', 'test@example.invalid'), ('add', 'notes.txt'),
                     ('commit', '-q', '-m', 'first')):
            subprocess.run([GIT, '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', *args],
                           cwd=self.work, env=variables, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=SETUP_SECONDS, check=True)
        self.runtime.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})

    def warnings(self, tab):
        return [row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.UNCOMMITTED]

    def test_a_run_in_a_repository_with_uncommitted_changes_is_warned_once_and_a_clean_one_not(self):
        window, _first = self.window()
        tab = self.start(window, answer('Nothing to do.'))
        self.ended(tab)
        self.assertEqual(self.warnings(tab), [])
        self.write('loose.txt', 'not committed\n')
        tab.chat_input.entry.restore_draft('Again.')
        tab.draft.changed()
        self.chat.side_effect = script(*self.edits(('two', 'TWO')))
        self.click(tab.run_button)
        self.ended(tab)
        pump_until(lambda: len(self.warnings(tab)) == 1, timeout=WAIT)
        note = self.widget(tab, self.warnings(tab)[0])
        self.assertEqual(note.title.get_text(), _('Uncommitted Changes'))
        self.assertIn(self.work, note.content.get_text())
        self.assertEqual(len(self.warnings(tab)), 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ActivityStepTests(AgentCase):
    """A command's New Agent run, which edited a file and ran a command, drawn in the Activity window with the same
    steps as the tab draws: the diff, Revert, Revert All, the command's result. The Activity window's helpers are
    `test_activity_window.ActivityTests`'."""

    def setUp(self):
        super().setUp()
        self.host = self.storage.get_all_hosts()[0]
        self.opened_windows: list = []
        self.addCleanup(self.close_activity)
        temp = tempfile.TemporaryDirectory(prefix='tureen-os-activity-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home, self.work = (os.path.join(self.root, name) for name in ('home', 'work'))
        for folder in (self.home, self.work):
            os.makedirs(folder)
        self.storage.db.folders.environ = {'HOME': self.home}
        self.storage.db.folders.add(self.work, trust='trusted')
        with open(os.path.join(self.work, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write(NOTES)
        self.runtime.engine.containment = BY_RULE
        self.presented: list = []
        presenting = patch.object(reverting.Adw.AlertDialog, 'present',
                                  lambda dialog, parent=None: self.presented.append(dialog))
        presenting.start()
        self.addCleanup(presenting.stop)

    def close_activity(self):
        for window in self.opened_windows:
            if window.page is not None:
                window.page.close()
            window.close()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)

    def command(self, params):
        task = self.runtime.engine.send(params, 'cli')
        pump_until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL,
                   timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_task({'id': task['id']})['status']['state'], rec.COMPLETED)
        return task['contextId']

    def activity(self, window):
        made = window.show_activity()
        self.opened_windows.append(made)
        pump_until(lambda: not made._reading and not made._again and self.context.services.idle, timeout=WAIT)
        return made

    def page(self, activity, session):
        pump_until(lambda: activity.row(session) is not None, timeout=WAIT)
        activity.rows.emit('row-activated', activity.row(session))
        pump_until(lambda: activity.page is not None and activity.page.session_id == session
                   and activity.navigation.get_visible_page() is activity.page and activity.page.timeline.complete
                   and activity.page.session is not None, timeout=WAIT)
        return activity.page

    def test_a_command_s_run_shows_the_same_steps(self):
        self.chat.side_effect = script(calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                                       calls(made('shell', command='echo done-here')), answer('Done.'))
        session = self.command(agent_params('Tidy the notes.', rec.target(self.host['id'], 'test'), preset='agent',
                                            folder=self.work))
        window, _first = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        rows = [row for row in page.timeline.store if row.kind == tl.TOOL and not page.rows.hidden(row)]
        self.assertEqual([row.fields.get('name') for row in rows], ['edit', 'shell'])
        page.timeline.show_row(rows[0].id)
        pump_until(lambda: page.timeline.row_widget(rows[0].id) is not None, timeout=WAIT)
        edit = page.timeline.row_widget(rows[0].id)
        pump_until(lambda: '+TWO' in [label.get_text() for label in find_labels(edit.result)]
                   and edit.revert_button.get_visible() and edit.revert_button.get_sensitive(), timeout=WAIT)
        page.timeline.show_row(rows[1].id)
        pump_until(lambda: page.timeline.row_widget(rows[1].id) is not None, timeout=WAIT)
        shell = page.timeline.row_widget(rows[1].id)
        pump_until(lambda: _('Exit code {0}').format(0) in [label.get_text() for label in find_labels(shell.result)],
                   timeout=WAIT)
        self.assertIn('done-here', ' '.join(label.get_text() for label in find_labels(shell.result)))
        pump_until(lambda: page.revert_all_button.get_visible() and page.revert_all_button.get_sensitive(),
                   timeout=WAIT)
        self.click(page.revert_all_button)
        pump_until(lambda: len(self.presented) == 1, timeout=WAIT)
        self.presented[0].emit('response', 'revert')
        pump_until(lambda: edit.reverted.get_visible() and outcome_words('putBack') in edit.reverted.get_text(),
                   timeout=WAIT)
        with open(os.path.join(self.work, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), NOTES)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
