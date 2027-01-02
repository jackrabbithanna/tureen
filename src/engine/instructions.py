"""Tureen's own calls on what instructions an agent's run sends (`run_instructions`, step 23, WP-444), as the engine makes them in
process: what the newest run of a session was sent, or one before it, and what the next would begin with.

They are a window's that is not marked, alone (`calls.OWN_ACCESS`): the parts hold the person's own words, notes and files."""
from gettext import gettext as _
from types import SimpleNamespace
from typing import Any, List, Optional
import threading

from gi.repository import Gio

from .. import project_models, project_words
from ..agent.context import estimate
from ..agent.presets import told_of_plans
from ..agent.preview import Preview
from ..agent.request import KIND
from ..plan_work_store import next_of
from ..project_store import REVIEW, PlanGone, Work, work_of
from ..providers import ProviderError, RequestCancelled
from ..run_instructions import KINDS, MOST_EARLIER, PLANNED, WORKED
from ..settings_descriptors import MalformedSettings, SettingRefused
from . import names, own
from . import project_models as models_led
from . import records as rec
from .errors import (ProjectModelsError, ProjectNotFoundError, ProjectRefusedError, SessionNotFoundError, UnsupportedOperationError,
                     invalid)
from .hosts import HOST_SECONDS
from .project_plans import refused, work_given

# The policy profile of an agent's run a window starts.
PROFILE = 'agent'
# What is told of the room a note of a project's plan was made for: the context, what is kept for the reply and a tool's result, and what takes the rest of it.
ROOM = ('context', 'instructions', 'tools', 'conversation', 'notes', 'ownPlan', 'message', 'output', 'result')


def _sent(row: dict) -> dict:
    return {'runId': row['run_id'], 'number': row['number'], 'at': rec.timestamp(row['at']), 'phase': row['phase'],
            'model': row['model'], 'host': row['host'] or ''}


def _parts(parts: Any) -> List[dict]:
    """Each part with its tokens, by the estimate a request's size against the context is reckoned by, less an empty message's."""
    nothing = estimate([{'role': 'system', 'content': ''}])
    return [{'kind': kind, 'text': text, 'tokens': estimate([{'role': 'system', 'content': text}]) - nothing} for kind, text in parts]


def _plan(value: dict) -> dict:
    """The note of a project's plan, by the value of its event (`events.PROJECT_NOTE`) or that of a preview: what a person is told of it, and its words."""
    room, rests = value['room'], value.get('restsOn') or {}
    return {**{key: value[key] for key in ('planId', 'number', 'version', 'sent', 'sentAs', 'short', 'tokens')}, 'text': value['content'],
            'everyAgent': value.get('everyAgent') or {'given': [], 'named': [], 'more': 0}, 'none': bool(value.get('none')), 'goesOn': bool(rests.get('notes') or rests.get('reads')),
            'compacts': bool(value.get('compacts')),
            'room': {name: room.get(name) for name in ROOM}}


class InstructionCalls(own.Part):
    """The engine's calls on them (`Engine` is made of this)."""
    kind: Any
    _begun: Any
    _starting_session: Any
    _check_open: Any
    _check_project: Any
    _check_says: Any
    _sent_before: Any
    _leads: Any
    asking: Any

    def run_instructions(self, params: Any) -> dict:
        """`runs/instructions`: the system prompt the first agent of a session's newest run was sent last, in its parts, with its
        run, its number there, when it was first sent, to which model of which host and whether the run was planning; with
        `runId` and `number`, the one they name. `earlier` lists those before the newest, the newest first and at most
        `MOST_EARLIER`, whichever is given. A run that asked no model is passed over. Where the last could not be
        kept, `failed` stands in its place and says for which turn it was, when, to which model and whether the run was planning
        (WP-448), and all that were kept are in `earlier`. `plan` is the newest note of its project's plan that the run was given beside them. A run from before they were kept has `kept` false and no parts, and where nothing was sent yet there is
        `earlier` alone."""
        params = own.params('runs/instructions', self._in(params))
        session_id, store = params['contextId'], self.instructions_store
        if self.run_store.get_session(session_id) is None:
            raise SessionNotFoundError(f'No session {session_id}', {'contextId': session_id})
        listed, asked = store.listed(session_id, MOST_EARLIER + 1), store.asked(session_id)
        newest = listed.pop(0) if listed and listed[0]['run_id'] == asked else None
        failed = store.failed(asked, newest['at'] if newest is not None else None) if asked is not None else None
        if failed is not None and newest is not None:
            listed.insert(0, newest)  # sent before the last, which is not there
        earlier = [_sent(row) for row in listed[:MOST_EARLIER]]
        if 'runId' in params:
            found = store.get(session_id, params['runId'], params['number'])
            if found is None:
                raise invalid('runId, number: no instructions of this session are kept under them', ('runId',))
        elif failed is not None:
            return self._out({'earlier': earlier, 'failed': {
                'runId': asked, 'turn': failed['turn'], 'at': rec.timestamp(failed['at']), 'phase': failed['phase'],
                'model': failed['model'], 'host': failed.get('hostName') or ''}})
        elif newest is None:
            return self._out({'earlier': earlier, **({'runId': asked, 'kept': False} if asked is not None else {})})
        else:
            found = store.get(session_id, newest['run_id'], newest['number'])
            if found is None:  # its session was deleted just now
                raise SessionNotFoundError(f'No session {session_id}', {'contextId': session_id})
        note = store.plan_note(found['run_id'])
        return self._out({**_sent(found), 'parts': _parts(found['parts']), 'earlier': earlier, **({'plan': _plan(note)} if note is not None else {})})

    def _would_work(self, session: Optional[dict], draft: Optional[tuple], project_id: Optional[str], works: Optional[dict]) -> Optional[dict]:
        """The plan the next run of `session` would work on, or the first of one made of `draft`, as the message names it (`RunDatabase.start_run`), or of a tab that says it itself
        (`works`): as `PlanWorkDatabase.of_run` gives it of a run, with the number of the session's task that is `done`; None for none. That of a session is its `next_of`, whether that
        would be refused or not."""
        done = None
        if session is not None:
            with self.connections.connection() as conn:
                conn.execute('BEGIN')
                found = next_of(conn, session)
            plan_id, sent, work = session['plan_id'], session['plan_sent'], found.work if found is not None else Work()
            done = found.task['number'] if found is not None and found.done and found.task is not None else None
        elif works is not None:
            plan_id, sent, work = works['planId'], works['planSent'], work_given(works['planWork'])
        else:
            row = self.run_store.get_draft_row(draft[0]) if draft is not None else None
            if row is None or row['project_id'] != project_id:
                return None
            plan_id, sent, work = row['plan_id'], row['plan_sent'], work_of(row)
        if plan_id is None:
            return None
        return {'plan_id': plan_id, 'project_id': project_id, 'sent': sent, **work._asdict(), 'done': done}

    def instructions_preview(self, params: Any) -> dict:
        """`runs/instructionsPreview`: what an agent's next run would begin with, as things are now, in its parts, with the model it
        would ask first and whether it would plan first. The params are those of the `SendMessage` that would start it, in the
        session it names or in one it would make, checked and judged as that call does (`Engine._begun`); its message is read for nothing but
        a skill named at its head. The parts are made by the run's own code (`AgentKind.preview`). No run is started, nothing is
        written, no server started and nothing asked: `asksFirst` marks the project's file where the run would ask before it reads
        it, and it is not opened, and the part of skills where it would ask before it offers the project's, which are not in it.
        `asks` is what the person would be asked about the session's project's models before the run begins, and `refused` says, in
        words, why no run would. With `ask`, the model is checked as the run checks it, its host asked, `HOST_SECONDS` at most;
        without, no host is asked anything, and `unknown` says that the list of skills goes by details of the model that are not
        held.

        `plan` is the note of the project's plan that run would be given, for an empty message and the conversation as it stands (`AgentKind._previewed_plan`): its words and about how
        many tokens it takes, whether it is in short or there is no room for it, and what takes the room. Of the session's own plan, or of `works`, which a tab with no session says
        in its place, as `drafts/save` takes it; a plan that is gone is refused as `ProjectPlanNotFoundError`. None where the run is told of none."""
        given = dict(own.params('runs/instructionsPreview', self._in(params)))
        ask, works = given.pop('ask', False), given.pop('works', None)
        self._check_open()
        try:
            sent = rec.read_send(given)
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        record: Any = sent.request
        kind = self.kind(KIND)
        if sent.use != 'start' or record['kind'] != KIND or kind is None:
            raise UnsupportedOperationError("Only an agent's next run can be previewed")
        context_id = sent.message.get('contextId')
        session = self.run_store.get_session(context_id) if context_id else None
        if works is not None:
            if session is not None:
                raise invalid('works: only for a tab with no session, which has its own', ('works',))
            try:
                elsewhere = self.project_plan_store.project_of(works['planId']) != sent.project_id
            except PlanGone as exc:
                raise refused(exc) from None
            if elsewhere:
                raise refused(PlanGone(works['planId']))
        window: Any = SimpleNamespace(kind=names.WINDOW)
        self._check_says(window, sent.chosen, sent.agreed, ('message', 'metadata', rec.EXT), sent.named)
        try:
            if sent.project_id is not None:
                self._check_project(sent.project_id, session, False, window)
            kind.check(record)
        except (ProjectNotFoundError, ProjectRefusedError) as exc:
            return self._out({'refused': str(exc)})
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        starting = self._starting_session(session, sent.session_settings, KIND)
        settings: Optional[dict] = starting['settings'] if starting is not None else None
        record, message, resolved, refusal, _code = self._begun(kind, kind.fill(record, starting), sent.message, PROFILE, settings,
                                                                lambda _record: True)
        if refusal is not None:
            return self._out({'refused': refusal})
        asks = {}
        try:
            models_led.check(self.asking.looks(settings, record, sent.chosen, self._sent_before(context_id), profile=PROFILE,
                                                leads=self._leads(record, resolved, PROFILE, settings)), sent.agreed,
                             ((settings or {}).get(project_models.PART) or {}).get('project'))
        except ProjectModelsError as exc:
            asks = {'asks': str(exc)}
        record = rec.with_settings(record, resolved, PROFILE)
        project_id = session['project_id'] if session is not None else sent.project_id
        if project_words.finds_collections(record):
            told = self.project_store.collections_told(context_id or '', project_id)
            if told is not None:
                record[project_words.COLLECTIONS] = told
        if told_of_plans(record, PROFILE):
            plans_told = self.project_plan_store.plans_told(context_id or '', project_id)
            if plans_told is not None:
                record[project_words.PLANS] = plans_told
        cancel = Gio.Cancellable()
        late = threading.Timer(HOST_SECONDS, cancel.cancel)
        late.daemon = True
        late.start()
        would = self._would_work(session, sent.draft, project_id, works)
        try:
            review = Work(would['purpose'], would['task'], would['may_change']) if would is not None and would['purpose'] == REVIEW else None
            found = kind.preview(Preview(self, KIND, record, message, context_id, {'settings': settings, 'projectId': project_id, 'review': review}, cancel, ask, would))
        except RequestCancelled:
            return self._out({'refused': _('The host did not answer within {0} seconds.').format(round(HOST_SECONDS))})
        except (ValueError, ProviderError, MalformedSettings, SettingRefused) as exc:
            return self._out({'refused': str(exc) or _('Error occurred.')})
        finally:
            late.cancel()
        parts = _parts(found.prompt.parts)
        for asked in found.asks_first:
            part = next((part for part in parts if part['kind'] == asked), None)
            if part is None:
                part = {'kind': asked, 'text': '', 'tokens': 0}
                parts.insert([KINDS.index(each['kind']) < KINDS.index(asked) for each in parts].count(True), part)
            part['asksFirst'] = True
        host = self.host_store.get_host(found.target['hostId']) or {}
        return self._out({'phase': PLANNED if found.planning else WORKED, 'model': found.target['model'],
                          'host': host.get('name') or found.target['hostId'], 'parts': parts, **asks,
                          **({'unknown': True} if found.unknown else {}), **({'plan': _plan(found.plan)} if found.plan is not None else {})})


__all__ = ['InstructionCalls']
