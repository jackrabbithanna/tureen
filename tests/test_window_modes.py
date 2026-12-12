"""The tables of the window's tests run with no database connection (`window_modes`): each names tests there are,
and the guard fails a view that asks the store for what the engine's calls do."""
import importlib
import os
import unittest
from types import SimpleNamespace

import test_architecture as architecture
import window_modes

# How many tests run with no database connection, by module: what the tables come to.
COUNTS = {'test_history_sidebar': 14, 'test_chat_view': 10, 'test_comparison_view': 2, 'test_decision_view': 10,
          'test_image_view': 10, 'test_model_conversation': 2, 'test_cloud': 10, 'test_ui': 11, 'test_preferences': 59,
          'test_knowledge': 1, 'test_collections': 5, 'test_knowledge_hosts': 2, 'test_usability': 2, 'test_web_import': 2,
          'test_agent_view': 9, 'test_quick_ask': 30}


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

    def test_the_context_gives_a_view_no_store(self):
        faults = []
        context = window_modes._Context(SimpleNamespace(storage='the store'), faults)
        view = os.path.join(architecture.ROOT, 'src', 'widgets', 'chat_input.py')
        with self.assertRaises(AttributeError):
            eval(compile('c.storage', view, 'eval'), {'c': context})
        self.assertEqual(faults, ['context.storage'])
        self.assertEqual(context.storage, 'the store')  # this test reaches it

    def test_the_services_and_context_give_a_view_what_the_tables_list_and_a_test_everything(self):
        faults = []
        services = window_modes.GuardedServices(SimpleNamespace(control='pool', models='registry'), faults)
        context = window_modes._Context(SimpleNamespace(directory='hosts', connection='a provider'), faults)
        view = os.path.join(architecture.ROOT, 'src', 'widgets', 'chat_input.py')
        self.assertIn(view, window_modes.VIEWS)

        def read(text, **names):
            return eval(compile(text, view, 'eval'), names)
        self.assertEqual((read('s.control', s=services), read('c.directory', c=context)), ('pool', 'hosts'))
        for text in ('s.models', 'c.connection'):
            with self.assertRaises(AttributeError):
                read(text, s=services, c=context)
        self.assertEqual(faults, ['services.models', 'context.connection'])
        self.assertEqual((services.models, context.connection), ('registry', 'a provider'))  # this test reaches them

    def test_a_view_is_refused_through_a_helper_outside_the_views_and_a_test_is_not(self):
        faults = []
        services = window_modes.GuardedServices(SimpleNamespace(models='registry'), faults)
        view = os.path.join(architecture.ROOT, 'src', 'widgets', 'chat_input.py')
        helper = eval(compile('lambda s: s.models', os.path.join(architecture.ROOT, 'src', 'a_helper.py'), 'eval'))
        self.assertNotIn(helper.__code__.co_filename, window_modes.VIEWS)
        with self.assertRaises(AttributeError):
            eval(compile('helper(s)', view, 'eval'), {'helper': helper, 's': services})
        self.assertEqual(faults, ['services.models'])
        self.assertEqual(helper(services), 'registry')  # this test reaches it through the same helper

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
