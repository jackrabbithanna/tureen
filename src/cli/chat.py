"""`tureen chat [PROMPT]`: a run of kind `chat`, as a chat tab makes one (decision 2 of step 3), started through
`approver.run`: its answer is the model's messages, streamed to standard output, or whole with `--no-stream`, or the
run's events with `--json`; what it says besides goes to standard error, the round limit's note among it.

**The prompt** is the argument, standard input, or both: what was piped comes first, its last line breaks dropped,
then a blank line, then the argument. Standard input is read whenever it is not a terminal (a wrapper that leaves a
pipe open gives `< /dev/null`), and only once the options and the files they name have been found right: at most the
wire's limit (`wire.LINE_LIMIT`, no more than one byte over read), UTF-8. `--file FILE` adds a text file after them,
under a line naming it: the chat takes text and images, as a chat tab does, so a file that is not UTF-8 text is
refused, and an image goes with `--image`. With no text at all, an option given empty, or anything not as said, the
command says what is wrong and sends nothing (bad arguments).

**`--project NAME`** makes the session in a project, with its model for chats and its instructions as the system prompt
(`in_project`). `--continue` keeps the session's own project, so the two are refused together.

**Images** (`--image`) are read by the command and sent in the message as the window sends a chat's (`files.read`,
`files.send`); a file whose first bytes are not a PNG, JPEG, GIF or WebP image's is refused, whatever its name. They
are never named to a tool: `attachment#k` is a `tool` run's alone. **A PDF** (`--document`) goes the same way, after
the images: at most what the window attaches (`sent_files.IMAGE_BYTES`), refused when its first bytes are not a PDF's,
when it has a password or cannot be read (`sent_files.pdf_pages`); the daemon counts its pages itself. To a model that
reads none (`models/get`'s `capabilities.documents`) the run sends the PDF's text (`pdf_text`): the command says so on
standard error, once it has found a page with text (`sent_files.is_scan`): a scan, which has none, is bad arguments and
sends nothing. A host that does not answer leaves that to the run.

**Size:** what the message carries in itself (the text, the system prompt, the schema, each small image's bytes as
they are encoded) must fit on one line of the wire with room for the rest of the request (`send_limit`); a larger one
is bad arguments, said before anything is stored or sent.

**The model:** `--host` and `--model`, or `--role` (`model_options`), with neither the default model. A chat's
`target` names the host by its id: a host as typed and a role are found by the daemon (`models/resolve`, the tools'
own lookup), which says in its words why there is none (bad arguments). A role is found by its binding in the
settings table alone (not the session's own bindings, with `--continue` too), whether or not its model may be used:
a model the `cli` profile may not use is refused by the daemon as the run is asked for, with the status for a
refusal, named by a role or not. With `--continue`, the session's last turn's system prompt unless `--system` gives
one, and its model unless a model option names one: one named is used as its host is now, whatever it was (`project_models.NAMED`), and
the session's own is refused where its host is another than the session knew it as. Nothing else of the earlier turn (its tools, its schema, its
images) is carried over.

**Tools** (`--tool`): Tureen's tools the model may call, each as `tureen tools list` names it, checked before
anything is sent: an unknown name, and a model that cannot call tools (`models/get`'s `capabilities.tools`, what
the run itself checks a request against), are bad arguments; a host that does not answer leaves that to the run. A model's call is never the call the person typed: it is asked
about on the terminal, or refused when there is none unless `--yes` allows its class. A refused call does not end
the chat, which may still complete; the line saying what would have allowed it is said all the same.

**`--schema FILE`:** a JSON Schema, read by the command (at most `SCHEMA_BYTES`, UTF-8, a JSON object nested at most
`SCHEMA_DEPTH` deep); the reply is asked for as JSON that fits it (the request's `format`). The daemon checks it as a
schema before any host is asked, and refuses one that is not (bad arguments), and then checks the reply against it,
as the window's chat does (the reply's `validation`). The reply is printed as it came; when it does not fit, or is not
JSON, or the chat completed with no reply checked (at the limit on tool rounds, or past a refused call), the command
says so on standard error and ends with the status for a failure. The command loads no JSON Schema library: the
checks are the daemon's.

**`--continue ID`:** a new turn in the chat session `ID`, one a command made or one the window made. `--no-log` is
bad arguments with it (a command deletes only the session it makes), and `--save` moves a command's session to the
history. A session that is not there, or is not a chat, is bad arguments; one with a run that has not ended is
refused before anything is sent, with the status for a failure. Should that change between the check and the request (the session deleted, a
run started), the daemon's refusal is said in the same words, with the same status (`runner.session_refused`)."""
import json
import os
import sys
from gettext import gettext as _
from typing import Optional

from .. import sent_files
from . import files, in_project, model_options, options, statuses

# The most a schema file may hold, and how deep its objects and lists may nest.
SCHEMA_BYTES = 1024 * 1024
SCHEMA_DEPTH = 64
# Room on the request's line for what is not the message's own: the call's envelope, the request's fields.
ENVELOPE = 64 * 1024
# What an image's first bytes are, for each kind `--image` takes (WebP: `RIFF`, four bytes, `WEBP`).
IMAGES = ((b'\x89PNG\r\n\x1a\n', 'image/png'), (b'\xff\xd8\xff', 'image/jpeg'), (b'GIF87a', 'image/gif'),
          (b'GIF89a', 'image/gif'))
# The reply's check against its schema that passed (`chat_run`'s `validation.status`); the others that say why not.
VALID, INVALID_JSON, MISMATCH = 'valid', 'invalid_json', 'schema_mismatch'


def add(commands):
    chat = commands.add_parser('chat', help=_('Ask a model, as a chat does, and print its answer as it comes'),
                               description=_('Ask a model one turn of a chat, and print its answer as it comes. '
                                             'Standard input is read whenever it is not a terminal (give < /dev/null '
                                             'where it is a pipe left open): what it holds comes first, then a blank '
                                             'line, then PROMPT. The model may call the tools --tool names: each call '
                                             'is asked about on the terminal, or refused when there is none, unless '
                                             '--yes allows its class.'))
    chat.add_argument('prompt', nargs='?', metavar=_('PROMPT'), help=_('What to ask'))
    chat.add_argument('--system', metavar=_('TEXT'), help=_('System prompt'))
    chat.add_argument('--image', dest='images', action='append', default=[], metavar=_('FILE'),
                      help=_('An image to send with the prompt. May be given more than once'))
    chat.add_argument('--document', dest='documents', action='append', default=[], metavar=_('FILE'),
                      help=_('A PDF to send with the prompt; a model that does not read PDFs is sent its text. May be '
                             'given more than once'))
    chat.add_argument('--file', dest='texts', action='append', default=[], metavar=_('FILE'),
                      help=_('A text file to send after the prompt. May be given more than once'))
    chat.add_argument('--schema', metavar=_('FILE'),
                      help=_('A JSON Schema the reply must fit: the reply is asked for as JSON, and a reply that does '
                             'not fit ends with status 1'))
    chat.add_argument('--tool', dest='tools', action='append', default=[], metavar=_('NAME'),
                      help=_('One of Tureen’s tools the model may call, as tureen tools list names it. May be given '
                             'more than once'))
    chat.add_argument('--continue', dest='session', metavar=_('ID'),
                      help=_('A new turn in this chat session, a command’s or the window’s. Its last turn’s model '
                             'and system prompt are used unless given; nothing else of it is'))
    model_options.add(chat)
    in_project.add(chat)
    options.add(chat)
    chat.set_defaults(run=run_chat)


def read_schema(path: str, output) -> Optional[dict]:
    """The JSON Schema in the file at `path`: at most `SCHEMA_BYTES`, UTF-8, one JSON object; None once what is
    wrong has been said."""
    made = files.read(path, output, SCHEMA_BYTES)
    if made is None:
        return None
    try:
        found = json.loads(made.data.decode('utf-8'))
    except UnicodeDecodeError as error:
        output.say(_('The schema in {0} is not UTF-8 text: {1}').format(path, error))
        return None
    except RecursionError:
        output.say(_('The schema in {0} nests too deep.').format(path))
        return None
    except ValueError as error:
        output.say(_('The schema in {0} is not JSON: {1}').format(path, error))
        return None
    if not isinstance(found, dict):
        output.say(_('The schema in {0} is not a JSON object.').format(path))
        return None
    if too_deep(found, SCHEMA_DEPTH):
        output.say(_('The schema in {0} nests too deep.').format(path))
        return None
    return found


def too_deep(value, most: int) -> bool:
    """Whether `value` has objects or lists nested more than `most` deep; walked without recursion."""
    waiting = [(value, 1)]
    while waiting:
        found, depth = waiting.pop()
        if isinstance(found, (dict, list)):
            if depth > most:
                return True
            waiting.extend((item, depth + 1) for item in (found.values() if isinstance(found, dict) else found))
    return False


def read_text(path: str, output) -> Optional[str]:
    """A text file `--file` names, as it is sent: a line naming it, then its text; None once what is wrong has been
    said (it cannot be read, or is not UTF-8 text)."""
    from ..engine.wire import LINE_LIMIT
    made = files.read(path, output, LINE_LIMIT)
    if made is None:
        return None
    try:
        text = made.data.decode('utf-8')
    except UnicodeDecodeError:
        output.say(_('{0} is not UTF-8 text. --file takes text files; an image goes with --image.').format(path))
        return None
    return sent_files.named_text(os.path.basename(path), text)


def image_type(data: bytes) -> Optional[str]:
    """The media type of a PNG, JPEG, GIF or WebP image by its first bytes; None for anything else."""
    for magic, media in IMAGES:
        if data.startswith(magic):
            return media
    return 'image/webp' if data[:4] == b'RIFF' and data[8:12] == b'WEBP' else None


def read_image(path: str, output) -> Optional[files.File]:
    """An image `--image` names, by its first bytes and never its name: PNG, JPEG, GIF or WebP; None once what is
    wrong has been said."""
    made = files.read(path, output)
    if made is None:
        return None
    media = image_type(made.data)
    if media is None:
        output.say(_('{0} is not a PNG, JPEG, GIF or WebP image. --image takes those; a text file goes with '
                     '--file.').format(path))
        return None
    return files.File(made.path, made.data, media)


def read_document(path: str, output) -> Optional[files.File]:
    """A PDF `--document` names, by its first bytes and never its name, that can be read and has no password; None
    once what is wrong has been said."""
    made = files.read(path, output, sent_files.IMAGE_BYTES)
    if made is None:
        return None
    if not sent_files.is_pdf(made.data):
        output.say(_('{0} is not a PDF. --document takes PDFs; an image goes with --image.').format(path))
        return None
    try:
        sent_files.pdf_pages(made.data, path)
    except ValueError as error:
        output.say(str(error))
        return None
    return files.File(made.path, made.data, sent_files.PDF)


def piped(output) -> Optional[str]:
    """What standard input holds, when it is not a terminal (a person typing is never waited for): at most
    `wire.LINE_LIMIT` bytes, UTF-8; '' when there is nothing to read; None once what is wrong has been said."""
    from ..engine.wire import LINE_LIMIT
    stream = sys.stdin
    try:
        if stream is None or stream.isatty():
            return ''
        read = getattr(stream, 'buffer', stream).read(LINE_LIMIT + 1)
    except ValueError:
        return ''  # closed
    except OSError as error:
        output.say(_('Standard input could not be read: {0}').format(error.strerror or error))
        return None
    if len(read) > LINE_LIMIT:
        output.say(_('Standard input holds more than {0} bytes, the most a request can carry.').format(LINE_LIMIT))
        return None
    if isinstance(read, bytes):
        try:
            read = read.decode('utf-8')
        except UnicodeDecodeError as error:
            output.say(_('Standard input is not UTF-8 text: {0}').format(error))
            return None
    return read


def prompt_of(given: Optional[str], read: str, texts: list) -> str:
    """The message's text: what was piped (its last line breaks dropped), the argument, then each file, a blank line
    between each."""
    pieces = [read.rstrip('\r\n'), given or '', *texts]
    return '\n\n'.join(piece for piece in pieces if piece.strip())


def last_turn(service, session_id: str) -> dict:
    """The request of the session's last turn (empty for a session with none; a compact is no turn), once the session is known to take a
    new turn: `service.Failed` once what is wrong has been said (no such session, not a chat, a run not ended)."""
    from ..engine import records as rec
    from . import runner
    from .service import Failed
    output = service.output
    session = service.call(lambda engine: engine.get_session({'contextId': session_id}))
    if session is None:
        output.say(runner.no_session_words(session_id))
        raise Failed(statuses.USAGE)
    if session.get('kind') != 'chat':
        output.say(_('The session {0} is not a chat, so a chat turn cannot be added to it.').format(session_id))
        raise Failed(statuses.USAGE)
    page: dict = {}
    while True:
        found = service.call(lambda engine: engine.list_tasks({'contextId': session_id, 'pageSize': 1, **page}))
        if not found['tasks']:
            return {}
        task = found['tasks'][0]
        if not page and (task.get('status') or {}).get('state') not in rec.TERMINAL:
            output.say(runner.busy_words(session_id))
            raise Failed(statuses.FAILED)
        run = service.call(lambda engine: engine.get_run({'taskId': task['id']})) or {}
        if run.get('kind') != rec.COMPACT:
            return run.get('request') or {}
        if not found.get('nextPageToken'):
            return {}
        page = {'pageToken': found['nextPageToken']}


def can(service, target: dict, name: str) -> Optional[bool]:
    """Whether the model takes tools, or reads PDFs, as `models/get` says (`capabilities`, `name` `tools` or
    `documents`); None when it cannot say (the host did not answer): the run then finds out."""
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import EngineError

    def asked(engine):
        try:
            found = engine.get_model({'hostId': target['hostId'], 'model': target['model']})
        except ConnectionClosed:
            raise
        except EngineError:
            return None
        taken = (found.get('capabilities') or {}).get(name)
        return taken if isinstance(taken, bool) else None
    return service.call(asked)


def send_as_text(documents: list, model: str, output) -> bool:
    """Say that the text of each PDF goes to `model`, which reads none; False once a scan, which has none, has been
    said."""
    for one in documents:
        if sent_files.is_scan(one.data):
            output.say(f'{one.path}: {sent_files.no_text(model)}')
            return False
    for one in documents:
        output.say(_('Sending the text of {0}: {1} reads PDFs as text only.').format(one.path, model))
    return True


def run_chat(arguments, service) -> int:
    output = service.output
    chosen = options.read(arguments, output)
    if chosen is None:
        return statuses.USAGE
    for flag, given in (('--continue', arguments.session), *(('--tool', name) for name in arguments.tools)):
        if given is not None and not given.strip():
            output.say(_('{0} cannot be empty.').format(flag))
            return statuses.USAGE
    if chosen.keep == options.NOT_KEPT and arguments.session is not None:
        from .approver import no_log_words
        output.say(no_log_words())
        return statuses.USAGE
    if arguments.project is not None and arguments.session is not None:
        output.say(_('--project cannot be given with --continue: the session keeps its project. It is moved to another in Tureen’s '
                     'window.'))
        return statuses.USAGE
    schema = read_schema(arguments.schema, output) if arguments.schema is not None else None
    if arguments.schema is not None and schema is None:
        return statuses.USAGE
    texts = [read_text(path, output) for path in arguments.texts]
    if None in texts:
        return statuses.USAGE
    images = [read_image(path, output) for path in arguments.images]
    if None in images:
        return statuses.USAGE
    documents = [read_document(path, output) for path in arguments.documents]
    if None in documents:
        return statuses.USAGE
    images += documents
    read = piped(output)
    if read is None:
        return statuses.USAGE
    prompt = prompt_of(arguments.prompt, read, texts)
    if not prompt:
        output.say(_('Give a prompt: as an argument, on standard input, or both.'))
        return statuses.USAGE
    tools = list(dict.fromkeys(arguments.tools))
    from ..engine import records as rec
    from . import approver
    earlier = last_turn(service, arguments.session) if arguments.session is not None else None
    place, given, project = in_project.read(arguments, service), None, None
    if place is not None:
        given, project = in_project.taken(service, place, 'chat', in_project.named_model(arguments))
    system = arguments.system
    if system is None and given is not None and given.instructions is not None:
        system = given.instructions['text']
    if system is None and earlier and isinstance(earlier.get('system'), str):
        system = earlier['system']
    if earlier and earlier.get('target') and (arguments.host, arguments.model, arguments.role) == (None, None, None):
        target = {'hostId': earlier['target']['hostId'], 'model': earlier['target']['model']}
        if tools or documents:  # its host is asked whether the model takes them, so it is looked at before that
            in_project.judged_again(service, arguments.session, target)
    elif given is not None and given.model is not None:
        target = {'hostId': given.model.host_id, 'model': given.model.model}
    else:
        model = model_options.read(arguments, service)
        if model is None:
            return statuses.USAGE
        target = model.target(service)
    if tools:
        listed = {tool.get('name') for tool in service.call(lambda engine: engine.list_tools()).get('tools', [])}
        unknown = [name for name in tools if name not in listed]
        if unknown:
            output.say(_('There is no tool named {0}. tureen tools list gives the tools.').format(unknown[0]))
            return statuses.USAGE
        if can(service, target, 'tools') is False:
            output.say(_('{0} cannot call tools, so --tool cannot be given for it.').format(target['model']))
            return statuses.USAGE
    try:
        record = rec.request_record('chat', target=rec.target(target['hostId'], target['model']), system=system,
                                    format=schema, tool_names=tools or None, yes=list(chosen.yes) or None)
    except rec.InvalidRecord as error:
        output.say(_('The chat cannot be asked: {0}').format(error))
        return statuses.USAGE
    if not fits(record, prompt, images):
        output.say(_('The message is larger than {0}, the most one request can carry. Send less text, or fewer or '
                     'smaller images.').format(files.size_words(send_limit())))
        return statuses.USAGE
    try:
        with files.interruptible():
            if documents and can(service, target, 'documents') is False and \
                    not send_as_text(documents, target['model'], output):
                return statuses.USAGE
            parts = [rec.text_part(prompt), *files.send(service, images)]
    except files.Interrupted as stopped:
        return 128 + stopped.number
    return approver.run(service, record, parts, chosen, context_id=arguments.session, project=project,
                        model_named=arguments.session is not None and in_project.named_model(arguments),
                        after=lambda runner, status: ended(runner, status, schema is not None))


def ended(runner, status: int, schema: bool) -> int:
    """The exit status, once what the run's end says is said: that PDFs of the history were left out, once, on
    standard error (the model reads none, and they have no text that could be sent); and, for a chat asked to fit a
    schema, its check (`checked`)."""
    if runner.documents_left_out:
        runner.output.say(_('Earlier PDFs were left out: this model does not read documents.'))
    return checked(runner, status) if schema else status


def fits(record: dict, prompt: str, images: list) -> bool:
    """Whether the request fits on one line of the wire: the message as it will be sent, each image uploaded first
    standing as the address it will be, within `send_limit`."""
    from ..engine import records as rec
    stand_in = 'tureen:artifact/' + '0' * 36
    parts = [rec.text_part(prompt)]
    for one in images:
        filename = os.path.basename(one.path) or None
        parts.append(rec.raw_part(one.data, one.media_type, filename) if len(one.data) <= files.RAW_BYTES else
                     rec.url_part(stand_in, one.media_type, filename))
    params = rec.send_params(rec.message('0' * 36, rec.ROLE_USER, parts), record)
    return len(json.dumps(params, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) <= send_limit()


def send_limit() -> int:
    """The most the request's message and fields may take: the wire's line (`wire.LINE_LIMIT`), less `ENVELOPE`."""
    from ..engine.wire import LINE_LIMIT
    return LINE_LIMIT - ENVELOPE


def checked(runner, status: int) -> int:
    """The exit status of a chat whose reply was asked to fit a schema: a failure, said on standard error, when the
    reply that completed it does not fit or is not JSON, as the daemon checked it (`Runner.validation`), or when it
    completed with no reply checked (at the limit on tool rounds, or with a call refused)."""
    found = runner.validation
    if status != statuses.OK or (found is not None and found.get('status') == VALID):
        return status
    if found is None:
        runner.output.say(_('The chat ended with no reply to check against the schema.'))
        return statuses.FAILED
    message = str(found.get('message') or found.get('status'))
    if found.get('status') == INVALID_JSON:
        runner.output.say(_('The reply is not JSON: {0}').format(message))
    elif found.get('status') == MISMATCH:
        runner.output.say(_('The reply does not fit the schema at {0}: {1}').format(found.get('path') or '/',
                                                                                  message))
    else:
        runner.output.say(_('The reply could not be checked against the schema: {0}').format(message))
    return statuses.FAILED
