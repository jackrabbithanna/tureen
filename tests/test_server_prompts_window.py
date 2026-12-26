"""A server's prompts where a message is written (step 17, WP-368), in the window: the list at `/` of a chat and of an
agent's tab (`widgets.skill_completion`), the form for a prompt's arguments (`widgets.prompt_dialog`), and what is put into
the message, attached and left out (`widgets.server_prompts`). A real window over a real engine, the scripted server and a
scripted host. The calls are `test_server_prompts`'. Needs a display."""
import json
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from skill_kit import built_in
from src import attached_text
from src.mcp import client
from src.widgets import feedback
from test_chat_view import WAIT, ViewCase, answer, script
from test_mcp_client_prompts import prompt, said
from test_server_prompts import FILE, PAGE, PICTURE, SOUND, content
from test_server_resources import blob
from test_server_resources_window import Offering, png
from test_skills_page import NONE, SkillsCase
from test_ui import pump_until

REVIEW = prompt('zq-review', {'name': 'what', 'description': 'Of <b>what</b>', 'required': True}, {'name': 'tone'},
                description='Look over <b>a thing</b>.')
PROMPTS = [REVIEW, prompt('zq-plain', title='Plain'), prompt('zq-parts'), prompt('zq-slow'), prompt('zq-refused')]
PARTS = [said('Look at these.'), dict(PICTURE, content=dict(PICTURE['content'], data=blob('', png(), '')['blob'])), PAGE, FILE,
         SOUND, said('A look.', 'assistant'), content(type='resource_link', uri='doc://more', name='More')]
TEXT = 'Look at these.\n\nAssistant:\nA look.\n\nResource "More" of the server birds: doc://more'
LABELS = [f'birds:{each["name"]}' for each in PROMPTS]


class Typing(Offering):
    """The scripted server's prompts, and typing in a tab's message field."""

    def prompts(self, name='birds', **script) -> str:
        return self.offer(name, **dict({
            'resources': [], 'templates': [], 'prompts': PROMPTS, 'suggests': {'what': ['the code', 'the clouds', 'a text']},
            'gets': {'zq-review': [said('Review {what} with care.')], 'zq-plain': [said('Say hello.')], 'zq-parts': PARTS,
                     'zq-slow': {'hang': True}, 'zq-refused': {'error': {'code': -32602, 'message': 'Not <now>.'}}}}, **script))

    def seen(self, tab):
        """Once the tab knows there is a server to ask."""
        pump_until(lambda: tab.from_server.servers, timeout=WAIT)
        return tab.completion

    def typing(self, tab, text, at=None):
        entry = tab.chat_input.entry
        pump_until(lambda: entry.view.get_mapped(), timeout=WAIT)
        entry.grab_focus()
        pump_until(lambda: entry.view.is_focus(), timeout=WAIT)
        entry.restore_draft(text)
        buffer = entry.view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter() if at is None else buffer.get_iter_at_offset(at))

    def offered(self, tab, text, labels, at=None):
        self.typing(tab, text, at)
        pump_until(lambda: tab.completion.offers == labels and tab.completion.open == bool(labels), timeout=WAIT)

    def press(self, tab, key, state=NONE):
        return tab.chat_input.entry.keys.emit('key-pressed', key, 0, state)

    def text(self, tab) -> str:
        return tab.chat_input.entry.read_draft()

    def got(self) -> int:
        return sum(line.get('method') == 'prompts/get' for line in self.lines())

    def review(self, tab):
        """The form of `zq-review`, chosen from the list with Enter, `/zq-rev` typed before other words."""
        self.offered(tab, '/zq-rev and be brief', ['birds:zq-review'], at=7)
        self.assertTrue(self.press(tab, Gdk.KEY_Return))
        dialog = tab.completion.dialog
        pump_until(lambda: dialog.get_mapped() and dialog.fields[0].entry.get_focus_child() is not None, timeout=WAIT)
        return dialog

    def fill(self, tab):
        """A prompt with two arguments, one required, from the list to the message, a suggestion taken on the way."""
        dialog = self.review(tab)
        self.assertEqual([(field.name, field.required) for field in dialog.fields], [('what', True), ('tone', False)])
        self.assertEqual((dialog.get_title(), dialog.insert.get_label()), ('birds:zq-review', 'Insert'))
        self.assertFalse(dialog.insert.get_sensitive())
        what, tone = dialog.fields
        tone.entry.set_text('kindly')
        self.assertFalse(dialog.insert.get_sensitive())
        what.entry.set_text('the c')
        self.assertTrue(dialog.insert.get_sensitive())
        pump_until(lambda: what.list.get_mapped(), timeout=WAIT)
        self.assertEqual(what.values, ['the code', 'the clouds'])
        what.list.get_row_at_index(0).emit('activate')
        self.assertEqual((what.entry.get_text(), what.list.get_visible()), ('the code', False))
        what.entry.get_delegate().emit('activate')  # Enter in a field presses Insert
        pump_until(lambda: tab.completion.dialog is None and self.text(tab) != '/zq-rev and be brief', timeout=WAIT)
        self.assertEqual(self.text(tab), 'Review the code with care. and be brief')
        self.assertFalse(tab.completion.open)
        get = next(line['params'] for line in self.lines() if line.get('method') == 'prompts/get')
        self.assertEqual(get['arguments'], {'what': 'the code', 'tone': 'kindly'})


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatTests(Typing, ViewCase):
    def setUp(self):
        super().setUp()
        self.hold()

    def test_one_with_arguments_is_filled_changed_and_sent_as_changed(self):
        self.prompts()
        _window, tab = self.window()
        self.seen(tab)
        self.fill(tab)
        self.assertEqual((self.chat.call_count, tab.task_id), (0, None))
        tab.chat_input.entry.insert_text(' Please.')
        sent = self.text(tab)
        self.assertIn(' Please.', sent)
        self.click(tab.chat_input.send_button)
        self.settled(tab)
        self.assertEqual(self.chat.call_args.kwargs['messages'][-1]['content'], sent)
        self.assertNotIn('zq-review', json.dumps([self.storage.db.runs.get_run(tab.task_id), self.task(tab)], default=str))

    def test_the_list_holds_prompts_alone_in_plain_text(self):
        self.prompts()
        _window, tab = self.window()
        completion = self.seen(tab)
        self.offered(tab, '/', LABELS)
        row = completion.list.get_row_at_index(0).get_child()
        name, words = row.get_first_child(), row.get_last_child()
        self.assertEqual((name.get_text(), words.get_text(), words.get_use_markup()),
                         ('birds:zq-review', 'Look over <b>a thing</b>.', False))
        for _press in LABELS:
            self.assertTrue(self.press(tab, Gdk.KEY_Down))
        self.assertEqual(completion.list.get_selected_row().get_index(), len(LABELS) - 1)
        self.offered(tab, '/BIRDS:zq-p', ['birds:zq-plain', 'birds:zq-parts'])
        self.offered(tab, '/efu', ['birds:zq-refused'])
        for text, at in (('zq', None), (' /zq', None), ('/zq-plain it', None), ('/nothing', None)):
            self.offered(tab, text, [], at)
        self.assertEqual(self.got(), 0)

    def test_the_prompts_of_a_server_leave_with_its_switch(self):
        server_id = self.prompts()
        _window, tab = self.window()
        self.seen(tab)
        self.offered(tab, '/zq-r', ['birds:zq-review', 'birds:zq-refused'])
        self.engine.update_server({'id': server_id, 'resources': False})
        pump_until(lambda: not tab.completion.open and tab.completion.offers == [], timeout=WAIT)
        self.offered(tab, '/zq', [])
        self.assertFalse(tab.completion.prompts.here)

    def test_one_with_none_is_taken_at_once_and_its_parts_are_attached(self):
        self.prompts()
        _window, tab = self.window()
        self.seen(tab)
        self.offered(tab, '/zq-pa', ['birds:zq-parts'])
        with patch.object(feedback, 'toast') as toast:
            self.assertTrue(self.press(tab, Gdk.KEY_Tab))
            pump_until(lambda: self.text(tab) == TEXT, timeout=WAIT)
            pump_until(lambda: toast.called, timeout=WAIT)
        self.assertEqual(toast.call_args.args[1], 'Left out of the prompt: audio.')
        held = tab.chat_input.restored_images
        self.assertEqual(len(held), 3)
        self.assertEqual(attached_text.origin(next(each for each in held if attached_text.is_text(each))).server, 'birds')
        self.assertEqual(self.chat.call_count, 0)

    def test_an_image_is_left_out_for_a_model_that_sees_none(self):
        self.prompts()
        _window, tab = self.window()
        self.seen(tab)
        tab.chat_input.image_support = False
        self.offered(tab, '/zq-pa', ['birds:zq-parts'])
        with patch.object(feedback, 'toast') as toast:
            tab.completion.list.get_row_at_index(0).emit('activate')
            pump_until(lambda: toast.called, timeout=WAIT)
        self.assertEqual(toast.call_args.args[1],
                         'Left out of the prompt: audio, an image. This model does not support images.')
        self.assertEqual(len(tab.chat_input.restored_images), 2)

    def test_a_slow_one_is_given_up_with_the_message_as_it_was(self):
        self.prompts()
        _window, tab = self.window()
        completion = self.seen(tab)

        def cancelled() -> int:
            return sum(line.get('method') == 'notifications/cancelled' for line in self.lines())
        ways = (lambda: self.assertTrue(self.press(tab, Gdk.KEY_Escape)), lambda: self.click(completion.give_up_button))
        for number, give_up in enumerate(ways, 1):
            self.offered(tab, '/zq-s it', ['birds:zq-slow'], at=5)
            self.press(tab, Gdk.KEY_Return)
            pump_until(lambda: self.got() == number and completion.spinner.get_mapped(), timeout=WAIT)
            self.assertEqual((completion.words.get_text(), completion.give_up_button.get_label()),
                             ('Waiting for the server', 'Cancel'))
            self.assertTrue(self.press(tab, Gdk.KEY_Return))  # sends nothing meanwhile
            give_up()
            pump_until(lambda: not completion.open and cancelled() == number, timeout=WAIT)
            self.assertEqual((self.text(tab), self.chat.call_count), ('/zq-s it', 0))

    def test_a_form_that_waits_is_given_up_too(self):
        self.prompts(prompts=[dict(REVIEW, name='zq-slow')])
        _window, tab = self.window()
        self.seen(tab)
        self.offered(tab, '/zq-s', ['birds:zq-slow'])
        self.press(tab, Gdk.KEY_Return)
        dialog = tab.completion.dialog
        dialog.fields[0].entry.set_text('it')
        self.click(dialog.insert)
        pump_until(lambda: self.got() == 1 and dialog.spinner.get_mapped(), timeout=WAIT)
        self.assertFalse(dialog.insert.get_sensitive())
        self.click(dialog.cancel)
        pump_until(lambda: tab.completion.dialog is None
                   and any(line.get('method') == 'notifications/cancelled' for line in self.lines()), timeout=WAIT)
        self.assertEqual(self.text(tab), '/zq-s')

    def test_why_one_could_not_be_taken_is_said_there(self):
        self.prompts()
        _window, tab = self.window()
        completion = self.seen(tab)
        self.offered(tab, '/zq-ref', ['birds:zq-refused'])
        self.press(tab, Gdk.KEY_Return)
        pump_until(lambda: completion.words.get_text() == 'The server birds said: Not <now>.', timeout=WAIT)
        self.assertEqual((completion.open, completion.spinner.get_visible(), completion.give_up_button.get_label()),
                         (True, False, 'Close'))
        self.assertTrue(self.press(tab, Gdk.KEY_Return))
        pump_until(lambda: not completion.open, timeout=WAIT)
        self.assertEqual((self.text(tab), self.chat.call_count), ('/zq-ref', 0))
        tab.chat_input.entry.insert_text('u')
        pump_until(lambda: completion.open and completion.offers == ['birds:zq-refused'], timeout=WAIT)

    def test_a_server_signed_out_is_said_where_its_prompt_is_taken(self):
        self.prompts()
        _window, tab = self.window()
        completion = self.seen(tab)
        self.offered(tab, '/zq-pl', ['birds:zq-plain'])
        words = 'The server birds asks you to sign in.'
        with patch.object(self.runtime.context.outside_tools, 'prompts',
                          side_effect=client.SignInNeeded(words)):
            self.press(tab, Gdk.KEY_Return)
            pump_until(lambda: completion.words.get_text() == words, timeout=WAIT)
        self.assertEqual(self.text(tab), '/zq-pl')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentTests(Typing, SkillsCase):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(built_in())
        self.hold()

    def asked_for(self, tab) -> dict:
        """The request of the tab's newest run, as its record keeps it."""
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def test_one_with_arguments_is_filled_changed_and_sent_as_changed(self):
        self.prompts()
        tab = self.tab()
        self.no_files(tab)
        self.seen(tab)
        self.fill(tab)
        self.assertEqual((self.chat.call_count, tab._newest()), (0, None))
        tab.chat_input.entry.insert_text(' Please.')
        sent = self.text(tab)
        self.chat.side_effect = script(answer('Done.'))
        self.click(tab.run_button)
        self.settled(tab)
        self.assertIn(sent, [message['content'].split('\n')[0] for message in self.chat.call_args_list[0].kwargs['messages']])
        self.assertNotIn('zq-review', json.dumps(self.storage.db.runs.get_run(self.newest(tab)), default=str))

    def test_skills_come_first_and_nothing_is_attached(self):
        self.prompts(prompts=[*PROMPTS, prompt('tureen-tools')])
        tab = self.tab()
        completion = self.seen(tab)
        self.offered(tab, '/tureen-t', ['tureen-tools', 'birds:tureen-tools'])
        self.assertTrue(self.press(tab, Gdk.KEY_Tab))
        self.assertEqual(self.text(tab), '/tureen-tools ')
        self.offered(tab, '/zq-pa', ['birds:zq-parts'])
        with patch.object(feedback, 'toast') as toast:
            self.press(tab, Gdk.KEY_Tab)
            pump_until(lambda: toast.called, timeout=WAIT)
        self.assertFalse(completion.open)
        self.assertEqual(self.text(tab), TEXT)
        self.assertRegex(toast.call_args.args[1], r'^Left out of the prompt: audio, an image, .*, doc://file\.$')

    def test_a_name_typed_and_sent_is_a_skill_s_or_text_and_never_a_prompt_s(self):
        self.prompts(prompts=[*PROMPTS, prompt('tureen-tools')])
        tab = self.tab()
        self.no_files(tab)
        self.seen(tab)
        self.offered(tab, '/zq-plain', ['birds:zq-plain'])
        self.assertIn('/zq-plain', self.ran(tab, '/zq-plain'))
        self.assertFalse(self.asked_for(tab).get('loadSkills'))
        self.ran(tab, '/tureen-tools Say hello.')
        self.assertEqual(self.asked_for(tab)['loadSkills'], ['tureen-tools'])
        self.assertEqual(self.got(), 0)


if __name__ == '__main__':
    unittest.main()
