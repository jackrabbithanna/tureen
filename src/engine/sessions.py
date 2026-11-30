"""Tureen's own calls on sessions, as the engine makes them in process: the sidebar's overview, a listing in pages,
search, rename, pin and settings, deleting every listed session, export, and what a chat's next turn is sent
after. Each takes and gives the plain records of `own`; a write answers once it is stored, and is told to every
listener of `notifications/sessions/list_changed`."""
import logging
from datetime import datetime
from gettext import gettext as _
from typing import Any, Callable, Optional

from .. import history
from ..export import export_json, export_markdown, session_snapshot
from ..settings_descriptors import MalformedSettings, SettingRefused
from . import own
from .errors import SessionNotFoundError, invalid
from .feed import STOPPED, UNSUBSCRIBED, Outbox

log = logging.getLogger(__name__)

# How long a client waits for `sessions/deleteAll`: each session's working runs are given the time one session's
# delete gives them (the engine's STOP_SECONDS each); a session with none is deleted in a few milliseconds.
DELETE_ALL_SECONDS = 120.0
# An export's text no one reads to its end is removed this long after it is made.
EXPORT_SECONDS = 300.0
FORMATS = {'markdown': ('text/markdown', export_markdown), 'json': ('application/json', export_json)}


def _when(text: str) -> float:
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        raise invalid('until: not a time', ('until',)) from None


class SessionCalls(own.Part):
    """The engine's calls on sessions (`Engine` is made of this). Its state: `_session_listeners`."""

    def _init_sessions(self):
        self._session_listeners: dict = {}  # id -> Outbox
        self._exports: set = set()  # the artifacts that hold an export's text, until it is read or let go

    # Reading.

    def get_session(self, params: Any) -> Optional[dict]:
        """`sessions/get`: the session's record (`contextId`, `kind`, `title`, `isPinned`, `origin`, `settings`,
        `createdAt`, `updatedAt`), or None."""
        params = own.params('sessions/get', self._in(params))
        return self._out(own.session(self.run_store.get_session(params['contextId'])))

    def sessions_overview(self, params: Any = None) -> dict:
        """`sessions/overview`: what a sidebar shows, in one read: a section for the drafts, the pinned sessions and
        each listed kind, each its first five rows (all when `expanded` names it) and whether there are `more`;
        the sessions a `query` finds, with what it found; and the titles that complete it."""
        params = own.params('sessions/overview', self._in(params or {}))
        expanded = set(params.get('expanded', ()))
        kinds = params.get('kinds')
        snapshot = history.sidebar_snapshot(self.connections, params.get('query', ''), expanded, kinds,
                                            params.get('modes'))
        sections = []
        for name, rows in [('drafts', snapshot['groups']['drafts'])] + [
                (name, snapshot['groups'][name]) for name in ('pinned', *history._listed(kinds))]:
            more = name not in expanded and len(rows) > history.SHOWN
            shown = rows if name in expanded else rows[:history.SHOWN]
            items = [own.draft_row(row) for row in shown] if name == 'drafts' else [own.session_row(row) for row in shown]
            sections.append({'name': name, 'items': items, 'more': more})
        return self._out({'sections': sections, 'suggestions': [own.suggestion(row) for row in snapshot['suggestions']]})

    def list_sessions(self, params: Any = None) -> dict:
        """`sessions/list`: the listed sessions, newest made first, a page at a time. A session keeps its place
        however it changes, so pages read while others write see each session that stays exactly once."""
        params = own.params('sessions/list', self._in(params or {}))
        limit = params.get('limit', own.PAGE)
        rows = history.session_page(self.connections, params.get('kinds'), params.get('pinned'),
                                    params.get('origin'), own.read_cursor(params.get('cursor'), (float, str)), limit)
        rows, following = own.page(rows, limit, lambda row: (float(row['created_at']), row['id']))
        return self._out(dict({'sessions': [own.session(row) for row in rows]},
                              **({'nextCursor': following} if following else {})))

    def search_sessions(self, params: Any) -> dict:
        """`sessions/search`: the listed sessions whose title, and the messages whose text, hold every word of
        `query` as a prefix; with `contextId`, that session's messages only (find in session)."""
        params = own.params('sessions/search', self._in(params))
        limit = params.get('limit', own.PAGE)
        rows = history.search_hits(self.connections, params['query'], params.get('contextId'),
                                   own.read_cursor(params.get('cursor'), (int, int)), limit)
        rows, following = own.page(rows, limit, lambda row: (row['phase'], row['rowid']))
        return self._out(dict({'hits': [own.hit(row) for row in rows]},
                              **({'nextCursor': following} if following else {})))

    def session_context(self, params: Any) -> dict:
        """`sessions/context`: the messages a chat's next turn is sent after, as its run reads them, for an
        estimate of the context it uses; images by artifact id."""
        from ..chat_run import context_of
        params = own.params('sessions/context', self._in(params))
        messages, _found = context_of(self.run_store.context_details(params['contextId']))
        return self._out({'messages': [own.context_message(message) for message in messages]})

    def export_session(self, params: Any) -> dict:
        """`sessions/export`: a listed session written out as a file is, in Markdown or JSON, stored as an artifact
        no run takes, its images in the text. The engine knows it by its table of exports (`_exports`): the text
        is removed once a reader has read it to its end, after `EXPORT_SECONDS` when none has, when the engine
        stops, and with its session; one a crash left is removed a day after, when Tureen starts."""
        params = own.params('sessions/export', self._in(params))
        context_id = params['contextId']
        session = self.run_store.get_session(context_id)
        if not history.is_listed(session):
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        hosts = self.host_store

        def host_name(host_id):
            return (hosts.get_host(host_id) or {}).get('name')
        snapshot = session_snapshot(self.run_store, self.artifact_store.read, host_name, session)
        media_type, write = FORMATS[params['format']]
        file = self.artifact_store.write(write(snapshot).encode('utf-8'), media_type)

        def store():
            if self.run_store.get_session(context_id) is None:
                return None  # deleted while it was written out
            return self.artifact_store.add(file, session_id=context_id)
        try:
            row = self.write(store)
        except BaseException:
            self.artifact_store.remove_files([file.id])
            raise
        if row is None:
            self.artifact_store.remove_files([file.id])
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        with self._lock:
            self._exports.add(row['id'])
        self.later(EXPORT_SECONDS, lambda: self._drop_export(row['id']))
        return self._out({'artifactId': row['id'], 'mediaType': media_type, 'size': row['size']})

    def _drop_export(self, artifact_id):
        """Remove an export's text, unless it is gone already."""
        with self._lock:
            if artifact_id not in self._exports:
                return
            self._exports.discard(artifact_id)
        try:
            self.write(lambda: self.artifact_store.remove(artifact_id))
        except Exception:
            log.warning('An export could not be removed; Tureen removes it when it starts a day later', exc_info=True)

    def _drop_exports(self):
        with self._lock:
            ids = list(self._exports)
        for artifact_id in ids:
            self._drop_export(artifact_id)

    # Writing.

    def update_session(self, params: Any) -> dict:
        """`sessions/update`: rename a session, pin or unpin a listed one, or replace its settings, as the settings
        store allows them. Returns the session."""
        params = own.params('sessions/update', self._in(params))
        context_id = params['contextId']
        if 'settings' in params:
            try:
                self.settings_store.check_session(params['settings'])
            except (MalformedSettings, SettingRefused) as exc:
                raise invalid(f'settings: {exc}', ('settings',)) from None
        runs = self.run_store

        def job():
            session = runs.get_session(context_id)
            if session is None:
                return None
            if 'isPinned' in params and not history.is_listed(session):
                return False
            if 'title' in params:
                runs.rename_session(context_id, params['title'])
            if 'isPinned' in params:
                history.pin_session(self.connections, context_id, params['isPinned'])
            if 'settings' in params:
                runs.set_session_settings(context_id, params['settings'])
            return runs.get_session(context_id)
        found = self.write(job)
        if found is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if found is False:
            raise invalid('isPinned: only a session the history lists is pinned', ('isPinned',))
        self._sessions_changed([context_id])
        return self._out(own.session(found))

    def delete_all_sessions(self, params: Any = None) -> dict:
        """`sessions/deleteAll`: delete every listed session of `kinds` (all listed kinds without) made at or before
        `until` (all without), each as `sessions/delete` does, its working runs given the time one session's delete
        gives them. One notice names every session deleted. Returns how many were deleted.

        The window's Clear History passes the moment its user confirmed, from the clock the sessions' `created_at`
        is stamped by (the same process's, in process; the daemon's host's, over a socket on that host): a session
        made after it has a later stamp, unless the wall clock is set back between the two."""
        params = own.params('sessions/deleteAll', self._in(params or {}))
        until = _when(params['until']) if 'until' in params else None
        ids = self.write(lambda: history.listed_sessions(self.connections, params.get('kinds'), until))
        deleted = []
        for context_id in ids:
            try:
                if self._delete_session(context_id, tell=False):
                    deleted.append(context_id)
            except Exception:
                log.exception('A session could not be deleted')
        if deleted:
            self._sessions_changed(deleted)
        return self._out({'deleted': len(deleted)})

    # The notice.

    def listen_sessions(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """`notifications/sessions/list_changed`: `deliver` gets `{contextIds}` whenever sessions are made, renamed,
        pinned, given settings or deleted; `closed` as for `listen`. Returns the subscription, for `unsubscribe`."""
        self._check_open()
        subscription = next(self._ids)
        outbox = Outbox(self._wrap(deliver), self._wrap(closed), self.queue_limit, {'requestId': subscription},
                        f'TureenEngineSessions{subscription}')
        with self._lock:
            stopped = self._stopped
            if not stopped:
                self._session_listeners[subscription] = outbox
        if stopped:
            outbox.end(STOPPED)
        outbox.start()
        return subscription

    def _sessions_changed(self, context_ids):
        with self._lock:
            listeners = list(self._session_listeners.items())
        for listener, outbox in listeners:
            if not outbox.put({'contextIds': list(context_ids)}):
                with self._lock:
                    self._session_listeners.pop(listener, None)

    def _end_session_listeners(self) -> list:
        """With the lock held: forget every listener; returns their outboxes, for the caller to end."""
        outboxes = list(self._session_listeners.values())
        self._session_listeners.clear()
        return outboxes

    def _unsubscribe_sessions(self, subscription) -> bool:
        with self._lock:
            outbox = self._session_listeners.pop(subscription, None)
        if outbox is not None:
            outbox.end(UNSUBSCRIBED, drain=False)
        return outbox is not None
