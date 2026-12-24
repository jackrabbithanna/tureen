"""`tureen collections`: the collections of Tureen's knowledge library. A collection is named by its id, else by its
name (case aside) when one collection has it, as `search` and the tool find one; two of one name are named by id.

`collections list` makes one Read call, `collections/list`, and prints a collection a row: its name, how many
documents it holds and how many of them are ready to search, its embedding model and its id; with `--json` the
call's result. `collections create NAME --host HOST --model MODEL` makes an empty collection whose documents the
host's embedding model prepares: the host is named as `hosts test` takes one, and the model is one of the host's
embedding models (`models/list`), whose digest the collection keeps; its embedding format is chosen by the model's
name as the window chooses it (`preset_for`), its chunks the library's defaults. A name another collection has is
refused, so that a name names one collection. It prints the new collection's id; with `--json` the call's result.

`collections add NAME FILE…` adds each file as a document, in turn, as the window's import does: the command reads
it (`files.read`: a regular file, at most `LIBRARY_BYTES`, the library's limit), writes it as an artifact
(`artifacts/write`, in pieces) and has the daemon extract it (`documents/extract`, a job, said as it begins), then adds what
was extracted to the collection (`documents/import`, a job), which begins preparing it; a preview whose import
failed is let go (`documents/discard`). The daemon decides what a file is by its bytes (an image, a PDF, else UTF-8
text) and says why it cannot take one. Each file's outcome is said on standard error, and each document added is
printed by its id on standard output; a file that fails does not stop the next, and the status is then 1.

`collections build NAME` prepares every document of the collection not yet ready (`collections/build`, a job, which
begins an embedding job for each) and follows them all to their end: how many documents are ready is said on
standard error as it changes, in one line rewritten in place when standard error is a terminal, else in a line now
and then (`PLAIN_SECONDS` at most). The line holds the program's words and numbers only, and is ended before
anything else is said. Its status is 0 when every document is ready, 1 when one is not, said with the daemon's words
for it (an embedding model that is not on its host among them: no model is ever loaded or pulled by the command). A
preparation that fails has the embedding jobs it began cancelled, and is 1.

`collections delete NAME` removes the collection; its documents stay in the library. On a terminal
(`approver.terminal`) the collection's id, or its name with case folded as a name is found, must be typed again,
asked on the terminal by the approver's rules (`Terminal.ask_line`); anything else, Enter alone and the end of input
delete nothing, with status 1, as does a collection another client deleted meanwhile. Without a terminal it needs
`--yes-delete`, and with it nothing is asked. A command Tureen's agent started is refused the delete itself only:
whether it is cannot be known before the call, so on a terminal the question is asked first.

**Jobs** are followed by `jobs/get` (and `jobs/list` for a build's embedding jobs), a call every `POLL_SECONDS`;
nothing waits without a bound that a signal cannot break. A call that begins a job is made with Ctrl+C, a terminate
and a hangup kept (`_kept`) until the job is known, so that none is begun that the stop does not cancel. The stop
(`Jobs.stop`, after `files.interruptible`) asks the daemon to cancel each job the command is waiting on
(`jobs/cancel`) before anything is written, waits `STOP_SECONDS` at most for them to end, says how the stop went
(left unsaid when standard error went with the terminal) and ends with 128 and the signal (130 for Ctrl+C, 129 for
a hangup). A second signal while a cancel is sent ends the stop once that one has gone, and one while their end is
waited for ends it at once; a daemon that does not answer a cancel is said once. Ctrl+C in `build` cancels the job
that prepares the collection and then every job at work on the indexes of the collection's documents, listed once
it has ended and once more after: one another client began too; an index another collection shares is interrupted
for both. Its status is 0 when every document is in fact ready. A stopped `add` says whether the file being added
was added all the same (its import ended with its document, as the signal came or once cancelled), printing its id
when it was, and that the files after it were not; a stopped `create`, whether its collection was made. What was
added before stays. A job another client cancelled is a failure, 1, with words. Every call that writes is refused
to a command Tureen's agent started, said in one sentence (`service.failure`)."""
import contextlib
import os
import signal
import threading
import time
from gettext import gettext as _, ngettext
from typing import Any, Callable, Optional

from . import files, statuses
from .output import INDENT, PROGRAM, clean, width_of

# The most a file added to the library may hold (`knowledge.MAX_FILE`), below the daemon's upload limit.
LIBRARY_BYTES = 50 * 1024 * 1024
# How often a job is looked at; how often a line of progress is written when standard error is not a terminal.
POLL_SECONDS = 0.25
PLAIN_SECONDS = 5.0
# How long a cancel may take to be answered, and the jobs it stops to end (the runner's bound on a run's stop).
CANCEL_SECONDS = 10.0
STOP_SECONDS = 35.0
# A job's states (`own.JOB_STATES`).
COMPLETED, FAILED, CANCELED = 'completed', 'failed', 'canceled'
ENDED = (COMPLETED, FAILED, CANCELED)
# A document's index while it is prepared, and when it is ready (with chunks).
PREPARING, READY = 'indexing', 'complete'
# How many looks a build waits once no job prepares a document that is still said to be preparing.
IDLE_TURNS = 3


def add(commands):
    library = commands.add_parser('collections', help=_('List, create, fill, build and delete collections'),
                                  description=_('The collections of Tureen’s knowledge library, which tureen search '
                                                'searches.'))
    actions = library.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    library.set_defaults(run=None, parser=library)
    listing = actions.add_parser('list', help=_('List the collections'),
                                 description=_('List the collections: the name, how many documents each holds and '
                                               'how many are ready to search, the embedding model and the id.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_collections)
    create = actions.add_parser('create', help=_('Create a collection'),
                                description=_('Create an empty collection whose documents an embedding model of a '
                                              'host prepares. tureen models --kind embedding lists them.'))
    create.add_argument('name', metavar=_('NAME'), help=_('The new collection’s name'))
    create.add_argument('--host', required=True, metavar=_('NAME'), help=_('The host’s name, short name or id'))
    create.add_argument('--model', required=True, metavar=_('NAME'), help=_('The host’s embedding model'))
    create.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    create.set_defaults(run=create_collection)
    adding = actions.add_parser('add', help=_('Add files to a collection'),
                                description=_('Add PDF, UTF-8 text or image files to a collection as documents, '
                                              'and print the id of each document added.'))
    adding.add_argument('collection', metavar=_('COLLECTION'), help=_('The collection’s name or id'))
    adding.add_argument('files', nargs='+', metavar=_('FILE'), help=_('A file to add'))
    adding.set_defaults(run=add_files)
    build = actions.add_parser('build', help=_('Prepare a collection’s documents for search'),
                               description=_('Prepare every document of a collection that is not ready, and wait '
                                             'until each is. Ctrl+C stops it.'))
    build.add_argument('collection', metavar=_('COLLECTION'), help=_('The collection’s name or id'))
    build.set_defaults(run=build_collection)
    delete = actions.add_parser('delete', help=_('Delete a collection'),
                                description=_('Delete a collection; its documents stay in the library. On a '
                                              'terminal its name is asked for again.'))
    delete.add_argument('collection', metavar=_('COLLECTION'), help=_('The collection’s name or id'))
    delete.add_argument('--yes-delete', action='store_true',
                        help=_('Delete without asking: needed where there is no terminal to ask on'))
    delete.set_defaults(run=delete_collection)


# model-updates: preset-by-name
def preset_for(model: str) -> str:
    """The embedding format a model's name calls for, as the window chooses it (`IndexDialog._model_changed`)."""
    if 'embeddinggemma' in model or model.startswith('gemini-embedding-2'):
        return 'embeddinggemma'
    if 'nomic-embed-text' in model:
        return 'nomic'
    return 'qwen3' if 'qwen3-embedding' in model.lower() else 'plain'


def find(collections: list, named: str) -> tuple:
    """(the collection `named`, None), or (None, why there is none, in words): by its id, else by its name (case
    aside) when one collection has it."""
    for collection in collections:
        if collection.get('id') == named:
            return collection, None
    wanted = named.strip().casefold()
    found = [collection for collection in collections if str(collection.get('name') or '').strip().casefold() == wanted]
    if len(found) == 1:
        return found[0], None
    if found:
        return None, _('More than one collection is named “{0}”. Name one by its id: {1}').format(
            named, ', '.join(str(collection.get('id')) for collection in found))
    return None, _('There is no collection “{0}”. Run tureen collections list for the collections there are.').format(
        named)


def _named(service, named: str) -> Optional[dict]:
    """The collection `named`, or None once why there is none has been said."""
    listed = service.call(lambda engine: engine.list_collections()).get('collections') or []
    collection, wrong = find(listed, named)
    if collection is None:
        service.output.say(wrong)
    return collection


# list

def list_collections(arguments, service) -> int:
    listed = service.call(lambda engine: engine.list_collections())
    if arguments.json:
        service.output.json(listed)
        return statuses.OK
    rows = [[collection.get('name'), collection.get('documents'), collection.get('ready'), collection.get('model'),
             collection.get('id')] for collection in listed.get('collections') or []]
    if rows:
        service.output.table([_('Name'), _('Documents'), _('Ready'), _('Embedding model'), _('ID')], rows)
    else:
        service.output.say(_('The library has no collection. Make one with tureen collections create.'))
    return statuses.OK


# create

def create_collection(arguments, service) -> int:
    from . import hosts as named_hosts
    output = service.output
    name = arguments.name.strip()
    if not name:
        output.say(_('Enter a collection name.'))
        return statuses.USAGE
    listed = service.call(lambda engine: engine.list_collections()).get('collections') or []
    if any(str(collection.get('name') or '').strip().casefold() == name.casefold() for collection in listed):
        output.say(_('A collection named “{0}” is there already. Choose another name.').format(name))
        return statuses.USAGE
    known = service.call(lambda engine: engine.list_hosts())
    host, wrong = named_hosts.find(known.get('hosts') or [], arguments.host)
    if host is None:
        output.say(wrong)
        return statuses.USAGE
    kinds = {kind.get('provider'): kind.get('capabilities') or {} for kind in known.get('types') or []}
    if not kinds.get(host.get('provider'), {}).get('embeddings'):
        output.say(_('{0} cannot embed documents: choose a host whose type can.').format(host.get('name')))
        return statuses.USAGE
    models = service.call(lambda engine: engine.list_models({'hostId': host['id'], 'kind': 'embedding'}))
    wanted = arguments.model.strip()
    entry = next((model for model in models.get('models') or []
                  if model.get('name') in (wanted, wanted + ':latest')), None)
    if entry is None:
        output.say(_('{0} has no embedding model “{1}”. tureen models --kind embedding lists them.').format(
            host.get('name'), arguments.model))
        return statuses.USAGE
    if not entry.get('digest'):
        output.say(_('The host did not provide a model digest.'))
        return statuses.FAILED
    params = {'name': name, 'host': host['url'], 'hostKind': host.get('provider') or 'ollama',
              'model': entry['name'], 'digest': entry['digest'], 'preset': preset_for(entry['name'])}
    jobs = Jobs(service)
    try:
        with files.interruptible():
            made = jobs.start(lambda engine: engine.create_collection(params))
            job = jobs.wait(made['jobId'])
    except files.Interrupted as stopped:
        status, completed = jobs.stop(stopped.number)
        if not completed:
            return status if jobs.hurried else _made_or_not(service, jobs.answer, status)
        made, job = jobs.answer, {'state': COMPLETED}
    if job['state'] != COMPLETED:
        return ended(output, job)
    if arguments.json:
        output.json(made)
    else:
        output.answer(made['id'])
    return statuses.OK


def _made_or_not(service, made: Any, status: int) -> int:
    """After a create was stopped: whether its collection was written all the same, said (and its id printed when
    it was); `status`."""
    output = service.output
    found = _looked(service, lambda engine: engine.get_collection({'id': made['id']}, CANCEL_SECONDS)) \
        if made else UNKNOWN
    try:
        if found is UNKNOWN:
            output.say(_('Whether the collection was made is not known: tureen collections list shows the '
                         'collections.'))
        elif found is None:
            output.say(_('The collection was not made.'))
        else:
            output.answer(made['id'])
            output.say(_('The collection was made all the same.'))
    except OSError:
        pass
    return status


# add

def add_files(arguments, service) -> int:
    output = service.output
    collection = _named(service, arguments.collection)
    if collection is None:
        return statuses.USAGE
    jobs = Jobs(service)
    paths = list(arguments.files)
    failed, done = 0, 0
    try:
        with files.interruptible():
            for path in paths:
                added = _add(service, jobs, collection['id'], path)
                with _kept() as fired:  # its outcome is said whole, and counted
                    jobs.importing = None
                    done += 1
                    if added is None:
                        failed += 1
                    else:
                        output.answer(added)
                        output.flush()
                        output.say(_('Added {0}.').format(path))
                if fired:
                    raise files.Interrupted(fired[0])
    except files.Interrupted as stopped:
        return _add_stopped(service, jobs, paths, done, failed, stopped.number)
    if failed:
        output.say(ngettext('{0} file of {1} was not added.', '{0} files of {1} were not added.', failed).format(
            failed, len(paths)))
        return statuses.FAILED
    return statuses.OK


def _add_stopped(service, jobs: 'Jobs', paths: list, done: int, failed: int, number: int) -> int:
    """After a stop: the jobs cancelled, whether the file being added was added all the same (its import ended with
    its document, as the signal came or once cancelled) said, and its id printed when it was; the status, 128 and
    the signal unless every file was in fact added."""
    output = service.output
    status, _completed = jobs.stop(number)
    if jobs.hurried:
        return status
    importing, added = jobs.importing, None
    try:
        if done < len(paths):
            path = paths[done]
            job = _looked(service, lambda engine: engine.get_job({'id': importing}, CANCEL_SECONDS)) \
                if importing else None
            if job is UNKNOWN or (job is not None and job.get('state') not in ENDED):
                output.say(_('Whether {0} was added is not known: tureen collections list shows how many documents '
                             'the collection holds.').format(path))
            elif job is not None and (job.get('result') or {}).get('id'):
                added = job['result']['id']
                output.answer(added)
                output.flush()
                output.say(_('Added {0}.').format(path))
            else:
                output.say(_('{0} was not added.').format(path))
            if done + 1 < len(paths):
                output.say(_('The files after it were not added.'))
    except OSError:
        pass
    every = failed == 0 and (done == len(paths) or (added is not None and done + 1 == len(paths)))
    return statuses.OK if every else 128 + number


def _add(service, jobs: 'Jobs', collection_id: str, path: str) -> Optional[str]:
    """Add the file at `path` to the collection: the document's id, or None once why it was not has been said."""
    output = service.output
    made = files.read(path, output, LIBRARY_BYTES)
    if made is None:
        return None
    from ..artifact_ids import parse_artifact_url
    url = files.upload(service, made._replace(media_type='application/octet-stream'))
    params = {'artifactId': parse_artifact_url(url), 'filename': os.path.basename(path) or path}
    output.say(_('Reading {0}…').format(path))
    started = jobs.start(lambda engine: _of_file(service, engine, path, lambda: engine.extract_document(params)))
    if started is None:
        return None
    job = jobs.wait(started['jobId'])
    if job['state'] != COMPLETED:
        output.say(_('{0} was not added: {1}').format(path, words_of(job)))
        return None
    preview = job.get('result') or {}
    for warning in preview.get('warnings') or ():
        output.say(_('{0}: {1}').format(path, warning))
    added = {'previewId': preview['previewId'], 'collectionId': collection_id}
    started = jobs.start(lambda engine: _of_file(service, engine, path, lambda: engine.import_document(added)),
                         importing=True)
    if started is None:
        _discard(service, preview['previewId'])
        return None
    job = jobs.wait(started['jobId'])
    if job['state'] != COMPLETED:
        output.say(_('{0} was not added: {1}').format(path, words_of(job)))
        _discard(service, preview['previewId'])
        return None
    result = job.get('result') or {}
    if result.get('warning'):
        output.say(_('{0} was added, and needs attention: {1}').format(path, result['warning']))
    return result['id']


def _of_file(service, engine, path: str, make):
    """`make()`'s answer; None once the library's refusal of this file has been said with its name (the next file is
    tried). Any other failure ends the command (`service.failure`)."""
    from ..engine.errors import EngineError, KnowledgeNotFoundError, KnowledgeRefusedError
    try:
        return make()
    except (KnowledgeRefusedError, KnowledgeNotFoundError) as error:
        service.output.say(_('{0} was not added: {1}').format(path, error))
        return None
    except (EngineError, ValueError) as error:
        raise service.failure(error) from error


def _discard(service, preview_id: str):
    """Let go of a preview whose document was not added, so that many failures do not use up the previews the
    daemon holds; a failure to is left (the connection's end lets go of them all)."""
    from ..engine.errors import EngineError
    with contextlib.suppress(EngineError, ValueError):
        service.engine().discard_preview({'previewId': preview_id}, CANCEL_SECONDS)


# build

class Progress:
    """How many of a collection's documents are ready, on standard error: one line rewritten in place on a terminal,
    else a line when it changes, `PLAIN_SECONDS` apart at least. Only the program's words and numbers. A terminal
    that went (`OSError`) is left: nothing more is written to it, and the build goes on, or stops, as it would."""

    def __init__(self, output):
        self.output, self.person = output, output.person
        self.shown: Optional[str] = None
        self.at = 0.0
        self.width = 0

    def show(self, ready: int, total: int):
        self.words(ready_words(ready, total))

    def words(self, text: str):
        """`text` as the line, for a command whose job says what it is doing itself (`cli.skill_imports`)."""
        if text == self.shown:
            return
        try:
            if self.person:
                line = clean(f'{PROGRAM}: {text}')
                self.output.tell('\r' + line + ' ' * max(0, self.width - width_of(line)))
                self.width = width_of(line)
            elif self.shown is None or time.monotonic() - self.at >= PLAIN_SECONDS:
                self.output.say(text)
                self.at = time.monotonic()
            else:
                return  # said later, or by the end's line
        except OSError:
            pass
        self.shown = text

    def last(self, ready: int, total: int):
        """The end's line: said, unless it is the line a pipe was given last."""
        self.end()
        text = ready_words(ready, total)
        if self.person or text != self.shown:
            with contextlib.suppress(OSError):
                self.output.say(text)

    def end(self):
        """Rub the line out on a terminal, so that what is said next starts a line of its own."""
        if self.person and self.width:
            self.width, width = 0, self.width
            with contextlib.suppress(OSError):
                self.output.tell('\r' + ' ' * width + '\r')


def ready_words(ready: int, total: int) -> str:
    return _('Documents ready: {0} of {1}').format(ready, total)


def build_collection(arguments, service) -> int:
    output = service.output
    collection = _named(service, arguments.collection)
    if collection is None:
        return statuses.USAGE
    collection_id = collection['id']
    jobs = Jobs(service)
    shown = Progress(output)
    jobs.before_saying = shown.end
    try:
        with files.interruptible():
            started = jobs.start(lambda engine: engine.build_collection({'id': collection_id}))
            return _built(service, jobs, collection_id, started['jobId'], shown)
    except files.Interrupted as stopped:
        status, _completed = jobs.stop(stopped.number, lambda engine: _embedding(engine, collection_id))
        if jobs.hurried:
            return status
        members = _looked(service, lambda engine: _members_of(engine, collection_id))
        if members is UNKNOWN or not members or not all(_ready(member) for member in members):
            return 128 + stopped.number
        try:
            return _outcome(service, jobs, collection_id, shown)
        except OSError:
            return statuses.OK
    finally:
        shown.end()


def _ready(member: dict) -> bool:
    return member.get('status') == READY and bool(member.get('chunks'))


def _members_of(engine, collection_id: str) -> Optional[list]:
    found = engine.get_collection({'id': collection_id}, CANCEL_SECONDS)
    return None if found is None else found.get('documents') or []


def _embedding(engine, collection_id: str) -> list:
    """The jobs at work on the indexes of the collection's documents, whoever began them."""
    indexes = {member['indexId'] for member in _members_of(engine, collection_id) or () if member.get('indexId')}
    return [job['id'] for job in engine.list_jobs({}, CANCEL_SECONDS).get('jobs') or []
            if job.get('state') not in ENDED and (job.get('about') or {}).get('indexId') in indexes]


def _built(service, jobs: 'Jobs', collection_id: str, prepared: str, shown: Progress) -> int:
    """Follow the build: the job that prepares the collection, then the jobs that embed its documents, until none is
    at work; the status."""
    output, preparing, idle = service.output, True, 0
    while True:
        if preparing:
            job = jobs.get(prepared)
            if job['state'] in ENDED:
                preparing = False
                if job['state'] != COMPLETED:
                    jobs.cancel_found(lambda engine: _embedding(engine, collection_id))
                    shown.end()
                    return ended(output, job)
        members = jobs.call(lambda engine: _members_of(engine, collection_id))
        if members is None:
            shown.end()
            output.say(_('The collection was deleted.'))
            return statuses.FAILED
        indexes = {member['indexId'] for member in members if member.get('indexId')}
        working = [job['id'] for job in jobs.call(lambda engine: engine.list_jobs()).get('jobs') or []
                   if job.get('state') not in ENDED and (job.get('about') or {}).get('indexId') in indexes]
        jobs.working = ([prepared] if preparing else []) + working
        shown.show(sum(1 for member in members if _ready(member)), len(members))
        if not preparing and not any(member.get('status') == PREPARING for member in members):
            break
        idle = idle + 1 if not preparing and not working else 0
        if idle >= IDLE_TURNS:  # said to be preparing, with no job at it: left as it is
            break
        time.sleep(POLL_SECONDS)
    jobs.working = []
    return _outcome(service, jobs, collection_id, shown)


def _outcome(service, jobs: 'Jobs', collection_id: str, shown: Progress) -> int:
    """Say how many of the collection's documents are ready, and why each other one is not; the status."""
    output = service.output
    members = jobs.call(lambda engine: _members_of(engine, collection_id))
    shown.end()
    if members is None:
        output.say(_('The collection was deleted.'))
        return statuses.FAILED
    left = [member for member in members if not _ready(member)]
    for member in left:
        output.say(_('{0} is not ready: {1}').format(member.get('title'), member.get('error') or _('Needs Preparation')))
    if left:
        shown.shown = None  # the reasons came between: the count is said again
    shown.last(len(members) - len(left), len(members))
    return statuses.FAILED if left else statuses.OK


# delete

def delete_collection(arguments, service) -> int:
    output = service.output
    collection = _named(service, arguments.collection)
    if collection is None:
        return statuses.USAGE
    name = str(collection.get('name') or '')
    if not arguments.yes_delete:
        from . import approver
        asking = approver.terminal(output)
        if asking is None:
            output.say(_('Deleting a collection is asked about on a terminal, and there is none here: give '
                         '--yes-delete to delete it without asking.'))
            return statuses.USAGE
        items = [(f'{PROGRAM}: ', _('Delete the collection “{0}”? This cannot be undone.').format(
                     approver.one_line(name))),
                 (INDENT, _('ID: {0}').format(approver.one_line(collection.get('id')))),
                 (INDENT, _('Documents: {0}. They stay in the library.').format(collection.get('documents', 0)))]
        try:
            with files.interruptible():
                typed = asking.ask_line(items, _('Type its name, in capitals or not, or its ID to delete it, Enter '
                                                 'to keep it: '))
        except files.Interrupted as stopped:
            output.say(_('Nothing was deleted.'))
            return 128 + stopped.number
        finally:
            asking.close()
        if not confirmed(typed, collection):
            output.say(_('Nothing was deleted.'))
            return statuses.FAILED
    deleted = service.call(lambda engine: engine.delete_collection({'id': collection['id']}))
    if not deleted.get('deleted'):
        output.say(_('The collection was already gone.'))
        return statuses.FAILED
    output.say(_('Deleted the collection “{0}”.').format(collection.get('name')))
    return statuses.OK


def confirmed(typed: Optional[str], collection: dict) -> bool:
    """Whether what was typed names the collection: its id, or its name with case folded as `find` folds it."""
    typed = (typed or '').strip()
    return bool(typed) and (typed == collection.get('id')
                            or typed.casefold() == str(collection.get('name') or '').strip().casefold())


# Jobs.

def words_of(job: dict) -> str:
    """Why a job did not complete, in the daemon's words where it gave some."""
    if job.get('state') == CANCELED:
        return _('The job was stopped from elsewhere: in Tureen’s window, or by another command.')
    return str(job.get('error') or _('Error occurred.'))


def ended(output, job: dict) -> int:
    """Say why a job the command waited on did not complete; the status, 1: one cancelled by another client too
    (the command's own stop is `Jobs.stop`'s)."""
    output.say(words_of(job))
    return statuses.FAILED


# What a look after a stop gives when the daemon did not answer it.
UNKNOWN = object()


def _looked(service, make):
    """`make(engine)`'s answer, or `UNKNOWN` when the daemon did not give one: a look after a stop, whose failure
    is said by its caller, in its own words."""
    from ..engine.errors import EngineError
    try:
        return make(service.engine())
    except (EngineError, ValueError):
        return UNKNOWN


@contextlib.contextmanager
def _kept():
    """While a start call is made, or a stop sent: a Ctrl+C, terminate or hangup is kept, not acted on, its number
    added to the list given, so that the call goes out whole. A signal its starter ignored stays ignored."""
    fired: list = []
    if threading.current_thread() is not threading.main_thread():
        yield fired
        return
    saved = {}
    for number in files.STOPPING:
        if signal.getsignal(number) is not signal.SIG_IGN:
            saved[number] = signal.signal(number, lambda number, _frame: fired.append(number))
    try:
        yield fired
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler if handler is not None else signal.SIG_DFL)


class Jobs:
    """The daemon's jobs a command waits on (`working`): each begun by `start`, followed by `jobs/get`,
    `POLL_SECONDS` apart, and stopped together (`stop`). `before_saying` (a build's progress line ending) is run
    before a failure or a stop is said."""

    def __init__(self, service):
        self.service = service
        self.working: list = []
        self.answer: Any = None  # the last start call's
        self.importing: Optional[str] = None  # the import job of the file being added
        self.hurried = False  # a second signal ended the stop
        self.before_saying = lambda: None

    def call(self, make):
        """`make(engine)`'s answer, as `service.call` gives it, with `before_saying` run before a failure is said."""
        from ..engine.errors import EngineError
        engine = self.service.engine()
        try:
            return make(engine)
        except (EngineError, ValueError) as error:
            self.before_saying()
            raise self.service.failure(error) from error

    def start(self, make, importing: bool = False) -> Any:
        """Make the start call `make(engine)` (its answer, with the `jobId` of the job begun, or None when nothing was
        begun): a signal while it is made is kept until the job is among those `working`, and then raised
        (`files.Interrupted`), so that a stop cancels it. `importing`: the job imports the file being added."""
        with _kept() as fired:
            started = self.call(make)
            if started is not None:
                self.answer, self.working = started, [started['jobId']]
                if importing:
                    self.importing = started['jobId']
        if fired:
            raise files.Interrupted(fired[0])
        return started

    def get(self, job_id: str) -> dict:
        """The job; one the daemon no longer knows has failed, in words."""
        job = self.call(lambda engine: engine.get_job({'id': job_id}))
        return job if job is not None else {'id': job_id, 'state': FAILED,
                                            'error': _('Tureen’s background service no longer knows the job.')}

    def wait(self, job_id: str, seen: Optional[Callable[[dict], Any]] = None) -> dict:
        """The job once it has ended; `seen` is given it at each look until then."""
        self.working = [job_id]
        while True:
            job = self.get(job_id)
            if job['state'] in ENDED:
                self.working = []
                return job
            if seen is not None:
                seen(job)
            time.sleep(POLL_SECONDS)

    def cancel_found(self, find):
        """Cancel the jobs `find(engine)` gives, without waiting for their end: after a failure, so that none is
        left at work; a failure to is left. A signal meanwhile is raised once they have been asked."""
        engine = self.service.engine()
        with _kept() as fired:
            found = _looked(self.service, find)
            if found is not UNKNOWN:
                self._cancel(engine, found, [], fired)
        if fired:
            raise files.Interrupted(fired[0])

    def _cancel(self, engine, batch: list, sent: list, fired: list) -> Optional[str]:
        """Ask the daemon to cancel each job of `batch`, adding it to `sent`; none more once a second signal came
        (`fired`), or the daemon did not answer or was lost. What went wrong, in words, or None."""
        from ..engine.client import CallTimedOut
        from ..engine.connection import ConnectionClosed
        from ..engine.errors import EngineError, JobNotFoundError
        refused: Optional[Exception] = None
        for job_id in batch:
            if fired:
                return None
            try:
                engine.cancel_job({'id': job_id}, CANCEL_SECONDS)
            except JobNotFoundError:
                pass  # forgotten: it ended long ago
            except CallTimedOut:
                return _('Tureen’s background service did not answer when asked to stop the job, so whether it '
                         'stopped is not known.')
            except ConnectionClosed:
                return _lost()
            except (EngineError, ValueError) as error:
                refused = error
                continue
            sent.append(job_id)
        if refused is not None:
            return _('The job could not be stopped, and may still be under way: {0}').format(refused)
        return None

    def _ended(self, engine, sent: list, states: dict, end: float) -> Optional[str]:
        """Wait for the end of the jobs `sent`, until `end` at most (one look at least), their states in `states`.
        A second signal raises `files.Interrupted`; what went wrong, in words, or None."""
        from ..engine.errors import EngineError
        try:
            with files.interruptible():
                while True:
                    for job_id in sent:
                        if job_id not in states:
                            job = engine.get_job({'id': job_id}, CANCEL_SECONDS)
                            if job is None or job['state'] in ENDED:
                                states[job_id] = (job or {}).get('state', CANCELED)
                    if len(states) == len(sent) or time.monotonic() >= end:
                        return None
                    time.sleep(POLL_SECONDS)
        except (EngineError, ValueError):
            return _lost()

    def stop(self, number: int, more=None) -> tuple:
        """Cancel the jobs at work after the signal `number`, wait `STOP_SECONDS` at most for their end and say how
        the stop went: (the status, whether every one had completed already). `more(engine)`: the jobs found at
        work since (a build's embedding jobs, begun by the job that prepares it), listed and cancelled once the
        first are cancelled and ended, and once more after. Nothing is said before every cancel has gone. A second
        signal while a cancel is sent ends the stop once that one has gone, and one while their end is waited for
        ends it at once: `hurried`, with nothing said."""
        output, status = self.service.output, 128 + number
        engine = self.service.engine()
        sent: list = []
        states: dict = {}
        end = time.monotonic() + STOP_SECONDS
        batch, listings = list(self.working), 2 if more is not None else 0
        while True:
            with _kept() as fired:
                trouble = self._cancel(engine, batch, sent, fired)
            if fired:
                self.hurried = True
                return 128 + fired[0], False
            if trouble is None and sent:
                try:
                    trouble = self._ended(engine, sent, states, end)
                except files.Interrupted as again:
                    self.hurried = True
                    return 128 + again.number, False
            if trouble is not None:
                self._say(output, trouble)
                return status, False
            if not listings:
                break
            listings -= 1
            with _kept() as fired:
                found = _looked(self.service, more)
            if fired:
                self.hurried = True
                return 128 + fired[0], False
            batch = [] if found is UNKNOWN else [job_id for job_id in found if job_id not in sent]
            if not batch:
                break
        if not sent:  # none was at work yet: what was being asked for is not known to have begun
            self._say(output, _('Stopped'))
            return status, False
        if len(states) < len(sent):
            self._say(output, _('The job had not stopped {0} seconds after it was asked to, and may still be under '
                                'way.').format(int(STOP_SECONDS)))
            return status, False
        if all(state == COMPLETED for state in states.values()):
            self._say(output, _('The job had already ended.'))
            return statuses.OK, True
        self._say(output, _('The job was stopped.'))
        return status, False

    def _say(self, output, text: str):
        """Say how a stop went, unless standard error went with the terminal: the stop's status stands."""
        with contextlib.suppress(OSError):
            self.before_saying()
            output.say(text)


def _lost() -> str:
    return _('The connection to Tureen’s background service was lost, so whether the job stopped is not known.')
