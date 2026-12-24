"""Searching SkillsMP from the Skill Manager (step 13, WP-309): that nothing is sent but by an act of the person's, what the page
says before anything is, the token's row in each state of the keyring, results and more of them, each failure where the results
were, and a result installed through the import from GitHub, which goes back to the search. A real window over a real engine, in
process and over a socket, against the scripted servers of `skillsmp_kit` and `github_kit`, its keys in memory. Needs a display."""
import re
import shutil
import threading
import unittest
from gettext import gettext as _
from unittest.mock import patch

from gi.repository import Gtk

from github_kit import COMMIT, GitHub, several
from host_kit import MemoryKeys
from skillsmp_kit import TOKEN, SkillsMP, result
from src.skills.words import sent_words
from src.widgets.skill_import import AddressPage, OfferPage
from test_agent_view import WAIT
from test_skill_import import VOUCHES, ImportCase, OverSocket, walk, words_of
from test_ui import pump_until

SENT = _('Your search words are sent to skillsmp.com. SkillsMP lists skills it found on GitHub and verifies none of them; '
         'Tureen checks what it can read before you install one.')


@unittest.skipUnless(shutil.which('openssl'), 'openssl makes the certificates of this test')
class SkillsMPCase(ImportCase):
    def setUp(self):
        super().setUp()
        self.keys = self.storage.credentials = MemoryKeys()
        self.served = SkillsMP(self, result(), result('other', githubUrl='https://gitlab.com/a/b', stars=1))
        self.github = GitHub(self, several=several())

    def search_page(self, manager):
        manager.adding['search-skillsmp'].activate(None)
        page = manager.searching
        pump_until(lambda: page.keyring is not None and manager.navigation.get_visible_page() is page, timeout=WAIT)
        return page

    def search(self, page, text='sums', by_enter=True):
        page.field.set_text(text)
        if by_enter:
            page.field.emit('activate')
        else:
            page.search_button.emit('clicked')
        self.answered_by(page)

    def answered_by(self, page):
        """The answer that is waited for came. A refusal is followed by a look at how the engine stands."""
        pump_until(lambda: not page.lane.busy and page.field.get_sensitive(), timeout=WAIT)

    @staticmethod
    def names(page):
        return [row.result['name'] for row in page.rows]


class PageTests(SkillsMPCase):
    def test_nothing_is_sent_before_enter_search_or_load_more(self):
        page = self.search_page(self.manager())
        self.assertEqual(sent_words(), SENT)
        first = next(each for each in walk(page) if isinstance(each, Gtk.Label) and each.get_text() == SENT)
        pump_until(first.get_mapped, timeout=WAIT)
        self.assertFalse(page.search_button.get_sensitive())
        page.field.emit('activate')  # nothing typed
        for text in ('t', 'ta', 'tax', '  '):
            page.field.set_text(text)
        page.field.emit('activate')
        page.field.set_text('tax forms')
        page.sort.set_selected(1)
        self.assertEqual((page.lane.busy, self.served.seen, self.github.seen), (False, [], []))
        page.field.emit('activate')
        self.answered_by(page)
        self.assertEqual(self.served.queries(), [('tax forms', 'recent', '1', False)])
        page.sort.set_selected(0)
        page.field.set_text('tax')
        self.search(page, 'tax', by_enter=False)
        self.assertEqual(self.served.queries()[1:], [('tax', 'stars', '1', False)])
        self.assertEqual(self.github.seen, [])

    def test_results_as_written_and_no_word_that_vouches(self):
        self.served.results = [result('<b>sums</b>', description='one\n<i>two</i> \u202e', author='me & you'),
                               result('other', githubUrl='https://gitlab.com/a/b', stars=1, updatedAt=None), result(''),
                               {'name': 'bare'}]
        self.served.headers = {'x-ratelimit-daily-remaining': '49'}
        page = self.search_page(self.manager())
        self.assertFalse(page.left.get_visible())
        self.search(page)
        self.assertEqual(self.names(page), ['<b>sums</b>', 'other', 'bare'])
        said = words_of(page.rows[0])
        for words in ('<b>sums</b>', 'by me & you · 7 stars · updated 2026-11-02', 'one <i>two</i> ⟨U+202E⟩'):
            self.assertIn(words, said)
        self.assertIn('by owner · 1 star\n', words_of(page.rows[1]))
        labels = [each for row in page.rows for each in walk(row) if isinstance(each, Gtk.Label)]
        self.assertFalse(any(each.get_use_markup() for each in labels))
        self.assertTrue(all(each.get_selectable() for each in labels if each.get_text().startswith('https://')))
        self.assertFalse([each for each in walk(page) if isinstance(each, Gtk.LinkButton)])
        self.assertEqual((page.left.get_text(), page.left.get_visible()), ('49 searches left today', True))
        self.assertEqual(page.note.get_text(), '1 result was left out: it has no name.')
        self.assertIn(_('The stars are the repository’s stars on GitHub.'), words_of(page))
        text = words_of(page).replace(SENT, '').casefold()
        self.assertIsNone(re.search(VOUCHES, text))
        for word in ('popular', 'recommend', 'official'):
            self.assertNotIn(word, text)
        # Only one that GitHub's address leads to is installed.
        self.assertEqual([row.install_button is not None for row in page.rows[1:]], [False, False])

    def test_more_is_loaded_of_what_was_searched_and_one_that_comes_twice_is_shown_once(self):
        self.served.results = [result(str(at)) for at in range(20)]
        page = self.search_page(self.manager())
        self.search(page, 'first')
        self.assertTrue(page.more_button.get_visible())
        page.field.set_text('second')
        page.sort.set_selected(1)
        self.served.results = [result('19'), result('20')]
        page.more_button.emit('clicked')
        self.assertFalse(page.field.get_sensitive())
        self.answered_by(page)
        self.assertEqual(self.served.queries()[1:], [('first', 'stars', '2', False)])
        self.assertEqual(self.names(page), [str(at) for at in range(21)])
        self.assertFalse(page.more_button.get_visible())
        self.search(page, 'third')
        self.assertEqual(self.names(page), ['19', '20'])
        self.served.results = []
        self.search(page, 'fourth')
        self.assertEqual((self.names(page), page.note.get_text(), page.list.get_visible()),
                         ([], _('SkillsMP found nothing for these words.'), False))

    def test_while_it_is_on_its_way_one_request_alone_is_made(self):
        page = self.search_page(self.manager())
        self.served.hold = threading.Event()
        page.field.set_text('sums')
        page.field.emit('activate')
        pump_until(self.served.reached.is_set, timeout=WAIT)
        self.assertEqual((page.waiting.get_visible(), page.field.get_sensitive(), page.search_button.get_sensitive()),
                         (True, False, False))
        self.assertIn(_('Searching…'), words_of(page.waiting))
        page.field.emit('activate')
        page.search_button.emit('clicked')
        self.served.hold.set()
        self.answered_by(page)
        self.assertFalse(page.waiting.get_visible())
        self.assertEqual(len(self.served.seen), 1)

    def test_a_failure_is_said_where_the_results_were(self):
        page = self.search_page(self.manager())
        self.search(page)
        self.served.reply(429, {'message': '<b>Slow</b>'}, x_ratelimit_remaining='0')
        self.search(page)
        self.assertEqual((self.names(page), page.list.get_visible(), page.error.get_visible()), ([], False, True))
        self.assertEqual(page.error.get_text(), 'SkillsMP takes no more searches for now: its limit is reached. SkillsMP does '
                                                'not say when it ends. SkillsMP says: <b>Slow</b>')
        self.assertFalse(page.refused_button.get_visible())
        pump_until(lambda: page.left.get_text() == '0 searches left today', timeout=WAIT)
        self.search(page)
        self.assertEqual((self.names(page), page.error.get_visible()), (['sums', 'other'], False))

    def test_more_that_fails_keeps_what_is_shown_and_may_be_tried_again(self):
        self.served.results = [result(str(at)) for at in range(20)]
        page = self.search_page(self.manager())
        self.search(page, 'first')
        shown = self.names(page)
        for _time in range(2):
            self.served.reply(429, {'message': 'Slow'})
            page.more_button.emit('clicked')
            self.answered_by(page)
            self.assertEqual((self.names(page), page.list.get_visible(), page.more_button.get_visible(),
                              page.more_button.get_sensitive(), page.error.get_visible()), (shown, True, True, True, True))
            self.assertIn('SkillsMP says: Slow', page.error.get_text())
        self.assertIs(page.list.get_next_sibling(), page.error)  # under the results
        self.served.results = [result('20')]
        page.more_button.emit('clicked')
        self.answered_by(page)
        self.assertEqual((self.names(page), page.error.get_visible()), ([*shown, '20'], False))
        self.assertEqual([each[2] for each in self.served.queries()], ['1', '2', '2', '2'])
        self.served.reply(500)
        self.search(page, 'second')
        self.assertEqual((self.names(page), page.list.get_visible(), page.more_button.get_visible(), page.error.get_visible()),
                         ([], False, False, True))

    def test_left_while_it_searches_and_opened_again(self):
        manager = self.manager()
        page = self.search_page(manager)
        self.assertFalse(manager.adding['search-skillsmp'].get_enabled())
        self.served.hold = threading.Event()
        page.field.set_text('sums')
        page.field.emit('activate')
        pump_until(self.served.reached.is_set, timeout=WAIT)
        manager.navigation.pop()
        pump_until(lambda: manager.searching is None and page.closed, timeout=WAIT)
        self.over(manager)
        self.served.hold.set()
        pump_until(lambda: not page.lane.busy, timeout=WAIT)
        self.assertEqual(page.rows, [])
        again = self.search_page(manager)
        self.assertIsNot(again, page)
        self.search(again)
        self.assertEqual(self.names(again), ['sums', 'other'])
        manager.force_close()
        pump_until(lambda: again.closed, timeout=WAIT)


class TokenTests(SkillsMPCase):
    def test_a_token_is_kept_never_shown_and_cleared(self):
        page = self.search_page(self.manager())
        self.assertEqual((page.token.get_visible(), page.kept.get_visible(), page.save_button.get_sensitive(),
                          page.keyring_words.get_visible()), (True, False, False, False))
        page.token.set_text(TOKEN)
        page.save_button.emit('clicked')
        pump_until(lambda: page.kept.get_visible(), timeout=WAIT)
        self.assertEqual((self.keys.skillsmp, page.token.get_text(), page.token.get_visible()), (TOKEN, '', False))
        self.assertNotIn(TOKEN, words_of(page))
        self.assertEqual(page.kept.get_title(), _('A token is kept in the keyring. It is never shown again.'))
        self.search(page)
        page.clear_button.emit('clicked')
        pump_until(lambda: page.token.get_visible(), timeout=WAIT)
        self.assertIsNone(self.keys.skillsmp)
        self.search(page)
        self.assertEqual([each[3] for each in self.served.queries()], [True, False])

    def test_one_that_is_no_token_or_that_the_keyring_refuses_stays_typed(self):
        page = self.search_page(self.manager())
        page.token.set_text('two words')
        page.token.emit('entry-activated')
        pump_until(lambda: page.token_error.get_visible() and not page.keeping, timeout=WAIT)
        self.assertEqual((page.token_error.get_text(), page.token.get_text()), (_('Enter a valid API key.'), 'two words'))
        self.keys.refusing = 'locked'
        page.token.set_text(TOKEN)
        page.save_button.emit('clicked')
        pump_until(lambda: page.keyring == 'locked' and page.token_error.get_visible(), timeout=WAIT)
        self.assertNotIn(TOKEN, words_of(page))
        self.assertEqual((page.token.get_text(), page.save_button.get_sensitive(), self.keys.skillsmp), (TOKEN, True, None))

    def test_a_locked_keyring_is_tried_and_what_it_says_is_said(self):
        self.keys.refusing = 'locked'
        page = self.search_page(self.manager())
        self.assertEqual((page.keyring_words.get_text(), page.token.get_visible(), page.save_button.get_sensitive()),
                         (_('The keyring is locked: a search goes without the token until it is unlocked.'), True, False))
        page.token.set_text(TOKEN)
        tried, real = [], self.keys.save_skillsmp_token
        with patch.object(self.keys, 'save_skillsmp_token', lambda *args: (tried.append(args), real(*args))[1]):
            page.save_button.emit('clicked')
            pump_until(lambda: page.token_error.get_visible() and not page.keeping, timeout=WAIT)
        self.assertEqual((tried, page.token_error.get_text()),
                         ([(TOKEN,)], _('The keyring did not take the change. Unlock it and try again.')))

        def unlocked(*args):
            self.keys.refusing = None  # as the person answers the keyring's own question
            real(*args)
        with patch.object(self.keys, 'save_skillsmp_token', unlocked):
            page.save_button.emit('clicked')
            pump_until(lambda: page.kept.get_visible(), timeout=WAIT)
        self.assertEqual((self.keys.skillsmp, page.keyring_words.get_visible(), page.token_error.get_visible(),
                          page.token.get_text()), (TOKEN, False, False, ''))

    def test_a_locked_and_an_absent_keyring_are_said_and_the_search_goes_on(self):
        self.keys.skillsmp, self.keys.refusing = TOKEN, 'locked'
        manager = self.manager()
        page = self.search_page(manager)
        self.assertIn(_('The keyring is locked: a search goes without the token until it is unlocked.'), words_of(page))
        self.assertTrue(page.kept.get_visible() and page.keyring_words.get_visible())
        self.search(page)
        self.assertEqual((len(page.rows), page.note.get_text()),
                         (2, _('The keyring is locked: this search went without the token.')))
        manager.navigation.pop()
        self.over(manager)
        self.keys.skillsmp, self.keys.refusing = None, 'absent'
        page = self.search_page(manager)
        self.assertEqual(page.keyring_words.get_text(),
                         _('No keyring could be reached: a token cannot be saved. The search works without one.'))
        page.token.set_text(TOKEN)
        self.assertFalse(page.save_button.get_sensitive())
        self.search(page)
        self.assertEqual((len(page.rows), [each[3] for each in self.served.queries()]), (2, [False, False]))

    def test_a_token_skillsmp_refuses_may_be_cleared_beside_the_words(self):
        self.keys.skillsmp = TOKEN
        page = self.search_page(self.manager())
        self.served.reply(401, {'error': {'code': 'INVALID_API_KEY', 'message': f'{TOKEN} is malformed'}})
        self.search(page)
        self.assertEqual(page.error.get_text(), 'SkillsMP refused the token. SkillsMP says: INVALID_API_KEY: … is malformed')
        self.assertTrue(page.refused_button.get_visible())
        page.refused_button.emit('clicked')
        pump_until(lambda: page.token.get_visible() and not page.refused_button.get_visible(), timeout=WAIT)
        self.assertIsNone(self.keys.skillsmp)
        self.search(page)
        self.assertEqual((len(page.rows), page.error.get_visible()), (2, False))


class InstallTests(SkillsMPCase):
    def back(self, manager, page):
        """The search shows again, as it was, and another result may be installed."""
        pump_until(lambda: manager.importing is None and manager.navigation.get_visible_page() is page
                   and page.rows[0].install_button.get_sensitive(), timeout=WAIT)
        self.emptied()
        self.assertEqual(self.names(page), ['sums', 'other'])

    def test_a_result_is_fetched_reviewed_and_installed_and_the_search_is_there_again(self):
        self.keys.skillsmp = TOKEN  # `github_kit` holds that it does not go to GitHub
        manager = self.manager()
        page = self.search_page(manager)
        self.search(page)
        self.github.hold, self.github.held = threading.Event(), lambda name, _path: name.startswith('raw')
        page.rows[0].install_button.emit('clicked')
        first = manager.importing.page
        self.assertIsInstance(first, AddressPage)
        self.assertEqual((first.field.get_text(), first.waiting.get_visible()),
                         ('https://github.com/owner/several/tree/main/skills/sums', True))
        self.assertFalse(page.rows[0].install_button.get_sensitive())
        self.assertFalse(any(action.get_enabled() for action in manager.adding.values()))
        pump_until(self.github.reached.is_set, timeout=WAIT)
        self.github.hold.set()
        review = self.reviewed(manager)
        self.assertIsInstance(review, OfferPage)
        review.cancel_button.emit('clicked')
        self.back(manager, page)
        self.assertEqual(self.library_has(), [])
        page.rows[0].install_button.emit('clicked')
        self.reviewed(manager).install_button.emit('clicked')
        self.back(manager, page)
        self.assertEqual((self.library_has(), self.toasted), (['sums'], [_('{0} was installed.').format('sums')]))
        self.assertEqual(len(self.served.seen), 1)
        self.assertEqual(self.engine_skill('sums')['source']['via'],
                         {'kind': 'skillsmp', 'page': 'https://skillsmp.com/skills/sums'})
        manager.navigation.pop()
        self.over(manager)
        self.listed(manager, 'sums')
        shown = self.page(manager, 'sums')
        self.assertIn(f'github.com/owner/several, skills/sums, branch main, at {COMMIT[:7]}. Listed by SkillsMP: '
                      'https://skillsmp.com/skills/sums', words_of(shown))

    def test_a_fetch_that_fails_or_is_left_goes_back_to_the_search(self):
        self.github.repositories['owner/several'].private = True
        manager = self.manager()
        page = self.search_page(manager)
        self.search(page)
        page.rows[0].install_button.emit('clicked')
        self.assertIn('owner/several', self.refused(manager))
        manager.importing.page.cancel_button.emit('clicked')
        self.back(manager, page)
        page.rows[0].install_button.emit('clicked')
        self.refused(manager)
        # An address mended by hand is no result of SkillsMP's.
        self.github.repositories['owner/several'].private = False
        mended, sent, real = 'https://github.com/owner/several/tree/main/skills/other', [], manager.engine.fetch_skills
        pump_until(lambda: not manager.lane.busy, timeout=WAIT)
        with patch.object(manager.importing, 'engine', wraps=manager.engine) as engine:
            engine.fetch_skills = lambda params: (sent.append(params), real(params))[1]
            manager.importing.page.field.set_text(mended)
            manager.importing.page.fetch_button.emit('clicked')
            self.reviewed(manager)
        self.assertEqual(sent, [{'address': mended}])
        manager.navigation.pop()
        self.back(manager, page)
        manager.force_close()
        pump_until(lambda: page.closed, timeout=WAIT)


class PageOverSocketTests(OverSocket, PageTests):
    """The same over a socket."""


class TokenOverSocketTests(OverSocket, TokenTests):
    """The same over a socket."""


class InstallOverSocketTests(OverSocket, InstallTests):
    """The same over a socket."""


del ImportCase


if __name__ == '__main__':
    unittest.main()
