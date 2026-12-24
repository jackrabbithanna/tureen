"""The tool registry: registering, tool sets by name, the two shapes of definition, and argument checks."""
import copy
import json
import threading
import unittest

from src.tool_calling import parse_tools
from src.tools import (EXECUTE, NETWORK, PAID, READ, RISKS, WRITE, InvalidTool, Tool, ToolContext, ToolRegistry,
                       ToolResult, UnknownTool, as_risk, check_arguments)
from tool_kit import Cancel, Choosing, Look, Raising, Waiting, kit_registry, kit_tools


def tool(name='probe', schema=None, **attributes):
    """A tool built for one test."""
    attributes.setdefault('input_schema', schema if schema is not None else {'type': 'object'})
    return type('Probe', (Look,), {'name': name, **attributes})()


NESTED = {
    'type': 'object',
    'properties': {
        'tags': {'type': 'array', 'items': {'type': 'string'}},
        'filter': {'type': 'object', 'properties': {'ids': {'type': 'array', 'items': {'type': 'integer'}}}},
        'groups': {'type': 'array', 'items': {'type': 'object',
                                              'properties': {'names': {'type': 'array', 'items': {'type': 'string'}}}}},
        'either': {'type': ['array', 'string']},
        'note': {'type': ['array', 'null']},
    },
    'additionalProperties': False,
}


class RegistryTests(unittest.TestCase):
    def test_the_kit_registers_with_one_tool_of_each_class(self):
        registry = kit_registry()
        tools = registry.tool_set(registry.names('kit'))
        classes = {as_risk(tools.get(name).risk({}, ToolContext())).risk_class for name in tools.names()}
        self.assertEqual(classes, set(RISKS))
        self.assertEqual(RISKS, (READ, WRITE, EXECUTE, NETWORK, PAID))
        self.assertEqual(registry.names(), registry.names('kit'))

    def test_a_duplicate_name_is_refused_and_the_source_is_not_half_registered(self):
        registry = kit_registry()
        with self.assertRaisesRegex(InvalidTool, 'kit_read'):
            registry.register('other', [tool('fresh'), Look()])
        self.assertNotIn('fresh', registry.names())
        with self.assertRaises(UnknownTool):
            registry.names('other')
        with self.assertRaisesRegex(InvalidTool, 'twice'):
            ToolRegistry().register('kit', [Look(), Look()])
        with self.assertRaisesRegex(InvalidTool, 'already registered'):
            registry.register('kit', [tool('another')])

    def test_a_set_has_the_tools_named_in_order_and_no_others(self):
        registry = kit_registry()
        tools = registry.tool_set(['kit_paid', 'kit_read', 'kit_paid'])
        self.assertEqual(tools.names(), ['kit_paid', 'kit_read'])
        self.assertEqual(len(tools), 2)
        self.assertIn('kit_read', tools)
        self.assertIsNone(tools.get('kit_write'))
        self.assertIsInstance(tools.get('kit_paid'), Tool)
        self.assertEqual(len(registry.tool_set([])), 0)

    def test_a_tool_switched_off_is_known_and_never_offered(self):
        tools = kit_registry().tool_set(['kit_read'], off=['kit_write', 'kit_read'])
        self.assertEqual((tools.names(), len(tools)), (['kit_read'], 1))
        self.assertEqual([tool['function']['name'] for tool in tools.wire_tools()], ['kit_read'])
        self.assertEqual([tool['name'] for tool in tools.mcp_tools()], ['kit_read'])
        self.assertIn('kit_write', tools)
        self.assertEqual((tools.is_off('kit_write'), tools.is_off('kit_read'), tools.is_off('kit_paid')),
                         (True, False, False))
        self.assertEqual(tools.check_arguments('kit_write', {'key': 'a', 'lines': ['x']}),
                         ({'key': 'a', 'lines': ['x']}, None))
        self.assertEqual(tools.check_arguments('kit_paid', {})[1],
                         'Unknown tool: kit_paid. The tools available are: kit_read.')

    def test_an_unknown_name_refuses_the_set_and_is_named(self):
        with self.assertRaisesRegex(UnknownTool, 'no_such_tool'):
            kit_registry().tool_set(['kit_read', 'no_such_tool'])
        with self.assertRaisesRegex(UnknownTool, 'no_such_tool'):
            kit_registry().tool_set(['kit_read'], off=['no_such_tool'])

    def test_the_wire_shape_passes_the_playgrounds_check(self):
        registry = kit_registry()
        wire = registry.tool_set(registry.names()).wire_tools()
        self.assertEqual(parse_tools(json.dumps(wire)), wire)
        self.assertEqual(wire[0], {'type': 'function', 'function': {
            'name': 'kit_read', 'description': 'Read a value by its key.', 'parameters': Look.input_schema}})

    def test_the_mcp_shape_has_mcps_keys(self):
        registry = kit_registry()
        shapes = {item['name']: item for item in registry.tool_set(registry.names()).mcp_tools()}
        self.assertEqual(set(shapes['kit_read']), {'name', 'title', 'description', 'inputSchema'})
        self.assertEqual(set(shapes['kit_paid']), {'name', 'title', 'description', 'inputSchema', 'outputSchema'})
        self.assertEqual(shapes['kit_read']['title'], 'Look')
        for item in shapes.values():
            self.assertEqual(item['inputSchema']['type'], 'object')

    def test_a_bad_tool_is_refused_when_registered(self):
        cases = {
            'not an object schema': tool(schema={'type': 'array'}),
            'an invalid schema': tool(schema={'type': 'object', 'properties': {'a': {'type': 'nonsense'}}}),
            'an unresolved reference': tool(schema={'type': 'object', 'properties': {'a': {'$ref': '#/$defs/no'}}}),
            'no schema': tool(schema=[]),
            'a name with a space': tool('two words'),
            'an empty name': tool(''),
            'a name too long': tool('x' * 65),
            'an output schema of the wrong type': tool(output_schema={'type': 'string'}),
            'an unknown kind': tool(kind='video'),
            'a description that is not text': tool(description=None),
        }
        for case, bad in cases.items():
            with self.subTest(case=case):
                registry = ToolRegistry()
                with self.assertRaises(InvalidTool):
                    registry.register('bad', [bad])
                self.assertEqual(registry.names(), [])
        with self.assertRaises(InvalidTool):
            ToolRegistry().register('bad', [object()])
        with self.assertRaises(InvalidTool):
            ToolRegistry().register('', [tool()])


class ArgumentTests(unittest.TestCase):
    def setUp(self):
        self.tools = kit_registry().tool_set(['kit_read', 'kit_write', 'kit_execute'])

    def test_arguments_that_fit_come_back_as_a_copy(self):
        arguments = {'key': 'a', 'lines': ['one', 'two']}
        checked, error = self.tools.check_arguments('kit_write', arguments)
        self.assertIsNone(error)
        self.assertEqual(checked, arguments)
        self.assertIsNot(checked['lines'], arguments['lines'])

    def test_a_lone_string_where_an_array_is_wanted_becomes_a_list_of_one(self):
        arguments = {'argv': 'ls'}
        checked, error = self.tools.check_arguments('kit_execute', arguments)
        self.assertIsNone(error)
        self.assertEqual(checked, {'argv': ['ls']})
        self.assertEqual(arguments, {'argv': 'ls'})

    def test_lone_values_are_wrapped_where_nested_and_nowhere_else(self):
        probe = tool(schema=NESTED)
        arguments = {'tags': 'red', 'filter': {'ids': 3}, 'groups': {'names': 'a'}, 'either': 'x', 'note': None}
        before = copy.deepcopy(arguments)
        checked, error = check_arguments(probe, arguments)
        self.assertIsNone(error)
        self.assertEqual(checked, {'tags': ['red'], 'filter': {'ids': [3]}, 'groups': [{'names': ['a']}],
                                   'either': 'x', 'note': None})
        self.assertEqual(arguments, before)

    def test_a_real_mismatch_is_still_an_error_a_model_can_read(self):
        cases = [
            ('kit_execute', {'argv': 3}, '/argv/0: 3 is not of type'),
            ('kit_execute', {'argv': []}, '/argv: []'),
            ('kit_execute', {}, "/: 'argv' is a required property"),
            ('kit_read', {'key': 'a', 'extra': 1}, '/: Additional properties are not allowed'),
            ('kit_write', {'key': 'a', 'lines': None}, '/lines: None is not of type'),
        ]
        for name, arguments, words in cases:
            with self.subTest(name=name, arguments=arguments):
                checked, error = self.tools.check_arguments(name, arguments)
                self.assertIsNone(checked)
                self.assertIn(words, error)

    def test_arguments_that_are_not_an_object_or_a_tool_outside_the_set(self):
        self.assertEqual(self.tools.check_arguments('kit_read', ['a']), (None, 'The arguments must be a JSON object.'))
        checked, error = self.tools.check_arguments('kit_paid', {'prompt': 'hi'})
        self.assertIsNone(checked)
        self.assertIn('Unknown tool: kit_paid', error)
        self.assertIn('kit_execute', error)

    def test_a_call_in_the_wire_shape_is_checked_whole(self):
        checked = self.tools.check_call({'id': 'c1', 'function': {'name': 'kit_execute', 'arguments': {'argv': 'ls'}}})
        self.assertEqual((checked.name, checked.arguments, checked.error), ('kit_execute', {'argv': ['ls']}, None))
        self.assertIs(checked.tool, self.tools.get('kit_execute'))
        malformed = self.tools.check_call({'function': {'name': 'kit_read', 'arguments': '{"key": "a"}'}})
        self.assertEqual(malformed.name, 'kit_read')
        self.assertIn('malformed', malformed.error)
        self.assertIsNone(self.tools.check_call('nonsense').name)
        unknown = self.tools.check_call({'function': {'name': 'nope', 'arguments': {}}})
        self.assertEqual((unknown.name, unknown.tool), ('nope', None))
        self.assertIn('Unknown tool: nope', unknown.error)


class KitTests(unittest.TestCase):
    """What the next packages lean on in the kit's tools."""

    def test_a_result_needs_little(self):
        result = ToolResult(summary='done')
        self.assertEqual((result.artifact, result.content, result.structured, result.error, result.cost),
                         (None, [], None, None, None))
        self.assertEqual(ToolContext().profile, None)

    def test_a_tool_runs_raises_and_chooses_its_class(self):
        look = Look()
        result = look.run({'key': 'a'}, ToolContext(), Cancel())
        self.assertEqual(result.structured, {'tool': 'kit_read', 'arguments': {'key': 'a'}})
        self.assertEqual(look.calls, [{'key': 'a'}])
        with self.assertRaises(RuntimeError):
            Raising().run({}, ToolContext(), Cancel())
        choosing = Choosing()
        self.assertEqual(choosing.risk({'prompt': 'p'}, ToolContext()), READ)
        self.assertEqual(choosing.risk({'prompt': 'p', 'paid': True}, ToolContext()), PAID)
        self.assertEqual(len({type(t) for t in kit_tools()}), 11)

    def test_a_waiting_tool_ends_when_released_or_stopped(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                waiting, cancel, results = Waiting(), Cancel(), []
                thread = threading.Thread(target=lambda: results.append(waiting.run({}, ToolContext(), cancel)))
                thread.start()
                self.assertTrue(waiting.reached.wait(5))
                cancel.cancel() if stop else waiting.release()
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual(results[0].error is not None, stop)
                self.assertEqual(waiting.stopped.is_set(), stop)


if __name__ == '__main__':
    unittest.main()
