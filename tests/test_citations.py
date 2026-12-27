"""What a reply cites (WP-351): what Anthropic's type is sent for it and reads of it, what the engine keeps on the reply's
end, and the numbered marks and lists the window, an export and `tureen history` are given. No GTK."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import store_reads
from pdf_kit import TWO_PAGES, encoded, pdf
from src import chat_run, citations
from src.agent.request import send_params as agent_params
from src.citations import CITATIONS, DROPPED, Citable, marks, numbered
from src.cli.history import Shown
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.export import export_markdown
from src.knowledge import CITED_INSTRUCTIONS, SOURCE_INSTRUCTIONS, augmented_messages
from src.providers import PROVIDERS, anthropic
from src.providers.anthropic import CACHED, CACHED_HOUR, AnthropicProvider, describe, messages_body
from src.providers.base import documents_of, passages_of
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from test_agent_loop import AgentCase
from test_anthropic import BY_ID, HAIKU, TOOLS, USER, Loopback, block, delta, end, start, stop
from test_chat_run import KNOWLEDGE, SCHEMA, LoopCase, answering, done, piece

ON = {'enabled': True}
NAME = 'birds.pdf'
HITS = [dict(title='Kettles', text='A kettle holds 3 litres.', id='a', score=0.9, pages=[]),
        dict(title='Herons', text='The heron is grey.', id='b', score=0.8, pages=[],
             web_source={'final_url': 'https://example.org/heron', 'fetched_at': 0})]
FOUND = dict(query='Which?', hits=HITS, config=dict(KNOWLEDGE), host='Local', collections=[])
NO_CITING = dict(BY_ID[HAIKU], capabilities=dict(BY_ID[HAIKU]['capabilities'], citations={'supported': False}))


def page(first, after, words='The heron is grey.', document=0):
    return {'type': 'page_location', 'cited_text': words, 'document_index': document, 'document_title': None,
            'start_page_number': first, 'end_page_number': after}


def passage(index, words='A kettle holds 3 litres.'):
    return {'type': 'search_result_location', 'cited_text': words, 'search_result_index': index, 'source': 'S1',
            'title': 'Kettles', 'start_block_index': 0, 'end_block_index': 1}


def spoken(*pieces, first=0):
    """The stream of a text in blocks as measured: each its words, cited or not, in a block of its own."""
    lines = []
    for index, (words, *cited) in enumerate(pieces, first):
        lines += [block(index, type='text', text='', **({'citations': []} if cited else {})),
                  *[delta(index, type='citations_delta', citation=each) for each in cited],
                  *[delta(index, type='text_delta', text=part) for part in (words[:3], words[3:]) if part], stop(index)]
    return lines


def reply(*pieces):
    return [start(), *spoken(*pieces), *end()]


def user(text='Q', *documents, **more):
    return dict({'role': 'user', 'content': text}, **({'documents': list(documents)} if documents else {}), **more)


def held(data='AAAA'):
    return {'data': data, 'pages': 1}


def blocks(body):
    return [part for message in body['messages'] if isinstance(message['content'], list) for part in message['content']]


def kinds(body, *names):
    return [part for part in blocks(body) if part['type'] in names]


class SentTests(unittest.TestCase):
    def body(self, messages, entry=BY_ID[HAIKU], **kwargs):
        return messages_body(HAIKU, entry, messages, **kwargs)[0]

    def test_every_document_asks_or_none_does(self):
        asked = [user('One', held('A')), {'role': 'assistant', 'content': 'Yes.'}, user('Two', held('B'), held('C'))]
        sent = kinds(self.body(asked), 'document')
        self.assertEqual([part['source']['data'] for part in sent], ['A', 'B', 'C'])
        self.assertEqual([part['citations'] for part in sent], [ON] * 3)
        self.assertFalse(any('title' in part or 'context' in part for part in sent))
        for entry, more in ((NO_CITING, {}), ({}, {}), (BY_ID[HAIKU], {'format': SCHEMA}), (None, {})):
            with self.subTest(more=more):
                plain = self.body(asked, entry or {'id': HAIKU}, **more)
                self.assertNotIn('citations', json.dumps(plain))
        # Beside it a request is what it was, and one with no document the same bytes.
        with_it, without = self.body(asked), self.body(asked, NO_CITING)
        for part in kinds(with_it, 'document'):
            del part['citations']
        self.assertEqual(json.dumps(with_it), json.dumps(without))
        self.assertEqual(json.dumps(self.body(USER)), json.dumps(self.body(USER, NO_CITING)))

    def test_passages_go_as_blocks_after_the_documents_and_before_the_text(self):
        given = augmented_messages([user('Which?', held())], FOUND, apart=True)
        body = self.body(given)
        self.assertEqual([part['type'] for part in blocks(body)], ['document', 'search_result', 'search_result', 'text'])
        first, second = kinds(body, 'search_result')
        self.assertEqual(first, {'type': 'search_result', 'source': 'S1', 'title': 'Kettles', 'citations': ON,
                                 'content': [{'type': 'text', 'text': 'A kettle holds 3 litres.'}]})
        self.assertEqual((second['source'], second['title']), ('https://example.org/heron', 'Herons'))
        self.assertEqual(blocks(body)[-1]['text'], 'Which?')
        self.assertIn(CITED_INSTRUCTIONS, json.dumps(body['system']))
        self.assertNotIn('[S1]', json.dumps(body))
        self.assertNotIn('reference_passages', json.dumps(body))

    def test_an_image_with_no_words_is_a_passage_that_is_not_empty(self):
        hits = [dict(title='A heron', text='', media={'document_id': 'd'}), dict(title='', text='Words.'),
                dict(title='Kept', text='  ')]
        given = augmented_messages([user()], {'hits': hits}, apart=True)
        self.assertEqual(given[-1]['passages'], [
            {'source': 'S1', 'title': 'A heron', 'text': 'Image: A heron'},
            {'source': 'S2', 'title': 'S2', 'text': 'Words.'}, {'source': 'S3', 'title': 'Kept', 'text': 'Kept'}])

    def test_the_marker_is_on_the_last_block_five_minutes_or_an_hour_alike(self):
        whole = user('Which?', held(), passages=augmented_messages([user()], FOUND, apart=True)[-1]['passages'])
        alone, sourced = user('', held()), user('', passages=whole['passages'])
        for hour, marker in ((False, CACHED), (True, CACHED_HOUR)):
            for message, last in ((whole, 'text'), (alone, 'document'), (sourced, 'search_result')):
                with self.subTest(hour=hour, last=last):
                    body = self.body([{'role': 'system', 'content': 'Be brief.'}, message], tools=TOOLS, hour=hour)
                    self.assertEqual([part['type'] for part in blocks(body) if 'cache_control' in part], [last])
                    self.assertEqual(blocks(body)[-1]['cache_control'], marker)
                    self.assertEqual(json.dumps(body).count('"cache_control"'), 2)
                    self.assertEqual(json.dumps(body).count(json.dumps(marker)), 2)
                    self.assertTrue(all(part['citations'] == ON for part in kinds(body, 'document', 'search_result')))

    def test_one_order_counts_the_documents_and_the_passages_of_a_request(self):
        messages = [{'role': 'system', 'content': 'x'}, user('1', held('A'), held('B')),
                    {'role': 'assistant', 'content': 'y'}, user('2', held('C'), passages=[{'source': 'S1'}])]
        self.assertEqual([each['data'] for each in documents_of(messages)], ['A', 'B', 'C'])
        self.assertEqual(passages_of(messages), [{'source': 'S1'}])

    def test_the_type_alone_says_so_and_only_for_a_model_whose_entry_does(self):
        self.assertEqual([kind for kind, cls in PROVIDERS.items() if cls.capabilities.citations], ['anthropic'])
        provider = AnthropicProvider(anthropic.URL)
        self.assertTrue(chat_run.cites(provider, describe(BY_ID[HAIKU])))
        for details in (describe(NO_CITING), describe({'id': 'claude-new'}), None):
            self.assertFalse(chat_run.cites(provider, details))


class ReadTests(Loopback):
    def read(self, *streams, **kwargs):
        self.server.replies = [(200, lines) for lines in streams]
        chunks = self.chat(**kwargs)
        return ''.join(chunk['message']['content'] for chunk in chunks), chunks[-1]['message']

    def test_each_citation_has_the_place_of_its_words_and_what_it_names(self):
        said, last = self.read(reply(
            ('It says ', ), ('the heron is grey', page(1, 2), page(1, 3, 'More.', 1)), (' and ', ),
            ('it holds 3 litres', passage(1)), ('.', {'type': 'char_location', 'cited_text': 'c', 'document_index': 2,
                                                    'start_char_index': 4, 'end_char_index': 9})))
        self.assertEqual(said, 'It says the heron is grey and it holds 3 litres.')
        self.assertEqual(last['citations'], [
            {'quoted': 'The heron is grey.', 'document': 0, 'pages': [1, 1], 'start': 8, 'end': 25},
            {'quoted': 'More.', 'document': 1, 'pages': [1, 2], 'start': 8, 'end': 25},
            {'quoted': 'A kettle holds 3 litres.', 'passage': 1, 'start': 30, 'end': 47},
            {'quoted': 'c', 'document': 2, 'characters': [4, 9], 'start': 47, 'end': 48}])

    def test_a_web_search_s_stay_as_they_were_and_another_type_is_left_out(self):
        web = {'type': 'web_search_result_location', 'cited_text': 'w', 'url': 'https://a.example', 'title': 'A',
               'encrypted_index': 'e'}
        _said, last = self.read(reply(('Seen.', web, {'type': 'content_block_location', 'document_index': 0},
                                       {'type': ['odd'], 'document_index': 0}, dict(page(1, 2), document_index='0'))))
        self.assertEqual(last['sources'], [{'url': 'https://a.example', 'title': 'A'}])
        self.assertNotIn('citations', last)

    def test_places_go_on_across_a_pause(self):
        first = [start(), *spoken(('Looking. ',)), *end('pause_turn')]
        said, last = self.read(first, reply(('Grey', page(1, 2))))
        self.assertEqual(said, 'Looking. Grey')
        self.assertEqual([(each['start'], each['end']) for each in last['citations']], [(9, 13)])

    def test_places_count_what_came_before_another_model_took_over(self):
        lines = [start(), *spoken(('Grey', page(1, 2))),
                 block(1, type='fallback', **{'from': {'model': 'claude-opus-5-5'}, 'to': {'model': 'claude-opus-5'}}), stop(1),
                 *spoken((', yes', page(2, 3)), first=2), *end()]
        said, last = self.read(lines, fallback=True)
        self.assertEqual(said, 'Grey, yes')
        self.assertEqual([(each['start'], each['end'], each['pages']) for each in last['citations']],
                         [(0, 4, [1, 1]), (4, 9, [2, 2])])


class RecordTests(unittest.TestCase):
    def made(self, *given, text='Grey, and 3 litres.', documents=('a1', 'a2'), passages=(citations.passage(2, HITS[1]),)):
        return citations.record(list(given), Citable(list(documents), list(passages)),
                                lambda ids: {'a2': NAME} if 'a2' in ids else {}, text)

    def test_an_entry_says_what_it_cites(self):
        made = self.made({'start': 6, 'end': 10, 'quoted': 'k', 'passage': 0},
                         {'start': 0, 'end': 4, 'quoted': 'h', 'document': 1, 'pages': [2, 3]},
                         {'start': 0, 'end': 4, 'quoted': 'c', 'document': 0, 'characters': [0, 7]})
        self.assertEqual(made, {CITATIONS: [
            {'start': 0, 'end': 4, 'text': 'h', 'artifact': 'a2', 'pages': [2, 3], 'name': NAME},
            {'start': 0, 'end': 4, 'text': 'c', 'artifact': 'a1', 'characters': [0, 7]},
            {'start': 6, 'end': 10, 'text': 'k', 'passage': 2, 'title': 'Herons', 'url': 'https://example.org/heron'}],
            DROPPED: None})

    def test_what_names_nothing_or_stands_nowhere_is_left_out(self):
        good = {'start': 0, 'end': 4, 'quoted': 'q', 'document': 0}
        for bad in ({'document': 2}, {'document': -1}, {'document': True}, {'document': None}, {'start': 5}, {'end': 99},
                    {'start': -1}, {'end': 0}, {'end': '4'}, {'quoted': None}):
            with self.subTest(bad=bad):
                self.assertEqual(self.made(dict(good, **bad)), {CITATIONS: None, DROPPED: None})
        self.assertEqual(self.made(dict(good, document=None, passage=1)), {CITATIONS: None, DROPPED: None})
        for odd in (None, {}, 'x', ['x', None]):
            self.assertIsNone(citations.record(odd, Citable(['a']), lambda ids: {}, 'text')[CITATIONS])

    def test_the_words_the_number_and_the_whole_are_held_to_a_most(self):
        def many(count, size):
            return self.made(*[{'start': 0, 'end': 4, 'quoted': 'é' * size, 'document': 0} for _ in range(count)])
        cut, = many(1, citations.QUOTE_MOST + 1)[CITATIONS]
        self.assertEqual((len(cut['text']), cut['cut']), (citations.QUOTE_MOST, True))
        self.assertNotIn('cut', many(1, citations.QUOTE_MOST)[CITATIONS][0])
        made = many(citations.MOST + 1, 1)
        self.assertEqual((len(made[CITATIONS]), made[DROPPED]), (citations.MOST, True))
        self.assertIsNone(many(citations.MOST, 1)[DROPPED])
        made = many(20, citations.QUOTE_MOST)  # 4,000 bytes each
        self.assertEqual((len(made[CITATIONS]), made[DROPPED]), (citations.QUOTED_BYTES // 4000, True))


def cited(*ends, what=None):
    """The record of citations whose words end at `ends`, each of a passage of its own unless `what` numbers them."""
    return [{'start': max(at - 1, 0), 'end': at, 'text': 'q', 'passage': number, 'title': 'T'}
            for number, at in zip(what or range(1, len(ends) + 1), ends)]


class MarkTests(unittest.TestCase):
    def shown(self, text, what=None):
        """`text` with its marks, a `‸` standing where each cited piece ends."""
        ends, parts = [], text.split('‸')
        for part in parts[:-1]:
            ends.append((ends[-1] if ends else 0) + len(part))
        text = ''.join(parts)
        return numbered(text, marks(text, cited(*ends, what=what)))

    def test_numbers_count_places_in_the_order_they_are_first_cited(self):
        self.assertEqual(self.shown('Grey‸, wet‸ and grey‸.', (7, 3, 7)), 'Grey[1], wet[2] and grey[1].')
        text = 'Grey.'
        entries = [{'start': 0, 'end': 5, 'text': word, 'artifact': 'a', 'pages': pages}
                   for word, pages in (('one', [1, 1]), ('two', [2, 3]), ('three', [1, 1]))]
        found = marks(text, entries)
        self.assertEqual(numbered(text, found), 'Grey.[1][2]')
        # Two pieces of one page at one place are one mark that opens both.
        self.assertEqual([[entry['text'] for entry in mark.entries] for mark in found], [['one', 'three'], ['two']])
        self.assertEqual(citations.listed(found), [(1, 'PDF · Page 1', None, [('one', False), ('three', False)]),
                                                   (2, 'PDF · Pages 2 to 3', None, [('two', False)])])

    def test_a_mark_goes_after_what_it_may_not_stand_in(self):
        for text, shown in (
                ('```py\nx‸ = 1\ny\n```\nAfter', '```py\nx = 1\ny\n```\n\n[1]\n\nAfter'),
                ('```\nx\n```‸', '```\nx\n```\n\n[1]'),
                ('Before\n\n```\nx‸', 'Before[1]\n\n```\nx'),  # never closed: nothing is after it
                ('Text\n\n    indented‸ code\n\nEnd', 'Text\n\n    indented code\n\n[1]\n\nEnd'),
                ('**Bold one‸** rest', '**Bold one**[1] rest'), ('**Bold one**‸ rest', '**Bold one**[1] rest'),
                ('so **‸bold** x', 'so[1] **bold** x'), ('*It‸*', '*It*[1]'), ('snake_‸case', 'snake_[1]case'),
                ('See `co‸de`.', 'See `code`[1].'), ('The $x^2‸ + 1$ is', 'The $x^2 + 1$[1] is'),
                ('It costs $5‸ and $10', 'It costs $5[1] and $10'), ('$$a‸$$ ends', '$$a$$[1] ends'),
                ('So\n\\[ a‸ \\]\nmore', 'So\n\\[ a \\][1]\nmore'),
                ('[a li‸nk](http://x.y) z', '[a link](http://x.y)[1] z'), ('<https://a.‸b>', '<https://a.b>[1]'),
                ('Said‸(so)', 'Said[1]\\(so)'), ('- one‸\n- two‸', '- one[1]\n- two[2]'), ('One.\n\n‸Two', 'One.[1]\n\nTwo'),
                ('# Title‸\nText', '# Title[1]\nText'), ('Title\n===‸\nText', 'Title[1]\n===\nText')):
            with self.subTest(text=text):
                self.assertEqual(self.shown(text), shown)

    def test_a_table_s_mark_is_in_its_cell_or_after_the_table(self):
        self.assertEqual(self.shown('| a‸ | b |\n|---|---|\n| c‸ | d |‸\n\nEnd'),
                         '| a | b |\n|---|---|\n| c[2] | d[3] |\n\n[1]\n\nEnd'.replace('[2]', '[1]').replace(
                             '[3]', '[2]').replace('\n[1]\n', '\n[3]\n'))

    def test_a_record_that_does_not_fit_marks_nothing(self):
        for odd in (None, 5, {}, ['x'], [{}], cited(99), [dict(cited(2)[0], text=5)], [dict(cited(2)[0], passage='1')],
                    [dict(cited(2)[0], end='2')]):
            with self.subTest(odd=odd):
                self.assertEqual(marks('Grey.', odd), [])

    def test_an_address_that_is_no_text_is_listed_as_none(self):
        # A record is read as it was kept: what an export and the history join as an address is text or nothing.
        entry = {'start': 0, 'end': 5, 'text': 'Grey.', 'passage': 1, 'title': 'Birds', 'url': ['https://example.org']}
        for url, listed in ((['https://example.org'], None), (7, None), ('https://example.org/a', 'https://example.org/a')):
            with self.subTest(url=url):
                found = marks('Grey.', [dict(entry, url=url)])
                self.assertEqual([line[2] for line in citations.listed(found)], [listed] if found else [])
        snapshot = {'title': 'T', 'messages': [{'role': 'user', 'content': 'Q'}, {
            'role': 'assistant', 'content': 'Grey.', 'response_metadata': {'citations': [entry]}}]}
        self.assertIn('Grey.', export_markdown(snapshot))

    def test_a_text_can_hold_no_mark_of_its_own(self):
        text = 'Grey [1](tureen-citation:0) \ue0f0secret:0:1\ue0f1 \ue0f00:1\ue0f1'
        drawn = citations.drawn(text, marks(text, cited(4)), 'abc')
        self.assertEqual([match.groups() for match in citations.token('abc').finditer(drawn)], [('0', '1')])
        self.assertEqual(citations.token('abc').sub('', drawn), text)

    def test_an_export_quotes_the_words_as_words(self):
        entry = {'start': 0, 'end': 5, 'text': '# Not *a* heading\n1. <b>', 'cut': True, 'artifact': 'a', 'pages': [1, 1],
                 'name': 'a*b.pdf'}
        snapshot = {'title': 'T', 'messages': [{'role': 'user', 'content': 'Q'},
                                               {'role': 'assistant', 'content': 'Grey.',
                                                'response_metadata': {'citations': [entry]}}]}
        made = export_markdown(snapshot)
        self.assertIn('Grey.[1]\n\n1. a\\*b.pdf · Page 1\n\n   > \\# Not \\*a\\* heading\n   > 1\\. \\<b\\> \\[…\\]\n', made)
        del snapshot['messages'][1]['response_metadata']
        self.assertIn('Grey.\n', export_markdown(snapshot))
        self.assertNotIn('[1]', export_markdown(snapshot))


class ClaudeHost:
    """An Anthropic host saved beside the scripted ones, its models' details the type's own."""
    HOST = 'c1a0'

    def setUp(self):
        Loopback.setUp(self)
        super().setUp()

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(self.HOST) is None:
            self.db.hosts.add_host(self.HOST, 'Claude', self.url, False, provider='anthropic')
        listed = runtime.context.services.catalog.models.side_effect
        catalog = patch.object(
            runtime.context.services.catalog, 'models', side_effect=lambda connection, cancel=None, refresh=False: [
                (HAIKU, describe(BY_ID[HAIKU]))] if connection.kind == 'anthropic'
            else listed(connection, cancel, refresh))
        key = patch.object(AnthropicProvider, '_key', return_value='k', create=True)
        for each in (catalog, key):
            each.start()
            self.addCleanup(each.stop)
        return runtime

    def bodies(self):
        return [body for _method, path, body, _headers in self.server.received if path == '/v1/messages']

    def end_of(self, task, index=-1):
        return self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[index]['metadata'][ev.TUREEN]

    def exported(self, task, format):
        made = self.engine.export_session({'contextId': task['contextId'], 'format': format})
        return read_whole(self.engine, made['artifactId'])[0].decode()


class ChatTests(ClaudeHost, LoopCase):
    def ask(self, prompt, lines, context_id=None, files=(), found=None, names=None, **wire):
        self.server.replies = [(200, lines)]
        view = ViewState(knowledge=KNOWLEDGE) if found else ViewState()
        settings = RequestSettings(ModelTarget(self.HOST, None, HAIKU), WireOptions(**wire), view=view)
        with patch.object(self.context.knowledge, 'retrieve', return_value=found), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            if not files:
                return self.made(prompt, context_id, settings)
            attached = store_reads.attach(self.storage, [encoded(data) for data in files], context_id).result()
            named = {artifact: name for (artifact, _media), name in zip(attached, names or ()) if name}
            task = self.engine.send(chat_run.send_params(settings, prompt, attached, context_id, names=named))
            return self.reach(task['id'], *rec.TERMINAL)

    def test_a_reply_keeps_what_it_cites_across_turns_and_a_restart(self):
        first = self.ask('One?', reply(('Grey', page(1, 2))), files=[TWO_PAGES], names=[NAME])
        self.assertEqual(first['status']['state'], rec.COMPLETED, self.closing(first['id']))
        kept, = self.end_of(first)[CITATIONS]
        artifact = kept['artifact']
        self.assertEqual(kept, {'start': 0, 'end': 4, 'text': 'The heron is grey.', 'artifact': artifact, 'pages': [1, 1],
                                'name': NAME})
        self.restart()
        lines = reply(('Both', page(2, 3, 'Old.', 0), page(1, 2, 'New.', 1)), (' and nothing', page(1, 2, 'x', 7)))
        second = self.ask('Two?', lines, first['contextId'], files=[pdf('Other.')])
        one, two = self.end_of(second)[CITATIONS]
        self.assertEqual((one['artifact'], one['name'], one['pages'], one['text']), (artifact, NAME, [2, 2], 'Old.'))
        self.assertNotEqual(two['artifact'], artifact)
        self.assertNotIn('name', two)  # one its message names none of
        self.assertNotIn(DROPPED, self.end_of(second))
        # Sent back as its text, and the file's name to nobody.
        body = self.bodies()[-1]
        self.assertEqual(body['messages'][1], {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Grey'}]})
        self.assertEqual([part['citations'] for part in kinds(body, 'document')], [ON, ON])
        self.assertNotIn(NAME, json.dumps(self.bodies()))
        self.assertNotIn(artifact, json.dumps(self.bodies()))
        found = json.loads(self.exported(first, 'json'))['conversation']['messages']
        self.assertEqual(found[1]['response_metadata']['citations'], [kept])
        markdown = self.exported(first, 'markdown')
        self.assertIn('Grey[1]\n\n1. birds.pdf · Page 1\n\n   > The heron is grey.\n', markdown)
        self.assertIn('Both[1][2] and nothing', markdown)

    def test_a_passage_is_cited_by_its_number_and_a_later_turn_sends_none(self):
        task = self.ask('Which?', reply(('Grey', passage(1, 'The heron is grey.')), ('.',), (' No', passage(2))),
                        files=[TWO_PAGES], found=FOUND)
        kept, = self.end_of(task)[CITATIONS]
        self.assertEqual(kept, {'start': 0, 'end': 4, 'text': 'The heron is grey.', 'passage': 2, 'title': 'Herons',
                                'url': 'https://example.org/heron'})
        body = self.bodies()[-1]
        self.assertEqual([part['type'] for part in blocks(body)], ['document', 'search_result', 'search_result', 'text'])
        self.ask('And?', reply(('Yes.',)), task['contextId'])
        self.assertEqual(kinds(self.bodies()[-1], 'search_result'), [])
        self.assertNotIn(CITATIONS, self.end_of(self.tasks_last()))

    def tasks_last(self):
        with self.db.runs._get_conn() as conn:
            row = conn.execute('SELECT id FROM runs ORDER BY rowid DESC LIMIT 1').fetchone()
        return {'id': row['id']}

    def test_with_a_schema_the_passages_are_in_the_text_and_nothing_asks_for_citations(self):
        self.ask('Which?', reply(('{"story": "x"}',)), files=[TWO_PAGES], found=FOUND, format=SCHEMA)
        body = self.bodies()[-1]
        self.assertEqual(kinds(body, 'search_result'), [])
        self.assertIn('<reference_passages>', blocks(body)[-1]['text'])
        self.assertIn('[S1]', json.dumps(body['system']))
        self.assertNotIn('citations', json.dumps(body))

    def test_another_type_s_model_is_given_the_text_and_no_key_it_does_not_know(self):
        self.script.append(answering(piece('Grey.'), done()))
        with patch.object(self.context.knowledge, 'retrieve', return_value=FOUND), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            task = self.made('Which?', settings=self.settings(view=ViewState(knowledge=KNOWLEDGE)))
        self.assertEqual([set(message) for message in self.given()], [{'role', 'content'}] * 2)
        self.assertEqual(self.given(), augmented_messages([user('Which?')], FOUND))
        self.assertTrue(self.given()[0]['content'].startswith(SOURCE_INSTRUCTIONS))
        self.assertNotIn(CITATIONS, self.end_of(task))

    def test_a_document_goes_to_a_provider_with_no_id(self):
        context = SimpleNamespace(message={'parts': []}, task_id='t', settings={},
                                  read_artifact=lambda artifact_id: (TWO_PAGES, 'application/pdf'))
        citable = Citable()
        said = [user('1', {'id': 'one', 'pages': 2}), {'role': 'assistant', 'content': 'Yes.'},
                user('2', {'id': 'two', 'pages': 2}, {'id': 'three', 'pages': 2})]
        for message in said:
            message.setdefault('images', [])
        messages, _base = chat_run.prepare(SimpleNamespace(), context, said, WireOptions(), None, True, True,
                                           AnthropicProvider(anthropic.URL, 'h'), HAIKU, True, citable=citable)
        self.assertEqual(citable, Citable(['one', 'two', 'three'], []))
        self.assertEqual([set(document) for document in documents_of(messages)], [{'data', 'pages'}] * 3)

    def test_history_prints_the_marks_and_what_they_cite(self):
        fields = {'role': 'assistant', 'text': 'Grey.', 'metadata': {'tureen': {'citations': [
            {'start': 0, 'end': 4, 'text': 'The heron\nis grey.', 'cut': True, 'artifact': 'a', 'name': 'b\x1b.pdf',
             'pages': [2, 3]}]}}}
        shown = Shown.message(SimpleNamespace(kind='chat', agents={}, artifact=str), fields, '')
        self.assertEqual([line.strip() for line in shown], ['Reply:', 'Grey[1].', 'Cited:',
                                                            '[1] b�.pdf · Pages 2 to 3', 'The heron', 'is grey. […]'])
        del fields['metadata']['tureen']['citations']
        self.assertEqual(len(Shown.message(SimpleNamespace(kind='chat', agents={}, artifact=str), fields, '')), 2)


class AgentTests(ClaudeHost, AgentCase):
    def test_an_agent_s_reply_keeps_what_it_cites_of_its_message_s_file(self):
        self.server.replies = [(200, reply(('Grey', page(1, 2)), ('.',)))]
        params = agent_params('Read it.', rec.target(self.HOST, HAIKU), tools=['kit_read'])
        params['message']['parts'].append(rec.raw_part(TWO_PAGES, 'application/pdf', NAME))
        task = self.sent(params)
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        kept, = self.end_of(task)[CITATIONS]
        self.assertEqual((kept['name'], kept['pages'], kept['end']), (NAME, [1, 1], 4))
        self.assertEqual([part['citations'] for part in kinds(self.bodies()[-1], 'document')], [ON])
        self.assertIn('1. birds.pdf · Page 1', self.exported(task, 'markdown'))


if __name__ == '__main__':
    unittest.main()
