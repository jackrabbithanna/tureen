"""Recipes, format 1 (`agent.recipe`): each check a document passes when it is loaded, each refusal naming its field;
filling `{{variable}}`; the values of a recipe's variables; the recipe as the settings store's recipe layer, where it may
only tighten and narrow; and the store (`recipe_store`) with version 22, which makes its table and keeps the rest."""
import copy
import functools
import json
import sqlite3
import unicodedata
import tempfile
import unittest
from pathlib import Path

from legacy_schema import database_at
from src.agent import recipe
from src.database import DatabaseManager
from src.recipe_store import NameTaken
from src.settings_descriptors import InvalidValue, LooserValue, validate
from src.settings_registry import KEEP_DAYS
from src.search_reader import SCHEMA_VERSION
from tool_kit import KitTool, Look, Take, _object, kit_registry


class Draw(KitTool):
    """A tool that makes images: one call may make several."""
    name, title, kind = 'kit_draw', 'Draw', 'image'
    description = 'Draw a picture.'
    input_schema = _object({'prompt': {'type': 'string'}}, ['prompt'])


STEPS = {
    'format': 1, 'name': 'Bedtime story', 'description': 'A story, then a look at it.',
    'variables': [{'name': 'topic', 'type': 'text', 'label': 'Topic'},
                  {'name': 'age', 'type': 'number', 'default': 6},
                  {'name': 'tone', 'type': 'choice', 'choices': ['calm', 'funny'], 'default': 'calm'},
                  {'name': 'pictures', 'type': 'yes_no', 'default': True}],
    'roles': {'writer': None},
    'settings': {'limits.max_turns': 5},
    'steps': [{'tool': 'kit_read', 'args': {'key': 'A {{tone}} story about {{topic}} for a {{age}}-year-old'}},
              {'tool': 'kit_take', 'args': {'prompt': '{{text#1}}', 'options': {'pictures': '{{pictures}}'}}}],
}
PROMPT = {
    'format': 1, 'name': 'Summarise a page', 'variables': [{'name': 'url', 'type': 'text', 'label': 'Address'}],
    'prompt': 'Summarise {{url}} in three lines.', 'system': 'Be brief.', 'tools': ['kit_read'],
    'allowedModels': [{'hostId': 'a41d', 'model': None}], 'result': {'type': 'object', 'required': ['lines']},
    'whenUnattended': 'fail',
}


def changed(document, **parts):
    made = copy.deepcopy(document)
    for name, value in parts.items():
        if value is None:
            made.pop(name, None)
        else:
            made[name] = value
    return made


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-recipe-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = str(self.folder / 'tureen.db')
        self.db = self.open()
        self.settings = self.db.settings
        for host_id, name in (('a41d', 'Local'), ('b52e', 'OpenRouter')):
            self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        self.tools = kit_registry([Look(), Take(), Draw()])

    def open(self):
        db = DatabaseManager(self.path)
        self.addCleanup(db.close)
        return db

    def found(self, document, profile='agent'):
        return recipe.check(document, self.tools, self.settings, profile)

    def refused(self, document, field, words, profile='agent', alone=True):
        """The document is refused at `field`, in a finding whose message names the field and holds `words`; with
        `alone`, that is the one finding, so that what else a check says shows."""
        found = self.found(document, profile)
        fields = {item['field']: item['message'] for item in found}
        self.assertIn(field, fields, found)
        self.assertTrue(fields[field].startswith(f'{field}: '), fields[field])
        self.assertIn(words, fields[field])
        if alone:
            self.assertEqual([item['field'] for item in found], [field], found)
        return found


class CheckTests(Fixture):
    def test_a_recipe_of_each_form_passes(self):
        self.assertEqual(self.found(STEPS), [])
        self.assertEqual(self.found(PROMPT), [])
        self.assertEqual(recipe.form(STEPS), 'steps')
        self.assertEqual(recipe.form(PROMPT), 'prompt')
        self.assertEqual((recipe.when_unattended(STEPS), recipe.when_unattended(PROMPT)), ('refuse', 'fail'))
        self.assertIs(recipe.checked(STEPS, self.tools, self.settings), STEPS)
        # The least a recipe may be.
        self.assertEqual(self.found({'format': 1, 'name': 'Hi', 'prompt': 'Say hi.'}), [])

    def test_the_format_is_needed_and_a_newer_one_is_refused_in_words_that_say_so(self):
        self.refused(changed(STEPS, format=None), 'format', 'needed')
        for given in ('1', 1.0, True, 0):
            with self.subTest(format=given):
                self.refused(changed(STEPS, format=given), 'format', 'whole number')
        newer = changed(STEPS, format=2, someday={'new': 'field'})
        self.assertEqual(self.found(newer), [{'field': 'format', 'message': 'format: this recipe was made by a newer '
                                              'version of Tureen (format 2). Update Tureen to use it.'}])

    def test_an_unknown_field_is_refused_so_that_a_typo_is_not_dropped(self):
        self.refused(changed(STEPS, whenUnatended='fail'), 'whenUnatended', 'no such field')
        document = changed(STEPS)
        document['variables'][0]['lable'] = 'Topic'
        self.refused(document, 'variables.topic.lable', 'no such field')
        document = changed(STEPS)
        document['steps'][0]['arguments'] = {}
        self.refused(document, 'steps[1].arguments', 'no such field')

    def test_the_name_is_one_line_of_text(self):
        self.refused(changed(STEPS, name=None), 'name', 'needed')
        self.refused(changed(STEPS, name='  '), 'name', 'empty')
        self.refused(changed(STEPS, name=7), 'name', 'text')
        self.refused(changed(STEPS, name='Two\nlines'), 'name', 'one line')
        self.refused(changed(STEPS, name='x' * 101), 'name', 'at most 100 characters')
        self.refused(changed(STEPS, description=['words']), 'description', 'text')

    def test_variables_are_declared_well(self):
        # A variable added here is used nowhere, which is said too.
        self.refused = functools.partial(Fixture.refused, self, alone=False)

        def variables(*given):
            return changed(STEPS, variables=list(copy.deepcopy(STEPS['variables'])) + list(given))
        self.refused(changed(STEPS, variables={'topic': {}}), 'variables', 'list', alone=False)  # and each use
        self.refused(variables('topic'), 'variables[5]', 'object')
        self.refused(variables({'name': '2nd', 'type': 'text'}), 'variables[5].name', 'begins with a letter')
        self.refused(variables({'name': 'a' * 65, 'type': 'text'}), 'variables[5].name', 'at most 64')
        self.refused(variables({'name': 'topic', 'type': 'text'}), 'variables.topic', 'named twice')
        self.refused(variables({'name': 'when', 'type': 'date'}), 'variables.when.type', 'text, number, yes_no, choice')
        for choices in (None, [], ['a', 'a'], ['a', 3], ['a', ' ']):
            with self.subTest(choices=choices):
                self.refused(variables({'name': 'pick', 'type': 'choice', 'choices': choices}), 'variables.pick.choices',
                             'list of choices')
        self.refused(variables({'name': 'free', 'type': 'text', 'choices': ['a']}), 'variables.free.choices',
                     'only a choice variable')
        self.refused(variables({'name': 'pick', 'type': 'choice', 'choices': ['a', 'b\nc']}),
                     'variables.pick.choices[2]', 'one line')
        self.refused(variables({'name': 'shown', 'type': 'text', 'label': 'Two\nlines'}), 'variables.shown.label',
                     'one line')
        found = {}
        for number in range(recipe.MOST_VARIABLES + 1):
            found[f'v{number}'] = {'name': f'v{number}', 'type': 'text'}
        self.refused(changed(STEPS, variables=list(found.values())), 'variables', f'at most {recipe.MOST_VARIABLES}')

    def test_a_file_variable_has_no_default(self):
        document = changed(STEPS)
        document['variables'].append({'name': 'photo', 'type': 'file', 'default': '/home/someone/.ssh/id_rsa'})
        document['steps'][1]['args']['options']['photo'] = '{{photo}}'
        self.refused(document, 'variables.photo.default', 'a file variable has no default')
        del document['variables'][-1]['default']
        self.assertEqual(self.found(document), [])

    def test_a_default_must_fit_its_type_and_a_choice_s_be_among_the_choices(self):
        for name, default in (('topic', 3), ('age', '6'), ('age', True), ('pictures', 'yes'), ('tone', 1)):
            with self.subTest(name=name, default=default):
                document = changed(STEPS)
                next(v for v in document['variables'] if v['name'] == name)['default'] = default
                self.refused(document, f'variables.{name}.default', 'does not fit the type')
        document = changed(STEPS)
        document['variables'][2]['default'] = 'grim'
        self.refused(document, 'variables.tone.default', 'not one of the choices')

    def test_every_variable_used_is_declared_and_every_one_declared_is_used(self):
        document = changed(STEPS)
        document['steps'][0]['args']['key'] += ' {{ colour }}'
        self.refused(document, 'steps[1].args.key', 'the variable colour is used here and not declared')
        document = changed(STEPS)
        document['variables'].append({'name': 'unused', 'type': 'text'})
        self.refused(document, 'variables.unused', 'declared and never used')
        # A placeholder in a key is not filled, so it is not a use; in a prompt and a system prompt it is.
        document = changed(PROMPT, prompt='Summarise.', system='About {{url}}.')
        self.assertEqual(self.found(document), [])
        self.refused(changed(PROMPT, system='In {{lang}}.'), 'system', 'the variable lang is used here')

    def test_steps_or_a_prompt_not_both_and_not_neither(self):
        self.refused(changed(STEPS, prompt='Go.'), 'steps', 'not both')
        self.refused(changed(STEPS, steps=None, variables=None, settings=None), 'steps', 'needs steps or a prompt')
        self.refused(changed(STEPS, system='Be kind.'), 'system', 'goes with a prompt')
        # With no steps, the variables are used nowhere: said too.
        self.refused(changed(STEPS, steps=[]), 'steps', 'empty', alone=False)
        self.refused(changed(STEPS, steps={'tool': 'kit_read'}), 'steps', 'list', alone=False)
        self.refused(changed(PROMPT, prompt=''), 'prompt', 'empty', alone=False)  # and its variable unused
        self.refused(changed(PROMPT, system=5), 'system', 'text')
        many = [{'tool': 'kit_read', 'args': {'key': 'k'}}] * (recipe.MOST_STEPS + 1)
        self.refused(changed(STEPS, steps=many, variables=None), 'steps', f'at most {recipe.MOST_STEPS}')

    def test_a_step_names_a_tool_there_is_and_its_arguments_are_an_object(self):
        document = changed(STEPS)
        document['steps'].append('kit_read')
        self.refused(document, 'steps[3]', 'object')
        document = changed(STEPS)
        document['steps'][1]['tool'] = 'kit_nothing'
        self.refused(document, 'steps[2].tool', 'there is no tool named kit_nothing')
        del document['steps'][1]['tool']
        self.refused(document, 'steps[2].tool', 'needed')
        document = changed(STEPS)
        document['steps'][0]['args'] = ['key']
        # Its variables are then used nowhere: said too.
        self.refused(document, 'steps[1].args', 'object', alone=False)

    def test_the_tools_name_tools_there_are_and_a_step_uses_only_those(self):
        self.refused(changed(PROMPT, tools=['kit_read', 'kit_nothing']), 'tools[2]', 'no tool named kit_nothing')
        # An agent's loop's own tools (WP-257), registered as placeholders, are no recipe's to name.
        from src.agent.subagents import agent_tools
        self.tools.register('agents', agent_tools())
        self.refused(changed(PROMPT, tools=['kit_read', 'spawn_agent']), 'tools[2]', 'no tool named spawn_agent')
        self.refused(changed(PROMPT, tools=['kit_read', 'kit_read']), 'tools[2]', 'named twice')
        self.refused(changed(PROMPT, tools='kit_read'), 'tools', 'list')
        self.refused(changed(STEPS, tools=['kit_read']), 'steps[2].tool', 'kit_take is not among the recipe’s tools')
        self.assertEqual(self.found(changed(STEPS, tools=['kit_read', 'kit_take'])), [])

    def test_arguments_with_no_placeholder_are_checked_against_the_tool_s_schema_and_the_others_are_not(self):
        document = changed(STEPS, variables=None)
        document['steps'][0]['args'] = {'key': 3}
        document['steps'][1]['args'] = {'prompt': 'x' * 41}
        found = self.refused(document, 'steps[1].args', 'do not fit kit_read', alone=False)
        self.assertIn('steps[2].args', [item['field'] for item in found])
        # A placeholder or a handle anywhere: checked once filled, at run time.
        document['steps'][1]['args'] = {'prompt': '{{text#1}}', 'nothing': 1}
        document['steps'][0]['args'] = {'key': 'k'}
        self.assertEqual(self.found(document), [])

    def test_a_handle_names_the_result_of_a_step_before_it(self):
        def steps(*made):
            return {'format': 1, 'name': 'Handles', 'steps': [{'tool': tool, 'args': args} for tool, args in made]}
        read, take, draw = 'kit_read', 'kit_take', 'kit_draw'
        self.assertEqual(self.found(steps((read, {'key': 'k'}), (take, {'prompt': '{{text#1}}'}))), [])
        # Its own step's, a later one's, one of a kind no step before makes, and one more than they make.
        self.refused(steps((take, {'prompt': '{{text#1}}'}), (read, {'key': 'k'})), 'steps[1].args',
                     'text#1 names no result of a step before this one')
        self.refused(steps((read, {'key': 'k'}), (take, {'prompt': '{{ text#2 }}'})), 'steps[2].args', 'text#2')
        self.refused(steps((read, {'key': 'k'}), (take, {'image': {'ref': 'image#1'}})), 'steps[2].args', 'image#1')
        self.refused(steps((read, {'key': 'k'}), (take, {'prompt': '{{decision#1.answers}}'})), 'steps[2].args',
                     'decision#1')
        self.refused(steps((take, {'image': {'ref': 'attachment#1'}}),), 'steps[1].args', 'attachment#1')
        # A step that makes images may make several: they are not counted.
        self.assertEqual(self.found(steps((draw, {'prompt': 'a cat'}), (take, {'images': [
            {'ref': 'image#1'}, {'ref': 'image#4'}]}))), [])

    def test_hidden_characters_are_refused_in_every_text_a_person_is_shown(self):
        for character in ('\u202e', '\u200b', '\u2066', '\U000e0041', '\ufeff', '\x07', '\u2028', '\u200f'):
            for path, document in (
                    ('name', changed(STEPS, name=f'Sto{character}ry')),
                    ('description', changed(STEPS, description=f'A{character}b')),
                    ('variables.topic.label', changed(STEPS, variables=[dict(STEPS['variables'][0], label=f'T{character}'),
                                                                        *STEPS['variables'][1:]])),
                    ('variables.tone.choices[2]', changed(STEPS, variables=[*STEPS['variables'][:2], dict(
                        STEPS['variables'][2], choices=['calm', f'fun{character}ny']), STEPS['variables'][3]])),
                    ('prompt', changed(PROMPT, prompt=f'Summarise {{{{url}}}}{character}')),
                    ('system', changed(PROMPT, system=f'Be{character} brief.')),
                    ('steps[1].args.key', changed(STEPS, steps=[{'tool': 'kit_read', 'args': {
                        'key': f'{{{{tone}}}} {{{{topic}}}} {{{{age}}}}{character}'}}, STEPS['steps'][1]]))):
                with self.subTest(character=f'U+{ord(character):04X}', field=path):
                    self.refused(document, path, f'hidden character, U+{ord(character):04X}')
        # An emoji's joiner, a tab and line breaks are not hidden.
        self.assertEqual(self.found(changed(PROMPT, system='👩\u200d💻\tBe\r\nbrief.')), [])

    def test_a_recipe_larger_than_the_limit_is_refused_and_nothing_more_is_said(self):
        found = self.found(changed(PROMPT, description='x' * recipe.MOST_BYTES, bogus=1))
        self.assertEqual([item['field'] for item in found], ['recipe'])
        self.assertIn('at most 256 KiB', found[0]['message'])

    def test_the_result_is_a_json_schema(self):
        self.refused(changed(PROMPT, result={'type': 'thing'}), 'result', 'not a JSON Schema')
        self.refused(changed(PROMPT, result=['object']), 'result', 'not a JSON Schema')
        self.refused(changed(PROMPT, result={'$ref': 'https://example.org/schema'}), 'result', 'not a JSON Schema')

    def test_when_unattended_is_refuse_or_fail_and_never_allow(self):
        self.refused(changed(PROMPT, whenUnattended='allow'), 'whenUnattended', 'refuse or fail')

    def test_autocompact_is_carried_for_a_run_s_agents_and_for_chats(self):
        for key in ('agent.autocompact', 'chat.autocompact'):
            for value in (True, False):
                with self.subTest(key=key, value=value):
                    self.assertFalse(self.found(changed(STEPS, settings={key: value})))
            self.refused(changed(STEPS, settings={key: 'on'}), f'settings.{key}', '')

    def test_a_looser_setting_is_refused_naming_it(self):
        self.settings.set('limits.max_turns', 8, 'agent')
        self.refused(changed(STEPS, settings={'limits.max_turns': 9}), 'settings.limits.max_turns',
                     'can only be made stricter')
        self.refused(changed(STEPS, settings={'approval.paid': 'never'}), 'settings.approval.paid', 'stricter')
        # No budget is the loosest of all, once a budget is set.
        self.settings.set('limits.cost_budget', 2.0)
        found = self.refused(changed(STEPS, settings={'limits.cost_budget': None, 'limits.max_tool_calls': 5}),
                             'settings.limits.cost_budget', 'stricter')
        self.assertEqual(len(found), 1)
        # Only what a recipe may set at all (Rule 1), and only a value its setting takes.
        self.refused(changed(STEPS, settings={'approval.wait_seconds': 10}), 'settings.approval.wait_seconds',
                     'only be set in Preferences')
        self.refused(changed(STEPS, settings={'limits.max_turns': 'five'}), 'settings.limits.max_turns', 'number')
        self.refused(changed(STEPS, settings={'limits.nothing': 1}), 'settings.limits.nothing', 'no setting')
        self.refused(changed(STEPS, settings=[5]), 'settings', 'object')
        # Tighter, and the same, are taken; a profile with a lower value of its own refuses what the agent's takes.
        self.assertEqual(self.found(changed(STEPS, settings={'limits.max_turns': 8, 'approval.read': 'always'})), [])
        self.settings.set('limits.max_turns', 4, 'cli')
        self.refused(changed(STEPS, settings={'limits.max_turns': 5}), 'settings.limits.max_turns', 'stricter',
                     profile='cli')

    def test_a_recipe_tightens_the_time_limit_and_cannot_loosen_it(self):
        # WP-263: with none set, any number of minutes tightens; once set, more or none is looser.
        self.assertEqual(self.found(changed(STEPS, settings={'limits.max_minutes': 120})), [])
        self.settings.set('limits.max_minutes', 30)
        self.assertEqual(self.found(changed(STEPS, settings={'limits.max_minutes': 30})), [])
        self.assertEqual(self.found(changed(STEPS, settings={'limits.max_minutes': 5})), [])
        self.refused(changed(STEPS, settings={'limits.max_minutes': 31}), 'settings.limits.max_minutes', 'stricter')
        self.refused(changed(STEPS, settings={'limits.max_minutes': None}), 'settings.limits.max_minutes', 'stricter')
        self.refused(changed(STEPS, settings={'limits.max_minutes': 0}), 'settings.limits.max_minutes', 'at least 1')

    def test_allowed_models_may_only_narrow(self):
        self.settings.set_allowed_models('agent', [('a41d', None)])
        self.assertEqual(self.found(changed(PROMPT, allowedModels=[{'hostId': 'a41d', 'model': 'one'}])), [])
        self.refused(changed(PROMPT, allowedModels=[{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e',
                                                                                         'model': None}]),
                     'allowedModels[2]', 'may only narrow')
        self.refused(changed(PROMPT, allowedModels=[{'hostId': None, 'model': None}]), 'allowedModels[1]', 'narrow')
        self.refused(changed(PROMPT, allowedModels=[{'hostId': 'gone', 'model': None}]), 'allowedModels[1]',
                     'names a host that does not exist')
        self.refused(changed(PROMPT, allowedModels=[{'hostId': None, 'model': 'one'}]), 'allowedModels[1]',
                     'model on no host')
        self.refused(changed(PROMPT, allowedModels=[{'host': 'a41d'}]), 'allowedModels[1]', 'hostId and model')
        # An empty list narrows to nothing, which is tighter still.
        self.assertEqual(self.found(changed(PROMPT, allowedModels=[])), [])

    def test_roles_are_roles_there_are_bound_to_models_the_recipe_may_use(self):
        self.refused(changed(STEPS, roles={'poet': None}), 'roles.poet', 'no role named poet')
        self.refused(changed(STEPS, roles={'writer': {'hostId': 'a41d'}}), 'roles.writer', 'hostId and model')
        self.refused(changed(STEPS, roles=['writer']), 'roles', 'object')
        bound = {'writer': {'hostId': 'a41d', 'model': 'one'}}
        self.assertEqual(self.found(changed(STEPS, roles=bound)), [])
        self.refused(changed(STEPS, roles=bound, allowedModels=[{'hostId': 'b52e', 'model': None}]), 'roles.writer',
                     'may not use')
        self.settings.set_allowed_models('agent', [('b52e', None)])
        self.refused(changed(STEPS, roles=bound), 'roles.writer', 'may not use')

    def test_every_finding_is_given_in_order_and_checked_raises_the_first(self):
        document = changed(STEPS, name='', whenUnattended='later', result=3)
        found = self.found(document)
        self.assertEqual([item['field'] for item in found], ['name', 'result', 'whenUnattended'])
        with self.assertRaises(recipe.RecipeError) as raised:
            recipe.checked(document, self.tools, self.settings)
        self.assertEqual((raised.exception.field, str(raised.exception)), ('name', 'name: must not be empty.'))
        self.assertEqual(recipe.check('a recipe'), [{'field': 'recipe', 'message': 'recipe: must be a JSON object.'}])


class OsRead(KitTool):
    """Stands for an OS tool: registered under the source `os`, a tool for files and commands."""
    name, title = 'read', 'Read File'
    description = 'Read a file.'
    input_schema = _object({'path': {'type': 'string'}}, ['path'])


def steps_with(tool):
    """A steps recipe whose one step calls `tool` with a path."""
    return {'format': 1, 'name': 'Replay', 'steps': [{'tool': tool, 'args': {'path': 'notes.txt'}}]}


class PresetTests(Fixture):
    """A recipe that works in a folder (step 9, WP-230; step 11, WP-270): one that names a tool for files and commands,
    or whose `preset`, read in format 1 where a document of before holds it, is `agent`; a prompt alone; no field that
    names a folder; any recipe may name the OS tools; and what it would change says so."""

    def setUp(self):
        super().setUp()
        self.tools.register('os', [OsRead()])

    def agent(self, **parts):
        return changed(PROMPT, preset='agent', **parts)

    def test_in_a_folder_for_a_prompt_that_names_a_file_tool_or_the_agent_s_preset_and_else_in_none(self):
        self.assertEqual(recipe.FORMAT, 1)
        self.assertEqual((recipe.preset_of(PROMPT), recipe.preset_of(STEPS)), ('conductor', 'conductor'))
        self.assertEqual((recipe.preset_of(None), recipe.preset_of('agent')), ('conductor', 'conductor'))
        self.assertEqual(self.found(changed(PROMPT, preset='conductor')), [])
        self.assertEqual(self.found(changed(STEPS, preset='conductor')), [])
        self.assertEqual(self.found(self.agent()), [])
        self.assertEqual(recipe.preset_of(self.agent()), 'agent')
        self.assertTrue(recipe.works_in_folder(self.agent()))
        self.assertFalse(recipe.works_in_folder(changed(PROMPT, preset='conductor')))
        for document, works in ((PROMPT, False), (STEPS, False), (changed(PROMPT, tools=['kit_read']), False),
                                (changed(PROMPT, tools=['kit_read', 'read']), True),
                                (changed(PROMPT, preset='conductor', tools=['shell']), True),
                                (steps_with('read'), True), (None, False), ('read', False),
                                (changed(PROMPT, tools='read'), False), (changed(STEPS, steps=['read']), False)):
            with self.subTest(document=document):
                self.assertIs(recipe.works_in_folder(document), works)
        from src.agent import presets
        self.assertEqual(recipe.RECIPE_PRESETS, (presets.CONDUCTOR, presets.AGENT))

    def test_another_preset_is_refused_by_its_field(self):
        for given in ('Agent', 'new_agent', '', None, 1, ['agent']):
            with self.subTest(preset=given):
                self.refused(changed(PROMPT, preset=given) if given is not None else dict(PROMPT, preset=None),
                             'preset', 'must be conductor or agent')

    def test_steps_in_a_folder_are_refused_by_their_field(self):
        for document in (changed(STEPS, preset='agent'), steps_with('read')):
            with self.subTest(document=document):
                found = self.refused(document, 'steps', 'a recipe that works in a folder, with tools for files and '
                                                        'commands, has a prompt, not steps', alone=False)
                self.assertIn('write no file and run no command',
                              found[[item['field'] for item in found].index('steps')]['message'])
        self.assertEqual(self.found(changed(STEPS, preset='conductor')), [])

    def test_a_field_that_would_name_or_grant_a_folder_is_refused(self):
        for name in ('folder', 'folders', 'workingFolder', 'allowedFolders', 'runGrants', 'path', 'cwd'):
            for value in ('/home/someone/project', ['/tmp'], [{'path': '/tmp'}]):
                with self.subTest(field=name, value=value):
                    self.refused(self.agent(**{name: value}), name, 'a recipe has no such field')

    def test_a_prompt_may_name_skills_by_their_form_alone_and_steps_none(self):
        self.assertEqual(recipe.FIELDS.index('skills'), recipe.FIELDS.index('tools') + 1)
        for named in ([], ['not-here'], [f's{n}' for n in range(64)]):
            with self.subTest(skills=len(named)):
                self.assertEqual(self.found(changed(PROMPT, skills=named)), [])
        for named, field, words in (('sums', 'skills', 'must be a list'), ([f's{n}' for n in range(65)], 'skills', '64'),
                                    (['a', 'b', 'a'], 'skills[3]', ''), (['.a'], 'skills[1]', 'must be a skill’s name'),
                                    ([3], 'skills[1]', 'must be a skill’s name')):
            with self.subTest(skills=str(named)[:40]):
                self.refused(changed(PROMPT, skills=named), field, words)
        found = self.refused(changed(STEPS, skills=['sums']), 'skills', 'go with a prompt')
        self.assertEqual(found[0]['message'], 'skills: skills go with a prompt, not with steps.')

    def test_any_recipe_may_name_the_os_tools(self):
        for document in (self.agent(tools=['kit_read', 'read']), changed(PROMPT, tools=['kit_read', 'read']),
                         changed(PROMPT, preset='conductor', tools=['read'])):
            with self.subTest(document=document):
                self.assertEqual(self.found(document), [])
        # A tool that is no one's is said to be none.
        self.refused(changed(PROMPT, tools=['nothing']), 'tools[1]', 'there is no tool named nothing.')

    def test_what_it_would_change_says_it_works_in_a_folder(self):
        made = recipe.tightening(self.agent(), self.settings, 'agent')
        self.assertIs(made['worksInFolder'], True)
        self.assertNotIn('worksInFolder', recipe.tightening(PROMPT, self.settings, 'agent'))
        self.assertNotIn('worksInFolder', recipe.tightening(changed(PROMPT, preset='conductor'), self.settings,
                                                            'agent'))
        self.assertIs(recipe.tightening(changed(PROMPT, tools=['read']), self.settings, 'agent')['worksInFolder'], True)
        self.assertEqual(recipe.folder_words(), 'Works in a folder you choose, with the agent’s file and command '
                                                'tools')

    def test_it_may_not_loosen_what_an_agent_s_run_alone_would_ask_about(self):
        """Its settings tighten only: running commands or writing files unasked is refused, and so is a setting of
        the agent's own (containment, the home folder hidden), which only Preferences sets."""
        for key, value in (('approval.execute', 'never'), ('approval.write', 'never'),
                           ('approval.network', 'never'), ('approval.execute', 'once_per_run'),
                           ('agent.contain', False), ('agent.hide_home', False)):
            with self.subTest(key=key, value=value):
                found = self.found(self.agent(settings={key: value}))
                self.assertEqual([item['field'] for item in found], [f'settings.{key}'], found)
        self.assertEqual(self.found(self.agent(settings={'approval.execute': 'always',
                                                         'approval.write': 'always'})), [])


class OsShell(KitTool):
    """Stands for the OS tool that runs a command, which runs a recipe's check."""
    name, title = 'shell', 'Run Command'
    description = 'Run a command.'
    input_schema = _object({'command': {'type': 'string'}}, ['command'])


class CheckFieldTests(Fixture):
    """A recipe's check (step 9, WP-231): `check: {command, tries}` for a recipe that works in a folder alone, its
    command one line never filled and none the policy refuses by its words, `tries` a whole number from 1 to 3; and
    what it would change says what it runs. Nothing is run."""

    def setUp(self):
        super().setUp()
        self.tools.register('os', [OsRead(), OsShell()])

    def agent(self, check, **parts):
        return changed(PROMPT, **{'preset': 'agent', 'tools': ['read', 'shell'], 'check': check, **parts})

    def test_a_check_with_its_tries_or_without_passes(self):
        for check in ({'command': 'sh check.sh'}, {'command': 'make test', 'tries': 1},
                      {'command': 'test -f done.txt && grep -q ok done.txt', 'tries': 3}):
            with self.subTest(check=check):
                self.assertEqual(self.found(self.agent(check)), [])
        self.assertEqual(self.found(changed(PROMPT, preset='agent', tools=None, check={'command': 'true'})), [])
        # One that works in a folder by the tools it names, and no preset.
        self.assertEqual(self.found(changed(PROMPT, tools=['read', 'shell'], check={'command': 'true'})), [])
        self.assertEqual(recipe.FIELDS.index('check'), recipe.FIELDS.index('result') + 1)
        self.assertEqual((recipe.CHECK_FIELDS, recipe.MOST_TRIES), (('command', 'tries'), 3))

    def test_tries_outside_one_to_three_or_not_a_whole_number_is_refused(self):
        for tries in (0, 4, -1, 1.5, 2.0, '2', True, None, [2]):
            with self.subTest(tries=tries):
                self.refused(self.agent({'command': 'true', 'tries': tries}), 'check.tries',
                             'must be a whole number from 1 to 3')

    def test_a_command_that_is_missing_not_text_empty_two_lines_or_too_long_is_refused(self):
        for check, words in (({}, 'this field is needed'), ({'command': 3}, 'must be text'),
                             ({'command': ''}, ''), ({'command': '   '}, ''),
                             ({'command': 'true\nfalse'}, ''),
                             ({'command': 'x' * 501}, 'must hold at most 500 characters')):
            with self.subTest(check=check):
                self.refused(self.agent(check), 'check.command', words)
        self.assertEqual(recipe.MOST_COMMAND, 500)
        self.assertEqual(self.found(self.agent({'command': 'x' * 500})), [])
        self.assertEqual(self.found(self.agent({'command': 'make check ' + 'a' * 489})), [])

    def test_an_unknown_member_and_a_check_that_is_no_object_are_refused_by_name(self):
        self.refused(self.agent({'command': 'true', 'retries': 2}), 'check.retries', 'there is no such field here')
        for given in ('true', ['true'], 1):
            with self.subTest(check=given):
                self.refused(self.agent(given), 'check', 'must be an object')

    def test_a_recipe_in_no_folder_with_a_check_is_refused(self):
        words = 'only a recipe that works in a folder has a check: it runs a command in the folder its run works in.'
        self.refused(changed(PROMPT, check={'command': 'true'}), 'check', words)
        self.refused(changed(PROMPT, preset='conductor', check={'command': 'true'}), 'check', words)
        self.assertIsNone(recipe.check_of(changed(PROMPT, check={'command': 'true'})))

    def test_a_placeholder_or_a_handle_in_the_command_is_refused(self):
        for command in ('test -f {{file}}', 'test -f {{ file }}', 'cat {{text#1}}'):
            with self.subTest(command=command):
                self.refused(self.agent({'command': command}, prompt='Summarise {{file}} in three lines.',
                                        variables=[{'name': 'file', 'type': 'text', 'default': 'a'}]),
                             'check.command', 'may not hold a placeholder')

    def test_a_blocked_command_or_a_git_that_changes_a_repository_is_refused_and_a_git_that_reads_is_not(self):
        for command in ('sudo make test', 'rm -rf /', 'shutdown now', 'env X=1 reboot', 'make && pkill make'):
            with self.subTest(command=command):
                self.refused(self.agent({'command': command}), 'check.command', 'is on Tureen’s blocked list')
        for command in ('git commit -am done', 'git push', 'make && git reset --hard'):
            with self.subTest(command=command):
                self.refused(self.agent({'command': command}), 'check.command', 'a command may run git only to read')
        self.assertEqual(self.found(self.agent({'command': 'git diff --exit-code'})), [])

    def test_tools_that_leave_out_shell_are_refused(self):
        self.refused(self.agent({'command': 'true'}, tools=['read']), 'check', 'leave out shell')

    def test_what_it_would_change_holds_the_check_and_says_it(self):
        made = recipe.tightening(self.agent({'command': 'sh check.sh'}), self.settings, 'agent')
        self.assertEqual(made['check'], {'command': 'sh check.sh', 'tries': 1})
        self.assertEqual(recipe.tightening(self.agent({'command': 'true', 'tries': 2}), self.settings,
                                           'agent')['check'], {'command': 'true', 'tries': 2})
        self.assertNotIn('check', recipe.tightening(changed(PROMPT, preset='agent'), self.settings, 'agent'))
        self.assertEqual(recipe.check_words({'command': 'sh check.sh', 'tries': 1}),
                         ['When the run ends, runs this command in the folder: sh check.sh'])
        self.assertEqual(recipe.check_words({'command': 'true', 'tries': 2}), [
            'When the run ends, runs this command in the folder: true',
            'If it fails, the model is told and may fix the work, up to 2 times, before the run fails.'])
        self.assertEqual(recipe.check_words(None), [])

    def test_what_the_model_reads_of_a_failed_check(self):
        self.assertEqual(recipe.fix_note('sh  check.sh', 'Exit code 1.\nmissing'), (
            "The recipe's check failed: Tureen ran its command, sh check.sh, in your working folder after your answer, "
            "and it did not end with exit status 0. Its result:\nExit code 1.\nmissing\n\nFix the work so that the "
            "check passes, then answer again. The check runs again when you answer."))


class FillTests(unittest.TestCase):
    VALUES = {'topic': 'owls {{age}}', 'age': 6, 'half': 2.5, 'pictures': True, 'tone': 'calm'}

    def test_a_value_is_put_in_as_text_and_never_read_again(self):
        self.assertEqual(recipe.fill('About {{topic}} for {{ age }}, {{half}}, {{pictures}}.', self.VALUES),
                         'About owls {{age}} for 6, 2.5, true.')

    def test_a_number_or_yes_no_that_is_a_whole_argument_keeps_its_type(self):
        args = {'count': '{{age}}', 'flag': '{{pictures}}', 'list': ['{{half}}', 'at {{age}}'],
                'deep': {'tone': '{{tone}}', 'ref': {'ref': 'image#1'}}, 'text': '{{text#1}}', '{{topic}}': 'kept'}
        self.assertEqual(recipe.fill(args, self.VALUES),
                         {'count': 6, 'flag': True, 'list': [2.5, 'at 6'],
                          'deep': {'tone': 'calm', 'ref': {'ref': 'image#1'}}, 'text': '{{text#1}}',
                          '{{topic}}': 'kept'})
        # Text alone stays text, whatever it holds.
        self.assertEqual(recipe.fill('{{age}}', self.VALUES), '6')
        self.assertEqual(args['count'], '{{age}}')  # a copy

    def test_a_placeholder_with_no_value_names_its_variable(self):
        with self.assertRaises(recipe.RecipeError) as raised:
            recipe.fill({'a': 'x {{missing}}'}, {})
        self.assertEqual(raised.exception.field, 'variables.missing')
        self.assertIn('needs a value', str(raised.exception))

    def test_uses_lists_each_variable_once_in_the_order_it_is_first_used(self):
        self.assertEqual(recipe.uses(STEPS), ['tone', 'topic', 'age', 'pictures'])
        self.assertEqual(recipe.uses(PROMPT), ['url'])


class ValueTests(unittest.TestCase):
    def test_a_value_given_wins_and_a_default_fills_the_rest(self):
        self.assertEqual(recipe.values(STEPS, {'topic': 'owls', 'age': 7.5}),
                         {'topic': 'owls', 'age': 7.5, 'tone': 'calm', 'pictures': True})

    def test_what_does_not_fit_is_refused_naming_the_variable(self):
        for given, field, words in (({}, 'variables.topic', 'needs a value'),
                                    ({'topic': 'x', 'colour': 'red'}, 'variables.colour', 'no variable'),
                                    ({'topic': 'x', 'age': '7'}, 'variables.age', 'does not fit the type number'),
                                    ({'topic': 'x', 'pictures': 1}, 'variables.pictures', 'type yes_no'),
                                    ({'topic': 'x', 'tone': 'grim'}, 'variables.tone', 'not one of the choices')):
            with self.subTest(given=given):
                with self.assertRaises(recipe.RecipeError) as raised:
                    recipe.values(STEPS, given)
                self.assertEqual(raised.exception.field, field)
                self.assertTrue(str(raised.exception).startswith(field + ': '))
                self.assertIn(words, str(raised.exception))


class LayerTests(Fixture):
    """The recipe as the settings store's recipe layer: what the engine hands `resolve_all`, `resolve_role` and
    `allowed`."""

    def test_its_values_are_the_layer_s_parts(self):
        document = changed(PROMPT, settings={'limits.max_turns': 3},
                           roles={'writer': {'hostId': 'a41d', 'model': 'one'}, 'judge': None})
        self.assertEqual(recipe.layer(document), {'overrides': {'limits.max_turns': 3},
                                                  'allowedModels': [{'hostId': 'a41d', 'model': None}],
                                                  'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}}})
        self.assertEqual(recipe.layer({'format': 1, 'name': 'n', 'prompt': 'p', 'roles': {'writer': None}}), {})
        self.assertEqual(self.settings.check_recipe(recipe.layer(document), 'agent'), recipe.layer(document))

    def test_it_resolves_through_the_store_and_may_only_tighten(self):
        layer = recipe.layer(changed(STEPS, settings={'limits.max_turns': 5, 'approval.read': 'always'}))
        values = self.settings.resolve_all('agent', recipe=layer)
        self.assertEqual(values['limits.max_turns'], {'value': 5, 'layer': 'recipe'})
        self.assertEqual(values['approval.read'], {'value': 'always', 'layer': 'recipe'})
        self.assertEqual(values['limits.max_tool_calls']['layer'], 'default')
        # A request above it may tighten it further, never loosen it.
        request = {'overrides': {'limits.max_turns': 4}}
        self.assertEqual(self.settings.resolve('limits.max_turns', 'agent', recipe=layer, request=request).value, 4)
        with self.assertRaises(LooserValue):
            self.settings.resolve('limits.max_turns', 'agent', recipe=layer, request={'overrides': {'limits.max_turns': 6}})
        # A session's own lower value: the recipe's higher one is looser, and refused.
        with self.assertRaises(LooserValue):
            self.settings.resolve_all('agent', session={'overrides': {'limits.max_turns': 2}}, recipe=layer)

    def test_its_allowed_models_only_narrow_and_its_roles_bind(self):
        self.settings.set_allowed_models('agent', [('a41d', None), ('b52e', 'two')])
        layer = recipe.layer(changed(PROMPT, allowedModels=[{'hostId': 'a41d', 'model': 'one'},
                                                            {'hostId': 'b52e', 'model': None}],
                                     roles={'writer': {'hostId': 'a41d', 'model': 'one'}}))
        self.assertEqual(self.settings.allowed('agent', recipe=layer), [('a41d', 'one'), ('b52e', 'two')])
        self.assertFalse(self.settings.is_allowed('agent', 'a41d', 'other', recipe=layer))
        found = self.settings.resolve_role('writer', 'agent', recipe=layer)
        self.assertEqual(found, ({'hostId': 'a41d', 'model': 'one'}, 'recipe'))
        # A session's narrowing and the recipe's are met: what both allow.
        session = {'allowedModels': [{'hostId': 'b52e', 'model': None}]}
        self.assertEqual(self.settings.allowed('agent', session=session, recipe=layer), [('b52e', 'two')])
        self.assertEqual(self.settings.resolve_role('writer', 'agent', session=session, recipe=layer), (None, None))
        # A role the recipe leaves empty is the table's, still within what the recipe allows.
        self.settings.bind_role('judge', 'a41d', 'one')
        self.assertEqual(self.settings.resolve_role('judge', 'agent', recipe=layer).layer, 'global')
        self.settings.bind_role('judge', 'a41d', 'seeing')
        self.assertEqual(self.settings.resolve_role('judge', 'agent', recipe=layer), (None, None))

    def test_what_it_would_change_is_told_before_it_is_kept(self):
        self.settings.set('limits.max_turns', 10, 'agent')
        document = changed(PROMPT, settings={'limits.max_turns': 5, 'approval.paid': 'always'})
        self.assertEqual(recipe.tightening(document, self.settings, 'agent'), {
            'settings': [{'key': 'limits.max_turns', 'value': 5, 'was': 10, 'tightens': True},
                         {'key': 'approval.paid', 'value': 'always', 'was': 'always', 'tightens': False}],
            'allowedModels': [{'hostId': 'a41d', 'model': None}], 'tools': ['kit_read']})
        self.assertEqual(recipe.tightening(STEPS, self.settings, 'agent')['allowedModels'], None)


class SoundnessTests(Fixture):
    """What once raised in place of a finding, and what a finding may repeat of the document."""

    def test_an_allowed_models_list_that_is_not_one_is_a_finding_even_beside_a_bound_role(self):
        bound = {'writer': {'hostId': 'a41d', 'model': 'one'}}
        for entries, field, words in (([5], 'allowedModels[1]', 'must be an object of hostId and model'),
                                      ([{}], 'allowedModels[1]', 'must be an object of hostId and model'),
                                      ([{'hostId': 5, 'model': None}], 'allowedModels[1].hostId', 'a host’s id'),
                                      ([{'hostId': 'a41d', 'model': 7}], 'allowedModels[1].model', 'a model’s name')):
            with self.subTest(entries=entries):
                self.refused(changed(PROMPT, allowedModels=entries, roles=bound), field, words)

    def test_every_bad_entry_is_said_not_only_the_first(self):
        found = self.found(changed(PROMPT, allowedModels=[5, {'hostId': None, 'model': 'x'}, {'hostId': 'gone',
                                                                                              'model': None}]))
        self.assertEqual([item['field'] for item in found], ['allowedModels[1]', 'allowedModels[2]',
                                                             'allowedModels[3]'])
        self.assertIn('names a model on no host', found[1]['message'])
        self.assertIn('names a host that does not exist', found[2]['message'])

    def test_a_host_that_does_not_exist_is_refused_even_where_every_model_is_allowed(self):
        self.assertEqual(self.settings.allowed('agent'), [(None, None)])
        self.refused(changed(PROMPT, allowedModels=[{'hostId': 'gone', 'model': 'm'}]), 'allowedModels[1]',
                     'names a host that does not exist')
        self.refused(changed(STEPS, roles={'writer': {'hostId': 'gone', 'model': 'm'}}), 'roles.writer',
                     'names a host that does not exist')
        self.refused(changed(STEPS, roles={'writer': {'hostId': 5, 'model': 'm'}}), 'roles.writer',
                     'hostId and model must each be text')

    def test_a_whole_number_too_large_for_a_float_does_not_overflow(self):
        huge = 10 ** 400
        document = changed(STEPS)
        document['variables'][1]['default'] = huge
        self.assertEqual(self.found(document), [])
        self.refused(changed(STEPS, settings={'limits.max_turns': huge}), 'settings.limits.max_turns', 'stricter')
        self.assertEqual(recipe.values(STEPS, {'topic': 't', 'age': huge})['age'], huge)
        # The descriptors' own check takes it as a number, and refuses it past a maximum, in words.
        self.assertEqual(validate(self.settings.registry.get('limits.max_turns'), huge), huge)
        with self.assertRaisesRegex(InvalidValue, 'at most'):
            validate(self.settings.registry.get(KEEP_DAYS), huge)
        # One JSON could not write at all is refused as such.
        document['variables'][1]['default'] = 10 ** 5000
        self.refused(document, 'variables[2].default', 'JSON cannot hold')

    def test_a_handle_of_thousands_of_digits_names_no_result(self):
        many = '9' * 5000
        document = {'format': 1, 'name': 'Digits', 'steps': [{'tool': 'kit_read', 'args': {'key': 'k'}}, {
            'tool': 'kit_take', 'args': {'prompt': f'{{{{text#{many}}}}}'}}]}
        found = self.refused(document, 'steps[2].args', 'names no result')
        self.assertLessEqual(len(found[0]['message']), 200)
        document['steps'][1]['args']['prompt'] = '{{text#1234567890}}'
        self.refused(document, 'steps[2].args', 'text#1234567890 names no result')

    def test_a_result_no_validator_can_be_made_of_is_a_finding(self):
        for result in ({'$schema': 5}, {'$schema': ['x']}, ['object'], 'object'):
            with self.subTest(result=result):
                self.refused(changed(PROMPT, result=result), 'result', 'not a JSON Schema')

    def test_what_json_cannot_hold_is_refused_in_its_own_words(self):
        for value, words in ((float('nan'), 'JSON cannot hold'), (float('inf'), 'JSON cannot hold'),
                             ('a\ud800b', 'not valid Unicode'), ({1: 'x'}, 'JSON cannot hold'), ({'x'}, 'JSON cannot hold')):
            with self.subTest(value=repr(value)):
                found = self.found(changed(PROMPT, description=value))
                self.assertEqual(len(found), 1, found)
                self.assertIn(words, found[0]['message'])
        deep: list = []
        inner = deep
        for _level in range(5000):
            inner.append([])
            inner = inner[0]
        found = self.found(changed(PROMPT, description=deep))
        self.assertEqual(len(found), 1)
        self.assertIn(f'nested more than {recipe.MOST_DEPTH} levels', found[0]['message'])
        self.assertLessEqual(len(found[0]['field']), recipe.MOST_FIELD)

    def test_a_name_the_document_gave_is_repeated_cleaned_and_cut(self):
        long = 'k' * 500
        for document, field in ((changed(PROMPT, **{long: 1}), 'k' * 59 + '…'),
                                (changed(PROMPT, **{'a\u202eb': 1}), 'a�b'),
                                (changed(PROMPT, **{'': 1}), '?'),
                                (changed(STEPS, roles={'po\u0007et': None}), 'roles.po�et'),
                                (changed(STEPS, settings={long: 1}), 'settings.' + 'k' * 59 + '…')):
            with self.subTest(field=field):
                found = self.found(document)
                self.assertIn(field, [item['field'] for item in found], found)
                for item in found:
                    self.assertTrue(item['field'])
                    self.assertNotIn('\u202e', item['message'])
                    self.assertNotIn('\u0007', item['message'])
                    self.assertNotIn(long, item['message'])
        found = self.found(changed(PROMPT, tools=['x' * 300]))
        self.assertEqual(found[0]['message'], 'tools[1]: there is no tool named ' + 'x' * 59 + '….')

    def test_at_most_fifty_findings_and_one_that_says_there_are_more(self):
        found = self.found(changed(PROMPT, **{f'extra{number}': 1 for number in range(80)}))
        self.assertEqual(len(found), recipe.MOST_FINDINGS + 1)
        self.assertEqual(found[-1], {'field': 'recipe', 'message': 'recipe: there is more to fix than these 50 '
                                                                   'findings.'})
        self.assertEqual(len(self.found(changed(PROMPT, **{f'extra{number}': 1 for number in range(50)}))), 50)


class LimitTests(Fixture):
    def test_each_list_has_its_limit(self):
        def choice(count):
            document = changed(STEPS)
            document['variables'][2].update(choices=[f'c{number}' for number in range(count)], default='c0')
            return document
        self.assertEqual(self.found(choice(recipe.MOST_CHOICES)), [])
        self.refused(choice(recipe.MOST_CHOICES + 1), 'variables.tone.choices', f'1 to {recipe.MOST_CHOICES}')
        many = recipe.MOST_ITEMS + 1
        self.refused(changed(PROMPT, tools=[f't{number}' for number in range(many)]), 'tools', 'at most 100 items')
        self.refused(changed(PROMPT, allowedModels=[{'hostId': 'a41d', 'model': f'm{number}'}
                                                    for number in range(many)]), 'allowedModels', 'at most 100 items')
        self.refused(changed(STEPS, roles={f'r{number}': None for number in range(many)}), 'roles',
                     'at most 100 items')

    def test_a_label_and_a_choice_are_at_most_a_name_s_length(self):
        document = changed(STEPS)
        document['variables'][0]['label'] = 'l' * (recipe.MOST_NAME + 1)
        self.refused(document, 'variables.topic.label', 'at most 100 characters')
        document = changed(STEPS)
        document['variables'][2]['choices'] = ['calm', 'c' * (recipe.MOST_NAME + 1)]
        self.refused(document, 'variables.tone.choices[2]', 'at most 100 characters')


class HiddenTests(Fixture):
    def test_what_draws_nothing_is_refused(self):
        for character in ('\ufe00', '\ufe0d', '\U000e0100', '\U000e01ef', '\u0378', '\ue000', '\U000f0000', '\u115f',
                          '\u1160', '\u3164', '\uffa0', '\u2800', '\u034f', '\u00ad', '\u061c'):
            with self.subTest(character=f'U+{ord(character):04X}'):
                self.refused(changed(PROMPT, system=f'Be{character} brief.'), 'system',
                             f'U+{ord(character):04X}')
        # The text and emoji selectors are what an emoji is drawn with.
        self.assertEqual(self.found(changed(PROMPT, system='❤️ ☺︎')), [])

    def test_a_carriage_return_only_before_a_line_break(self):
        self.assertEqual(self.found(changed(PROMPT, system='One\r\ntwo')), [])
        self.refused(changed(PROMPT, system='One\rtwo'), 'system', 'U+000D')
        self.refused(changed(PROMPT, system='One\r'), 'system', 'U+000D')

    def test_the_joiner_only_between_emoji_and_never_in_a_name_a_label_or_a_choice(self):
        self.assertEqual(self.found(changed(PROMPT, system='\U0001f469\u200d\U0001f4bb')), [])
        self.refused(changed(PROMPT, system='a\u200db'), 'system', 'U+200D')
        self.refused(changed(PROMPT, system='\U0001f469\u200d'), 'system', 'U+200D')
        self.refused(changed(PROMPT, name='Coder \U0001f469\u200d\U0001f4bb'), 'name', 'U+200D')
        document = changed(STEPS)
        document['variables'][0]['label'] = '\U0001f469\u200d\U0001f4bb'
        self.refused(document, 'variables.topic.label', 'U+200D')
        document = changed(STEPS)
        document['variables'][2]['choices'] = ['calm', '\U0001f469\u200d\U0001f4bb']
        self.refused(document, 'variables.tone.choices[2]', 'U+200D')


class NameTests(Fixture):
    def test_a_name_has_no_space_at_its_ends_and_is_composed(self):
        self.refused(changed(PROMPT, name='Daily '), 'name', 'begin or end with a space')
        self.refused(changed(PROMPT, name=' Daily'), 'name', 'begin or end with a space')
        decomposed = unicodedata.normalize('NFD', 'Café')
        self.assertNotEqual(decomposed, 'Café')
        self.refused(changed(PROMPT, name=decomposed), 'name', 'NFC')
        self.assertEqual(self.found(changed(PROMPT, name='Café')), [])

    def test_a_name_is_one_whatever_its_case(self):
        store = self.db.recipes
        made, _created = store.put(changed(PROMPT, name='Daily'))
        for name in ('daily', 'DAILY', 'Daily'):
            with self.subTest(name=name):
                self.assertEqual(store.named(name)['id'], made['id'])
        with self.assertRaises(NameTaken) as raised:
            store.put(changed(PROMPT, name='daily'))
        self.assertEqual((raised.exception.name, raised.exception.id), ('Daily', made['id']))
        # Its own name in another case is a rename.
        renamed, created = store.put(changed(PROMPT, name='daily'), made['id'])
        self.assertEqual((renamed['name'], created), ('daily', False))
        # The index holds even where the store's look is passed by.
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db._get_conn() as conn:
                conn.execute("INSERT INTO recipes VALUES ('x', 'DAILY', '{}', 1, 0, 0)")
        self.assertEqual([found['name'] for found in store.recipes()], ['daily'])


class PlacementTests(Fixture):
    def steps(self, args, variables=()):
        return {'format': 1, 'name': 'Placed', 'variables': [{'name': name, 'type': 'text'} for name in variables],
                'steps': [{'tool': 'kit_read', 'args': {'key': 'k'}}, {'tool': 'kit_take', 'args': args}]}

    def test_a_placeholder_does_not_stand_in_a_reference_inside_a_handle_or_in_a_key(self):
        self.refused(self.steps({'image': {'ref': '{{picture}}'}}, ['picture']), 'steps[2].args.image.ref',
                     'reference is written as it is')
        self.refused(self.steps({'prompt': '{{text#{{n}}}}'}, ['n']), 'steps[2].args.prompt', 'braces are opened')
        self.refused(self.steps({'prompt': '{{text#1.answers.{{q}}}}'}, ['q']), 'steps[2].args.prompt',
                     'braces are opened')
        self.refused(self.steps({'options': {'{{q}}': 'x'}}, ['q']), 'steps[2].args.options.{{q}}',
                     'a key is never filled', alone=False)

    def test_an_undeclared_variable_is_said_once_where_it_is_first_used(self):
        found = self.found(self.steps({'prompt': '{{a}} {{a}}', 'options': {'x': '{{a}}'}}))
        self.assertEqual(found, [{'field': 'steps[2].args.prompt',
                                  'message': 'steps[2].args.prompt: the variable a is used here and not declared.'}])


class HandleFillTests(unittest.TestCase):
    def resolver(self, texts):
        def handle(text):
            if text not in texts:
                raise LookupError(text)
            return texts[text]
        return handle

    def test_variables_and_handles_are_filled_in_one_pass(self):
        handle = self.resolver({'text#1': 'said {{secret}}', 'decision#2.answers.fit': 'yes {{text#1}}'})
        values = {'topic': 'see {{text#1}}', 'secret': 'hunter2', 'n': 3}
        self.assertEqual(recipe.fill('{{topic}} / {{ text#1 }} / {{decision#2.answers.fit}}', values, handle),
                         'see {{text#1}} / said {{secret}} / yes {{text#1}}')
        self.assertEqual(recipe.fill({'a': '{{text#1}}', 'n': '{{n}}', 'b': ['{{topic}}'],
                                      'r': {'ref': 'image#1'}}, values, handle),
                         {'a': 'said {{secret}}', 'n': 3, 'b': ['see {{text#1}}'], 'r': {'ref': 'image#1'}})
        # Without a resolver a handle is left as it is.
        self.assertEqual(recipe.fill('{{topic}} {{text#1}}', values), 'see {{text#1}} {{text#1}}')
        with self.assertRaises(LookupError):
            recipe.fill('{{text#9}}', values, handle)

    def test_a_whole_value_is_a_copy(self):
        given = {'path': '/tmp/x', 'bytes': [1, 2]}
        made = recipe.fill({'file': '{{photo}}'}, {'photo': given})
        self.assertEqual(made['file'], given)
        self.assertIsNot(made['file'], given)
        made['file']['bytes'].append(3)
        self.assertEqual(given['bytes'], [1, 2])

    def test_a_file_value_is_taken_and_none_is_not(self):
        document = {'format': 1, 'name': 'F', 'variables': [{'name': 'photo', 'type': 'file'}], 'prompt': '{{photo}}'}
        self.assertEqual(recipe.values(document, {'photo': {'name': 'a.png'}}), {'photo': {'name': 'a.png'}})
        with self.assertRaises(recipe.RecipeError):
            recipe.values(document, {'photo': None})


class StoreTests(Fixture):
    def test_a_recipe_is_put_read_listed_renamed_and_deleted(self):
        store = self.db.recipes
        made, created = store.put(STEPS, at=100.0)
        self.assertTrue(created)
        self.assertEqual((made['name'], made['document'], made['format'], made['created_at']),
                         ('Bedtime story', STEPS, 1, 100.0))
        self.assertEqual(store.get(made['id']), made)
        self.assertEqual(store.named('Bedtime story'), made)
        other, _created = store.put(PROMPT)
        self.assertEqual([found['name'] for found in store.recipes()], ['Bedtime story', 'Summarise a page'])
        renamed, created = store.put(changed(STEPS, name='a story'), made['id'], at=200.0)
        self.assertFalse(created)
        self.assertEqual((renamed['id'], renamed['name'], renamed['created_at'], renamed['updated_at']),
                         (made['id'], 'a story', 100.0, 200.0))
        self.assertIsNone(store.named('Bedtime story'))
        self.assertEqual([found['name'] for found in store.recipes()], ['a story', 'Summarise a page'])
        with self.assertRaises(NameTaken) as raised:
            store.put(changed(STEPS, name='Summarise a page'), made['id'])
        self.assertEqual((raised.exception.name, raised.exception.id), ('Summarise a page', other['id']))
        with self.assertRaises(NameTaken):
            store.put(PROMPT)
        with self.assertRaises(KeyError):
            store.put(changed(STEPS, name='Elsewhere'), 'gone')
        self.assertEqual(store.get(made['id'])['name'], 'a story')
        self.assertTrue(store.delete(made['id']))
        self.assertFalse(store.delete(made['id']))
        self.assertEqual([found['id'] for found in store.recipes()], [other['id']])


class MigrationTests(Fixture):
    def version(self, path):
        with sqlite3.connect(path) as conn:
            return conn.execute('PRAGMA user_version').fetchone()[0]

    def test_a_new_database_has_the_table_as_written(self):
        self.assertEqual(self.version(self.path), SCHEMA_VERSION)
        with self.db._get_conn() as conn:
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='recipes'").fetchone()[0]
            index = conn.execute("SELECT sql FROM sqlite_master WHERE name='recipes_folded_name'").fetchone()[0]
        self.assertEqual(' '.join(sql.split()), 'CREATE TABLE recipes( id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, '
                                                'document TEXT NOT NULL, format INTEGER NOT NULL, created_at REAL NOT '
                                                'NULL, updated_at REAL NOT NULL)')
        self.assertEqual(index, 'CREATE UNIQUE INDEX recipes_folded_name ON recipes(casefold(name))')

    def test_a_database_at_version_21_upgrades_and_keeps_its_data(self):
        self.db.close()
        for path in self.folder.glob('tureen.db*'):
            path.unlink()
        old = database_at(self.path, 21)
        old.hosts.add_host('a41d', 'Local', 'http://127.0.0.1:9', False)
        old.settings.set('limits.max_turns', 7, 'agent')
        old.settings.bind_role('orchestrator', 'a41d', 'one')
        old.runs.create_session('s1', 'agent', 'Kept', settings={'overrides': {'approval.read': 'always'}})
        with old._get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='recipes'").fetchone())
            # Over the columns each had then: a later version adds one to `hosts` (34).
            columns = {table: ', '.join(row[1] for row in conn.execute(f'PRAGMA table_info({table})'))
                       for table in ('hosts', 'settings', 'roles', 'sessions', 'allowed_models')}
            before = {table: conn.execute(f'SELECT {names} FROM {table} ORDER BY 1').fetchall()
                      for table, names in columns.items()}
            before = {table: [tuple(row) for row in rows] for table, rows in before.items()}
        old.close()
        self.assertEqual(self.version(self.path), 21)
        upgraded = self.open()
        self.assertIn(f'.pre-v{SCHEMA_VERSION}-', upgraded.backup_path)
        self.assertEqual((self.version(self.path), self.version(upgraded.backup_path), upgraded.upgraded_from),
                         (SCHEMA_VERSION, 21, 21))
        with upgraded._get_conn() as conn:
            after = {table: [tuple(row) for row in conn.execute(f'SELECT {names} FROM {table} ORDER BY 1')]
                     for table, names in columns.items()}
        # The agent session, which names no tools, is marked with Conductor's preset at version 37 (WP-270).
        index = columns['sessions'].split(', ').index('settings')
        (session,) = after['sessions']
        self.assertEqual(json.loads(session[index]), {'overrides': {'approval.read': 'always'},
                                                      'request': {'kind': 'agent', 'preset': 'conductor'}})
        after['sessions'] = [(*session[:index], before['sessions'][0][index], *session[index + 1:])]
        # The planner, a built-in role, is added unbound at version 40 (WP-289).
        planner, = [row for row in after['roles'] if row[0] == 'planner']
        self.assertEqual(planner[:5], ('planner', 'chat', None, None, 1))
        after['roles'] = [row for row in after['roles'] if row[0] != 'planner']
        self.assertEqual(after, before)
        self.assertEqual(upgraded.recipes.recipes(), [])
        made, _created = upgraded.recipes.put(STEPS)
        upgraded.close()
        again = self.open()
        self.assertIsNone(again.backup_path)
        self.assertEqual(again.recipes.get(made['id'])['document'], STEPS)


if __name__ == '__main__':
    unittest.main()
