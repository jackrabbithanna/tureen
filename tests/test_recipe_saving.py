"""A finished run saved as a recipe's steps, and a task as a prompt (`agent.saving`): what a call stored and how its
handles are numbered again as the player numbers them, what cannot be saved and why, variables made of arguments,
the placeholders a model wrote, and a number as a person writes it. Headless."""
import unittest

from src.agent import recipe as recipes
from src.agent.saving import (Call, kind_of, made_by, name_for, placeholders, prompt_document, read_number,
                              steps_document, takes_role)
from src.tools.types import NOTIFY, ROLE

URL = 'tureen:artifact/'


def stored(*handles, named=None):
    """A call's result's metadata: it stored one artifact for each of `handles`, the first named as its `artifact`
    (or `named`, which it did not store)."""
    ours = {'artifactUrls': [URL + str(index) for index, _handle in enumerate(handles)]} if handles else {}
    if named is not None:
        ours.update(artifact=named, artifactUrl=URL + 'named')
    elif handles:
        ours.update(artifact=handles[0], artifactUrl=URL + '0')
    return ours


def call(tool, arguments, ours=None, role=False):
    made, count = made_by(ours or {})
    return Call(tool, tool.title(), arguments, made, count, role)


def steps(calls, marks=None):
    return steps_document('Saved', '', calls, marks or {})


class MadeByTests(unittest.TestCase):
    def test_a_call_that_only_names_an_artifact_stored_nothing(self):
        self.assertEqual(made_by(stored(named='image#1')), ((), 0))
        self.assertEqual(made_by(stored('text#4')), (('text#4',), 1))

    def test_several_results_are_known_by_the_images_a_result_names_in_order(self):
        ours = {'artifactUrls': [URL + 'a', URL + 'b'], 'structured': {'images': ['image#3', 'image#4']},
                'artifact': 'image#3', 'artifactUrl': URL + 'a'}
        self.assertEqual(made_by(ours), (('image#3', 'image#4'), 2))

    def test_results_not_all_known_count_all_and_know_the_first(self):
        ours = {'artifactUrls': [URL + 'a', URL + 'b'], 'artifact': 'text#2', 'artifactUrl': URL + 'a'}
        self.assertEqual(made_by(ours), (('text#2',), 2))
        ours = {'artifactUrls': [URL + 'a', URL + 'b'], 'artifact': 'text#2', 'artifactUrl': URL + 'b'}
        self.assertEqual(made_by(ours), ((), 2))  # the first is not known, so none after it can be numbered

    def test_takes_role_is_tureens_role_argument_only(self):
        self.assertTrue(takes_role({'type': 'object', 'properties': {'role': dict(ROLE)}}))
        self.assertFalse(takes_role({'type': 'object', 'properties': {'role': {'type': 'string'}}}))
        self.assertFalse(takes_role(None))


class StepsTests(unittest.TestCase):
    def test_handles_are_numbered_as_the_kept_steps_stored_them(self):
        made = steps([
            call('keep', {'text': 'a'}, stored('text#3')),
            call('keep', {'text': 'b'}, stored('text#5')),
            call('take', {'first': {'ref': 'text#3'}, 'second': 'Read {{text#5.answers.fit}} and {{ text#3 }}.'})])
        self.assertIsNone(made.unsaved)
        self.assertEqual(made.document['steps'][2]['args'], {
            'first': {'ref': 'text#1'}, 'second': 'Read {{text#2.answers.fit}} and {{ text#1 }}.'})

    def test_a_naming_only_step_between_two_storing_ones_counts_nothing(self):
        made = steps([call('keep', {'text': 'a'}, stored('text#3')),
                      call('view', {'image': 'x'}, stored(named='text#3')),
                      call('keep', {'text': 'b'}, stored('text#4')),
                      call('take', {'a': {'ref': 'text#4'}})])
        self.assertIsNone(made.unsaved)
        self.assertEqual(made.document['steps'][3]['args'], {'a': {'ref': 'text#2'}})

    def test_a_handle_of_a_call_not_kept_cannot_be_saved_unless_made_a_variable(self):
        # text#1 was stored by a call that failed, or by an earlier run: no kept step made it.
        calls = [call('keep', {'text': 'a'}, stored('text#2')), call('take', {'image': {'ref': 'text#1'}})]
        made = steps(calls)
        self.assertIsNone(made.document)
        self.assertEqual(made.unsaved.words, 'Step 2 (Take) uses text#1, which no saved step made: the result of a '
                                             'call that is not kept, or of an earlier run. These steps cannot be '
                                             'saved as a recipe.')
        made = steps(calls, {(1, 'image'): {'name': 'picture', 'label': 'Picture'}})
        self.assertEqual(made.document['variables'], [{'name': 'picture', 'type': 'file', 'label': 'Picture'}])
        self.assertEqual(made.document['steps'][1]['args'], {'image': '{{picture}}'})

    def test_results_after_one_not_all_known_cannot_be_numbered(self):
        unknown = {'artifactUrls': [URL + 'a', URL + 'b'], 'artifact': 'text#1', 'artifactUrl': URL + 'a'}
        calls = [call('keep', {'text': 'a'}, unknown), call('keep', {'text': 'b'}, stored('text#3')),
                 call('take', {'first': {'ref': 'text#1'}})]
        self.assertIsNone(steps(calls).unsaved)  # text#1 came before the unknown one: still text#1
        calls[2] = call('take', {'later': {'ref': 'text#3'}})
        self.assertEqual(steps(calls).unsaved.words, 'Step 3 (Take) uses text#3, but step 1 (Keep) stored results '
                                                     'whose handles are not known, so a recipe could not number it. '
                                                     'These steps cannot be saved as a recipe.')

    def test_a_kept_form_is_text_the_step_sends_and_is_not_numbered_again(self):
        calls = [call('keep', {'text': 'a'}, stored('text#3')),
                 call('take', {'a': '{{=text#3}} {{text#3}}', 'b': ['{{==text#9.x}}'], 'c': 'So: {{=text#9}}'})]
        made = steps(calls)
        self.assertIsNone(made.unsaved)
        self.assertEqual(made.document['steps'][1]['args'],
                         {'a': '{{=text#3}} {{text#1}}', 'b': ['{{==text#9.x}}'], 'c': 'So: {{=text#9}}'})
        # Made a variable, its value is what was sent: a variable's value is not read again.
        self.assertEqual((kind_of('So: {{=text#9}}'), kind_of('{{=text#3}} {{text#3}}')), ('text', None))
        made = steps(calls, {(1, 'c'): {'name': 'c', 'label': 'C'}})
        self.assertEqual(made.document['variables'][0]['default'], 'So: {{text#9}}')

    def test_the_braces_of_a_tool_that_took_them_as_written_are_kept(self):
        made = steps([call(NOTIFY, {'message': '{{text#9}} {{=text#9}}', 'title': '{{=text#1}}'})],
                     {(0, 'title'): {'name': 'title', 'label': 'Title'}})
        self.assertIsNone(made.unsaved)
        args = made.document['steps'][0]['args']
        self.assertEqual(args, {'message': '{{=text#9}} {{==text#9}}', 'title': '{{title}}'})
        self.assertEqual(recipes.fill(args, {'title': made.document['variables'][0]['default']}, self.fail),
                         {'message': '{{text#9}} {{=text#9}}', 'title': '{{=text#1}}'})

    def test_a_placeholder_a_model_wrote_must_be_made_a_variable(self):
        calls = [call('write', {'prompt': 'Fill {{ name }} in', 'n': 3})]
        made = steps(calls)
        self.assertIsNone(made.document)
        self.assertEqual(made.unsaved.words, 'Step 1 (Write): the argument prompt holds {{ name }} as it was written, '
                                             'which a recipe would read as a variable. Make the argument a variable, '
                                             'or these steps cannot be saved as a recipe.')
        made = steps(calls, {(0, 'prompt'): {'name': 'name', 'label': 'Prompt'}})
        self.assertEqual(made.document['variables'], [
            {'name': 'name', 'type': 'text', 'label': 'Prompt', 'default': 'Fill {{ name }} in'}])
        self.assertEqual(recipes.fill(made.document['steps'][0]['args'], {'name': 'Fill {{ name }} in'}),
                         {'prompt': 'Fill {{ name }} in', 'n': 3})
        # A handle is no placeholder; one nested deep is found.
        self.assertIsNone(steps([call('keep', {'text': 'x'}, stored('text#1')),
                                 call('write', {'prompt': 'Use {{text#1}}'})]).unsaved)
        self.assertIsNotNone(steps([call('write', {'options': {'deep': ['{{x}}']}})]).unsaved)

    def test_a_role_names_a_role_only_for_tureens_tools(self):
        made = steps([call('generate', {'role': 'writer'}, role=True), call('other', {'role': 'judge'})])
        self.assertEqual(made.document['roles'], {'writer': None})
        self.assertEqual(made.document['steps'][1]['args'], {'role': 'judge'})

    def test_variables_keep_their_types_and_defaults(self):
        made = steps([call('priced', {'cost': 0.25, 'count': 3, 'paid': False, 'say': 'hi'})],
                     {(0, key): {'name': key, 'label': ''} for key in ('cost', 'count', 'paid', 'say')})
        self.assertEqual([(v['type'], v['default']) for v in made.document['variables']],
                         [('number', 0.25), ('number', 3), ('yes_no', False), ('text', 'hi')])
        self.assertEqual(made.document['variables'][0]['label'], 'Cost')


class PiecesTests(unittest.TestCase):
    def test_kind_of_tells_yes_or_no_from_a_number(self):
        self.assertEqual([kind_of(value) for value in (True, 0, 1.5, 'x', {'ref': 'image#1'}, [1], None,
                                                       float('inf'), 'a {{text#1}}')],
                         ['yes_no', 'number', 'number', 'text', 'file', None, None, None, None])

    def test_name_for_avoids_names_taken(self):
        self.assertEqual(name_for('max-words', set()), 'max_words')
        self.assertEqual(name_for('prompt', {'prompt', 'prompt_2'}), 'prompt_3')
        self.assertEqual(name_for('2nd', set()), '_2nd')
        self.assertEqual(name_for('', set()), 'value')

    def test_read_number(self):
        self.assertEqual([read_number(text) for text in ('', '  ', '3', '-4', '0.75', '1e3', '.5')],
                         [None, None, 3, -4, 0.75, 1000.0, 0.5])
        self.assertIs(type(read_number('12')), int)
        for text in ('1_000', 'many', 'inf', 'nan', '1e999', '0x10', '1.2.3'):
            with self.assertRaises(ValueError, msg=text):
                read_number(text)

    def test_placeholders_and_a_prompt_document(self):
        self.assertEqual(placeholders('About {{topic}} and {{ topic }}', 'In {{tone}}.'), ['topic', 'tone'])
        document = prompt_document('Writer', '', 'About {{topic}}.', 'Be {{tone}}.', ['kit_wait'],
                                   {'limits.max_turns': 1}, None, ['writer'],
                                   {'topic': {'label': 'Topic', 'type': 'text', 'default': 'tea'}})
        self.assertEqual(document['variables'], [{'name': 'topic', 'type': 'text', 'label': 'Topic', 'default': 'tea'},
                                                 {'name': 'tone', 'type': 'text'}])
        self.assertEqual((document['roles'], document['tools'], document['system']),
                         ({'writer': None}, ['kit_wait'], 'Be {{tone}}.'))
        self.assertNotIn('preset', document)

    def test_the_skills_of_its_run_are_named_after_its_tools_and_none_writes_no_field(self):
        document = prompt_document('Sums', '', 'Do sums.', tools=['read'], skills=['sums', 'tidy'])
        self.assertEqual(document['skills'], ['sums', 'tidy'])
        self.assertEqual(recipes.check(document), [])
        self.assertNotIn('skills', prompt_document('Sums', '', 'Do sums.', skills=()))

    def test_a_task_in_a_folder_is_a_recipe_that_works_in_one_and_its_folder_is_not_saved(self):
        """WP-230, WP-270: no preset written; the tools for files and commands it names make it work in a folder; no
        field holds a folder."""
        document = prompt_document('Tidy', '', 'Tidy the notes.', tools=['read', 'edit'])
        self.assertEqual(document,
                         {'format': 1, 'name': 'Tidy', 'tools': ['read', 'edit'], 'prompt': 'Tidy the notes.'})
        self.assertTrue(recipes.works_in_folder(document))
        self.assertNotIn('preset', prompt_document('Tidy', '', 'Tidy the notes.'))
        self.assertEqual(recipes.check(document), [])


if __name__ == '__main__':
    unittest.main()
