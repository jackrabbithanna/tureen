"""Which test files a run takes when the suite is run in parts, as CI's Flatpak jobs run it.

`TUREEN_TEST_PART=K/N` has `tests/run.py` run part K of N. The files are dealt out longest first, each to the part with
the fewest seconds so far, by the seconds each took in CI (`seconds.json`, which `tools/test_seconds.py` writes). Every
file is in exactly one part, and a new file needs no list: until it is recorded it counts as `UNKNOWN` seconds.
`tests/run_core.py` takes the same variable for its own list of files.

`TUREEN_TEST_NAMES` has `tests/run.py` run only the tests it names (`named`): a few tests of a file that takes
minutes, while they are being written. CI never sets it.
"""
import fnmatch
import json
from pathlib import Path
import re
import unittest

UNKNOWN = 5.0


def recorded():
    """The seconds each test file took, by its name."""
    return json.loads((Path(__file__).resolve().parent / 'seconds.json').read_text(encoding='utf-8'))


def parse(text):
    """`K/N` as the two numbers; anything else is refused in words that say what is wanted."""
    wanted = f'TUREEN_TEST_PART is "{text}": it must be K/N with 1 <= K <= N, as in 1/2'
    pieces = text.split('/')
    if len(pieces) != 2 or not all(piece.isascii() and piece.isdigit() for piece in pieces):
        raise ValueError(wanted)
    part, parts = int(pieces[0]), int(pieces[1])
    if not 1 <= part <= parts:
        raise ValueError(wanted)
    return part, parts


def chosen(names, part, parts, seconds=None):
    """The part's files, of every file's name, by the seconds each takes (`recorded` where none are given)."""
    seconds = recorded() if seconds is None else seconds
    took = {name: seconds.get(name, UNKNOWN) for name in names}
    dealt: list = [[] for _part in range(parts)]
    spent = [0.0] * parts
    for name in sorted(took, key=lambda name: (-took[name], name)):
        least = spent.index(min(spent))
        dealt[least].append(name)
        spent[least] += took[name]
    return sorted(dealt[part - 1])


def name_of(suite):
    """The test file a discovered suite came from, or None for one that holds no test."""
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            name = name_of(test)
            if name is not None:
                return name
        else:
            # A file that could not be imported, or that skipped itself whole, is a test the loader made, named for it.
            made = type(test).__module__ == 'unittest.loader'
            return test._testMethodName if made else type(test).__module__
    return None


def select(suite, part, parts):
    """A discovered suite cut to one part: the suite, and the files' names it kept and the names of all."""
    files = [(name_of(child), child) for child in suite]
    names = sorted({name for name, child in files if name is not None})
    kept = set(chosen(names, part, parts))
    return unittest.TestSuite(child for name, child in files if name in kept), sorted(kept), names


def words(text):
    """The words of `TUREEN_TEST_NAMES`: separated by spaces or commas."""
    return [word for word in re.split(r'[\s,]+', text) if word]


def _tests(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _tests(test)
        else:
            yield test


def named(suite, wanted):
    """A suite cut to the tests whose id (`module.Class.method`) holds one of the words `wanted`, or, for a word with
    a `*`, matches it whole, as `unittest -k` reads one: the suite, in the order it had, and how many such tests it
    holds. A test the loader made of a file that could not be imported, or that skipped itself whole, is kept and
    not counted, so that a file that does not load still fails the run."""
    kept, count = [], 0
    for test in _tests(suite):
        if type(test).__module__ == 'unittest.loader':
            kept.append(test)
        elif any(fnmatch.fnmatchcase(test.id(), word) if '*' in word else word in test.id() for word in wanted):
            kept.append(test)
            count += 1
    return unittest.TestSuite(kept), count
