"""An approval that carries boxes (step 13, WP-312), in both forms of the engine: `boxes` beside its options, `ticked` in
its answer. First, that one without boxes is what it was before there were any, member for member."""
from unittest.mock import patch

import engine_modes
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.tools.types import Preview, ToolResult
from test_engine import EngineCase, answer
from test_tool_executor import TUREEN, ExecutorCase, call

NETWORK_CALL = {'url': 'https://example.org/'}


class OrdinaryTests(ExecutorCase):
    def test_an_approval_without_boxes_is_member_for_member_what_it_was(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n1')]), state=rec.AUTH_REQUIRED)
        (item,) = self.asked(task_id)
        call_id = self.rounds[0].waiting[0].call_id
        self.assertEqual({key: value for key, value in item.items() if key not in ('id', 'expiresAt')}, {
            'reason': 'tureen:approval', 'message': 'Allow Fetch to run?', 'toolCallId': call_id,
            'responseSchema': {'type': 'object', 'required': ['optionId'], 'properties': {
                'optionId': {'enum': ['allow_once', 'allow_run', 'allow_always', 'reject_once', 'reject_always']},
                'message': {'type': 'string'}}},
            'metadata': {TUREEN: {
                'asker': 'executor', 'tool': 'kit_network', 'alwaysAsk': False, 'source': 'kit', 'risk': 'network',
                'options': [{'optionId': 'allow_once', 'name': 'Allow Once', 'kind': 'allow_once'},
                            {'optionId': 'allow_run', 'name': 'Allow for This Run', 'kind': 'allow_always'},
                            {'optionId': 'allow_always', 'name': 'Always Allow', 'kind': 'allow_always'},
                            {'optionId': 'reject_once', 'name': 'No', 'kind': 'reject_once'},
                            {'optionId': 'reject_always', 'name': 'Never Allow', 'kind': 'reject_always'}]}}})
        self.assertEqual(sorted(item), ['expiresAt', 'id', 'message', 'metadata', 'reason', 'responseSchema', 'toolCallId'])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)


class BoxedTests(ExecutorCase):
    BOXES = ({'id': 'copy', 'label': 'Keep a copy', 'detail': 'Beside it.'}, {'id': 'tell', 'label': 'Tell me', 'detail': ''})

    def waiting(self):
        tool = self.kit['kit_network']
        self.ticked: list = []

        def run(args, ctx, _cancel):
            self.ticked.append(ctx.ticked)
            return ToolResult(summary='Ran')
        for owner, name, value in ((type(tool), 'preview', lambda *_given: Preview({}, message='Allow it, then?', boxes=self.BOXES)),
                                   (tool, 'run', run)):
            named = patch.object(owner, name, value)
            named.start()
            self.addCleanup(named.stop)
        return self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n1')]), state=rec.AUTH_REQUIRED)

    def give(self, task_id, payload):
        (item,) = self.asked(task_id)
        return self.engine.send(answer(task_id, [ev.resume_entry(item['id'], payload=payload)]))

    def test_the_question_carries_them_and_the_tool_is_told_which_were_ticked(self):
        task_id = self.waiting()
        (item,) = self.asked(task_id)
        self.assertEqual((item['message'], item['metadata'][TUREEN]['boxes']), ('Allow it, then?', list(self.BOXES)))
        self.assertEqual(item['responseSchema'], {'type': 'object', 'required': ['optionId'], 'properties': {
            'optionId': {'enum': ['allow_once', 'allow_run', 'allow_always', 'reject_once', 'reject_always']},
            'message': {'type': 'string'},
            'ticked': {'type': 'array', 'items': {'enum': ['copy', 'tell']}, 'uniqueItems': True}}})
        for ticked in (['other'], ['copy', 'copy'], 'copy'):
            with self.subTest(ticked=ticked), self.assertRaises(InvalidParamsError):
                self.give(task_id, {'optionId': 'allow_once', 'ticked': ticked})
        self.assertEqual(self.ticked, [])
        self.give(task_id, {'optionId': 'allow_once', 'ticked': ['tell']})
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.ticked, [('tell',)])

    def test_an_answer_that_says_none_ticked_none(self):
        task_id = self.waiting()
        self.give(task_id, {'optionId': 'allow_once'})
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.ticked, [()])

    def test_ticked_of_an_approval_without_boxes_is_refused_and_the_question_waits(self):
        task_id = self.run_script(self.asking_script([call('kit_network', NETWORK_CALL, 'n1')]), state=rec.AUTH_REQUIRED)
        with self.assertRaises(InvalidParamsError):
            self.give(task_id, {'optionId': 'allow_once', 'ticked': []})
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)


engine_modes.over_socket(globals(), EngineCase, {})


if __name__ == '__main__':
    import unittest
    unittest.main()
