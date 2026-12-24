"""The one test of a character that cannot be seen, and a text with each shown by its code point (step 13, WP-304,
`hidden_text`)."""
import unittest

from src import hidden_text, notifications
from src.cli import output


class HiddenTextTests(unittest.TestCase):
    def test_every_invisible_character_is_hidden_and_what_is_seen_is_not(self):
        for character in ('\x00', '\n', '\t', '\x7f', '\x9b', '\u00ad', '\u034f', '\u061c', '\u115f', '\u17b4', '\u180e',
                          '\u200b', '\u200c', '\u200d', '\u200e', '\u2028', '\u202e', '\u2060', '\u2066', '\u2800',
                          '\u3164', '\ufe0f', '\ufeff', '\U000e0041', '\U000e0101'):
            with self.subTest(character=f'U+{ord(character):04X}'):
                self.assertTrue(hidden_text.hidden_character(character))
        for character in 'a é-_./漢ع\u0301🙂':
            with self.subTest(character=character):
                self.assertFalse(hidden_text.hidden_character(character))

    def test_a_text_shows_each_in_its_place_and_keeps_its_lines_and_tabs(self):
        self.assertEqual(hidden_text.visible('a\u200bb\r\n\tc\ufeff\U000e0041\r'),
                         'a⟨U+200B⟩b\n\tc⟨U+FEFF⟩⟨U+E0041⟩⟨U+000D⟩')
        self.assertEqual(hidden_text.visible_line('a\r\n\tb\u2060'), 'a⟨U+000D⟩⟨U+000A⟩⟨U+0009⟩b⟨U+2060⟩')
        self.assertEqual((hidden_text.visible(None), hidden_text.visible_line(None), hidden_text.visible('')), ('', '', ''))

    def test_it_shows_all_that_a_card_and_a_command_s_output_show_and_as_they_do(self):
        for code in {*notifications.UNSAFE_CODES, *output._SHOWN}:
            self.assertEqual(hidden_text.visible(chr(code)), output.visible(chr(code)))


if __name__ == '__main__':
    unittest.main()
