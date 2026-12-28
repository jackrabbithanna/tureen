"""The cards and steps of the OS tools (step 7, WP-182), drawn alone from the fields the executor and the tools give:
the approval card of a file change (each of its warnings), of a command (where it runs, its time limit, the prefix
an "always" covers, a long command whole) and of a git operation; a command's output as it comes, in one view; the
result of a file step and of a command's step, each opening its whole through the engine; the warning of uncommitted
changes. No engine, no model, no command. Needs a display."""
from gettext import gettext as _, ngettext
import json
import shlex
import threading
import unittest

from gi.repository import Gdk, Gtk, Pango

from src.engine import events as ev
from src.engine import reader as rd
from src.widgets import json_view
from src.widgets import timeline as tl
from src.widgets import tool_view
from src.widgets.approval_card import ApprovalCard, counts_words
from test_timeline import all_widgets, find_labels, shown
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 30
WORK = '/home/someone/work'
OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
           ev.permission_option('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
           ev.permission_option('allow_always', 'Always Allow', ev.ALLOW_ALWAYS),
           ev.permission_option('reject_once', 'No', ev.REJECT_ONCE),
           ev.permission_option('reject_always', 'Never Allow', ev.REJECT_ALWAYS)]
DIFF = '--- a/notes.txt\n+++ b/notes.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three'
DIFF_ID, OUTPUT_ID = '00000000-0000-4000-8000-000000000009', '00000000-0000-4000-8000-000000000001'
HOSTILE = '<b>bold</b> <a href="javascript:alert(1)">x</a> &amp;'


def change(**changed):
    """A `change` as `tools.os_write` previews one."""
    made = {'created': False, 'diff': DIFF, 'cut': False, 'lines': 7, 'added': 1, 'removed': 1, 'warnings': [],
            'hidden': None, 'hardLinks': 1}
    made.update(changed)
    return made


def approval(tool, message, notes=(), **facts):
    """An OS tool's approval as the reader gives its interrupt item, waiting: its message ends with its notes, as the
    executor writes it, each a warning unless given as (kind, text)."""
    notes = [{'kind': note[0], 'text': note[1]} if isinstance(note, tuple) else {'kind': 'warning', 'text': note}
             for note in notes]
    metadata = {'asker': 'executor', 'tool': tool, 'alwaysAsk': False, 'site': None, 'hostId': 'h-1',
                'model': 'small', 'source': 'os', 'folder': WORK, 'trust': 'ask', 'outside': False,
                'protected': None, 'confirmed': False}
    metadata.update(facts)
    if notes:
        metadata['notes'] = list(notes)
    words = ' '.join([message, *(note['text'] for note in notes)])
    return {'interruptId': 'i-1', 'reason': ev.APPROVAL, 'message': words,
            'toolCallId': 'c-1', 'expiresAt': None, 'options': OPTIONS, 'risk': 'write', 'state': rd.OPEN,
            'payload': None, 'metadata': metadata}


def write_question(notes=(), **changed):
    return approval('write', 'Allow Write to change /home/someone/work/notes.txt?', notes, path=f'{WORK}/notes.txt',
                    change=change(**changed))


def command_question(command='ls -la', notes=(('where', 'It would run in a sandbox with no network.'),),
                     contained=True, network=False, prefix=None):
    return approval('shell', 'Allow Shell to run a command?', notes, path=WORK, command=command,
                    contained=contained, network=network, askEvery=False, prefix=prefix, where='in a sandbox',
                    stoppable=contained, seconds=120)


def git_question(git, notes):
    return approval('git', 'Allow Git to change the repository?', notes, path=WORK, git=git)


def texts(widget):
    return [label.get_text() for label in find_labels(widget) if label.get_visible() and label.get_text()]


TOO_LARGE = _('The file is too large to show the change line by line: what the call asks is shown instead.')
MARKS = {chr(code) for code in (0x1b, 0x202e, 0x202a, 0x2066, 0x2067, 0x200e, 0x200f, 0x061c)}


def children(widget):
    found, child = [], widget.get_first_child()
    while child is not None:
        if child.get_visible():
            found.append(child)
        child = child.get_next_sibling()
    return found


def raw(test, widget):
    """No label holds a direction mark or a control character as it is."""
    held = [label.get_text() for label in find_labels(widget) if MARKS & set(label.get_text())]
    test.assertEqual(held, [])


def styled(widget, text):
    """The style classes of the label of `widget` that says `text`."""
    label = next(label for label in find_labels(widget) if label.get_text() == text)
    return {name for name in ('warning', 'dim-label', 'monospace', 'diff-added', 'diff-removed')
            if label.has_css_class(name)}


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class DiffCardTests(unittest.TestCase):
    def card(self, fields, arguments=None):
        card = ApprovalCard(lambda *args: None, lambda: None)
        shown(self, card, width=700, height=900)
        card.draw(fields, {'name': fields['metadata']['tool'],
                           'arguments': json.dumps(arguments or {'path': 'notes.txt'})},
                  {'title': 'Write', 'ready': True})
        pump_until(lambda: card.details.get_mapped(), WAIT)
        return card

    def diff_of(self, card):
        views = [widget for widget in all_widgets(card.details) if widget.has_css_class('unified-diff')]
        return json_view.diff_lines(views[0].get_parent().get_parent()) if views else None

    def test_a_plain_change_shows_its_lines_coloured_its_counts_and_its_file_and_not_the_arguments(self):
        card = self.card(write_question())
        self.assertEqual(card.message.get_text(), 'Allow Write to change /home/someone/work/notes.txt?')
        self.assertIn(_('File: {0}').format(f'{WORK}/notes.txt'), card.facts.get_text().split('\n'))
        self.assertEqual(self.diff_of(card), [
            ('--- a/notes.txt', 'dim-label'), ('+++ b/notes.txt', 'dim-label'), ('@@ -1,3 +1,3 @@', 'dim-label'),
            (' one', None), ('-two', 'diff-removed'), ('+TWO', 'diff-added'), (' three', None)])
        self.assertIn(counts_words(1, 1), texts(card.details))
        self.assertFalse(any(label.has_css_class('warning') for label in find_labels(card.details)))
        self.assertFalse(card.arguments.get_visible())
        # Each line is plain text, read-only and selectable, in a fixed-width font.
        line = next(label for label in find_labels(card.details) if label.get_text() == '+TWO')
        self.assertTrue(line.get_selectable() and line.has_css_class('monospace') and not line.get_use_markup())
        self.assertFalse(any(isinstance(widget, (Gtk.Entry, Gtk.Text)) for widget in all_widgets(card.details)))

    def test_a_new_file_says_so(self):
        card = self.card(write_question(created=True, diff='--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+hello',
                                        lines=4, added=1, removed=0))
        self.assertIn(_('A new file.'), texts(card.details))
        self.assertEqual(self.diff_of(card)[-1], ('+hello', 'diff-added'))

    def test_a_cut_diff_says_how_many_more_lines_there_are_as_a_warning_above_it_beside_the_counts(self):
        card = self.card(write_question(cut=True, lines=207, added=100, removed=100))
        more = ngettext('{0} more line is not shown.', '{0} more lines are not shown.', 200).format(200)
        pump_until(lambda: more in texts(card.details), WAIT)
        self.assertEqual(styled(card.details, more), {'warning'})
        order = [child.get_text() if isinstance(child, Gtk.Label) else 'diff' for child in children(card.details)]
        self.assertEqual(order[order.index(counts_words(100, 100)):][:3], [counts_words(100, 100), more, 'diff'])
        self.assertEqual(len(self.diff_of(card)), 7)

    def test_only_the_first_two_lines_and_the_hunks_are_headings(self):
        diff = '--- a/x.sql\n+++ b/x.sql\n@@ -1,3 +1,3 @@\n SELECT 1;\n--- a comment\n+---\n+++ plus'
        card = self.card(write_question(diff=diff, added=2, removed=1, lines=7))
        pump_until(lambda: self.diff_of(card) is not None, WAIT)
        self.assertEqual(self.diff_of(card), [
            ('--- a/x.sql', 'dim-label'), ('+++ b/x.sql', 'dim-label'), ('@@ -1,3 +1,3 @@', 'dim-label'),
            (' SELECT 1;', None), ('--- a comment', 'diff-removed'), ('+---', 'diff-added'),
            ('+++ plus', 'diff-added')])

    def test_each_warning_is_a_line_of_its_own_in_the_warning_style(self):
        shrinks = 'It would leave the file much smaller: 2 lines in place of 90.'
        deletes = 'It only deletes lines: 88 removed, none added.'
        links = 'The file has other names (hard links): they will keep its old content.'
        card = self.card(write_question(notes=(shrinks, deletes, links), warnings=['shrinks', 'onlyDeletes',
                                                                                     'hardLinks'],
                                        added=0, removed=88, hardLinks=2))
        self.assertEqual(card.message.get_text(), 'Allow Write to change /home/someone/work/notes.txt?')
        for words in (shrinks, deletes, links):
            with self.subTest(words=words):
                self.assertIn(words, texts(card.details))
                self.assertIn('warning', styled(card.details, words))

    def test_a_file_that_was_not_text_is_warned_of(self):
        card = self.card(write_question(warnings=['binary'], diff='', hidden='tooLarge'))
        binary = _('What the file holds now is not text: it would be replaced whole.')
        self.assertIn('warning', styled(card.details, binary))
        self.assertIn(TOO_LARGE, texts(card.details))
        self.assertIsNone(self.diff_of(card))

    def test_a_file_that_holds_secrets_shows_no_line_its_counts_why_and_the_model_and_host(self):
        sentence = 'The change comes from small on Home; what the file holds is not sent to it.'
        fields = approval('edit', 'Allow Edit to change /home/someone/work/.env?', (('sent', sentence),),
                          path=f'{WORK}/.env', askEvery=True,
                          change=change(diff='', hidden='secret', added=1, removed=1))
        card = self.card(fields, {'path': '.env', 'old_text': 'KEY=old-secret', 'new_text': 'KEY=new-secret'})
        self.assertIsNone(self.diff_of(card))
        self.assertIn(counts_words(1, 1), texts(card.details))
        self.assertIn(_('No line of it is shown: its name matches a pattern of files that hold secrets.'),
                      texts(card.details))
        self.assertIn(_('Nor is what the call asks shown: its old text quotes the file, and its new text would be '
                        'written to it.'), texts(card.details))
        # What goes to which model is a warning, by its kind.
        self.assertIn('warning', styled(card.details, sentence))
        self.assertFalse([text for text in texts(card) if 'old-secret' in text or 'new-secret' in text])

    def test_a_picture_shows_its_file_and_the_diagram_s_text_and_no_line_of_it(self):
        source = 'flowchart TD\n  A --> B'
        for name, counts in (('flow.svg', {'added': 12, 'removed': 0}), ('flow.png', {})):
            with self.subTest(name=name):
                fields = approval('export_diagram', 'Allow Export Diagram to change it?', path=f'{WORK}/{name}',
                                  change={'created': True, 'diff': '', 'cut': False, 'lines': 0, 'warnings': [],
                                          'hidden': 'picture', **counts})
                card = self.card(fields, {'path': name, 'source': source})
                self.assertIsNone(self.diff_of(card))
                self.assertEqual([text for text in texts(card.details) if text not in ('flowchart TD', '  A --> B', source)],
                                 [_('A new file.'), *([counts_words(12, 0)] if counts else []), _('Mermaid Text')])
                self.assertIn('  A --> B', '\n'.join(texts(card.details)))
                self.assertFalse(card.arguments.get_visible())

    def test_a_change_too_large_shows_its_counts_why_and_what_the_edit_asks_bounded(self):
        new_text = ''.join(f'new line {index}\n' for index in range(300))
        fields = approval('edit', 'Allow Edit to change /home/someone/work/notes.txt?', path=f'{WORK}/notes.txt',
                          change=change(diff='', hidden='tooLarge', added=300, removed=1, lines=None))
        card = self.card(fields, {'path': 'notes.txt', 'old_text': 'old \u202eline\x1b', 'new_text': new_text})
        pump_until(lambda: TOO_LARGE in texts(card.details), WAIT)
        shown_texts = texts(card.details)
        self.assertIn(counts_words(300, 1), shown_texts)
        self.assertIn('warning', styled(card.details, TOO_LARGE))
        self.assertIn(_('Text to Replace'), shown_texts)
        self.assertIn('old ⟨U+202E⟩line⟨U+001B⟩', shown_texts)
        self.assertIn(_('Replacement'), shown_texts)
        self.assertIn('new line 0', shown_texts)
        self.assertIn('new line 119', shown_texts)
        self.assertNotIn('new line 120', shown_texts)
        self.assertIsNone(self.diff_of(card))
        more = ngettext('{0} more line is not shown.', '{0} more lines are not shown.', 181).format(181)
        self.assertEqual(styled(card.details, more), {'warning'})
        self.assertTrue(texts(card.details).index(more) < texts(card.details).index('new line 0'))
        # A write's: its size, then its first lines.
        content = 'x' * 9000 + '\nsecond\n'
        fields = approval('write', 'Allow Write to change /home/someone/work/notes.txt?', path=f'{WORK}/notes.txt',
                          change=change(diff='', hidden='tooLarge', added=2, removed=0, lines=None))
        card = self.card(fields, {'path': 'notes.txt', 'content': content})
        pump_until(lambda: _('New Content') in texts(card.details), WAIT)
        self.assertIn(ngettext('The new content is {0} byte.', 'The new content is {0} bytes.', 9008).format(9008),
                      texts(card.details))
        self.assertIn('x' * 9000, texts(card.details))
        self.assertNotIn('second', texts(card.details))

    def test_an_edit_that_would_fail_says_why_shows_no_diff_and_what_the_edit_asks(self):
        fields = approval('edit', 'Allow Edit to change /home/someone/work/notes.txt?', path=f'{WORK}/notes.txt',
                          change={'failed': 'The text to replace is not in the file.'})
        card = self.card(fields, {'path': 'notes.txt', 'old_text': 'gone', 'new_text': 'here'})
        words = _('The edit would fail: {0}').format('The text to replace is not in the file.')
        self.assertIn('warning', styled(card.details, words))
        self.assertIsNone(self.diff_of(card))
        shown_texts = texts(card.details)
        self.assertEqual(shown_texts[shown_texts.index(words):], [words, _('Text to Replace'), 'gone',
                                                                  _('Replacement'), 'here'])

    def test_a_file_outside_the_folders_and_one_protected_are_warned_of(self):
        fields = write_question()
        fields['metadata'].update(outside=True, protected='git', path='/elsewhere/.git/config')
        card = self.card(fields)
        self.assertIn('warning', styled(card.details, _('It is outside the folders this run may use.')))
        self.assertIn('warning', styled(card.details, _(
            'It is in a protected place: a .git folder or one of Tureen’s own folders.')))

    def test_markup_in_a_diff_and_a_path_is_shown_as_written(self):
        fields = write_question(diff=f'@@ -1 +1 @@\n-{HOSTILE}\n+{HOSTILE}!')
        fields['metadata']['path'] = f'{WORK}/{HOSTILE}'
        card = self.card(fields)
        self.assertIn(f'-{HOSTILE}', texts(card.details))
        self.assertIn(_('File: {0}').format(f'{WORK}/{HOSTILE}'), card.facts.get_text().split('\n'))
        self.assertFalse(any(label.get_use_markup() for label in find_labels(card)))

    def test_direction_marks_and_controls_in_a_path_and_a_diff_are_shown_as_code_points(self):
        fields = write_question(diff='@@ -1 +1 @@\n-a\u202eb\n+c\x1bd\u200f', notes=('Near e\u2066f.',))
        fields['metadata']['path'] = f'{WORK}/evil\u202etxt.exe'
        card = self.card(fields)
        pump_until(lambda: '-a⟨U+202E⟩b' in texts(card.details), WAIT)
        self.assertIn('+c⟨U+001B⟩d⟨U+200F⟩', texts(card.details))
        self.assertIn('Near e⟨U+2066⟩f.', texts(card.details))
        self.assertIn(_('File: {0}').format(f'{WORK}/evil⟨U+202E⟩txt.exe'), card.facts.get_text().split('\n'))
        raw(self, card)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CommandCardTests(unittest.TestCase):
    def card(self, fields):
        card = ApprovalCard(lambda *args: None, lambda: None)
        shown(self, card, width=600, height=900)
        card.draw(fields, {'name': 'shell', 'arguments': '{}'}, {'title': 'Shell', 'ready': True})
        pump_until(lambda: card.details.get_mapped(), WAIT)
        return card

    def command(self, card):
        return next(label for label in find_labels(card.details) if label.has_css_class('monospace'))

    def test_contained_with_no_network_says_so_plainly_with_its_folder_and_time_limit(self):
        card = self.card(command_question())
        self.assertEqual(self.command(card).get_text(), 'ls -la')
        lines = card.facts.get_text().split('\n')
        self.assertIn(_('Folder: {0}').format(WORK), lines)
        self.assertIn(ngettext('Time limit: {0} second', 'Time limit: {0} seconds', 120).format(120), lines)
        self.assertEqual(styled(card.details, 'It would run in a sandbox with no network.'), {'dim-label'})
        self.assertFalse(card.prefix.get_visible())
        self.assertNotIn(ngettext('{0} line', '{0} lines', 1).format(1), texts(card.details))
        self.assertEqual([button.get_label() for button in card.buttons],
                         [option['name'] for option in OPTIONS] + [_('Stop Run')])

    def test_contained_with_the_network_on_warns_and_names_the_local_services(self):
        local = 'Services on this computer and the local network are reachable.'
        card = self.card(command_question(notes=('It would run in a sandbox with the network on.', local),
                                          network=True))
        self.assertIn('warning', styled(card.details, 'It would run in a sandbox with the network on.'))
        self.assertIn('warning', styled(card.details, local))

    def test_not_contained_warns_that_programs_it_started_may_keep_running(self):
        where = ('It would run on this computer, not contained: it can do whatever you can, and if it is stopped, '
                 'programs it started may keep running.')
        card = self.card(command_question(notes=(where,), contained=False, network=True))
        self.assertIn('warning', styled(card.details, where))

    def test_a_skill_s_script_is_named_and_its_text_is_behind_a_row_closed_at_first(self):
        """WP-301: the text as the question keeps it, whatever the file holds by now."""
        fields = command_question(command='sh x/say.sh', notes=())
        fields['metadata'].update(skill='sums', script='x/sa\ny.sh', scriptText='#!/bin/sh\necho \u202eran', scriptMore=7,
                                  isScript=True, moreFiles=2)
        card = self.card(fields)
        seen = texts(card.details)
        self.assertIn(_('Runs a script of the skill {0}').format('sums'), seen)
        self.assertIn(_('File: {0}').format('x/sa⟨U+000A⟩y.sh'), seen)
        self.assertIn(ngettext('and {0} more file of skills', 'and {0} more files of skills', 2).format(2), seen)
        row, = [widget for widget in all_widgets(card.details) if isinstance(widget, Gtk.Expander)]
        self.assertEqual((row.get_expanded(), row.get_child()), (False, None))
        row.set_expanded(True)
        opened = texts(row.get_child())
        self.assertEqual(opened, ['#!/bin/sh', 'echo ⟨U+202E⟩ran',
                                  ngettext('and {0} more byte', 'and {0} more bytes', 7).format(7)])
        raw(self, card.details)
        fields['metadata'].update(isScript=False, moreFiles=0)  # a file that is no script
        other = self.card(fields)
        self.assertIn(_('Names a file of the skill {0}').format('sums'), texts(other.details))
        row, = [widget for widget in all_widgets(other.details) if isinstance(widget, Gtk.Expander)]
        self.assertEqual(row.get_label(), _('Text of the file'))
        for gone in ('scriptText', 'skill'):  # a file that is no text; a command that names no skill
            del fields['metadata'][gone]
            other = self.card(fields)
            self.assertFalse([widget for widget in all_widgets(other.details) if isinstance(widget, Gtk.Expander)])
        self.assertNotIn(_('Names a file of the skill {0}').format('sums'), texts(other.details))

    def test_the_rule_choices_name_the_prefix_they_cover(self):
        card = self.card(command_question(command='git log --oneline -n 5', prefix=['git', 'log']))
        labels = [button.get_label() for button in card.buttons]
        self.assertEqual(labels[2], _('{0}: {1} …').format('Always Allow', 'git log'))
        self.assertEqual(labels[4], _('{0}: {1} …').format('Never Allow', 'git log'))
        self.assertEqual(labels[0], 'Allow Once')
        self.assertEqual(card.buttons[2].get_tooltip_text(),
                         _('Writes a rule for every command that starts with {0}.').format('git log'))
        # The whole prefix in a line above the buttons, selectable, in a fixed-width font.
        self.assertTrue(card.prefix.get_visible())
        self.assertEqual(card.prefix_text.get_text(), 'git log')
        self.assertTrue(card.prefix_text.get_selectable() and card.prefix_text.has_css_class('monospace'))
        self.assertIn(_('A rule would cover every command that starts with:'), texts(card))
        quoted = self.card(command_question(command="echo 'a b' <x>", prefix=['echo', 'a b', '<x>']))
        self.assertEqual(quoted.buttons[2].get_label(), _('{0}: {1} …').format(
            'Always Allow', shlex.join(['echo', 'a b', '<x>'])))

    def test_a_long_prefix_is_cut_at_its_end_on_the_button_and_shown_whole_above(self):
        words = [f'--option-{index}' for index in range(12)]
        card = self.card(command_question(command='tool ' + ' '.join(words), prefix=['tool', *words]))
        whole = shlex.join(['tool', *words])
        pump_until(lambda: card.prefix_text.get_mapped(), WAIT)
        self.assertEqual(card.prefix_text.get_text(), whole)
        self.assertEqual(card.buttons[2].get_tooltip_text(),
                         _('Writes a rule for every command that starts with {0}.').format(whole))
        label = card.buttons[2].get_child()
        self.assertEqual(label.get_ellipsize(), Pango.EllipsizeMode.END)
        self.assertEqual(label.get_text(), _('{0}: {1} …').format('Always Allow', whole))
        self.assertTrue(card.actions.get_allocated_width() <= card.get_allocated_width())

    def test_a_command_of_several_lines_says_how_many_and_shows_its_marks_and_controls(self):
        command = 'echo a\u202e\x1b[31m\nprintf "%s\\n"\tdone\u200e\u061c'
        card = self.card(command_question(command=command))
        label = self.command(card)
        pump_until(lambda: label.get_mapped(), WAIT)
        self.assertEqual(label.get_text(), 'echo a⟨U+202E⟩⟨U+001B⟩[31m\nprintf "%s\\n"\tdone⟨U+200E⟩⟨U+061C⟩')
        self.assertEqual(label.get_direction(), Gtk.TextDirection.LTR)
        lines = ngettext('{0} line', '{0} lines', 2).format(2)
        self.assertEqual(styled(card.details, lines), {'warning'})
        raw(self, card)

    def test_a_long_command_is_shown_whole_wrapped_and_selectable_and_scrolls(self):
        command = ' && '.join(f'echo step-{index:04d} {HOSTILE}' for index in range(400))
        card = self.card(command_question(command=command))
        label = self.command(card)
        self.assertEqual(label.get_text(), command)
        self.assertTrue(label.get_wrap() and label.get_selectable() and not label.get_use_markup())
        self.assertEqual(label.get_ellipsize(), 0)
        scrolled = label.get_parent().get_parent()
        self.assertIsInstance(scrolled, Gtk.ScrolledWindow)
        pump_until(lambda: scrolled.get_vadjustment().get_upper() > scrolled.get_vadjustment().get_page_size(), WAIT)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class GitCardTests(unittest.TestCase):
    def git(self, git, notes):
        card = ApprovalCard(lambda *args: None, lambda: None)
        shown(self, card, width=600, height=900)
        card.draw(git_question(git, notes), {'name': 'git', 'arguments': '{}'}, {'title': 'Git', 'ready': True})
        pump_until(lambda: card.details.get_mapped(), WAIT)
        return card

    def test_add_shows_what_it_would_stage_and_that_it_runs_outside_the_sandbox(self):
        runs = f'It would run git add in {WORK}, on this computer and not in the sandbox.'
        sent = 'What it holds will be sent to small on Home.'
        card = self.git({'operation': 'add', 'paths': ['a.txt', 'b.txt'], 'toStage': ['a.txt']},
                        (('where', runs), ('info', 'It would stage: a.txt.'), ('sent', sent)))
        self.assertEqual(styled(card.details, sent), {'warning'})
        shown_texts = texts(card.details)
        self.assertIn(_('Operation: git {0}').format('add'), shown_texts)
        self.assertIn(_('Paths: {0}').format('a.txt, b.txt'), shown_texts)
        self.assertEqual(styled(card.details, runs), {'dim-label'})
        self.assertEqual(styled(card.details, 'It would stage: a.txt.'), {'dim-label'})
        self.assertIn(_('Folder: {0}').format(WORK), card.facts.get_text().split('\n'))

    def test_restore_warns_of_what_it_discards(self):
        discards = 'It would discard the uncommitted changes to these files: a.txt.'
        card = self.git({'operation': 'restore', 'paths': ['a.txt'], 'discarded': ['a.txt']},
                        (f'It would run git restore in {WORK}, on this computer and not in the sandbox.', discards))
        self.assertIn('warning', styled(card.details, discards))

    def test_commit_shows_its_message_as_written(self):
        message = f'Fix the notes\n\n{HOSTILE}'
        card = self.git({'operation': 'commit', 'paths': [], 'message': message},
                        (('where', f'It would run git commit in {WORK}, on this computer and not in the sandbox.'),))
        self.assertIn(_('Message'), texts(card.details))
        self.assertIn(message, texts(card.details))

    def test_a_message_and_paths_with_marks_and_controls_show_their_code_points(self):
        card = self.git({'operation': 'commit', 'paths': ['a\u202eb.txt'], 'message': 'Fix\u202e\x1b[2Jdone'},
                        (('where', f'It would run git commit in {WORK}\u2067, on this computer.'),))
        pump_until(lambda: 'Fix⟨U+202E⟩⟨U+001B⟩[2Jdone' in texts(card.details), WAIT)
        self.assertIn(_('Paths: {0}').format('a⟨U+202E⟩b.txt'), texts(card.details))
        self.assertIn(f'It would run git commit in {WORK}⟨U+2067⟩, on this computer.', texts(card.details))
        raw(self, card)

    def test_switch_creating_a_branch_stash_push_and_pop_and_restore_of_what_is_staged(self):
        runs = ('where', f'It would run git switch in {WORK}, on this computer and not in the sandbox.')
        card = self.git({'operation': 'switch', 'paths': [], 'name': 'topic', 'create': True}, (runs,))
        self.assertIn(_('New branch: {0}').format('topic'), texts(card.details))
        card = self.git({'operation': 'switch', 'paths': [], 'name': 'main'}, (runs,))
        self.assertIn(_('Branch: {0}').format('main'), texts(card.details))
        for action in ('push', 'pop'):
            with self.subTest(action=action):
                card = self.git({'operation': 'stash', 'paths': [], 'action': action}, (runs,))
                self.assertIn(_('Operation: git {0}').format('stash'), texts(card.details))
                self.assertIn(_('Stash: {0}').format(action), texts(card.details))
        card = self.git({'operation': 'restore', 'paths': ['a.txt'], 'staged': True}, (runs,))
        self.assertIn(_('Only what is staged changes: the files themselves are left as they are.'),
                      texts(card.details))
        self.assertFalse([text for text in texts(card.details) if 'discard' in text])

    def test_a_push_shows_its_remote_address_branch_commits_and_that_it_leaves_this_computer(self):
        runs = ('where', f'It would run git push in {WORK}, on this computer and not in the sandbox, and connect to '
                         'example.invalid over the network.')
        every = ('info', 'A push publishes commits, so it is asked about every time: no rule, earlier answer or --yes '
                         'covers it.')
        card = self.git({'operation': 'push', 'remote': 'origin', 'address': 'git@example.invalid:me/x\u202e.git',
                         'transport': 'ssh', 'host': 'example.invalid', 'leaves': True, 'branch': 'main',
                         'commits': 3, 'newBranch': False}, (runs, every))
        wanted = [_('Operation: git {0}').format('push'), _('Remote: {0}').format('origin'),
                  _('Address: {0}').format('git@example.invalid:me/x⟨U+202E⟩.git'), _('Branch: {0}').format('main'),
                  ngettext('{0} commit would be pushed.', '{0} commits would be pushed.', 3).format(3)]
        pump_until(lambda: all(line in texts(card.details) for line in wanted), WAIT)
        leaves = _('It connects to {0}: what it sends leaves this computer.').format('example.invalid')
        self.assertIn('warning', styled(card.details, leaves))
        self.assertEqual(styled(card.details, runs[1]), {'dim-label'})
        self.assertEqual(styled(card.details, every[1]), {'dim-label'})
        raw(self, card)
        card = self.git({'operation': 'push', 'remote': 'origin', 'address': '/srv/remote.git', 'transport': 'file',
                         'host': None, 'leaves': False, 'branch': 'topic', 'commits': 1, 'newBranch': True}, (every,))
        new = ngettext('The remote has no such branch: all {0} commit of it would be pushed.',
                       'The remote has no such branch: all {0} commits of it would be pushed.', 1).format(1)
        pump_until(lambda: new in texts(card.details), WAIT)
        self.assertFalse([text for text in texts(card.details) if 'leaves this computer' in text])

    def test_a_fetch_and_a_pull_show_their_remote_and_address(self):
        card = self.git({'operation': 'fetch', 'remote': 'up\x1b[2J', 'address': 'https://example.invalid/x.git',
                         'transport': 'https', 'host': 'example.invalid', 'leaves': True}, ())
        pump_until(lambda: _('Remote: {0}').format('up⟨U+001B⟩[2J') in texts(card.details), WAIT)
        self.assertIn(_('Address: {0}').format('https://example.invalid/x.git'), texts(card.details))
        self.assertFalse([text for text in texts(card.details) if 'would be pushed' in text])
        raw(self, card)
        card = self.git({'operation': 'pull', 'remote': 'origin', 'address': '/srv/remote.git', 'transport': 'file',
                         'host': None, 'leaves': False, 'branch': 'main'}, ())
        pump_until(lambda: _('Branch: {0}').format('main') in texts(card.details), WAIT)

    def test_notes_that_the_message_does_not_end_with_are_not_split_off(self):
        fields = git_question({'operation': 'add', 'paths': ['a.txt']}, (('info', 'It would stage: a.txt.'),))
        fields['message'] = 'Allow Git to change the repository? Something else.'
        card = ApprovalCard(lambda *args: None, lambda: None)
        shown(self, card, width=600, height=900)
        card.draw(fields, {'name': 'git', 'arguments': '{}'}, {'title': 'Git', 'ready': True})
        pump_until(lambda: card.message.get_mapped(), WAIT)
        self.assertEqual(card.message.get_text(), 'Allow Git to change the repository? Something else.')
        self.assertNotIn('It would stage: a.txt.', texts(card.details))


# What a yes covers in an Ask Before Writing folder (step 9, WP-233; `policy._once`, `rule_words.covers_folder`).
COVERS = ('Allowing this change, once or for this run, also lets this run’s later changes of files in this folder go '
          'through without asking, a commit among them, but not one that also reaches the network, such as a pull.')
# The options of a question asked every time (`policy._ask`, `every`).
EVERY = [option for option in OPTIONS if option['optionId'] in ('allow_once', 'reject_once')]


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class FolderCoverTests(unittest.TestCase):
    """The line that says what allowing a file change covers, only on the question its folder's Ask Before Writing
    asks, by the card's real labels."""

    def card(self, fields, name):
        card = ApprovalCard(lambda *args: None, lambda: None)
        shown(self, card, width=700, height=900)
        card.draw(fields, {'name': name, 'arguments': '{}'}, {'title': name.title(), 'ready': True})
        pump_until(lambda: card.facts.get_mapped() and card.facts.get_text() != '', WAIT)
        return card

    def test_a_change_in_an_ask_folder_says_what_a_yes_covers_and_keeps_both_buttons(self):
        for fields, name in ((write_question(), 'write'),
                             (git_question({'operation': 'commit', 'paths': [], 'message': 'm'}, ()), 'git')):
            with self.subTest(tool=name):
                card = self.card(fields, name)
                pump_until(lambda: COVERS in card.facts.get_text().split('\n'), WAIT)
                self.assertEqual(card.facts.get_text().split('\n').count(COVERS), 1)
                self.assertEqual([button.get_label() for button in card.buttons][:2],
                                 ['Allow Once', 'Allow for This Run'])

    def test_no_other_question_says_it(self):
        pull = {'operation': 'pull', 'remote': 'origin', 'address': '/srv/remote.git', 'transport': 'file'}
        others = {
            'a trusted folder’s network question': (git_question(pull, ()), 'git', {'trust': 'trusted',
                                                                                  'reaches': True}),
            'a pull in an ask folder': (git_question(pull, ()), 'git', {'reaches': True}),
            'a read-only folder': (write_question(), 'write', {'trust': 'read_only'}),
            'a path outside the folders': (write_question(), 'write', {'outside': True, 'folder': None,
                                                                       'trust': None}),
            'a file asked every time': (write_question(), 'write', {'askEvery': True}),
            'a command': (command_question(), 'shell', {}),
        }
        for label, (fields, name, facts) in others.items():
            with self.subTest(label):
                fields['metadata'].update(facts)
                if facts.get('outside') or facts.get('askEvery'):
                    fields['options'] = EVERY
                card = self.card(fields, name)
                self.assertNotIn(COVERS, card.facts.get_text())
        # A web tool's question, which names no folder.
        site = write_question()
        site.update(risk='network', metadata={'asker': 'executor', 'tool': 'fetch', 'alwaysAsk': False,
                                              'site': 'example.org', 'hostId': None, 'model': None})
        card = self.card(site, 'fetch')
        self.assertNotIn(COVERS, card.facts.get_text())


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class OutputTests(unittest.TestCase):
    def note(self):
        timeline = tl.Timeline()
        note = tl.NoteRow(timeline)
        shown(self, note, width=500, height=600)
        return note

    def progress(self, output, call_id='c-1'):
        return {'activityType': 'progress', 'content': {'toolCallId': call_id, 'progress': 1, 'output': output}}

    def shown_output(self, note):
        buffer = note.output.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def test_each_snapshot_replaces_the_one_before_in_one_view_that_follows_the_end(self):
        note = self.note()
        row = tl.Row('t/activity:c-1-progress', tl.NOTE, 't', self.progress('one\n'))
        note.bind(row)
        view = note.output
        self.assertEqual((note.title.get_text(), self.shown_output(note)), (_('Output so far'), 'one\n'))
        self.assertTrue(view.get_monospace() and not view.get_editable())
        self.assertFalse(note.content.get_visible())
        lines = ''.join(f'line {index} {HOSTILE}\n' for index in range(200))
        row.fields = self.progress(lines)
        note.bind(row)
        self.assertIs(note.output, view)
        self.assertEqual(self.shown_output(note), lines)
        adjustment = note.output_window.get_vadjustment()
        # First what it holds grows past the page, then the view reaches its end.
        pump_until(lambda: adjustment.get_upper() > adjustment.get_page_size() + 50, WAIT)
        pump_until(lambda: adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 1, WAIT)
        self.assertGreater(adjustment.get_value(), 0)
        # Scrolled up, it stays where the person put it as more comes; back at the end, it follows again. A move is
        # the person's once the text is laid out: until then the view moves itself.
        pump_until(lambda: not note._settling, WAIT)
        adjustment.set_value(10)
        self.assertFalse(note.output_follows())
        upper = adjustment.get_upper()
        row.fields = self.progress(lines + 'more\n' * 50)
        note.bind(row)
        pump_until(lambda: self.shown_output(note).endswith('more\n') and adjustment.get_upper() > upper + 50, WAIT)
        self.assertEqual(adjustment.get_value(), 10)
        pump_until(lambda: not note._settling, WAIT)
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        self.assertTrue(note.output_follows())
        upper = adjustment.get_upper()
        row.fields = self.progress(lines + 'more\n' * 100)
        note.bind(row)
        pump_until(lambda: adjustment.get_upper() > upper + 50, WAIT)
        pump_until(lambda: adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 1, WAIT)
        # Another note in the same widget shows no output.
        note.bind(tl.Row('t/custom:x', tl.NOTE, 't', {'name': 'log', 'value': {'a': 1}}))
        self.assertFalse(note.output_window.get_visible())
        self.assertTrue(note.content.get_visible())

    def test_the_warning_of_uncommitted_changes_shows_its_words(self):
        note = self.note()
        words = f'The repository in {WORK} has uncommitted changes.'
        note.bind(tl.Row('t/custom:u', tl.NOTE, 't', {'name': ev.UNCOMMITTED, 'value': {'folder': WORK,
                                                                                         'text': words}}))
        self.assertEqual((note.title.get_text(), note.content.get_text()), (_('Uncommitted Changes'), words))
        marked = f'The repository in {WORK}\u202e\x1b has uncommitted changes.'
        note.bind(tl.Row('t/custom:v', tl.NOTE, 't', {'name': ev.UNCOMMITTED, 'value': {'folder': WORK,
                                                                                         'text': marked}}))
        self.assertEqual(note.content.get_text(), f'The repository in {WORK}⟨U+202E⟩⟨U+001B⟩ has uncommitted changes.')
        raw(self, note)

    def test_the_note_of_the_project_s_instructions_shows_its_words_and_never_the_file(self):
        """WP-264: the note at the head of the run, plain, its words alone."""
        note = self.note()
        words = 'Read the project’s instructions, AGENTS.md (12 bytes).'
        note.bind(tl.Row('t/custom:i', tl.NOTE, 't', {'name': ev.INSTRUCTIONS, 'value': {
            'folder': WORK, 'file': 'AGENTS.md', 'bytes': 12, 'cut': False, 'content': 'FILE-TEXT\n', 'text': words}}))
        self.assertEqual((note.title.get_text(), note.content.get_text()), (_('Project Instructions'), words))
        self.assertFalse([label for label in find_labels(note) if 'FILE-TEXT' in label.get_text()])
        self.assertEqual(styled(note, words), {'dim-label'})
        raw(self, note)

    def test_the_note_of_the_skills_offered_shows_its_words_and_no_skill_s(self):
        """WP-298: the note at the head of the run, plain, its words alone."""
        note = self.note()
        words = 'Offered 1 skill.'
        note.bind(tl.Row('t/custom:s', tl.NOTE, 't', {'name': ev.SKILLS, 'value': {
            'form': 'whole', 'content': 'BLOCK-TEXT', 'count': 1, 'left': 0, 'text': words,
            'skills': [{'name': 'sums', 'description': 'SKILL-TEXT', 'place': 'library', 'folder': WORK}]}}))
        self.assertEqual((note.title.get_text(), note.content.get_text()), (_('Skills'), words))
        self.assertFalse([label for label in find_labels(note)
                          if 'BLOCK-TEXT' in label.get_text() or 'SKILL-TEXT' in label.get_text()])
        self.assertEqual(styled(note, words), {'dim-label'})
        raw(self, note)

    def test_the_note_of_the_skills_tureen_loaded_shows_its_words_and_no_skill_s(self):
        """WP-300: the note where they were loaded, plain, its words alone."""
        note = self.note()
        words = 'Loaded the skill sums.'
        note.bind(tl.Row('t/custom:g', tl.NOTE, 't', {'name': ev.SKILLS_GIVEN, 'value': {
            'content': 'SKILL-TEXT', 'given': ['sums'], 'left': [], 'more': 0, 'text': words}}))
        self.assertEqual((note.title.get_text(), note.content.get_text()), (_('Skills'), words))
        self.assertFalse([label for label in find_labels(note) if 'SKILL-TEXT' in label.get_text()])
        self.assertEqual(styled(note, words), {'dim-label'})
        raw(self, note)

    def test_output_shows_marks_and_controls_as_code_points_and_keeps_tabs_and_newlines(self):
        note = self.note()
        note.bind(tl.Row('t/activity:c-1-progress', tl.NOTE, 't', self.progress('a\tb\u202ec\x1b[0m\r\nd\n')))
        self.assertEqual(self.shown_output(note), 'a\tb⟨U+202E⟩c⟨U+001B⟩[0m\nd\n')


class Reads:
    """An engine's read of an artifact's bytes, on a worker of its own, counted."""

    def __init__(self, data):
        self.data, self.asked = data, []

    def read(self, artifact_id):
        self.asked.append(artifact_id)
        return self.data

    def submit(self, work):
        threading.Thread(target=work, daemon=True).start()
        return True


def result_fields(name, result, facts=None, artifact=None, ending=ev.ENDED_OK):
    ours = {}
    if facts is not None:
        ours['facts'] = facts
    if artifact is not None:
        ours.update(artifact=f'text#{artifact}', artifactUrl=f'tureen:artifact/{artifact}')
    return {'name': name, 'arguments': '{}', 'state': rd.CALL_ANSWERED, 'result': result, 'ending': ending,
            'metadata': {ev.TUREEN: ours}}


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class StepResultTests(unittest.TestCase):
    def setUp(self):
        self.reads = Reads(b'the whole <b>text</b>\n')
        self.renderers = tool_view.tool_renderers(self.reads.read, self.reads.submit)

    def draw(self, fields):
        made = self.renderers[fields['name']](fields)
        shown(self, made, width=700, height=700)
        return made

    def open_whole(self, made, label):
        button = next(widget for widget in all_widgets(made) if isinstance(widget, Gtk.Button)
                      and widget.get_label() == label)
        button.emit('clicked')
        pump_until(lambda: getattr(button, 'dialog', None) is not None and button.dialog.loaded, WAIT)
        dialog = button.dialog
        buffer = dialog.view.get_buffer()
        self.assertEqual(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True), dialog.text)
        dialog.close()
        return dialog

    def test_a_file_step_shows_its_diff_and_opens_the_whole(self):
        fields = result_fields('edit', 'Edited notes.txt: 1 line added, 1 removed.\n\n' + DIFF, artifact=DIFF_ID)
        made = self.draw(fields)
        self.assertIn('Edited notes.txt: 1 line added, 1 removed.', texts(made))
        view = next(widget for widget in all_widgets(made) if widget.has_css_class('diff-view'))
        self.assertIn(('+TWO', 'diff-added'), json_view.diff_lines(view.get_parent().get_parent()))
        dialog = self.open_whole(made, _('Open Whole Diff'))
        self.assertEqual((dialog.text, self.reads.asked), ('the whole <b>text</b>\n', [DIFF_ID]))

    def test_the_whole_shows_marks_and_controls_as_code_points(self):
        self.reads.data = 'all \u202eof\x1b it\n'.encode()
        made = self.draw(result_fields('edit', 'Edited notes.txt: 1 line added, 1 removed.\n\n' + DIFF,
                                       artifact=DIFF_ID))
        dialog = self.open_whole(made, _('Open Whole Diff'))
        self.assertEqual(dialog.text, 'all ⟨U+202E⟩of⟨U+001B⟩ it\n')

    def test_a_file_step_with_no_diff_in_its_result_shows_its_words(self):
        made = self.draw(result_fields('write', 'Wrote new.txt: 3 lines.', artifact=None))
        self.assertEqual(texts(made), ['Wrote new.txt: 3 lines.'])
        self.assertFalse([widget for widget in all_widgets(made) if isinstance(widget, Gtk.Button)])

    def test_a_command_step_says_how_it_ended_and_opens_its_whole_output(self):
        facts = {'where': 'in a sandbox', 'contained': True, 'network': False, 'exitCode': 2, 'signal': None,
                 'timedOut': False, 'cancelled': False, 'stoppable': True, 'left': [], 'seconds': 3.2,
                 'outputBytes': 9000}
        made = self.draw(result_fields('shell', 'Exit code 2. It ran in a sandbox.\nthe end', facts, artifact=OUTPUT_ID))
        shown_texts = texts(made)
        self.assertIn(_('Exit code {0}').format(2), shown_texts)
        self.assertIn(_('It ran in a sandbox with no network.'), shown_texts)
        self.assertIn(ngettext('It took {0} second.', 'It took {0} seconds.', 3).format(3), shown_texts)
        self.assertIn('warning', styled(made, _('Exit code {0}').format(2)))
        self.open_whole(made, _('Open Whole Output'))

    def test_a_command_that_ran_a_skill_s_script_says_whose_it_is(self):
        facts = {'where': 'here', 'contained': True, 'network': False, 'exitCode': 0, 'skill': 'su\u202ems',
                 'script': 'say.sh', 'isScript': True, 'moreFiles': 0}
        words = _('Runs a script of the skill {0}').format('su⟨U+202E⟩ms')
        for tool in ('shell', 'command'):
            self.assertIn(words, texts(self.draw(result_fields(tool, 'Exit code 0.', facts))))
            plain = texts(self.draw(result_fields(tool, 'Exit code 0.', {'contained': True, 'exitCode': 0})))
            self.assertFalse([text for text in plain if 'su' in text])

    def test_a_command_stopped_at_its_limit_not_contained_that_left_processes_says_each(self):
        facts = {'where': 'on this computer', 'contained': False, 'network': True, 'exitCode': None, 'signal': 15,
                 'timedOut': True, 'cancelled': False, 'stoppable': False, 'left': [41, 42], 'seconds': 0.2}
        made = self.draw(result_fields('shell', 'It was stopped.', facts))
        shown_texts = texts(made)
        for words in (_('Stopped at its time limit.'), _('Ended by signal {0}').format(15),
                      _('It ran on this computer, not contained.'), _('It took less than a second.'),
                      ngettext('{0} process it started was still running as it ended, and may stay until it ends by '
                               'itself.', '{0} processes it started were still running as it ended, and may stay '
                               'until they end by themselves.', 2).format(2)):
            self.assertIn(words, shown_texts)
        cancelled = self.draw(result_fields('shell', 'Stopped.', {'cancelled': True, 'contained': True,
                                                                  'network': True}))
        self.assertIn(_('Stopped before it finished: the call was cancelled.'), texts(cancelled))
        self.assertIn(_('It ran in a sandbox with the network on.'), texts(cancelled))

    def test_a_git_step_names_its_operation_and_that_it_ran_outside_the_sandbox(self):
        facts = {'operation': 'commit', 'where': 'on this computer', 'exitCode': 0, 'seconds': 1.0}
        made = self.draw(result_fields('git', '[main 1a2b3c] Fix', facts))
        shown_texts = texts(made)
        self.assertIn(_('Operation: git {0}').format('commit'), shown_texts)
        self.assertIn(_('It ran on this computer, outside the sandbox.'), shown_texts)
        self.assertEqual(styled(made, _('Exit code {0}').format(0)), {'dim-label'})

    def test_a_skill_s_step_shows_its_name_place_or_file_and_its_text_only_when_opened(self):
        """WP-299: the text the model read, which others wrote, is behind Show more, set as it is opened."""
        search = {'query': 'trip <b>report</b>', 'matched': 3}
        for name, facts, words in (
                ('load_skill', {'skill': 'sums', 'where': '~/.agents/skills', 'loaded': True},
                 [_('Skill: {0}').format('sums'), _('Kept in: {0}').format('~/.agents/skills')]),
                ('load_skill', {'skill': 'sums', 'where': '/srv/a\u202eb', 'already': True},
                 [_('Skill: {0}').format('sums'), _('Kept in: {0}').format('/srv/a⟨U+202E⟩b'), _('Already loaded.')]),
                ('read_skill_resource', {'skill': 'sums', 'where': '~/.agents/skills', 'path': 'references/a.md'},
                 [_('Skill: {0}').format('sums'), _('File: {0}').format('references/a.md'),
                  _('Kept in: {0}').format('~/.agents/skills')]),
                ('search_skills', search, [_('Search query: {0}').format(search['query']),
                                           ngettext('Found {0} skill.', 'Found {0} skills.', 3).format(3)])):
            with self.subTest(name=name, facts=facts):
                made = self.draw(result_fields(name, 'SKILL-TEXT <b>x</b>\u202e', facts))
                expander = next(widget for widget in all_widgets(made) if isinstance(widget, Gtk.Expander))
                self.assertEqual([said for said in texts(made) if said != _('Show more')], words)
                self.assertIsNone(expander.get_child())
                expander.set_expanded(True)
                view = next(widget for widget in all_widgets(expander) if isinstance(widget, Gtk.TextView))
                buffer = view.get_buffer()
                self.assertEqual(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True),
                                 'SKILL-TEXT <b>x</b>⟨U+202E⟩')
                self.assertEqual(expander.get_label(), _('Show less'))

    def test_a_skill_s_step_that_failed_shows_its_words(self):
        for facts in (None, {'skill': 'sums'}):
            made = self.draw(result_fields('load_skill', 'There is no skill named x.', facts, ending=ev.ENDED_ERROR))
            self.assertEqual(texts(made), ['There is no skill named x.'])


if __name__ == '__main__':
    unittest.main()
