"""From GitHub in the Skill Manager (step 13, WP-308): the address page, a fetch waited for, the review it leads to, each
failure under the field, and every ending. A real window over a real engine, in process and over a socket, against the
scripted GitHub of `github_kit`; the rest of an import is `test_skill_import`'s. Needs a display."""
import shutil
import threading
import unittest
from gettext import gettext as _
from unittest.mock import patch

from archive_kit import Entry, skill
from github_kit import COMMIT, GitHub, repository, several
from src.skills import github
from src.widgets import skill_import
from src.widgets.skill_import import AddressPage, ListPage, OfferPage
from test_agent_view import WAIT
from test_skill_import import ImportCase, OverSocket, words_of
from test_ui import pump_until

SUMS = 'https://github.com/owner/several/tree/main/skills/sums'


@unittest.skipUnless(shutil.which('openssl'), 'openssl makes the certificates of this test')
class GitHubCase(ImportCase):
    def setUp(self):
        super().setUp()
        self.github = GitHub(self, several=several())
        self.gone = []
        kind = self.kind()
        real = kind.discard_skills
        self.stack.enter_context(patch.object(kind, 'discard_skills', lambda engine, params: (
            self.gone.append(params['id']), real(engine, params))[1]))

    def kind(self):
        return type(self.context.engine)

    def asked(self, manager):
        """The address page."""
        manager.adding['add-github'].activate(None)
        page = manager.importing.page
        self.assertIsInstance(page, AddressPage)
        pump_until(lambda: manager.navigation.get_visible_page() is page, timeout=WAIT)
        return page

    def fetch(self, page, address):
        page.field.set_text(address)
        self.assertTrue(page.fetch_button.get_sensitive())
        page.fetch_button.emit('clicked')

    def fetched(self, manager, address):
        self.fetch(self.asked(manager), address)
        return self.reviewed(manager)

    def over(self, manager):
        super().over(manager)
        pump_until(lambda: manager.adding['add-github'].get_enabled(), timeout=WAIT)


class PageTests(GitHubCase):
    def test_a_skill_is_fetched_reviewed_and_installed_and_its_page_says_from_where(self):
        manager = self.manager()
        page = self.asked(manager)
        self.assertFalse(any(manager.adding[name].get_enabled() for name in ('add-github', 'add-zip', 'add-folder')))
        self.assertIn(_('A public repository’s address, or owner/repo. Tureen asks GitHub for it; nothing else is sent.'),
                      words_of(page))
        self.assertFalse(page.fetch_button.get_sensitive())
        page.field.set_text('  ')
        self.assertFalse(page.fetch_button.get_sensitive())
        page.field.emit('entry-activated')
        self.assertEqual((self.github.seen, page.waiting.get_visible()), ([], False))
        page.field.set_text(SUMS)
        page.field.emit('entry-activated')
        review = self.reviewed(manager)
        self.assertIsInstance(review, OfferPage)
        source = f'github.com/owner/several, skills/sums, at {COMMIT} (branch main)'
        self.assertIn(source, words_of(review.view))
        self.assertIn('56', words_of(review))  # what is left of the hour
        self.assertFalse(review.box.get_active())
        review.install_button.emit('clicked')
        self.over(manager)
        self.assertEqual(self.library_has(), ['sums'])
        row = self.listed(manager, 'sums')
        self.assertIn(_('from {0}').format('github.com/owner/several'), words_of(row))
        self.assertEqual(self.gone, [])

    def test_several_are_offered_and_those_not_taken_said(self):
        self.github.repositories['owner/several'].files[COMMIT].append(Entry('skills/other/way', b'x', 0o120777))
        manager = self.manager()
        review = self.fetched(manager, 'owner/several')
        self.assertIsInstance(review, ListPage)
        self.assertEqual({row.offer.row['name'] for row in review.rows}, {'sums', 'third'})
        self.assertIn(_('It holds a link: {0}.').format('way'), words_of(review.refused))
        review.cancel_button.emit('clicked')
        self.over(manager)
        self.assertEqual((len(self.gone), self.library_has()), (1, []))

    def test_a_failure_is_said_under_the_field_and_the_address_stays_to_be_mended(self):
        manager = self.manager()
        page = self.asked(manager)
        for address, words in (('git@github.com:owner/several', _('Tureen fetches over HTTPS: give the repository’s address on '
                                                                 'github.com.')),
                               ('owner/none', 'owner/none'), ('owner/several@gone\u2003', 'gone')):
            with self.subTest(address=address):
                self.fetch(page, address)
                pump_until(lambda: page.error.get_visible() and not manager.lane.busy, timeout=WAIT)
                self.assertIn(words, page.error.get_text())
                self.assertEqual((page.field.get_text(), page.field.get_editable(), page.waiting.get_visible()),
                                 (address, True, False))
                self.assertIs(manager.navigation.get_visible_page(), page)
        self.assertTrue(page.hour.get_visible())
        self.github.left = 1
        self.github.answers = {('api.github.com', '/repos/owner/several'): (403, {}, b'<b>raw</b>')}
        self.fetch(page, 'owner/several')
        self.assertFalse(page.error.get_visible())
        pump_until(lambda: page.error.get_visible() and not manager.lane.busy, timeout=WAIT)
        self.assertNotIn('raw', page.error.get_text())
        self.assertEqual((page.error.get_text().count(':'), page.hour.get_visible()), (1, False))  # when it ends, said once
        self.github.answers = {}
        self.fetch(page, SUMS)
        self.reviewed(manager).cancel_button.emit('clicked')
        self.over(manager)

    def test_another_s_text_is_shown_as_written(self):
        self.github.repositories['owner/odd'] = repository(*skill('a <b>x</b>/sums', 'sums'))
        manager = self.manager()
        review = self.fetched(manager, 'owner/odd')
        self.assertIn('a <b>x</b>', words_of(review.view))
        review.cancel_button.emit('clicked')
        self.over(manager)

    def test_a_review_out_of_date_is_said(self):
        manager = self.manager()
        review = self.fetched(manager, SUMS)
        self.runtime.engine._drop_imports(lambda _held: True)
        review.install_button.emit('clicked')
        self.over(manager)
        self.assertEqual(self.toasted, [_('This review is out of date. Fetch the skill again.')])


class EndingTests(GitHubCase):
    """However it is left the job ends, the preview is let go and the next may begin."""

    def ended_by(self, end, start='raw'):
        """`end(manager)` while the job waits for an answer of the name that begins with `start`."""
        manager = self.manager()
        self.github.hold, self.github.held = threading.Event(), lambda name, _path: name.startswith(start)
        page = self.asked(manager)
        self.fetch(page, 'owner/several')
        pump_until(self.github.reached.is_set, timeout=WAIT)
        if start == 'raw':
            pump_until(lambda: '5' in page.words.get_text(), timeout=WAIT)
        self.assertEqual((page.waiting.get_visible(), page.field.get_editable(), page.fetch_button.get_sensitive(),
                          page.cancel_button.get_sensitive()), (True, False, False, True))
        end(manager)
        pump_until(lambda: not manager.lane.busy, timeout=WAIT)
        self.emptied()
        self.assertEqual([job['state'] for job in self.runtime.engine.list_jobs({})['jobs']], ['canceled'])
        self.assertEqual((self.toasted, self.library_has(), self.gone), ([], [], []))
        self.github.hold.set()
        return manager

    def test_cancel(self):
        self.over(self.ended_by(lambda manager: manager.importing.page.cancel_button.emit('clicked')))

    def test_back_at_a_question(self):
        self.over(self.ended_by(lambda manager: manager.navigation.pop(), 'api'))

    def test_the_dialog_closed(self):
        self.ended_by(lambda manager: manager.force_close())

    def test_a_preview_that_is_there_as_it_is_left_is_let_go(self):
        manager = self.manager()
        page = self.asked(manager)
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real = self.kind().preview_skill

        def held(engine, params):
            made = real(engine, params)
            reached.set()
            go.wait(WAIT)
            return made
        with patch.object(self.kind(), 'preview_skill', held):
            self.fetch(page, 'owner/several')
            pump_until(reached.is_set, timeout=WAIT)
            page.cancel_button.emit('clicked')
            go.set()
            pump_until(lambda: not manager.lane.busy, timeout=WAIT)
        self.over(manager)
        self.assertEqual(len(self.gone), 1)

    def test_left_before_anything_was_asked(self):
        manager = self.manager()
        self.asked(manager).cancel_button.emit('clicked')
        self.over(manager)
        self.asked(manager)
        manager.navigation.pop()
        self.over(manager)
        self.assertEqual((self.github.seen, self.gone), ([], []))
        self.assertEqual((skill_import.NEWS_SECONDS, skill_import.LAST_SECONDS), (1, 10))
        self.assertIs(github.REACH, self.github.reach)


class EndingOverSocketTests(OverSocket, EndingTests):
    """The same over a socket."""


class PageOverSocketTests(OverSocket, PageTests):
    """The same over a socket."""


del ImportCase
