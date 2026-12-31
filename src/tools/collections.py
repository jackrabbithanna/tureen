"""Tureen's tools that keep something in the library (step 17, WP-370): `create_collection` makes a collection, and
`add_to_collection` adds one text to one: the agent's own, a stored result of its session, or a file of its folders. They
are of a source of their own (`registry.COLLECTIONS`), for the person's own agents and their recipes: never a chat's, never an
outside MCP client's nor that of an agent one started (`types.NEVER_OUTSIDE`).

**Each call is asked about** (`Risk.keeps`, `policy`): what is kept is found by later searches in other sessions, and outlives
the run unseen. No setting, rule or `--yes` lifts that. "For this run" covers more texts into the same collection; a new
collection, a file that `read` would ask about each time (outside the run's folders, or guarded) is asked about each
time. What can be told without asking anybody is told before the question: a call that names none or two of its
sources, a collection there is not, a file in the run's folders that is no file, too large or an image. That the collection
holds the text already is said only after a yes.

**Where a text came from** is kept with the document (`origin_store`): for a stored result, read from the session's record of
the call that stored it (`RunDatabase.stored_by`), never from what the model says. So no `{{handle}}` in `text` is put in
(`Tool.as_written`): a stored result given so would pass for the agent's own words.

**The embedding host** is where the text goes. Where it is paid, the call's risk names it and the model, so that the lists of
allowed models and the rules for them hold, with the one question; where it is not on this computer or a local network, or is
paid, the question says that the text is sent there.

Words a model reads are English and not translated; the library's own refusals are in the person's language, as `tureen`'s
module says of shared checks. Nothing here imports a store or the engine."""
import json
import logging
import os
import posixpath
import stat
import threading
import time
from dataclasses import dataclass, replace
from gettext import gettext as _
from typing import Any, Optional
from urllib.parse import urlsplit

from ..artifact_ids import DOCUMENT, artifact_url, library_url, skill_file_url
from ..cli.output import clean
from ..knowledge import (MAX_FILE, TookTooLong, extract_document, given_up_after, image_mime, make_document, new_config,
                         open_pdf, preset_for)
from ..providers import RequestCancelled
from . import handles, os as files, target as targets
from .tureen import REF, collection_named, list_bytes, scrubbed
from .types import (ADD_TO_COLLECTION, CREATE_COLLECTION, LOAD_SKILL, READ_DOCUMENT, READ_RESOURCE, READ_SKILL_FILE,
                    SENT, STORED_FROM, WRITE, Keeps, Preview, Risk, Tool, ToolContext, ToolError, ToolResult, note)
from .web import local_address, local_name

log = logging.getLogger(__name__)

# How long a document may take to be ready, and a collection to be made (the library makes one at a time).
READY_SECONDS = 600.0
# How long all the hosts' lists of embedding models are waited for, together.
LIST_SECONDS = 20.0
# How long a question waits for the count of a PDF's pages.
PAGES_SECONDS = 3.0
NAME_MOST, TITLE_MOST = 200, 300
# The most characters of an address a document's origin keeps, as the person's own import keeps them.
ADDRESS_MOST = 2000
SOURCES = ('text', 'result', 'path')


@dataclass(frozen=True)
class _Embeds:
    """What a new collection prepares its documents with: the host as stored, the model, its configuration, the sizes."""
    host: dict
    model: str
    config: dict
    size: int = 1600
    overlap: int = 200


def _line(text: Any) -> str:
    """A name or a title on one line, cleaned as outside text."""
    return ' '.join(clean(str(text)).split())


def on_the_internet(host: dict) -> bool:
    """Whether a stored host's address is not this computer's nor a local network's, by its name alone."""
    name = urlsplit(str(host.get('hostname') or '')).hostname or ''
    literal = name.replace('.', '').isdigit() or ':' in name
    return bool(name) and not (local_address(name) if literal else local_name(name))


class _Keeping(Tool):
    """What the two tools share."""
    as_written = True
    in_turn = True  # a reply's calls run one after another: each sees what the one before it made

    def __init__(self, app: Any, settings: Any, runs: Any):
        self.app, self.settings, self.runs = app, settings, runs

    def _host(self, address: str, kind: Optional[str]) -> dict:
        """The configured host at an address a collection keeps; ToolError where it is there no more."""
        found = self.app.knowledge.host_record(address, kind)
        if found is None:
            raise ToolError('The host that prepares the texts of this collection is not configured in Tureen any more, so '
                            'nothing can be added. The user can choose another in the Knowledge Library.')
        return found

    def _paid(self, host: dict, model: str) -> dict:
        """What the risk names of the model where its host is paid (see the module); nothing for any other."""
        return {'host_id': host['id'], 'model': model} if self.settings.is_paid(host['id']) else {}

    def _sent(self, host: dict, words: str) -> tuple:
        """The sentence that says the text goes to a host that is paid or on the internet."""
        if not on_the_internet(host) and not self.settings.is_paid(host['id']):
            return ()
        return (note(SENT, words.format(host=_line(host['name']))),)


class CreateCollection(_Keeping):
    """Makes an empty collection, with the embedding model named, or with the newest collection's settings."""
    name = CREATE_COLLECTION
    description = ('Create an empty collection in the user\'s library, for add_to_collection. Without embedding_model, it '
                   'prepares texts as the newest collection does. The user is asked each time.')
    input_schema = {
        'type': 'object',
        'properties': {
            'name': {'type': 'string', 'minLength': 1, 'maxLength': NAME_MOST},
            'embedding_model': {'type': 'string', 'minLength': 1, 'description': 'An embedding model\'s name.'},
            'embedding_host': {'type': 'string', 'minLength': 1,
                               'description': 'Its host\'s name, where two hosts have one of that name.'}},
        'required': ['name'],
        'additionalProperties': False,
    }

    def __init__(self, app: Any, settings: Any, runs: Any):
        super().__init__(app, settings, runs)
        self.title = _('Create Collection')

    def before_check(self, args, ctx, cancel):
        if ctx.shared is not None and self._asks(args) and self.name not in ctx.shared:
            ctx.shared[self.name] = self._offers(cancel)

    def _asks(self, args: dict) -> bool:
        """Whether the hosts' lists are needed: a model or a host is named, or there is no collection to go by."""
        return 'embedding_model' in args or 'embedding_host' in args or not self.app.storage.library.knowledge_collections()

    def _offers(self, cancel: Any) -> tuple:
        """(The embedding models of the configured hosts, each (host, entry); the names of the hosts that did not answer),
        every host asked at once and all of them waited for together (`LIST_SECONDS`)."""
        done = threading.Condition()
        answers: dict = {}
        hosts = []
        for host in self.app.storage.get_all_hosts():
            try:
                if self.app.capabilities(host).embeddings:
                    hosts.append(host)
            except ValueError:
                log.warning('The embedding models of the host %s cannot be asked for', host['name'])

        def ask(host: dict):
            try:
                found: Any = self.app.engine.list_models({'hostId': host['id'], 'kind': 'embedding'})['models']
            except Exception as exc:
                log.warning('The host %s did not list its embedding models: %r', host['name'], exc)
                found = None
            with done:
                answers[host['id']] = found
                done.notify_all()
        for host in hosts:
            threading.Thread(target=ask, args=(host,), name='TureenEmbeddingModels', daemon=True).start()
        deadline = time.monotonic() + LIST_SECONDS
        with done:
            while len(answers) < len(hosts) and time.monotonic() < deadline and not (cancel is not None
                                                                                   and cancel.is_cancelled()):
                done.wait(0.1)
            given = dict(answers)
        return ([(host, entry) for host in hosts for entry in given.get(host['id']) or ()],
                [host['name'] for host in hosts if given.get(host['id']) is None])

    def _listed(self, offers: tuple, ctx: ToolContext) -> str:
        """The embedding models the run may name, by host, in words: as many as fit what the model reads of a list."""
        found, silent = offers
        lines: dict = {}
        for host, entry in found:
            if not self.settings.is_paid(host['id']) or ctx.is_allowed is None or ctx.is_allowed(host['id'], entry['name']):
                lines.setdefault(_line(host['name']), []).append(_line(entry['name']))
        room, left, parts = list_bytes(ctx), 0, []
        for host, names in lines.items():
            shown: list = []
            for name in names:
                room -= len(name.encode('utf-8')) + 2 + (0 if shown else len(host.encode('utf-8')) + 6)
                if room < 0:
                    left += 1
                else:
                    shown.append(name)
            if shown:
                parts.append(f'on {host}: {", ".join(shown)}')
        said = f'The embedding models are, {"; ".join(parts)}' if parts else 'The hosts offer no embedding model'
        said += f'; and {left} more.' if left else '.'
        if silent:
            said += f' These hosts did not answer: {", ".join(map(_line, silent[:20]))}.'
        return said

    def _chosen(self, args: dict, ctx: ToolContext) -> _Embeds:
        """What the collection is to use; ToolError, with the models there are, where the call names none there is."""
        rows = self.app.storage.library.knowledge_collections()
        if not self._asks(args):
            newest = max(rows, key=lambda row: row['created_at'])
            return _Embeds(self._host(newest['host'], newest['host_kind']), newest['model'],
                           self.app.storage.library.embedding_config(newest['config_id']), newest['chunk_size'],
                           newest['overlap'])
        # Made ready before the check (`before_check`); asked for here only where the call is checked with none.
        offers = (ctx.shared or {}).get(self.name) or self._offers(None)
        wanted, on = args.get('embedding_model'), args.get('embedding_host')
        if wanted is None:
            why = 'There is no collection yet to take the settings of' if not rows else 'embedding_host names no model alone'
            raise ToolError(f'{why}: give embedding_model. {self._listed(offers, ctx)}')
        found = [(host, entry) for host, entry in offers[0] if entry['name'] == wanted] or [
            (host, entry) for host, entry in offers[0] if entry['name'].casefold() in (wanted.casefold(),
                                                                                      f'{wanted.casefold()}:latest')]
        if on is not None:
            try:
                host_id = targets.host_id(self.app.storage.get_all_hosts(), self.settings.host_by_short_name, on)
            except targets.NoTarget:
                raise ToolError(f'There is no host {_line(on)}. {self._listed(offers, ctx)}') from None
            found = [(host, entry) for host, entry in found if host['id'] == host_id]
        if not found:
            raise ToolError(f'No host lists an embedding model named {_line(wanted)}'
                            + (f' on {_line(on)}' if on is not None else '') + f'. {self._listed(offers, ctx)}')
        if len({host['id'] for host, _entry in found}) > 1:
            names = ', '.join(dict.fromkeys(_line(host['name']) for host, _entry in found))
            raise ToolError(f'More than one host has the model {_line(wanted)}: {names}. Name one as embedding_host.')
        host, entry = found[0]
        if not entry.get('digest'):
            raise ToolError(f'The host {_line(host["name"])} does not say which version of {_line(entry["name"])} it has, so '
                            'a collection cannot use it.')
        return _Embeds(host, entry['name'], new_config(entry['name'], entry['digest'], preset_for(entry['name'])))

    def _free(self, name: str) -> None:
        """ToolError for a name that is empty, or that a collection has, case aside."""
        if not name:
            raise ToolError('name is empty: give the collection a name.')
        held = next((row for row in self.app.storage.library.knowledge_collections()
                     if _line(row['name']).casefold() == name.casefold()), None)
        if held is not None:
            raise ToolError(f'There is a collection named {_line(held["name"])} already: its id is {held["id"]}. '
                            f'{ADD_TO_COLLECTION} adds to it.')

    def risk(self, args, ctx):
        name = _line(args['name'])
        self._free(name)
        chosen = self._chosen(args, ctx)
        # The settings asked about are in what a later stretch compares: a newer collection since is asked about again.
        return Risk(WRITE, always_ask=True, **self._paid(chosen.host, chosen.model), carried=chosen,
                    keeps=Keeps(f'new:{chosen.host["id"]}:{chosen.config["id"]}', name))

    def preview(self, args, ctx, risk):
        chosen, name = risk.carried, _line(args['name'])
        return Preview({'adds': {'collection': name, 'model': _line(chosen.model), 'host': _line(chosen.host['name'])}},
                       self._sent(chosen.host, _('Texts added to it are sent to {host} to be prepared for searching.')),
                       _('Allow the agent to create the collection “{name}” in your library?').format(name=name))

    def run(self, args, ctx, cancel):
        chosen, name = ctx.risk.carried, _line(args['name'])
        knowledge, library = self.app.knowledge, self.app.storage.library
        try:
            self._free(name)
            job = knowledge.create_collection(name, chosen.host['hostname'], chosen.model, chosen.config, chosen.size,
                                              chosen.overlap, kind=chosen.host.get('provider'))
        except ValueError as exc:
            return ToolResult(error=str(exc))
        deadline = time.monotonic() + READY_SECONDS
        while not job['done']:
            if cancel is not None and cancel.is_cancelled() or time.monotonic() > deadline:
                knowledge.cancel(job)
                ending = time.monotonic() + 5.0
                while not job['done'] and time.monotonic() < ending:
                    time.sleep(0.05)
                if library.knowledge_collection(job['collection_id']) is not None:
                    knowledge._write(library.delete_knowledge_collection, job['collection_id'])
                    knowledge.changed()
                return ToolResult(error='The collection was not created: ' + (
                    'the call was stopped.' if cancel is not None and cancel.is_cancelled() else
                    f'the library was busy for {READY_SECONDS:g} seconds.'))
            time.sleep(0.05)
        if job['error'] is not None:
            return ToolResult(error=f'The collection was not created: {scrubbed(job["error"], (chosen.host["hostname"],))}')
        return ToolResult(summary=f'The collection {name} is created. {ADD_TO_COLLECTION} adds to it.',
                          structured={'collection': {'id': job['collection_id'], 'name': name},
                                      'embedding': {'host': chosen.host['name'], 'model': chosen.model}})


@dataclass(frozen=True)
class _Adds:
    """What a call of `add_to_collection` was checked as: the collection's row, its host, and for a file where it lies."""
    collection: dict
    host: dict
    where: Any = None
    guarded: bool = False  # the file's name is one of those that hold secrets


class AddToCollection(_Keeping):
    """Adds one text to a collection, waits until it can be searched, and takes it out again where it cannot be."""
    name = ADD_TO_COLLECTION
    description = ('Keep one text in a collection of the user\'s library, where search_collection finds it, in later '
                   'sessions too. Give exactly one of text, result and path. The user is asked. It waits until the text can '
                   'be searched. Nothing already there is replaced.')
    input_schema = {
        'type': 'object',
        'properties': {
            'collection': {'type': 'string', 'minLength': 1, 'description': 'The collection\'s name or id.'},
            'title': {'type': 'string', 'minLength': 1, 'maxLength': TITLE_MOST},
            'text': {'type': 'string', 'minLength': 1, 'description': 'Words of your own.'},
            'result': {**REF, 'description': 'A stored text, as a fetched page: {"ref": "text#2"}.'},
            'path': {'type': 'string', 'minLength': 1, 'description': 'A text file or a PDF.'}},
        'required': ['collection', 'title'],
        'additionalProperties': False,
    }

    def __init__(self, app: Any, settings: Any, runs: Any):
        super().__init__(app, settings, runs)
        self.title = _('Add to Collection')

    # What is checked before the question.

    def risk(self, args, ctx):
        given = [key for key in SOURCES if key in args]
        if len(given) != 1:
            raise ToolError('Give exactly one of text, result and path' + (
                f', not {" and ".join(given)}.' if given else ': the text itself, a stored result or a file.'))
        if not _line(args['title']):
            raise ToolError('title is empty: give the document a title.')
        row, error = collection_named(self.app, self.settings, args['collection'], ctx.profile)
        if error is not None:
            raise ToolError(error)
        host = self._host(row['host'], row['host_kind'])
        where, guarded, every = None, False, False
        if 'path' in args:
            where = files._where(args['path'], ctx)
            extra = files._added(ctx)
            guarded = files.secret(where.path, extra) or files.secret(files._given(args['path'], ctx), extra)
            every = guarded or not where.inside
            if not every:  # nothing is said of any other file before a yes
                self._looked(where.path)
        elif 'text' in args:
            if handles.IN_TEXT.search(args['text']):
                raise ToolError('text holds a {{handle}}, which this tool does not put in: give the stored result as result, '
                                'as {"result": {"ref": "text#2"}}, so that where it came from is kept.')
            self._made(args['title'], args['text'])
        else:
            self._stored(args['result'], None)
        return Risk(WRITE, always_ask=every, **self._paid(host, row['model']), carried=_Adds(row, host, where, guarded),
                    names=(where.path,) if where is not None else (),
                    keeps=Keeps(row['id'], row['name'], where.path if where is not None else None))

    @staticmethod
    def _made(title: str, text: str) -> dict:
        """The document of a text; ToolError, in the library's own words, for one it does not take."""
        try:
            return make_document(_line(title), text)
        except UnicodeEncodeError:
            raise ToolError('The text holds a character that is none, so it cannot be kept.') from None
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    @staticmethod
    def _looked(path: str) -> int:
        """The size of the file at a checked path; ToolError for one that is not taken in, said without reading it whole."""
        shown = files._name(path)
        try:
            fd, info = files._open(path)
        except files._Failed as exc:
            raise ToolError(str(exc)) from None
        try:
            if not stat.S_ISREG(info.st_mode):
                raise ToolError(f'{shown} is {files._kind(info.st_mode)}, not a file, so it cannot be added.')
            if info.st_size > MAX_FILE:
                raise ToolError(f'{shown}: ' + _('Files must be no larger than 50 MiB.'))
            if image_mime(os.pread(fd, files.SNIFF, 0)):
                raise ToolError(f'{shown} is an image, which {ADD_TO_COLLECTION} does not add. The user can import one in the '
                                'Knowledge Library.')
            return info.st_size
        except OSError as exc:
            raise ToolError(f'{shown} cannot be read: {files._why(exc)}.') from None
        finally:
            os.close(fd)

    @staticmethod
    def _stored(ref: dict, ctx: Optional[ToolContext]) -> str:
        """The text of a stored result; with no context only whether it is one that may be added. ToolError else."""
        media = str(ref.get('mediaType') or '').split(';')[0].strip().lower()
        if media.startswith('image/'):
            raise ToolError(f'{ref["ref"]} is an image, which {ADD_TO_COLLECTION} does not add. The user can import one in the '
                            'Knowledge Library.')
        if not media.startswith('text/') and media != 'application/json':
            raise ToolError(f'{ref["ref"]} is no text ({media}), so it cannot be added.')
        if ctx is None:
            return ''
        read = ctx.read_artifact
        if read is None:
            raise ToolError(f'There is no stored result {ref["ref"]} in this session.')
        try:
            return handles.text_of(handles.Artifact(ref['ref'], ref['artifactId'], media, ref.get('size') or 0,
                                                    lambda: read(ref['artifactId'])[0]))
        except handles.HandleError as exc:
            raise ToolError(str(exc)) from None

    def _origin(self, args: dict, ctx: ToolContext) -> dict:
        """Where the text came from (`origin_store`): a stored result's from the session's record of the call that stored it."""
        origin = {'kind': 'agent', 'session_id': ctx.session_id, 'run_id': ctx.run_id, 'agent': ctx.agent}
        if 'path' in args:
            return dict(origin, path=files._name(ctx.risk.carried.where.path))  # type: ignore[union-attr]
        if 'text' in args:
            return origin
        ref = args['result']
        found = (self.runs.stored_by(ctx.session_id, artifact_url(ref['artifactId'])) if ctx.session_id is not None
                 else None)
        tool: str = found[0] if found else ''
        ours: dict = found[1] if found else {}
        structured, facts = ours.get('structured') or {}, ours.get('facts') or {}
        if tool == 'fetch_url' and isinstance(structured.get('url'), str) and structured['url']:
            return dict(origin, address=_line(structured['url'])[:ADDRESS_MOST])
        if tool == READ_DOCUMENT and isinstance(structured.get('document'), dict) and structured['document'].get('id'):
            return dict(origin, address=library_url(DOCUMENT, structured['document']['id']))
        if tool in (LOAD_SKILL, READ_SKILL_FILE) and isinstance(facts.get('skill'), str):
            return dict(origin, address=skill_file_url(_line(facts['skill']), _line(facts.get('path') or 'SKILL.md')))
        came = (facts.get(STORED_FROM) or {}).get(ref['ref']) if tool == READ_RESOURCE else None
        if isinstance(came, dict) and came.get('address') and came.get('server'):
            return dict(origin, server=_line(came['server']), address=_line(came['address'])[:ADDRESS_MOST])
        return dict(origin, address=ref['ref'])

    # The question.

    def preview(self, args, ctx, risk):
        adds, title = risk.carried, _line(args['title'])
        ctx = replace(ctx, risk=risk)
        facts: dict = {'collection': _line(adds.collection['name']), 'title': title,
                       'model': _line(adds.collection['model']), 'host': _line(adds.host['name'])}
        try:  # what a file or a record that cannot be read leaves out is no reason to leave out the rest
            facts['origin'] = self._with_title(self._origin(args, ctx))
            if adds.where is not None:
                facts['bytes'] = self._looked(adds.where.path)
                pages = self._pages(adds.where.path)
                if pages is not None:
                    facts['pages'] = pages
            else:
                facts['characters'] = len(args['text'] if 'text' in args else self._stored(args['result'], ctx))
        except Exception:
            log.warning('What a question about %s shows could not all be read', self.name, exc_info=True)
        notes: list = []
        if adds.guarded:
            notes.append(_('{0} matches a pattern of files that hold secrets.').format(files._name(adds.where.path)))
        if adds.where is not None and not adds.where.inside:
            notes.append(_('It names {0}, which is outside the folders this run may use.').format(files._name(adds.where.path)))
        return Preview({'adds': facts},
                       (*notes, *self._sent(adds.host, _('The text is sent to {host} to be prepared for searching.'))),
                       _('Allow the agent to add “{title}” to the collection “{collection}” in your library?').format(
                           title=title, collection=facts['collection']))

    def _with_title(self, origin: dict) -> dict:
        """An origin as a question shows it: with the title of the document its address names."""
        address = origin.get('address') or ''
        if address.startswith(library_url(DOCUMENT, '')):
            found = self.app.storage.library.document_piece(address[len(library_url(DOCUMENT, '')):], 0)
            return dict(origin, title=_line(found['title']) if found else None)
        return origin

    @staticmethod
    def _pages(path: str) -> Optional[int]:
        """How many pages a PDF has; None for another file, or where it cannot be told soon."""
        fd, _info = files._open(path)
        try:
            if not os.pread(fd, 5, 0).startswith(b'%PDF-'):
                return None
            raw = files._whole(fd, MAX_FILE)
        finally:
            os.close(fd)
        try:
            return given_up_after(PAGES_SECONDS, lambda cancel: len(open_pdf(raw).pages))
        except Exception:
            return None

    # The adding.

    def _document(self, args: dict, ctx: ToolContext, cancel: Any, deadline: float) -> dict:
        if 'text' in args:
            return self._made(args['title'], args['text'])
        if 'result' in args:
            return self._made(args['title'], self._stored(args['result'], ctx))
        path = ctx.risk.carried.where.path  # type: ignore[union-attr]
        self._looked(path)
        fd, _info = files._open(path)
        try:
            raw = files._whole(fd, MAX_FILE)
        finally:
            os.close(fd)
        name = files._name(posixpath.basename(path))
        try:
            made, _warnings = given_up_after(max(deadline - time.monotonic(), 0.0),
                                             lambda given: extract_document(name, raw, given), cancel)
        except (RequestCancelled, TookTooLong):
            raise
        except ValueError as exc:  # the library's own refusals: too large, no text, a password
            raise ToolError(f'{files._name(path)} was not added: {exc}') from None
        except Exception:  # pypdf's errors on a broken file are of many kinds
            log.warning('A file could not be read for the library', exc_info=True)
            raise ToolError(f'{files._name(path)} cannot be read: it may be broken.') from None
        return dict(made, title=_line(args['title']))

    def run(self, args, ctx, cancel):
        adds, deadline = ctx.risk.carried, time.monotonic() + READY_SECONDS
        name = _line(adds.collection['name'])
        unchanged = f'Nothing was added to the collection {name}'
        try:
            document = self._document(args, ctx, cancel, deadline)
            row, held = self.app.knowledge.add_ready(document, adds.collection['id'], self._origin(args, ctx), cancel,
                                                     max(deadline - time.monotonic(), 0.0))
        except RequestCancelled:
            return ToolResult(error=f'{unchanged}: the call was stopped.')
        except TookTooLong:
            return ToolResult(error=f'{unchanged}: the text was not ready to be searched after {READY_SECONDS:g} seconds.')
        except (ToolError, files._Failed) as exc:
            return ToolResult(error=str(exc))
        except Exception as exc:
            log.warning('%s in the collection %s failed', self.name, name, exc_info=True)
            return ToolResult(error=f'{unchanged}: the text could not be prepared for searching. '
                                    f'{scrubbed(str(exc), (adds.host["hostname"],))}')
        ready = row['status'] == 'complete' and bool(row['chunks'])
        named = json.dumps(_line(row['title']), ensure_ascii=False)
        if held:
            words = f'The collection {name} holds this text already, as {named}, so nothing was added.' + (
                '' if ready else ' It cannot be searched yet: its embeddings are not ready.')
        else:
            words = f'{named} is in the collection {name}, and search_collection finds it now.'
        return ToolResult(summary=words, structured={
            'document': {'id': row['id'], 'title': row['title'], 'characters': row['characters']},
            'collection': {'id': adds.collection['id'], 'name': adds.collection['name']}, 'ready': ready})


def collection_tools(app: Any) -> list:
    """The tools over the application's context, to register under `registry.COLLECTIONS`."""
    db = app.storage.db
    return [tool(app, db.settings, db.runs) for tool in (CreateCollection, AddToCollection)]
