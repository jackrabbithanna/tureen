"""A request refused as too long, as a person is told of it (`src.too_long`, WP-324): the limit the host's words name,
what a reply's end says of the context Tureen went by, and the lines of a command."""
import shlex
import unittest

from src import run_words, too_long
from src.context import ASSUMED, HOST, PERSON, REQUEST
from src.engine import events as ev
from src.providers.transport import STATUS, ProviderError, too_long as is_too_long
from src.settings_registry import CONTEXT_LEAST, CONTEXT_MOST

WORDS = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"


class NamedLimitTests(unittest.TestCase):
    def test_the_limit_each_wording_names_and_never_the_request_s_length(self):
        # The wordings of `test_agent_summary`'s table, each with the limit it carries.
        named = (
            ('openai', WORDS, 8192),
            ('openai', "This model's maximum context length is 8192 tokens. However, your messages resulted in 9013 "
                       'tokens. Please reduce the length of the messages.', 8192),
            ('openai_official', 'Your input exceeds the context window of this model. Please adjust your input and '
                                'try again.', None),
            ('openrouter', "This endpoint's maximum context length is 4096 tokens. However, you requested about 5210 "
                           'tokens (5110 of text input, 100 in the output). Please reduce the length of either one, or '
                           'use the "middle-out" transform to compress your prompt automatically.', 4096),
            ('vercel', 'prompt is too long: 210000 tokens > 200000 maximum', 200000),
            ('vercel', 'input length and `max_tokens` exceed context limit: 190000 + 20000 > 200000', 200000),
            ('openrouter', 'Prompt contains 40000 tokens and 0 draft tokens, too large for model with 32768 maximum '
                           'context length', 32768),
            ('lmstudio', 'Trying to keep the first 5120 tokens when context the overflows. However, the model is loaded '
                         'with context length of only 4096 tokens, which is not enough. Try to load the model with a '
                         'larger context length, or provide a shorter input', 4096),
            ('lmstudio', 'The number of tokens to keep from the initial prompt is greater than the context length. '
                         'Try to load the model with a larger context length, or provide a shorter input', None),
            ('inference_manager', 'the request exceeds the available context size, try increasing it', None),
            ('inference_manager', 'request (9013 tokens) exceeds the available context size (8192 tokens), try '
                                  'increasing it', 8192),
            ('ollama', 'the input length exceeds the context length', None),
            ('ollama', 'prompt too long; exceeded max context length by 1220 tokens', None),
            ('anthropic', 'prompt is too long: 2200057 tokens > 1000000 maximum', 1000000),
            ('gemini', 'The input token count exceeds the maximum number of tokens allowed (1048576).', 1048576),
            ('openrouter', 'The input token count (1100012) exceeds the maximum number of tokens allowed (1048576).',
             1048576),
            # Written with separators.
            ('openai', "This model's maximum context length is 8,192 tokens. However, you requested 9,000 tokens",
             8192),
            ('anthropic', 'prompt is too long: 2,200,057 tokens > 1,000,000 maximum', 1000000),
        )
        for kind, words, limit in named:
            with self.subTest(kind=kind, words=words):
                self.assertTrue(is_too_long(ProviderError(words, 400, STATUS), kind))
                self.assertEqual(too_long.named_limit(words), limit)

    def test_none_where_it_is_not_plain_or_no_size_a_person_may_give(self):
        said = 'maximum context length is {0} tokens'.format
        self.assertEqual(too_long.named_limit(said(CONTEXT_LEAST)), CONTEXT_LEAST)
        self.assertEqual(too_long.named_limit(said(CONTEXT_MOST)), CONTEXT_MOST)
        for words in (said(CONTEXT_LEAST - 1), said(CONTEXT_MOST + 1), said('9' * 5000), said('8k'), said('8.5'),
                      said('8192.5'), said('128.000'), said('81,92'), said('1,0000'), said('-8192'),
                      said(8192) + '; ' + said(4096),  # two limits
                      'You requested 9000 tokens.', 'Limit 10000 tokens per minute', '', None, 8192):
            with self.subTest(words=str(words)[:60]):
                self.assertIsNone(too_long.named_limit(words))
        self.assertEqual(too_long.named_limit(said(8192) + '; ' + said(8192)), 8192)  # the same, said twice


class RefusalTests(unittest.TestCase):
    TARGET = {'hostId': 'h', 'model': 'm', 'hostName': 'Local'}

    def end(self, limit=None, source=None, **more):
        """An agent's reply's end, refused."""
        figures = {'tokens': 9000, **({'limit': limit} if limit else {}), **({'source': source} if source else {})}
        return {'status': 'failed', 'tooLong': True, 'error': WORDS, 'context': figures, **more}

    def test_a_line_for_each_source(self):
        for source, line in (
                (HOST, 'Tureen went by a context of 65536 tokens, which the host reports.'),
                (PERSON, 'Tureen went by a context of 65536 tokens, which you gave this model.'),
                (REQUEST, 'Tureen went by a context of 65536 tokens, which this request’s options name.'),
                (ASSUMED, 'Tureen went by a context of 65536 tokens, which is assumed: the host does not say.'),
                (None, 'Tureen went by a context of 65536 tokens.')):
            chat = {'tooLong': True, 'error': WORDS,
                    'contextEstimate': {'explicit_context': 65536, **({'context_source': source} if source else {})}}
            for end in (self.end(65536, source), chat):
                with self.subTest(source=source, end=sorted(end)):
                    self.assertEqual(too_long.size_words(too_long.refusal(end)), line)
        for end in (self.end(), {'tooLong': True}, {'tooLong': True, 'contextEstimate': {'explicit_context': None}}):
            self.assertEqual(too_long.size_words(too_long.refusal(end)), 'Tureen does not know this model’s context.')

    def test_the_size_offered_is_the_one_named_unless_the_person_gave_it(self):
        self.assertEqual(too_long.refusal(self.end(128000, ASSUMED)).offered, 8192)
        self.assertEqual(too_long.refusal(self.end(8192, HOST)).offered, 8192)
        self.assertEqual(too_long.refusal(self.end(16384, PERSON)).offered, 8192)
        self.assertIsNone(too_long.refusal(self.end(8192, PERSON)).offered)
        self.assertIsNone(too_long.refusal(self.end(128000, ASSUMED, error='exceeds the context window')).offered)

    def test_a_reply_that_did_not_end_so_has_none(self):
        for ours in ({}, None, {'status': 'failed', 'error': WORDS}, {'tooLong': None, 'context': {}}):
            self.assertIsNone(too_long.refusal(ours))

    def test_what_the_end_says_was_asked_wins_over_the_target_and_a_malformed_one_falls_back(self):
        def asked(**more):
            found = too_long.refusal(self.end(**more), self.TARGET)
            return found.host_id, found.model
        self.assertEqual(asked(refusedBy={'hostId': 'h9', 'model': 'role'}), ('h9', 'role'))
        for malformed in (None, 'h9', {}, {'hostId': 'h9'}, {'hostId': 'h9', 'model': ''}, {'hostId': 9, 'model': 'role'}):
            with self.subTest(malformed=malformed):
                self.assertEqual(asked(refusedBy=malformed), ('h', 'm'))

    def test_the_words_are_cut(self):
        self.assertEqual(too_long.cut_words('x' * 500), 'x' * 500)
        self.assertEqual(too_long.cut_words('x' * 501), 'x' * 500 + '…')

    def test_the_command_is_one_a_shell_takes(self):
        refused = too_long.refusal(self.end(128000, ASSUMED), dict(self.TARGET, model="it's a model"))
        line = too_long.command_words(refused, 'My Host')
        lead = 'Set the model’s context size with: '
        self.assertTrue(line.startswith(lead))
        self.assertEqual(shlex.split(line[len(lead):]), ['tureen', 'settings', 'model', '--host', 'My Host', '--model',
                                                         "it's a model", '--context-size', '8192'])
        plain = too_long.refusal(self.end(128000, ASSUMED, error='too long'), self.TARGET)
        self.assertEqual(too_long.command_words(plain, 'Local'),
                         lead + 'tureen settings model --host Local --model m --context-size N')

    def test_a_reply_s_host_and_model_are_its_own(self):
        def message(uid, owner=None, refused=True):
            return {'id': uid, 'kind': 'message', 'children': [], 'fields': {
                'role': 'assistant', 'owner': owner, 'metadata': {ev.TUREEN: self.end() if refused else {}}}}
        own = {'hostId': 'h2', 'model': 'child'}
        planner = {'id': 'c', 'kind': 'custom', 'children': [], 'fields': {
            'name': ev.STRETCH_MODEL, 'value': {'hostId': 'h3', 'model': 'planner', 'why': 'planning'}}}
        child = {'id': 's', 'kind': 'subagent', 'children': [message('two', 'agent-1')], 'fields': {
            'subagentRunId': 'agent-1', 'metadata': {ev.TUREEN: {'agent': {'name': 'Reader', 'target': own}}}}}
        run = {'id': 'r', 'kind': 'run', 'fields': {'request': {'target': self.TARGET}},
               'children': [message('one'), planner, message('three'), child]}

        def asked(node):
            found = run_words.refusal_of(run, node)
            return found.host_id, found.model
        self.assertEqual(asked(run['children'][0]), ('h', 'm'))
        self.assertEqual(asked(run['children'][2]), ('h3', 'planner'))
        self.assertEqual(asked(child['children'][0]), ('h2', 'child'))
        self.assertEqual(run_words.last_refusal(run).model, 'planner')  # a sub-agent's is not the run's
        run['children'].append(message('four', refused=False))
        self.assertIsNone(run_words.last_refusal(run))


if __name__ == '__main__':
    unittest.main()
