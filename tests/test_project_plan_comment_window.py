"""The person's comments in the window of a project's plan (step 25, WP-471b), from a real main window over a real engine, with agents at work whose host is scripted: on words, on a diagram of the project and
on the whole plan, kept with the plan through a closed window; changed and removed, and the keyboard's focus then; refused, and answered too late or not at all; sent to one of two agents, on their way to it, read, or
there again as it ended before; refused as they are sent, and sent with no answer; to whom they can be sent, and by whom nobody is replaced; beside the editor; and what closing and deleting say of them. Needs
a display."""
import threading
import unittest
import uuid
from gettext import gettext as _, ngettext
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import plan_comments
from src.agent.request import send_params
from src.engine import records as rec
from src.engine.connection import ConnectionClosed
from src.engine.engine import MAX_RUNNING
from src.engine.errors import ClientNotPermittedError, EngineError
from src.widgets.plan_comment_list import diagrams, selectable
from src.widgets.plan_window import UNSAVED
from src.widgets.project_parts import holds_focus
from test_chat_view import answer
from test_plan_editor import EditorCase
from test_project_plan_window import FLOW, SHOWS
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until

LOST = ConnectionClosed('The connection was lost')
NO_ANSWER = 'There was no answer, so what you wrote may not be kept yet. Try again: it is kept only once.'
TO = '“{session}”: {work}'
# What the button says where no agent is at work: it is for a new one.
STARTS = (True, True, _('Opens an agent’s tab with them as its message. They stay here until it is run.'))
NOT_KNOWN = 'There was no answer as they were sent, so it is not known yet whether they arrived.'


class CommentCase(EditorCase):
    def setUp(self):
        super().setUp()
        self.at_work = {}
        self.chat.side_effect = self.replies

    # Agents at work.

    def replies(self, **given):
        """The host: the first request of each agent waits until that is let go, and fails where it is to, and each is kept with what the person said in it."""
        said = [each['content'] for each in given['messages'] if each['role'] == 'user']
        agent = next((agent for agent in self.at_work.values() if any(agent.task in words for words in said)), None)
        if agent is not None:
            agent.asked.append(said)
            agent.reached.set()
            agent.let.wait(WAIT)
            if agent.fails:
                raise RuntimeError('The host is gone')
        yield from answer('Done.')(**given)

    def works(self, plan, title='Pages', task=None, purpose='task'):
        """An agent at work on the plan, in a session of this title."""
        session = str(uuid.uuid4())
        agent = self.at_work[session] = SimpleNamespace(session=session, title=title, task=f'Do {session}.', asked=[], reached=threading.Event(), let=threading.Event(), fails=False)
        self.addCleanup(agent.let.set)
        self.storage.db.runs.create_session(session, 'agent', title)
        self.engine.update_session({'contextId': session, 'projectId': self.project, 'planId': plan, **({'planWork': {'for': purpose, 'task': task}} if task else {})})
        host = self.storage.get_all_hosts()[0]
        agent.run = self.engine.send(send_params(agent.task, rec.target(host['id'], 'test', host['name']), context_id=session, tools=[]))['id']
        self.assertTrue(agent.reached.wait(WAIT))
        return agent

    def ends(self, agent, fails=False):
        """The agent goes on: it reads what was sent to it and ends, or its request fails and it ends with that."""
        agent.fails = fails
        agent.let.set()
        pump_until(lambda: self.engine.get_task({'id': agent.run})['status']['state'] in rec.TERMINAL, timeout=WAIT)

    # The comments.

    def select(self, window, passage):
        """These words selected in the document, as a drag over them selects them."""
        part = next(part for part in selectable(window._views) if isinstance(part, Gtk.Label) and passage in part.get_text())
        at = part.get_text().index(passage)
        part.select_region(at, at + len(passage))
        pump_until(window.comment.get_sensitive, timeout=WAIT)

    def writes_in(self, window, text):
        self.has(window, lambda: window.form.words.get_mapped() and window.form.words.is_focus())
        window.form.words.get_buffer().set_text(text)
        pump_until(window.form.add.get_sensitive, timeout=WAIT)
        self.click(window.form.add)

    def comments(self, window, text, passage=None):
        """A comment on these words, or on the whole plan, once it is listed."""
        if passage is None:
            self.click(window.listed.whole)
        else:
            self.select(window, passage)
            self.click(window.comment)
        self.writes_in(window, text)
        self.has(window, lambda: not window.form.get_visible() and text in self.listed(window) and window.still())

    def listed(self, window):
        return [row.words.get_text() for row in window.listed.rows]

    def stored(self, plan):
        return [each['text'] for each in self.reads(plan)['comments']]

    def elsewhere(self, plan, *texts, **changes):
        """Another window's changes of them."""
        self.engine.change_plan_comments({'id': plan, **({'add': [{'version': 1, 'quote': '', 'heading': '', 'text': text, 'diagram': False, 'named': False} for text in texts]} if texts else {}), **changes})

    def going(self, window):
        """What is said of each that is on its way, '' for one that is not; such a one has no button."""
        for row in window.listed.rows:
            self.assertEqual(row.edit.get_mapped() or row.remove.get_mapped(), not row.going.get_visible())
        return [row.going.get_text() for row in window.listed.rows]

    def sends(self, window, *texts, to='Pages'):
        """These comments, all there are, sent by the window's button, which has the keyboard's focus; once they are on their way."""
        for text in texts:
            self.comments(window, text)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session=to, work=_('works on the plan')))
        window.listed.send.grab_focus()
        self.click(window.listed.send)
        self.goes(window, to)

    def goes(self, window, to='Pages'):
        words = _('On its way to “{session}”, which reads it with its next request.').format(session=to)
        self.has(window, lambda: window.still() and bool(window.listed.rows) and {row.going.get_text() for row in window.listed.rows} == {words})
        self.assertEqual(set(self.going(window)), {words})

    def line(self, window):
        """What is said of whom they go to or went to, '' for nothing."""
        line = window.recipients.sent.get_first_child()
        return line.get_text() if line is not None and window.recipients.sent.get_visible() else ''

    def were_read(self, window, to='Pages'):
        self.has(window, lambda: not window.listed.rows and window.still())
        self.assertEqual((self.line(window), window.recipients.trouble.get_visible(), self.stored(window.plan_id)), (_('Sent to “{session}”.').format(session=to), False, []))

    def says(self, window):
        """(whether the button is there, whether it may be pressed, what is said under it)."""
        return window.listed.send.get_visible(), window.listed.send.get_sensitive(), window.listed.note.get_text() if window.listed.note.get_visible() else ''

    def offers(self, window, *wanted):
        try:
            pump_until(lambda: window.still() and self.says(window) == wanted, timeout=WAIT)
        except AssertionError:
            self.fail(f'{self.says(window)} is said, and not {wanted}')

    def chooses(self, window, agent):
        self.choose(window.recipients.choice, agent.run)

    def troubled(self, window, words):
        self.has(window, lambda: window.recipients.trouble.get_text() == words)

    def losing(self, name, made=lambda _params: False, times=None):
        """A call of the engine's whose answer is lost with the connection, `times` of them, None for each; `made(params)`: whether it was carried out for all that."""
        call, left = getattr(self.engine, name), [times]

        def lost(params):
            if left[0] == 0:
                return call(params)
            left[0] = None if left[0] is None else left[0] - 1
            if made(params):
                call(params)
            raise LOST
        return patch.object(self.engine, name, side_effect=lost)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class KeptTests(CommentCase):
    def test_on_words_on_a_diagram_and_on_the_whole_plan_they_are_there_as_the_window_is_opened_again(self):
        plan = self.plan(text=SHOWS)
        self.draws('flow', FLOW)
        window = self.open(plan, 1)
        self.assertEqual((window.comment.get_visible(), window.comment.get_sensitive(), window.listed.get_visible(), window.listed.send.get_visible()), (True, False, True, False))
        self.comments(window, '<b>Why</b> & so?', 'goes so')
        diagram, = diagrams(window._views)
        window._comment_on(diagram)
        self.writes_in(window, 'And back?')
        self.has(window, lambda: len(window.listed.rows) == 2)
        self.comments(window, 'Shorter.')
        self.assertEqual([(each['quote'], each['heading'], each['diagram'], each['named'], each['version'], each['text']) for each in self.reads(plan)['comments']], [
            ('goes so', 'Plan', False, False, 1, '<b>Why</b> & so?'), ('flow', 'Plan', True, True, 1, 'And back?'), ('', '', False, False, 1, 'Shorter.')])
        self.offers(window, *STARTS)
        window.leave()
        self.assertTrue(window.closed)
        self.writes(plan, '# Plan\n\nIt goes otherwise.\n')
        window = self.open(plan, 2)
        self.has(window, lambda: len(window.listed.rows) == 3)
        self.assertEqual([row.gone.get_visible() for row in window.listed.rows], [True, True, False])
        self.assertEqual(window.listed.rows[0].under.get_text(), f'Plan · {_("on version {n}").format(n=1)}')
        self.assertEqual(self.listed(window)[0], '<b>Why</b> & so?')
        self.choose(window.choice, 1)
        self.shows(plan, 1)
        self.has(window, lambda: not any(row.gone.get_visible() for row in window.listed.rows))

    def test_one_is_changed_and_removed_and_the_focus_goes_to_no_button_that_removes(self):
        plan = self.plan()
        window = self.open(plan, 1)
        for text in ('One', 'Two', 'Three'):
            self.comments(window, text)
        self.click(window.listed.rows[1].edit)
        self.writes_in(window, 'Two again')
        self.has(window, lambda: self.listed(window) == ['One', 'Two again', 'Three'] and window.still())
        for left in (['One', 'Three'], ['One']):
            window.listed.rows[1].remove.grab_focus()
            self.click(window.listed.rows[1].remove)
            self.has(window, lambda left=left: self.listed(window) == left and window.still())
            self.assertIs(window.get_focus(), window.listed.rows[-1])
        window.listed.rows[0].remove.grab_focus()
        self.click(window.listed.rows[0].remove)
        self.has(window, lambda: not window.listed.rows and window.still())
        self.assertIs(window.get_focus(), window.listed.whole)
        self.assertEqual(self.stored(plan), [])

    def test_another_window_s_are_listed_and_one_it_took_away_is_written_again_as_a_new_one(self):
        plan = self.plan()
        window = self.open(plan, 1)
        self.comments(window, 'Mine')
        window.listed.rows[0].grab_focus()
        self.elsewhere(plan, 'Theirs')
        self.has(window, lambda: self.listed(window) == ['Mine', 'Theirs'])
        self.assertIs(window.get_focus(), window.listed.rows[0])  # the focus stays at its comment
        self.click(window.listed.rows[0].edit)
        self.elsewhere(plan, remove=[self.reads(plan)['comments'][0]['id']])
        self.has(window, lambda: self.listed(window) == ['Theirs'])
        self.writes_in(window, 'Mine again')
        self.has(window, lambda: self.listed(window) == ['Theirs', 'Mine again'])
        self.assertEqual(self.stored(plan), ['Theirs', 'Mine again'])

    def test_one_that_is_refused_stays_in_the_form_which_says_why(self):
        plan = self.plan()
        window = self.open(plan, 1)
        self.click(window.listed.whole)
        self.writes_in(window, 'x' * 4001)
        words = _('This comment has {size} characters, and a comment may have at most {most}, so nothing was saved.').format(size=4001, most=4000)
        self.has(window, lambda: window.form.refused.get_text() == words)
        self.assertEqual((window.form.text(), window.form.words.get_editable(), window.listed.rows, window.form.get_visible()), ('x' * 4001, True, [], True))
        self.writes_in(window, 'Shorter')
        self.has(window, lambda: self.listed(window) == ['Shorter'] and not window.form.get_visible())

    def test_cancel_and_escape_wait_for_the_answer_so_that_no_refusal_comes_after_the_words_are_gone(self):
        plan, go, asked = self.plan(), threading.Event(), threading.Event()
        window, change = self.open(plan, 1), self.engine.change_plan_comments
        self.addCleanup(go.set)

        def late(params):
            asked.set()
            go.wait(WAIT)
            return change(params)
        with patch.object(self.engine, 'change_plan_comments', side_effect=late):
            self.click(window.listed.whole)
            self.writes_in(window, 'x' * 4001)
            pump_until(asked.is_set, timeout=WAIT)
            self.click(window.form.cancel)
            window._escape()
            self.assertEqual((window.form.get_visible(), window.form.waiting, window.form.text(), window.closed), (True, True, 'x' * 4001, False))
            go.set()
            self.has(window, lambda: window.form.refused.get_visible())
        self.assertEqual((window.form.text(), window.form.words.get_editable()), ('x' * 4001, True))
        self.click(window.form.cancel)  # now it is the person's word
        self.assertFalse(window.form.get_visible())

    def test_one_under_a_heading_longer_than_what_is_kept_of_it_is_gone_to_all_the_same(self):
        plan = self.plan(text=f'# {"Long " * 200}\n\nUnder it.\n')
        window = self.open(plan, 1)
        self.comments(window, 'Which?', 'Under it')
        heading = self.reads(plan)['comments'][0]['heading']
        self.assertEqual((len(heading) <= 600, heading[-1]), (True, '…'))
        with patch.object(window, '_scroll_to_text') as gone:
            window._go_to_comment(window.listed.rows[0].comment)
        self.assertIn('Under it', gone.call_args.args[0].get_text())

    def test_one_whose_answer_was_lost_is_neither_added_twice_nor_lost(self):
        plan = self.plan()
        window = self.open(plan, 1)
        for made in (False, True):
            with self.subTest(made=made):
                self.elsewhere(plan, remove=[each['id'] for each in self.reads(plan)['comments']] or [99])
                self.has(window, lambda: not window.listed.rows and window.still())
                # Saved again before the plan was read.
                with self.losing('change_plan_comments', lambda _params, made=made: made, 1), patch.object(window, '_read'):
                    self.click(window.listed.whole)
                    self.writes_in(window, 'Once')
                    self.has(window, lambda: window.form.refused.get_text() == _(NO_ANSWER))
                    self.assertEqual(window.form.text(), 'Once')
                    window.form.words.get_buffer().set_text('Once, and changed')
                    self.click(window.form.add)
                    self.has(window, lambda: not window.form.get_visible())
                self.assertEqual(self.stored(plan), ['Once, and changed'])
                window._read()
                self.has(window, lambda: self.listed(window) == ['Once, and changed'] and window.still())
        # Found as the plan is read: the form has nothing left to keep.
        with self.losing('change_plan_comments', lambda _params: True, 1):
            self.click(window.listed.whole)
            self.writes_in(window, 'Found')
            self.has(window, lambda: not window.form.get_visible() and self.listed(window) == ['Once, and changed', 'Found'])
        self.assertEqual(self.stored(plan), ['Once, and changed', 'Found'])

    def test_a_removal_that_failed_is_said_and_no_longer_once_it_is_gone(self):
        plan = self.plan()
        window = self.open(plan, 1)
        self.comments(window, 'One')
        with self.losing('change_plan_comments'):
            self.click(window.listed.rows[0].remove)
            self.assertEqual(window.comments.unsent(), [])  # not sent any more while it is on its way out
            self.troubled(window, _('The comment was not removed: {0}').format(LOST))
        self.assertEqual((self.listed(window), len(window.comments.unsent())), (['One'], 1))
        self.elsewhere(plan, remove=[self.reads(plan)['comments'][0]['id']])
        self.troubled(window, '')
        self.assertEqual(self.listed(window), [])

    def test_the_window_closes_once_one_on_its_way_is_kept_and_asks_where_one_is_only_written(self):
        plan, go = self.plan(), threading.Event()
        window, change = self.open(plan, 1), self.engine.change_plan_comments
        self.addCleanup(go.set)

        def late(params):
            go.wait(WAIT)
            return change(params)
        with patch.object(self.engine, 'change_plan_comments', side_effect=late):
            self.click(window.listed.whole)
            self.writes_in(window, 'At once')
            window.choice.grab_focus()  # the person goes on elsewhere
            focus = window.get_focus()
            go.set()
            self.has(window, lambda: self.listed(window) == ['At once'] and window.still())
            self.assertEqual((window.form.get_visible(), window.get_focus()), (False, focus))
            self.elsewhere(plan, remove=[self.reads(plan)['comments'][0]['id']])
            self.has(window, lambda: not window.listed.rows and window.still())
            go.clear()
            self.click(window.listed.whole)
            self.writes_in(window, 'On its way')
            window.leave()
            self.assertFalse(window.closed)
            go.set()
            pump_until(lambda: window.closed, timeout=WAIT)
        self.assertEqual(self.stored(plan), ['On its way'])
        window = self.open(plan, 1)
        self.has(window, lambda: self.listed(window) == ['On its way'])
        self.click(window.listed.rows[0].edit)
        window.leave()  # nothing was written in it
        self.assertTrue(window.closed)
        window = self.open(plan, 1)
        self.click(window.listed.whole)
        window.form.words.get_buffer().set_text('Half a com')
        window.leave()
        question = self.asked(window)
        self.assertEqual(question.get_body(), _('A comment you wrote is not added. It is lost if you close the window.'))
        self.answers(question, 'cancel')
        self.assertEqual((window.closed, window.form.text()), (False, 'Half a com'))
        window.leave()
        self.answers(self.asked(window), 'leave')
        pump_until(lambda: window.closed, timeout=WAIT)
        self.assertEqual(self.stored(plan), ['On its way'])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SentTests(CommentCase):
    def message(self, window, these=None):
        found = self.reads(window.plan_id)
        return plan_comments.project_message(these or found['comments'], 1, '', found['number'], found['name'])

    def test_sent_to_one_of_two_agents_that_one_is_told_and_the_other_not(self):
        plan = self.plan('<b>The "Plan"</b>')
        self.tasks(plan, 'First', 'Second')
        one, two = self.works(plan, MARKUP), self.works(plan, 'Reads', 2, 'review')
        window = self.open(plan, 1)
        self.comments(window, 'Why "so"?', 'Keep it small')
        self.offers(window, True, False, '')  # nobody is chosen for the person
        choice = window.recipients.choice
        self.assertTrue(choice.get_mapped())
        self.assertEqual(choice.listed[0], (None, _('Choose a Session')))
        self.assertEqual(dict(choice.listed[1:]), {one.run: _(TO).format(session=MARKUP, work=_('works on the plan')),
                                                   two.run: _(TO).format(session='Reads', work=_('reviews task {number}').format(number=2))})
        self.chooses(window, two)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Reads', work=_('reviews task {number}').format(number=2)))
        expected = self.message(window)
        window.listed.send.grab_focus()
        self.click(window.listed.send)
        self.goes(window, 'Reads')
        self.assertIs(window.get_focus(), window.listed.whole)
        self.assertEqual((self.offers(window, False, False, ''), self.line(window), choice.get_visible(), self.stored(plan)), (None, '', False, ['Why "so"?']))
        window.listed.rows[0].grab_focus()
        for agent in (one, two):
            self.ends(agent)
        self.were_read(window, 'Reads')
        self.assertIs(window.get_focus(), window.listed.whole)
        self.has(window, window.recipients.sent.get_first_child().show_button.get_mapped)
        self.assertEqual((one.asked, two.asked[-1][-1]), ([[one.task]], expected))
        self.assertTrue(expected.startswith('Comments on version 1 of the document of plan 1, "<b>The \\"Plan\\"</b>":\n\n1. On "Keep it small"'))
        # Until the next comment.
        self.comments(window, 'More')
        self.assertFalse(window.recipients.sent.get_visible())
        self.offers(window, *STARTS)

    def test_while_they_are_being_sent_the_button_is_off_and_what_is_written_then_is_kept_after(self):
        plan = self.plan()
        agent, go, send, sent = self.works(plan), threading.Event(), self.engine.send_plan_comments, []
        self.addCleanup(go.set)
        window = self.open(plan, 1)
        for text in ('One', 'Two'):
            self.comments(window, text)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        self.assertFalse(window.recipients.choice.get_visible())  # there is one agent alone
        expected = self.message(window)

        def late(params):
            sent.append(params)
            go.wait(WAIT)
            return send(params)
        with patch.object(self.engine, 'send_plan_comments', side_effect=late):
            self.click(window.listed.rows[1].edit)
            self.click(window.listed.send)
            pump_until(lambda: sent, timeout=WAIT)
            self.assertEqual((window.listed.send.get_visible(), window.listed.send.get_sensitive(), self.line(window)), (True, False, _('Sending to “{session}”…').format(session='Pages')))
            self.assertEqual(window.recipients.sent.get_first_child().label.get_accessible_role(), Gtk.AccessibleRole.STATUS)
            window._send_comments()  # once more: they are being sent
            self.writes_in(window, 'Two again')
            go.set()
            words = _('This comment is on its way to an agent, so it can be neither changed nor removed.')
            self.has(window, lambda: window.form.refused.get_text() == words and window.still())
        self.goes(window)
        self.assertEqual((len(sent), self.listed(window), window.form.text()), (1, ['One', 'Two'], 'Two again'))
        self.ends(agent)
        self.were_read(window)
        self.assertEqual(agent.asked[-1][-1], expected)
        self.click(window.form.add)  # what it was written in place of has been read: it is a new one
        self.has(window, lambda: self.listed(window) == ['Two again'] and not window.form.get_visible())
        self.assertEqual((self.stored(plan), self.line(window)), (['Two again'], ''))

    def test_one_written_after_them_is_sent_on_its_own(self):
        plan = self.plan()
        one, two = self.works(plan, 'One'), self.works(plan, 'Two')
        window = self.open(plan, 1)
        self.comments(window, 'First')
        for agent, text in ((one, 'Second'), (two, None)):
            self.chooses(window, agent)
            self.offers(window, True, True, _('To “{session}”: {work}').format(session=agent.title, work=_('works on the plan')))
            self.click(window.listed.send)
            self.has(window, lambda: window.still() and all(self.going(window)))
            if text is not None:
                self.comments(window, text)
        words = _('On its way to “{session}”, which reads it with its next request.')
        self.assertEqual(self.going(window), [words.format(session='One'), words.format(session='Two')])
        self.ends(two)
        self.has(window, lambda: self.listed(window) == ['First'] and window.still())
        self.assertEqual(self.line(window), _('Sent to “{session}”.').format(session='Two'))
        self.ends(one)
        self.were_read(window, 'One')
        for agent, text in ((one, 'First'), (two, 'Second')):
            said, = (said for said in agent.asked[-1] if said.startswith('Comments on'))
            self.assertEqual([each in said for each in ('First', 'Second')], [each == text for each in ('First', 'Second')])

    def test_an_agent_that_ends_before_it_reads_them_leaves_them_to_be_sent_to_another(self):
        plan = self.plan()
        agent = self.works(plan, 'Stopped')
        window = self.open(plan, 1)
        self.sends(window, 'One', to='Stopped')
        window.listed.rows[0].grab_focus()
        self.engine.cancel_task({'id': agent.run})
        self.ends(agent)
        words = _('“{session}” ended before it read them.').format(session='Stopped')
        self.troubled(window, words)
        self.assertEqual((self.going(window), self.line(window), self.stored(plan)), ([''], '', ['One']))
        self.assertIs(window.get_focus(), window.listed.rows[0])
        self.assertFalse(any(said.startswith('Comments on') for asked in agent.asked for said in asked))
        window.leave()
        window = self.open(plan, 1)  # it is the plan that knows it, and no window
        self.troubled(window, words)
        other = self.works(plan, 'Other')
        self.sends(window, to='Other')
        self.assertFalse(window.recipients.trouble.get_visible())
        self.ends(other)
        self.were_read(window, 'Other')
        self.assertIn('\nOne', other.asked[-1][-1])
        agent = self.works(plan, 'Gone')
        self.sends(window, 'One', to='Gone')
        self.engine.delete_session({'contextId': agent.session})
        self.troubled(window, _('The agent they were sent to ended before it read them.'))
        self.assertEqual(self.going(window), [''])

    def test_an_agent_whose_host_fails_has_them_in_its_session(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        self.comments(window, 'One')
        expected = self.message(window)
        self.sends(window)
        self.ends(agent, fails=True)
        self.assertEqual(self.engine.get_task({'id': agent.run})['status']['state'], rec.FAILED)
        self.were_read(window)
        with self.storage.db._get_conn() as conn:
            self.assertEqual([row[0] for row in conn.execute("SELECT content FROM messages WHERE session_id=? AND role='user' ORDER BY position", (agent.session,))], [agent.task, expected])

    def test_what_another_window_sent_is_on_its_way_here_too_and_gone_once_it_is_read(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        self.sends(window, 'One')
        window.leave()
        window = self.open(plan, 1)
        self.goes(window)
        self.elsewhere(plan, 'Two')
        self.has(window, lambda: self.listed(window) == ['One', 'Two'] and window.still())
        self.engine.send_plan_comments({'id': plan, 'comments': [self.reads(plan)['comments'][1]['id']], 'taskId': agent.run, 'text': 'Two.'})
        self.goes(window)
        self.offers(window, False, False, '')
        self.ends(agent)
        self.were_read(window)

    def test_one_that_was_changed_since_sends_none_and_says_so(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        for text in ('One', 'Two'):
            self.comments(window, text)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        with patch.object(window, '_wanted'):  # not told of it yet
            self.elsewhere(plan, change=[{'id': self.reads(plan)['comments'][0]['id'], 'version': 1, 'quote': '', 'heading': '', 'text': 'Theirs', 'diagram': False, 'named': False}])
            self.click(window.listed.send)
            self.troubled(window, _('The comments have changed since, so none was sent. Look at them again.'))
        self.has(window, lambda: self.listed(window) == ['Theirs', 'Two'] and window.still())
        self.assertEqual(self.going(window), ['', ''])
        self.sends(window)
        self.ends(agent)
        self.were_read(window)

    def test_to_one_that_ended_meanwhile_all_stay_and_it_is_said_at_the_button(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        self.comments(window, 'One')
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        with patch.object(window, '_wanted'):  # not told of it yet
            self.ends(agent)
            self.click(window.listed.send)
            self.has(window, lambda: window.recipients.trouble.get_text().startswith(_('The comments could not be sent: {0}').format('')))
        self.offers(window, *STARTS)  # read again
        self.assertEqual((self.stored(plan), self.listed(window), window.recipients.sent.get_visible()), (['One'], ['One'], False))
        self.comments(window, 'Two')
        self.assertFalse(window.recipients.trouble.get_visible())  # the person went on

    def test_the_one_chosen_that_ends_before_the_press_is_replaced_by_none(self):
        plan = self.plan()
        one, two = self.works(plan, 'One'), self.works(plan, 'Two')
        window = self.open(plan, 1)
        self.comments(window, 'Mine')
        self.chooses(window, one)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='One', work=_('works on the plan')))
        window.listed.send.grab_focus()
        self.ends(one)
        self.offers(window, True, False, _('The agent you chose takes no message now. Choose again.'))  # though one alone is left
        self.assertFalse(holds_focus(window.listed.send) or holds_focus(window.recipients.choice))
        self.assertEqual([run for run, _words in window.recipients.choice.listed], [None, two.run])
        window._send_comments()
        self.assertEqual((self.stored(plan), window.comments.sending), (['Mine'], False))
        self.chooses(window, two)
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Two', work=_('works on the plan')))
        self.ends(two)
        self.offers(window, *STARTS)

    def test_with_no_answer_they_are_neither_sent_twice_nor_lost(self):
        plan = self.plan()
        agent, other = self.works(plan), None
        window = self.open(plan, 1)
        self.comments(window, 'One')
        to = (True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        for arrives in (False, True):
            with self.subTest(arrives=arrives), self.losing('send_plan_comments', lambda _params, arrives=arrives: arrives) as sent:
                self.offers(window, *to)
                with patch.object(window, '_read'):  # the connection is away
                    self.click(window.listed.send)
                    self.troubled(window, _(NOT_KNOWN))
                    self.assertEqual((self.says(window), self.line(window), self.going(window)), ((True, False, to[-1]), '', ['']))
                    window._send_comments()
                window._wanted()  # there again
                self.troubled(window, '')
                self.assertEqual(sent.call_count, 1)
        self.goes(window)
        self.ends(agent)
        self.were_read(window)
        self.assertEqual(len([said for said in agent.asked[-1] if said.startswith('Comments on')]), 1)
        # It had read them by then.
        other = self.works(plan)
        self.comments(window, 'Two')
        self.offers(window, *to)
        with self.losing('send_plan_comments', lambda _params: True), patch.object(window, '_read'):
            self.click(window.listed.send)
            self.troubled(window, _(NOT_KNOWN))
            self.ends(other)
        window._wanted()
        self.were_read(window)

    def test_a_fault_of_the_daemon_is_said_in_its_words_and_may_have_been_done(self):
        plan = self.plan()
        self.works(plan)
        window = self.open(plan, 1)
        fault = EngineError('The storage is not taking writes')
        with patch.object(self.engine, 'change_plan_comments', side_effect=fault):
            self.click(window.listed.whole)
            self.writes_in(window, 'One')
            self.has(window, lambda: window.form.refused.get_text() == fault.message and window.still())
        self.click(window.form.add)
        self.has(window, lambda: self.listed(window) == ['One'] and window.still())
        to = (True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        self.offers(window, *to)
        with patch.object(self.engine, 'send_plan_comments', side_effect=fault):
            with patch.object(window, '_read'):
                self.click(window.listed.send)
                self.troubled(window, fault.message)
                self.assertFalse(window.listed.send.get_sensitive())
            window._wanted()
            self.offers(window, *to)
            self.troubled(window, fault.message)  # they were not sent, and this is why
        # A run of another connection's that uses a ChatGPT plan: what is said is not of the sign-in.
        with patch.object(self.engine, 'send_plan_comments', side_effect=ClientNotPermittedError('Check your ChatGPT sign-in')):
            self.click(window.listed.send)
            self.troubled(window, _('This agent takes messages only from where it was started, so the comments were not sent.'))
        self.offers(window, *to)

    def test_who_takes_none_and_a_press_meant_for_another(self):
        plan = self.plan()
        self.elsewhere(plan, 'One')
        window = self.open(plan, 1)
        self.has(window, lambda: self.listed(window) == ['One'])

        def worker(number, state, takes=False):
            return {'contextId': f's{number}', 'taskId': f'r{number}', 'title': f'Session {number}', 'state': state, 'for': 'plan', 'task': None, 'version': None, 'takesMessage': takes}
        later = _('They can be sent once the run goes on.')
        for states, said in ((('waiting',), (True, False, later)), (('paused', 'queued'), (True, False, later)), (('working', 'waiting'), (True, False, later)),
                             (('working',), (True, False, _('The agents at work on this plan take no message now.'))), ((), STARTS)):
            with self.subTest(states=states):
                window.plan = {**window.plan, 'workers': [worker(number, state) for number, state in enumerate(states)]}
                window._draw_sending()
                self.assertEqual((self.says(window), window.recipients.choice.get_visible()), (said, False))
        # The button is for one, and as it is pressed for another.
        window.plan = {**window.plan, 'workers': [worker(1, 'working', True)]}
        window._draw_sending()
        with patch.object(window.comments, 'send') as sent:
            window.recipients.presses.begins(None)
            window.plan = {**window.plan, 'workers': [worker(2, 'working', True)]}
            window._draw_sending()
            window.listed.send.emit('clicked')
            sent.assert_not_called()
            window.listed.send.emit('clicked')
            self.assertEqual(sent.call_args.args[0]['taskId'], 'r2')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class StartTests(CommentCase):
    """Start an Agent With These (WP-472)."""

    def started(self, window):
        """The tab that two presses of the button open, with nothing sent."""
        agents = self.main.sections['agents']
        before = len(agents.tabs())
        self.offers(window, *STARTS)
        self.assertEqual(window.listed.send_words.get_text(), _('Start an Agent With These'))
        for _press in range(2):
            window.recipients.presses.begins(None)
            window.listed.send.emit('clicked')
        self.assertEqual(len(agents.tabs()), before + 1)
        tab = self.taken(self.main, 'agent')
        tab.switches.files_switch.set_active(False)
        tab.agent_switches.switch.set_active(False)
        self.assertEqual((tab.draft.plan['planId'], tab.draft.plan['planWork'], tab.project.project_id, tab.sending), (window.plan_id, {'for': 'plan'}, self.project, None))
        return tab

    def runs_it(self, tab):
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        self.click(tab.run_button)
        pump_until(lambda: tab.strategy.chat_id is not None and self.engine.idle and tab.sending is None and self.context.services.idle, timeout=WAIT)

    def test_they_stay_with_the_plan_until_that_agent_s_run_is_made_and_one_changed_since_stays(self):
        plan = self.plan('<b>One</b>')
        window = self.open(plan, 1)
        for text in ('Shorter <b>&', 'Why?', 'And when?'):
            self.comments(window, text)
        these = self.reads(plan)['comments']
        tab = self.started(window)
        text = tab.chat_input.entry.read_draft()
        self.assertEqual(text, plan_comments.project_message(these, 1, window.drawn[1] if isinstance(window.drawn[1], str) else window._drawn_text, 1, '<b>One</b>'))
        self.assertEqual(self.stored(plan), ['Shorter <b>&', 'Why?', 'And when?'])
        # Over a restart: the draft keeps which they are.
        tab.draft.flush()
        pump_until(lambda: self.engine.get_draft({'id': tab.draft.id}) is not None, timeout=WAIT)
        draft_id, section = tab.draft.id, self.main.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab not in self.main.tabs() and draft_id in self.main.sections['agents'].history.draft_rows, timeout=WAIT)
        self.assertEqual(self.stored(plan), ['Shorter <b>&', 'Why?', 'And when?'])
        # One is written otherwise meanwhile, and one is taken out of the message.
        self.elsewhere(plan, change=[{**{name: these[1][name] for name in ('id', 'version', 'quote', 'heading', 'diagram', 'named')}, 'text': 'Why not?'}])
        self.main.open_draft(draft_id)
        again = self.taken(self.main, 'agent')
        again.chat_input.entry.restore_draft(text.replace('And when?', ''))
        self.assertEqual(again.draft.carries, sorted(each['id'] for each in these))
        self.runs_it(again)
        self.assertEqual(again.error, '')
        self.has(window, lambda: self.listed(window) == ['Why not?', 'And when?'])
        self.assertEqual(self.stored(plan), ['Why not?', 'And when?'])
        self.assertIn('Shorter <b>&', self.chat.call_args.kwargs['messages'][-1]['content'] if self.chat.call_args.kwargs['messages'][-1]['role'] == 'user' else str(self.chat.call_args.kwargs['messages']))

    def test_a_tab_that_is_discarded_loses_none_and_one_stopped_in_the_queue_neither(self):
        plan = self.plan()
        window = self.open(plan, 1)
        self.comments(window, 'One')
        tab = self.started(window)
        # Changed and changed back it is another, and the tab that has the same message carries that.
        was, = self.reads(plan)['comments']
        again = {name: was[name] for name in ('id', 'version', 'quote', 'heading', 'diagram', 'named')}
        self.elsewhere(plan, change=[{**again, 'text': 'Two'}])
        self.elsewhere(plan, change=[{**again, 'id': self.reads(plan)['comments'][0]['id'], 'text': 'One'}])
        now, = self.reads(plan)['comments']
        self.has(window, lambda: [each['id'] for each in window.comments.unsent()] == [now['id']])
        window.listed.send.emit('clicked')
        self.assertEqual((tab.draft.carries, now['id'] != was['id'], tab in self.main.tabs()), ([now['id']], True, True))
        tab.discard_draft()
        pump_until(lambda: self.context.services.idle and tab.draft.idle, timeout=WAIT)
        self.assertEqual(self.stored(plan), ['One'])
        tab = self.started(window)
        # Its run is stopped while it waits in the queue.
        another = self.plan('Another')
        others = [self.works(another, f'At work {number}') for number in range(MAX_RUNNING)]
        self.click(tab.run_button)
        pump_until(lambda: tab.strategy.chat_id is not None and tab.sending is None, timeout=WAIT)
        title = tab.title
        words = _('On its way to “{session}”, which reads it with its next request.').format(session=title)
        self.has(window, lambda: [row.going.get_text() for row in window.listed.rows] == [words])
        # No agent read them: they are there as before they were sent, though the session has the message too.
        self.click(tab.stop_button)
        self.has(window, lambda: [row.going.get_text() for row in window.listed.rows] == [''])
        self.assertEqual((self.stored(plan), window.comments.unread(), self.reads(plan)['comments']), (['One'], '', [now]))
        self.offers(window, *STARTS)
        session = tab.strategy.chat_id
        with self.storage.db._get_conn() as conn:
            (said,), = conn.execute("SELECT m.content FROM messages m JOIN runs r ON r.id=m.run_id WHERE r.session_id=? AND m.role='user'", (session,)).fetchall()
        self.assertIn('One', said)
        for other in others:
            self.ends(other)

    def test_where_the_first_run_was_refused_they_go_with_the_one_that_is_made_also_after_the_tab_was_closed(self):
        allowed = self.storage.db.settings.allowed_models('agent')
        self.storage.db.settings.remove_allowed_model('agent')  # no model is allowed the window's agents
        plan = self.plan()
        window = self.open(plan, 1)
        for text in ('One', 'Two'):
            self.comments(window, text)
        tab = self.started(window)
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        self.click(tab.run_button)
        pump_until(lambda: tab.strategy.chat_id is not None and tab.sending is None and tab.error and tab.draft.idle and self.context.services.idle, timeout=WAIT)
        session, text = tab.strategy.chat_id, tab.chat_input.entry.read_draft()
        self.assertIn('One', text)
        self.assertEqual((self.stored(plan), self.going(window)), (['One', 'Two'], ['', '']))
        section = self.main.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab not in self.main.tabs(), timeout=WAIT)
        for model in allowed:
            self.storage.db.settings.add_allowed_model('agent', model['host_id'], model['model'])
        self.main.open_session(session)
        again = self.taken(self.main, 'agent')
        pump_until(lambda: again.chat_input.entry.read_draft() == text and len(again.draft.carries) == 2, timeout=WAIT)
        self.runs_it(again)
        self.has(window, lambda: not window.listed.rows)
        self.assertEqual((again.error, self.stored(plan), again.draft.carries), ('', [], []))
        # The next message of the session has none.
        self.comments(window, 'Three')
        again.fold(False)
        again.chat_input.entry.restore_draft(text)
        self.runs_it(again)
        self.assertEqual(self.stored(plan), ['Three'])

    def test_not_in_a_finished_plan_and_the_focus_is_not_left_on_the_button_as_it_becomes_another(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        self.comments(window, 'One')
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        self.assertEqual(window.listed.send_words.get_text(), _('Send Comments'))
        self.assertTrue(window.listed.send.grab_focus())
        self.ends(agent)
        self.offers(window, *STARTS)
        self.assertFalse(holds_focus(window.listed.send))
        self.engine.put_project_plan({'id': plan, 'finished': True})
        self.offers(window, False, False, _('No agent is at work on this plan. They are kept with it.'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlacesTests(CommentCase):
    def test_none_is_offered_in_a_plan_with_no_document_or_while_the_editor_is_open_and_the_list_stays(self):
        plan = self.plan(text=None)
        window = self.open(plan)
        self.assertFalse(window.comment.get_visible() or window.listed.get_visible())
        self.writes(plan, '# Plan\n\n## Store\n\nTables of the store.\n')
        self.shows(plan, 1)
        self.comments(window, 'Which?', 'Tables of')
        agent = self.works(plan)
        editor = self.edits(window)
        offered = (window.comment, window.listed.whole)
        self.has(window, lambda: self.listed(window) == ['Which?'] and window.listed.rows[0].get_mapped() and not any(each.get_visible() for each in offered))
        self.assertFalse(window.can_comment.get_enabled() and window.comment.get_visible())
        self.types(editor, '# Plan\n\nBefore it.\n\n## Store\n\nTables of the store, and more.\n')
        window._go_to_comment(window.listed.rows[0].comment)
        self.assertEqual(editor.place(), editor.text().index('Tables of'))
        for shown, against in ((UNSAVED, None), (UNSAVED, 1), (1, UNSAVED), (1, None)):  # its preview, its comparing, and a version beside it
            window._previewing = shown == UNSAVED and against is None
            window.shown, window.against = shown, against
            window._chosen()
            self.shows(plan, shown, against)
            self.assertFalse(any(each.get_visible() for each in offered), (shown, against))
            self.assertEqual(self.listed(window), ['Which?'])
            self.assertFalse(window.listed.rows[0].gone.get_visible())
        # Sent from beside it, they are on the version that was drawn; and that they were read is said there, with no comment left.
        window.listed.send.grab_focus()
        self.click(window.listed.send)
        self.goes(window)
        self.assertIs(window.get_focus(), window.rest())
        window.listed.rows[0].grab_focus()
        self.ends(agent)
        self.were_read(window)
        self.assertIs(window.get_focus(), window.rest())
        self.assertTrue(window.recipients.sent.get_mapped())
        self.assertIn('1. On "Tables of" (under "Store"):', agent.asked[-1][-1])
        self.assertTrue(agent.asked[-1][-1].startswith('Comments on version 1 '))
        # Escape in the form gives up the comment, and not the text.
        self.comments_again(window, plan)

    def comments_again(self, window, plan):
        self.elsewhere(plan, 'Another')
        window.edit()
        self.has(window, lambda: self.listed(window) == ['Another'] and window.editor.view.get_mapped())
        self.click(window.listed.rows[0].edit)
        self.has(window, lambda: holds_focus(window.form))
        window._escape()
        self.assertFalse(window.form.get_visible() or window.question is not None)
        self.assertTrue(holds_focus(window.editor.view))
        window.leave()
        # The last one removed there, with nothing said of any: the list goes with it.
        window = self.open(plan, 1)
        window.edit()
        self.has(window, lambda: self.listed(window) == ['Another'] and window.editor is not None and window.editor.view.get_mapped() and window.still())
        window.listed.rows[0].remove.grab_focus()
        self.click(window.listed.rows[0].remove)
        self.has(window, lambda: not window.listed.rows and window.still())
        self.assertEqual((window.listed.get_visible(), holds_focus(window.editor.view)), (False, True))
        window._keep_for_later()
        self.has(window, lambda: window.editor is None and window.comment.get_visible() and window.listed.whole.get_visible() and window.still())

    def test_a_deletion_says_how_many_go_with_it_and_a_finished_plan_keeps_them_and_sends_them(self):
        plan = self.plan()
        agent = self.works(plan)
        window = self.open(plan, 1)
        self.sends(window, 'One')
        self.comments(window, 'Two')
        self.act(window, 'delete')
        question = self.asked(window)
        self.assertEqual(question.get_body().split('\n\n')[-1], ngettext('{n} comment that no agent has read is deleted too.', '{n} comments that no agent has read are deleted too.', 2).format(n=2))
        self.answers(question, 'cancel')
        self.engine.put_project_plan({'id': plan, 'finished': True})
        self.has(window, lambda: window.finished.get_visible() and window.still())
        self.offers(window, True, True, _('To “{session}”: {work}').format(session='Pages', work=_('works on the plan')))
        self.click(window.listed.send)
        self.goes(window)
        self.ends(agent)
        self.were_read(window)
        self.assertEqual([[each for each in ('One', 'Two') if f'1. On the whole plan:\n{each}\n' in said] for said in agent.asked[-1] if said.startswith('Comments on')], [['One'], ['Two']])

    def test_narrow_and_right_to_left_nothing_of_the_comments_is_wider_than_the_column(self):
        long = 'of_many_words' * 20
        plan = self.plan(text=f'# Plan\n\n{long}\n')
        for title in (f'<b>A & B</b> {long}'[:200], 'Two'):
            self.works(plan, title)
        self.elsewhere(plan, add=[{'version': 1, 'quote': long, 'heading': 'Plan', 'text': long, 'diagram': False, 'named': False}])
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            with self.subTest(direction=direction):
                window = self.open(plan, 1)
                self.has(window, lambda window=window: window.recipients.choice.get_mapped())
                self.chooses(window, next(iter(self.at_work.values())))
                self.offers(window, True, True, _('To “{session}”: {work}').format(session=f'<b>A & B</b> {long}'[:200], work=_('works on the plan')))
                window.recipients.trouble.set_text(long)
                window.recipients.trouble.set_visible(True)
                column = window.split.get_sidebar()
                self.assertLessEqual(column.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, window.split.get_max_sidebar_width())
                window.close()


if __name__ == '__main__':
    unittest.main()
