"""Which test files a run takes when the suite is run in parts, as CI's Flatpak jobs run it.

`TUREEN_TEST_PART=K/N` has `tests/run.py` run part K of N. The files' names, sorted, are dealt out in turn, so every
file is in exactly one part, a new file needs no list, and the long files, which sit together by name, are spread.
"""
import unittest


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


def chosen(names, part, parts):
    """The part's files, of every file's name."""
    return sorted(set(names))[part - 1::parts]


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
