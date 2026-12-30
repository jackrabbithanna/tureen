"""A view's side of Tureen's calls on drafts and attachments: debounced draft snapshots with independently
versioned consumption, saved through `drafts/save` in the order they were made; the images a request or a draft
names, written with `artifacts/write`; and an artifact's bytes read back. `engine` is the engine in process or a
client of it; the calls block, so a view makes them here, off its main thread."""
import base64
import copy
import hashlib
import logging
import threading
import uuid
from collections import deque
from dataclasses import asdict

from gi.repository import GLib

from . import attached_text, project_models
from .engine.artifacts import read_whole, write_whole
from .engine.connection import ConnectionClosed
from .engine.errors import (ArtifactDamagedError, ArtifactMissingError, ArtifactNotFoundError, DraftConflictError,
                            InvalidParamsError, ProjectNotFoundError, SessionNotFoundError)
from .image_generation import media_type
from .records import Draft, has_saved_work
from .sent_files import PDF, is_pdf, is_pdf_type

log = logging.getLogger(__name__)
# In a draft's settings, where each text it holds came from (`attached_text.Served`), by its artifact's id.
SERVED = 'served'
# In the settings of a draft of these modes: that no setting was changed in the tab since it opened, or since it took its project's.
# A draft without it, one from before or one another tab made, has settings somebody chose.
AS_OPENED = 'asOpened'
TAKING = ('agent', 'chat', 'decision', 'image')
# In the settings of a draft of those modes too, and of a tab of single responses: the model the person chose themselves (`picked`), and
# `project_models.PART`. A comparison and a model conversation keep it with each of their targets (`picked_reads`).
OWN = 'modelPicked'
# There too, of an agent's tab: the models the person chose for roles in it, by the role's name, each as `OWN` has one.
ROLES = 'rolesPicked'


def picked_reads(own):
    """A model the person chose (`DraftController.own`), as a draft kept it; None for what is none."""
    own = tuple(own) if isinstance(own, list) and len(own) == 3 and isinstance(own[2], dict) else None
    if own is not None and not project_models.chosen_reads({'hostId': own[0], 'model': own[1] or 'any', **own[2]}):
        return None
    return own


def choice_of(own, host_id, model):
    """The model about to be asked as the person chose it (`project_models.CHOSEN`), where `own` is their choice of it; else None."""
    if own is None or not model or own[0] != host_id or own[1] not in (None, model):
        return None
    return {'hostId': host_id, 'model': model, **own[2]}


def roles_of(picked):
    """The models chosen for roles (`DraftController.roles`), as a message says them (`project_models.CHOSEN`)."""
    return [{'role': role, 'hostId': host_id, 'model': model, **facts} for role, (host_id, model, facts) in picked.items()]


_running: set = set()  # the lanes making calls now


def writing():
    """Whether any draft's lane is making its calls: a write asked is not stored yet."""
    return bool(_running)


class Lane:
    """Calls made one after another on a thread of its own, in the order they were asked: a draft's writes, which
    must not pass each other. The thread ends once nothing is waiting."""

    def __init__(self, name='TureenDraft'):
        self._name = name
        self._cond = threading.Condition()
        self._jobs: deque = deque()
        self._thread = None

    def submit(self, job):
        with self._cond:
            self._jobs.append(job)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                _running.add(self)
                self._thread.start()

    def _run(self):
        try:
            while True:
                with self._cond:
                    if not self._jobs:
                        return
                    job = self._jobs.popleft()
                try:
                    job()
                except Exception:
                    log.warning('A draft could not be written', exc_info=True)
        finally:
            # However the thread ends, the lane is idle or goes on in a new one: `settle` never waits for ever.
            with self._cond:
                self._thread = None
                if self._jobs:
                    self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                    self._thread.start()
                else:
                    _running.discard(self)
                    self._cond.notify_all()

    @property
    def idle(self):
        with self._cond:
            return self._thread is None

    def wait(self, timeout=None):
        """Wait, off the main thread, for every call asked so far; whether they were made in time."""
        with self._cond:
            return self._cond.wait_for(lambda: self._thread is None, timeout)


class DraftController:
    def __init__(self, engine, mode, read, id=None, chat_id=None):
        self.engine, self.mode, self.read = engine, mode, read
        self.id = id or chat_id or str(uuid.uuid4())
        self.chat_id = chat_id
        # The project the tab is in, its session's once it has one (`widgets.project_button`): sent with every save of a draft
        # that has no session, since a save that leaves it out clears it.
        self.project_id = None
        self.moved = None  # called when a draft read back brought its project (`ProjectButton.draw`)
        self.project_gone = None  # told, on the main loop, of the project a save found deleted (`ProjectButton.deleted`)
        self.revision = 0
        # Whether the person changed a setting in the tab (`chose`), as against its text: what a project moved into may put in its
        # settings' place unasked (`widgets.project_defaults`). Kept with the draft.
        self.chosen = False
        # What its project's default kept of its models, sent with the message that makes its session (`project_models`); and the model the
        # person chose themselves, (its host's id, it or None for whichever that host gives first, what the host was as they chose it), None for
        # none; and those they chose for roles, by name, each as that. Kept with the draft.
        self.led = None
        self.own = None
        self.roles = {}
        self.source = None
        self.restoring = False
        self.closed = False
        self.dirty = False
        self.lane = Lane()
        # The images saved with the draft, by the sha256 of their base64, as the artifacts that hold them: each
        # written once. No image's bytes are kept here.
        self._written: dict = {}
        # A save that failed: kept until one succeeds, the draft dirty meanwhile. `failed(controller, error)` is
        # told on the main loop (the window's save-error dialog); what waits for the writes waits for it too.
        self.error = None
        self.failed = None
        self._waiting: list = []
        self._failed_deletes: list = []

    def changed(self, *args):
        if self.restoring or self.closed:
            return
        self.revision += 1
        self.dirty = True
        if self.source is not None:
            GLib.source_remove(self.source)
        self.source = GLib.timeout_add(500, self.flush)

    def chose(self, *args):
        """`changed`, by the person changing a setting of the tab."""
        if not self.restoring and not self.closed:
            self.chosen = True
        self.changed()

    def picked(self, host_id, model, facts):
        """The person chose this model themselves, or, with None, this host, which was then as `facts` say (`project_models.seen`). What a list or a host that was removed puts in the
        picker is no such choice, and is not said here."""
        if not self.restoring and not self.closed and facts is not None:
            self.own = (host_id, model, facts)
            self.changed()

    def role_picked(self, role, binding, facts):
        """The person chose the model `binding`, (its host's id, it), for a role in the tab, as the host was then; None for both: the role is as the settings bind it."""
        if self.restoring or self.closed:
            return
        self.roles = {name: picked for name, picked in self.roles.items() if name != role}
        if binding is not None and facts is not None:
            self.roles[role] = (*binding, facts)
        self.changed()

    def own_choice(self, host_id, model):
        return choice_of(self.own, host_id, model)

    def took(self):
        """The tab's settings are its project's now: kept again so, and none of them the person's change."""
        self.chosen = False
        self.changed()

    def snapshot(self):
        values = self.read()
        if self.mode in (*TAKING, 'generate') and isinstance(values.get('settings'), dict):
            values['settings'].pop(AS_OPENED, None)
            if not self.chosen and self.mode in TAKING:
                values['settings'][AS_OPENED] = True
            for name, value in ((project_models.PART, self.led), (OWN, list(self.own) if self.own is not None else None),
                                (ROLES, {role: list(picked) for role, picked in self.roles.items()} or None)):
                values['settings'].pop(name, None)
                if value is not None:
                    values['settings'][name] = value
        return asdict(Draft(id=self.id, mode=self.mode, chat_id=self.chat_id,
            revision=self.revision, project_id=None if self.chat_id else self.project_id, **copy.deepcopy(values)))

    def restored(self, draft):
        """A draft read back (`read_draft`) is this controller's: its revision, its project where it has no session, and its images
        known as stored."""
        self.revision = draft.get('revision', 0)
        settings = draft.get('settings') or {}
        self.chosen = settings.get(AS_OPENED) is not True
        led, own = settings.get(project_models.PART), settings.get(OWN)
        self.led = led if project_models.reads(led) else None
        self.own = picked_reads(own)
        roles = settings.get(ROLES)
        read = {role: picked_reads(picked) for role, picked in roles.items()} if isinstance(roles, dict) else {}
        self.roles = {role: picked for role, picked in read.items() if role and picked is not None and picked[1]}
        if self.chat_id is None and draft.get('project_id') is not None:
            self.project_id = draft['project_id']
            if self.moved is not None:
                self.moved()
        self._written.update(draft.get('written') or {})

    def retry(self):
        """Make again what failed (the save-error dialog's Retry), a closed tab's too: its deletes, then a save
        when one failed."""
        deletes, self._failed_deletes = self._failed_deletes, []
        for job in deletes:
            self.lane.submit(job)
        if self.error is not None:
            self.dirty = True
            self._flush()

    @property
    def failing(self):
        """Whether a write of this draft failed and is not made yet."""
        return self.error is not None or bool(self._failed_deletes)

    def flush(self):
        if self.closed:
            return False
        return self._flush()

    def _flush(self):
        if self.source is not None:
            GLib.source_remove(self.source)
            self.source = None
        if not self.dirty:
            return False
        if self.engine.stopped:
            if getattr(self.engine, 'reattaches', False):
                # No connection now: a save that failed, kept and made once the window has attached again.
                self._failed(ConnectionClosed('There is no connection to the engine'))
            return False
        try:
            draft = self.snapshot()
        except (ValueError, OSError) as exc:
            self.last_error = str(exc)
            return False
        self.dirty = False
        if has_saved_work(draft=draft):
            self.lane.submit(lambda: self._save(draft))
        else:
            self.delete(self.id, self.revision)
        return False

    def _save(self, draft):
        try:
            self._store(draft)
        except (DraftConflictError, SessionNotFoundError):
            pass  # a newer revision is kept, or the session is gone: there is nothing of this one to keep
        except Exception as exc:
            self._failed(exc)
            return
        self.error = None
        waiting, self._waiting = self._waiting, []
        for callback in waiting:
            GLib.idle_add(lambda callback=callback: callback() and False)

    def _failed(self, exc):
        self.error = exc
        self.dirty = True
        if self.failed is not None:
            GLib.idle_add(lambda: self.failed(self, exc) and False)

    def _store(self, draft):
        images = draft.get('images') or []
        keys = [hashlib.sha256(image.encode('utf-8')).hexdigest() for image in images]
        for fresh in (False, True):
            known = {} if fresh else self._written
            written = {}
            for key, image in zip(keys, images):
                if key not in written:
                    written[key] = known.get(key) or write_image(
                        self.engine, image, draft.get('chat_id'), draft['id'])['artifactId']
            served = {written[key]: attached_text.origin(image).said for key, image in zip(keys, images)
                      if attached_text.is_text(image)}
            record = {'id': draft['id'], 'mode': draft['mode'], 'text': draft.get('text', ''),
                      'settings': {**(draft.get('settings') or {}), **({SERVED: served} if served else {})},
                      'targets': draft.get('targets') or [],
                      'attachments': [written[key] for key in keys], 'revision': draft.get('revision', 0)}
            if draft.get('chat_id'):
                record['contextId'] = draft['chat_id']
            if draft.get('project_id'):
                record['projectId'] = draft['project_id']
            self._written = {}  # until it is saved, what was written may not be the draft's
            try:
                try:
                    self.engine.save_draft({'draft': record})
                except ProjectNotFoundError:  # deleted since: the draft stays, in no project, as a deletion leaves it
                    self.engine.save_draft({'draft': {**record, 'projectId': None}})
                    GLib.idle_add(self._project_gone, record['projectId'])
            except InvalidParamsError:
                if fresh or not images:
                    raise
                continue  # an artifact it knew is gone or taken: each image is written afresh, once
            self._written = written  # the draft holds these now; those it let go are removed
            return

    def _project_gone(self, project_id):
        if self.chat_id is None and self.project_id == project_id:
            if self.project_gone is not None:
                self.project_gone(project_id)
            self.project_id = None
        return False

    def delete(self, id=None, revision=None, then=None):
        """Discard a draft (this one without `id`), after every write asked before; `then` on the main loop after.
        With `revision`, one saved since is kept."""
        params = {'id': id or self.id}
        if revision is not None:
            params['expectedRevision'] = revision

        def job():
            self._written = {}  # what a deleted draft held may be gone: written afresh when next saved
            try:
                self.engine.delete_draft(params)
            except (DraftConflictError, SessionNotFoundError):
                pass  # saved since: kept
            except Exception as exc:
                self._failed_deletes.append(job)  # made again on Retry, `then` after it
                if self.failed is not None:
                    GLib.idle_add(lambda exc=exc: self.failed(self, exc) and False)
                return
            if then is not None:
                GLib.idle_add(lambda: then() and False)
        self.lane.submit(job)

    def after(self, callback):
        """Call `callback` on the main loop once every write asked so far has been made: after a failed save, once
        a save succeeds."""
        def job():
            if self.error is None:
                GLib.idle_add(lambda: callback() and False)
            else:
                self._waiting.append(callback)
        self.lane.submit(job)

    def settle(self, timeout=None):
        """Off the main thread: wait for every write asked so far, as a send must before it consumes the draft."""
        return self.lane.wait(timeout)

    @property
    def idle(self):
        return self.lane.idle

    def consumed(self):
        if self.source is not None:
            GLib.source_remove(self.source)
            self.source = None
        self.dirty = False

    def close(self, discard=False):
        if discard:
            self.consumed()
        else:
            self.flush()
        self.closed = True


def _file(image):
    """A base64 image or PDF, a data URL's or bare, or a text as a composer holds it, as (bytes, media type)."""
    if attached_text.is_text(image):
        return attached_text.data_of(image), attached_text.MEDIA
    data = image.split(',', 1)[-1]
    raw = base64.b64decode(data, validate=True)
    return raw, PDF if is_pdf(raw) else media_type(data)


def write_image(engine, image, session_id=None, draft_id=None, pages=None):
    """Store a base64 image or PDF, or a text (`attached_text.held`), as an artifact a request or a draft names: the one
    the session or the draft holds already with the same bytes, or a new one. `pages`, a PDF's as the composer counted them. The result of
    `artifacts/write`."""
    data, kind = _file(image)
    return write_whole(engine, data, kind, session_id, draft_id, pages if is_pdf_type(kind) else None)


def attach(engine, images, session_id=None, draft_id=None, pages=None):
    """Base64 images and PDFs, and texts, as the artifacts a request names, as (id, media type) in order; `pages` gives a
    PDF's pages by its base64, where they were counted."""
    attached = []
    for image in images:
        made = write_image(engine, image, session_id, draft_id, (pages or {}).get(image))
        attached.append((made['artifactId'], made['mediaType']))
    return attached


def read_image(engine, artifact_id):
    """An artifact's bytes. KeyError for one there is none of, or whose file is missing or damaged."""
    try:
        return read_whole(engine, artifact_id)[0]
    except (ArtifactNotFoundError, ArtifactMissingError, ArtifactDamagedError) as exc:
        raise KeyError(artifact_id) from exc


def as_held(data, media, served=None):
    """An artifact's bytes as a composer holds them: base64, or for a text what says too where it came from (`served`,
    `attached_text.Served`)."""
    if attached_text.is_text_type(media):
        return attached_text.held(data, served if isinstance(served, attached_text.Served) else attached_text.Served())
    return base64.b64encode(data).decode('ascii')


def read_draft(engine, draft_id):
    """A draft as a tab restores it: its text, settings and targets, `chat_id` its session's, `project_id` its project's, and its images as
    base64 (a text as a composer holds it), one whose file is lost left out; `pages`, a PDF's stored count by its base64,
    where the daemon has one;
    `written`, its images' artifacts for `DraftController.restored`; or None."""
    found = engine.get_draft({'id': draft_id})
    if found is None:
        return None
    images, written, pages = [], {}, {}
    settings = dict(found['settings'])
    served = settings.pop(SERVED, None)
    for attachment in found['attachments']:
        try:
            image = as_held(read_image(engine, attachment['artifactId']), attachment['mediaType'], attached_text.kept(
                served.get(attachment['artifactId']) if isinstance(served, dict) else None))
        except KeyError:
            continue  # lost or damaged: left out, as before
        images.append(image)
        if attachment.get('pages'):
            pages[image] = attachment['pages']
        written[hashlib.sha256(image.encode('utf-8')).hexdigest()] = attachment['artifactId']
    return dict(id=found['id'], mode=found['mode'], chat_id=found.get('contextId'), text=found['text'],
                project_id=found.get('projectId'), settings=settings, targets=found['targets'], revision=found['revision'], images=images,
                pages=pages, written=written)


def move_draft(engine, draft_id, project_id):
    """Put a draft no tab has open, and in no session, in a project, or with None out of its own: kept again as it is, with
    another project (`drafts/save` has no other way). Whether there was one. Drafts have no notice: another window that has this
    one open is not told, and puts its own project back at its next save."""
    found = engine.get_draft({'id': draft_id})
    if found is None:
        return False
    engine.save_draft({'draft': {
        **{key: found[key] for key in ('id', 'mode', 'text', 'settings', 'targets')}, 'projectId': project_id,
        'attachments': [each['artifactId'] for each in found['attachments']], 'revision': found['revision'] + 1}})
    return True
