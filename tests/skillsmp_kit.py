"""A scripted SkillsMP for the tests of a search there (step 13, WP-309): `outside_kit`'s server in the place of the one name
`skills.skillsmp` connects to. **No test ever reaches SkillsMP.**

It answers with what a test gives it: `results`, in the envelope of `wrap`, with `headers`; or `answer`, whole. Every request
is kept (`seen`), and at the test's end each is held to the name, to the headers that may be sent and to the address a search
has, word for word: so that every test that uses it proves nothing else leaves, and that the token goes in its header alone.

A daemon in a process of its own is pointed at it by `daemon_child.py --skillsmp PORT:CERTIFICATE` (`option`), which `aim`
reads."""
import json
from urllib.parse import parse_qsl, urlsplit

import outside_kit
from outside_kit import Scripted
from src.skills import skillsmp

TOKEN = 'sk_live_test_0123456789abcdef'  # made up; every token of a test holds this
SENT = {'user-agent': {'Tureen'}, 'connection': {'Keep-Alive'}, 'accept': {'application/json'}}


def aim(option: str) -> None:
    """Point this process, a test's daemon, at the server a test's `option` names."""
    outside_kit.aim(skillsmp, {skillsmp.NAME}, option)


def result(name='sums', **more) -> dict:
    """A result as SkillsMP gives it, whose skill is `github_kit.several`'s of that name."""
    return {'name': name, 'author': 'owner', 'description': f'What {name} does.', 'stars': 7, 'updatedAt': '2026-11-02T10:00:00Z',
            'skillUrl': f'https://skillsmp.com/skills/{name}',
            'githubUrl': f'https://github.com/owner/several/tree/main/skills/{name}', **more}


class SkillsMP(Scripted):
    """The server, for the length of `case`."""

    def __init__(self, case, *results):
        self.results = list(results)
        self.wrap = lambda found: {'success': True, 'data': {'skills': found}}
        self.headers: dict = {}
        self.replies: list = []  # (status, headers, body), each given once, in place of the results
        super().__init__(case, skillsmp, {skillsmp.NAME})

    def may(self, name):
        return {**SENT, 'authorization': {f'Bearer {TOKEN}'}}

    def check(self, case):
        super().check(case)
        for _name, path, _headers in self.seen:
            split = urlsplit(path)
            asked = parse_qsl(split.query, keep_blank_values=True)
            case.assertEqual((split.path, [key for key, _value in asked], split.fragment),
                             ('/api/v1/skills/search', ['q', 'sortBy', 'page', 'limit'], ''))
            sort, page, limit = [value for _key, value in asked[1:]]
            case.assertTrue(sort in ('stars', 'recent') and page.isdigit() and limit == '20', path)
            case.assertNotIn(TOKEN, path)

    def queries(self) -> list:
        """(the words, the order, the page, whether a token was sent) of each search so far."""
        return [(*[value for _key, value in parse_qsl(urlsplit(path).query)][:3], 'authorization' in headers)
                for _name, path, headers in self.seen]

    def reply(self, status, body=b'', **headers) -> None:
        """The next answer, whole; a body that is no bytes as JSON. A header's `_` is a `-`."""
        self.replies.append((status, {key.replace('_', '-'): value for key, value in headers.items()},
                             body if isinstance(body, bytes) else json.dumps(body).encode()))

    def made(self, name, path, headers):
        if self.replies:
            return self.replies.pop(0)
        return 200, {'Content-Type': 'application/json', **self.headers}, json.dumps(self.wrap(self.results)).encode()
