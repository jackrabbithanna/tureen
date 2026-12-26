"""What the window shows of an agent that keeps something in the library (WP-370): the card of the question, as the policy
asks it, and a saved document's page, which says where it came from and opens the session, or says that the session is
gone. The tools themselves are `test_collection_tools`'s. Needs a display."""
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gio, Gtk

from src.engine import events as ev
from src.knowledge import make_document
from src.tools import policy
from src.tools.types import ADD_TO_COLLECTION, SENT, WRITE, Keeps, Risk
from src.widgets.approval_card import ApprovalCard
from src.widgets.knowledge_view import KnowledgeView
from test_approval_card import approval
from test_chat_view import WAIT, ViewCase, texts
from test_server_resources_window import descendants
from test_timeline import shown
from test_tool_policy import call as policy_call
from test_ui import pump_until
from tool_kit import KitTool

ADDS = {'collection': 'Notes', 'title': 'Herons <b>', 'model': 'embed:latest', 'host': 'Cloud', 'bytes': 2048, 'pages': 2,
        'origin': {'kind': 'agent', 'agent': None, 'server': None, 'address': None, 'path': '/work/a\u202eb.pdf'}}

SENT_WORDS = 'The text is sent to Cloud to be prepared for searching.'


class Adder(KitTool):
    name = ADD_TO_COLLECTION
    title = 'Add to Collection'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CardTests(unittest.TestCase):
    def test_the_card_names_what_is_kept_and_offers_no_always(self):
        answers: list = []
        card = ApprovalCard(answers.append, lambda: None)
        shown(self, card, width=700, height=700)
        for every, names in ((False, ['Allow Once', 'Allow for This Run', "Don't Allow"]), (True, ['Allow Once', "Don't Allow"])):
            with self.subTest(every=every):
                verdict = policy.check(policy_call(Risk(WRITE, keeps=Keeps('c', 'Notes'), always_ask=every), tool=Adder(), kind='agent'))
                options = [ev.permission_option(option, name, kind) for option, name, kind in (
                    ('allow_once', 'Allow Once', ev.ALLOW_ONCE), ('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
                    ('reject_once', "Don't Allow", ev.REJECT_ONCE)) if option in verdict.options]
                self.assertEqual(len(options), len(verdict.options))
                facts = {'asker': 'executor', 'tool': ADD_TO_COLLECTION, 'alwaysAsk': every, 'site': None, 'hostId': None,
                         'model': None, 'adds': ADDS,
                         'notes': [{'kind': SENT, 'text': SENT_WORDS}]}
                card.draw(approval(message='Allow the agent to add “Herons <b>” to the collection “Notes” in your library? '
                                           + SENT_WORDS,
                                   risk=WRITE, options=options, metadata=facts), {'name': ADD_TO_COLLECTION, 'arguments': '{}'},
                          {'title': 'Add to Collection', 'ready': True})
                pump_until(lambda: [button.get_label() for button in card.buttons] == [*names, 'Stop Run'], timeout=WAIT)
                lines = card.facts.get_text().split('\n')
                for line in ('Collection: Notes', 'Title: Herons <b>', 'Size: 2.0 KiB, 2 pages', 'Source: /work/a⟨U+202E⟩b.pdf',
                             'Embedding model: embed:latest on Cloud'):
                    self.assertIn(line, lines)
                self.assertIn(SENT_WORDS, texts(card))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DocumentTests(ViewCase):
    def test_a_document_an_agent_saved_opens_its_session_or_says_it_is_gone(self):
        window, _tab = self.window()
        with self.storage.db._get_conn() as conn:
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES ('s1','agent','T',1,1)")
            conn.commit()
        made = make_document('Herons', 'Grey words.')
        knowledge = self.storage.db.knowledge
        knowledge.add_knowledge_document(made)
        with self.storage.db._get_conn() as conn:
            knowledge._keep_origin(conn, made['id'], {'kind': 'agent', 'session_id': 's1', 'run_id': 'r1', 'agent': 'Reviewer',
                                                      'address': 'https://example.org/a'})
            conn.commit()
        line = 'Saved by the agent Reviewer: https://example.org/a'

        def page():
            """The document's page, read again; its Open Session button."""
            view = KnowledgeView(window.context)
            self.addCleanup(view._destroyed)
            view.open_document(made['id'])
            pump_until(lambda: line in texts(view.detail), timeout=WAIT)
            button, = [each for each in descendants(view.detail) if isinstance(each, Gtk.Button)
                       and each.get_label() == 'Open Session']
            return view, button
        view, button = page()
        self.assertTrue(button.get_sensitive())
        self.assertNotIn('The session was deleted.', texts(view.detail))
        with patch.object(Gio.Application, 'get_default') as app:
            button.emit('clicked')
        (name, target), = [each.args for each in app.return_value.activate_action.call_args_list]
        self.assertEqual((name, target.get_string()), ('open-session', 's1'))
        self.context.engine.delete_session({'contextId': 's1'})
        view, button = page()
        self.assertFalse(button.get_sensitive())
        self.assertIn('The session was deleted.', texts(view.detail))


if __name__ == '__main__':
    unittest.main()
