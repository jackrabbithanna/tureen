"""The Plan panel of the agent tab's side pane (step 12, WP-283; in the pane since WP-413): the session's plan as it
stands with the plan of each sub-agent of the newest run, read from a run under way's events and from `sessions/plan`
once a run is learned of, once it ends and once a session is opened; "From an earlier run." over a plan the newest run
did not write; the lines where there is none and where the switch is off; and the count under its button. The pane opening by itself at the
session's first plan and an error of the switches in the pane (WP-413). The plan's switches and the question's under the
plan, in the same panel (WP-426). A plan the
orchestrator gives a sub-agent (WP-284), in its group and on the page before the sub-agent's first reply. A run that
ended with its plan's steps left (WP-286), said under the count and under its last reply, or after Stopped. Copy Plan
(WP-287), which copies what an export writes of the plan, and is not shown with none. The model bound to the role
planner (WP-289): named on the plan's card beside the run's own, the note where the run's own took over, each reply's
model, and the role's row in the Models panel. Clear Plan… (WP-322b), and the page drawn again from the engine's notice; the
line on a document that was cleared, and one restored (WP-418). The page's order (WP-411). A real window over a real engine, the host's chat scripted and held turn by turn. Needs a
display."""
from gettext import gettext as _, ngettext
import threading
import unittest
from unittest.mock import Mock, patch

from gi.repository import Adw, Gdk, Gtk

from src import run_words
from src.agent import plan as plans
from src.agent import presets
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.settings_policy import PLAN_FIRST
from src.widgets import timeline as tl
from src.widgets.plan_question import PlanQuestionCard, plan_question
from src.window_state import PANE_LEAST
from provider_fixture import provider_patch
from test_agent_subagents import spawn, wait
from test_agent_view import WAIT, AgentCase
from test_chat_view import answer, calls, find, silent
from test_ui import pump_until

NONE = 'No plan yet. The agent writes one for work of several steps.'
OFF = 'The plan is switched off for this session.'
EARLIER = 'From an earlier run.'


def texts(widget):
    """The text of every label under `widget` that is shown, in order."""
    found = []

    def walk(node):
        if not node.get_visible():
            return
        if isinstance(node, Gtk.Label) and node.get_text():
            found.append(node.get_text())
        child = node.get_first_child()
        while child is not None:
            walk(child)
            child = child.get_next_sibling()
    walk(widget)
    return found


def words(widget):
    """What `texts` finds, as one text: a Markdown drawing may hold several blocks in one label."""
    return ' '.join(texts(widget))


# What the planner's row says under its kind (WP-289).
PLANNER_WORDS = ('Used while a run plans first. At the approval the orchestrator’s model takes over, and the prompt cache '
                 'and the planner’s reasoning are not carried over.')


def role_rows(listed):
    """Each role's row in a list of roles: {its name: what it says under it}."""
    found = {}
    child = listed.get_first_child()
    while child is not None:
        if isinstance(child, Adw.ActionRow):
            found[child.get_title()] = child.get_subtitle()
        child = child.get_next_sibling()
    return found


def plan_call(*pairs):
    """A call of `update_plan` writing `pairs`, each (text, status); none clears the plan."""
    return {'function': {'name': plans.NAME, 'arguments': {
        'plan': [{'step': text, 'status': status} for text, status in pairs]}}}


class Turns:
    """Each agent's turns held until the test lets them go: `wait(agent, turn)` on the host's thread, `let(agent)` from
    the test. A turn not let go in time fails the host's call."""

    def __init__(self):
        self.condition = threading.Condition()
        self.allowed: dict = {}

    def wait(self, agent, turn):
        with self.condition:
            if not self.condition.wait_for(lambda: self.allowed.get(agent, 0) > turn, timeout=WAIT * 4):
                raise RuntimeError(f'turn {turn} of {agent} was never let go')

    def let(self, agent):
        with self.condition:
            self.allowed[agent] = self.allowed.get(agent, 0) + 1
            self.condition.notify_all()


# The orchestrator's turns: a plan written, a step in progress, a step completed, rewritten with other steps,
# cleared, written again; two sub-agents started; then waits and the answer, not held.
PARENT = [calls(plan_call(('One', 'pending'), ('Two', 'pending'), ('Three', 'pending'))),
          calls(plan_call(('One', 'in_progress'), ('Two', 'pending'), ('Three', 'pending'))),
          calls(plan_call(('One', 'completed'), ('Two', 'in_progress'), ('Three', 'pending'))),
          calls(plan_call(('Gather', 'in_progress'), ('Report', 'pending'))),
          calls(plan_call()),
          calls(plan_call(('Gather', 'completed'), ('Report', 'pending'))),
          calls(spawn('Task A: look in the box.', name='alpha'), spawn('Task B: look under the bed.', name='beta')),
          calls(wait(seconds=60)), calls(wait(seconds=60)), answer('All done.')]
HELD = 7  # the orchestrator's turns held, the first seven
# Each sub-agent's: a plan written, rewritten, and its answer.
CHILD = [calls(plan_call(('Look', 'in_progress'), ('Tell', 'pending'))),
         calls(plan_call(('Look', 'completed'), ('Tell', 'in_progress'))),
         answer('Found it.')]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanPageTests(AgentCase):

    def held(self, turns):
        """The host's chat: each agent's next turn, told apart by its first message, held until let go."""
        def chat(**kwargs):
            messages = kwargs.get('messages') or []
            users = [str(message.get('content') or '') for message in messages if message.get('role') == 'user']
            turn = sum(1 for message in messages if message.get('role') == 'assistant')
            first = users[0] if users else ''
            agent = 'alpha' if 'Task A' in first else 'beta' if 'Task B' in first else 'parent'
            if agent != 'parent':
                turns.wait(agent, turn)
                return CHILD[min(turn, len(CHILD) - 1)](**kwargs)
            if turn < HELD:
                turns.wait(agent, turn)
            return PARENT[min(turn, len(PARENT) - 1)](**kwargs)
        return chat

    def tab(self, window):
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)  # no folder needed
        pump_until(lambda: tab.folder_chosen() and not tab.switches.files_on() and not tab.tools_unread(),
                   timeout=WAIT)
        return tab

    def page(self, tab):
        return tab.plan_page

    def counted(self, tab):
        """Every `sessions/plan` the tab calls, counted: the list it is told in."""
        asked: list = []
        real = tab.engine.session_plan

        def session_plan(params, *args, **kwargs):
            asked.append(params)
            return real(params, *args, **kwargs)
        tab.engine.session_plan = session_plan
        self.addCleanup(lambda: tab.engine.__dict__.pop('session_plan', None))
        return asked

    def agents_shown(self, page):
        """Each sub-agent's drawing shown: (its name, its state's words, its steps as drawn)."""
        return [(drawing.heading.get_text(), drawing.note.get_text(), drawing.shown())
                for drawing in page.agent_drawings if drawing.get_visible()]

    def test_the_page_follows_the_plan_and_two_sub_agents_and_reads_the_session_once_a_run_begins_and_ends(self):
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        # The side pane's panel and no page of the lower half (WP-413), its button with no count while there is no plan.
        self.assertNotIn('plan', tab.page_scrollers)
        self.assertEqual(list(tab.side.buttons)[0], 'plan')
        self.assertTrue(page.is_ancestor(tab.side.pane))
        self.assertEqual(tab.side.buttons['plan'].get_tooltip_text(), _('Plan'))
        self.assertEqual(texts(page.line), [_(NONE)])
        self.assertFalse(tab.side.counts['plan'].get_visible())
        asked = self.counted(tab)
        turns = Turns()
        self.addCleanup(lambda: [turns.let(agent) for agent in ('parent', 'alpha', 'beta') for _turn in range(12)])
        self.chat.side_effect = self.held(turns)
        self.begin(tab, 'Plan the work.')
        self.status(tab, 'running')
        self.show_panel(tab, 'plan')
        # The run learned of: the session read once; the run has written nothing, and the session has no plan.
        pump_until(lambda: len(asked) == 1 and tab._plan_read[0] == tab._plan_key, timeout=WAIT)
        self.assertEqual(texts(page.line), [_(NONE)])
        self.assertFalse(page.plan_box.get_visible())

        def drawn(steps, count):
            pump_until(lambda: page.plan_box.get_visible() and page.drawing.shown() == steps
                       and tab.side.counts['plan'].get_text() == count, timeout=WAIT)
            self.assertFalse(page.line.get_visible())
            self.assertFalse(page.earlier.get_visible())

        # Written: each step pending, said in words to a reader of the screen as the timeline's row says them.
        turns.let('parent')
        pending = ('○', _('Pending'))
        drawn([(*pending, 'One'), (*pending, 'Two'), (*pending, 'Three')], '0/3')
        self.assertEqual(texts(page.drawing)[:2], [_('Plan'), _('{0} of {1} done').format(0, 3)])
        for (_line, mark, _words), heard in zip(page.drawing.lines, page.drawing.heard):
            self.assertTrue(Gtk.test_accessible_has_property(mark, Gtk.AccessibleProperty.LABEL))
            self.assertEqual(heard, _('Pending'))
        # A step in progress, then completed.
        turns.let('parent')
        drawn([('▶', _('In progress'), 'One'), (*pending, 'Two'), (*pending, 'Three')],
              '0/3')
        turns.let('parent')
        drawn([('✓', _('Done'), 'One'), ('▶', _('In progress'), 'Two'), (*pending, 'Three')],
              '1/3')
        # Rewritten with other steps.
        turns.let('parent')
        drawn([('▶', _('In progress'), 'Gather'), (*pending, 'Report')], '0/2')
        # Cleared: no plan, and no count.
        turns.let('parent')
        pump_until(lambda: not page.plan_box.get_visible() and texts(page.line) == [_(NONE)]
                   and not tab.side.counts['plan'].get_visible(), timeout=WAIT)
        # Written again.
        turns.let('parent')
        later = [('✓', _('Done'), 'Gather'), (*pending, 'Report')]
        drawn(later, '1/2')
        # Two sub-agents, each under its name and its state, in the order they were started.
        turns.let('parent')
        for agent in ('alpha', 'beta'):
            turns.let(agent)
        first = [('▶', _('In progress'), 'Look'), (*pending, 'Tell')]
        pump_until(lambda: self.agents_shown(page) == [('alpha', _('Working'), first), ('beta', _('Working'), first)]
                   and page.agents_box.get_visible(), timeout=WAIT)
        second = [('✓', _('Done'), 'Look'), ('▶', _('In progress'), 'Tell')]
        turns.let('alpha')
        pump_until(lambda: self.agents_shown(page) == [('alpha', _('Working'), second), ('beta', _('Working'), first)],
                   timeout=WAIT)
        turns.let('beta')
        pump_until(lambda: self.agents_shown(page) == [('alpha', _('Working'), second), ('beta', _('Working'), second)],
                   timeout=WAIT)
        # However many times the plans changed, the session was read once while the run worked.
        self.assertEqual(len(asked), 1)
        self.assertEqual(page.drawing.shown(), later)
        # The run ends: read once more, and drawn from the engine's answer.
        for agent in ('alpha', 'beta'):
            turns.let(agent)
        self.settled(tab)
        pump_until(lambda: len(asked) == 2 and tab._plan_read[0] == tab._plan_key
                   and self.agents_shown(page) == [('alpha', _('Ended'), second), ('beta', _('Ended'), second)]
                   and page.drawing.shown() == later, timeout=WAIT)
        self.assertEqual(asked, [{'contextId': tab.strategy.chat_id}] * 2)
        self.assertFalse(page.earlier.get_visible())
        self.assertEqual(tab.side.counts['plan'].get_text(), '1/2')
        # The window opened again on the session: its plan and the newest run's sub-agents'.
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.assertEqual(again.pages.get_visible_child_name(), 'folders')
        page = again.plan_page
        pump_until(lambda: page.drawing.shown() == later and page.plan_box.get_visible()
                   and self.agents_shown(page) == [('alpha', _('Ended'), second), ('beta', _('Ended'), second)]
                   and again.side.counts['plan'].get_text() == '1/2', timeout=WAIT)
        self.assertFalse(page.earlier.get_visible())
        # The switch off: said so, and the plan that stands still shown under it; on again, the line goes.
        self.show_panel(again, 'plan')
        page.switch.set_active(False)
        pump_until(lambda: texts(page.line) == [_(OFF)] and page.plan_box.get_visible(), timeout=WAIT)
        page.switch.set_active(True)
        pump_until(lambda: not page.line.get_visible(), timeout=WAIT)
        # A second run that writes no plan: the first's, from an earlier run, while it works and after it ends.
        second_run = Turns()
        self.addCleanup(lambda: [second_run.let('second') for _turn in range(4)])

        def chat(**kwargs):
            second_run.wait('second', 0)
            return answer('Nothing to plan.')(**kwargs)
        self.chat.side_effect = chat
        first_run = self.newest(again)
        self.begin(again, 'Say hello.')
        pump_until(lambda: self.newest(again) != first_run, timeout=WAIT)
        self.status(again, 'running')
        pump_until(lambda: page.earlier.get_visible() and page.drawing.shown() == later
                   and texts(page.plan_box)[0] == _(EARLIER) and not page.agents_box.get_visible(), timeout=WAIT)
        second_run.let('second')
        self.settled(again)
        pump_until(lambda: again._plan_read[0] == again._plan_key and not again._plan_key[2]
                   and page.earlier.get_visible() and page.drawing.shown() == later
                   and again.side.counts['plan'].get_text() == '1/2', timeout=WAIT)
        self.assertFalse(page.agents_box.get_visible())

    def test_a_plan_given_to_a_sub_agent_is_shown_in_its_group_and_on_the_page_before_its_first_reply(self):
        # WP-284: the orchestrator starts a sub-agent with a plan of three steps; the sub-agent's first turn is held.
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        turns = Turns()
        self.addCleanup(lambda: [turns.let('alpha') for _turn in range(4)])
        given = [calls(spawn('Task A: count the boxes.', name='alpha', plan=['Look', 'Count', 'Tell'])),
                 calls(wait(seconds=60)), answer('All done.')]

        def chat(**kwargs):
            messages = kwargs.get('messages') or []
            users = [str(message.get('content') or '') for message in messages if message.get('role') == 'user']
            turn = sum(1 for message in messages if message.get('role') == 'assistant')
            if users and 'Task A' in users[0]:
                turns.wait('alpha', turn)
                return answer('Counted.')(**kwargs)
            return given[min(turn, len(given) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Count the boxes.')
        self.status(tab, 'running')
        self.show_panel(tab, 'plan')
        pending = ('○', _('Pending'))
        steps = [(*pending, 'Look'), (*pending, 'Count'), (*pending, 'Tell')]
        # On the page, under its name and its state.
        pump_until(lambda: self.agents_shown(page) == [('alpha', _('Working'), steps)] and page.agents_box.get_visible(),
                   timeout=WAIT)

        def grouped():
            """The plan rows of a sub-agent in the timeline: (the row is shown, its steps' texts and statuses)."""
            shown = {row_id for row_id, _kind in tab.timeline.rows()}
            return [(row.id in shown, [(step['step'], step['status']) for step in row.fields['content']['steps']])
                    for row in tab.timeline.store if row.kind == tl.PLAN and row.fields.get('owner')]
        # In its group of the timeline, at its head.
        pump_until(lambda: grouped() == [(True, [('Look', 'pending'), ('Count', 'pending'), ('Tell', 'pending')])],
                   timeout=WAIT)
        # Both before the sub-agent's first reply: none is in its group yet.
        self.assertFalse([row for row in tab.timeline.store if row.kind == tl.ASSISTANT and row.fields.get('owner')])
        turns.let('alpha')
        self.settled(tab)
        pump_until(lambda: self.agents_shown(page) == [('alpha', _('Ended'), steps)], timeout=WAIT)

    def test_a_run_that_ends_with_steps_left_says_so_under_its_reply_and_the_count_and_a_stopped_one_after_stopped(self):
        # WP-286: two of five steps done; the next run writes none, and says it again; a run stopped says it after.
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        words = ngettext('Ended with {done} of {count} step done.', 'Ended with {done} of {count} steps done.',
                         5).format(done=2, count=5)
        five = (('Read', 'completed'), ('Count', 'completed'), ('Sort', 'in_progress'), ('Write', 'pending'),
                ('Check', 'pending'))

        def shown(tab, page):
            """The words under the count on the page and under the newest run's last reply, its first agent's."""
            replies = [row for row in self.rows(tab, tl.ASSISTANT) if not row.fields.get('owner')
                       and row.task_id == tab._newest().task_id]
            if not replies:
                return False
            tab.timeline.show_row(replies[-1].id)
            widget = tab.timeline.row_widget(replies[-1].id)
            return (page.drawing.note.get_visible() and page.drawing.note.get_text() == words
                    and page.plan_box.get_visible() and widget is not None and widget.note is not None
                    and widget.note.get_visible() and widget.note.get_text() == words)

        self.begin(tab, 'Sort the boxes.', calls(plan_call(*five)), answer('Stopping here.'))
        self.settled(tab)
        self.show_panel(tab, 'plan')
        pump_until(lambda: shown(tab, page), timeout=WAIT)
        # Under the count, as the drawing places a note.
        drawing = page.drawing
        self.assertIs(drawing.note.get_prev_sibling(), drawing.top)
        self.assertEqual(texts(drawing)[:3], [_('Plan'), _('{0} of {1} done').format(2, 5), words])
        self.assertEqual(self.rows(tab, tl.ENDING), [])
        # A second run that writes no plan: gone while it works, said again once it ends.
        gate = threading.Event()
        self.addCleanup(gate.set)

        def held(**kwargs):
            if not gate.wait(WAIT * 4):
                raise RuntimeError('the second run was never let go')
            return answer('Not yet.')(**kwargs)
        first_run = self.newest(tab)
        self.begin(tab, 'Go on.', held)
        pump_until(lambda: self.newest(tab) != first_run, timeout=WAIT)
        self.status(tab, 'running')
        pump_until(lambda: not page.drawing.note.get_visible() and page.earlier.get_visible(), timeout=WAIT)
        gate.set()
        self.settled(tab)
        pump_until(lambda: shown(tab, page) and not tab._plan_key[2], timeout=WAIT)
        # A session opened again in a fresh tab: on the page and under the reply.
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        page = again.plan_page
        self.show_panel(again, 'plan')
        pump_until(lambda: shown(again, page), timeout=WAIT)
        # Stopped: its closing row says Stopped, then the words; nothing under a reply.
        entered = threading.Event()
        self.begin(again, 'Once more.', silent(entered))
        self.assertTrue(entered.wait(WAIT))
        self.status(again, 'running')
        self.click(again.stop_button)
        self.reach(again, rec.CANCELED)
        self.settled(again)

        def stopped():
            endings = [row for row in self.rows(again, tl.ENDING) if row.task_id == again._newest().task_id]
            if not endings:
                return False
            again.timeline.show_row(endings[-1].id)
            widget = again.timeline.row_widget(endings[-1].id)
            return widget is not None and widget.title.get_text() == _('Stopped') \
                and widget.detail.get_visible() and widget.detail.get_text() == words
        pump_until(lambda: stopped() and page.drawing.note.get_text() == words and page.drawing.note.get_visible(),
                   timeout=WAIT)

    def test_a_new_tab_has_no_plan_and_with_the_switch_off_says_so(self):
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        self.assertTrue(page.on())
        self.assertEqual(texts(page), [_(NONE)])
        self.assertEqual(texts(page.list), [
            _('Plan tool'), _('The agent can keep a list of steps and marks them as it works.'),
            _('Plan first'), _('The agent plans before it changes anything, and you approve the plan.')])
        page.switch.set_active(False)
        pump_until(lambda: texts(page.line) == [_(OFF)] and tab._tools is not None, timeout=WAIT)
        self.assertNotIn(plans.NAME, tab.tool_names())
        self.assertFalse(tab.side.counts['plan'].get_visible())
        # No plan: no Copy Plan, and no Open Plan (WP-332).
        self.assertFalse(page.copy.is_visible() or page.open.is_visible())
        # A draft with no session reads nothing.
        self.assertIsNone(tab._plan_key)
        self.assertEqual(tab._plan_asked, 0)

    def test_the_steps_stand_over_the_buttons_and_the_buttons_over_the_document(self):
        # WP-411: the page given each plan and read at once, as its own widgets stand in it.
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        self.show_panel(tab, 'plan')
        at = '2026-12-28T10:00:00Z'
        plan = {'steps': [{'step': 'Count', 'status': 'completed'}, {'step': 'Tell', 'status': 'pending'}]}
        count = _('{0} of {1} done')
        steps = [_('Plan'), count.format(1, 2), '✓', 'Count', '○', 'Tell']
        copy, others = _('Copy Plan'), [_('Open Plan'), _('Clear Plan…')]
        approved = [_('This session’s plan was approved.'), _('Plan Again')]
        # A document with steps, changed since it was approved; a diagram and a sub-agent's steps under all of it.
        page.show(plan, True, [('a', 'alpha', 'working', {'steps': [{'step': 'Look', 'status': 'in_progress'}]})])
        page.show_ended('Ended early.')
        page.show_document({'version': 2, 'text': 'Two lists.'}, {'at': at, 'version': 1}, 'One list.', True)
        page.show_diagrams([{'name': 'flow', 'title': 'The flow', 'version': 1, 'versions': [{'version': 1}]}])
        self.assertEqual(texts(page), [
            *approved, _(EARLIER), *steps[:2], 'Ended early.', *steps[2:], copy, *others,
            _('Changed since you approved it (version {n} approved)').format(n=1), _('Show the Approved Version'),
            'Two lists.', _('Diagrams'), 'The flow', _('{0} · version {1}').format('flow', 1), _('Open'),
            'alpha', count.format(0, 1), _('Working'), '▶', 'Look'])
        self.assertTrue(all(shown.get_mapped() for shown in (page.drawing, page.copy, page.document_text)))
        # Steps alone.
        page.show(plan)
        page.show_ended('')
        page.show_document(None, None, None, True)
        page.show_diagrams(None)
        self.assertEqual(texts(page), [*steps, copy])
        # A document alone, as it was approved.
        page.show(None)
        page.show_document({'version': 1, 'text': 'One list.'}, {'at': at, 'version': 1}, 'One list.', True)
        self.assertEqual(texts(page), [
            *approved, copy, *others, _('Approved: version {n}').format(n=1),
            _('Approved on {date}').format(date=run_words.when(at)), 'One list.'])

    def test_a_plan_document_written_is_a_line_of_the_timeline_and_drawn_on_the_page_and_no_tool_of_the_tab_s_lists(self):
        # WP-330: `write_plan`, on by the plan's switch, which no list of the tab names.
        window, _first = self.window()
        tab = self.tab(window)
        self.assertNotIn('write_plan', tab.tool_names())
        self.begin(tab, 'Plan it.', calls({'function': {'name': 'write_plan', 'arguments': {
            'content': '# Tidy the notes\n\nBody.'}}}), answer('Written.'))
        self.settled(tab)
        words = _('Plan written, version {0}: {1}').format(1, 'Tidy the notes')
        pump_until(lambda: words in texts(tab.timeline), timeout=WAIT)
        self.assertNotIn('Body.', ' '.join(texts(tab.timeline)))
        # WP-331: the page draws it, with no steps, no approval's line and no line that there is no plan.
        page = self.page(tab)
        pump_until(lambda: page.document_text.get_visible() and 'Body.' in ' '.join(texts(page.document_text)),
                   timeout=WAIT)
        self.assertFalse(page.line.get_visible() or page.drawing.get_visible() or page.version_line.get_visible()
                         or page.swap.get_visible() or page.approved_on.get_visible())
        self.assertEqual(page.markdown(), '# Tidy the notes\n\nBody.')
        self.show_panel(tab, 'plan')
        self.assertEqual((page.open.get_label(), page.open.is_visible()), (_('Open Plan'), True))

    def test_copy_plan_puts_on_the_clipboard_what_an_export_writes_of_the_plan(self):
        # WP-287: the test display's own clipboard, read back through GDK; the export read from the engine.
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        self.assertFalse(page.copy.is_visible())
        five = (('Read', 'completed'), ('Count', 'completed'), ('Sort', 'in_progress'), ('Write', 'pending'),
                ('Check  twice', 'pending'))
        self.begin(tab, 'Sort the boxes.', calls(plan_call(*five)), answer('Stopping here.'))
        self.settled(tab)
        self.show_panel(tab, 'plan')
        pump_until(lambda: page.copy.is_visible() and len(page.drawing.shown()) == 5 and not tab._plan_key[2]
                   and tab._plan_read[0] == tab._plan_key, timeout=WAIT)
        self.assertEqual(page.copy.get_label(), _('Copy Plan'))
        read: list = []

        def got(clipboard, result):
            read.append(clipboard.read_text_finish(result))
        clipboard = page.copy.get_clipboard()
        self.click(page.copy)
        pump_until(lambda: clipboard.get_content() is not None, timeout=WAIT)
        clipboard.read_text_async(None, got)
        pump_until(lambda: bool(read), timeout=WAIT)
        copied = read[0]
        self.assertEqual(copied, '- [x] Read\n- [x] Count\n- [>] Sort\n- [ ] Write\n- [ ] Check twice')
        engine = self.runtime.engine
        made = engine.export_session({'contextId': tab.strategy.chat_id, 'format': 'markdown'})
        exported = read_whole(engine, made['artifactId'])[0].decode('utf-8')
        self.assertIn(f'## Plan\n\n{copied}\n', exported)

    def test_plan_first_asks_on_a_card_and_approved_the_page_says_so_with_its_text_until_plan_again(self):
        # WP-285: Plan first on for the tab's runs; the orchestrator writes a plan and answers with it.
        self.storage.db.settings.set(PLAN_FIRST, True)
        self.storage.db.settings.set('approval.write', 'never')
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        planned = 'The plan: count, then tell.'
        script = [calls(plan_call(('Count', 'in_progress'), ('Tell', 'pending'))), answer(planned),
                  answer('Counted and told.')]

        def chat(**kwargs):
            messages = kwargs.get('messages') or []
            turn = sum(1 for message in messages if message.get('role') == 'assistant')
            return script[min(turn, len(script) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Count the boxes.')
        pump_until(lambda: any(plan_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields))
        widget = self.widget(tab, row)
        card = widget.planned
        pump_until(lambda: card is not None and card.get_visible() and all(b.get_sensitive() for b in card.buttons),
                   timeout=WAIT)
        self.assertEqual(card.heading.get_text(), _('Approve the plan, version {n}?').format(n=1))
        self.assertEqual([button.get_label() for button in card.buttons],
                         [_('Approve'), _('Send Back With Words'), _('Stop')])
        self.assertEqual(card.plan.shown(), [('▶', _('In progress'), 'Count'), ('○', _('Pending'), 'Tell')])
        self.assertTrue(card.text.get_visible())
        self.assertEqual(texts(card.view), [planned])  # the answer, kept as the document (WP-331)
        self.assertFalse(widget.large.get_visible())
        self.click(card.buttons[0])
        self.settled(tab)
        session = tab.strategy.chat_id
        pump_until(lambda: page.approved_box.get_visible() and page.version_line.get_visible()
                   and page.document_text.get_visible(), timeout=WAIT)
        self.assertEqual(page.version_line.get_text(), _('Approved: version {n}').format(n=1))
        self.assertEqual(texts(page.approved_box), [_('This session’s plan was approved.'), _('Plan Again')])
        self.assertTrue(page.approved_on.get_text().startswith(_('Approved on {date}').split('{')[0]))
        self.assertEqual(self.runtime.engine.session_plan({'contextId': session})['text'], planned)
        self.assertIn(_('Approve'), card.answered.get_text())
        # Plan Again: the mark gone, the lines with it; the document stays.
        self.show_panel(tab, 'plan')
        self.click(page.again)
        pump_until(lambda: not page.approved_box.get_visible() and not page.version_line.get_visible()
                   and not page.approved_on.get_visible(), timeout=WAIT)
        self.assertEqual(texts(page.document_text), [planned])
        self.assertIsNone(self.runtime.engine.session_plan({'contextId': session})['approval'])

    def test_the_document_is_approved_on_its_card_and_the_page_says_where_it_changed_since_and_shows_either(self):
        # WP-331: a document and steps; the card draws the document over the steps with its version; approved, the agent
        # changes it, with nothing asked.
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)

        def write(**arguments):
            return {'function': {'name': 'write_plan', 'arguments': arguments}}
        script = [calls(write(content='# Tidy\n\nOne list.'), plan_call(('Count', 'pending'))), answer('It is ready.'),
                  calls(write(old_text='One list.', new_text='Two lists.')), answer('Done.')]

        def chat(**kwargs):
            turn = sum(1 for message in kwargs.get('messages') or () if message.get('role') == 'assistant')
            return script[min(turn, len(script) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Tidy the notes.')
        pump_until(lambda: any(plan_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields))
        self.assertNotIn('One list.', str(row.fields))
        card = self.widget(tab, row).planned
        pump_until(lambda: card is not None and 'One list.' in words(card) and all(
            button.get_sensitive() for button in card.buttons), timeout=WAIT)
        said = words(card)
        self.assertEqual(texts(card)[0], _('Approve the plan, version {n}?').format(n=1))
        self.assertLess(said.index('One list.'), said.index('Count'))
        self.assertNotIn('It is ready.', said)
        # Not approved yet: the page draws it with no line.
        pump_until(lambda: 'One list.' in words(page.document_text), timeout=WAIT)
        self.assertFalse(page.version_line.get_visible() or page.swap.get_visible())
        self.click(card.buttons[0])
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([len(self.rows(tab, tl.INTERRUPT)), row.fields['payload']],
                         [1, {'optionId': 'plan_approve', 'version': 1}])
        self.show_panel(tab, 'plan')
        changed = _('Changed since you approved it (version {n} approved)').format(n=1)
        pump_until(lambda: page.version_line.get_text() == changed and page.swap.get_visible()
                   and 'Two lists.' in words(page.document_text), timeout=WAIT)
        self.assertEqual(texts(page.swap), [_('Show the Approved Version')])
        self.assertFalse(page.approved_on.get_visible())
        steps = '- [ ] Count'
        self.assertEqual(page.markdown(), f'# Tidy\n\nTwo lists.\n\n{steps}')
        self.click(page.swap)
        pump_until(lambda: 'One list.' in words(page.document_text), timeout=WAIT)
        self.assertNotIn('Two lists.', words(page.document_text))
        self.assertEqual((texts(page.swap), page.version_line.get_text()), ([_('Show the Newest Version')], changed))
        self.assertTrue(page.approved_on.get_visible())
        clipboard, read = page.copy.get_clipboard(), []
        self.click(page.copy)
        pump_until(lambda: clipboard.get_content() is not None, timeout=WAIT)
        clipboard.read_text_async(None, lambda found, result: read.append(found.read_text_finish(result)))
        pump_until(lambda: bool(read), timeout=WAIT)
        self.assertEqual(read, [f'# Tidy\n\nOne list.\n\n{steps}'])
        self.click(page.swap)
        pump_until(lambda: 'Two lists.' in words(page.document_text), timeout=WAIT)
        # The panel and the handle beside it are no wider than the narrowest pane.
        self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)

    def test_a_document_cleared_is_a_line_of_the_timeline_and_leaves_the_page_and_its_approval_s_line_goes(self):
        # WP-334: approved, then cleared by the agent: neither the text nor the approved one is drawn, and Plan Again goes.
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        go = threading.Event()
        self.addCleanup(go.set)

        def write(text):
            return calls({'function': {'name': 'write_plan', 'arguments': {'content': text}}})
        script = [write('# Tidy\n\nOne list.'), answer('It is ready.'), write(''), answer('Other work.')]

        def chat(**kwargs):
            turn = sum(1 for message in kwargs.get('messages') or () if message.get('role') == 'assistant')
            if turn == 2:
                go.wait(WAIT)
            return script[min(turn, len(script) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Tidy the notes.')
        pump_until(lambda: any(plan_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields))
        card = self.widget(tab, row).planned
        pump_until(lambda: card is not None and all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        self.click(card.buttons[0])
        pump_until(lambda: page.version_line.get_visible() and page.approved_box.get_visible()
                   and 'One list.' in words(page.document_text), timeout=WAIT)
        go.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: _('Plan document cleared') in texts(tab.timeline), timeout=WAIT)
        pump_until(lambda: not page.document_text.get_visible() and not page.approved_box.get_visible(), timeout=WAIT)
        self.assertFalse(page.approved_on.get_visible() or page.swap.get_visible())
        # WP-418: in its place who cleared it, when, and how many versions are kept, with Open Plan at the last text.
        session = {'contextId': tab.strategy.chat_id}
        engine = self.runtime.engine
        found = engine.session_plan_document(session)
        self.assertEqual(texts(page.version_line), [self.cleared_line(found, by_agent=True)])
        self.assertFalse(page.line.get_visible() or page.copy.get_visible() or page.clear.get_visible())
        self.show_panel(tab, 'plan')
        self.click(page.open)
        pump_until(lambda: tab.rows.plan_window is not None and tab.rows.plan_window.drawn == (1, None), timeout=WAIT)
        # The record keeps the approval.
        self.assertEqual(engine.session_plan(session)['approval']['version'], 1)
        self.assertIsNone(found['document'])
        # Restored, the approval stands again, of the version it was given to.
        engine.restore_plan_document({**session, 'version': 1})
        changed = _('Changed since you approved it (version {n} approved)').format(n=1)
        pump_until(lambda: page.version_line.get_text() == changed and page.approved_box.get_visible()
                   and 'One list.' in words(page.document_text) and page.swap.get_visible(), timeout=WAIT)
        self.assertEqual(page.document['version'], 3)

    def cleared_line(self, found, by_agent, kept=1):
        """What the page says of a document cleared, as `sessions/planDocument` gives it (`found`)."""
        said = _('The agent cleared the plan document on {date}.') if by_agent \
            else _('You cleared the plan document on {date}.')
        count = ngettext('{n} earlier version is kept.', '{n} earlier versions are kept.', kept).format(n=kept)
        return f'{said.format(date=run_words.when(found["versions"][0]["at"]))} {count}'

    def test_a_document_cleared_says_so_only_where_a_version_with_a_text_is_kept(self):
        # WP-418: the page given each reading at once.
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        self.show_panel(tab, 'plan')
        opened: list = []
        page.open_plan = opened.append

        def version(number, size, superseded=False):
            return {'version': number, 'size': size, 'superseded': superseded, 'at': f'2026-12-28T10:0{number}:00Z'}

        def shown(*versions):
            page.show_document(None, None, None, False, cleared=True, versions=versions, cleared_by='person')
        # None with a text is kept.
        shown(version(2, 0))
        self.assertFalse(page.plan_box.get_visible() or page.open.get_visible())
        self.assertEqual(texts(page.line), [_(NONE)])
        # The newest with a text that stands is opened, not a replaced turn's.
        versions = version(5, 0), version(4, 9, True), version(3, 0), version(2, 9), version(1, 9)
        shown(*versions)
        self.assertEqual(texts(page.plan_box), [_('Open Plan'), self.cleared_line({'versions': versions}, False, kept=3)])
        self.assertFalse(page.line.get_visible())
        self.click(page.open)
        self.assertEqual(opened, [2])
        # With steps: they stay, and Copy Plan with them.
        page.show({'steps': [{'step': 'Count', 'status': 'pending'}]})
        self.assertEqual(texts(page.plan_box)[-3:], [_('Copy Plan'), _('Open Plan'),
                                                     self.cleared_line({'versions': versions}, False, kept=3)])
        # A document again: the line goes.
        page.show_document({'version': 6, 'text': 'One list.'}, None, None, False, versions=versions)
        self.assertFalse(page.version_line.get_visible())

    def documented(self):
        """A tab whose run wrote a plan document and ended, on its Plan page, Clear Plan offered: (window, tab, page)."""
        window, _first = self.window()
        tab = self.tab(window)
        page = self.page(tab)
        self.assertFalse(page.clear.get_visible())  # no document
        self.begin(tab, 'Plan it.', calls({'function': {'name': 'write_plan', 'arguments': {
            'content': '# Tidy\n\nOne list.'}}}), answer('Written.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.show_panel(tab, 'plan')
        pump_until(lambda: page.clear.get_mapped() and 'One list.' in words(page.document_text), timeout=WAIT)
        return window, tab, page

    def ask_clear(self, page):
        """Clear Plan pressed: its question, once it is shown."""
        self.click(page.clear)
        pump_until(lambda: page.question is not None and page.question.get_mapped(), timeout=WAIT)
        return page.question

    def press(self, dialog, label):
        """A response of a question, pressed as the person does."""
        pump_until(lambda: any(button.get_label() == label and button.get_mapped() for button in find(dialog, Gtk.Button)),
                   timeout=WAIT)
        next(button for button in find(dialog, Gtk.Button) if button.get_label() == label).emit('clicked')

    def test_clear_plan_asks_and_on_yes_the_document_leaves_the_page_by_the_engine_s_notice(self):
        window, tab, page = self.documented()
        session = {'contextId': tab.strategy.chat_id}
        engine = self.runtime.engine
        self.assertEqual(page.clear.get_label(), _('Clear Plan…'))
        dialog = self.ask_clear(page)
        self.assertEqual((dialog.get_heading(), dialog.get_body()), (_('Clear the Plan?'), _(
            'Later runs of this session are no longer given the plan document. Its versions are kept, and Open on '
            'a version’s line in the timeline still shows them.')))
        self.assertEqual((dialog.get_response_label('clear'), dialog.get_response_appearance('clear'),
                          dialog.get_default_response(), dialog.get_close_response()),
                         (_('Clear Plan'), Adw.ResponseAppearance.DESTRUCTIVE, 'cancel', 'cancel'))
        with patch.object(engine, 'clear_plan_document', wraps=engine.clear_plan_document) as asked:
            self.press(dialog, _('Cancel'))
            pump_until(lambda: page.question is None, timeout=WAIT)
            asked.assert_not_called()
            self.assertIsNotNone(engine.session_plan_document(session)['document'])
            dialog = self.ask_clear(page)
            self.press(dialog, _('Clear Plan'))
            pump_until(lambda: not page.document_text.get_visible() and not page.clear.get_visible()
                       and page.version_line.get_visible() and page.clear.get_sensitive(), timeout=WAIT)
            asked.assert_called_once_with(session)
        found = engine.session_plan_document(session)
        self.assertEqual([row['size'] for row in found['versions']], [0, 17])
        # WP-418: the line in its place, and Open Plan at the last text.
        self.assertEqual(texts(page.plan_box), [_('Open Plan'), self.cleared_line(found, by_agent=False)])
        self.assertFalse(page.line.get_visible())
        self.click(page.open)
        pump_until(lambda: tab.rows.plan_window is not None and tab.rows.plan_window.drawn == (1, None), timeout=WAIT)

    def test_a_document_cleared_elsewhere_leaves_the_page_and_a_notice_costs_one_call(self):
        window, tab, page = self.documented()
        session = {'contextId': tab.strategy.chat_id}
        engine = self.runtime.engine
        pump_until(lambda: not tab._plan_reading and tab._plan_read[0] == tab._plan_key
                   and not window.link._reload_source, timeout=WAIT)
        plans_asked = self.counted(tab)
        with patch.object(engine, 'session_plan_document', wraps=engine.session_plan_document) as asked:
            engine.clear_plan_document(session)
            pump_until(lambda: not page.document_text.get_visible() and not page.clear.get_visible(), timeout=WAIT)
            asked.assert_called_once_with(session)
        self.assertEqual(plans_asked, [])

    def test_a_notice_while_the_plan_is_read_is_read_after_it(self):
        window, tab, page = self.documented()
        session = {'contextId': tab.strategy.chat_id}
        engine = self.runtime.engine
        pump_until(lambda: not tab._plan_reading and not window.link._reload_source, timeout=WAIT)
        go = threading.Event()
        self.addCleanup(go.set)
        real, asked = engine.session_plan_document, []

        def slow(params, *args, **kwargs):
            asked.append(params)
            read = real(params, *args, **kwargs)  # as it stood before the clearing
            if len(asked) == 1:
                go.wait(WAIT)
            return read
        with patch.object(engine, 'session_plan_document', side_effect=slow):
            tab._read_plan(tab._plan_key)
            pump_until(lambda: len(asked) == 1, timeout=WAIT)
            engine.clear_plan_document(session)
            pump_until(lambda: tab._plan_noticed, timeout=WAIT)
            go.set()
            pump_until(lambda: not page.document_text.get_visible() and not tab._plan_reading, timeout=WAIT)
        self.assertEqual(asked, [session] * 2)

    def test_clear_plan_is_not_offered_while_a_run_works_and_a_refusal_is_said(self):
        window, tab, page = self.documented()
        go = threading.Event()
        self.addCleanup(go.set)

        def chat(**kwargs):
            go.wait(WAIT)
            return answer('Fine.')(**kwargs)
        dialog = self.ask_clear(page)  # open as a run begins
        self.chat.side_effect = chat
        self.begin(tab, 'Go on.')
        pump_until(lambda: tab._plan_key is not None and tab._plan_key[2] and not page.clear.get_visible(), timeout=WAIT)
        self.assertTrue(page.document_text.get_visible())
        said: list = []
        with patch.object(window.toast_overlay, 'add_toast', side_effect=said.append):
            self.press(dialog, _('Clear Plan'))
            pump_until(lambda: bool(said), timeout=WAIT)
        self.assertEqual([toast.get_title() for toast in said], [_('The plan was not cleared: {0}').format(
            _('A run of this session is at work or waits for an answer. Stop it or answer it first, then clear the plan.'))])
        self.assertTrue(page.document_text.get_visible())
        go.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: page.clear.get_visible() and page.clear.get_sensitive(), timeout=WAIT)

    def test_the_card_waits_for_the_document_and_draws_the_answer_s_beginning_where_it_cannot_be_read(self):
        # WP-331: the card alone, as its owner tells it of the read.
        sent: list = []
        opened: list = []
        card = PlanQuestionCard(sent.append, opened.append)
        fields = {'reason': ev.QUESTION, 'state': rd.OPEN, 'metadata': {'planApproval': {
            'version': 3, 'plan': {'steps': []}, 'answer': 'The beginning…', 'messageId': 'm'}}}
        card.draw(fields, {'ready': True, 'document': None, 'reading': True})
        self.assertEqual([button.get_sensitive() for button in card.buttons], [False, True, True])
        self.assertFalse(card.text.get_visible() or card.plan.get_visible())
        card.draw(fields, {'ready': True, 'document': 'The whole.', 'reading': False})
        self.assertEqual((texts(card.view), card.buttons[0].get_sensitive()), (['The whole.'], True))
        card.draw(fields, {'ready': True, 'document': None, 'reading': False})
        self.assertEqual((texts(card.view), card.buttons[0].get_sensitive()), (['The beginning…'], True))
        card.words.set_text(' Shorter. ')
        card.buttons[1].emit('clicked')
        self.assertEqual(sent, [{'optionId': 'plan_revise', 'version': 3, 'message': 'Shorter.'}])
        card.open.emit('clicked')  # the plan's window (WP-332), at the version asked about
        self.assertEqual((opened, card.open.get_visible()), ([3], True))
        card.draw({**fields, 'metadata': {'planApproval': {'plan': {'steps': []}, 'answer': 'A.', 'messageId': 'm'}}}, {})
        self.assertFalse(card.open.get_visible())

    def test_planned_by_the_planner_s_model_the_card_names_both_and_the_timeline_says_where_the_run_s_own_took_over(self):
        # WP-289: the role planner bound to another model than the tab's own, one listed after it, which the tab does
        # not choose.
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zulu']))
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        self.runtime.engine.set_role({'name': 'planner', 'hostId': self.storage.get_all_hosts()[0]['id'],
                                      'model': 'zulu'})
        tab = self.tab(window)
        script = [calls(plan_call(('Count', 'in_progress'), ('Tell', 'pending'))), answer('The plan: count, then tell.'),
                  answer('Counted and told.')]
        asked: list = []

        def chat(**kwargs):
            asked.append(kwargs.get('model'))
            turn = sum(1 for message in kwargs.get('messages') or () if message.get('role') == 'assistant')
            return script[min(turn, len(script) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Count the boxes.')
        pump_until(lambda: any(plan_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields))
        card = self.widget(tab, row).planned
        pump_until(lambda: card is not None and card.get_visible() and card.models.get_visible()
                   and all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        self.assertEqual(card.models.get_text(), _('Planned by {0}. {1} does the work.').format('zulu', 'test'))
        self.click(card.buttons[0])
        took = _('The plan was approved. {0} goes on from here.').format('test')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(asked, ['zulu', 'zulu', 'test'])
        pump_until(lambda: any(row.fields.get('name') == ev.STRETCH_MODEL for row in self.rows(tab, tl.NOTE)),
                   timeout=WAIT)
        # One note, where the run's own model took over, after the answer that ended planning; none where the planner's
        # began.
        notes = [row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.STRETCH_MODEL]
        self.assertEqual(len(notes), 1)
        kinds = [row.kind for row in self.rows(tab)]
        self.assertEqual(kinds[kinds.index(tl.INTERRUPT) + 1], tl.NOTE)
        drawn = self.widget(tab, notes[0])
        pump_until(lambda: drawn.content.get_text() == took, timeout=WAIT)
        self.assertEqual(drawn.title.get_text(), _('Model Changed'))
        # Each reply under its own model.
        replies = [row for row in self.rows(tab, tl.ASSISTANT) if row.fields.get('text')]
        pump_until(lambda: len([row for row in self.rows(tab, tl.ASSISTANT) if row.fields.get('text')]) == 2,
                   timeout=WAIT)
        replies = [row for row in self.rows(tab, tl.ASSISTANT) if row.fields.get('text')]
        self.assertEqual([tab.rows.labels(row)['model'] for row in replies], ['zulu', 'test'])
        # The role's row in the Models panel says what the change costs; no other row does.
        pump_until(lambda: 'planner' in tab.guards.pickers, timeout=WAIT)
        self.assertEqual(role_rows(tab.guards.roles_list)['planner'],
                         _('Chat') + '\n' + _(PLANNER_WORDS))
        self.assertEqual({name: said for name, said in role_rows(tab.guards.roles_list).items() if name != 'planner'},
                         {name: _('Chat') for name in ('writer', 'orchestrator')}
                         | {'judge': _('Decision'), 'illustrator': _('Image'), 'researcher': _('Embedding')})


STEPS = calls(plan_call(('Count', 'in_progress'), ('Tell', 'pending')))
DOCUMENT = calls({'function': {'name': 'write_plan', 'arguments': {'content': '# Tidy\n\nOne list.'}}})


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanPaneTests(AgentCase):
    """The side pane opened by itself at a session's first plan (WP-413), and the switches under the plan with their errors
    (WP-426). How wide the screen lets the window become is the test's own, whatever the display's."""

    def tab(self, window):
        """A new tab as `PlanPageTests` has it, once it is laid out: whether the pane has room is read from its width."""
        tab = PlanPageTests.tab(self, window)
        self.laid_out(tab)
        return tab

    def laid_out(self, tab):
        pump_until(lambda: tab.side.get_mapped() and tab.side.get_width() > 0, timeout=WAIT)

    def window(self, widest=3000):
        window, first = super().window()
        self.stack.enter_context(patch.object(window, '_widest', side_effect=lambda width: max(width, widest)))
        return window, first

    def planned(self, tab, *replies):
        """A run of `replies` made in the tab to its end, its plan read and drawn."""
        first = tab._newest()
        self.begin(tab, 'Count the boxes.', *replies)
        pump_until(lambda: tab._newest() is not None and tab._newest() is not first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.read(tab)
        return tab

    def read(self, tab):
        """The plan of the session as it stands, read since its newest run ended."""
        pump_until(lambda: tab._plan_key is not None and not tab._plan_key[2] and tab._plan_read[0] == tab._plan_key
                   and not tab._plan_reading, timeout=WAIT)

    def open_at(self, tab):
        """The panel the pane is open at; None for a pane closed."""
        return tab.side.chosen if tab.side.shown else None

    def test_the_first_steps_open_the_pane_as_they_are_written_and_a_later_plan_does_not_open_it_again(self):
        window, _first = self.window()
        tab = self.tab(window)
        go = threading.Event()
        self.addCleanup(go.set)

        def held(**kwargs):
            if not go.wait(WAIT * 4):
                raise RuntimeError('the run was never let go')
            return answer('Counted.')(**kwargs)
        self.begin(tab, 'Count the boxes.', STEPS, held)
        pump_until(lambda: self.open_at(tab) == 'plan' and tab.folded and tab.plan_page.drawing.get_mapped(), timeout=WAIT)
        self.status(tab, 'running')
        self.assertTrue(tab.side.buttons['plan'].get_active())
        self.assertEqual(tab.side.counts['plan'].get_text(), '0/2')
        go.set()
        self.settled(tab)
        window.pane_state.open = False  # closed, and not in this tab
        self.planned(tab, calls(plan_call(('Sort', 'completed'), ('Tell', 'pending'))), DOCUMENT, answer('Sorted.'))
        self.assertEqual((tab.side.counts['plan'].get_text(), self.open_at(tab)), ('1/2', None))

    def test_a_first_document_opens_the_pane_and_one_closed_in_the_tab_or_open_at_another_panel_is_left(self):
        window, _first = self.window()
        tab = self.planned(self.tab(window), DOCUMENT, answer('Written.'))
        self.assertEqual(self.open_at(tab), 'plan')
        self.assertFalse(tab.side.counts['plan'].get_visible())
        window.toggle_side_pane()
        # Closed in the tab before its first plan.
        closed = self.tab(window)
        window.toggle_side_pane()
        window.toggle_side_pane()
        self.planned(closed, STEPS, answer('Counted.'))
        self.assertEqual((closed.side.counts['plan'].get_text(), self.open_at(closed)), ('0/2', None))
        # Another panel is open.
        other = self.tab(window)
        other.side.add_panel('other', 'Other', 'tureen-plan-symbolic', Gtk.Box())
        other.side.show_panel('other')
        self.planned(other, STEPS, answer('Counted.'))
        self.assertEqual((other.side.counts['plan'].get_text(), self.open_at(other)), ('0/2', 'other'))

    def test_a_first_plan_opens_no_pane_in_a_tab_out_of_view_nor_once_it_is_shown(self):
        window, _first = self.window()
        for away in ('tab', 'section'):
            with self.subTest(away=away):
                tab = self.tab(window)
                go = threading.Event()
                self.addCleanup(go.set)

                def held(go=go, **kwargs):
                    if not go.wait(WAIT * 4):
                        raise RuntimeError('the run was never let go')
                    return STEPS(**kwargs)
                self.begin(tab, 'Count the boxes.', held, answer('Counted.'))
                self.status(tab, 'running')
                if away == 'tab':
                    self.opened(window.new_agent_tab())
                else:
                    window.section_stack.set_visible_child_name('chats')
                go.set()
                pump_until(lambda: tab.side.counts['plan'].get_text() == '0/2', timeout=WAIT)
                self.settled(tab)
                window.select_tab(tab)
                pump_until(tab.side.strip.get_mapped, timeout=WAIT)
                self.read(tab)
                self.assertIsNone(self.open_at(tab))

    def test_a_first_plan_opens_no_pane_that_would_lie_over_the_run(self):
        window, _first = self.window(widest=0)
        tab = self.planned(self.tab(window), STEPS, answer('Counted.'))
        self.assertEqual((tab.side.counts['plan'].get_text(), self.open_at(tab)), ('0/2', None))
        tab.side.buttons['plan'].emit('clicked')
        pump_until(lambda: tab.plan_page.drawing.get_mapped() and tab.side.over, timeout=WAIT)

    def test_a_session_opened_with_a_plan_opens_nothing_and_one_opened_with_none_opens_the_pane_at_its_first(self):
        window, _first = self.window()
        for had, opens in ((DOCUMENT, None), (STEPS, None), (None, 'plan')):
            with self.subTest(had=had):
                tab = self.planned(self.tab(window), *([had] if had else []), answer('Done.'))
                session = tab.strategy.chat_id
                self.close_agent(tab)
                window.pane_state.open = False
                tab = self.reopen(window, session)
                self.laid_out(tab)
                self.read(tab)
                self.assertIsNone(self.open_at(tab))
                self.planned(tab, calls(plan_call(('Sort', 'completed'), ('Tell', 'pending'))), answer('Sorted.'))
                self.assertEqual((tab.side.counts['plan'].get_text(), self.open_at(tab)), ('1/2', opens))

    def test_the_plan_s_switches_are_a_saved_agent_s_then_the_draft_s_and_the_session_s(self):
        engine = self.runtime.engine
        host = self.storage.get_all_hosts()[0]['id']
        stored = engine.put_agent({'document': {'format': 1, 'name': 'Planner', 'target': {'hostId': host, 'model': 'test'},
                                                'tools': ['kit_read'], 'settings': {PLAN_FIRST: True}}})['agent']
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab(stored['id']))
        first = tab.guards.plan_first.row
        pump_until(lambda: tab._agent is not None and tab._agent_now is not None and not tab._agents_reading
                   and not tab.plan_page.on() and first.get_active() and not tab.agent_mark.get_visible(), timeout=WAIT)
        self.show_panel(tab, 'plan')
        self.assertTrue(tab.plan_page.switch.get_mapped() and first.get_mapped())
        self.assertEqual(texts(tab.plan_page), [_(OFF)])
        tab.plan_page.switch.set_active(True)
        first.set_active(False)
        pump_until(lambda: tab.agent_mark.get_visible() and texts(tab.plan_page) == [_(NONE)], timeout=WAIT)
        settings = tab.read_draft()['settings']
        self.assertIn(plans.NAME, settings['tools'])
        self.assertEqual(settings['guards']['overrides'], {PLAN_FIRST: False})
        self.planned(tab, answer('Done.'))
        kept = engine.get_session({'contextId': tab.strategy.chat_id})['settings']
        self.assertIn(plans.NAME, kept['request']['tools'])
        self.assertEqual(kept['overrides'], {PLAN_FIRST: False})
        tab.plan_page.switch.set_active(False)
        first.set_active(True)

        def held():
            kept = engine.get_session({'contextId': tab.strategy.chat_id})['settings']
            return plans.NAME not in kept['request']['tools'] and kept['overrides'] == {PLAN_FIRST: True}
        pump_until(held, timeout=WAIT)

    def test_an_error_of_plan_again_and_of_plan_first_is_seen_in_the_pane_with_the_lower_half_folded(self):
        window, _first = self.window()
        tab = self.planned(self.tab(window), DOCUMENT, answer('Written.'))
        page, first = tab.plan_page, tab.guards.plan_first.row
        self.show_panel(tab, 'plan')
        self.assertTrue(tab.folded)
        with patch.dict(tab.engine.__dict__, update_session=Mock(side_effect=RuntimeError('No room is left.'))):
            page.show_document(page.document, {'at': '2026-12-28T10:00:00Z', 'version': 1}, 'One list.', True)
            self.click(page.again)
            pump_until(lambda: page.notice.get_mapped() and page.notice.get_text() == 'No room is left.', timeout=WAIT)
            page.say('')
            first.set_active(True)
            pump_until(lambda: page.notice.get_mapped() and page.notice.get_text() == 'No room is left.', timeout=WAIT)
            self.assertTrue(first.get_mapped() and first.get_subtitle() == 'No room is left.')  # and beside its switch
            self.assertTrue(tab.folded)
            self.assertFalse(tab.guards.notice.get_visible())
        pump_until(lambda: not tab.guards._reading and not tab.guards._busy, timeout=WAIT)
        first.set_active(not first.get_active())
        pump_until(lambda: not page.notice.get_visible(), timeout=WAIT)

    def test_the_switches_stand_under_the_plan_as_it_stands_and_first_where_there_is_none(self):
        window, _first = self.window()
        tab = self.tab(window)
        page, panel = tab.plan_page, tab.plan_panel
        switches = [page.switch, tab.guards.plan_first.row, tab.ask_switch]
        self.show_panel(tab, 'plan')

        def tops(*parts):
            pump_until(lambda: all(part.get_mapped() and part.get_height() > 0 for part in parts), timeout=WAIT)
            return [part.compute_bounds(panel.get_child())[1].get_y() for part in parts]

        def ordered(*parts):
            found = tops(*parts)
            self.assertEqual(found, sorted(set(found)))
        ordered(page.line, *switches)
        page.show({'steps': [{'step': f'Step {n}', 'status': 'pending'} for n in range(30)]}, False,
                  [('a', 'alpha', 'working', {'steps': [{'step': 'Look', 'status': 'in_progress'}]})])
        page.show_document({'version': 1, 'text': 'One list.'}, None, None, False)
        page.show_diagrams([{'name': 'flow', 'title': 'The flow', 'version': 1, 'versions': [{'version': 1}]}])
        ordered(page.drawing, page.copy, page.document_text, page.diagrams, page.agents_box, *switches)
        self.assertEqual(panel.get_vadjustment().get_value(), 0)
        # A document that was cleared: the line that says so, then the switches.
        page.show(None)
        page.show_diagrams(None)
        page.show_document(None, None, None, False, cleared=True,
                           versions=[{'version': 2, 'size': 0}, {'version': 1, 'size': 9}])
        ordered(page.version_line, *switches)

    def test_the_panel_with_the_switches_is_as_narrow_as_the_pane_may_be(self):
        window, _first = self.window()
        tab = self.tab(window)
        tab.side.pane_width = PANE_LEAST
        self.show_panel(tab, 'plan')
        self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)
        pump_until(lambda: tab.side.pane.get_width() == PANE_LEAST, timeout=WAIT)

    def test_the_switches_are_not_to_be_used_while_the_tab_is_read_and_the_plan_stays(self):
        window, _first = self.window()
        tab = self.tab(window)
        page = tab.plan_page
        switches = (page.switch, tab.guards.plan_first.row, tab.ask_switch)
        self.show_panel(tab, 'plan')
        page.show({'steps': [{'step': 'Count', 'status': 'pending'}]})
        pump_until(lambda: all(each.is_sensitive() for each in switches) and page.copy.get_mapped(), timeout=WAIT)
        tab.loading = True
        tab._changed()
        self.assertFalse(any(each.is_sensitive() for each in switches))
        self.assertTrue(page.drawing.is_sensitive() and page.copy.is_sensitive())
        tab.loading = False
        tab._changed()
        self.assertTrue(all(each.is_sensitive() for each in switches))


def ask_call(*questions):
    """A call of `ask_user` asking `questions` (WP-290)."""
    return {'function': {'name': 'ask_user', 'arguments': {'questions': list(questions)}}}


DATABASE = {'question': 'Which database?', 'recommended': 'Postgres',
            'options': [{'label': 'SQLite', 'description': 'One file.'},
                        {'label': 'Postgres', 'description': 'A server.'}]}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AskQuestionTests(AgentCase):
    """The agent's questions with options (WP-290) in the agent tab: the card, kept with the plan's, whose
    window it shares; and its switch, on the Plan panel (WP-426)."""
    tab = PlanPageTests.tab

    def ran(self, tab, task):
        """The request of a run made in the tab to its end."""
        first = tab._newest()
        self.begin(tab, task, answer('Done.'))
        pump_until(lambda: tab._newest() is not None and tab._newest() is not first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        return self.storage.db.runs.get_run(tab._newest().task_id)['request']

    def test_the_question_s_switch_off_and_on_is_what_a_draft_a_session_and_a_saved_agent_hold(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.show_panel(tab, 'plan')
        self.assertTrue(tab.ask_switch.get_mapped())
        self.assertEqual((tab.ask_switch.get_title(), tab.ask_switch.get_active()), (_('Ask a Question'), True))
        self.assertIn(presets.ASK, tab.tool_names())
        count = tab.side.counts['tools'].get_text()
        tab.ask_switch.set_active(False)
        named = tab.tool_names()
        self.assertNotIn(presets.ASK, named)
        self.assertIn(presets.PLAN, named)  # the plan's switch is its own
        self.assertEqual((tab.read_draft()['settings']['tools'], tab.side.counts['tools'].get_text()),
                         (named, count))  # not of the count
        stored = self.runtime.engine.put_agent({'document': {'format': 1, 'name': 'Asks Nothing',
                                                             **tab.agent_fields()}})['agent']
        self.assertEqual(self.ran(tab, 'Look around.')['tools'], named)

        def kept():
            settings = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['settings']
            return settings['request']['tools']
        self.assertEqual(kept(), named)
        tab.ask_switch.set_active(True)
        pump_until(lambda: presets.ASK in kept(), timeout=WAIT)
        self.assertIn(presets.ASK, self.ran(tab, 'Go on.')['tools'])
        # A tab of the saved agent has it off, and its run is not sent it.
        saved = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: saved._agent is not None and saved._agent_now is not None and not saved._agents_reading
                   and not saved.picker.input.pending_model_selection and not saved.tools_unread(), timeout=WAIT)
        self.assertEqual((saved.ask_switch.get_active(), saved.agent_mark.get_visible()), (False, False))
        self.assertEqual(self.ran(saved, 'Look around.')['tools'], named)

    def test_the_card_asks_and_the_answer_is_the_call_s_result_and_the_row_says_it(self):
        from src.widgets.ask_question import ask_question
        window, _first = self.window()
        tab = self.tab(window)
        script = [calls(ask_call(DATABASE)), answer('Postgres it is.')]
        seen: list = []

        def chat(**kwargs):
            messages = kwargs.get('messages') or []
            seen.append(messages)
            turn = sum(1 for message in messages if message.get('role') == 'assistant')
            return script[min(turn, len(script) - 1)](**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Set up the store.')
        pump_until(lambda: any(ask_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if ask_question(row.fields))
        widget = self.widget(tab, row)
        pump_until(lambda: widget.agent is not None and widget.agent.get_visible() and widget.agent.asked
                   and widget.agent.asked[0].buttons[0].get_sensitive(), timeout=WAIT)
        card = widget.agent
        self.assertFalse(widget.large.get_visible())
        self.assertTrue(widget.planned is None or not widget.planned.get_visible())
        self.assertFalse(card.send.get_sensitive())
        card.asked[0].buttons[1].set_active(True)
        pump_until(card.send.get_sensitive, timeout=WAIT)
        self.click(card.send)
        self.settled(tab)
        pump_until(lambda: _('{question} — {answer}').format(question='Which database?', answer='Postgres')
                   in card.answered.get_text(), timeout=WAIT)
        tool = [message for message in seen[-1] if message.get('role') == 'tool']
        self.assertTrue(tool and tool[-1]['content'].startswith('The person answered.'), tool)
        self.assertIn('"picked":"Postgres"', tool[-1]['content'].replace(' ', ''))

    def test_stop_on_the_card_stops_the_run(self):
        from src.widgets.ask_question import ask_question
        window, _first = self.window()
        tab = self.tab(window)
        self.chat.side_effect = calls(ask_call(DATABASE))
        self.begin(tab, 'Set up the store.')
        pump_until(lambda: any(ask_question(row.fields) for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if ask_question(row.fields))
        widget = self.widget(tab, row)
        pump_until(lambda: widget.agent is not None and widget.agent.stop.get_visible(), timeout=WAIT)
        self.click(widget.agent.stop)
        self.settled(tab)
        pump_until(lambda: self.runtime.engine.get_task({'id': self.newest(tab)})['status']['state'] == rec.CANCELED,
                   timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
