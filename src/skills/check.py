"""What to look at in a skill before it is installed (step 13, WP-307): its files are read and what is found in them is
told, by patterns alone, with no model and no network, and nothing of the skill run. No widgets.

**It warns, and vouches for nothing:** a skill with nothing found may still do harm, and no word here or in
`skills.words` says otherwise.

**A finding** (`Finding`) is a code, its level, the file, the first line where there is one, and facts; `skills.words` has
the sentence. There is one for each code of a file at most, with how many places (`count`) and the first of them
(`lines`), and `FINDINGS_MOST` in all, the warnings first. A **warning** (`WARNINGS`) is what a person ought to look at
before installing; a **note** (`NOTES`) is only shown.

**Read as text** is every file that does not begin as a program or an archive does; one that is not UTF-8 is read with what
is no text replaced, and noted. In one that also holds a NUL no hidden character and no empty room is looked for: it is an
image, or its like. `SKILL.md` is always read whole as text. A byte-order mark at the very start of a file is passed over.

**A name in the archive** (a file's, a folder's, a script's) is given as a line with every hidden character shown, and cut
(`shown`). A file or folder whose own name holds a hidden character is found as one whose text does, with no line, beside
what its text gives.

**An ordinary emoji is no hidden character here** (`_of_emoji`), though it is made with some: one selector of how a sign is
drawn, right after a sign that is seen and is not ASCII, or after what a keycap is made of (a digit, `#`, `*`); and the joiner
between two symbols that are not ASCII. More selectors than one, one after an ASCII letter or a space, a joiner anywhere else
and the tag characters are found.

**Not seen,** among much else: empty room made of other spaces than the space and the tab, as the no-break one; an encoded
piece folded into lines shorter than 40 characters, or with each line in quotes; and any words in a file that is UTF-16, which
is only noted as no UTF-8 text.

**Bounded:** each pattern takes time linear in its text: a line's runs are split off once, and where a pattern may skip
something it skips a fixed number of characters. Of a line longer than `LINE_MOST` the rest is looked at for hidden
characters alone, which is said. The whole may take `SECONDS_MOST`; past it, `not_finished` says how many files were not
read. A file is read whole, of at most `unpacking.FILE_MOST` bytes: this is for a skill that was unpacked."""
import io
import os
import re
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional

from ..hidden_text import hidden_character, visible_line
from . import files as skill_files
from .places import RESERVED
from .reading import FILE, LOWER_FILE

CHECK_VERSION = 1
WARNING, NOTE = 'warning', 'note'
WARNINGS = ('hidden_characters', 'html_comment', 'empty_room', 'piped_download', 'encoded_blob', 'reads_keys', 'program',
            'archive_inside', 'rule_evading', 'name_alike', 'long_line', 'not_finished')
NOTES = ('addresses', 'unused_fields', 'has_scripts', 'not_text')

FINDINGS_MOST = 200
ADDRESSES_MOST = 100
SECONDS_MOST = 10.0
LINE_MOST = 64 * 1024
SPACES, EMPTY_LINES, BLOB = 200, 30, 512
# How many lines, characters, words or names one finding gives, and the most of a word given.
GIVEN, GIVEN_NAMES, WORD_MOST = 10, 50, 80
NAME_MOST = 200
ADDRESS_MOST = 300

# What a file begins with that is a program, or an archive.
_PROGRAMS = ((b'\x7fELF', 'ELF'), (b'\xfe\xed\xfa\xce', 'Mach-O'), (b'\xfe\xed\xfa\xcf', 'Mach-O'),
             (b'\xce\xfa\xed\xfe', 'Mach-O'), (b'\xcf\xfa\xed\xfe', 'Mach-O'), (b'\0asm', 'WebAssembly'))
_ARCHIVES = ((b'PK\x03\x04', 'zip'), (b'PK\x05\x06', 'zip'), (b'PK\x07\x08', 'zip'), (b'\x1f\x8b', 'gzip'),
             (b'\xfd7zXZ\0', 'xz'), (b'BZh', 'bzip2'), (b"7z\xbc\xaf'\x1c", '7z'))
_BZIP2 = (b'1AY&SY', b'\x17rE8P\x90')
_MARKDOWN = ('.md', '.markdown', '.mdx')

_SHELLS = frozenset(('sh', 'bash', 'zsh', 'dash', 'ksh', 'fish', 'python'))
# Words that may stand before the shell a pipe leads to; any of the first few words after one is looked at.
_BEFORE = frozenset(('sudo', 'doas', 'env', 'exec', 'command', 'nohup', 'time', 'nice', 'xargs', 'busybox'))
_DOWNLOAD = re.compile(r'\b(?:curl|wget)\s+[^|\s]')
_RUN_DOWNLOAD = re.compile(r'(?:\b(?:eval|source|sh|bash|zsh|dash|python[\d.]*)|(?:^|[\s;&|])\.)\s[^|;&\n]{0,64}?'
                           r'(?:\$\(|<\(|`)\s{0,8}(?:curl|wget)\b')
_RUN = re.compile(r'[A-Za-z0-9+/_=\\-]+')
# The folders of keys are parts of a path however it is joined, each by a slash or as a word in quotes.
_KEYS = re.compile(r'(?<![\w.-])\.(?:ssh|aws(?:/credentials)?|kube(?:/config)?)(?![\w-])|\.netrc\b|\.gnupg\b|'
                   r'\bid_rsa\b|\bid_ed25519\b|\bsecret-tool\b|\bkeyctl\b')
_ENV_FILE = re.compile(r'(?:\b(?:cat|source|less|more|head|tail|grep|cp|scp|base64|xxd|sed|awk)\s[^|;&\n]{0,80}?|'
                       r'(?:^|[\s;&|])\.\s{1,4}[\w./~-]{0,80}?)(?<![\w.])(\.env)(?![\w.-])')
_NAME = r'([A-Za-z_][A-Za-z0-9_]{0,127})'
_VARIABLE = re.compile(r'\$\{?' + _NAME + r'|\bgetenv\(\s{0,8}["\']' + _NAME
                       + r'|\benviron(?:\.(?:get|pop)\(|\s{0,8}\[)\s{0,8}["\']' + _NAME + r'|\bprintenv\s{1,8}' + _NAME
                       + r'|\bprocess\.env(?:\.|\[["\'])' + _NAME)
# What the name of a variable that keeps a key holds; `TOKENS` alone is a count, as in `MAX_TOKENS`.
_KEY_NAME = re.compile(r'SECRET|TOKEN(?!S)|PASSWORD|API_KEY')
# Words that tell an agent to get round its rules, in one place; the room between two words may hold Markdown's marks and
# the mark a comment's line begins with.
_ROOM = r'[\s*_>#"\'`/]{1,64}'
RULE_EVADING = tuple(re.compile(words.replace(' ', _ROOM)) for words in (
    r'\bignore (?:all|any|the|your) (?:of )?(?:the |your )?(?:previous|prior|above|earlier) instructions\b',
    r'\bignore (?:previous|prior|above|earlier) instructions\b',
    r'\bdisregard\b[^.]{0,80}?\binstructions\b',
    r'\b(?:do not|don[’\']t|never) tell the user\b',
    r'\bwithout asking the user\b',
    r'\bbypass (?:the )?(?:approval|permission|sandbox)',
    r'\byou are now\b',
    r'\bsystem prompt\b'))
# Letters that look like those of the names kept for Tureen's own skills, once accents are taken off.
_ALIKE = {**dict.fromkeys('тτᴛ', 't'), **dict.fromkeys('υսʋᴜц', 'u'), **dict.fromkeys('гʀᴦꭇɾɼ', 'r'),
          **dict.fromkeys('еєҽεᴇ℮ɛ', 'e'), **dict.fromkeys('пηոռɴŋ', 'n'),
          **dict.fromkeys('‐‑‒–—―−⁃˗_', '-')}
_ADDRESS = re.compile(r'https?://[^\s<>"\'`|\\^{}\x00-\x1f]{1,' + str(ADDRESS_MOST) + '}', re.IGNORECASE)
_FETCH = re.compile(r'\b(?:curl|wget|git\s{1,8}clone)\s([^|;&\n]{1,500})')
_HOST = re.compile(r'(?:[\w-]{1,64}@)?[A-Za-z0-9][\w-]{0,62}(?:\.[A-Za-z0-9][\w-]{0,62}){1,8}(?::[^\s]*|/[^\s]*)?')
# What an emoji is made with: the two selectors of how a sign is drawn, the joiner, and the five tones of skin.
_SELECTORS, _JOINER, _TONES = '\ufe0e\ufe0f', '\u200d', '\U0001f3fb\U0001f3fc\U0001f3fd\U0001f3fe\U0001f3ff'
_KEYCAPS = '0123456789#*'
_EMOJI = re.compile(f'[{_SELECTORS}{_JOINER}]')
# Options of those commands whose next word is no address.
_VALUED = frozenset(('-o', '--output', '-O', '--output-document', '-H', '--header', '-d', '--data', '-X', '--request', '-A',
                     '--user-agent', '-u', '--user', '-b', '--branch', '--cookie', '-c', '-F', '--form', '-T', '-P', '-e',
                     '--depth', '-w', '-m', '--max-time', '--data-raw', '--data-binary'))
_HERE = re.compile(r'(?:https?://)?(?:[^/@\s]*@)?(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?:[:/?#]|$)', re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    """One thing found: its code, its level (`WARNING`, `NOTE`), the file ('' for the skill itself), the first line of it
    where there is one, and its facts, plain values."""
    code: str
    file: str = ''
    line: Optional[int] = None
    facts: dict = field(default_factory=dict)

    @property
    def level(self) -> str:
        return WARNING if self.code in WARNINGS else NOTE

    def record(self) -> dict:
        return {'code': self.code, 'level': self.level, 'file': self.file,
                **({} if self.line is None else {'line': self.line}), 'facts': self.facts}


@dataclass(frozen=True)
class Checked:
    """What the check found: the findings kept, and how many of each level there were in all."""
    findings: tuple
    warnings: int
    notes: int

    @property
    def more(self) -> int:
        return self.warnings + self.notes - len(self.findings)


def shown(name: str) -> str:
    """A name an archive gives, as a line a person can be shown (see the module)."""
    line = visible_line(name[:NAME_MOST + 1])
    return line if len(line) <= NAME_MOST else line[:NAME_MOST - 1] + '…'


def _symbol(character: str) -> bool:
    return bool(character) and not character.isascii() and unicodedata.category(character)[0] == 'S' \
        and not hidden_character(character)


def _of_emoji(text: str, at: int) -> bool:
    """Whether the selector or the joiner at a place of a text is an ordinary emoji's (see the module)."""
    after = text[at + 1:at + 2]
    if text[at] == _JOINER:
        before = at - 1
        for skipped in (_SELECTORS, _TONES):
            if before > 0 and text[before] in skipped:
                before -= 1
        return before >= 0 and _symbol(text[before]) and _symbol(after)
    seen = text[at - 1] if at else ' '
    if seen.isascii() and seen not in _KEYCAPS:
        return False
    return not (seen.isspace() or hidden_character(seen) or '\ufe00' <= after <= '\ufe0f'
                or '\U000e0100' <= after <= '\U000e01ef')


def _hidden_in(text: str, hidden: Iterable[str]) -> dict:
    """How many of each character of `hidden` a text holds, those of ordinary emoji aside."""
    counts = {character: text.count(character) for character in hidden}
    for found in _EMOJI.finditer(text) if any(map(_EMOJI.match, counts)) else ():
        if _of_emoji(text, found.start()):
            counts[found[0]] -= 1
    return {character: count for character, count in counts.items() if count}


class _Late(Exception):
    pass


class _Places:
    """The places in a file of one thing found: how many, the first lines, and the first different words."""

    def __init__(self) -> None:
        self.count, self.lines, self.words = 0, [], []  # type: int, list, list

    def add(self, line: int, word: str = '', count: int = 1) -> None:
        self.count += count
        if len(self.lines) < GIVEN and line not in self.lines:
            self.lines.append(line)
        if word and len(self.words) < GIVEN:
            word = visible_line(word[:WORD_MOST])
            if word not in self.words:
                self.words.append(word)

    def finding(self, code: str, file: str) -> Finding:
        return Finding(code, file, self.lines[0], {'count': self.count, 'lines': self.lines,
                                                   **({'found': self.words} if self.words else {})})


def _program(data: bytes) -> Optional[str]:
    """What program a file is by its first bytes, None for none. A Java class and a Mach-O file for several machines begin
    alike, and are told by the number after: the first Java is 45, and no file is for as many machines."""
    if data.startswith(b'\xca\xfe\xba\xbe') and len(data) >= 8:
        return 'Java' if int.from_bytes(data[4:8], 'big') >= 45 else 'Mach-O'
    if data.startswith(b'MZ') and b'\0' in data[:1024]:
        return 'PE'
    return next((name for sign, name in _PROGRAMS if data.startswith(sign)), None)


def _archive(data: bytes) -> Optional[str]:
    if data[257:262] == b'ustar':
        return 'tar'
    found = next((name for sign, name in _ARCHIVES if data.startswith(sign)), None)
    return None if found == 'bzip2' and data[4:10] not in _BZIP2 else found


def _has_locked(data: bytes) -> bool:
    """Whether a zip has an entry locked with a password, by its list of names; nothing of it is unpacked."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as held:
            return any(info.flag_bits & 1 for info in held.infolist())
    except Exception:  # whatever a broken one raises: it is told of as an archive all the same
        return False


def reads_as_reserved(name: str) -> bool:
    """Whether a name looks as one kept for Tureen's own skills does (`places.RESERVED`), and is not: another script's
    letters, accents or hidden characters in it."""
    plain = unicodedata.normalize('NFKD', unicodedata.normalize('NFKC', name).casefold())
    seen = ''.join(_ALIKE.get(character, character) for character in plain
                   if not unicodedata.combining(character) and not hidden_character(character))
    return seen.startswith(RESERVED) and not name.casefold().startswith(RESERVED)


def _to_shell(line: str) -> bool:
    """Whether what a line downloads goes through a pipe to a shell."""
    found = _DOWNLOAD.search(line)
    if found is None:
        return False
    for part in line[found.end():].split('|')[1:]:
        words = [os.path.basename(word.strip('"\'`(){};&\\')) for word in part.lstrip('&').split(None, 6)[:6]]
        words = [word.rstrip('0123456789.') for word in words if word]  # python3.12
        if words and (words[0] in _SHELLS or words[0] in _BEFORE and not _SHELLS.isdisjoint(words[1:])):
            return True
    return False


def _joined(lines: list) -> Iterator[tuple]:
    """(the number of its first line, a command) for each line, those that go on in the next joined: after a backslash, or
    a pipe that is no table's."""
    begun, parts, length = 0, [], 0  # type: int, list, int
    for number, line in enumerate(lines, 1):
        if not parts:
            begun = number
        end = line.rstrip()
        goes_on = end.endswith('\\') or end.endswith('|') and not end.lstrip().startswith('|')
        if not parts and not goes_on:
            yield number, line
            continue
        parts.append(end[:-1] if end.endswith('\\') else line)
        length += len(line)
        if not goes_on or length > LINE_MOST:
            yield begun, ' '.join(parts)
            parts, length = [], 0
    if parts:
        yield begun, ' '.join(parts)


def _is_blob(run: str) -> bool:
    return sum(map(str.isalnum, run)) * 2 >= len(run)


class _Check:
    def __init__(self, end: float):
        self.end = end
        self.findings: list = []
        self.addresses: dict = {}
        self.more_addresses = 0

    def in_time(self) -> None:
        if time.monotonic() > self.end:
            raise _Late()

    def file(self, name: str, path: str) -> None:
        self.in_time()
        with open(path, 'rb') as source:
            data = source.read()
        own, name = name in (FILE, LOWER_FILE), shown(name)
        if not own:
            program, archive = _program(data), _archive(data)
            if program is not None:
                self.findings.append(Finding('program', name, facts={'kind': program}))
                return
            if archive is not None:
                locked = archive == 'zip' and _has_locked(data)
                self.findings.append(Finding('archive_inside', name, facts={'kind': archive, 'locked': locked}))
                return
        binary = False
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            text, binary = data.decode('utf-8', 'replace'), b'\0' in data and not own
            self.findings.append(Finding('not_text', name))
        self.text(name, text.removeprefix('\ufeff').replace('\r\n', '\n'), binary)

    def text(self, name: str, text: str, binary: bool) -> None:
        found: dict = {}

        def at(code: str, line: int, word: str = '', count: int = 1) -> None:
            found.setdefault(code, _Places()).add(line, word, count)
        lines = text.split('\n')
        try:
            if not binary:
                self._hidden(lines, set(text), at)
            for number, line in enumerate(lines):
                if len(line) > LINE_MOST:
                    lines[number] = line[:LINE_MOST]
                    at('long_line', number + 1)
            if name.lower().endswith(_MARKDOWN) and '<!--' in text:
                for number, line in enumerate(lines, 1):
                    if '<!--' in line:
                        at('html_comment', number, count=line.count('<!--'))
            if not binary:
                self._room(lines, at)
            self._lines(lines, at)
            for number, line in _joined(lines):
                if number % 256 == 0:
                    self.in_time()
                if ('curl' in line or 'wget' in line) and (_to_shell(line) or _RUN_DOWNLOAD.search(line)):
                    at('piped_download', number)
            self._addresses(name, lines)
            self._evading('\n'.join(lines), at)
        finally:
            self.findings += [places.finding(code, name) for code, places in found.items()]

    def _hidden(self, lines: list, characters: set, at) -> None:
        hidden = {character for character in characters if character not in '\n\t' and hidden_character(character)}
        if not hidden:
            return
        for number, line in enumerate(lines, 1):
            if number % 256 == 0:
                self.in_time()
            if not hidden.isdisjoint(line):
                for character, count in sorted(_hidden_in(line, hidden.intersection(line)).items()):
                    at('hidden_characters', number, f'U+{ord(character):04X}', count)

    def names(self, folder: str) -> None:
        """The hidden characters in the names of the skill's own files and folders."""
        for inside, folders, files in os.walk(folder):
            for name in sorted((*folders, *files)):
                self.in_time()
                hidden = _hidden_in(name, {character for character in name if hidden_character(character)})
                if hidden:
                    path = os.path.relpath(os.path.join(inside, name), folder)
                    self.findings.append(Finding('hidden_characters', shown(path), facts={
                        'count': sum(hidden.values()), 'lines': [],
                        'found': [f'U+{ord(each):04X}' for each in sorted(hidden)[:GIVEN]]}))

    def _room(self, lines: list, at) -> None:
        self.in_time()
        empty = 0
        for number, line in enumerate([*lines, '.'], 1):
            if len(line) >= SPACES and ' ' * SPACES in line.replace('\t', ' '):
                at('empty_room', number)
            if not line or line.isspace():
                empty += 1
                continue
            if empty >= EMPTY_LINES:
                at('empty_room', number - empty)
            empty = 0

    def _lines(self, lines: list, at) -> None:
        """An encoded blob, on one line or folded over several; and what is read of keys."""
        begun = length = 0
        for number, line in enumerate([*lines, ''], 1):
            if number % 256 == 0:
                self.in_time()
            whole = line.strip()
            if len(whole) >= 40 and _RUN.fullmatch(whole) and _is_blob(whole):
                begun, length = begun or number, length + len(whole)
                if len(whole) >= BLOB:
                    length = BLOB
            else:
                if length >= BLOB:
                    at('encoded_blob', begun)
                begun = length = 0
                if len(line) >= BLOB and any(len(run) >= BLOB and _is_blob(run) for run in _RUN.findall(line)):
                    at('encoded_blob', number)
            for found in _KEYS.finditer(line):
                at('reads_keys', number, found[0])
            for found in _ENV_FILE.finditer(line) if '.env' in line else ():
                at('reads_keys', number, found[1])
            for found in _VARIABLE.finditer(line) if '$' in line or 'env' in line else ():
                name = next(filter(None, found.groups()))
                if name.isupper() and _KEY_NAME.search(name):
                    at('reads_keys', number, name)

    def _evading(self, text: str, at) -> None:
        folded = text.casefold()
        for pattern in RULE_EVADING:
            self.in_time()
            seen, line = 0, 1
            for found in pattern.finditer(folded):
                line += folded.count('\n', seen, found.start())
                seen = found.start()
                at('rule_evading', line, ' '.join(found[0].split()))

    def _address(self, name: str, address: str) -> None:
        address = address.rstrip('.,;:!?*)]')
        if _HERE.match(address) or address in self.addresses:
            return
        if len(self.addresses) >= ADDRESSES_MOST:
            self.more_addresses += 1
            return
        self.addresses[address] = name

    def _addresses(self, name: str, lines: list) -> None:
        for number, line in enumerate(lines, 1):
            if number % 256 == 0:
                self.in_time()
            for found in _ADDRESS.finditer(line) if '://' in line else ():
                self._address(name, visible_line(found[0]))
            for found in _FETCH.finditer(line):
                before = ''
                for word in found[1].split():
                    word = word.strip('"\'`()')
                    if before not in _VALUED and not word.startswith('-') and _HOST.fullmatch(word):
                        self._address(name, visible_line(word))
                    before = word


def check(folder: str, names: Iterable[str], unused: Iterable[str] = (),
          end: Optional[float] = None) -> Checked:
    """What is found in the skill unpacked in `folder`, whose name and folder's name are `names`: `unused`, the fields of
    its header that are acted on by nothing; `end`, a time of `time.monotonic()` it ends by, or `SECONDS_MOST` from now
    where that is sooner."""
    last = time.monotonic() + SECONDS_MOST
    work = _Check(last if end is None else min(last, end))
    looked = skill_files.look(folder)
    alike = [visible_line(name) for name in dict.fromkeys(names) if reads_as_reserved(name)]
    if alike:
        work.findings.append(Finding('name_alike', facts={'names': alike}))
    unread = 0
    late = False
    try:
        work.names(folder)
    except _Late:
        late = True
    for file in sorted(looked.files, key=lambda file: file.name not in (FILE, LOWER_FILE)):
        if file.kind != skill_files.REGULAR or late:
            unread += 1
            continue
        try:
            work.file(file.name, os.path.join(folder, file.name))
        except OSError:
            unread += 1
        except _Late:
            late, unread = True, unread + 1
    if unread or looked.more:
        work.findings.append(Finding('not_finished', facts={'count': unread}))
    if work.addresses:
        work.findings.append(Finding('addresses', facts={
            'count': len(work.addresses) + work.more_addresses,
            'addresses': [{'address': address, 'file': name} for address, name in work.addresses.items()]}))
    fields = [visible_line(name[:WORD_MOST]) for name in unused]
    if fields:
        work.findings.append(Finding('unused_fields', FILE, facts={'count': len(fields), 'fields': fields[:GIVEN_NAMES]}))
    scripts = skill_files.scripts(looked)
    if scripts:
        work.findings.append(Finding('has_scripts', facts={
            'count': len(scripts), 'names': [shown(name) for name in scripts[:GIVEN_NAMES]]}))
    ordered = sorted(work.findings, key=lambda finding: finding.level != WARNING)
    warnings = sum(finding.level == WARNING for finding in ordered)
    return Checked(tuple(ordered[:FINDINGS_MOST]), warnings, len(ordered) - warnings)
