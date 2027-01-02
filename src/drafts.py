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
from typing import NamedTuple, Optional

from gi.repository import GLib

from . import attached_text, project_models, project_words
from .engine.artifacts import read_whole, write_whole
from .engine.connection import ConnectionClosed
from .engine.errors import (ArtifactDamagedError, ArtifactMissingError, ArtifactNotFoundError, DraftConflictError,
                            InvalidParamsError, ProjectNotFoundError, ProjectPlanNotFoundError, ProjectPlanRefusedError, SessionNotFoundError)
from .engine.records import DRAFT_CARRIES, DRAFT_REVIEWS, MOST_CARRIED
from .image_generation import media_type
from .records import Draft, has_saved_work
from .sent_files import PDF, is_pdf, is_pdf_type
from .task_states import REVIEW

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
# What a draft says of the project's plan it works on (`records.Draft.plan`).
PLAN = ('planId', 'planSent', 'planWork')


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
        self._project_id = None
        # The plan of that project the tab's first run works on, how it is sent and what for (`records.Draft.plan`), chosen before there is a session; None for none. Kept with
        # the draft, which hands it to the session. `plan_gone` is told, on the main loop, of one a save found deleted (`WorksOn.gone`), and `task_gone` of a task of it
        # that the plan has not. `task_was`, of a draft that was read back: the words its task was opened with (`{text, section}`), None where they are not known.
        self.plan = self.task_was = None
        self.plan_gone = self.task_gone = None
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
        # The id of the project whose instructions the tab has (`project_words.OF`), kept beside them.
        self.words_of = None
        self.carries = []  # the ids of the comments on a plan that its message was made of, until a run was made with it (`records.DRAFT_CARRIES`)
        self.reviewed = False  # of a draft that was read back: whether its tab was there to review a task (`records.DRAFT_REVIEWS`), until the tab took that up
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

    @property
    def project_id(self):
        return self._project_id

    @project_id.setter
    def project_id(self, project_id):
        """Another project has other plans: the one chosen goes with the one it is of."""
        if project_id != self._project_id:
            self._project_id, self.plan, self.task_was = project_id, None, None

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
                                (ROLES, {role: list(picked) for role, picked in self.roles.items()} or None),
                                (DRAFT_CARRIES, list(self.carries) or None), (DRAFT_REVIEWS, self._reviews() or None)):
                values['settings'].pop(name, None)
                if value is not None:
                    values['settings'][name] = value
            if self.words_of is not None and project_words.FIELD in values['settings']:
                values['settings'][project_words.OF] = self.words_of
        return asdict(Draft(id=self.id, mode=self.mode, chat_id=self.chat_id,
            revision=self.revision, project_id=None if self.chat_id else self.project_id, plan=None if self.chat_id else copy.deepcopy(self.plan),
            **copy.deepcopy(values)))

    def restored(self, draft):
        """A draft read back (`read_draft`) is this controller's: its revision, its project where it has no session, and its images
        known as stored."""
        self.revision = draft.get('revision', 0)
        settings = draft.get('settings') or {}
        self.chosen = settings.get(AS_OPENED) is not True
        led, own = settings.get(project_models.PART), settings.get(OWN)
        self.led = led if project_models.reads(led) else None
        self.own = picked_reads(own)
        self.words_of = settings.get(project_words.OF)
        carries = settings.get(DRAFT_CARRIES)
        self.reviewed = self.chat_id is None and settings.get(DRAFT_REVIEWS) is True
        self.carries = [each for each in carries if type(each) is int and each > 0][:MOST_CARRIED] if isinstance(carries, list) else []
        roles = settings.get(ROLES)
        read = {role: picked_reads(picked) for role, picked in roles.items()} if isinstance(roles, dict) else {}
        self.roles = {role: picked for role, picked in read.items() if role and picked is not None and picked[1]}
        if self.chat_id is None and draft.get('project_id') is not None:
            self.project_id = draft['project_id']
            self.plan, self.task_was = copy.deepcopy(draft.get('plan')), draft.get('task_was')
            if self.moved is not None:
                self.moved()
        self._written.update(draft.get('written') or {})

    def _reviews(self):
        return self.chat_id is None and self.plan is not None and (self.plan.get('planWork') or {}).get('for') == REVIEW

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
                if draft['mode'] == 'agent':
                    record.update(draft.get('plan') or {'planId': None})
            self._written = {}  # until it is saved, what was written may not be the draft's
            try:
                try:
                    self.engine.save_draft({'draft': record})
                except ProjectNotFoundError:  # deleted since: the draft stays, in no project, as a deletion leaves it
                    self.engine.save_draft({'draft': {**{key: value for key, value in record.items() if key not in PLAN}, 'projectId': None}})
                    GLib.idle_add(self._project_gone, record['projectId'])
                except (ProjectPlanNotFoundError, ProjectPlanRefusedError) as exc:
                    if record.get('planId') is None:
                        raise
                    if (exc.data or {}).get('reason') == 'taskGone' and (record.get('planWork') or {}).get('task') is not None:  # the plan has no such task: it works on the plan
                        self.engine.save_draft({'draft': {**record, 'planWork': None}})
                        GLib.idle_add(self._task_gone, record['planId'], record['planWork']['task'])
                    else:  # its plan was deleted, or is no longer this project's: it stays, on none
                        self.engine.save_draft({'draft': {**{key: value for key, value in record.items() if key not in PLAN}, 'planId': None}})
                        GLib.idle_add(self._plan_gone, record['planId'])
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

    def _plan_gone(self, plan_id):
        if self.chat_id is None and self.plan is not None and self.plan['planId'] == plan_id:
            self.plan = None
            if self.plan_gone is not None:
                self.plan_gone(plan_id)
        return False

    def _task_gone(self, plan_id, number):
        stands = self.plan if self.chat_id is None else None
        if stands is not None and stands['planId'] == plan_id and (stands.get('planWork') or {}).get('task') == number:
            self.plan, self.task_was = {**stands, 'planWork': {'for': 'plan'}}, None
            if self.task_gone is not None:
                self.task_gone(number)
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


def _project(engine, project_id):
    return engine.get_project({'id': project_id}) if project_id is not None else None


def _given_up(engine, found):
    """(the draft read, without the instructions of a project it is not in any more; for `read_draft`, `left`). Where some went it is
    kept again so."""
    if found.get('contextId') is not None or project_words.FIELD not in found['settings']:
        return found, None
    project = _project(engine, found.get('projectId'))
    settings, gone = project_words.left_out(found['mode'], found['settings'], project, project)
    found = {**found, 'settings': settings}
    if gone is None:
        return found, None
    found['projectId'] = project['id'] if project else None  # deleted since it was read: in none, as the deletion leaves it
    try:
        found['revision'] = _keep(engine, found, found['projectId'])
    except (DraftConflictError, ProjectNotFoundError, InvalidParamsError):
        log.info('A draft that changed as it was read was not kept without its old project’s instructions')
    return found, Left(gone[1]['project'], project['name'] if project else None,
                       project is None and gone[0] is not None and _project(engine, gone[0]) is None)


def _keep(engine, found, project_id):
    """Keep a draft again as `drafts/get` gave it, in this project; its revision."""
    return engine.save_draft({'draft': {
        **{key: found[key] for key in ('id', 'mode', 'text', 'settings', 'targets')}, 'projectId': project_id,
        'attachments': [each['artifactId'] for each in found['attachments']], 'revision': found['revision'] + 1}})['revision']


class Left(NamedTuple):
    """The instructions of a project were taken out of a draft as it was read: that project's name as they had it, the name of the one the
    draft is in, None for none, and whether the first is known to be deleted."""
    old: str
    project: Optional[str]
    deleted: bool


class DraftMoved(NamedTuple):
    """What `move_draft` did. `left`: the instructions that went, as `project_words.left_out` gives them, None for none."""
    left: Optional[tuple]


def read_draft(engine, draft_id):
    """A draft as a tab restores it: its text, settings and targets, `chat_id` its session's, `project_id` its project's, and its images as
    base64 (a text as a composer holds it), one whose file is lost left out; `pages`, a PDF's stored count by its base64,
    where the daemon has one;
    `written`, its images' artifacts for `DraftController.restored`; `plan`, the plan of its project it works on (`Draft.plan`), None for none, and `task_was`, the words
    a task of it was opened with, where they are known; or None. The instructions of a project it is not in any more, deleted or
    left, are not in its settings (`project_words.left_out`), and `left` (`Left`) says so, None for none."""
    found = engine.get_draft({'id': draft_id})
    if found is None:
        return None
    images, written, pages = [], {}, {}
    found, left = _given_up(engine, found)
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
                pages=pages, written=written, left=left, plan={key: found.get(key) for key in PLAN} if found.get('planId') is not None else None,
                task_was=found.get('planTaskWas'))


def move_draft(engine, draft_id, project_id, back=None):
    """Put a draft no tab has open, and in no session, in a project, or with None out of its own: kept again as it is, with
    another project (`drafts/save` has no other way), but for the instructions of a project it is not in then, which go
    (`project_words.left_out`). That is done here and not by the engine, to which a draft's settings are a tab's own: where a chat's
    system prompt stands in them only the window knows. `back`, those a move before took out (`DraftMoved.left`), put in again where that is
    the move's Undo and the draft is in their project again. A `DraftMoved`; None where there is no such draft. Drafts have no notice:
    another window that has this one open is not told, and puts its own project back at its next save."""
    found = engine.get_draft({'id': draft_id})
    if found is None:
        return None
    settings, left = found['settings'], None
    if project_words.FIELD in settings:
        settings, left = project_words.left_out(found['mode'], settings, _project(engine, found.get('projectId')), _project(engine, project_id))
    if back is not None and project_id is not None and back[0] == project_id:
        settings = project_words.put_in(found['mode'], settings, back)
    _keep(engine, {**found, 'settings': settings}, project_id)
    return DraftMoved(left)
