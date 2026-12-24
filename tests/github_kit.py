"""A scripted GitHub for the tests of a skill's import from there (step 13, WP-308): `outside_kit`'s server in the place of the
three names `skills.github` connects to. **No test ever reaches GitHub.**

It answers as the module says GitHub does, from what a test gives it (`Repository`), small and made here. Every request is
kept (`seen`), and at the test's end each is held to the three names and to the headers that may be sent, word for word: so
that every test that uses it proves nothing else leaves.

A daemon in a process of its own is pointed at it by `daemon_child.py --github PORT:CERTIFICATE` (`option`), which `aim`
reads."""
import hashlib
import json
import stat
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, unquote

import outside_kit
from archive_kit import Entry, archive, skill
from outside_kit import Scripted
from src.skills import github

COMMIT = 'c0ffee' + '0' * 34
OTHER = 'beef' + '1' * 36
# What may be sent, whole: to every name, and to the API beside it.
SENT = {'user-agent': {'Tureen'}, 'connection': {'Keep-Alive'}}
ASKED = {'accept': {'application/vnd.github+json', 'application/vnd.github.sha'}, 'x-github-api-version': {'2022-11-28'}}


def aim(option: str) -> None:
    """Point this process, a test's daemon, at the server a test's `option` names."""
    outside_kit.aim(github, github.NAMES, option)


@dataclass
class Repository:
    """What the scripted GitHub has of one: `files`, of each commit, as `archive_kit.Entry`s (a mode of a link or a script
    kept); `submodules`, paths; `cut`, that its whole list is cut short; `changes`, for each commit the commits it is reached
    from, itself first, each with the paths it changed: with none given a commit changed everything in it."""
    files: dict
    branches: dict = field(default_factory=lambda: {'main': COMMIT})
    tags: dict = field(default_factory=dict)
    default: str = 'main'
    private: bool = False
    submodules: tuple = ()
    cut: bool = False
    top: str = 'repo-c0ffee0'
    changes: dict = field(default_factory=dict)


def repository(*entries, **more) -> Repository:
    return Repository({COMMIT: list(entries)}, **more)


def several() -> Repository:
    """One of three skills, a file outside them, and a branch and a tag named with a slash."""
    return repository(*skill('skills/sums', more={'scripts/add.py': b'print(1 + 1)\n', 'data/a b#?.txt': b'x'}),
                      *skill('skills/other', 'other'), *skill('deep/er/third', 'third'), Entry('README.md', b'# Read me\n'),
                      branches={'main': COMMIT, 'feature/one': COMMIT, 'feature': OTHER, 'feature/one-more': OTHER},
                      tags={'v1.0': COMMIT, 'release/v2': COMMIT})


class GitHub(Scripted):
    """The server, for the length of `case`. `answers` holds (status, headers, body), by (name, path), given in place of what
    the repositories say."""

    def __init__(self, case, **repositories):
        self.repositories = {f'owner/{name}': made for name, made in repositories.items()}
        self.answers: dict = {}
        self.left, self.reset = 60, int(time.time()) + 1800
        super().__init__(case, github, github.NAMES)

    def may(self, name):
        return {**SENT, **(ASKED if name == github.API else {})}

    def made(self, name, path, headers):
        status, given, body = self.answers.get((name, path)) or self.told(name, path, headers.get('accept'))
        if name == github.API:
            self.left = max(0, self.left - 1)
            given = {'x-ratelimit-limit': '60', 'x-ratelimit-remaining': str(self.left),
                     'x-ratelimit-reset': str(self.reset), **given}
        return status, given, body

    def told(self, name, path, accept) -> tuple:
        """What the repositories say; (status, headers, body)."""
        none = 404, {}, b'{"message": "Not Found: <raw words>"}'
        path, _mark, query = path.partition('?')
        parts = [unquote(part) for part in path.split('/')[1:]]
        if name == github.API:
            if parts[:1] != ['repos']:
                return none
            parts = parts[1:]
        found = self.repositories.get('/'.join(parts[:2]))
        if found is None or found.private:
            return none
        rest = parts[2:]
        if name == github.FILES:
            path = '/'.join(rest[1:])
            return next(((200, {}, entry.data) for entry in found.files.get(rest[0], ()) if entry.name == path), none)
        if name == github.ARCHIVES:
            files = [Entry(f'{found.top}/{entry.name}', entry.data, entry.mode) for entry in found.files[rest[1]]]
            return 200, {'Content-Type': 'application/zip'}, archive(*files)
        if not rest:
            return self.json({'full_name': '/'.join(parts[:2]), 'private': False, 'default_branch': found.default})
        if rest == ['commits']:
            return self.changed(found, {key: value for key, (value,) in parse_qs(query, strict_parsing=True).items()}) or none
        if rest[0] == 'commits':
            ref = '/'.join(rest[1:])
            sha = found.branches.get(ref) or found.tags.get(ref) or next(
                (sha for sha in found.files if len(ref) >= 7 and sha.startswith(ref)), None)
            if sha is None or accept != github.SHA:
                return 422, {}, b'{"message": "No commit found"}'
            return 200, {}, sha.encode()
        if rest[:2] == ['git', 'matching-refs']:
            names = {'heads': found.branches, 'tags': found.tags}[rest[2]]
            return self.json([{'ref': f'refs/{rest[2]}/{each}', 'object': {'sha': sha, 'type': 'commit'}}
                              for each, sha in names.items() if each.startswith('/'.join(rest[3:]))])
        if rest[:2] == ['git', 'trees']:
            return self.tree(found, rest[2], query == 'recursive=1') or none
        return none

    def changed(self, found, asked) -> Optional[tuple]:
        """The commits that changed a path, the newest first: at most one is ever asked for."""
        assert set(asked) <= {'sha', 'path', 'per_page'} and asked['per_page'] == '1', asked
        sha, path = found.branches.get(asked['sha'], asked['sha']), asked.get('path')
        if sha not in found.files:
            return None
        made = found.changes.get(sha) or [(sha, [entry.name for entry in found.files[sha]])]
        return self.json([{'sha': each} for each, paths in made
                          if path is None or any(f'{one}/'.startswith(f'{path}/') for one in paths)][:1])

    @staticmethod
    def json(value) -> tuple:
        return 200, {'Content-Type': 'application/json'}, json.dumps(value).encode()

    def tree(self, found, sha, whole) -> Optional[tuple]:
        def named(path):
            return hashlib.sha1(path.encode()).hexdigest()
        top = ''
        files = found.files.get(sha)
        if files is None:
            files = found.files[COMMIT]
            top = next((each for each in self._folders(files) if named(each) == sha), None)
            if top is None:
                return None
            top += '/'
        tree = [{'path': each[len(top):], 'mode': '040000', 'type': 'tree', 'sha': named(each)}
                for each in self._folders(files) if each.startswith(top)]
        for entry in files:
            if entry.name.startswith(top):
                mode = '100644' if entry.mode is None else '120000' if stat.S_ISLNK(entry.mode) else f'{entry.mode:06o}'
                tree.append({'path': entry.name[len(top):], 'mode': mode, 'type': 'blob', 'sha': named(entry.name),
                             'size': len(entry.data)})
        tree += [{'path': each[len(top):], 'mode': '160000', 'type': 'commit', 'sha': OTHER} for each in found.submodules
                 if each.startswith(top)]
        if not whole:
            tree = [each for each in tree if '/' not in each['path']]
        cut = found.cut and whole and not top
        return self.json({'sha': sha, 'tree': tree[:1] if cut else tree, 'truncated': cut})

    @staticmethod
    def _folders(files) -> list:
        made: dict = {}
        for entry in files:
            parts = entry.name.split('/')
            made.update(('/'.join(parts[:length]), True) for length in range(1, len(parts)))
        return list(made)
