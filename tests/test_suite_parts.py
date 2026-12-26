"""The suite run in parts (`TUREEN_TEST_PART`): every test file is in exactly one part, and CI asks for all of them.
And the tests run by their names (`TUREEN_TEST_NAMES`)."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

import suite_parts

ROOT = Path(__file__).resolve().parents[1]
REAL = sorted(path.stem for path in (ROOT / 'tests').glob('test*.py'))

PROBES = {
    'partprobe_a': 'import unittest\nclass A(unittest.TestCase):\n    def test_one(self): pass\n    def test_two(self): pass\n',
    'partprobe_b': 'import unittest\nclass B(unittest.TestCase):\n    def test_one(self): pass\n',
    'partprobe_c': ('import unittest\nREADY = []\ndef setUpModule(): READY.append(1)\n'
                    'class C(unittest.TestCase):\n    def test_module_was_set_up(self): self.assertEqual(READY, [1])\n'
                    'class D(unittest.TestCase):\n    def test_one(self): pass\n'),
    'partprobe_d': 'import unittest\nclass E(unittest.TestCase):\n    def test_one(self): pass\n',
    'partprobe_empty': 'VALUE = 1\n',
    'partprobe_broken': 'import a_module_that_is_not_there_for_partprobe\n',
    'partprobe_skipped': 'import unittest\nraise unittest.SkipTest("not here")\n',
}


class ParseTests(unittest.TestCase):
    def test_a_part_is_two_numbers_with_a_stroke(self):
        for text, numbers in (('1/2', (1, 2)), ('2/2', (2, 2)), ('1/1', (1, 1)), ('3/4', (3, 4)), ('10/12', (10, 12))):
            with self.subTest(text=text):
                self.assertEqual(suite_parts.parse(text), numbers)

    def test_anything_else_is_refused_and_the_words_say_what_is_wanted(self):
        for text in ('', '1', '0/2', '3/2', '1/0', 'a/b', '1/2/3', '-1/2', ' 1/2', '1/2 ', '1.0/2', '/2', '1/', '１/２'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as raised:
                    suite_parts.parse(text)
                self.assertIn('TUREEN_TEST_PART', str(raised.exception))
                self.assertIn('K/N', str(raised.exception))
                self.assertIn(f'"{text}"', str(raised.exception))


class ChosenTests(unittest.TestCase):
    def test_every_real_test_file_is_in_exactly_one_part_and_the_parts_take_about_as_long(self):
        seconds = suite_parts.recorded()
        for parts in (1, 3, 5):
            with self.subTest(parts=parts):
                dealt = [suite_parts.chosen(REAL, part, parts) for part in range(1, parts + 1)]
                self.assertEqual(sorted(name for part in dealt for name in part), REAL)
                spent = [sum(seconds.get(name, suite_parts.UNKNOWN) for name in part) for part in dealt]
                self.assertLess(max(spent), 1.2 * min(spent), spent)

    def test_the_longest_go_first_each_to_the_part_with_least_and_a_file_not_recorded_has_a_part(self):
        seconds = {'test_a': 9.0, 'test_b': 7.0, 'test_c': 3.0}
        names = ['test_new', 'test_c', 'test_b', 'test_a', 'test_a']
        self.assertEqual(suite_parts.chosen(names, 1, 2, seconds), ['test_a', 'test_c'])
        self.assertEqual(suite_parts.chosen(names, 2, 2, seconds), ['test_b', 'test_new'])


class Probes(unittest.TestCase):
    """A discovered suite, of files the test wrote."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='tureen-parts-')
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        for name, text in PROBES.items():
            (Path(self.folder) / (name + '.py')).write_text(text)
        before = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), before))
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in PROBES])
        written = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        self.addCleanup(lambda: setattr(sys, 'dont_write_bytecode', written))

    def discovered(self):
        return unittest.TestLoader().discover(self.folder, pattern='partprobe_*.py', top_level_dir=self.folder)


class SelectTests(Probes):
    """The suite cut to its parts and run."""

    def test_the_files_of_a_suite_are_named_and_one_with_no_test_is_in_no_part(self):
        suite, kept, names = suite_parts.select(self.discovered(), 1, 1)
        self.assertEqual(names, ['partprobe_a', 'partprobe_b', 'partprobe_broken', 'partprobe_c', 'partprobe_d',
                                 'partprobe_skipped'])
        self.assertEqual(kept, names)
        self.assertEqual(suite.countTestCases(), 8)

    def test_two_parts_hold_every_file_once_and_run_every_test_once(self):
        whole = self.discovered()
        total = whole.countTestCases()
        first, kept_first, names = suite_parts.select(whole, 1, 2)
        second, kept_second, again = suite_parts.select(whole, 2, 2)
        self.assertEqual(names, again)
        self.assertEqual(sorted(kept_first + kept_second), names)
        self.assertEqual(first.countTestCases() + second.countTestCases(), total)
        results = []
        for part in (first, second):
            result = unittest.TestResult()
            part.run(result)
            results.append(result)
        self.assertEqual([result.testsRun for result in results], [4, 4])
        # The file that cannot be imported fails the part it is in, and that part alone.
        self.assertEqual([len(result.errors) for result in results], [1, 0])
        self.assertIn('a_module_that_is_not_there_for_partprobe', results[0].errors[0][1])
        self.assertEqual([len(result.failures) for result in results], [0, 0])
        # The file that skipped itself whole is counted, and its part still passes with its module set up.
        self.assertEqual([len(result.skipped) for result in results], [0, 1])
        self.assertTrue(results[1].wasSuccessful())
        self.assertFalse(results[0].wasSuccessful())

    def test_three_parts_lose_no_file(self):
        whole = self.discovered()
        kept = [suite_parts.select(whole, part, 3)[1] for part in (1, 2, 3)]
        self.assertEqual(sorted(name for part in kept for name in part), suite_parts.select(whole, 1, 1)[2])
        self.assertEqual(sum(len(part) for part in kept), 6)


class NamedTests(Probes):
    """A discovered suite cut to the tests that are named."""

    def ids(self, wanted):
        suite, count = suite_parts.named(self.discovered(), wanted)
        made = [test.id() for test in suite if type(test).__module__ != 'unittest.loader']
        self.assertEqual(count, len(made))
        return made

    def test_the_words_are_separated_by_spaces_or_commas(self):
        self.assertEqual(suite_parts.words(' test_one,  B.test_two\tC '), ['test_one', 'B.test_two', 'C'])
        self.assertEqual(suite_parts.words(' , '), [])

    def test_a_word_is_looked_for_in_the_name_and_a_pattern_is_the_whole_name(self):
        self.assertEqual(self.ids(['test_two']), ['partprobe_a.A.test_two'])
        self.assertEqual(self.ids(['probe_b', 'set_up']), ['partprobe_b.B.test_one',
                                                           'partprobe_c.C.test_module_was_set_up'])
        self.assertEqual(self.ids(['partprobe_a.*']), ['partprobe_a.A.test_one', 'partprobe_a.A.test_two'])
        self.assertEqual(self.ids(['*.D.test_one']), ['partprobe_c.D.test_one'])
        self.assertEqual(self.ids(['D.test_one*x']), [])
        self.assertEqual(self.ids(['no_such_test']), [])
        self.assertEqual(self.ids([]), [])

    def test_the_named_tests_run_with_their_module_set_up_and_a_file_that_does_not_load_still_fails(self):
        suite, count = suite_parts.named(self.discovered(), ['test_module_was_set_up'])
        self.assertEqual(count, 1)
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual((len(result.failures), len(result.skipped)), (0, 1))
        self.assertEqual(len(result.errors), 1)
        self.assertIn('a_module_that_is_not_there_for_partprobe', result.errors[0][1])
        self.assertEqual(result.testsRun, 3)


class WorkflowTests(unittest.TestCase):
    """CI's jobs ask for every part: a part left out would be tests that never run, with every job green."""

    def setUp(self):
        self.text = (ROOT / '.github' / 'workflows' / 'validation.yml').read_text()

    def test_each_matrix_lists_every_part_its_run_is_cut_into(self):
        # Two jobs run in parts, the core tests and the Flatpak's, each with its own number of them.
        listed = re.findall(r'^\s+part: \[([0-9, ]+)\]\s*$', self.text, re.M)
        asked = re.findall(r'TUREEN_TEST_PART=\$\{\{ matrix\.part \}\}/([0-9]+)', self.text)
        self.assertEqual((len(listed), len(asked)), (2, 2), (listed, asked))
        for numbers, most in zip(listed, asked):
            parts = [int(number) for number in numbers.split(',')]
            self.assertEqual(parts, list(range(1, int(most) + 1)))
            for part in parts:
                self.assertEqual(suite_parts.parse(f'{part}/{most}'), (part, int(most)))
        # Each job's own: the matrix comes before the step that asks, and the next job's matrix after it.
        places = [match.start() for match in re.finditer(r'^\s+part: \[|TUREEN_TEST_PART=', self.text, re.M)]
        kinds = [self.text[place:place + 16] == 'TUREEN_TEST_PART' for place in places]
        self.assertEqual(kinds, [False, True, False, True])

    def test_no_job_names_a_part_by_hand(self):
        self.assertEqual(len(re.findall(r'TUREEN_TEST_PART=', self.text)), 2)



if __name__ == '__main__':
    unittest.main()
