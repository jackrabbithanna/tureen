"""A search of SkillsMP, a list of the skills somebody found on GitHub (step 13, WP-309). It verifies none of them, and nothing
here says that it does. A skill found there is installed from GitHub, as any is (`skills.github`); nothing of one comes from
SkillsMP. The daemon alone loads this.

**One name is connected to** (`NAME`), over HTTPS (`skills.reaching`). No redirect is followed at all: one is a refusal, and
nothing goes on to where it led, the token least of all.

**What is sent** is one GET a search: the words, the order, the page and `RESULTS` as the address's `q`, `sortBy`, `page` and
`limit`; `Host`, `Connection`, `User-Agent: Tureen` and `Accept: application/json`; and, where the person keeps a token,
`Authorization: Bearer TOKEN`. The token is nowhere else: it is taken out of every text of an answer before that is given on,
shown or logged (`_Hidden`), as a service may say in an error what it was sent. The words are in no log either.

**Bounds:** `REQUEST_SECONDS` for all of it, `ANSWER_MOST` bytes of an answer, counted as they come, `MOST` results of it, and
each field's own.

**What is taken for granted of SkillsMP.** This was written from what its page of documentation is known to say, and proved
against the tests' own server alone. Known: the address, the four fields of a search, the header of the token, and the names of a
result's fields (`name`, `author`, `description`, `stars`, `updatedAt`, `skillUrl`, `githubUrl`). Not known: how the results are
wrapped, how more of them, an error, what is left of the day and when that ends are said. So each of these is looked for in
every form of the table below, in its order. An answer with none of the forms of `RESULTS_IN` is refused as one Tureen does not
know, and its beginning is logged. Where nothing says whether there is more, more is offered after a full page.

What ends a search is `unpacking.Refused`, a code and its facts for `skills.words`, or `unpacking.Stopped`. SkillsMP's own words
are the fact `said`, one line of `SAID_MOST` characters, never markup."""
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Optional
from urllib.parse import quote, quote_plus, urlencode

from ..hidden_text import visible_line
from ..tools.web import pinned
from ..web_import import REDIRECTS
from . import github_address, reaching
from .reaching import PIECE, number
from .unpacking import Refused, Stopped

from gi.repository import Gio, GLib, Soup  # Soup 3, as `web_import` requires it

log = logging.getLogger(__name__)

NAME = 'skillsmp.com'
SEARCH = f'https://{NAME}/api/v1/skills/search'
SORTS = ('stars', 'recent')
RESULTS = 20  # asked for at a time
WORDS_MOST = 200
PAGES_MOST = 1000

# The forms of an answer that are taken; each is the path of a member of its JSON, or a header's name.
RESULTS_IN = (('data', 'skills'), ('skills',), ('data', 'results'), ('results',), ('data', 'items'), ('items',), ('data',),
              ())  # and the answer itself, a bare list
PAGING_IN = (('data', 'pagination'), ('pagination',), ('meta',), ())
HAS_MORE = ('hasNext', 'hasMore', 'has_more')
PAGES, TOTAL = 'totalPages', 'total'
ERROR_IN = (('error',), ())  # each with `code` and `message`; or `error` is a text
LEFT = ('x-ratelimit-daily-remaining', 'x-ratelimit-remaining-day', 'x-ratelimit-remaining')
LIMIT = ('x-ratelimit-daily-limit', 'x-ratelimit-limit')
PAUSE = 'retry-after'  # seconds from now, or a date
# Seconds since 1970, milliseconds where that large, seconds from now where small, or a date.
ENDS = ('x-ratelimit-daily-reset', 'x-ratelimit-reset')
_HEADERS = (*LEFT, *LIMIT, PAUSE, *ENDS)

REQUEST_SECONDS = 30.0
ANSWER_MOST = 1024 * 1024
MOST = 50
NAME_MOST, DESCRIPTION_MOST, SAID_MOST = 100, 300, 200
STARS_MOST = 10 ** 9
_SMALL = 10 ** 9  # a time below this many seconds since 1970 is one from now
_YEAR = 366 * 24 * 3600.0
_PAGE = re.compile(r'https://skillsmp\.com/[!-~]{0,279}')

REACH: Optional[reaching.Reach] = None


def reach() -> reaching.Reach:
    """How SkillsMP is reached; `NoReach` in a process of the tests where none was put in its place."""
    return reaching.placed(REACH, 'SkillsMP', 'tests/skillsmp_kit.py') or reaching.Reach()


@dataclass(frozen=True)
class Found:
    """A page of results: each with `name`, and `author`, `description`, `stars`, `updated` (a date), `page` (SkillsMP's own)
    and `address` (GitHub's) where SkillsMP gave one that is taken; whether there is more; and how many were left out."""
    results: List[dict]
    more: bool
    dropped: int


def words_of(text: str) -> str:
    """The words of a search as they are sent; `Refused` where there are none, or too many."""
    words = ' '.join(text.split())
    if not words:
        raise Refused('skillsmp_empty')
    if len(words) > WORDS_MOST:
        raise Refused('skillsmp_long')
    return words


def page_of(value: Any) -> Optional[str]:
    """A page of SkillsMP's by its address, where it is one."""
    return value if isinstance(value, str) and _PAGE.fullmatch(value) else None


class _Hidden:
    """Texts that are taken out of what an answer says, in each form an address or JSON has them in."""

    def __init__(self, *texts: Optional[str]):
        forms = {form for text in texts if text
                 for form in (text, quote(text, safe='', errors='replace'), quote_plus(text, errors='replace'),
                              json.dumps(text)[1:-1], json.dumps(text)[1:-1].replace('/', '\\/'))}
        self._forms = sorted(forms, key=len, reverse=True)

    def out(self, text: str) -> str:
        for form in self._forms:
            text = text.replace(form, '…')
        return text

    def line(self, value: Any, most: int) -> str:
        """A text of an answer as one line that can be shown; '' for what is no text."""
        if not isinstance(value, str):
            return ''
        line = visible_line(' '.join(self.out(value[:ANSWER_MOST]).split())[:4 * most])
        return line if len(line) <= most else line[:most - 1].rstrip() + '…'


def _at(value: Any, path: Iterable[str]) -> Any:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _whole(value: Any) -> Optional[int]:
    """A whole number that is none below nothing, or None."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _more(answer: Any, page: int, count: int) -> bool:
    """Whether there is a page after this one of `count` results."""
    places = [place for place in (_at(answer, path) for path in PAGING_IN) if isinstance(place, dict)]
    for place in places:
        for key in HAS_MORE:
            if isinstance(place.get(key), bool):
                return place[key]
    for key, reached in ((PAGES, page), (TOTAL, page * RESULTS)):
        for place in places:
            every = _whole(place.get(key))
            if every is not None:
                return every > reached
    return count >= RESULTS


def _result(given: Any, hidden: _Hidden) -> Optional[dict]:
    """A result as it is given on; None for one that has no name."""
    if not isinstance(given, dict):
        return None
    name = hidden.line(given.get('name'), NAME_MOST)
    if not name:
        return None
    updated = reaching.moment(given.get('updatedAt'))
    stars = _whole(given.get('stars'))
    page, address = page_of(given.get('skillUrl')), given.get('githubUrl')
    try:
        github_address.parse(address if isinstance(address, str) else '')
    except Refused:
        address = None
    said = {'author': hidden.line(given.get('author'), NAME_MOST) or None,
            'description': hidden.line(given.get('description'), DESCRIPTION_MOST) or None,
            'stars': stars if stars is not None and stars <= STARS_MOST else None,
            'updated': updated.date().isoformat() if updated is not None and updated.year >= 1970 else None,
            'page': page if page is not None and hidden.out(page) == page else None,
            'address': address if address is not None and hidden.out(address) == address else None}
    return {'name': name, **{key: value for key, value in said.items() if value is not None}}


def _said(body: bytes, hidden: _Hidden) -> str:
    """What the service says of its refusal: its code and its words, where it gives any."""
    try:
        answer = json.loads(body.decode('utf-8'))
    except (ValueError, RecursionError):
        return ''
    for path in ERROR_IN:
        place = _at(answer, path)
        if isinstance(place, dict):
            found = [str(place[key]) for key in ('code', 'message')
                     if isinstance(place.get(key), (str, int)) and str(place[key]).strip()]
            if found:
                return hidden.line(': '.join(found), SAID_MOST)
        elif isinstance(place, str):
            return hidden.line(place, SAID_MOST)
    return ''


def _left(headers: dict) -> Optional[dict]:
    """How many searches are left of the day, and of how many."""
    def first(names: Iterable[str]) -> Optional[int]:
        return next((found for found in (number(headers[name]) for name in names) if found is not None), None)
    remaining, limit = first(LEFT), first(LIMIT)
    if remaining is None:
        return None
    return {'remaining': remaining, **({'limit': limit} if limit is not None and limit >= remaining else {})}


def _ends(headers: dict) -> Optional[int]:
    """When the limit ends, in seconds since 1970; None where SkillsMP gives no time that is to come."""
    now = time.time()
    for name in (PAUSE, *ENDS):
        seconds = number(headers[name])
        if seconds is not None and (name == PAUSE or seconds < _SMALL):
            end: Optional[float] = now + seconds
        else:
            moment = reaching.moment(headers[name])
            end = moment.timestamp() if moment is not None else None
        if end is not None and now <= end <= now + _YEAR:
            return int(end)
    return None


def _refusal(status: int, headers: dict, sent: bool, said: str) -> Refused:
    """What an answer that is no page of results says; `sent`, that a token was."""
    facts: dict = {'said': said} if said else {}
    if status == 400:
        return Refused('skillsmp_words', **facts)
    if status in (401, 403):
        return Refused('skillsmp_token' if sent else 'skillsmp_asks', **facts)
    if status == 404:
        return Refused('skillsmp_moved', **facts)
    if status == 429:
        return Refused('skillsmp_limit', ends=_ends(headers), **facts)
    return Refused('skillsmp_down' if status >= 500 else 'skillsmp_answered', status=status, **facts)


def _asked(url: str, token: Optional[str], stop: Gio.Cancellable) -> tuple:
    """(status, headers, body) of the answer to one request; the body None where it is longer than is taken."""
    there = reach()  # first: with none, nothing is made
    end = time.monotonic() + REQUEST_SECONDS
    try:
        addresses = reaching.addresses(there, NAME)
    except reaching.NotReached as exc:
        raise Refused(f'skillsmp_{exc}') from None
    if stop.is_cancelled():
        raise Stopped()
    session = reaching.session(pinned(NAME, there.port, addresses), there.trust, REQUEST_SECONDS)
    message = Soup.Message.new('GET', url)
    message.set_flags(Soup.MessageFlags.NO_REDIRECT)
    message.get_request_headers().replace('Accept', 'application/json')
    if token is not None:
        message.get_request_headers().replace('Authorization', f'Bearer {token}')
    request = reaching.Request(stop, end - time.monotonic())
    stream, read = None, False
    try:
        stream = session.send(message, request.cancel)
        given = message.get_response_headers()
        headers = {name: given.get_one(name) for name in _HEADERS}
        pieces: list = []
        size = 0
        while size <= ANSWER_MOST and (piece := stream.read_bytes(PIECE, request.cancel).get_data()):
            size += len(piece)
            pieces.append(piece)
        read = size <= ANSWER_MOST
        return int(message.get_status()), headers, b''.join(pieces) if read else None
    except GLib.Error as exc:
        if stop.is_cancelled():
            raise Stopped() from None
        raise Refused(f'skillsmp_{request.fault(exc)}') from None
    finally:
        request.close(stream, read)
        session.abort()


def search(words: str, sort: str, page: int, token: Optional[str], stop: Gio.Cancellable,
           told: Callable[[dict], Any] = lambda _left: None) -> Found:
    """The results of a search, `words` as `words_of` gives them; until `stop` is cancelled. `told` is given what is left of
    the day, `remaining` and `limit`, wherever the answer says it, a refusal's too."""
    url = SEARCH + '?' + urlencode({'q': words, 'sortBy': sort, 'page': page, 'limit': RESULTS}, errors='replace')
    status, headers, body = _asked(url, token, stop)
    left = _left(headers)
    if left is not None:
        told(left)
    if status in REDIRECTS:
        raise Refused('skillsmp_elsewhere')
    hidden = _Hidden(token)
    if status != 200:
        raise _refusal(status, headers, token is not None, _said(body or b'', hidden))
    if body is None:
        raise Refused('skillsmp_large')
    text = body.decode('utf-8', 'replace')
    try:
        answer = json.loads(text)
    except (ValueError, RecursionError):
        answer = None
    given = next((found for found in (_at(answer, path) for path in RESULTS_IN) if isinstance(found, list)), None)
    if given is None:
        log.warning('SkillsMP answered in a form Tureen does not know: %s', _Hidden(token, words).line(text, SAID_MOST))
        raise Refused('skillsmp_form')
    results = [found for found in (_result(each, hidden) for each in given[:MOST]) if found is not None]
    return Found(results, page < PAGES_MOST and _more(answer, page, len(given)), len(given) - len(results))
