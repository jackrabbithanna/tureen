"""The named diagrams of a session (step 20, WP-401) where a person sees them: the list on the Plan page and on the Activity
window's page of a session, the timeline's line, the diagram's window with its versions, and the plan that shows one by its
name. A real window over a real engine with the real renderer, the host's chat scripted. Needs a display and
JavaScriptCore."""
from gettext import gettext as _
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from src import plan_comments, run_words
from src.diagram_block import DiagramBlock
from src.engine import records as rec
from src.markdown_view import MarkdownView
from src.named_diagrams import Shown
from src.settings_policy import PLAN_FIRST
from src.widgets import project_windows
from src.widgets import timeline as tl
from test_agent_view import WAIT, answer, calls
from test_chat_view import find
from test_diagram_block import DRAWN, pictured
from test_diagram_window import at_its_zoom
from test_plan_window import PlanWindowCase, write
from test_ui import pump_until

FLOW = 'flowchart TD\n  A[Read] --> B[Sort]'
WIDE = 'flowchart LR\n  ' + ' --> '.join(f'n{n}[A step that takes its time {n}]' for n in range(9))
TALL = 'flowchart TD\n  ' + ' --> '.join(f'n{n}[A step {n}]' for n in range(14))


def draw(source, name='flow', title='The flow', **fields):
    """A call of `draw_diagram`."""
    return {'function': {'name': 'draw_diagram', 'arguments': {'name': name, 'source': source, 'title': title, **fields}}}


class NamedCase(PlanWindowCase):

    def drew(self, *turns, hold=None):
        """A tab whose run made each of `turns`' calls in turn; ended, unless one is held."""
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(*(calls(turn) for turn in turns), answer('Drawn.'), hold=hold)
        self.begin(tab, 'Draw it.')
        if hold is None:
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
        return tab

    def listed(self, tab, *subtitles):
        """The Plan page's list, once it says these."""
        self.show_panel(tab, 'plan')
        found = tab.plan_page.diagrams
        pump_until(lambda: [row.get_subtitle() for row in found.rows] == list(subtitles)
                   and (found.get_mapped() or not subtitles), timeout=WAIT)
        return found

    def at(self, window, version, against=None, timeout=DRAWN):
        """The window once it shows a version, and another beside it, all that has a picture drawn at the zoom shown."""
        def there():
            sides = [side for side in (window.side, window.other) if side is not None]
            return (window.get_mapped() and window.named.drawn == (version, against)
                    and all(side.fault.get_visible() or not side.waiting.get_visible() and at_its_zoom(side.view)
                            for side in sides)
                    and len({side.view.zoom for side in sides if side.shows}) <= 1)
        pump_until(there, timeout=timeout)
        return window

    def opened_at(self, tab, version, name='flow'):
        pump_until(lambda: name in tab.rows.diagram_windows, timeout=WAIT)
        return self.at(tab.rows.diagram_windows[name], version)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ListTests(NamedCase):

    def test_the_page_lists_them_newest_first_and_the_line_and_open_show_the_version(self):
        tab = self.drew(draw(FLOW), draw(FLOW, 'other', 'Another'), draw(WIDE), draw(FLOW, 'gone'), draw('', 'gone'))
        found = self.listed(tab, _('{0} · version {1}').format('flow', 2), _('{0} · version {1}').format('other', 1))
        self.assertEqual([row.get_title() for row in found.rows], ['The flow', 'Another'])
        self.click(found.buttons[0])
        window = self.opened_at(tab, 2)
        self.assertEqual((window.get_title(), window.get_transient_for()), ('The flow', tab.get_root()))
        # The timeline's line, whose words are the newest version's, opens the same window at it.
        self.choose(window.named.choice, 1)
        self.at(window, 1)
        line = next(row for row in self.rows(tab, tl.NOTE) if run_words.diagram_version_written(row.fields) == ('flow', 2))
        widget = self.widget(tab, line)
        pump_until(widget.open.get_mapped, timeout=WAIT)
        self.assertIn(_('Diagram drawn, version {0}: {1}').format(2, 'The flow'), widget.title.get_text())
        self.click(widget.open)
        self.assertIs(self.at(window, 2), window)
        self.assertEqual(list(tab.rows.diagram_windows), ['flow'])

    def test_the_sub_agent_that_drew_it_is_named_and_none_leaves_nothing(self):
        window, _first = self.window()
        page = self.tab(window).plan_page
        page.show_diagrams([{'name': 'flow', 'title': 'The <b>flow</b>', 'version': 3, 'versions': [
            {'version': 3, 'by': {'id': 'a', 'name': 'Reader'}}, {'version': 2}]}])
        self.assertTrue(page.diagrams.get_visible())
        self.assertEqual((page.diagrams.rows[0].get_title(), page.diagrams.rows[0].get_subtitle()),
                         ('The <b>flow</b>', _('{0} · version {1}, by {2}').format('flow', 3, 'Reader')))
        page.show_diagrams([])
        self.assertFalse(page.diagrams.get_visible())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class VersionTests(NamedCase):

    def test_the_versions_and_one_that_removed_it(self):
        tab = self.drew(draw(FLOW), draw(''), draw(TALL))
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 3)
        named = window.named
        self.assertEqual(named.choice.listed, [
            (3, _('Version {n} ({words})').format(n=3, words=_('newest'))),
            (2, _('Version {n} ({words})').format(n=2, words=_('removed'))), (1, _('Version {n}').format(n=1))])
        self.choose(named.choice, 2)
        self.at(window, 2)
        self.assertEqual((window.fault.get_text(), window.picture.get_visible(), window.save_as.get_sensitive()),
                         (_('The diagram was removed here.'), False, False))
        # Compared with one that has it, the other is drawn alone, and the buttons zoom that.
        self.choose(named.compared, 1)
        self.at(window, 2, 1)
        self.assertEqual((window.fault.get_visible(), window.other.source), (True, FLOW))
        self.click(window.zoom_in)
        self.at(window, 2, 1)
        self.assertEqual(window.other.view.zoom, 1.25)
        self.choose(named.compared, None)
        self.choose(named.choice, 1)
        self.at(window, 1)
        self.assertEqual((window.source, window.fault.get_visible(), window.save_as.get_sensitive()), (FLOW, False, True))
        # Open again presents it, at the version asked for.
        tab.rows.open_diagram('flow', 3)
        self.assertIs(self.opened_at(tab, 3), window)

    def test_two_are_compared_as_pictures_held_together_and_by_their_lines(self):
        tab = self.drew(draw(TALL), draw(WIDE))
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 2)
        self.choose(window.named.compared, 1)
        self.at(window, 2, 1)
        one, two = window.view, window.other.view
        self.assertEqual([window.side.heading.get_text(), window.other.heading.get_text()],
                         [_('Version {n} ({words})').format(n=2, words=_('newest')), _('Version {n}').format(n=1)])
        self.assertIs(window.sides.get_first_child(), window.other)
        self.assertAlmostEqual(one.zoom, min(one._fits(), two._fits()))
        window.beside.set_active(True)
        self.assertTrue(window.diff_part.get_visible() and not window.source_part.get_visible())
        lines = window.diff.text()
        self.assertEqual(lines[:2], ['--- ' + _('Version {n}').format(n=1), '+++ ' + _('Version {n}').format(n=2)])
        self.assertIn('-flowchart TD', lines)
        self.assertIn('+flowchart LR', lines)
        window.beside.set_active(False)
        # Zoomed together, by the buttons and from either; moved to the same share of the way.
        self.click(window.own_size)
        self.at(window, 2, 1)
        self.assertEqual((one.zoom, two.zoom, one.fitting, two.fitting), (1.0, 1.0, False, False))
        for lead, other in ((one, two), (two, one)):
            for name in ('hadjustment', 'vadjustment'):
                its, mine = getattr(lead, name), getattr(other, name)
                way = its.get_upper() - its.get_page_size()
                if way > 1:
                    its.set_value(way / 2)
                    if mine.get_upper() - mine.get_page_size() > 1:
                        self.assertAlmostEqual(mine.get_value() / (mine.get_upper() - mine.get_page_size()), 0.5, places=3)
        two.zoom_by(1)
        self.assertEqual((one.zoom, two.zoom), (1.25, 1.25))
        self.click(window.fit)
        self.at(window, 2, 1)
        self.assertTrue(one.fitting and two.fitting and one.zoom < 1)
        # And alone again.
        self.choose(window.named.compared, None)
        self.at(window, 2)
        self.assertEqual((window.other, one.partner, window.source_part.get_visible()), (None, None, True))
        self.assertFalse(window.side.heading.get_visible())

    def test_two_together_are_drawn_within_the_one_bound(self):
        tab = self.drew(draw(TALL), draw(WIDE))
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 2)
        self.choose(window.named.compared, 1)
        self.at(window, 2, 1)
        asked = []
        with patch('src.widgets.diagram_window.SURFACE_PIXELS', 40000):
            for view in (window.view, window.other.view):
                draws = view._draw
                view._draw = lambda part, draws=draws: (asked.append(part), draws(part))
            window.view.zoom_to(3.0)
            pump_until(lambda: len({part.of for part in asked}) and len(asked) >= 2, timeout=DRAWN)
        self.assertLessEqual(max(part.wide * part.high for part in asked), 20000)

    def test_a_version_written_meanwhile_is_offered_and_not_drawn_in_its_place(self):
        go = threading.Event()
        self.addCleanup(go.set)
        tab = self.drew(draw(FLOW), draw(TALL), hold=(1, go))
        pump_until(lambda: tab.rows.timeline is not None and any(
            run_words.diagram_version_written(row.fields) for row in self.rows(tab, tl.NOTE)), timeout=WAIT)
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 1)
        view = window.view
        view.zoom_to(1.5)
        go.set()
        pump_until(window.named.banner.get_revealed, timeout=WAIT)
        self.assertEqual(window.named.banner.get_title(), _('Version {n} has been written.').format(n=2))
        self.assertEqual((window.source, window.named.drawn, view.zoom), (FLOW, (1, None), 1.5))
        window.named.banner.emit('button-clicked')
        self.at(window, 2)
        self.assertEqual((window.source, view.zoom, window.named.banner.get_revealed()), (TALL, 1.5, False))

    def test_the_version_shown_is_the_one_saved(self):
        tab = self.drew(draw(FLOW), draw(TALL))
        tab.rows.open_diagram('flow', 1)
        window = self.opened_at(tab, 1)
        with patch('src.widgets.diagram_window.save_diagram') as save:
            window.save_as.activate_action('diagram.save', GLib.Variant('s', 'svg'))
        self.assertEqual(save.call_args.args[1:4], ('svg', FLOW, 'The flow'))

    def test_it_closes_with_the_tab_and_once_the_session_is_gone(self):
        tab = self.drew(draw(FLOW))
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 1)
        tab.rows.close_windows()
        self.assertTrue(window.closed)
        self.assertEqual(tab.rows.diagram_windows, {})
        tab.rows.open_diagram('flow')
        window = self.opened_at(tab, 1)
        window.named.engine = SimpleNamespace(get_session=lambda _params: None, unsubscribe=tab.rows.engine.unsubscribe)
        window.named._read()
        pump_until(lambda: window.closed, timeout=WAIT)


NAMED = '# Tidy\n\nThe notes.\n\n## Steps\n\n```diagram\nflow\n```\n\nDone.\n'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanTests(NamedCase):

    def block(self, widget, source):
        """The block drawn of a source under `widget`."""
        def found():
            return next((each for each in find(widget, DiagramBlock) if each.source == source and pictured(each)), None)
        pump_until(lambda: found() is not None, timeout=DRAWN)
        return found()

    def test_a_view_that_knows_no_session_shows_the_block_as_code_and_an_unknown_name_says_so(self):
        view = MarkdownView(NAMED)
        self.assertEqual(find(view, DiagramBlock), [])
        self.assertEqual([each._raw_code for each in find(view, Gtk.Box) if hasattr(each, '_raw_code')], ['flow'])
        view.set_names({})  # not read yet
        block, = find(view, DiagramBlock)
        self.assertEqual((block.source, block.whole, block.said.get_visible()), ('flow', False, False))
        view.set_names({'flow': None})
        block, = find(view, DiagramBlock)
        self.assertEqual((block.code.get_visible(), block.bar.get_visible(), block.said.get_text()),
                         (True, False, _('This session has no diagram named {0}.').format('flow')))
        view.set_names({'flow': Shown('flow', 1, FLOW, 'The flow', 3)})
        block, = find(view, DiagramBlock)
        self.assertEqual((block.source, block.whole, block.said.get_text()),
                         (FLOW, True, _('As approved: version {0}. Version {1} is newer.').format(1, 3)))

    def test_the_page_and_the_window_draw_it_at_its_newest_version_and_again_as_it_is_drawn_again(self):
        go = threading.Event()
        self.addCleanup(go.set)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(draw(FLOW)), calls(write(NAMED)), calls(draw(TALL)), answer('Done.'), hold=(2, go))
        self.begin(tab, 'Plan it.')
        pump_until(lambda: tab.plan_page.document is not None, timeout=WAIT)
        plan = self.open_from_page(tab, 1)
        self.block(tab.plan_page.document_text, FLOW)
        self.block(plan.view, FLOW)
        go.set()
        block = self.block(plan.view, TALL)
        self.block(tab.plan_page.document_text, TALL)
        self.assertFalse(block.said.get_visible())
        self.assertEqual(plan.shown, 1)
        # Its Open is the diagram's own window, with its versions.
        self.click(block.open)
        self.assertEqual(len(self.opened_at(tab, 2).named.versions), 2)
        # Copy is the document as it was written; a saved one stands alone.
        self.assertEqual(plan.text(), NAMED)
        self.assertEqual(plan._standing(), NAMED.replace('```diagram\nflow\n```', f'```mermaid\n{TALL}\n```'))
        with patch('src.widgets.plan_window.choose_save') as save:
            plan.save_as()
        self.assertEqual(save.call_args.args[4].decode(), plan._standing())
        pump_until(plan.save_menu.get_visible, timeout=DRAWN)  # with images too

    def test_a_diagram_of_the_project_is_drawn_where_the_session_has_none_of_the_name_and_again_as_that_is_drawn_again(self):
        """WP-468, WP-469: on the page and in the plan's window, as somebody else draws and removes it."""
        engine = self.runtime.engine
        window, _first = self.window()
        tab = self.tab(window)
        project = engine.put_project({'name': 'Heron'})['project']['id']
        pump_until(lambda: tab.project.directory.project(project) is not None, timeout=WAIT)
        tab.project.put(project)
        self.scripted(calls(write(NAMED)), answer('Done.'))
        self.begin(tab, 'Plan it.')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        plan = self.open_from_page(tab, 1)
        task = self.newest(tab)

        def drawn(source, title='The <b>flow</b> & more'):
            engine.write(lambda: engine.project_diagram_store.write(project, 'flow', lambda _newest: (title, source), tab.strategy.chat_id, task))
            engine._diagrams_changed(project, ['flow'])

        def says():
            blocks = [*find(plan.view, DiagramBlock), *find(tab.plan_page.document_text, DiagramBlock)]
            return [block.said.get_text() for block in blocks if block.said.get_visible()]
        none = _('This session has no diagram named {0}.').format('flow')
        pump_until(lambda: says() == [none] * 2, timeout=WAIT)
        for source in (FLOW, TALL):
            drawn(source)
            block = self.block(plan.view, source)
            self.block(tab.plan_page.document_text, source)
            self.assertEqual(says(), [])
        # Its Open is the project's window of it, with the versions and over none (WP-469), from the plan and from the page.
        kept = window.project_windows
        self.addCleanup(kept.close)
        asking = patch.object(project_windows, 'ask', lambda action, *given: kept.asked(action, given))
        asking.start()
        self.addCleanup(asking.stop)
        for opens in (block, self.block(tab.plan_page.document_text, TALL)):
            self.click(opens.open)
            pump_until(lambda: len(kept.diagrams) == 1, timeout=WAIT)
            opened = self.at(kept.diagrams[0], 2)
            self.assertEqual((opened.source, opened.get_transient_for(), tab.rows.diagram_windows, len(opened.named.choice.listed)), (TALL, None, {}, 2))
            self.assertIn('<b>flow</b> & more', opened.get_title())
            self.choose(opened.named.choice, 1)
            self.at(opened, 1)
        self.assertEqual(plan._standing(), NAMED.replace('```diagram\nflow\n```', f'```mermaid\n{TALL}\n```'))
        self.assertTrue(engine.remove_project_diagram({'id': engine.get_project_diagram({'projectId': project, 'name': 'flow'})['id']})['removed'])
        pump_until(lambda: says() == [none] * 2, timeout=WAIT)

    def test_a_comment_on_it_says_its_name_and_holds_as_it_is_drawn_again(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(draw(FLOW)), calls(write(NAMED)), answer('Done.'))
        self.begin(tab, 'Plan it.')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        plan = self.open_from_page(tab, 1)
        self.click(self.block(plan.view, FLOW).offered)
        pump_until(plan.form.words.get_mapped, timeout=WAIT)
        plan.form.words.get_buffer().set_text('And back?')
        self.click(plan.form.add)
        made = {'quote': 'flow', 'heading': 'Steps', 'version': 1, 'text': 'And back?', 'diagram': True, 'named': True}
        pump_until(lambda: plan.comments.all == [made], timeout=WAIT)
        said = plan_comments.message(plan.comments.all, 1, plan._drawn_text)
        self.assertIn('1. On the diagram named "flow" (under "Steps"):\nAnd back?', said)
        self.assertFalse(plan_comments.missing(made, 2, plan._drawn_text))
        self.assertTrue(plan_comments.missing(made, 2, 'The flow of words'))
        self.assertEqual(plan_comments.kept([made]), [made])

    def test_an_approved_plan_draws_it_as_it_was_approved_and_says_a_newer_one(self):
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(draw(FLOW)), calls(write(NAMED)), answer('Ready.'), calls(draw(TALL)), answer('Done.'))
        self.begin(tab, 'Plan it.')
        row = self.asked(tab, 1)
        card = self.widget(tab, row).planned
        self.click(card.open)
        plan = self.shows(tab, 1)
        self.block(plan.view, FLOW)
        pump_until(lambda: plan.approve.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        self.click(plan.approve)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        words = _('As approved: version {0}. Version {1} is newer.').format(1, 2)
        pump_until(lambda: self.block(plan.view, FLOW).said.get_text() == words, timeout=WAIT)
        self.show_panel(tab, 'plan')
        pump_until(lambda: self.block(tab.plan_page.document_text, FLOW).said.get_text() == words, timeout=WAIT)
        self.assertEqual(self.runtime.engine.session_plan({'contextId': tab.strategy.chat_id})['approval']['diagrams'],
                         {'flow': 1})
        # In its own window that version is said to be the approved one.
        tab.rows.open_diagram('flow')
        named = self.opened_at(tab, 2).named
        self.assertEqual(named.choice.listed[1], (1, _('Version {n} ({words})').format(n=1, words=_('approved'))))


if __name__ == '__main__':
    unittest.main()
