#!/usr/bin/env python3
"""The stamp of a build: a hash of what it installs under `tureen` (the Python sources, the engine's schema, the skills
of its own, Mermaid), by which a daemon and its client tell whether they are the same build of one version (`engine.attach.BUILD`).

    python3 tools/build_stamp.py SOURCES OUTPUT FILE...

`src/meson.build` runs it with every file of its lists and installs OUTPUT beside them as `build-stamp`. It hashes each
file's path below SOURCES (the same as its path once installed) and its bytes, in the order of the paths: no time, no
folder's name and nothing an earlier install left, so that the same sources give the same stamp on any machine."""
import hashlib
import os
import sys

# Of SHA-256's 64 characters of hex: 128 bits, far more than two builds need to differ.
LENGTH = 32


def stamp(sources: str, files) -> str:
    named = sorted((os.path.relpath(path, sources).replace(os.sep, '/'), path) for path in files)
    made = hashlib.sha256()
    for name, path in named:
        with open(path, 'rb') as file:
            held = file.read()
        made.update(b'%s\0%d\0' % (name.encode(), len(held)))
        made.update(held)
    return made.hexdigest()[:LENGTH]


def main(argv) -> int:
    if len(argv) < 3:
        print('usage: build_stamp.py SOURCES OUTPUT FILE...', file=sys.stderr)
        return 2
    with open(argv[1], 'w', encoding='ascii') as file:
        file.write(stamp(argv[0], argv[2:]))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
