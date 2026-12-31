"""Tureen's own calls on drafts, as the engine makes them in process: what a form holds before it is sent, kept by
id, its attachments artifacts stored first (`artifacts/write`) and named by id. A draft's `revision` is its
writer's count of edits: a write older than what is kept is refused (`DraftConflictError`), so a late save never
undoes a newer one. Nothing is announced: a draft belongs to one tab."""
from gettext import gettext as _
from typing import Any, Optional

from .. import history
from ..artifact_ids import check_id
from ..project_store import ProjectGone
from ..run_store import DraftConflict, QuickSession, SessionGone
from . import own
from . import records as rec
from .errors import DraftConflictError, SessionNotFoundError, invalid
from .projects import refused


def _conflict(exc: DraftConflict) -> DraftConflictError:
    return DraftConflictError(f'The draft is kept at revision {exc.revision}, newer than this write',
                              {'revision': exc.revision})


class DraftCalls(own.Part):
    """The engine's calls on drafts (`Engine` is made of this)."""

    def list_drafts(self, params: Any = None) -> dict:
        """`drafts/list`: the drafts the history lists (one that holds work, whose session has no run yet), newest
        saved first, a page at a time; with `query`, those whose text holds its words."""
        params = own.params('drafts/list', self._in(params or {}))
        limit = params.get('limit', own.PAGE)
        rows = history.draft_page(self.connections, params.get('query', ''), params.get('modes'),
                                  own.read_cursor(params.get('cursor'), (float, str)), limit)
        rows, following = own.page(rows, limit, lambda row: (float(row['updated_at']), row['id']))
        return self._out(dict({'drafts': [own.draft_row(row) for row in rows]},
                              **({'nextCursor': following} if following else {})))

    def get_draft(self, params: Any) -> Optional[dict]:
        """`drafts/get`: the draft, its attachments in order (`artifactId`, `mediaType`, and a PDF's stored `pages`
        where there are some), and its own project (`projectId`, null for none and for a session's draft, which is in
        the session's); None for none."""
        params = own.params('drafts/get', self._in(params))
        found = self.run_store.get_draft_row(params['id'])
        if found is None:
            return self._out(None)
        draft = {'id': found['id'], 'mode': found['mode'], 'text': found['text'], 'settings': found['settings'],
                 'targets': found['targets'], 'revision': found['revision'],
                 'attachments': [{'artifactId': artifact_id, 'mediaType': media_type,
                                  **({'pages': found['pages'][artifact_id]} if artifact_id in found['pages'] else {})}
                                 for artifact_id, media_type in found['attachments']],
                 'updatedAt': rec.timestamp(found['updated_at']), 'projectId': found['project_id']}
        if found['session_id']:
            draft['contextId'] = found['session_id']
        return self._out(draft)

    def save_draft(self, params: Any) -> dict:
        """`drafts/save` `{draft}`: keep it, at its `revision`, naming its attachments by artifact id. Refused when
        a newer revision is kept (`DraftConflictError`) or its session is gone (`SessionNotFoundError`); an
        attachment it may not name (none, or another session's) is invalid, and so is a draft of a quick ask's
        session, which keeps none. `projectId` is the project of a draft with no session (null or left out, none), an
        archived one too: a draft names one that is there (`ProjectNotFoundError`), and with a `contextId` none (invalid:
        it is in its session's)."""
        params = own.params('drafts/save', self._in(params))
        given = params['draft']
        if given.get('projectId') is not None and 'contextId' in given:
            raise invalid("draft/projectId: a session's draft is in its session's project and names none",
                          ('draft', 'projectId'))
        attachments = given.get('attachments', [])
        for index, artifact_id in enumerate(attachments):
            try:
                check_id(artifact_id)
            except ValueError:
                raise invalid(f'draft/attachments/{index}: not an artifact id', ('draft', 'attachments', index)) from None
        draft = {'id': given['id'], 'mode': given['mode'], 'session_id': given.get('contextId'),
                 'text': given.get('text', ''), 'settings': given.get('settings', {}),
                 'targets': given.get('targets', []), 'revision': given['revision'],
                 'project_id': given.get('projectId')}
        try:
            revision = self.write(lambda: self.run_store.save_named_draft(draft, attachments))
        except DraftConflict as exc:
            raise _conflict(exc) from None
        except ProjectGone as exc:
            raise refused(exc) from None
        except QuickSession:
            raise invalid("draft/contextId: a quick ask's session keeps no draft", ('draft', 'contextId')) from None
        except SessionGone:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': draft['session_id']}) from None
        except KeyError as exc:
            index = attachments.index(exc.args[0]) if exc.args and exc.args[0] in attachments else 0
            raise invalid(f'draft/attachments/{index}: no artifact {exc.args[0]!r} can be named here',
                          ('draft', 'attachments', index)) from None
        return self._out({'id': draft['id'], 'revision': revision})

    def delete_draft(self, params: Any) -> dict:
        """`drafts/delete`: discard the draft and the attachments no run took. With `expectedRevision`, one kept at
        a newer revision is refused (`DraftConflictError`) and stays. Returns `{deleted}`: whether there was one."""
        params = own.params('drafts/delete', self._in(params))
        try:
            deleted = self.write(lambda: self.run_store.discard_draft(params['id'], params.get('expectedRevision')))
        except DraftConflict as exc:
            raise _conflict(exc) from None
        return self._out({'deleted': bool(deleted)})
