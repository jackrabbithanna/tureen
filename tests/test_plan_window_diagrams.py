"""Diagrams in the plan's window (step 20, WP-398): one that changed between two versions as two pictures, each turned to its
source, and a comment on a diagram: made in its bar, listed, gone to, sent, and marked where a later version has it no
longer; and the plan saved with its diagrams as pictures in files (WP-399). A real window over a real engine with the real renderer, the host's chat scripted. Needs a display and
JavaScriptCore."""
from gettext import gettext as _, ngettext
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib, Gtk

from src import plan_comments, plan_compare
from src.diagram_block import DiagramBlock
from src.drafts import read_draft
from src.markdown_syntax import diagrams
from src.markdown_view import MarkdownView
from src.widgets import plan_window as pw
from src.widgets.plan_comment_list import emptied, pieces, selectable
from test_agent_view import WAIT
from test_chat_view import find
from test_diagram_block import DRAWN, fenced, pictured
from test_plan_window import PlanWindowCase
from test_ui import pump_until

FLOW = 'flowchart TD\n  A[Read] --> B[Sort]'
OTHER = 'flowchart LR\n  shop([Web shop]) ==> bank{"Is it paid?"}\n  bank -- yes --> post[(Depot)]'
TALK = 'sequenceDiagram\n  Ann->>Bob: Hello'
FAULTY = 'flowchart TD\n  A --> end'
LONG = '\n\n'.join(['What it does, and why. ' * 40] * 6)
FIRST = f'# Tidy\n\nThe notes.\n\n## Steps\n\n{fenced(FLOW)}\n\n## Calls\n\n{fenced(TALK)}\n\nDone.'
SECOND = FIRST.replace(FLOW, OTHER)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanDiagramTests(PlanWindowCase):

    def block(self, widget, source):
        """The block of a diagram under `widget`, once its picture is shown."""
        def found():
            return next((each for each in find(widget, DiagramBlock) if each.source == source and pictured(each)), None)
        pump_until(lambda: found() is not None, timeout=DRAWN)
        return found()

    def comment(self, plan, block, said):
        """A comment on a diagram, by the button in its bar: its row."""
        count = len(plan.listed.rows)
        self.click(block.offered)
        pump_until(lambda: plan.form.words.get_mapped() and plan.form.words.is_focus(), timeout=WAIT)
        plan.form.words.get_buffer().set_text(said)
        self.click(plan.form.add)
        pump_until(lambda: len(plan.listed.rows) == count + 1, timeout=WAIT)
        return plan.listed.rows[-1]

    def test_the_diagrams_of_a_text_are_read_as_they_are_drawn(self):
        text = f'- item\n  {fenced("one")}\n~~~~ Mermaid x\ntwo\n```\n~~~\n~~~~\n{fenced("no", "text")}\n```mermaid\nopen\n'
        self.assertEqual([block.source for block in find(MarkdownView(text), DiagramBlock)], diagrams(text))

    def test_a_diagram_that_changed_is_two_pictures_and_each_is_turned_to_its_source(self):
        tab, plan = self.written(FIRST, SECOND)
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        change, = plan.changes
        self.assertEqual(change.entry.mark, plan_compare.CHANGED)
        now = self.block(change.view, OTHER)
        change.before.set_expanded(True)
        pump_until(lambda: change.before.get_child() is not None, timeout=WAIT)
        before = self.block(change.before.get_child(), FLOW)
        self.assertNotEqual(now.picture.size, before.picture.size)
        for block in (now, before):
            self.click(block.show_source)
            pump_until(lambda: block.code.get_mapped() and not block.picture.get_mapped(), timeout=WAIT)
            self.assertEqual(block.code._raw_code, block.source)
        self.assertTrue(now.code.get_mapped() and before.code.get_mapped())
        self.click(before.show_source)
        pump_until(lambda: pictured(before), timeout=DRAWN)
        # The version shown takes comments, the one before does not; nor does a diagram anywhere else.
        self.assertIsNotNone(now.offered)
        self.assertIsNone(before.offered)
        self.assertIsNotNone(self.block(plan.changed, TALK).offered)

    def test_a_diagram_is_commented_listed_gone_to_and_sent(self):
        tab, plan = self.written(FIRST.replace('The notes.', LONG))
        block = self.block(plan.view, FLOW)
        self.assertEqual(block.offered.get_label(), _('Comment'))
        row = self.comment(plan, block, ' And back? ')
        made = {'quote': FLOW, 'heading': 'Steps', 'version': 1, 'text': 'And back?', 'diagram': True}
        self.assertEqual(plan.comments.all, [made])
        self.assertEqual([row.quote.get_text(), row.under.get_text(), row.gone.get_visible()],
                         [plan_comments.folded(FLOW), 'Steps', False])
        self.assertEqual(self.comment(plan, self.block(plan.view, TALK), 'Who?').under.get_text(), 'Calls')
        # Its words can be selected while the source is shown, and are a passage's.
        self.assertIn(plan.menu, [part.get_extra_menu() for part in selectable(plan._views) if isinstance(part, Gtk.TextView)])
        # Gone to, as a picture and as its source.
        adjustment = plan.scrolled.get_vadjustment()
        for shown in (block.picture, block.code):
            if shown is block.code:
                self.click(block.show_source)
            pump_until(shown.get_mapped, timeout=DRAWN)
            adjustment.set_value(0)

            def there(shown=shown):
                top = self.top(plan, shown)
                if adjustment.get_value() > 0 and 0 <= top + 20 <= plan.scrolled.get_height():
                    return True
                plan.listed.rows[0].activate()
                return False
            pump_until(there, timeout=WAIT)
        # Kept with the session's draft, and sent with its mark.
        pump_until(lambda: tab.draft.idle and not tab.draft.dirty, timeout=WAIT)
        self.assertEqual(read_draft(self.runtime.engine, tab.strategy.chat_id)['settings']['planComments'][0], made)
        self.click(plan.listed.send)
        said = tab.chat_input.entry.read_draft()
        self.assertIn('1. On the diagram "flowchart TD A[Read] --> B[Sort]" (under "Steps"):\nAnd back?', said)
        self.assertIn('2. On the diagram "sequenceDiagram Ann->>Bob: Hello" (under "Calls"):\nWho?', said)

    def test_the_focus_leaves_the_comments_before_their_rows_go(self):
        """GTK moves the focus of a removed row after the next frame, and reads the freed row where a label that can be
        selected comes next, as the plan's words do: the list hands the focus on before it takes its rows out."""
        tab, plan = self.written(FIRST)
        row = self.comment(plan, self.block(plan.view, FLOW), 'And back?')
        self.assertTrue(row.grab_focus())
        self.assertIs(plan.get_focus(), row)
        pump_until(lambda: tab.draft.idle and not tab.draft.dirty, timeout=WAIT)
        self.click(plan.listed.send)
        self.assertEqual(plan.listed.rows, [])
        self.assertIsNone(row.get_parent())
        # At once, with no frame between: nothing of the row is the window's focus by now.
        self.assertIs(plan.get_focus(), plan.listed.whole if plan.listed.whole.get_mapped() else None)
        # The contents' rows the same, which a version drawn again takes out.
        heading = plan.contents.get_row_at_index(0)
        self.assertTrue(heading.grab_focus())
        emptied(plan.contents, plan.scrolled)
        self.assertIs(plan.get_focus(), plan.scrolled)

    def test_a_diagram_a_later_version_has_no_longer_is_marked_and_one_it_has_is_not(self):
        tab, plan = self.written(FIRST, SECOND)
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.comment(plan, self.block(plan.view, FLOW), 'And back?')
        self.comment(plan, self.block(plan.view, TALK), 'Who?')
        self.choose(plan.choice, 2)
        self.shows(tab, 2)
        gone, there = plan.listed.rows
        self.assertEqual((gone.gone.get_text(), gone.gone.get_visible()), (_('Not in version {n}.').format(n=2), True))
        self.assertFalse(there.gone.get_visible())
        self.assertIn('(under "Steps", written on version 1 and not in version 2)',
                      plan_comments.message(plan.comments.all, 2, plan._drawn_text))
        # As pictures or not, the text they are looked for in is the same.
        self.block(plan.view, TALK)
        self.assertEqual('\n'.join(piece.text for piece in pieces(plan._views)), plan._drawn_text)

    def test_the_bar_is_as_it_is_everywhere_else_where_no_comment_is_offered(self):
        tab, plan = self.written(FIRST.replace(TALK, FAULTY))
        # A faulty one has no bar: its source is there to select.
        faulty = next(each for each in find(plan.view, DiagramBlock) if each.source == FAULTY)
        pump_until(lambda: faulty.fault is not None and faulty.code.get_mapped(), timeout=DRAWN)
        self.assertFalse(faulty.bar.get_mapped())
        plan.close()
        tab.rows.comments = None  # as on the Activity window's page of a session
        plan = self.open_from_page(tab, 1)
        block = self.block(plan.view, FLOW)
        self.assertIsNone(block.offered)
        self.assertEqual(find(block.bar, Gtk.Button)[-1].get_label(), _('Open'))

    def test_a_version_with_a_diagram_that_is_drawn_is_saved_with_pictures_beside_it(self):
        first = FIRST.replace(TALK, FAULTY)
        tab, plan = self.written(first, f'# Tidy\n\n{fenced(FAULTY)}', '# Tidy\n\nNo diagram.')
        # Neither a version with no diagram nor one whose only diagram is faulty has the menu.
        for version, offered in ((3, False), (2, False), (1, True)):
            self.choose(plan.choice, version)
            self.shows(tab, version)
            pump_until(lambda version=version: version in plan._draws and plan.save_menu.get_visible() == plan._draws[version],
                       timeout=DRAWN)
            self.assertEqual((plan.save_menu.get_visible(), plan.save.get_visible()), (offered, not offered))
        kinds = plan.save_menu.get_menu_model()
        self.assertEqual([kinds.get_item_attribute_value(at, 'label').get_string() for at in range(kinds.get_n_items())],
                         [_('As Written'), _('With SVG Images'), _('With PNG Images')])
        folder = tempfile.mkdtemp(prefix='tureen-plan-', dir=os.environ['HOME'])
        self.addCleanup(shutil.rmtree, folder, True)
        place, said, asked = [folder], [], []

        def select(dialog, parent, cancel, done):
            asked.append(parent)
            done(dialog, None)

        def selected(dialog, result):
            if place[0] is None:
                raise GLib.Error('Dismissed by user')
            return Gio.File.new_for_path(place[0])

        def save(kind, count):
            self.assertTrue(plan.save_menu.activate_action('saving.save', GLib.Variant('s', kind)))
            pump_until(lambda: len(said) == count, timeout=DRAWN)
        left = ngettext('{0} diagram stays as Mermaid text.', '{0} diagrams stay as Mermaid text.', 1).format(1)
        where = os.path.basename(folder)
        with patch.object(Gtk.FileDialog, 'select_folder', select), patch.object(
                Gtk.FileDialog, 'select_folder_finish', selected), \
                patch.object(pw, 'toast', lambda widget, words: said.append(words)):
            save('svg', 2)
            save('png', 4)
            self.assertEqual(said, [_('Plan saved as {0} in {1}').format('Tidy.md', where), left,
                                    _('Plan saved as {0} in {1}').format('Tidy-2.md', where), left])
            self.assertEqual(sorted(os.listdir(folder)), ['Tidy-1.svg', 'Tidy-2-1.png', 'Tidy-2.md', 'Tidy.md'])
            self.assertEqual((Path(folder) / 'Tidy.md').read_text(encoding='utf-8'),
                             first.replace(fenced(FLOW), '![Diagram (flowchart)](Tidy-1.svg)'))
            # A folder that is not there is said in words, and a choice walked away from says nothing.
            place[0] = os.path.join(folder, 'none such')
            save('svg', 5)
            self.assertTrue(said[4].startswith(_('The plan could not be saved: {0}').split('{')[0]))
            place[0] = None
            save('svg', 5)
        self.assertEqual(asked, [plan] * 4)
        with patch.object(plan, 'save_as') as plain:
            plan.save_menu.activate_action('saving.save', GLib.Variant('s', ''))
        plain.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
