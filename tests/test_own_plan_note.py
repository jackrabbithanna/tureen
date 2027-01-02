"""What a note has of an agent's own plan (step 25, WP-477, `agent.own_note`), without a store and an engine: the document whole, its beginning and the list of its sections, or one sentence, by
the room there is; the line that it stands above, by what a request gave; when such a line holds no more; and one section, for a sub-agent."""
import unittest

from src.agent import own_note, own_plan
from src.agent import plan_document as documents
from src.chat_run import GIVEN
from src.context import estimate_tokens
from src.engine import events as ev
from src.tools.plan_looks import ALL, SESSION, PlanLooks
from src.tools.types import ToolError

TITLE = '# Move the store\n\nGoal: one store for both.\n\n'
CALL = 'read_result {"result": {"ref": "text#4"}'


def plan(size, heading='## Part {0}\n\n'):
    """A plan of about `size` bytes, in parts of about 800."""
    made, number = TITLE, 0
    while len(made) < size:
        number += 1
        made += heading.format(number) + f'What part {number} does, said in a line of its own.\n' * 16 + '\n'
    return made[:size]


def room(context, used=3000):
    """The room in a request of `used` tokens to a model of that context, its reply's 2,048 kept."""
    left = context - 2048 - used - 256
    return own_note.Room(min(context // 8, left) * 4, lambda text: estimate_tokens(text) <= left)


def document(text, version=3, approved='', reads=True):
    return own_note.Document(version, text, approved, documents.GIVEN.format(version, approved), documents.NAMED.format(version, approved),
                             lambda: {'handle': 'text#4'} if reads else None)


def wrote(version, text, source, before=None, was=''):
    """What a call of `write_plan` gave, the whole or a passage of `was`."""
    return own_plan.wrote(SESSION, version, text, before, was, before is None), source


class LengthTests(unittest.TestCase):
    def test_what_fits_one_result_is_given_whole_and_what_just_does_not_by_its_beginning_and_its_sections(self):
        for context in (32768, 131072):
            most = context // 8 * 4
            with self.subTest(context=context):
                text = plan(most)
                given = own_note.document(document(text), room(context))
                self.assertEqual((given.words, given.sent, given.held), (f'{documents.GIVEN.format(3, "")}\n{text}', None, None))
                self.assertEqual(given.facts, own_plan.whole(SESSION, 3, text))
                text = plan(most + 1)
                given = own_note.document(document(text, approved=documents.APPROVED), room(context))
                self.assertEqual(given.sent, own_note.PART)
                self.assertTrue(given.words.startswith(
                    f'The session\'s plan document, version 3, written in an earlier run, approved by the person, is ~{most // 4 + 1:,} tokens long, so you are given its beginning '
                    f'and the list of its sections:\n{TITLE.strip()}\n\nIts sections, each'))
                self.assertIn('\n  - "Part 1": ~', given.words)
                self.assertTrue(given.words.endswith(f'To read a section: {CALL}, "section": "…"}}. To read the whole, a page at a time: {CALL}}}.'))
                self.assertLess(len(given.words), most // 2 + 800)
                self.assertEqual(given.facts, {**own_note.facts_of(3, text, 0, len(TITLE.rstrip())), 'listed': True})
                self.assertNotEqual(PlanLooks([given.facts]).part(SESSION, 3, text, 0, len(text)), ALL)

    def test_a_quarter_of_a_mebibyte_is_given_by_its_beginning_and_no_more_than_one_result_holds(self):
        for context in (32768, 131072):
            for heading in ('## Part {0}\n\n', ''):
                with self.subTest(context=context, heading=heading):
                    text = plan(256 * 1024, heading)
                    given = own_note.document(document(text), room(context))
                    self.assertEqual(given.sent, own_note.PART)
                    self.assertLessEqual(len(given.words), context // 8 * 4)
                    self.assertTrue(room(context).holds(given.words))

    def test_one_with_no_heading_is_given_as_far_as_it_fits_with_the_call_that_goes_on(self):
        text = 'One line of a plan with no heading.\n' * 1000
        given = own_note.document(document(text), room(32768))
        to = given.facts['document']['to']
        self.assertEqual((given.sent, given.facts['listed']), (own_note.PART, False))
        self.assertGreater(to, 12000)
        self.assertEqual(given.words, f'{documents.NAMED.format(3, "")}, is ~9,000 tokens long, so you are given its beginning:\n{text[:to].rstrip()}\n\nTo read on: {CALL}, "offset": {to}}}.')

    def test_a_beginning_that_is_itself_too_long_goes_on_by_a_call_and_leaves_room_for_the_list(self):
        text = '# Plan\n\n' + 'The goal, at length.\n' * 2000 + '\n## One\n\nA.\n\n## Two\n\nB.\n'
        given = own_note.document(document(text), room(32768))
        to = given.facts['document']['to']
        self.assertIn(f'The goal, at length.\n[It goes on: {CALL}, "offset": {to}}}]\n\nIts sections', given.words)
        self.assertIn('\n  - "Two": ~', given.words)

    def test_one_that_begins_with_a_section_is_given_the_beginning_of_that(self):
        text = '# One\n\nFirst.\n\n# Two\n\n' + 'Second.\n' * 3000
        given = own_note.document(document(text), room(32768))
        self.assertIn('sections:\n# One\n\nFirst.\n\nIts sections', given.words)

    def test_what_has_no_room_is_one_sentence_that_says_how_it_is_read_or_that_it_cannot_be(self):
        text, none = plan(20000), own_note.Room(0, lambda _text: False)
        given = own_note.document(document(text), none)
        self.assertEqual(given[:4], (f'{documents.NAMED.format(3, "")}, is ~5,000 tokens long and does not fit this model\'s context: read what you need of it with {CALL}}}.',
                                     own_note.NONE, None, ()))
        given = own_note.document(document(text, reads=False), none)
        self.assertTrue(given.words.endswith('does not fit this model\'s context: this run cannot read it, so if you need it, say so to the user.'))
        self.assertIsNone(given.held)
        # And a beginning with nothing to read the rest with says so too.
        given = own_note.document(document(text, reads=False), room(32768))
        self.assertTrue(given.words.endswith(own_note.NOT_READ))
        self.assertNotIn('read_result', given.words)


class StandingTests(unittest.TestCase):
    TEXTS = {number: f'# Plan\n\nText {number}.\n' for number in range(1, own_note.PASSAGES + 2)}

    def line(self, gave, version, **more):
        return own_note.document(document(self.TEXTS[version], version, **more), room(32768), gave, self.TEXTS.get, ('reply',))

    def chain(self, to):
        """Version 1 written whole, and a passage changed in each later one up to `to`."""
        return [wrote(1, self.TEXTS[1], 'c1'), *(wrote(number, self.TEXTS[number], f'c{number}', number - 1, self.TEXTS[number - 1]) for number in range(2, to + 1))]

    def test_the_line_says_who_wrote_it_and_what_was_changed_since_and_after_so_many_passages_it_is_given_once_more(self):
        whole = own_plan.whole(SESSION, 1, self.TEXTS[1])
        for gave, version, words, rests in (
                (self.chain(1), 1, 'The plan document, version 1, stands above as you wrote it.', ('c1',)),
                (self.chain(2), 2, 'The plan document, version 2, stands above as you wrote it, with the passage you changed since.', ('c1', 'c2')),
                (self.chain(3), 3, 'The plan document, version 3, stands above as you wrote it, with the 2 passages you changed since.', ('c1', 'c2', 'c3')),
                ([(whole, 'reply')], 1, 'The plan document, version 1, stands above as you wrote it.', ('reply',)),
                ([(whole, f'{GIVEN}r1')], 1, 'The plan document, version 1, stands above.', (f'{GIVEN}r1',)),
                ([(whole, ev.SUMMARY), *self.chain(2)[1:]], 2, 'The plan document, version 2, stands above, with the passage you changed since.', (f'{ev.SUMMARY}:1', 'c2'))):
            with self.subTest(words=words):
                given = self.line(gave, version)
                self.assertEqual((given.words, given.sent, given.facts, given.rests), (words, own_note.LINE, None, rests))
        most = own_note.PASSAGES
        self.assertEqual(self.line(self.chain(most), most).words, f'The plan document, version {most}, stands above as you wrote it, with the {most - 1} passages you changed since.')
        given = self.line(self.chain(most + 1), most + 1)
        self.assertEqual((given.sent, given.words), (None, f'{documents.GIVEN.format(most + 1, "")}\n{self.TEXTS[most + 1]}'))
        self.assertEqual(self.line(self.chain(1), 1, approved=documents.APPROVED).words, 'The plan document, version 1, approved by the person, stands above as you wrote it.')

    def test_nothing_stands_of_another_version_of_a_part_or_of_a_passage_whose_text_before_is_gone(self):
        text = self.TEXTS[2]
        for gave in ((), self.chain(1), self.chain(2)[1:], [(own_note.facts_of(2, text, 0, 8), 'r1')], [(own_plan.whole('p1', 2, text), 'c1')]):
            self.assertIsNone(self.line(gave, 2).sent, gave)

    def test_pages_that_are_all_of_it_together_stand_as_the_whole(self):
        text = self.TEXTS[2]
        pages = [(own_note.facts_of(2, text, 0, 8), 'r1'), (own_note.facts_of(2, text, 8, len(text)), 'r2')]
        self.assertEqual(self.line(pages, 2)[:4], ('The plan document, version 2, stands above.', own_note.LINE, None, ('r1', 'r2')))

    def test_a_beginning_and_its_list_are_given_once_too(self):
        text = plan(40000)
        first = own_note.document(document(text), room(32768))
        gave = [(first.facts, f'{GIVEN}r2')]
        given = own_note.document(document(text), room(32768), gave, {3: text}.get)
        self.assertEqual(given.words, 'The plan document, version 3, is ~10,000 tokens long, and you were not given all of it: its beginning and the list of its sections stand above. '
                         f'To read a section: {CALL}, "section": "…"}}. To read the whole, a page at a time: {CALL}}}.')
        self.assertEqual((given.sent, given.facts, given.rests), (own_note.PART_LINE, None, (f'{GIVEN}r2',)))
        changed = text.replace('Goal: one', 'Goal: no')
        given = own_note.document(document(changed, 4), room(32768), [*gave, wrote(4, changed, 'c9', 3, text)], {3: text, 4: changed}.get)
        self.assertIn('stand above, with the passage you changed since. To read', given.words)
        # With a larger model it is given whole.
        self.assertIsNone(own_note.document(document(text), room(131072), gave, {3: text}.get).sent)

    def test_a_line_falls_with_what_it_rests_on_but_where_a_summary_has_the_same_version(self):
        def value(sent, rests, version=2):
            return {'content': 'STEPS\n\nLINE\n\nLATER\n\nDIAGRAMS', 'document': {'version': version, 'start': 7, 'end': 18, 'sent': sent, 'restsOn': rests}}
        chain, whole = self.chain(2), own_plan.whole(SESSION, 2, self.TEXTS[2])
        part = {**own_note.facts_of(2, self.TEXTS[2], 0, 8), 'listed': True}
        for sent, rests, gave, fell in (
                (own_note.LINE, ['c1', 'c2'], chain, False), (own_note.LINE, ['c1', 'c2'], chain[1:], True), (own_note.LINE, ['c1', 'c2'], [(whole, ev.SUMMARY)], False),
                (own_note.LINE, ['c1', 'c2'], [(part, ev.SUMMARY)], True), (own_note.PART_LINE, [f'{GIVEN}r1'], [(part, ev.SUMMARY)], False),
                # A later summary may have the other form of the same version.
                (own_note.LINE, [f'{ev.SUMMARY}:2'], [(part, ev.SUMMARY)], True), (own_note.PART_LINE, [f'{ev.SUMMARY}:2:part'], [(whole, ev.SUMMARY)], True),
                (own_note.PART_LINE, [f'{ev.SUMMARY}:2:part'], [(part, ev.SUMMARY)], False),
                (own_note.LINE, [f'{ev.SUMMARY}:1', 'c2'], [(own_plan.whole(SESSION, 1, self.TEXTS[1]), ev.SUMMARY), chain[1]], False),
                (own_note.LINE, [f'{ev.SUMMARY}:1', 'c2'], [(own_plan.whole(SESSION, 9, 'x'), ev.SUMMARY), chain[1]], True), (own_note.PART, [], [], False)):
            with self.subTest(sent=sent, rests=rests, gave=gave):
                self.assertEqual(own_note.fallen(value(sent, rests), gave), fell)
        self.assertEqual(own_note.without_document(value(own_note.LINE, [])), 'STEPS\n\nDIAGRAMS')
        self.assertEqual(own_note.without_document({'content': 'LINE', 'document': {'start': 0}}), '')


class SectionTests(unittest.TestCase):
    TEXT = TITLE + '## One\n\nFirst.\n\n### Tests\n\nT.\n\n## Two\n\n<b>Second</b> & more.\n\n### Tests\n\nU.\n'

    def given(self, heading, there=None):
        index, name, words = own_note.section_of(self.TEXT, heading)
        made = document(self.TEXT)._replace(head=documents.SECTION.format(3, words), name=documents.SECTION_NAMED.format(3, words))
        return own_note.section(made, index, name, there or room(32768))

    def test_one_section_whole_and_the_list_of_them_all(self):
        given = self.given('Two')
        self.assertTrue(given.words.startswith('The section "Two" of the session\'s plan document, version 3, follows. The document is the plan of the agent that started you: you cannot change it.\n'
                                               '## Two\n\n<b>Second</b> & more.\n\n### Tests\n\nU.\n\nIts sections, each'))
        self.assertIn('\n  - "One": ~', given.words)
        self.assertNotIn('First.', given.words)
        start = self.TEXT.index('## Two')
        self.assertEqual((given.sent, given.facts), (own_note.SECTION, own_note.facts_of(3, self.TEXT, start, len(self.TEXT) - 1)))
        self.assertIn('Goal: one store for both.', self.given('#').words)

    def test_one_that_has_no_room_is_named_with_the_call_that_reads_it(self):
        given = self.given('Two', own_note.Room(0, lambda _text: False))
        self.assertEqual(given.words, 'The section "Two" of the session\'s plan document, version 3, the plan of the agent that started you, is ~11 tokens long and does not fit this model\'s '
                         f'context: read what you need of it with {CALL}, "section": "#two"}}.')
        self.assertEqual((given.sent, given.facts), (own_note.NONE, None))

    def test_a_heading_that_names_none_or_several_is_refused_with_what_there_is(self):
        for heading, said in (('Three', ['has no section "Three". What follows lists its sections.', '\n  - "Two": ~']), ('Tests', ['has 2 sections "Tests"', '#tests', '#tests-1']),
                              (' ', ['What follows lists them.', '"One"'])):
            with self.subTest(heading=heading), self.assertRaises(ToolError) as caught:
                own_note.section_of(self.TEXT, heading)
            for each in said:
                self.assertIn(each, str(caught.exception))
        with self.assertRaises(ToolError) as caught:
            own_note.section_of('No heading.', 'Two')
        self.assertEqual(str(caught.exception), own_note.NO_HEADINGS)
        with self.assertRaises(ToolError) as caught:
            own_note.section_of(plan(256 * 1024), 'Three')
        self.assertLess(len(str(caught.exception)), own_note.ROWS_MOST + 200)


if __name__ == '__main__':
    unittest.main()
