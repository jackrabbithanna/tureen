"""The tables of the window's tests run with no database connection (`window_modes`): each names tests there are,
and the guard fails a view that asks the store for what the engine's calls do."""
import importlib
import os
import unittest
from types import SimpleNamespace

import test_architecture as architecture
import window_modes

# How many tests run with no database connection, by module: what the tables come to.
COUNTS = {'test_history_sidebar': 13, 'test_chat_view': 10, 'test_comparison_view': 2, 'test_decision_view': 10,
          'test_image_view': 10, 'test_model_conversation': 2}


class TableTests(unittest.TestCase):
    def test_every_table_names_tests_there_are_and_comes_to_its_count(self):
        self.assertEqual(set(COUNTS), set(window_modes.MODULES))
        for name in window_modes.MODULES:
            module = importlib.import_module(name)
            with self.subTest(module=name):
                counted = 0
                for case, tests in module.NO_DATABASE.items():
                    every = unittest.defaultTestLoader.getTestCaseNames(getattr(module, case))
                    twin = getattr(module, case + window_modes.SUFFIX)
                    run = unittest.defaultTestLoader.getTestCaseNames(twin)
                    if tests == window_modes.ALL:
                        self.assertEqual(set(every) - set(run),
                                         {key.split('.')[1] for key in module.NO_DATABASE_EXCLUDED
                                          if key.startswith(case + '.')})
                    else:
                        self.assertLessEqual(set(tests), set(every))
                        self.assertEqual(set(run), set(tests))
                    self.assertTrue(issubclass(twin, window_modes.NoDatabase))
                    counted += len(run)
                for key in module.NO_DATABASE_EXCLUDED:
                    case, test = key.split('.')
                    self.assertIn(test, unittest.defaultTestLoader.getTestCaseNames(getattr(module, case)))
                self.assertEqual(counted, COUNTS[name])

    def test_the_guard_gives_what_the_table_lists_and_fails_anything_else(self):
        faults = []
        store = SimpleNamespace(get_host=lambda host_id: {'id': host_id})
        guarded = window_modes.Guarded(store, faults)
        self.assertEqual(guarded.get_host('a'), {'id': 'a'})
        for name in architecture.REPLACED + ('db',):
            with self.assertRaises(AttributeError):
                getattr(guarded, name)
        self.assertEqual(faults, [*architecture.REPLACED, 'db'])

    def test_a_view_is_refused_what_the_client_does_not_mirror_and_a_test_is_not(self):
        faults = []
        inner = SimpleNamespace(run_store='the store', stopped=False)
        engine = window_modes._Engine(inner, SimpleNamespace())
        object.__setattr__(engine, 'faults', faults)
        view = compile('engine.run_store', os.path.join(os.sep, 'tureen', 'src', 'widgets', 'a_view.py'), 'eval')
        with self.assertRaises(AttributeError):
            eval(view, {'engine': engine})
        self.assertEqual(faults, ['engine.run_store'])
        self.assertEqual(engine.run_store, 'the store')  # this test reaches it
        self.assertFalse(eval(compile('engine.stopped', view.co_filename, 'eval'), {'engine': engine}))


if __name__ == '__main__':
    unittest.main()
