"""Tureen's own calls on sessions, as the engine makes them in process: the sidebar's overview, a listing in pages,
search, rename, pin, settings and a move to the history, deleting every listed session, export, and what a chat's
next turn is sent after. Each takes and gives the plain records of `own`; a write answers once it is stored, and is
told to every listener of `notifications/sessions/list_changed`.

The activity's sweep (`sweep_activity`): the daemon deletes, as it starts and once a day after, the activity
record's sessions (origin `cli` or `mcp`, and a `tool` run's of any origin) last active longer ago than the setting
`activity.keep_days`, none with a run working or waiting, `SWEEP_MOST` at a pass."""
import logging
import time
from datetime import datetime
from gettext import gettext as _
from typing import Any, Callable, Iterable, Optional

from .. import history, project_words, session_states
from ..agent import notes as session_notes
from ..agent.presets import PROJECT_PLANS, requested, session_tools
from ..agent.request import RECIPE
from ..export import export_json, export_markdown, session_snapshot
from ..plan_work_store import next_of
from ..project_models import COMPACT, PART
from ..project_store import APART, AUTOMATIC, NoPlan, ProjectError, ProjectGone, Work, work_of
from ..settings_descriptors import MalformedSettings, SettingRefused, validate
from ..settings_registry import KEEP_DAYS, MOST_DAYS
from . import own
from . import records as rec
from .errors import (ClientNotPermittedError, SessionNotFoundError, TaskNotFoundError, UnsupportedOperationError,
                     invalid)
from .names import CLEARED_BY_AGENT, CLEARED_BY_PERSON, NOT_COMMANDS, SESSION_BUSY, SESSION_QUEUED, WINDOW
from .plan_work import kept_back_details, untold_details
from .project_plans import next_work, refused as plan_refused, work_given
from .projects import move_refusal, plan_refusal, refused
from .feed import STOPPED, UNSUBSCRIBED, Outbox
from .outline import KINDS, outline
from .project_models import ASKING, same

log = logging.getLogger(__name__)

# An export's text no one reads to its end is removed this long after it is made.
EXPORT_SECONDS = 300.0
FORMATS = {'markdown': ('text/markdown', export_markdown), 'json': ('application/json', export_json)}
DAY = 24 * 3600.0
# The sweep: its first pass this long after the daemon serves, then one a day; at most this many sessions a pass,
# and the next pass soon when a pass found that many.
SWEEP_FIRST_SECONDS = 2.0
SWEEP_SECONDS = DAY
SWEEP_MOST = 100
SWEEP_AGAIN_SECONDS = 60.0
# The moves of origin `sessions/update` makes: a command's session, and a quick ask's, to the history.
MOVES = (('cli', history.HISTORY), (history.QUICK, history.HISTORY))


def _apart() -> Exception:
    return invalid("projectId: a quick ask's session (quick) and an outside client's (mcp) are in no project", ('projectId',))


def _when(text: str) -> float:
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        raise invalid('until: not a time', ('until',)) from None


def changed_parts(settings: dict, change: dict) -> dict:
    """A session's `settings` with each part `change` names given its value, a null one removed."""
    for part, value in change.items():
        if value is None:
            settings.pop(part, None)
        else:
            settings[part] = value
    return settings


def settings_refusal(caller, session: dict) -> Optional[ClientNotPermittedError]:
    """Why `caller` may not change `session`'s own settings (`sessions/update`'s `settings` and `settingsChange`, the
    session's role and allowed-model calls), or None when it may (step 5's decision 8): a window changes any session's,
    a command those of a session a command made (origin `cli`), any other client none. In process there is no caller:
    the window's own engine. A starting message's `sessionSettings` is not asked: it makes a session its sender owns."""
    if caller is None or caller.kind == WINDOW or (caller.kind == 'command' and session.get('origin') == 'cli'):
        return None
    return ClientNotPermittedError("Only the window may change this session's settings; a command changes those of a "
                                   'session a command made', {'reason': NOT_COMMANDS})


def quick_refusal(caller) -> Optional[ClientNotPermittedError]:
    """Why `caller` may not make a quick ask's session, send in one or move it to the history, or None when it may: a
    window alone may (in process, with no caller, the window's own engine)."""
    if caller is None or caller.kind == WINDOW:
        return None
    return ClientNotPermittedError("Only the window may make, continue or move a quick ask's session")


class SessionCalls(own.Part):
    """The engine's calls on sessions (`Engine` is made of this). Its state: `_session_listeners`."""
    asking: Any
    _sent_before: Any
    _tell_plans: Callable[[Iterable[tuple]], None]
    _also_told: Callable[..., list]
    _plans_kept_back: Callable[[Any], Optional[Callable[[str], bool]]]

    def _init_sessions(self):
        self._session_listeners: dict = {}  # id -> Outbox
        self._exports: set = set()  # the artifacts that hold an export's text, until it is read or let go

    # Reading.

    def get_session(self, params: Any) -> Optional[dict]:
        """`sessions/get`: the session's record (`contextId`, `kind`, `title`, `isPinned`, `origin`, `settings`,
        `createdAt`, `updatedAt`, `planApproval`, `projectId`, `planId`, `planSent`, `planWork`, `state`), or None; for one whose run is queued, how many
        queued runs begin before it too (`ahead`); and for one on a project's plan what its next run is for, as things are now, or why none would be made (`nextWork`,
        `plan_work_store.next_of`), since `planWork` goes on naming a task that is done.

        With `asksOf`, a model, also what a message would be asked about it before it is sent, as things are now: `asks`, the `models` a
        `ProjectModelsError` holds, `[]` for nothing. It is that model in its place: the session's own, or with `role` that role's, or with `leads` the one
        Model for Compact names. It is the look the send takes (`project_models`), and no host is asked anything."""
        params = own.params('sessions/get', self._in(params))
        with self.connections.connection() as conn:
            conn.execute('BEGIN')
            row = self.run_store.get_session(params['contextId'])
            if row is not None:
                session_states.with_states(conn, [row])
                if row['state'] == SESSION_QUEUED:
                    row['ahead'] = session_states.ahead_of(conn, row['id'])
                work = next_of(conn, row)
                if work is not None:
                    row['next_work'] = next_work(work)
        found = own.session(row)
        if found is not None and 'asksOf' in params:
            found['asks'] = self._asks_of(found, params['asksOf'])
        return self._out(found)

    def _asks_of(self, session: dict, asked: dict) -> list:
        """What is asked of the model `asked` names, in its place in a run of the `session`."""
        model, role = {key: asked[key] for key in ('hostId', 'model')}, asked.get('role')
        settings, record, leads = session['settings'] or {}, {'kind': session['kind']}, []
        if role is not None:
            own = settings.get('roles') or {}
            bound = own.get(role) or self.asking.binding(role)
            if bound is None or not same(bound, model):
                settings = {**settings, 'roles': {**own, role: model}}  # the tab has it bound so, and its message would say so
            record['toolNames'] = list(ASKING)
        elif 'leads' in asked:
            # What it is judged by goes by whether the session's own model is another.
            target = (self.run_store.newest_request(session['contextId']) or {}).get('target')
            record.update({'target': target} if target else {})
            leads.append((COMPACT, model))
        else:
            record['target'] = model
        looks = self.asking.looks(settings, record, (), self._sent_before(session['contextId']), leads=leads,
                                  profile='agent' if session['kind'] == 'agent' else 'tab')
        return [look.asked for look in looks if look.role == role and look.asked is not None and same(look.now, model)]

    def session_seen(self, params: Any) -> dict:
        """`sessions/seen` (WP-435), the window's alone: the session's tab is in view, so what came of its newest run is read,
        and the session is no longer `failed` or `finished`. Nothing is written, nor told, where it was neither; returns
        whether it was (`changed`)."""
        context_id = own.params('sessions/seen', self._in(params))['contextId']
        changed = session_states.unread(self.connections, context_id) and bool(
            self.write(lambda: session_states.see(self.connections, context_id)))
        if changed:
            self._sessions_changed([context_id])
        return self._out({'changed': changed})

    def sessions_attention(self, params: Any = None) -> dict:
        """`sessions/attention` (WP-435), the window's alone: the sessions that wait for the person, those that failed and are
        not read, those at work and those queued, in that order and each the longest so first, wherever they are: in any project
        or none, and a command's or an outside client's whose run waits for the window. `session_states.MOST` at most, `more`
        where there are others; `waiting`, `failed` and `working`, the queued counted among these, are of them all."""
        own.params('sessions/attention', self._in(params or {}))
        found = session_states.attention(self.connections)
        return self._out({**found, 'sessions': [own.attention_row(row) for row in found['sessions']]})

    def move_effects(self, params: Any) -> dict:
        """`sessions/moveEffects` (WP-434), the window's alone: what a move of a session, or of a draft in none (`draftId`), to
        the project `projectId`, or out of its own with null, would be between: its `kind` (a draft's mode), the project it is
        in (`from`) and the other (`to`), each null for none, with how many `collections`, `notes` (WP-438) and approval `rules` (WP-439) it has,
        and how many `plans` that are not finished (WP-467);
        whether its next run is an agent's that may search collections, which alone is told of its project's (`searches`);
        whether it is an agent's with memory on, which alone is sent its project's notes (`remembers`, never a recipe's);
        whether it is an agent's with **Project Plans** on, which alone is told of its project's plans (`toldOfPlans`, never a recipe's); and
        whether a run of the session is not finished (`unfinished`), which keeps the project it began in. What a kind's runs take from their
        project is the reader's to know. `plan`, its `{id, number, name}`, is there where it works on a plan of the project it leaves, and will
        work on none; and `planWasGiven` says whether a run of the session was given a note of that very plan, so that something of it is sent no more. Writes nothing; refused as the move would be: a session or a draft that is gone, a
        project there is none of or an archived one, and any project for a session that is in no project ever."""
        params = own.params('sessions/moveEffects', self._in(params))
        context_id, draft = params.get('contextId'), None
        if context_id is None:
            draft = self.run_store.get_draft_row(params['draftId'])
            context_id = draft and draft['session_id']
        session = self.run_store.get_session(context_id) if context_id is not None else None
        if session is None and (draft is None or context_id is not None):
            raise SessionNotFoundError(_('Conversation no longer exists.'),
                                       {key: params[key] for key in ('contextId', 'draftId') if key in params})
        if session is not None and session['origin'] in APART and params['projectId'] is not None:
            raise _apart()
        try:
            if params['projectId'] is not None:
                self.project_store.check_open(params['projectId'])
        except ProjectError as exc:
            raise refused(exc) from None

        def side(project_id: Optional[str]) -> Optional[dict]:
            project = self.project_store.get(project_id) if project_id is not None else None
            return None if project is None else {'id': project['id'], 'name': project['name'],
                                                 'collections': len(project['collections']), 'notes': project['notes'],
                                                 'rules': project['rules'],
                                                 'plans': self.project_plan_store.count_told(project['id'])}
        found: Any = session if session is not None else draft
        new = side(params['projectId'])
        if new is None and params['projectId'] is not None:
            raise refused(ProjectGone(params['projectId']))  # deleted since it was looked at above
        plan = self.project_plan_store.named(found['plan_id']) if found['plan_id'] and found['project_id'] != params['projectId'] else None
        return self._out({'kind': found['kind' if session is not None else 'mode'], 'from': side(found['project_id']),
                          'to': new, 'searches': self._next_searches(found, session is not None),
                          'remembers': self._next_remembers(found, session is not None),
                          'toldOfPlans': self._next_told_of_plans(found, session is not None),
                          'planWasGiven': plan is not None and session is not None and self.plan_work_store.was_given(session['id'], plan['id']),
                          'unfinished': session is not None and self.run_store.has_open_run(context_id),
                          **({'plan': plan} if plan is not None else {})})

    def _next_searches(self, found: dict, is_session: bool) -> bool:
        """Whether the next run of a session, or of a draft in none, is an agent's with the search of collections on, by its settings
        or by the default they leave (`agent.presets.session_tools`): the run that is sent the names of its project's
        (`project_words`)."""
        if found['kind' if is_session else 'mode'] != 'agent' or self.context is None:
            return False
        settings = found['settings'] if is_session else {'request': found['settings']}
        return project_words.SEARCH in session_tools(settings, self.context.tools)

    def _next_remembers(self, found: dict, is_session: bool) -> bool:
        """Whether the next run of a session, or of a draft in none, is an agent's that is sent notes, by its settings and the setting
        `agent.memory` (`agent.notes.is_on`)."""
        if found['kind' if is_session else 'mode'] != 'agent' or is_session and self.run_store.newest_kind(found['id']) == RECIPE:
            return False
        settings = found['settings'] if is_session else {'request': found['settings']}
        return session_notes.is_on(requested(settings), self.settings_store)

    def _next_told_of_plans(self, found: dict, is_session: bool) -> bool:
        """Whether the next run of a session, or of a draft in none, is one that is told of its project's plans (`agent.presets.told_of_plans`), by
        its settings or by the default they leave, as `_next_searches`: an agent's with their switch on, and never a recipe's."""
        if (found['kind' if is_session else 'mode'] != 'agent' or self.context is None
                or is_session and self.run_store.newest_kind(found['id']) == RECIPE):
            return False
        settings = found['settings'] if is_session else {'request': found['settings']}
        return PROJECT_PLANS in session_tools(settings, self.context.tools)

    def sessions_overview(self, params: Any = None) -> dict:
        """`sessions/overview`: what a sidebar shows, in one read: a section for the drafts, the pinned sessions and
        each listed kind, each its first five rows (all when `expanded` names it) and whether there are `more`, a kind's
        being those in no project; the groups of the `projects` used last with these kinds, and of every other with a session
        of them that waits (`history.project_groups`), whose further rows `sessions/list` gives in pages; with a `query` the
        sessions it finds in the sections, whatever their project, with what it found, and no
        such group; and the titles that complete it."""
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
        projects = [own.project_group(group) for group in snapshot['projects']]
        return self._out({'sections': sections, 'projects': projects,
                          'suggestions': [own.suggestion(row) for row in snapshot['suggestions']]})

    def list_sessions(self, params: Any = None) -> dict:
        """`sessions/list`: the listed sessions, newest made first, a page at a time. A session keeps its place
        however it changes, so pages read while others write see each session that stays exactly once. `origin` is
        one origin or a list of them (the activity's two, `cli` and `mcp`, in one list); without, every origin but a
        quick ask's (`quick`), which no listing shows. With `projectId`, the history's sessions of that project (null: those
        in none), the pinned first and then the one last active first (`history.session_page`); an origin asked beside
        it stands, and with `states` beside it, only those in one of these states, null for in none. One of the activity's among them
        says when the sweep removes it (`removedAt`, `_removals`), where it has no run under way and the activity is not kept for ever."""
        params = own.params('sessions/list', self._in(params or {}))
        limit, of_project = params.get('limit', own.PAGE), 'projectId' in params
        if 'states' in params and not of_project:
            raise invalid('states: asked beside projectId alone', ('states',))
        after = own.read_cursor(params.get('cursor'), (int, float, str) if of_project else (float, str))
        rows = history.session_page(self.connections, params.get('kinds'), params.get('pinned'), params.get('origin'),
                                    after, limit, **({'project': params['projectId'], 'states': params.get('states')}
                                                     if of_project else {}))
        rows, following = own.page(rows, limit, lambda row: (
            *((int(row['is_pinned']), float(row['updated_at'])) if of_project else (float(row['created_at']),)), row['id']))
        if of_project:
            self._removals(rows)
        return self._out(dict({'sessions': [own.session(row) for row in rows]},
                              **({'nextCursor': following} if following else {})))

    def search_sessions(self, params: Any) -> dict:
        """`sessions/search`: the listed sessions whose title, and the messages whose text, hold every word of
        `query` as a prefix, each with its project, an archived one too; with `contextId`, that session's messages only
        (find in session)."""
        params = own.params('sessions/search', self._in(params))
        limit = params.get('limit', own.PAGE)
        rows = history.search_hits(self.connections, params['query'], params.get('contextId'),
                                   own.read_cursor(params.get('cursor'), (int, int)), limit)
        rows, following = own.page(rows, limit, lambda row: (row['phase'], row['rowid']))
        return self._out(dict({'hits': [own.hit(row) for row in rows]},
                              **({'nextCursor': following} if following else {})))

    def session_context(self, params: Any, caller: Any = None) -> dict:
        """`sessions/context`: the messages a chat's next turn is sent after, as its run reads them (a compacted chat's, from
        its summary on), for an estimate of the context it uses; images by artifact id. A program an agent started (`caller`, the server's, is marked) is not told
        what a result says of a task of a project's plan (`plan_work.untold_details`), nor what the plan tools said and were told in a run of a project whose plans it may not read."""
        from ..chat_run import context_of, sent_messages
        params = own.params('sessions/context', self._in(params))
        session = self.run_store.get_session(params['contextId'])
        read = sent_messages if session is not None and session['kind'] == 'chat' else context_of
        details = self.run_store.context_details(params['contextId'])
        kept = self._plans_kept_back(caller)
        if kept is not None:
            details = untold_details(kept_back_details(details, [run_id for run_id in details['runs'] if kept(run_id)]))
        messages, _found = read(details)
        return self._out({'messages': [own.context_message(message) for message in messages]})

    def session_plan(self, params: Any) -> dict:
        """`sessions/plan`: the session's plan as it stands (`agent.plan.session_plan`: its first agent's newest, in
        whichever of its current runs it was written, read without folding a log), the run it was written in and
        whether that is the session's newest, how many steps are completed of how many, and the plans of the newest
        run's sub-agents, that run alone folded (`agent.plan.answer`); and where the session's plan was approved
        (WP-285), the approved plan's text (`text`) and when and in which run (`approval`). Read-only, as
        `sessions/context` is."""
        from ..agent import plan as plans
        from ..run_words import agents, plan_of
        from .reader import RunReader
        params = own.params('sessions/plan', self._in(params))
        found = self.run_store.newest_activity(params['contextId'], plans.TYPE)
        session = self.run_store.get_session(params['contextId'])
        approval = (session or {}).get('plan_approval')
        children = []
        if found['newest'] is not None:
            reader = RunReader(found['newest'])
            reader.feed_rows(self.run_store.read_events(found['newest']))
            children = [(agent.id, agent.name, agent.state, plan_of(agent.items, agent.id))
                        for agent in agents(reader.root)]
        return self._out(dict(plans.answer(plans.session_plan(found, approval), children),
                              approval=own.plan_approval(approval)))

    def session_plan_document(self, params: Any) -> dict:
        """`sessions/planDocument`: the session's plan document (`agent.plan_document`, WP-330), its newest version that is
        not superseded, or the one numbered `version`, with its text (`document`; null for none, or where it was
        cleared), and every version kept without its text (`versions`), newest first, one that cleared it with the size 0. Where
        it is cleared, `clearedBy` says who did (`_cleared_by`). Read-only, as `sessions/plan` is."""
        params = own.params('sessions/planDocument', self._in(params))
        runs, context_id = self.run_store, params['contextId']
        found = runs.plan_document(context_id, params.get('version'))
        versions = runs.plan_document_versions(context_id)
        stands = next((row for row in versions if not row['superseded']), None)
        by = {'clearedBy': self._cleared_by(context_id, stands)} if stands is not None and not stands['size'] else {}
        return self._out({'document': own.plan_version(found) if found is not None else None,
                          'versions': [own.plan_version(row) for row in versions], **by})

    def _cleared_by(self, context_id: str, row: dict) -> str:
        """Who cleared the session's plan document with its version `row` (WP-418). The agent's clearing is in its run's log,
        and the person's, which is never written while a run of the session is open, is in none."""
        from ..run_words import PLAN_DOCUMENT
        found = self.run_store.newest_activity(context_id, PLAN_DOCUMENT, (row['run_id'],))['found']
        if found is not None and (found['content'] or {}).get('version') == row['version']:
            return CLEARED_BY_AGENT
        run = self.run_store.get_run(row['run_id'])
        return CLEARED_BY_PERSON if run is not None and run['state'] in rec.TERMINAL else CLEARED_BY_AGENT

    def session_diagrams(self, params: Any) -> dict:
        """`sessions/diagrams`: the session's named diagrams (`diagram_store`, WP-401) that are not removed, the one written
        last first, each with every version kept, without their sources. Read-only, as `sessions/plan` is."""
        params = own.params('sessions/diagrams', self._in(params))
        return self._out({'diagrams': [
            {'name': row['name'], 'title': row['title'], 'version': row['version'],
             'versions': [own.diagram_version(each) for each in row['versions']]}
            for row in self.diagram_store.listed(params['contextId'])]})

    def session_diagram(self, params: Any) -> dict:
        """`sessions/diagram`: one of the session's named diagrams: its newest version that is not superseded, or the one
        numbered `version`, with its source (`diagram`; null for none, or where it was removed), and every version kept
        without its source (`versions`), newest first, one that removed it with the size 0. Read-only."""
        params = own.params('sessions/diagram', self._in(params))
        context_id, name = params['contextId'], params['name']
        found = self.diagram_store.get(context_id, name, params.get('version'))
        return self._out({'diagram': own.diagram_version(found) if found is not None else None,
                          'versions': [own.diagram_version(row) for row in self.diagram_store.versions(context_id, name)]})

    def run_outline(self, params: Any) -> dict:
        """`runs/outline`: what a run came to by names and numbers alone (`engine.outline`, WP-402): the tools each of its
        agents used, how often, and how many of those calls failed, and how each agent ended; `ended` says whether the run
        has, and `name` what its first agent is called, where it has a name: its recipe's, the one an outside client started,
        or the saved agent's the session took its settings from. Read-only."""
        task_id = own.params('runs/outline', self._in(params))['taskId']
        run = self.run_store.get_run(task_id)
        if run is None:
            raise TaskNotFoundError(f'No task {task_id}')
        request, session = run['request'] or {}, self.run_store.get_session(run['session_id']) or {}
        name = next((found[field] for found, field in (
            (request.get('document'), 'name'), (request.get('startedFor'), 'agent'),
            ((session.get('settings') or {}).get('agent'), 'name'))
            if isinstance(found, dict) and isinstance(found.get(field), str) and found[field]), None)
        return self._out({**outline(run, self.run_store.outline_events(task_id, KINDS)), **({'name': name} if name else {})})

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
        self._let_go_once_read(row['id'])
        return self._out({'artifactId': row['id'], 'mediaType': media_type, 'size': row['size']})

    def _let_go_once_read(self, artifact_id):
        with self._lock:
            self._exports.add(artifact_id)
        self.later(EXPORT_SECONDS, lambda: self._drop_export(artifact_id))

    def _for_a_reader(self, data, media_type):
        """Bytes stored as an artifact no session and no run takes, for the client that asked to read (`artifacts/read`),
        let go as an export's text is; its id."""
        file = self.artifact_store.write(data, media_type)
        try:
            row = self.write(lambda: self.artifact_store.add(file))
        except BaseException:
            self.artifact_store.remove_files([file.id])
            raise
        self._let_go_once_read(row['id'])
        return row['id']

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

    def update_session(self, params: Any, caller=None) -> dict:
        """`sessions/update`: rename a session, pin or unpin a listed one, replace its settings, as the settings store
        allows them, or change some of their parts (`settingsChange`: each part named given its new value, null
        removing it, read and written in one transaction, so a write of another part made meanwhile is kept), take
        its approval of its plan away so that its next run plans first again (`planAgain`, WP-285: it clears the mark
        and never sets it, which the run that asked alone does), or move a command's session to the history (`origin` `window`, from `cli` alone: any other
        change of origin is refused, and nothing is changed). A quick ask's session (`quick`) moves to the history too,
        Continue, by a window alone (`quick_refusal`), and is then an ordinary chat, titled as it was made. `projectId`
        moves the session to a project, or with null out of its own, by a window alone (`move_refusal`): its settings and the
        runs it has are left as they are, and its next run begins in the new one. A project there is none of or an archived
        one is refused, and so is any for a quick ask's session or an outside client's. `planId` is the plan of its project it works on from its
        next run on, null for none, and `planSent` how that is sent, by a window alone too (`plan_refusal`): refused for a plan of another project than the one it
        is in, or is moved to here, and for one that is gone; a finished one is taken. `planWork` is what the work on it is for: the plan as a whole, null or `for` `plan`, or one
        `task` of it that is to be done or reviewed, by a window alone too, and of a review whether it may change files (`mayChangeFiles`), which left out it may not and of anything else is refused; refused for a task the plan has not, where there is no plan, and in a session that is no agent's. A session moved works on none unless `planId` says so, and one given another plan has it
        sent as `automatic`, and works on it as a whole, unless `planSent` and `planWork` do. Returns the
        session. Its settings are changed only by who may (`settings_refusal`, `caller` the server's); otherwise
        nothing is changed."""
        params = own.params('sessions/update', self._in(params))
        context_id = params['contextId']
        if 'settings' in params and 'settingsChange' in params:
            raise invalid('settingsChange: give the whole settings or a change of their parts, not both',
                          ('settingsChange',))
        if 'settingsChange' in params:
            try:  # each part as a whole settings value's would be; the whole is checked again as it is written
                self.settings_store.check_session({part: value for part, value in params['settingsChange'].items()
                                                   if value is not None})
            except (MalformedSettings, SettingRefused) as exc:
                raise invalid(f'settingsChange: {exc}', ('settingsChange',)) from None
        if PART in params.get('settings', {}):
            raise invalid(f'settings: {PART} is changed by the engine alone', ('settings', PART))
        if 'settings' in params:
            try:
                self.settings_store.check_session(params['settings'])
            except (MalformedSettings, SettingRefused) as exc:
                raise invalid(f'settings: {exc}', ('settings',)) from None
        runs, planned = self.run_store, bool({'planId', 'planSent', 'planWork'} & set(params))
        work = work_given(params['planWork']) if 'planWork' in params else None
        worked: list = []  # (the project, the plan, what for) it worked on before and works on after

        def job():
            session = runs.get_session(context_id)
            if session is None:
                return None
            worked.append((session['project_id'], session['plan_id'], work_of(session)[:2]))
            if 'settings' in params or 'settingsChange' in params or 'planAgain' in params:
                refusal = settings_refusal(caller, session)
                if refusal is not None:
                    return refusal
            if 'isPinned' in params and not history.is_listed(session):
                return False
            if 'origin' in params and (session['origin'], params['origin']) not in MOVES:
                return 'origin'
            if 'origin' in params and session['origin'] == history.QUICK and quick_refusal(caller) is not None:
                return quick_refusal(caller)
            if 'projectId' in params:
                if move_refusal(caller) is not None:
                    return move_refusal(caller)
                if params['projectId'] is not None:
                    if session['origin'] in APART:
                        return 'projectId'
                    self.project_store.check_open(params['projectId'])
            if planned:
                if plan_refusal(caller) is not None:
                    return plan_refusal(caller)
                project_id = params.get('projectId', session['project_id'])
                plan_id = params.get('planId', session['plan_id'] if project_id == session['project_id'] else None)
                if plan_id is None and params.get('planSent', AUTOMATIC) != AUTOMATIC:
                    return 'planSent'
                # Looked at before anything is written; `work_on` looks once more in the transaction that writes it.
                if plan_id is not None:
                    self.project_store.check_plan(plan_id, project_id, work or Work(), session['kind'])
                elif work is not None and work.task is not None:
                    raise NoPlan(work.task)
            if 'origin' in params:
                runs.move_to_history(context_id, session['origin'])
            if 'title' in params:
                runs.rename_session(context_id, params['title'])
            if 'isPinned' in params:
                history.pin_session(self.connections, context_id, params['isPinned'])
            if 'settings' in params:
                # What its project's default kept of its models stays (`project_models`).
                runs.change_session_settings(context_id, lambda settings: {
                    **params['settings'], **({PART: settings[PART]} if PART in settings else {})})
            if 'settingsChange' in params:
                if runs.change_session_settings(context_id, lambda settings: changed_parts(settings, change)) is None:
                    return None
            if 'planAgain' in params:
                runs.clear_plan_approval(context_id)
            if 'projectId' in params:
                self.project_store.move(context_id, params['projectId'])
            if planned:
                self.project_store.work_on(context_id, plan_id, params.get('planSent'), work)
            row = runs.get_session(context_id)
            if row is not None:
                worked.append((row['project_id'], row['plan_id'], work_of(row)[:2]))
                with self.connections.connection() as conn:
                    session_states.with_states(conn, [row])
            return row
        change = params.get('settingsChange') or {}
        try:
            found = self.write(job)
        except (MalformedSettings, SettingRefused) as exc:
            raise invalid(f'settingsChange: {exc}', ('settingsChange',)) from None
        except ProjectError as exc:
            raise plan_refused(exc) from None
        if found is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if isinstance(found, ClientNotPermittedError):
            raise found
        if found is False:
            raise invalid('isPinned: only a session the history lists is pinned', ('isPinned',))
        if found == 'origin':
            raise invalid("origin: only a command's session (cli) or a quick ask's (quick) moves, and only to the "
                          'history (window)', ('origin',))
        if found == 'projectId':
            raise _apart()
        if found == 'planSent':
            raise invalid('planSent: the session works on no plan', ('planSent',))
        if 'origin' in params:
            self.kept(context_id)  # moved to the history: a session not kept is kept from now on
        self._sessions_changed([context_id])
        if len(set(worked)) > 1:
            self._tell_plans(dict.fromkeys((project_id, plan_id) for project_id, plan_id, _work in worked if plan_id is not None))
        return self._out(own.session(found))

    def clear_plan_document(self, params: Any) -> dict:
        """`sessions/clearPlanDocument` (WP-322b): the person's own clearing of the session's plan document: a version of
        no bytes, as the agent's clearing writes one (`agent.plan_document`, WP-334), by the run that wrote the newest
        version, so that it is superseded with the same turn. Its versions, its approval's mark and its checklist stay.
        Refused, in words, while a run of the session is not finished. Returns whether it was `cleared` now: false, with
        nothing written, where there is no document or it is cleared already. The run has ended and its log takes no
        event, so what tells of it is the session's change, and that no log has it (`_cleared_by`)."""
        context_id = own.params('sessions/clearPlanDocument', self._in(params))['contextId']
        runs = self.run_store

        def job():
            session = runs.get_session(context_id)
            if session is None:
                return None
            if runs.has_open_run(context_id):
                return 'busy'
            newest = runs.plan_document(context_id)
            if newest is None:
                return False
            approved = (session.get('plan_approval') or {}).get('version')
            runs.write_plan_document(context_id, newest['run_id'], lambda _newest: '',
                                     () if approved is None else (approved,))
            return True
        found = self.write(job)
        if found is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if found == 'busy':
            raise UnsupportedOperationError(_('A run of this session is at work or waits for an answer. Stop it or answer '
                                              'it first, then clear the plan.'), {'reason': SESSION_BUSY})
        if found:
            self._sessions_changed([context_id])
        return self._out({'cleared': found})

    def restore_plan_document(self, params: Any) -> dict:
        """`sessions/restorePlanDocument` (WP-418): the text of a `version` kept of the session's plan document written again
        as its newest, the person's own as `clear_plan_document`'s is: by the run that wrote the newest version that stands,
        a clearing among them, and with no event. A version of a turn replaced since is restored as any other, since what is written
        goes with the turn that stands. Returns the number of the version that holds the text now: the newest one's, with
        nothing written, where that has the same text. Refused, in words: while a run of the session is not finished, for a
        version not kept or with no text, and where every version is of a replaced turn, whose run would take the new one
        with it."""
        given = own.params('sessions/restorePlanDocument', self._in(params))
        context_id, runs = given['contextId'], self.run_store

        def job():
            session = runs.get_session(context_id)
            if session is None:
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
            if runs.has_open_run(context_id):
                raise UnsupportedOperationError(_('A run of this session is at work or waits for an answer. Stop it or answer '
                                                  'it first, then restore the version.'), {'reason': SESSION_BUSY})
            wanted = runs.plan_document(context_id, given['version'])
            if wanted is None:
                raise UnsupportedOperationError(_('This version is no longer kept.'))
            if not wanted['size']:
                raise UnsupportedOperationError(_('The plan was cleared in this version, so it has no text to restore.'))
            stands = next((row for row in runs.plan_document_versions(context_id) if not row['superseded']), None)
            if stands is None:
                raise UnsupportedOperationError(_('The turns that wrote this plan were replaced since, so no version of it can '
                                                  'be restored.'))
            approved = (session.get('plan_approval') or {}).get('version')
            return runs.write_plan_document(context_id, stands['run_id'], lambda _newest: wanted['text'],
                                            () if approved is None else (approved,))
        row, written = self.write(job)
        if written:
            self._sessions_changed([context_id])
        return self._out({'version': row['version']})

    def delete_all_sessions(self, params: Any = None) -> dict:
        """`sessions/deleteAll`: delete every listed session of the history's (origin `window`, what the window shows)
        of `kinds` (all listed kinds without) made at or before `until` (all without), each as `sessions/delete` does,
        its working runs given the time one session's delete gives them; a command's and an outside client's are
        left, and so are their runs. One notice names every session deleted. Returns how many were deleted.

        The window's Clear History passes the moment its user confirmed, from the clock the sessions' `created_at`
        is stamped by (the same process's, in process; the daemon's host's, over a socket on that host): a session
        made after it has a later stamp, unless the wall clock is set back between the two."""
        params = own.params('sessions/deleteAll', self._in(params or {}))
        until = _when(params['until']) if 'until' in params else None
        ids = self.write(lambda: history.listed_sessions(self.connections, params.get('kinds'), until))
        plans, deleted = self._also_told(self.plan_work_store.plans_of_sessions, ids), []
        with self._lock:
            self._deleted.update(ids)  # all at once: as one goes, a run of a later one may leave the queue, whose message no agent will read (`_Run.open_stretch`)
        for context_id in ids:
            try:
                if self._delete_session(context_id, tell=False):
                    deleted.append(context_id)
            except Exception:
                log.exception('A session could not be deleted')
        if deleted:
            self._sessions_changed(deleted)
            self._tell_plans(plans)
        return self._out({'deleted': len(deleted)})

    # The activity's sweep.

    def start_sweeping(self, first: float = SWEEP_FIRST_SECONDS):
        """Sweep the activity `first` seconds from now, on the engine's timer, then once a day until it stops: the
        daemon's, once it serves, so that the first pass does not hold up the first answer."""
        self.later(first, self._sweep_pass)

    def _sweep_pass(self):
        try:
            swept = self.sweep_activity()
        except Exception:
            log.exception('The activity could not be swept')
            swept = 0
        self.later(SWEEP_AGAIN_SECONDS if swept >= SWEEP_MOST else SWEEP_SECONDS, self._sweep_pass)

    def sweep_activity(self, now: Optional[float] = None) -> int:
        """Delete the activity's sessions last active more than `activity.keep_days` days before `now` (the clock's
        time without), `SWEEP_MOST` at most, each as `sessions/delete` does, and say how many in one line; none with
        `keep_days` 0, or with a value that does not read as a number of days. Each is looked at again as its turn
        comes, and left when it no longer is one (continued, moved to the history, a run started). A pass is skipped
        when the store has seen a later time than `now`: the clock is behind, and every age it gives is wrong.
        Returns how many were deleted."""
        days = self._keep_days()
        if not days:
            return 0
        now = time.time() if now is None else now
        newest = self.write(self.run_store.newest_write)
        if newest is not None and newest > now:
            log.warning('The activity sweep was skipped: the clock is behind what Tureen has written')
            return 0
        before = now - days * DAY
        found = self.write(lambda: self.run_store.stale_sessions(before, SWEEP_MOST))
        plans, deleted = self._also_told(self.plan_work_store.plans_of_sessions, found), []
        for context_id in found:
            try:
                if self._delete_if(context_id, lambda context_id=context_id: bool(
                        self.run_store.stale_sessions(before, 1, session_id=context_id)), tell=False):
                    deleted.append(context_id)
            except Exception:
                log.exception('A session of the activity could not be deleted')
        if deleted:
            self._sessions_changed(deleted)
            self._tell_plans(plans)
        log.info('The activity sweep deleted %d sessions', len(deleted))
        return len(deleted)

    def _removals(self, rows: list) -> None:
        """Give each of the activity's sessions among `rows` when the sweep may remove it (`removed_at`), by the sweep's own
        reckoning: `_keep_days` after its last activity (`RunStore.last_active`). None for one it would leave."""
        activity = [row['id'] for row in rows if history.is_activity(row)]
        days = self._keep_days() if activity else 0
        if days:
            last = self.run_store.last_active(activity)
            for row in rows:
                if row['id'] in last:
                    row['removed_at'] = last[row['id']] + days * DAY

    def _keep_days(self) -> int:
        """`activity.keep_days` as the sweep reads it, one value for a command's sessions and an outside client's
        alike (the setting is not one of a profile's: the `cli` profile's is every profile's): 0, which sweeps
        nothing, when a value stored for it does not read as a whole number of days in range, rather than the default
        the settings would give in its place."""
        try:
            for row in self.settings_store.rows(KEEP_DAYS):
                if row['profile'] in ('', 'cli'):
                    validate(self.settings_store.registry.get(KEEP_DAYS), row['value'])
            days = self.settings_store.resolve(KEEP_DAYS, 'cli').value
        except Exception:
            log.warning('The activity is not swept: how long to keep it does not read as a number of days')
            return 0
        if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MOST_DAYS:
            log.warning('The activity is not swept: how long to keep it does not read as a number of days')
            return 0
        return days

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
