"""A skill fetched from a public repository on GitHub (step 13, WP-308), in both forms of the engine (`engine_modes`), against
the scripted GitHub of `github_kit`, a server of this process's own on 127.0.0.1. First that nothing here can reach GitHub
itself: a process of the tests connects to nothing where a test put no server in its place, a daemon of theirs too. Then each
form of address and the commit it leads to; the questions asked, counted at the server; that a skill's files alone are
fetched, and refused by their list before they are; the archive where that list is cut; each failure in its words; every
ending with the scratch folder empty; and what is kept with a skill installed.

`github_kit` holds every request of every test here to the three names and to the headers that may be sent."""
import io
import json
import os
import shutil
import stat
import threading
import time
import unittest
import zipfile
from unittest.mock import patch

from gi.repository import Gio

import engine_modes
import runner_home
from archive_kit import Entry, link, skill
from engine_kind import WAIT, until
from github_kit import COMMIT, OTHER, GitHub, repository, several
from src.engine import own, skill_imports
from src.engine.errors import ClientNotPermittedError, SkillNotFoundError
from src.skills import github, github_address, unpacking, words
from src.skills.github_address import Address
from test_daemon import DaemonCase, tearDownModule  # noqa: F401  (the daemons' end is checked as in `test_daemon`)
from test_skill_calls import SkillAccessTests, SkillCase
from test_skill_imports import ImportCase

PAGE = 'https://github.com/owner/several'
REPO = 'api.github.com/repos/owner/several'
LIST = f'{REPO}/git/trees/{COMMIT}?recursive=1'
SUMS = ['SKILL.md', 'data/a%20b%23%3F.txt', 'scripts/add.py']
ENDED = ('completed', 'failed', 'canceled')
OPENSSL = shutil.which('openssl')


class GuardTests(unittest.TestCase):
    def test_a_process_of_the_tests_reaches_no_github_but_the_test_s_own(self):
        self.assertEqual((runner_home.TESTS, os.environ.get(github.TESTS), github.REACH), (github.TESTS, '1', None))
        with patch.object(github, 'resolve', side_effect=AssertionError('looked up')), \
                patch.object(github, 'pinned', side_effect=AssertionError('connected')):
            self.assertRaises(github.NoReach, github.reach)
            self.assertRaises(github.NoReach, github.Client, Gio.Cancellable())
        ours = github.Reach()
        with patch.object(github, 'REACH', ours):
            self.assertIs(github.reach(), ours)

    def test_the_names_are_these_three(self):
        self.assertEqual(github.NAMES, {'api.github.com', 'codeload.github.com', 'raw.githubusercontent.com'})
        self.assertEqual((github.REQUEST_SECONDS, github.SECONDS, github.ARCHIVE_SECONDS, github.ANSWER_MOST,
                          github.REDIRECTS_MOST, github.AT_ONCE), (30, 120, 300, 4 * 1024 * 1024, 5, 4))


class AddressTests(unittest.TestCase):
    """The address alone: nothing is asked."""

    def test_what_each_form_says(self):
        plain = Address('owner', 'repo')
        sha = 'a' * 40
        for given, said in (
                ('owner/repo', plain), ('  owner/repo/ ', plain), ('owner/repo.git', plain), ('Ow-n_e.r/r', Address('Ow-n_e.r', 'r')),
                ('owner/repo@v1.0', Address('owner', 'repo', 'v1.0')),
                ('owner/repo@feature/one', Address('owner', 'repo', 'feature/one')),
                (f'owner/repo@{sha}', Address('owner', 'repo', sha)),
                ('https://github.com/owner/repo', plain), ('http://github.com/owner/repo', plain),
                ('https://github.com/owner/repo.git', plain), ('https://www.github.com/owner/repo/', plain),
                ('HTTPS://GitHub.com:443/owner/repo?tab=readme#top', plain), ('http://github.com:80/owner/repo', plain),
                ('github.com/owner/repo', plain), ('www.github.com/owner/repo.git', plain), (' GitHub.com/owner/repo/?tab=x#y', plain),
                ('github.com/owner/repo/tree/main/skills/sums', Address('owner', 'repo', rest=('main', 'skills', 'sums'))),
                ('GITHUB.com/owner/repo/blob/main/x/SKILL.md', Address('owner', 'repo', rest=('main', 'x'))),
                ('raw.githubusercontent.com/owner/repo/main/x/SKILL.md', Address('owner', 'repo', rest=('main', 'x'))),
                ('https://github.com/owner/repo/tree/main', Address('owner', 'repo', rest=('main',))),
                ('https://github.com/owner/repo/tree/feature/one/skills/sums/',
                 Address('owner', 'repo', rest=('feature', 'one', 'skills', 'sums'))),
                ('https://github.com/owner/repo/tree/main/a%20b%2Fc', Address('owner', 'repo', rest=('main', 'a b', 'c'))),
                ('https://github.com/owner/repo/blob/main/skills/sums/SKILL.md?plain=1#L3',
                 Address('owner', 'repo', rest=('main', 'skills', 'sums'))),
                ('https://github.com/owner/repo/blob/main/SKILL.md', Address('owner', 'repo', rest=('main',))),
                ('https://github.com/owner/repo/blob/main/x/skill.md', Address('owner', 'repo', rest=('main', 'x'))),
                ('https://raw.githubusercontent.com/owner/repo/main/skills/sums/SKILL.md',
                 Address('owner', 'repo', rest=('main', 'skills', 'sums'))),
                ('https://raw.githubusercontent.com/owner/repo/refs/heads/main/x/SKILL.md',
                 Address('owner', 'repo', rest=('main', 'x'), kind='branch')),
                ('https://github.com/owner/repo/tree/refs/tags/v1/x', Address('owner', 'repo', rest=('v1', 'x'), kind='tag'))):
            with self.subTest(given=given):
                self.assertEqual(github_address.parse(given), said)

    def test_what_is_refused_and_as_what(self):
        for code, addresses in {
                'github_form': ('', ' ', 'owner', '@', 'owner/', '/repo', 'own er/repo', 'owner/re?po', 'owner/repo@', 'owner/..',
                                './repo', 'owner/' + 'r' * 101, 'owner/repo@a b', 'owner/repo@../x', 'owner/repo@a//b',
                                'owner/repo@a\\b', 'owner/repo\u200b', 'ownér/repo', 'x' * 2001,
                                'https://github.com', 'https://github.com/owner', 'https://github.com/own%20er/repo',
                                'https://github.com:8443/owner/repo', 'https://me:secret@github.com/owner/repo',
                                'https://github.com/owner/repo/tree/main/../x', 'https://github.com/owner/repo/tree/main/%2e%2e/x',
                                'https://github.com/owner/repo/tree/main/a%5Cb', 'https://github.com/owner/repo/tree/main/a%00b',
                                'https://github.com/owner/repo/tree/main/%ff', 'https://[x/owner/repo', 'file:///owner/repo',
                                'ftp://github.com/owner/repo', 'https:///owner/repo', 'https://github.com:x/owner/repo', 'github.com/', 'github.com/owner',
                                'github.com/owner/repo/tree/main/../x', 'me@github.com/owner/repo'),
                'github_path': ('owner/repo/skills/sums', 'gitlab.com/owner/repo', 'gist.github.com/owner/abc', 'github.com',
                                'github.com.evil.example/owner/repo', 'api.github.com/repos/owner/repo',
                                'github.com:443/owner/repo'),
                'github_ssh': ('git@github.com:owner/repo.git', 'ssh://git@github.com/owner/repo', 'git://github.com/owner/repo'),
                'github_host': ('https://gitlab.com/owner/repo', 'https://github.com.evil.example/owner/repo',
                                'https://api.github.com/repos/owner/repo', 'https://codeload.github.com/owner/repo/zip/main',
                                'https://127.0.0.1/owner/repo', 'http://10.0.0.1/owner/repo', 'https://github.community/a/b'),
                'github_gist': ('https://gist.github.com/owner/abc', 'https://gist.githubusercontent.com/owner/abc/raw/SKILL.md'),
                'github_page': ('github.com/owner/repo/issues/3', f'{PAGE}/releases/tag/v1', f'{PAGE}/issues/3', f'{PAGE}/tree', f'{PAGE}/blob/main',
                                f'{PAGE}/blob/main/README.md', f'{PAGE}/raw/main/SKILL.md', f'{PAGE}/tree/refs/heads',
                                'https://raw.githubusercontent.com/owner/repo/main',
                                'https://raw.githubusercontent.com/owner/repo/main/x.py',
                                'https://raw.githubusercontent.com/owner/repo/SKILL.md')}.items():
            for given in addresses:
                with self.subTest(given=given), self.assertRaises(unpacking.Refused) as raised:
                    github_address.parse(given)
                self.assertEqual(raised.exception.note.code, code)
                self.assertNotEqual(words.fault_words(code, raised.exception.note.facts), code)


@unittest.skipUnless(OPENSSL, 'openssl makes the certificates of this test')
class GitHubCase(ImportCase):
    def setUp(self):
        super().setUp()
        self.github = GitHub(self, several=several())

    def begin(self, address):
        return self.call('fetch_skills', {'address': address})['jobId']

    def job(self, id):
        return self.engine.get_job({'id': id})

    def ended(self, id):
        until(lambda: self.job(id)['state'] in ENDED, WAIT, 'The job did not end')
        return self.job(id)

    def fetch(self, address):
        """The preview an address leads to."""
        record = self.ended(self.begin(address))
        self.assertEqual((record['state'], record.get('error')), ('completed', None))
        self.assertEqual(set(record['result']), {'id'})
        return self.call('preview_skill', record['result'])

    def failure(self, address, code, held=()):
        """Why a fetch failed, `errorData`, with the scratch folder empty but for those held."""
        record = self.ended(self.begin(address))
        self.assertEqual(record['state'], 'failed')
        data = record['errorData']
        self.assertEqual(data['code'], code, record)
        self.assertNotEqual(record['error'], code)
        self.assertNotIn('<raw', json.dumps(record))
        self.assertEqual(self.unpacked(), list(held))
        return record['error'], data

    def asked(self):
        """What was asked of the scripted GitHub since the last time."""
        made = self.github.log()
        del self.github.seen[:]
        return made

    def names(self, made):
        return [each['name'] for each in made['skills']]


class PlaceTests(GitHubCase):
    """From an address to a commit and a folder."""

    def test_each_form_of_address_installs_the_skill_at_its_commit(self):
        at = f'raw.githubusercontent.com/owner/several/{COMMIT}/skills/sums/'
        files = sorted(at + name for name in SUMS)
        commit = f'{REPO}/commits/'
        heads, tags = (f'{REPO}/git/matching-refs/{space}/' for space in ('heads', 'tags'))
        everything = self.github.repositories['owner/several']
        everything.default = 'feature/one'
        for given, ref, kind, questions in (
                ('owner/several', 'feature/one', 'branch', [REPO, commit + 'feature/one']),
                (PAGE + '.git', 'feature/one', 'branch', [REPO, commit + 'feature/one']),
                ('owner/several@main', 'main', 'branch', [heads + 'main', commit + 'main']),
                ('owner/several@feature/one', 'feature/one', 'branch', [heads + 'feature/one', commit + 'feature/one']),
                ('owner/several@v1.0', 'v1.0', 'tag', [heads + 'v1.0', tags + 'v1.0', commit + 'v1.0']),
                ('owner/several@' + COMMIT, COMMIT, 'commit', [commit + COMMIT]),
                ('owner/several@' + COMMIT[:8], COMMIT[:8], 'commit',
                 [heads + COMMIT[:8], tags + COMMIT[:8], commit + COMMIT[:8]]),
                (f'{PAGE}/tree/main/skills/sums', 'main', 'branch', [heads + 'main', commit + 'main']),
                (f'{PAGE}/tree/feature/one/skills/sums', 'feature/one', 'branch', [heads + 'feature', commit + 'feature/one']),
                (f'{PAGE}/tree/release/v2/skills/sums', 'release/v2', 'tag',
                 [heads + 'release', tags + 'release', commit + 'release/v2']),
                (f'{PAGE}/tree/{COMMIT}/skills/sums', COMMIT, 'commit', [commit + COMMIT]),
                (f'{PAGE}/blob/main/skills/sums/SKILL.md', 'main', 'branch', [heads + 'main', commit + 'main']),
                ('https://raw.githubusercontent.com/owner/several/refs/tags/v1.0/skills/sums/SKILL.md', 'v1.0', 'tag',
                 [tags + 'v1.0', commit + 'v1.0'])):
            with self.subTest(given=given):
                made = self.fetch(given)
                asked = self.asked()
                self.assertEqual(asked[:len(questions) + 1], [*questions, LIST])
                found = asked[len(questions) + 1:]
                alone = len(made['skills']) == 1
                if alone:  # and the commit that last changed it, for a check of what is newer (WP-310)
                    self.assertEqual((found[0], sorted(found[1:])),
                                     (f'{REPO}/commits?sha={COMMIT}&path=skills/sums&per_page=1', files))
                else:
                    self.assertEqual((set(self.names(made)), len(found)), ({'sums', 'other', 'third'}, 5))
                before = time.time()
                installed, = self.install(made, 'sums', replace=True)['installed']
                source = installed['skill']['source']
                self.assertLess(abs(before - source.pop('at')), WAIT)
                self.assertEqual(source, {'kind': 'github', 'owner': 'owner', 'repo': 'several', 'ref': ref, 'refKind': kind,
                                          'commit': COMMIT, 'path': 'skills/sums', **({'pathCommit': COMMIT} if alone else {})})
                self.call('discard_skills', {'id': made['id']})
                self.assertEqual(self.unpacked(), [])
        whole = self.call('get_skill', {'place': 'library', 'name': 'sums'})
        self.assertEqual((whole['source']['commit'], whole['changedSinceInstall']), (COMMIT, False))
        folder = os.path.join(self.library, 'sums')
        self.assertEqual(sorted(os.listdir(folder)), ['SKILL.md', 'data', 'scripts'])
        with open(os.path.join(folder, 'data', 'a b#?.txt'), 'rb') as file:
            self.assertEqual(file.read(), b'x')

    def test_what_is_not_there_is_said(self):
        said, _data = self.failure('owner/none', 'github_repository')
        self.assertEqual(said, 'GitHub has no repository owner/none, or it is private: Tureen reads public repositories alone.')
        self.assertEqual(self.asked(), ['api.github.com/repos/owner/none'])
        for given in ('owner/none@main', 'owner/none@' + COMMIT, 'https://github.com/owner/none/tree/main/x'):
            self.failure(given, 'github_repository')
        self.github.repositories['owner/several'].private = True
        self.failure('owner/several', 'github_repository')
        self.github.repositories['owner/several'].private = False
        self.assertEqual(self.failure('owner/several@gone', 'github_ref')[0], 'owner/several has no branch, tag or commit gone.')
        self.failure('owner/several@' + 'e' * 40, 'github_ref')
        self.assertEqual(self.failure(f'{PAGE}/tree/gone/skills/sums', 'github_rest')[0],
                         'No branch or tag of owner/several begins gone/skills/sums.')

    def test_a_branch_moved_since_the_commit_was_asked_changes_nothing(self):
        made = self.github.repositories['owner/several']
        made.files[OTHER] = [Entry('nothing', b'')]
        real, moved = self.github.tree, []

        def tree(found, sha, whole):
            made.branches['main'] = OTHER
            moved.append(sha)
            return real(found, sha, whole)
        with patch.object(self.github, 'tree', tree):
            found = self.fetch('owner/several@main')
        self.assertEqual((moved, len(found['skills'])), ([COMMIT], 3))
        self.assertEqual({each['source']['commit'] for each in found['skills']}, {COMMIT})

    def test_a_repository_renamed_is_followed_and_kept_by_its_name_now(self):
        to = 'https://api.github.com/repositories/17'
        self.github.repositories['owner/new'] = several()
        whole = json.dumps({'full_name': 'owner/new', 'private': False, 'default_branch': 'main'}).encode()
        self.github.answers = {
            ('api.github.com', '/repos/owner/old'): (301, {'Location': to}, b''),
            ('api.github.com', '/repositories/17'): (200, {}, whole),
            ('api.github.com', '/repos/owner/old/git/matching-refs/heads/main'): (301, {'Location': f'{to}/heads'}, b''),
            ('api.github.com', '/repositories/17/heads'): (200, {}, b'[{"ref": "refs/heads/main"}]'),
            ('api.github.com', '/repos/owner/old/commits/main'): (301, {'Location': f'{to}/main'}, b''),
            ('api.github.com', '/repositories/17/main'): (200, {}, COMMIT.encode())}
        for given in ('owner/old', 'https://github.com/owner/old/tree/main'):
            with self.subTest(given=given):
                made = self.fetch(given)
                self.assertEqual({(each['source']['owner'], each['source']['repo']) for each in made['skills']},
                                 {('owner', 'new')})


class FileTests(GitHubCase):
    """What is fetched, and what is refused before it is."""

    def files(self):
        """The files asked for since the last time, below the commit; and whether an archive was."""
        asked = self.asked()
        start = f'/{COMMIT}/'
        return (sorted(each.partition(start)[2] for each in asked if each.startswith('raw.')),
                any(each.startswith('codeload.') for each in asked))

    def test_several_skills_are_offered_and_no_other_file_is_fetched(self):
        made = self.fetch('owner/several')
        self.assertEqual({each['folder']: each['name'] for each in made['skills']},
                         {'skills/sums': 'sums', 'skills/other': 'other', 'deep/er/third': 'third'})
        self.assertEqual({each['source']['path'] for each in made['skills']}, {'skills/sums', 'skills/other', 'deep/er/third'})
        self.assertEqual(self.files(), (['deep/er/third/SKILL.md', 'skills/other/SKILL.md',
                                         *(f'skills/sums/{name}' for name in SUMS)], False))
        self.assertEqual((made['name'], made['refused'], made['more']), ('several', [], 0))
        whole = self.call('preview_skill', {'id': made['id'], 'name': 'sums'})
        self.assertEqual((whole['folder'], whole['hasScripts']), ('skills/sums', True))

    def test_a_folder_of_several_offers_those_under_it_alone(self):
        made = self.fetch(f'{PAGE}/tree/main/skills')
        self.assertEqual({each['folder'] for each in made['skills']}, {'skills/sums', 'skills/other'})
        self.assertNotIn('deep/er/third/SKILL.md', self.files()[0])

    def test_a_skill_at_the_top_has_its_own_name_or_the_repository_s(self):
        self.github.repositories['owner/adder'] = repository(*skill('', 'sums'), Entry('more/x', b'x'))
        self.github.repositories['owner/bare'] = repository(*skill('', None))
        made = self.fetch('owner/adder')
        self.assertEqual([(each['name'], each['folder'], each['source']['path']) for each in made['skills']], [('sums', '', '')])
        whole = self.call('preview_skill', {'id': made['id'], 'name': 'sums'})
        self.assertNotIn('name_not_folder', [note['code'] for note in whole['warnings']])
        self.assertEqual(self.names(self.fetch('owner/bare')), ['bare'])
        self.github.repositories['owner/bare'].cut = True
        self.assertEqual(self.names(self.fetch('owner/bare')), ['bare'])  # never by the archive's own folder

    def test_a_cut_list_falls_back_to_the_archive_and_gives_the_same(self):
        self.github.repositories['owner/several'].cut = True
        made = self.fetch('owner/several')
        self.assertEqual(self.asked(), [REPO, f'{REPO}/commits/main', LIST,
                                        f'codeload.github.com/owner/several/zip/{COMMIT}'])
        self.assertEqual({each['source']['path'] for each in made['skills']}, {'skills/sums', 'skills/other', 'deep/er/third'})
        self.assertEqual({each['folder'] for each in made['skills']}, {'skills/sums', 'skills/other', 'deep/er/third'})
        self.assertEqual(unpacking.ARCHIVE_MOST, 50 * 1024 * 1024)
        with patch.object(github, 'ARCHIVE_MOST', 100):
            said, _data = self.failure('owner/several', 'archive_too_large', self.unpacked())
        self.assertEqual(said, 'This archive is larger than 50 MiB.')

    def test_a_folder_of_a_repository_whose_list_is_cut_is_found_by_its_levels(self):
        self.github.repositories['owner/several'].cut = True
        made = self.fetch(f'{PAGE}/tree/main/skills/sums')
        asked = self.asked()
        self.assertEqual((len([each for each in asked if '/git/trees/' in each]), self.names(made)), (4, ['sums']))
        self.assertFalse(any(each.startswith('codeload') for each in asked))
        self.failure(f'{PAGE}/tree/main/nowhere/x', 'github_path_no_skill', self.unpacked())
        with patch.object(github, 'ANSWER_MOST', 500):  # the whole list is too long, a level is not
            self.github.repositories['owner/several'].cut = False
            self.failure('owner/several', 'github_too_many', self.unpacked())

    def test_a_folder_with_no_skill_names_those_there_are(self):
        said, data = self.failure(f'{PAGE}/tree/main/docs', 'github_path_no_skill')
        self.assertIn('There is no skill in docs: no folder there has a SKILL.md.', said)
        for path in ('skills/sums', 'skills/other', 'deep/er/third'):
            self.assertIn(path, said)
        self.assertEqual(data['facts']['more'], 0)
        self.assertEqual(self.files(), ([], False))
        self.github.repositories['owner/many'] = repository(*(each for number in range(12)
                                                              for each in skill(f's{number}', f's{number}')))
        _said, data = self.failure('https://github.com/owner/many/tree/main/docs', 'github_path_no_skill')
        self.assertEqual((len(data['facts']['folders']), data['facts']['more']), (10, 2))
        self.github.repositories['owner/none'] = repository(Entry('README.md', b'x'))
        self.failure('owner/none', 'github_no_skill')

    def test_a_skill_past_a_limit_is_refused_before_a_file_is_fetched(self):
        many = {f'f{number}': b'' for number in range(256)}
        for code, more in (('link', [link('sums/way')]), ('file_too_large', [Entry('sums/big', b'x' * 11)]),
                           ('skill_too_large', [Entry('sums/a', b'x' * 9), Entry('sums/b', b'x' * 9)]),
                           ('too_many_files', [Entry(f'sums/{name}', data) for name, data in many.items()]),
                           ('entry_backslash', [Entry('sums/a\\b', b'')]), ('entry_control', [Entry('sums/a\x01', b'')]), ('submodule', [])):
            with self.subTest(code=code):
                self.github.repositories['owner/bad'] = repository(
                    Entry('sums/SKILL.md', b'x' * 5), *more,
                    submodules=('sums/lib',) if code == 'submodule' else ())
                with patch.object(github, 'FILE_MOST', 10), patch.object(github, 'BYTES_MOST', 15):
                    said, data = self.failure('https://github.com/owner/bad/tree/main/sums', code)
                self.assertEqual(self.files(), ([], False))
                self.assertEqual([each['folder'] for each in data['refused']], ['sums'])
        self.assertEqual((github.FILE_MOST, github.BYTES_MOST, github.FILES_MOST), (1024 ** 2, 8 * 1024 ** 2, 256))

    def test_one_refused_leaves_the_others_and_all_are_held_to_one_bound(self):
        self.github.repositories['owner/mixed'] = repository(*skill('good', 'good'), *skill('bad', 'bad'), link('bad/way'),
                                                             Entry('good/.git/x', b'x'))
        made = self.fetch('owner/mixed')
        self.assertEqual((self.names(made), made['refused'], made['left']),
                         (['good'], [{'folder': 'bad', 'reason': {'code': 'link', 'facts': {'file': 'way'}}}], ['good/.git']))
        self.assertEqual(self.files(), (['good/SKILL.md'], False))
        with patch.object(skill_imports, 'UNPACKED_MOST', 150):
            made = self.fetch('owner/several')
        self.assertEqual({each['reason']['code'] for each in made['refused']}, {'unpacks_too_large'})
        self.assertEqual(len(made['skills']) + len(made['refused']), 3)
        self.github.repositories['owner/worse'] = repository(*skill('a', 'a'), link('a/x'), *skill('b', 'b'), link('b/x'))
        said, data = self.failure('owner/worse', 'none_taken', self.unpacked())
        self.assertEqual(said, 'None of the skills found can be taken.\na: It holds a link: x.\nb: It holds a link: x.')

    def test_a_script_keeps_its_mode_and_a_file_that_is_not_as_said_ends_it(self):
        self.github.repositories['owner/runs'] = repository(*skill('sums'), Entry('sums/go', b'x', stat.S_IFREG | 0o755))
        self.install(self.fetch('owner/runs'))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.library, 'sums', 'go')).st_mode) & 0o111, 0o111)
        at = ('raw.githubusercontent.com', f'/owner/runs/{COMMIT}/sums/go')
        for body in (b'', b'xx', b'x' * 200000):
            self.github.answers = {at: (200, {}, body)}
            self.failure('owner/runs', 'github_size')

    def test_the_zip_made_is_one_folder(self):
        made = io.BytesIO()
        with github.Client(Gio.Cancellable()) as client:
            place = client.place(github_address.parse(f'{PAGE}/tree/main/skills/sums'))
            found = client.look(place, 1000)
            client.files(place, found.files, made, lambda _done, _all: None)
        with zipfile.ZipFile(made) as held:
            self.assertEqual({name.split('/')[0] for name in held.namelist()}, {'repository'})


class AnswerTests(GitHubCase):
    """GitHub refusing, sending on, or not answering."""

    def at(self, status, headers=None, body=b'{"message": "<raw words>"}'):
        self.github.answers = {('api.github.com', '/repos/owner/several'): (status, headers or {}, body)}

    def test_the_hour_s_questions_used_up_is_said_with_when_it_ends(self):
        for status in (403, 429):
            self.github.left = 1
            self.at(status)
            said, data = self.failure('owner/several', 'github_hour')
            ends = time.strftime('%H:%M', time.localtime(self.github.reset))
            self.assertEqual(said, 'GitHub answers about 60 questions an hour for one address with no key, and those are used '
                                   f'up. It answers again at {ends}.')
            self.assertEqual(data['github'], {'remaining': 0, 'reset': self.github.reset})

    def test_what_is_left_of_the_hour_is_told(self):
        made = self.fetch('owner/several')
        self.assertEqual(made['github'], {'remaining': 57, 'reset': self.github.reset})
        self.assertIn('GitHub answers 57 more questions before ', words.hour_words(made['github']))
        self.github.reset = int(time.time()) - 5
        self.assertNotIn('github', self.fetch('owner/several'))  # that hour is over
        self.assertNotIn('github', self.unpack(*skill('sums')))

    def test_a_pause_and_any_other_refusal(self):
        self.at(403, {'retry-after': '41'})
        self.assertEqual(self.failure('owner/several', 'github_pause')[0], 'GitHub asks for a pause: try again in 41 seconds.')
        for status in (403, 429, 500, 502, 204, 418):
            self.at(status, body=b'' if status == 204 else b'<raw words>')
            self.assertEqual(self.failure('owner/several', 'github_answered')[0],
                             f'api.github.com refused the request, with the code {status}.')

    def test_an_answer_that_is_not_as_it_should_be(self):
        for body in (b'<raw>', b'[]', b'{}', b'\xff', b'[' * 100000, b'{"full_name": "a/../b", "private": false, "default_branch": "x"}',
                     b'{"full_name": "owner/several", "private": false, "default_branch": ""}',
                     b'{"full_name": "owner/several", "private": false, "default_branch": "../../x"}'):
            self.at(200, body=body)
            self.failure('owner/several', 'github_unclear')
        self.github.answers = {('api.github.com', '/repos/owner/several/commits/main'): (200, {}, b'<raw> no commit')}
        self.failure('owner/several', 'github_unclear')
        for tree in (b'{}', b'{"tree": [{"path": 3}], "truncated": false}', b'{"tree": null, "truncated": false}',
                     json.dumps({'tree': [{'path': '../x/SKILL.md', 'mode': '100644', 'type': 'blob', 'sha': COMMIT, 'size': 1}],
                                 'truncated': False}).encode()):
            self.github.answers = {('api.github.com', f'/repos/owner/several/git/trees/{COMMIT}?recursive=1'): (200, {}, tree)}
            self.failure('owner/several', 'github_unclear')

    def test_a_redirect_elsewhere_ends_it_and_nothing_is_sent_there(self):
        for to, host in (('https://evil.example/x', 'evil.example'), ('https://github.com/owner/several', 'github.com'),
                         ('https://api.github.com.evil.example/', 'api.github.com.evil.example'),
                         ('//127.0.0.1/x', '127.0.0.1'), ('http://evil.example/', 'evil.example')):
            self.at(302, {'Location': to})
            said, _data = self.failure('owner/several', 'github_elsewhere')
            self.assertEqual(said, f'GitHub sent the request on to {host}, which is not one of GitHub’s names Tureen fetches '
                                   'from.')
        for to in ('http://api.github.com/x', 'https://api.github.com:8443/x', 'https://me@api.github.com/x', 'file:///etc/x', ''):
            self.at(302, {'Location': to})
            self.failure('owner/several', 'github_unclear')
        self.assertEqual(set(self.asked()), {REPO})

    def test_one_among_the_three_is_followed_five_times_at_most(self):
        whole = json.dumps({'full_name': 'owner/several', 'private': False, 'default_branch': 'main'}).encode()
        host = 'codeload.github.com'
        self.github.answers = {
            ('api.github.com', '/repos/owner/several'): (307, {'Location': f'https://{host}/one'}, b''),
            (host, '/one'): (302, {'Location': 'https://raw.githubusercontent.com/two'}, b''),
            ('raw.githubusercontent.com', '/two'): (200, {}, whole)}
        self.fetch('owner/several')
        self.github.answers = {('api.github.com', '/repos/owner/several'): (302, {'Location': '/repos/owner/several'}, b'')}
        self.asked()
        self.failure('owner/several', 'github_unclear', self.unpacked())
        self.assertEqual(len(self.asked()), 6)

    def test_a_name_not_found_a_local_address_and_a_certificate_not_trusted(self):
        reach = self.github.reach
        reach.found = ()
        self.assertEqual(self.failure('owner/several', 'github_unreached')[0],
                         'GitHub cannot be reached: api.github.com did not answer.')
        for address in ('127.0.0.1', '10.0.0.7', '::1', '169.254.1.1', '192.168.1.1'):
            reach.found = ('93.184.216.34', address)
            self.failure('owner/several', 'github_local')
        reach.found, trust, reach.trust = ('93.184.216.34',), reach.trust, None  # the system's
        self.failure('owner/several', 'github_certificate')
        self.assertEqual(self.github.seen, [])
        reach.trust = trust
        with patch.object(reach, 'port', 1):
            self.failure('owner/several', 'github_unreached')

    def test_one_too_slow_is_ended(self):
        self.github.hold = threading.Event()
        with patch.object(github, 'REQUEST_SECONDS', 1.0):
            said, _data = self.failure('owner/several', 'github_slow')
        self.assertEqual(said, 'GitHub was too slow: api.github.com did not answer in time.')
        with patch.object(github, 'SECONDS', 0.5):
            self.failure('owner/several', 'github_late')


class EndingTests(GitHubCase):
    """However it ends the scratch folder is empty."""

    def held_at(self, start):
        """A job held at the first request to a name that begins so; its id."""
        self.github.hold, self.github.held = threading.Event(), lambda name, _path: name.startswith(start)
        made = self.begin('owner/several')
        self.assertTrue(self.github.reached.wait(WAIT))
        return made

    def test_a_cancel_ends_it_at_a_question_a_file_and_the_archive(self):
        for start in ('api', 'raw', 'codeload'):
            with self.subTest(at=start):
                self.github.repositories['owner/several'].cut = start == 'codeload'
                self.github.reached.clear()
                job = self.held_at(start)
                began = time.monotonic()
                self.engine.cancel_job({'id': job})
                record = self.ended(job)
                self.assertEqual((record['state'], 'result' in record), ('canceled', False))
                self.assertLess(time.monotonic() - began, 5)
                self.github.hold.set()
                until(lambda: self.unpacked() == [], WAIT)
                inner = getattr(self.engine, 'inner', self.engine)
                self.assertEqual((inner._skill_imports, inner._skill_imports_size), ({}, 0))

    def test_a_cancel_as_it_completes_lets_the_preview_go(self):
        inner = getattr(self.engine, 'inner', self.engine)
        real, asked = inner._import_skills, []

        def late(*args, **more):
            made = real(*args, **more)
            args[-1].cancel()  # the job's, once all was done
            asked.append(made)
            return made
        with patch.object(inner, '_import_skills', late):
            record = self.ended(self.begin('owner/several'))
        self.assertEqual((record['state'], len(asked)), ('canceled', 1))
        until(lambda: self.unpacked() == [], WAIT)

    def test_the_engine_s_stop_ends_it(self):
        self.held_at('raw')
        self.engine.stop()
        until(lambda: not os.path.exists(self.scratch) or self.unpacked() == [], WAIT)

    def test_a_job_says_nothing_of_whose_repository_it_is_until_it_fails(self):
        job = self.held_at('raw')
        self.assertNotIn('several', json.dumps(self.job(job)))
        self.assertEqual((self.job(job)['kind'], self.job(job)['title']), ('skillFetch', 'Skill from GitHub'))
        self.assertEqual(self.job(job)['status'], 'Fetching 0 of 5 files…')
        self.github.hold.set()
        self.assertNotIn('several', json.dumps(self.ended(job)))

    def test_a_bad_address_begins_no_job(self):
        before = self.engine.list_jobs({})
        for given, said in (('git@github.com:owner/repo.git', 'Tureen fetches over HTTPS: give the repository’s address on '
                             'github.com.'),
                            ('https://gitlab.com/owner/repo', 'Tureen fetches skills from GitHub alone in this version, and not '
                             'from gitlab.com.')):
            self.assertEqual(str(self.refused(self.call, 'fetch_skills', {'address': given})), said)
        self.assertEqual(self.engine.list_jobs({}), before)

    def test_what_is_said_of_one_installed(self):
        made = self.fetch(f'{PAGE}/tree/main/skills/sums')
        installed, = self.install(made)['installed']
        said = installed['skill']['source']
        self.assertEqual(words.source_words(said), f'github.com/owner/several, skills/sums, at {COMMIT} (branch main)')
        self.assertEqual(words.kept_marks(installed['skill']), ['from github.com/owner/several'])
        self.assertEqual(words.source_words({**said, 'path': '', 'ref': 'v1', 'refKind': 'tag'}),
                         f'github.com/owner/several, at {COMMIT} (tag v1)')
        self.assertEqual(words.source_words({**said, 'ref': COMMIT, 'refKind': 'commit'}),
                         f'github.com/owner/several, skills/sums, at {COMMIT}')


engine_modes.over_socket(globals(), SkillCase, {})


class GitHubAccessTests(GitHubCase):
    """Over the socket alone: who may fetch, and whose the preview is."""
    connect = SkillAccessTests.connect

    def test_a_marked_connection_fetches_nothing_and_a_preview_is_its_connection_s(self):
        marked, watched = self.connect(True, 'command')
        with self.assertRaises(ClientNotPermittedError):
            marked.fetch_skills({'address': 'owner/several'})
        self.assertEqual(self.github.seen, [])
        command, checker = self.connect(False, 'command')
        job = command.fetch_skills({'address': 'owner/several'})['jobId']
        other, _checker = self.connect(False, 'window')
        until(lambda: other.get_job({'id': job})['state'] == 'completed', WAIT)
        result = other.get_job({'id': job})['result']
        with self.assertRaises(SkillNotFoundError):
            other.preview_skill(result)
        self.assertEqual(len(command.preview_skill(result)['skills']), 3)
        command.close()
        until(lambda: self.unpacked() == [], WAIT)
        watched.assertClean(self)
        checker.assertClean(self)

    def test_a_connection_that_closes_ends_its_fetch(self):
        command, _checker = self.connect(False, 'command')
        self.github.hold, self.github.held = threading.Event(), lambda name, _path: name.startswith('raw')
        job = command.fetch_skills({'address': 'owner/several'})['jobId']
        self.assertTrue(self.github.reached.wait(WAIT))
        command.close()
        self.assertEqual(self.ended(job)['state'], 'canceled')
        until(lambda: self.unpacked() == [], WAIT)


@unittest.skipUnless(OPENSSL, 'openssl makes the certificates of this test')
class DaemonTests(DaemonCase):
    """A daemon in a process of its own."""

    def fetched(self, *extra):
        client = self.attach(extra=extra, kind='window')
        job = own.result('skills/fetch', client.call('skills/fetch', {'address': 'owner/several'}, WAIT))['jobId']
        until(lambda: client.call('jobs/get', {'id': job}, WAIT)['state'] in ENDED, WAIT)
        return client, client.call('jobs/get', {'id': job}, WAIT)

    def test_without_the_option_it_connects_to_nothing(self):
        served = GitHub(self, several=several())
        with patch.dict(os.environ):
            os.environ.pop(github.TESTS)  # it says so itself, whatever it was given
            _client, record = self.fetched()
        self.assertEqual((record['state'], record['error']),
                         ('failed', 'A test reaches GitHub at a server of its own alone (tests/github_kit.py)'))
        self.assertEqual(served.seen, [])

    def test_with_it_a_skill_is_fetched_from_the_test_s_server(self):
        served = GitHub(self, several=several())
        client, record = self.fetched('--github', served.option)
        self.assertEqual((record['state'], record.get('error')), ('completed', None))
        self.assertEqual(len(client.call('skills/preview', record['result'], WAIT)['skills']), 3)
        self.assertEqual(served.log()[0], REPO)


if __name__ == '__main__':
    unittest.main()
