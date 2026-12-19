"""What tests read and write of the store directly, as fixtures and checks, now that no view does: the history's
sessions and drafts, artifacts and the export snapshot, in the shapes the tests compare. Each takes the
`ChatStorage`; a write runs on its writer, in order with the others, and returns the writer's future."""
import base64
import copy
import hashlib

from src import drafts, history
from src.artifact_ids import ArtifactError
from src.chat_run import context_of
from src.export import session_snapshot
from src.image_generation import media_type


def get_chat(storage, chat_id):
    """A session the history lists (its run store row), or None."""
    session = storage.db.runs.get_session(chat_id)
    return session if history.is_listed(session) else None


def conversation_page(storage, chat_id, match_uid=None):
    """A listed session as a tab opens it, with the message a search found; or None."""
    session = get_chat(storage, chat_id)
    return None if session is None else dict(session, match_uid=match_uid)


def export_snapshot(storage, chat_id):
    """What export writes of a listed session; or None."""
    session = get_chat(storage, chat_id)
    if session is None:
        return None
    def host_name(host_id):
        return (storage.get_host(host_id) or {}).get('name')
    return session_snapshot(storage.db.runs, storage.db.artifacts.read, host_name, session)


def sidebar_snapshot(storage, query='', expanded=(), kinds=None, modes=None):
    return history.sidebar_snapshot(storage.db.connections, query, expanded, kinds, modes)


def listed_sessions(storage, on_done=None):
    return storage.submit(history.listed_sessions, storage.db.connections, on_done=on_done)


def keep_draft(runs, draft, files=()):
    """Keep a draft (a run store row's fields) with its attachments as (bytes, media type), as the engine's
    `artifacts/write` and `drafts/save` do: one the draft or its session holds already is named again. Returns
    whether it was kept: not when a newer revision is, or its session is gone."""
    from src.run_store import DraftConflict, SessionGone
    session_id, named, ids = draft.get('session_id'), {}, []
    for data, kind in files:
        key = (hashlib.sha256(data).hexdigest(), kind)
        if key not in named:
            named[key] = runs.adopt(runs.artifacts.write(data, kind), session_id, draft['id'])[0]
        ids.append(named[key])
    try:
        runs.save_named_draft(draft, ids)
    except (DraftConflict, SessionGone):
        with runs.connections.connection() as conn:
            unheld = [artifact_id for artifact_id in set(ids) if not conn.execute(
                'SELECT 1 FROM artifacts a WHERE a.id=? AND (a.run_id IS NOT NULL OR EXISTS ('
                'SELECT 1 FROM draft_artifacts d WHERE d.artifact_id=a.id))', (artifact_id,)).fetchone()]
        for artifact_id in unheld:  # written for it, and no one's: nothing is kept, as before
            runs.artifacts.remove(artifact_id)
        return False
    return True


def draft_with_files(runs, draft_id):
    """A draft (its row) with `files`: its attachments in order, each `id`, `media_type` and `data`, one whose file
    is lost or damaged left out; or None."""
    found = runs.get_draft_row(draft_id)
    if found is None:
        return None
    files = []
    for artifact_id, kind in found.pop('attachments'):
        try:
            files.append({'id': artifact_id, 'media_type': kind, 'data': runs.artifacts.read(artifact_id)})
        except (KeyError, OSError, ArtifactError):
            continue
    return dict(found, files=files)


def discard_draft(runs, draft_id, revision=None):
    """Delete a draft as `drafts/delete` does; whether there was one no newer than `revision`."""
    from src.run_store import DraftConflict
    try:
        return runs.discard_draft(draft_id, revision)
    except DraftConflict:
        return False


def get_draft(storage, draft_id):
    """A draft with `chat_id` and its images as base64, a lost file left out; or None."""
    found = draft_with_files(storage.db.runs, draft_id)
    if found is None:
        return None
    files = found.pop('files')
    return dict(found, chat_id=found.pop('session_id'),
                images=[base64.b64encode(file['data']).decode('ascii') for file in files])


def _files(images):
    """Base64 images and PDFs as (bytes, media type), a PDF by its first bytes."""
    files = []
    for image in images:
        data = image.split(',', 1)[-1]
        raw = base64.b64decode(data, validate=True)
        files.append((raw, 'application/pdf' if raw.startswith(b'%PDF-') else media_type(data)))
    return files


def save_draft(storage, draft, on_done=None):
    """Keep a draft as a tab gave it (`chat_id`, base64 `images`)."""
    draft = copy.deepcopy(draft)
    return storage.submit(lambda: keep_draft(storage.db.runs, dict(draft, session_id=draft.get('chat_id')),
                                             _files(draft.get('images', []))), on_done=on_done)


def delete_draft(storage, draft_id, revision=None, on_done=None):
    return storage.submit(discard_draft, storage.db.runs, draft_id, revision, on_done=on_done)


def update_title(storage, chat_id, title, on_done=None):
    return storage.submit(storage.db.runs.rename_session, chat_id, title, on_done=on_done)


def update_chat_pinned(storage, chat_id, is_pinned, on_done=None):
    return storage.submit(history.pin_session, storage.db.connections, chat_id, is_pinned, on_done=on_done)


def chat_context(storage, session_id):
    messages, _found = context_of(storage.db.runs.context_details(session_id))
    return messages


def read_artifact(storage, artifact_id):
    """An artifact's bytes; KeyError for none, or a missing or damaged file."""
    try:
        return storage.db.artifacts.read(artifact_id)
    except ArtifactError as exc:
        raise KeyError(artifact_id) from exc


def adopt(runs, files, session_id=None, draft_id=None):
    """Base64-free (bytes, media type) files as the artifacts a request names, as (id, media type) in order; one
    the draft or the session holds already is named again."""
    return [runs.adopt(runs.artifacts.write(data, kind), session_id, draft_id) for data, kind in files]


def attach(storage, images, session_id=None, draft_id=None):
    """On the writer: base64 images as the artifacts a request names, as (id, media type)."""
    return storage.submit(adopt, storage.db.runs, _files(images), session_id, draft_id)


def after_pending_writes(storage, callback):
    return storage.submit(lambda: None, on_done=callback)


def settled(storage):
    """Whether every write asked is stored: the drafts' calls made, and the writer idle."""
    return not drafts.writing() and storage.writer.idle
