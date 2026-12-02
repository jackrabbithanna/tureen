"""The files a command reads and writes. No call takes a path: a file goes to the daemon as bytes, and an artifact
comes back as bytes, which the command writes itself.

**In** (`read`, `send`): a file named on the command line is read by the command before anything is sent: a regular
file only, at most `MOST_BYTES` (the daemon's upload limit, `engine.own.MOST_UPLOAD_BYTES`), checked as it is read,
so that a file too large is refused in words, naming the limit, with nothing sent. Its media type is what its first
bytes show (`MAGIC`), else what its name's extension says, else `application/octet-stream`. It is sent in the
request's message: as a `raw` part when it is at most `RAW_BYTES`, which the daemon stores on arrival; else stored
first with `artifacts/write` in pieces of `PIECE` (an upload no run takes is removed by the daemon a day later, at
its next start) and named by a `url` part. A `tool` run's arguments name the k-th such part as `{"ref":
"attachment#k"}` (`tools.executor.attachments_named`).

**Out** (`target`, `write_results`): `-o` names a file, or a folder (one that exists, or a path that ends with a
slash). Without `-o`, the current folder when standard output is a terminal; when it is not, the command asks for
`-o`, before anything is sent: a script says where its files go, and a paid call is not made to be thrown away. Each
artifact the result names (`artifactUrls`, else `artifactUrl`) is read with `artifacts/read` in pieces, its size and
sha256 checked, then written. The name is `-o`'s when it names a file; otherwise the command's own, from a fixed
pattern (`PREFIX-<date>-<time>.<ext>`), the extension from the artifact's media type by a fixed table
(`EXTENSIONS`): never a name, a title or a path a tool or a model gave. A file is never replaced: it is created with
`O_EXCL` and `O_NOFOLLOW`, so that neither a file nor a symbolic link already at the name is written through, and a
name that is taken is numbered (`name-2.png`, `name-3.png`); a later file of the same result takes the next number.
Its mode is the umask's. What failed or was stopped while a file was written removes that file: no part of one is
left under its name.

**Stopping.** While files are sent or read back, the runner's handlers are gone and the launcher's would end the
process where it stands: `interruptible` makes Ctrl+C, a terminate and a hangup raise `Interrupted` on the main thread
instead (a wait on the daemon's answer is cut short by it), so that the file being written is removed and the command
ends with 128 and the signal. Files written before it are whole and stay."""
import base64
import contextlib
import hashlib
import mimetypes
import os
import signal
import stat
import threading
import time
from gettext import gettext as _
from typing import NamedTuple, Optional

from . import statuses

# The most a file sent to the daemon may hold: the daemon's limit on an upload (`engine.own.MOST_UPLOAD_BYTES`).
MOST_BYTES = 64 * 1024 * 1024
# Up to this, a file rides in the request as a `raw` part; above it, it is uploaded first (the protocol's "large").
RAW_BYTES = 256 * 1024
# The size of a piece uploaded or read back (`engine.own.PIECE`; a read takes at most twice as much).
PIECE = 4 * 1024 * 1024
# How many numbered names are tried for one file before giving up.
TRIES = 1000
# A file's media type by its first bytes.
MAGIC = ((b'\x89PNG\r\n\x1a\n', 'image/png'), (b'\xff\xd8\xff', 'image/jpeg'), (b'GIF87a', 'image/gif'),
         (b'GIF89a', 'image/gif'), (b'%PDF-', 'application/pdf'))
# The extension a file written from an artifact takes, by the artifact's media type; `bin` for any other.
EXTENSIONS = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif',
              'image/bmp': 'bmp', 'image/tiff': 'tiff', 'application/pdf': 'pdf', 'application/json': 'json',
              'text/plain': 'txt', 'text/markdown': 'md', 'text/html': 'html', 'text/csv': 'csv'}
OTHER = 'bin'
# The signals that stop a command while it sends or writes files.
STOPPING = tuple(getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGHUP') if hasattr(signal, name))


class Interrupted(BaseException):
    """A signal came while files were sent or written (`interruptible`); `number` is the signal's."""

    def __init__(self, number: int):
        super().__init__(number)
        self.number = number


@contextlib.contextmanager
def interruptible():
    """Within it, the first Ctrl+C, terminate or hangup raises `Interrupted` on the main thread; a later one is
    ignored while the file being written is removed. A signal its starter ignored stays ignored. The handlers are
    put back as it ends."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    fired: list = []

    def stop(number, _frame):
        if not fired:
            fired.append(number)
            raise Interrupted(number)
    saved = {}
    for number in STOPPING:
        if signal.getsignal(number) is not signal.SIG_IGN:
            saved[number] = signal.signal(number, stop)
    try:
        yield
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler if handler is not None else signal.SIG_DFL)


def size_words(size: int) -> str:
    """A size in MiB, in words."""
    return _('{0} MiB').format(f'{size / (1024 * 1024):g}')


def add_output(parser, words: str):
    """`-o PATH` (`arguments.to`), with `words` for its help."""
    parser.add_argument('-o', '--output', dest='to', metavar=_('PATH'), help=words)


# In.

class File(NamedTuple):
    """A file the command read: its path as given, its bytes and its media type."""
    path: str
    data: bytes
    media_type: str


def media_of(path: str, data: bytes) -> str:
    """A file's media type: by its first bytes, else by its name's extension, else `application/octet-stream`."""
    for magic, media in MAGIC:
        if data.startswith(magic):
            return media
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    guessed, _encoding = mimetypes.guess_type(path, strict=False)
    return guessed or 'application/octet-stream'


def read(path: str, output, most: int = MOST_BYTES) -> Optional[File]:
    """The file at `path`, read whole; None once what is wrong has been said: it cannot be opened or read, it is not a
    regular file (a folder, a device, a pipe), or it holds more than `most` bytes (no more than one byte over is
    read)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError as error:
        output.say(_('{0} could not be read: {1}').format(path, error.strerror or error))
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            output.say(_('{0} is not a file.').format(path))
            return None
        pieces, size = [], 0
        while size <= most:
            piece = os.read(fd, min(PIECE, most + 1 - size))
            if not piece:
                break
            pieces.append(piece)
            size += len(piece)
    except OSError as error:
        output.say(_('{0} could not be read: {1}').format(path, error.strerror or error))
        return None
    finally:
        os.close(fd)
    if size > most:
        output.say(_('{0} is larger than {1}, the most a file sent to Tureen may hold.').format(
            path, size_words(most)))
        return None
    data = b''.join(pieces)
    return File(path, data, media_of(path, data))


def _upload(service, made: File) -> str:
    """Store `made` with `artifacts/write`, in pieces; the URL of the artifact stored."""
    data, upload, written = made.data, None, {}
    for start in range(0, max(len(data), 1), PIECE):
        piece = base64.b64encode(data[start:start + PIECE]).decode('ascii')
        more = start + PIECE < len(data)
        params: dict = {'uploadId': upload, 'data': piece} if upload else {'mediaType': made.media_type, 'data': piece}
        if more:
            params['more'] = True
        written = service.call(lambda engine, params=params: engine.write_artifact(params))
        upload = written.get('uploadId', upload)
    return written['url']


def send(service, made: list) -> list:
    """The message's parts for the files `made`, in order: a `raw` part for a small one, a `url` part for one
    uploaded first (`service.call`, which raises `service.Failed` once it has said why it could not)."""
    from ..engine import records as rec
    parts = []
    for one in made:
        filename = os.path.basename(one.path) or None
        if len(one.data) <= RAW_BYTES:
            parts.append(rec.raw_part(one.data, one.media_type, filename))
        else:
            parts.append(rec.url_part(_upload(service, one), one.media_type, filename))
    return parts


def refs(count: int, first: int = 1) -> list:
    """`{"ref": "attachment#k"}` for each of `count` files, the first being the message's `first`-th."""
    return [{'ref': f'attachment#{number}'} for number in range(first, first + count)]


# Out.

class Target(NamedTuple):
    """Where files are written: a folder (`''` the current one), and the name `-o` gave, or None."""
    folder: str
    name: Optional[str] = None


def target(given: Optional[str], output) -> Optional[Target]:
    """Where `-o` (`given`, or None) says files go; None once what is wrong has been said. Checked before anything is
    sent."""
    if given is None:
        if not output.terminal:
            output.say(_('Say where to write the files with -o, a file or a folder: standard output is not a terminal, '
                         'so they are not written to the current folder.'))
            return None
        made = Target('')
    elif not given:
        output.say(_('-o needs a file or a folder.'))
        return None
    elif given.endswith(os.sep) or os.path.isdir(given):
        made = Target(given)
    else:
        folder, name = os.path.split(given)
        made = Target(folder, name)
    folder = made.folder or os.curdir
    if not os.path.isdir(folder):
        output.say(_('The folder {0} does not exist.').format(folder))
        return None
    if not os.access(folder, os.W_OK | os.X_OK):
        output.say(_('Files cannot be written in the folder {0}.').format(folder))
        return None
    return made


def extension(media_type: str) -> str:
    """The extension of a file written from an artifact of `media_type` (`EXTENSIONS`)."""
    return EXTENSIONS.get(str(media_type).split(';')[0].strip().lower(), OTHER)


def read_artifact(service, artifact_id: str) -> tuple:
    """(bytes, media type) of an artifact, read with `artifacts/read` in pieces; OSError when what came is not
    what the artifact's size and sha256 say."""
    pieces, offset, digest, first = [], 0, hashlib.sha256(), None
    while True:
        params = {'artifactId': artifact_id, 'offset': offset, 'length': PIECE}
        got = service.call(lambda engine, params=params: engine.read_artifact(params))
        first = first or got
        data = base64.b64decode(got['data'])
        pieces.append(data)
        digest.update(data)
        offset += len(data)
        if not data or offset >= got['size']:
            break
    if offset != first['size'] or digest.hexdigest() != first['sha256']:
        raise OSError(_('what Tureen’s background service sent is not the whole file'))
    return b''.join(pieces), first['mediaType']


def _names(made: Target, prefix: str, media_type: str, stamp: str):
    """The names a file may take, in order, each with its number: `-o`'s, then numbered; or the command's own."""
    if made.name is not None:
        stem, dot = os.path.splitext(made.name)
        yield 1, made.name
        for number in range(2, TRIES + 1):
            yield number, f'{stem}-{number}{dot}'
        return
    ext = extension(media_type)
    yield 1, f'{prefix}-{stamp}.{ext}'
    for number in range(2, TRIES + 1):
        yield number, f'{prefix}-{stamp}-{number}.{ext}'


def write(made: Target, data: bytes, media_type: str, prefix: str, stamp: str, after: int = 0) -> tuple:
    """Write `data` to a new file where `made` says, named as `_names` gives, skipping numbers up to `after`;
    (path, its number). OSError when it cannot be; `FileExistsError` when every name is taken."""
    for number, name in _names(made, prefix, media_type, stamp):
        if number <= after:
            continue
        path = os.path.join(made.folder, name)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, 'wb') as file:
                file.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(path)
            raise
        return path, number
    raise FileExistsError(_('every name it could take is taken'))


def urls_of(result) -> list:
    """The URLs of the artifacts a `tool` run's result names, in order."""
    if not isinstance(result, dict):
        return []
    urls = result.get('artifactUrls')
    if isinstance(urls, list) and urls:
        return [url for url in urls if isinstance(url, str)]
    return [result['artifactUrl']] if isinstance(result.get('artifactUrl'), str) else []


def write_results(service, result, made: Target, prefix: str, json: bool = False) -> int:
    """Write each artifact `result` names where `made` says, and print each path: on standard output a line each,
    or with `json` (whose standard output is the run's events) on standard error. The exit status: a failure when
    one could not be read or written, said in words; 128 and the signal when stopped (`Interrupted`)."""
    from ..artifact_ids import parse_artifact_url
    output = service.output
    urls = urls_of(result)
    if not urls:
        output.say(_('The result holds no file, so nothing was written.'))
        return statuses.OK
    stamp, after = time.strftime('%Y%m%d-%H%M%S'), 0
    try:
        with interruptible():
            for url in urls:
                try:
                    data, media_type = read_artifact(service, parse_artifact_url(url))
                    path, after = write(made, data, media_type, prefix, stamp, after)
                except (OSError, ValueError) as error:
                    output.say(_('A file could not be written: {0}').format(
                        getattr(error, 'strerror', None) or error))
                    return statuses.FAILED
                if json:
                    output.say(_('Written: {0}').format(path))
                else:
                    output.answer(path)
                    output.flush()
    except Interrupted as stopped:
        output.say(_('Stopped before every file was written.'))
        return 128 + stopped.number
    return statuses.OK
