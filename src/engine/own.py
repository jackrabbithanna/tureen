"""Tureen's own calls for sessions, drafts and artifacts, hosts, models, jobs, settings, rules, roles, recipes, saved agents, projects, skills, SkillsMP, outside MCP servers, granted folders, tools and knowledge: the
JSON Schema of each one's params and result and of each notice, the check the engine makes of what it is sent, and
the records they share.

Every record is plain JSON in lowerCamelCase: ids as text, times as RFC 3339 in UTC, a list's place as an opaque
`cursor` (`nextCursor` absent at the end). Bytes cross as base64 in pieces (`artifacts/read`, `artifacts/write`),
so that no line nears the socket's limits; no call takes or gives a file path but the granted folders' (`folders/*`), the projects' (`projects/*`),
the file changes' (`changes/*`) and the skills' (`skills/*`), each a path as the daemon sees it.
"""
import base64
import binascii
import dataclasses
import json
from datetime import datetime
from functools import lru_cache
from typing import Any, Callable, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from .. import run_instructions
from ..agent import recipe as recipe_forms
from ..history import ACTIVITY_KINDS, CATEGORIES, DRAFT_MODES, LISTABLE, LISTED, QUICK
from ..knowledge import PRESETS
from ..providers import Capabilities
from . import records as rec
from .errors import invalid
# The notices, kept where a client reads them without this module.
from .names import (CHANGES, CHANGES_REVERTED, CLEARED_BY_AGENT, CLEARED_BY_PERSON, COLLECTIONS_CHANGED, FOLDERS_CHANGED, HOSTS_CHANGED, JOB_PROGRESS, JOBS_CHANGED, MODELS_CHANGED,  # noqa: F401
                    AGENTS_CHANGED, IMPORT_WAITING, MESSAGE, PLAN_ASK, PLAN_USE, NOTES_CHANGED, PROJECT_DIAGRAMS_CHANGED, PROJECT_PLANS_CHANGED, PROJECTS_CHANGED, RECIPES_CHANGED, SERVERS_CHANGED, SESSIONS_CHANGED,
                    SETTINGS_CHANGED, SKILLS_CHANGED, STORAGE_FAILED, TOOLS_CHANGED)
from .names import SESSION_FAILED, SESSION_QUEUED, SESSION_STATES, SESSION_WAITING, SESSION_WORKING

# Why a change was not put back (`file_changes.REASONS`, written out: the window's process loads this module and
# must not load a store; a test holds the two together).
CHANGE_REASONS = ('reverted', 'lost', 'protected', 'moved', 'kept', 'failed')
# Why a changed file has no diff in `changes/diff`: it may hold secrets; what it held before or after is lost; it is not
# text; it is too large, or took too long, to compare; or the answer is full, and the file is to be asked by its `path`.
NOT_COMPARED = ('guarded', 'lost', 'binary', 'large', 'slow', 'answer')

# The bytes a client reads or writes in one piece, and the most one piece may hold: base64 makes a piece of the most
# 11 MiB of text, under the 16 MiB line the daemon reads.
PIECE = 4 * 1024 * 1024
PIECE_MOST = 8 * 1024 * 1024
# An upload in pieces whose next piece does not come in this long is dropped, its file removed.
UPLOAD_SECONDS = 60.0
MOST_UPLOADS = 16
# The most an upload may hold: the largest image the window takes (50 MiB), with room to spare.
MOST_UPLOAD_BYTES = 64 * 1024 * 1024
# A list's page, when the call names none, and the most it may ask.
PAGE, PAGE_MOST = 50, 100

ID = {'type': 'string', 'minLength': 1}
NULL_ID = {'oneOf': [{'type': 'null'}, ID]}
TIME = {'type': 'string', 'pattern': '^' + rec.TIME.pattern + '$'}  # the whole text, not a part of it
BASE64 = {'type': 'string', 'pattern': r'^[A-Za-z0-9+/]*={0,2}$'}
LIMIT = {'type': 'integer', 'minimum': 1, 'maximum': PAGE_MOST}
KINDS = {'type': 'array', 'items': {'enum': list(LISTED)}, 'uniqueItems': True}
# What `sessions/list` may list: the listed kinds and a `tool` run's, which the activity record holds.
LIST_KINDS = {'type': 'array', 'items': {'enum': [*LISTED, *ACTIVITY_KINDS]}, 'uniqueItems': True}
# The parts of a session's settings (`settings_store.PARTS['session']`), which `sessions/update`'s `settingsChange` names;
# `agent`, the saved agent they were taken from (WP-271). Not among them `projectModels` (WP-436), which the engine alone changes.
SESSION_PARTS = ('request', 'overrides', 'allowedModels', 'roles', 'agent')
# The origins a listing names (`history.LISTABLE`); a session's record may also say a quick ask's, which none lists.
ORIGINS = list(LISTABLE)
SESSION_STATE = {'enum': [None, *SESSION_STATES]}
MODES = {'type': 'array', 'items': {'enum': list(DRAFT_MODES)}, 'uniqueItems': True}
TEXT = {'type': 'string'}
FLAG = {'type': 'boolean'}
COUNT = {'type': 'integer', 'minimum': 0}
# A project a session is moved from or to, null for none (`sessions/moveEffects`): what of it the session's next runs may take.
MOVED_PROJECT = {'oneOf': [{'type': 'null'}, {
    'type': 'object', 'properties': {'id': ID, 'name': {'type': 'string'}, 'collections': COUNT, 'notes': COUNT,
                                       'rules': COUNT, 'plans': COUNT},
    'required': ['id', 'name', 'collections', 'notes', 'rules', 'plans'], 'additionalProperties': False}]}
# How a project plan is sent to the runs of the session that works on it (`project_store.SENT`, written out as `CHANGE_REASONS` is, a test holding the two
# together).
PLAN_SENT = {'enum': ['automatic', 'whole', 'sections']}


def _object(required: dict, optional: Optional[dict] = None) -> dict:
    return {'type': 'object', 'properties': {**required, **(optional or {})}, 'required': list(required),
            'additionalProperties': False}


# What the work on a project's plan is for: the plan as a whole, one task of it to do, or one to review (`project_store.PURPOSES`, written out as `PLAN_SENT` is);
# null for none, or as `for` `plan`. A draft's names the task's revision as it was opened too. `mayChangeFiles`, whether the person lets a review change files, is a
# review's alone and there where they do: a call that gives it with anything else is refused in words (`project_plans.work_given`), which the form leaves to it.
PLAN_PURPOSES = ('plan', 'task', 'review')
_MAY_CHANGE, _TASK_NUMBER = {'mayChangeFiles': {'type': 'boolean'}}, {'type': 'integer', 'minimum': 1}
_WORK_ON_PLAN = _object({'for': {'const': PLAN_PURPOSES[0]}}, _MAY_CHANGE)
_WORK_ON_TASK = {'for': {'enum': list(PLAN_PURPOSES[1:])}, 'task': _TASK_NUMBER}
PLAN_WORK = {'oneOf': [{'type': 'null'}, _WORK_ON_PLAN, _object(_WORK_ON_TASK, _MAY_CHANGE)]}
DRAFT_WORK = {'oneOf': [{'type': 'null'}, _WORK_ON_PLAN, _object(_WORK_ON_TASK, {'revision': _TASK_NUMBER, **_MAY_CHANGE})]}
# The words of such a task and the section it had then, its heading behind those above it, null for none (`plan_work_store.words_were`).
TASK_WORDS = _object({'text': TEXT, 'section': {'type': ['string', 'null']}})
TOKENS = dict(COUNT, maximum=rec.TOKENS_MOST)
# Where a model's list is read from: a chat's, a decision's, an image's or an embedding's.
MODEL_KINDS = ('chat', 'decision', 'image', 'embedding')
# The kinds of model a role is bound to.
ROLE_KINDS = ('chat', 'decision', 'image')
JOB_STATES = ('queued', 'working', 'completed', 'failed', 'canceled')
KEYRING = ('available', 'locked', 'absent')


def _capabilities_schema() -> dict:
    """A `providers.Capabilities` as JSON: each field, in its own type."""
    kinds = {bool: FLAG, int: COUNT, str: TEXT, tuple: {'type': 'array', 'items': TEXT}}
    return _object({field.name: kinds[type(field.default)] for field in dataclasses.fields(Capabilities)})


def _ref(name: str) -> dict:
    return {'$ref': f'#/$defs/{name}'}


def _list(name: str, item: str) -> dict:
    return _object({name: {'type': 'array', 'items': _ref(item)}}, {'nextCursor': ID})


DEFS: dict = {
    # Records. `projectId` is the project a session or a draft is in (`engine.projects`), null for none; `state` what a
    # session's newest run makes of it (`session_states`), null for none, and `ahead`, which `sessions/get` alone gives, how
    # many queued runs begin before its queued one. `removedAt`, which `sessions/list` with `projectId` alone gives: when the activity's
    # sweep removes it (WP-442). `planId` is the plan of that project it works on (`engine.project_plans`), null for none, and `planSent` how that is
    # sent, `automatic` for none, and `planWork` what the work on it is for, null for none (`PLAN_WORK`), and `nextWork`, which `sessions/get` alone gives, what its
    # next run is for, as things are now (`project_plans.next_work`); none of them is there for a command an agent
    # started, which is told of no plan (`calls._unplanned`).
    'Session': _object({'contextId': ID, 'kind': ID, 'title': {'type': 'string'}, 'isPinned': {'type': 'boolean'},
                        'origin': {'enum': [*ORIGINS, QUICK]}, 'settings': {'type': 'object'},
                        'createdAt': TIME, 'updatedAt': TIME,
                        'planApproval': {'oneOf': [{'type': 'null'}, _ref('PlanApproval')]}, 'projectId': NULL_ID,
                        'state': SESSION_STATE}, {'planId': NULL_ID, 'planSent': PLAN_SENT, 'planWork': PLAN_WORK, 'nextWork': _ref('NextWork'), 'ahead': COUNT, 'removedAt': TIME, 'asks': {'type': 'array', 'items': {'type': 'object'}}}),
    # What a session's next run on its project's plan is for (`project_plans.next_work`).
    'NextWork': _object({'for': {'enum': list(PLAN_PURPOSES)}}, {'mayChangeFiles': {'const': True}, 'task': _ref('ProjectTask'), 'was': {'oneOf': [{'type': 'null'}, TASK_WORDS]}, 'done': {'const': True}, 'refused': {'type': 'string'}}),
    # A session's approval of its plan (step 12, WP-285): when, in which run, and which version of the plan document
    # (WP-331; not there for steps approved with no document); its text is `sessions/plan`'s.
    'PlanApproval': _object({'at': TIME, 'taskId': {'oneOf': [{'type': 'null'}, ID]}},
                            {'version': {'type': 'integer', 'minimum': 1},
                             'diagrams': {'type': 'object', 'additionalProperties': {'type': 'integer', 'minimum': 1}}}),
    'SessionRow': _object({'contextId': ID, 'kind': {'enum': list(LISTED)}, 'title': {'type': 'string'},
                           'isPinned': {'type': 'boolean'}, 'updatedAt': TIME, 'projectId': NULL_ID,
                           'state': SESSION_STATE},
                          {'matchId': ID, 'snippet': {'type': 'string'}}),
    'DraftRow': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'title': {'type': 'string'},
                         'updatedAt': TIME, 'projectId': NULL_ID}, {'contextId': ID}),
    'Section': {'oneOf': [
        _object({'name': {'const': 'drafts'}, 'items': {'type': 'array', 'items': _ref('DraftRow')},
                 'more': {'type': 'boolean'}}),
        _object({'name': {'enum': list(CATEGORIES[1:])}, 'items': {'type': 'array', 'items': _ref('SessionRow')},
                 'more': {'type': 'boolean'}})]},
    # A project's group in a sidebar (WP-434): its sessions there that are not pinned, the first five, and how many of all there wait.
    'ProjectGroup': _object({'projectId': ID, 'sessions': {'type': 'array', 'items': _ref('SessionRow')},
                             'more': {'type': 'boolean'}, 'waiting': COUNT}),
    'Suggestion': _object({'title': {'type': 'string'}, 'kind': {'enum': ['drafts', *LISTED]},
                           'isPinned': {'type': 'boolean'}, 'updatedAt': TIME}),
    'Hit': _object({'contextId': ID, 'kind': ID, 'title': {'type': 'string'}, 'snippet': {'type': 'string'},
                    'projectId': NULL_ID}, {'taskId': ID, 'messageId': ID}),
    'ContextMessage': _object({'role': ID, 'content': {'type': 'string'}},
                              {'thinking': {'type': 'string'}, 'toolCalls': {'type': 'array'},
                               'images': {'type': 'array', 'items': ID},
                               'documents': {'type': 'array', 'items': _object({'id': ID, 'pages': COUNT})},
                               'texts': {'type': 'array', 'items': _object({'id': ID, 'tokens': COUNT})}}),
    'Attachment': _object({'artifactId': ID, 'mediaType': ID}, {'pages': {'type': 'integer', 'minimum': 1}}),
    # An agent's plan as it stands (`agent.plan`, WP-282): its steps in order, and its explanation where it has one.
    'Plan': _object({'steps': {'type': 'array', 'items': _object({
        'step': TEXT, 'status': {'enum': ['pending', 'in_progress', 'completed']}})}}, {'explanation': TEXT}),
    'AgentPlan': _object({'id': ID, 'name': TEXT, 'state': ID, 'plan': _ref('Plan'), 'done': COUNT, 'count': COUNT}),
    # A version of a session's plan document (WP-330): its number, when and in which run it was written, its size in
    # bytes, and whether that run's turn was replaced since.
    'PlanVersion': _object({'version': {'type': 'integer', 'minimum': 1}, 'at': TIME, 'taskId': ID, 'size': COUNT,
                            'superseded': FLAG}),
    'PlanDocument': _object({'version': {'type': 'integer', 'minimum': 1}, 'at': TIME, 'taskId': ID, 'size': COUNT,
                             'superseded': FLAG, 'text': TEXT}),
    # A version of a session's named diagram (WP-401): as a plan document's, with the title it was given and the sub-agent of
    # that run that wrote it (`by`, not there for its first agent); a size of 0 is one that removed the diagram.
    'DiagramVersion': _object({'name': ID, 'version': {'type': 'integer', 'minimum': 1}, 'at': TIME, 'taskId': ID,
                               'title': TEXT, 'size': COUNT, 'superseded': FLAG}, {'by': _ref('DiagramAuthor'), 'source': TEXT}),
    'DiagramAuthor': _object({'id': ID}, {'name': TEXT}),
    # A diagram of a session that is not removed: its newest version's title and number, and every version kept, newest first.
    'NamedDiagram': _object({'name': ID, 'title': TEXT, 'version': {'type': 'integer', 'minimum': 1},
                             'versions': {'type': 'array', 'items': _ref('DiagramVersion')}}),
    'Draft': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'text': {'type': 'string'},
                      'settings': {'type': 'object'}, 'targets': {'type': 'array'},
                      'attachments': {'type': 'array', 'items': _ref('Attachment')},
                      'revision': {'type': 'integer', 'minimum': 0}, 'updatedAt': TIME, 'projectId': NULL_ID},
                     {'contextId': ID, 'planId': NULL_ID, 'planSent': PLAN_SENT, 'planWork': DRAFT_WORK, 'planTaskWas': TASK_WORDS}),
    'DraftIn': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'revision': {'type': 'integer', 'minimum': 0}},
                       {'contextId': ID, 'projectId': NULL_ID, 'planId': NULL_ID, 'planSent': PLAN_SENT, 'planWork': DRAFT_WORK, 'text': {'type': 'string'}, 'settings': {'type': 'object'},
                        'targets': {'type': 'array'}, 'attachments': {'type': 'array', 'items': ID}}),
    # Each call's params and result.
    'sessions/get#params': _object({'contextId': ID}, {'asksOf': _object({'hostId': ID, 'model': ID}, {'role': ID, 'leads': {'const': 'compact'}})}),
    'sessions/get#result': {'oneOf': [{'type': 'null'}, _ref('Session')]},
    'sessions/overview#params': _object({}, {'query': {'type': 'string'}, 'kinds': KINDS, 'modes': MODES,
                                             'expanded': {'type': 'array', 'items': {'enum': list(CATEGORIES)},
                                                          'uniqueItems': True}}),
    'sessions/overview#result': _object({'sections': {'type': 'array', 'items': _ref('Section')},
                                         'projects': {'type': 'array', 'items': _ref('ProjectGroup')},
                                         'suggestions': {'type': 'array', 'items': _ref('Suggestion')}}),
    'sessions/list#params': _object({}, {'kinds': LIST_KINDS, 'pinned': {'type': 'boolean'},
                                         'origin': {'oneOf': [{'enum': ORIGINS}, {
                                             'type': 'array', 'items': {'enum': ORIGINS}, 'minItems': 1,
                                             'uniqueItems': True}]},
                                         'projectId': NULL_ID, 'cursor': ID, 'limit': LIMIT,
                                         'states': {'type': 'array', 'items': SESSION_STATE, 'minItems': 1,
                                                    'uniqueItems': True}}),
    'sessions/list#result': _list('sessions', 'Session'),
    'sessions/seen#params': _object({'contextId': ID}),
    'sessions/seen#result': _object({'changed': FLAG}),
    # A session, or a draft in no session, is named by its own id, one of the two.
    'sessions/moveEffects#params': {**_object({'projectId': NULL_ID}, {'contextId': ID, 'draftId': ID}),
                                    'minProperties': 2, 'maxProperties': 2},
    'sessions/moveEffects#result': _object({'kind': ID, 'from': MOVED_PROJECT, 'to': MOVED_PROJECT, 'searches': FLAG,
                                              'remembers': FLAG, 'toldOfPlans': FLAG, 'planWasGiven': FLAG, 'unfinished': FLAG}, {'plan': _ref('ProjectPlanName')}),
    'sessions/attention#params': _object({}),
    'sessions/attention#result': _object({'sessions': {'type': 'array', 'items': _object(
        {'contextId': ID, 'title': TEXT, 'kind': {'enum': [*LISTED, *ACTIVITY_KINDS]}, 'origin': {'enum': ORIGINS},
         'state': {'enum': [SESSION_WAITING, SESSION_FAILED, SESSION_WORKING, SESSION_QUEUED]}, 'projectId': NULL_ID,
         'taskId': ID})}, 'waiting': COUNT, 'failed': COUNT, 'working': COUNT, 'more': FLAG}),
    'sessions/search#params': _object({'query': {'type': 'string'}}, {'contextId': ID, 'cursor': ID, 'limit': LIMIT}),
    'sessions/search#result': _list('hits', 'Hit'),
    'sessions/update#params': {**_object({'contextId': ID}, {'title': {'type': 'string', 'minLength': 1},
                                                             'isPinned': {'type': 'boolean'},
                                                             'settings': {'type': 'object'},
                                                             'settingsChange': {
                                                                 'type': 'object', 'minProperties': 1,
                                                                 'propertyNames': {'enum': list(SESSION_PARTS)}},
                                                             'origin': {'enum': ORIGINS},
                                                             'planAgain': {'const': True},
                                                             'projectId': NULL_ID, 'planId': NULL_ID, 'planSent': PLAN_SENT,
                                                             'planWork': PLAN_WORK}),
                               'minProperties': 2},
    'sessions/update#result': _ref('Session'),
    'sessions/deleteAll#params': _object({}, {'kinds': KINDS, 'until': TIME}),
    'sessions/deleteAll#result': _object({'deleted': {'type': 'integer', 'minimum': 0}}),
    'sessions/export#params': _object({'contextId': ID, 'format': {'enum': ['markdown', 'json']}}),
    'sessions/export#result': _object({'artifactId': ID, 'mediaType': ID, 'size': {'type': 'integer', 'minimum': 0}}),
    'sessions/context#params': _object({'contextId': ID}),
    'sessions/context#result': _object({'messages': {'type': 'array', 'items': _ref('ContextMessage')}}),
    'sessions/plan#params': _object({'contextId': ID}),
    'sessions/plan#result': _object({'plan': {'oneOf': [{'type': 'null'}, _ref('Plan')]},
                                     'taskId': {'oneOf': [{'type': 'null'}, ID]}, 'current': FLAG, 'done': COUNT,
                                     'count': COUNT, 'agents': {'type': 'array', 'items': _ref('AgentPlan')},
                                     'text': {'type': ['string', 'null']},
                                     'approval': {'oneOf': [{'type': 'null'}, _ref('PlanApproval')]}}),
    'sessions/planDocument#params': _object({'contextId': ID}, {'version': {'type': 'integer', 'minimum': 1}}),
    'sessions/planDocument#result': _object({'document': {'oneOf': [{'type': 'null'}, _ref('PlanDocument')]},
                                             'versions': {'type': 'array', 'items': _ref('PlanVersion')}},
                                            {'clearedBy': {'enum': [CLEARED_BY_AGENT, CLEARED_BY_PERSON]}}),
    'sessions/diagrams#params': _object({'contextId': ID}),
    'sessions/diagrams#result': _object({'diagrams': {'type': 'array', 'items': _ref('NamedDiagram')}}),
    'sessions/diagram#params': _object({'contextId': ID, 'name': ID}, {'version': {'type': 'integer', 'minimum': 1}}),
    'sessions/diagram#result': _object({'diagram': {'oneOf': [{'type': 'null'}, _ref('DiagramVersion')]},
                                        'versions': {'type': 'array', 'items': _ref('DiagramVersion')}}),
    'sessions/clearPlanDocument#params': _object({'contextId': ID}),
    'sessions/clearPlanDocument#result': _object({'cleared': FLAG}),
    'sessions/restorePlanDocument#params': _object({'contextId': ID, 'version': {'type': 'integer', 'minimum': 1}}),
    'sessions/restorePlanDocument#result': _object({'version': {'type': 'integer', 'minimum': 1}}),
    'sessions/compact#params': _object({'contextId': ID}, {
        'keepWords': {'type': 'string', 'maxLength': rec.KEEP_WORDS}, 'dryRun': FLAG, 'rebuild': FLAG,
        'target': _object({'hostId': ID, 'model': ID}, {'hostName': TEXT}),
        # The models the person said yes to where the call was refused to ask them (`ProjectModelsError`); with a `turn`, in it.
        'modelsAgreed': {'type': 'array', 'items': {'type': 'object'}},
        # The message a chat is to be sent after its Autocompact (WP-339): the model it is for and how that is loaded, the
        # context it has, and the tokens of the message, of what goes with every request and of the reply's room.
        'turn': _object({'target': _object({'hostId': ID, 'model': ID}, {'hostName': TEXT}), 'tokens': TOKENS,
                         'fixed': TOKENS, 'output': TOKENS, 'limit': dict(TOKENS, minimum=1)},
                        {'modelChosen': {'type': 'object'}, 'modelsAgreed': {'type': 'array', 'items': {'type': 'object'}},
                         'contextSize': dict(TOKENS, minimum=1), 'keepAlive': {'oneOf': [
                            {'type': 'string', 'minLength': 1, 'maxLength': 40},
                            {'type': 'integer', 'minimum': -1, 'maximum': 10 ** 9}]}})}),
    'sessions/compact#result': _object({'state': {'enum': ['ready', 'started', 'waits', 'nothing']}}, {
        'taskId': ID, 'attached': FLAG, 'earlier': FLAG, 'requests': COUNT, 'writerChanged': FLAG, 'figures': _object({'tokens': COUNT, 'older': COUNT, 'least': COUNT}, {'limit': COUNT}),
        'writer': _object({'hostId': ID, 'model': ID}, {'hostName': TEXT})}),
    # A chat's next request counted by its host before it is sent (WP-349): the params are those of the `SendMessage` that
    # would send it, checked as that call's are, its attachments named by `tureen:artifact/<id>`.
    'sessions/countTokens#params': _object({'message': {'type': 'object'}, 'metadata': {'type': 'object'}},
                                           {'configuration': {'type': 'object'}}),
    'sessions/countTokens#result': _object({'tokens': COUNT}),
    'sessions/undoCompact#params': _object({'contextId': ID}, {'taskId': ID}),
    'sessions/undoCompact#result': _object({'taskId': ID, 'figures': _object(
        {'tokens': COUNT, 'older': COUNT, 'least': COUNT}, {'limit': COUNT})}),
    'drafts/list#params': _object({}, {'modes': MODES, 'query': {'type': 'string'}, 'cursor': ID, 'limit': LIMIT}),
    'drafts/list#result': _list('drafts', 'DraftRow'),
    'drafts/get#params': _object({'id': ID}),
    'drafts/get#result': {'oneOf': [{'type': 'null'}, _ref('Draft')]},
    'drafts/save#params': _object({'draft': _ref('DraftIn')}),
    'drafts/save#result': _object({'id': ID, 'revision': {'type': 'integer', 'minimum': 0}}),
    'drafts/delete#params': _object({'id': ID}, {'expectedRevision': {'type': 'integer', 'minimum': 0}}),
    'drafts/delete#result': _object({'deleted': {'type': 'boolean'}}),
    'artifacts/read#params': _object({'artifactId': ID}, {'offset': {'type': 'integer', 'minimum': 0},
                                                          'length': {'type': 'integer', 'minimum': 0,
                                                                     'maximum': PIECE_MOST}}),
    'artifacts/read#result': _object({'artifactId': ID, 'mediaType': ID, 'size': {'type': 'integer', 'minimum': 0},
                                      'sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'},
                                      'offset': {'type': 'integer', 'minimum': 0}, 'data': BASE64}),
    # `pages`, a PDF's (`application/pdf` alone): the daemon counts them itself and keeps its own count.
    'artifacts/write#params': {'oneOf': [
        _object({'mediaType': ID, 'data': BASE64}, {'contextId': ID, 'draftId': ID, 'more': {'type': 'boolean'},
                                                    'pages': {'type': 'integer', 'minimum': 1}}),
        _object({'uploadId': ID, 'data': BASE64}, {'more': {'type': 'boolean'}})]},
    'artifacts/write#result': {'oneOf': [
        _object({'uploadId': ID, 'size': {'type': 'integer', 'minimum': 0}}),
        _object({'artifactId': ID, 'url': {'type': 'string', 'pattern': '^tureen:artifact/'}, 'mediaType': ID,
                 'size': {'type': 'integer', 'minimum': 0},
                 'sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}})]},
    'events/read#params': _object({'taskId': ID}, {'after': {'type': ['integer', 'string']}, 'limit': {
        'type': 'integer', 'minimum': 1}}),
    # The notice.
    SESSIONS_CHANGED: _object({'contextIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
}

HOST_FIELDS = {'name': {'type': 'string', 'minLength': 1}, 'url': {'type': 'string', 'minLength': 1}, 'provider': ID}
# `refusalFallback`: whether another of the host's models may answer a request its model declines, where its type
# can (`Capabilities.refusal_fallback`; WP-245, on to begin with). `cacheHour`: whether what an agent's run caches there is
# kept an hour, where its type can (`Capabilities.cache_hour`; WP-350, off to begin with). `keepNothing`, `noTraining`: whether
# a gateway sends a request on only to providers that keep nothing of it, and that do not train on it
# (`Capabilities.privacy_switches`), off to begin with; `region`: where its models run (`Capabilities.regions`), null for
# any (WP-352). `maxInputPrice`, `maxOutputPrice`: the most US dollars a million input tokens and a million output tokens
# of a chat model may cost there (`Capabilities.price_ceiling`), null for no ceiling (WP-353). These five are refused for a
# type that does not have them.
DOLLARS = {'type': ['number', 'null']}
PRICE = {'type': ['number', 'null'], 'exclusiveMinimum': 0}
HOST_OPTIONS = {'apiKey': TEXT, 'sessionOnly': FLAG, 'isDefault': FLAG, 'shortName': TEXT,
                'paid': {'type': ['boolean', 'null']}, 'refusalFallback': FLAG, 'cacheHour': FLAG,
                'keepNothing': FLAG, 'noTraining': FLAG, 'region': {'type': ['string', 'null']},
                'maxInputPrice': PRICE, 'maxOutputPrice': PRICE}
HOST_RECORD = {'id': ID, 'name': TEXT, 'shortName': {'type': ['string', 'null']}, 'provider': ID, 'url': TEXT,
               'urlHasCredentials': FLAG, 'isDefault': FLAG, 'paid': FLAG, 'refusalFallback': FLAG, 'cacheHour': FLAG,
               'keepNothing': FLAG, 'noTraining': FLAG, 'region': {'type': ['string', 'null']},
               'maxInputPrice': PRICE, 'maxOutputPrice': PRICE, 'hasKey': FLAG, 'keyForSessionOnly': FLAG}
SESSION_FIELDS = {'sessionGeneration': COUNT}
SIGNING = _object({'id': ID, 'attemptId': ID})
PLAN_ACTION = {'enum': ['chat', 'quick', 'agent', 'recipe', 'compact', 'tool', 'summary', 'subagent', 'planner']}
PLAN_STATE = {'label': ID, 'generation': COUNT, 'status': ID, 'plan': FLAG, 'limited': FLAG, 'ask': FLAG,
              'afterClose': FLAG}
DEFS.update({
    # Records.
    'Capabilities': _capabilities_schema(),
    'Host': _object(HOST_RECORD, {'capabilities': _ref('Capabilities'), **SESSION_FIELDS}),
    'HostType': _object({'provider': ID, 'label': TEXT, 'defaultUrl': TEXT, 'defaultName': TEXT, 'keyUrl': TEXT,
                         'nameExample': TEXT, 'urlExample': TEXT, 'optionalSuffix': TEXT, 'emptyNotice': TEXT,
                         'openNotice': TEXT, 'fixedUrl': {'type': ['string', 'null']}, 'requiresKey': FLAG,
                         'keyOptional': FLAG, 'paid': FLAG, 'capabilities': _ref('Capabilities')}),
    'Entry': {'type': 'object', 'properties': {'name': {'type': 'string', 'minLength': 1}}, 'required': ['name']},
    'Usage': _object({'documents': COUNT, 'indexes': COUNT, 'vectors': COUNT, 'collections': COUNT}),
    'Job': _object({'id': ID, 'kind': ID, 'title': TEXT, 'state': {'enum': list(JOB_STATES)}, 'done': COUNT,
                    'total': COUNT, 'createdAt': TIME},
                   {'status': TEXT, 'hostId': ID, 'model': ID, 'error': TEXT, 'errorData': {'type': 'object'}, 'result': {},
                    'about': _object({}, {'documentId': ID, 'indexId': ID, 'collectionId': ID})}),
    # Hosts.
    'hosts/list#params': _object({}),
    'hosts/list#result': _object({'hosts': {'type': 'array', 'items': _ref('Host')},
                                  'keyring': {'enum': list(KEYRING)},
                                  'types': {'type': 'array', 'items': _ref('HostType')}}),
    'hosts/get#params': _object({'id': ID}),
    'hosts/get#result': {'oneOf': [{'type': 'null'}, _ref('Host')]},
    'hosts/status#params': _object({'id': ID}, {'check': FLAG}),
    'hosts/status#result': _object(PLAN_STATE),
    'hosts/signIn#params': _object({'id': ID, 'generation': COUNT, 'consent': FLAG}),
    'hosts/signIn#result': _object({'attemptId': ID, 'opens': ID}),
    'hosts/finishSignIn#params': SIGNING,
    'hosts/finishSignIn#result': _object({**PLAN_STATE, 'welcome': FLAG}),
    'hosts/giveUpSignIn#params': SIGNING,
    'hosts/giveUpSignIn#result': _object({}),
    'hosts/signOut#params': _object({'id': ID, 'generation': COUNT}),
    'hosts/signOut#result': _object({'revoked': FLAG}),
    'hosts/reviewUsage#params': _object({'id': ID, 'generation': COUNT}),
    'hosts/reviewUsage#result': _object({}),
    'hosts/planUse#params': {**_object({'id': ID, 'generation': COUNT}, {'ask': FLAG, 'afterClose': FLAG}),
                             'minProperties': 3},
    'hosts/planUse#result': _object(PLAN_STATE),
    'hosts/address#params': _object({'id': ID}),
    'hosts/address#result': _object({'url': TEXT}),
    'hosts/test#params': {'oneOf': [_object({'id': ID}),
                                    _object({'provider': ID, 'url': {'type': 'string', 'minLength': 1}},
                                            {'apiKey': TEXT})]},
    'hosts/test#result': _object({'ok': FLAG}, {'message': TEXT, 'error': TEXT, 'providerError': {'type': 'object'}}),
    # What the key and the account of a gateway's host have spent and what is left (`host_account`, WP-354), in US
    # dollars; a figure that could not be read is null, and `limited` null where the host did not say whether the key has
    # a limit. `key` is null for a type that says nothing of the key; `readable` false where the key may not read the
    # account's.
    'hosts/account#params': _object({'id': ID}),
    'hosts/account#result': _object({
        'key': {'oneOf': [{'type': 'null'}, _object({
            'spent': DOLLARS, 'spentToday': DOLLARS, 'spentWeek': DOLLARS, 'spentMonth': DOLLARS,
            'limited': {'type': ['boolean', 'null']}, 'limit': DOLLARS, 'limitLeft': DOLLARS,
            'limitReset': {'type': ['string', 'null']}})]},
        'account': _object({'readable': FLAG, 'bought': DOLLARS, 'spent': DOLLARS, 'left': DOLLARS})}),
    'hosts/add#params': _object(HOST_FIELDS, HOST_OPTIONS),
    'hosts/add#result': _ref('Host'),
    'hosts/update#params': {**_object({'id': ID}, {**HOST_FIELDS, **HOST_OPTIONS, 'clearKey': FLAG}),
                            'minProperties': 2},
    # The host, and whether its key was removed because its address moved to another origin (step 9, WP-223).
    'hosts/update#result': _object({**HOST_RECORD, 'keyRemoved': FLAG}, {'capabilities': _ref('Capabilities'), **SESSION_FIELDS}),
    'hosts/delete#params': _object({'id': ID}),
    'hosts/delete#result': _object({'deleted': FLAG}),
    # Models.
    'models/list#params': _object({'hostId': ID, 'kind': {'enum': list(MODEL_KINDS)}}, {'refresh': FLAG}),
    'models/list#result': _object({'models': {'type': 'array', 'items': _ref('Entry')},
                                   'details': {'type': 'object', 'additionalProperties': {'type': 'object'}},
                                   'capabilities': {'type': 'object', 'additionalProperties': _ref('Capabilities')}}),
    'models/get#params': _object({'hostId': ID, 'model': ID}, {'digest': TEXT, 'details': FLAG}),
    'models/get#result': _object({'model': ID, 'busy': FLAG, 'unloading': FLAG, 'usedBy': _ref('Usage')},
                                 {'details': {'type': ['object', 'null']}, 'capabilities': _ref('Capabilities')}),
    # The host's id and the model a client names, as the tools that ask a model find them (`tools.target`): a host
    # by its id, its name or its short name, or a role of `kind` (chat by default) bound to a model the caller's
    # profile may use. Whether the model may be used is the policy's to say when a run names it.
    'models/resolve#params': {'oneOf': [_object({'model': _object({'host': ID, 'name': ID})},
                                                {'kind': {'enum': list(ROLE_KINDS)}}),
                                        _object({'role': ID}, {'kind': {'enum': list(ROLE_KINDS)}})]},
    'models/resolve#result': _object({'hostId': ID, 'model': ID}),
    'models/running#params': _object({'hostId': ID}),
    'models/running#result': _object({'models': {'type': 'array', 'items': {
        'allOf': [_ref('Entry'), {'type': 'object', 'properties': {'busy': FLAG, 'unloading': FLAG},
                                  'required': ['busy', 'unloading']}]}}}),
    # `instance`: one loaded copy of the model alone, by its id among `models/running`, on a host that loads models when
    # asked (`Capabilities.loads_models`); every copy without it.
    'models/unload#params': _object({'hostId': ID, 'model': ID}, {'instance': ID}),
    'models/unload#result': _object({}),
    # `reload`: unload the model's copies first where it is loaded with another context size than the person gave it.
    'models/load#params': _object({'hostId': ID, 'model': ID}, {'reload': FLAG}),
    'models/load#result': _object({'jobId': ID}),
    'models/pull#params': _object({'hostId': ID, 'model': ID}, {'insecure': FLAG}),
    'models/pull#result': _object({'jobId': ID}),
    'models/delete#params': _object({'hostId': ID, 'model': ID}, {'digest': TEXT, 'withEmbeddings': FLAG}),
    'models/delete#result': _object({}),
    # Jobs.
    'jobs/list#params': _object({}),
    'jobs/list#result': _object({'jobs': {'type': 'array', 'items': _ref('Job')}}),
    'jobs/get#params': _object({'id': ID}),
    'jobs/get#result': {'oneOf': [{'type': 'null'}, _ref('Job')]},
    'jobs/cancel#params': _object({'id': ID}),
    'jobs/cancel#result': _object({'canceled': FLAG}),
    # Settings.
    'settings/get#params': _object({}, {'keys': {'type': 'array', 'items': ID, 'uniqueItems': True},
                                        'profile': ID}),
    'settings/get#result': _object({'values': {'type': 'object', 'additionalProperties': _object(
        {'value': {}, 'layer': {'type': ['string', 'null']}})}}),
    'settings/set#params': _object({'key': ID, 'value': {}}, {'profile': TEXT}),
    'settings/set#result': _object({'changed': FLAG}),
    'settings/clear#params': _object({'key': ID}, {'profile': TEXT}),
    'settings/clear#result': _object({'changed': FLAG}),
    # The settings file (step 9, WP-227, `settings_file`), stored as an artifact as `sessions/export`'s text is.
    'settings/export#params': _object({}),
    # `projectRules`: how many approval rules are a project's, which the file leaves out.
    'settings/export#result': _object({'artifactId': ID, 'mediaType': ID, 'size': {'type': 'integer', 'minimum': 0},
                                       'projectRules': COUNT}),
    # A model's own settings (`model_settings`): its edit format (step 7, WP-181), `tool` unless set apart, and
    # the context size the person gave it (step 14, WP-323), null for none. Its bounds are the engine's to say in words.
    # `fallbacks`: the names of the host's other chat models a gateway may ask in its place, in order (WP-353); that they are
    # some, how many and which are the engine's to say in words too.
    'modelSettings/get#params': _object({'hostId': ID, 'model': ID}),
    'modelSettings/get#result': _object({'editFormat': {'enum': ['tool', 'block']},
                                         'layer': {'type': ['string', 'null']},
                                         'contextSize': {'type': ['integer', 'null']},
                                         'fallbacks': {'type': 'array', 'items': ID}}),
    'modelSettings/set#params': {**_object({'hostId': ID, 'model': ID},
                                           {'editFormat': {'enum': ['tool', 'block']},
                                            'contextSize': {'type': ['integer', 'null']},
                                            'fallbacks': {'type': 'array', 'items': ID}}),
                                 'minProperties': 3},
    'modelSettings/set#result': _object({'changed': FLAG}),
    # The notices.
    HOSTS_CHANGED: _object({'hostIds': {'type': 'array', 'items': ID}}),
    MODELS_CHANGED: _object({'hostId': ID}),
    # A setting's keys, the ids of the rules that changed (`rules/list`), the roles whose binding for every session
    # changed (`roles/list`), or the profiles whose allowed models did (`allowedModels/list`).
    SETTINGS_CHANGED: {**_object({}, {'keys': {'type': 'array', 'items': ID, 'minItems': 1},
                                      'rules': {'type': 'array', 'items': ID, 'minItems': 1},
                                      'roles': {'type': 'array', 'items': ID, 'minItems': 1},
                                      'allowedModels': {'type': 'array', 'items': ID, 'minItems': 1}}),
                       'minProperties': 1},
    JOB_PROGRESS: _object({'id': ID, 'state': {'enum': list(JOB_STATES)}, 'done': COUNT, 'total': COUNT},
                          {'status': TEXT, 'error': TEXT}),
    JOBS_CHANGED: _object({'id': ID}),
})

# The most of a document's or a preview's text one read gives, in characters: a piece stays far under the socket's
# line however its text is written (`wire.LINE_LIMIT`). The longest text the library keeps is 5 million.
TEXT_PIECE = 1_000_000
# The longest text a client sends to be kept as a document (`knowledge.make_document`'s own limit). Up to
# `TEXT_PIECE` characters may be sent in the call; a longer text is written as an artifact first (`textArtifactId`),
# in pieces as uploads are, since 5 million characters may take more than the socket's line once encoded.
MOST_TEXT = 5_000_000
# The most bytes such an artifact may hold: `MOST_TEXT` characters of four bytes each in UTF-8.
MOST_TEXT_BYTES = 4 * MOST_TEXT
# A CSS selector of a page to extract.
SELECTOR = {'type': 'string', 'maxLength': 1000}
# A test search, or a check of indexes' models, its client names so that it may cancel it (`collections/cancelSearch`).
SEARCH_ID = {'type': 'string', 'minLength': 1, 'maxLength': 200}
NULL_TEXT = {'type': ['string', 'null']}
NULL_COUNT = {'type': ['integer', 'null'], 'minimum': 0}
NAME = {'type': 'string', 'minLength': 1}
OFFSET = {'type': 'integer', 'minimum': 0}
PIECE_LENGTH = {'type': 'integer', 'minimum': 1, 'maximum': TEXT_PIECE}
# What an index or a collection embeds with: its host's address and type, its model, the model's digest, and the
# configuration (`knowledge.new_config`), which the engine makes from these.
EMBEDDING = {'host': NAME, 'model': ID, 'digest': ID}
EMBEDDING_OPTIONS = {'hostKind': ID, 'preset': {'enum': list(PRESETS)}, 'dimensions': {'type': ['integer', 'null']},
                     'documentPrefix': TEXT, 'queryPrefix': TEXT, 'chunkSize': {'type': 'integer'},
                     'overlap': {'type': 'integer'}}
DOCUMENT_ROW = {'id': ID, 'title': TEXT, 'filename': TEXT, 'contentHash': TEXT, 'createdAt': TIME,
                'characters': COUNT, 'mediaType': NULL_TEXT}
# A chat's knowledge options, as its request record holds them (`knowledge.DEFAULT_RAG`, in its own names).
OPTIONS = {'type': 'object'}
INDEX_STATES = ('available', 'changed', 'missing', 'error')
PAGES = {'type': 'array', 'items': _object({'page': COUNT, 'start': COUNT, 'end': COUNT})}
DEFS.update({
    # Records.
    'Collection': _object({'id': ID, 'name': TEXT, 'configId': ID, 'host': TEXT, 'hostKind': ID, 'model': TEXT,
                           'chunkSize': COUNT, 'overlap': COUNT, 'digest': TEXT, 'dimensions': NULL_COUNT,
                           'preset': TEXT, 'documents': COUNT, 'ready': COUNT, 'createdAt': TIME, 'updatedAt': TIME}),
    'Config': _object({'id': ID, 'model': TEXT, 'digest': TEXT, 'dimensions': NULL_COUNT,
                       'requestedDimensions': NULL_COUNT, 'preset': TEXT, 'documentPrefix': TEXT,
                       'queryPrefix': TEXT, 'createdAt': TIME}),
    'Member': _object({'id': ID, 'title': TEXT, 'filename': TEXT, 'characters': COUNT, 'indexId': NULL_TEXT,
                       'status': NULL_TEXT, 'error': NULL_TEXT, 'chunks': COUNT}),
    'DocumentRow': _object(DOCUMENT_ROW),
    'WebSource': _object({'sourceUrl': TEXT, 'finalUrl': TEXT, 'fetchedAt': TIME, 'contentType': TEXT,
                          'selector': TEXT, 'extractor': TEXT, 'edited': FLAG}),
    # Where a document came from that is no file and no web page of the person's (`origin_store`).
    'Origin': _object({'kind': {'enum': ['server', 'agent']}, 'server': NULL_TEXT, 'address': NULL_TEXT,
                       'contextId': NULL_TEXT, 'taskId': NULL_TEXT, 'agent': NULL_TEXT, 'path': NULL_TEXT,
                       'savedAt': TIME},
                      # Of one an agent saved: the title now of the document its address names, and whether its session is
                      # still there.
                      {'title': NULL_TEXT, 'sessionThere': FLAG}),
    'Document': _object({**DOCUMENT_ROW, 'pages': PAGES,
        'webSource': {'oneOf': [{'type': 'null'}, _ref('WebSource')]},
        'origin': {'oneOf': [{'type': 'null'}, _ref('Origin')]},
        'collections': {'type': 'array', 'items': _object({'id': ID, 'name': TEXT})},
        'text': TEXT, 'offset': COUNT}),
    'Index': _object({'id': ID, 'documentId': ID, 'configId': ID, 'host': TEXT, 'hostKind': ID, 'model': TEXT,
                      'chunkSize': COUNT, 'overlap': COUNT, 'status': TEXT, 'error': NULL_TEXT, 'createdAt': TIME,
                      'completedAt': {'oneOf': [{'type': 'null'}, TIME]}, 'title': TEXT, 'digest': TEXT,
                      'dimensions': NULL_COUNT, 'preset': TEXT, 'chunks': COUNT}),
    'Chunk': _object({'id': ID, 'ordinal': COUNT, 'start': COUNT, 'end': COUNT, 'text': TEXT, 'mediaType': NULL_TEXT,
                      'documentId': ID}),
    # A preview, as the job of `documents/extract` or `documents/fetch` ends with it: what is held for review.
    'Preview': _object({'previewId': ID, 'title': TEXT, 'filename': TEXT, 'characters': COUNT,
                        'warnings': {'type': 'array', 'items': TEXT}, 'size': COUNT, 'pages': PAGES},
                       {'mediaType': ID, 'width': COUNT, 'height': COUNT, 'contentHash': TEXT, 'sourceUrl': TEXT,
                        'finalUrl': TEXT, 'contentType': TEXT, 'selector': TEXT, 'error': TEXT,
                        'expected': _object({'id': ID, 'title': TEXT, 'contentHash': TEXT})}),
    # Collections.
    'collections/list#params': {'oneOf': [_object({}, {'documentId': ID}), _object({'indexId': ID})]},
    'collections/list#result': _object({'collections': {'type': 'array', 'items': _ref('Collection')},
                                        'configs': {'type': 'array', 'items': _ref('Config')}}),
    'collections/get#params': _object({'id': ID}),
    'collections/get#result': {'oneOf': [{'type': 'null'}, _object({
        'collection': _ref('Collection'), 'documents': {'type': 'array', 'items': _ref('Member')}})]},
    'collections/create#params': _object({'name': TEXT, **EMBEDDING},
                                         {**EMBEDDING_OPTIONS, 'documentIds': {'type': 'array', 'items': ID}}),
    'collections/create#result': _object({'id': ID, 'jobId': ID}),
    'collections/update#params': {'oneOf': [_object({'id': ID, 'name': NAME}),
                                            _object({'id': ID, **EMBEDDING}, {'hostKind': ID})]},
    'collections/update#result': _ref('Collection'),
    'collections/build#params': _object({'id': ID}, {'documentIds': {'type': 'array', 'items': ID}}),
    'collections/build#result': _object({'jobId': ID}),
    'collections/remove#params': _object({'id': ID, 'documentId': ID}),
    'collections/remove#result': _object({}),
    'collections/delete#params': _object({'id': ID}),
    'collections/delete#result': _object({'deleted': FLAG}),
    'collections/search#params': _object({'options': OPTIONS, 'query': TEXT}, {'searchId': SEARCH_ID}),
    'collections/search#result': _object({'snapshot': {'type': 'object'}}),
    'collections/check#params': _object({'options': OPTIONS, 'query': TEXT}),
    'collections/check#result': _object({}),
    'collections/cancelSearch#params': _object({'searchId': SEARCH_ID}),
    'collections/cancelSearch#result': _object({'canceled': FLAG}),
    # Documents.
    'documents/list#params': _object({}, {'collectionId': ID, 'ungrouped': FLAG, 'notIn': ID, 'query': TEXT,
                                          'cursor': ID, 'limit': LIMIT}),
    'documents/list#result': _list('documents', 'DocumentRow'),
    'documents/get#params': _object({'id': ID}, {'offset': OFFSET, 'length': PIECE_LENGTH}),
    'documents/get#result': {'oneOf': [{'type': 'null'}, _ref('Document')]},
    'documents/update#params': {'oneOf': [_object({'id': ID, 'title': NAME}), _object({'id': ID, 'caption': TEXT})]},
    'documents/update#result': _object({}),
    'documents/delete#params': _object({'id': ID}),
    'documents/delete#result': _object({'deleted': FLAG}),
    'documents/media#params': {'oneOf': [_object({'documentId': ID}), _object({'previewId': ID})]},
    'documents/media#result': {'oneOf': [{'type': 'null'}, _object({'mediaType': ID, 'width': COUNT,
                                                                      'height': COUNT, 'data': BASE64})]},
    'documents/extract#params': _object({'artifactId': ID, 'filename': {'type': 'string', 'maxLength': 4096}}),
    'documents/extract#result': _object({'jobId': ID}),
    'documents/fetch#params': {'oneOf': [_object({'url': {'type': 'string', 'maxLength': 8192}},
                                                 {'selector': SELECTOR}),
                                         _object({'previewId': ID}, {'selector': SELECTOR})]},
    'documents/fetch#result': _object({'jobId': ID}),
    'documents/preview#params': _object({'previewId': ID}, {'offset': OFFSET, 'length': PIECE_LENGTH}),
    'documents/preview#result': _object({'text': TEXT, 'offset': COUNT, 'characters': COUNT}),
    'documents/import#params': {'oneOf': [
        # `origin`, the window's alone to give: the outside MCP server a resource came from, and its address as shown.
        _object({'previewId': ID, 'collectionId': ID},
                {'title': TEXT, 'caption': TEXT, 'origin': _object({'server': NAME, 'address': TEXT})}),
        _object({'text': {'type': 'string', 'maxLength': TEXT_PIECE}, 'title': TEXT, 'collectionId': ID}),
        _object({'textArtifactId': ID, 'title': TEXT, 'collectionId': ID})]},
    'documents/import#result': _object({'jobId': ID}),
    'documents/saveWeb#params': {'oneOf': [
        _object({'previewId': ID, 'collectionId': ID, 'title': TEXT},
                {'text': {'type': 'string', 'maxLength': TEXT_PIECE}}),
        _object({'previewId': ID, 'collectionId': ID, 'title': TEXT, 'textArtifactId': ID})]},
    'documents/saveWeb#result': _object({'jobId': ID}),
    'documents/discard#params': _object({'previewId': ID}),
    'documents/discard#result': _object({'discarded': FLAG}),
    # Indexes.
    'indexes/list#params': _object({'documentId': ID}),
    'indexes/list#result': _object({'indexes': {'type': 'array', 'items': _ref('Index')}}),
    'indexes/create#params': _object({'documentId': ID, **EMBEDDING}, EMBEDDING_OPTIONS),
    'indexes/create#result': _object({'jobId': ID}),
    'indexes/build#params': _object({'id': ID}),
    'indexes/build#result': _object({'jobId': ID}),
    'indexes/delete#params': _object({'id': ID}),
    'indexes/delete#result': _object({'deleted': FLAG}),
    'indexes/chunks#params': _object({'indexId': ID}, {'cursor': ID, 'limit': LIMIT}),
    'indexes/chunks#result': _list('chunks', 'Chunk'),
    'indexes/chunkIds#params': _object({'indexId': ID}),
    'indexes/chunkIds#result': _object({'ids': {'type': 'array', 'items': ID}}),
    'indexes/vector#params': _object({'chunkId': ID}),
    'indexes/vector#result': {'oneOf': [{'type': 'null'}, _object({'values': {'type': 'array',
                                                                               'items': {'type': 'number'}}})]},
    'indexes/check#params': _object({'ids': {'type': 'array', 'items': ID, 'minItems': 1, 'maxItems': PAGE_MOST,
                                             'uniqueItems': True}}, {'searchId': SEARCH_ID}),
    'indexes/check#result': _object({'indexes': {'type': 'array', 'items': _object(
        {'id': ID, 'state': {'enum': list(INDEX_STATES)}}, {'message': TEXT})}}),
    # The notice.
    COLLECTIONS_CHANGED: _object({}),
})

# The remembered answers to approvals (`engine.rules`, `rule_store`): what a rule names is given as its kind fills it.
RULE_KINDS = ('tool', 'mcp_tool', 'command', 'site')
RULE_PROFILES = ('', 'mcp')
ADDED_BY = ('preferences', 'approval', 'command', 'import', 'default')
RULE_ID = {'type': 'string', 'pattern': '^[1-9][0-9]{0,17}$'}
DEFS.update({
    'Rule': _object({'id': RULE_ID, 'kind': {'enum': list(RULE_KINDS)}, 'effect': {'enum': ['allow', 'deny']},
                     'profile': {'enum': list(RULE_PROFILES)}, 'addedBy': {'enum': list(ADDED_BY)},
                     'addedRef': NULL_TEXT, 'addedProfile': NULL_TEXT, 'addedAt': TIME,
                     'lastUsedAt': {'oneOf': [{'type': 'null'}, TIME]}, 'projectId': {'type': ['string', 'null'], 'minLength': 1}},
                    {'tool': NAME, 'hostId': {'type': ['string', 'null'], 'minLength': 1},
                     'model': {'type': ['string', 'null'], 'minLength': 1}, 'serverId': ID,
                     'prefix': {'type': 'array', 'items': NAME, 'minItems': 1}, 'site': NAME,
                     # A project's allowance for a command: the folders it was given for, and those it holds in now.
                     'folders': {'type': 'array', 'items': NAME}, 'holdsIn': {'type': 'array', 'items': NAME}}),
    # Those for everywhere, or one project's, or every project's; never two of these in one answer.
    'rules/list#params': {**_object({}, {'kind': {'enum': list(RULE_KINDS)}, 'profile': {'enum': list(RULE_PROFILES)},
                                         'project': {'type': ['string', 'null'], 'minLength': 1}, 'ofProjects': FLAG}),
                          'not': {'required': ['project', 'ofProjects']}},
    'rules/list#result': _object({'rules': {'type': 'array', 'items': _ref('Rule')}}),
    'rules/delete#params': _object({'id': RULE_ID}),
    'rules/delete#result': _object({'deleted': FLAG}),
    # A project's Never, of what a rule allows everywhere or of a command's first words. No effect is named: it can only refuse.
    # The bounds are `tools.commands`' NEVER_WORDS and NEVER_CHARACTERS (a test holds them together).
    'rules/addNever#params': _object({'project': ID, 'from': {'oneOf': [
        _object({'rule': RULE_ID}), _object({'command': {'type': 'array', 'maxItems': 16, 'items': {'type': 'string', 'maxLength': 200}}})]}}),
    'rules/addNever#result': _object({'rule': _ref('Rule'), 'replaced': FLAG}),
})

# Roles and allowed models (`engine.roles`): a role's binding for every session (the table's) and a session's own; the
# models a profile may use, a session's narrowing of them, and what applies. An allowed entry is a host's model, any
# model of a host (`model` null), or any configured host (both null).
ALL_ROLE_KINDS = ('chat', 'decision', 'image', 'embedding')
PROFILE = {'enum': ['tab', 'cli', 'mcp', 'agent']}
CHANGED = _object({'changed': FLAG})
DEFS.update({
    'Binding': _object({'hostId': ID, 'model': ID}),
    'Role': _object({'name': NAME, 'kind': {'enum': list(ALL_ROLE_KINDS)}, 'builtin': FLAG,
                     'binding': {'oneOf': [{'type': 'null'}, _ref('Binding')]},
                     'applies': {'oneOf': [{'type': 'null'}, _object(
                         {'hostId': ID, 'model': ID, 'layer': {'enum': ['global', 'session', 'recipe', 'request']}})]}},
                    {'own': {'oneOf': [{'type': 'null'}, _ref('Binding')]}}),
    'Allowed': {'oneOf': [_object({'hostId': {'type': 'null'}, 'model': {'type': 'null'}}),
                          _object({'hostId': ID, 'model': {'oneOf': [{'type': 'null'}, ID]}})]},
    'roles/list#params': _object({}, {'profile': PROFILE, 'contextId': ID}),
    'roles/list#result': _object({'roles': {'type': 'array', 'items': _ref('Role')}}),
    'roles/set#params': _object({'name': NAME, 'hostId': ID, 'model': ID}, {'contextId': ID, 'profile': PROFILE}),
    'roles/set#result': CHANGED,
    'roles/clear#params': _object({'name': NAME}, {'contextId': ID}),
    'roles/clear#result': CHANGED,
    'allowedModels/list#params': _object({}, {'profile': PROFILE, 'contextId': ID}),
    'allowedModels/list#result': _object({'allowed': {'type': 'array', 'items': _ref('Allowed')},
                                          'applies': {'type': 'array', 'items': _ref('Allowed')}},
                                         {'own': {'oneOf': [{'type': 'null'},
                                                            {'type': 'array', 'items': _ref('Allowed')}]}}),
    'allowedModels/set#params': _object({'models': {'oneOf': [{'type': 'null'},
                                                              {'type': 'array', 'items': _ref('Allowed')}]}},
                                        {'profile': PROFILE, 'contextId': ID}),
    'allowedModels/set#result': CHANGED,
})

# Recipes (`engine.recipes`): a recipe as a list shows it and whole; what a recipe's checks found, each `{field,
# message}`; and what a recipe that passed them would change for a run: its settings, each with the value the layers
# below give and whether it tightens (a setting with no direction is only replaced), the models it lets the run use and
# the tools it switches on (null where it narrows none); and, for a recipe that works in a folder alone, `worksInFolder`
# (step 9, WP-230): its run works in a folder chosen when it runs, with the OS tools; and its `check` where it has one
# (WP-231): the command run in that folder as the run ends, and how many times a failure is given back to the model.
FINDINGS = {'type': 'array', 'items': _object({'field': NAME, 'message': TEXT})}
DOCUMENT = {'type': 'object'}
# The skills a document from elsewhere names that are not on here, so that its runs go without them (WP-303); left out
# where there is none.
SKILLS_NOT_ON = {'type': 'array', 'items': NAME, 'minItems': 1}
DEFS.update({
    'RecipeRow': _object({'id': ID, 'name': NAME, 'description': TEXT, 'kind': {'enum': list(recipe_forms.FORMS)},
                          'variables': COUNT, 'createdAt': TIME, 'updatedAt': TIME}),
    'Recipe': _object({'id': ID, 'name': NAME, 'document': DOCUMENT, 'format': COUNT, 'createdAt': TIME,
                       'updatedAt': TIME}),
    'Tightens': _object({'settings': {'type': 'array', 'items': _object({'key': ID, 'value': {}, 'was': {}, 'tightens': FLAG})},
                         'allowedModels': {'oneOf': [{'type': 'null'}, {'type': 'array', 'items': _ref('Allowed')}]},
                         'tools': {'oneOf': [{'type': 'null'}, {'type': 'array', 'items': NAME}]}},
                        {'worksInFolder': {'const': True},
                         'check': _object({'command': TEXT, 'tries': {'type': 'integer', 'minimum': 1, 'maximum': 3}})}),
    'recipes/list#params': _object({}),
    'recipes/list#result': _object({'recipes': {'type': 'array', 'items': _ref('RecipeRow')}}),
    'recipes/get#params': {'oneOf': [_object({'id': ID}), _object({'name': NAME})]},
    'recipes/get#result': {'oneOf': [{'type': 'null'}, _ref('Recipe')]},
    'recipes/check#params': _object({'document': DOCUMENT}),
    'recipes/check#result': _object({'findings': FINDINGS,
                                     'tightens': {'oneOf': [{'type': 'null'}, _ref('Tightens')]}}),
    'recipes/put#params': _object({'document': DOCUMENT}, {'id': ID}),
    'recipes/put#result': _object({'recipe': _ref('RecipeRow'), 'created': FLAG}),
    'recipes/delete#params': _object({'id': ID}),
    'recipes/delete#result': _object({'deleted': FLAG}),
    'recipes/import#params': _object({'document': DOCUMENT}, {'dryRun': FLAG}),
    'recipes/import#result': _object({'findings': FINDINGS, 'tightens': {'oneOf': [{'type': 'null'}, _ref('Tightens')]}},
                                     {'recipe': _ref('RecipeRow'), 'created': FLAG, 'skillsNotOn': SKILLS_NOT_ON}),
    RECIPES_CHANGED: _object({'recipeIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

WORDS = {'type': 'array', 'items': TEXT}
# Saved agents (`engine.agents`, step 11): an agent as a list shows it and whole; what an import's checks found, each
# `{field, message}`, as a recipe's.
DEFS.update({
    'AgentRow': _object({'id': ID, 'name': NAME, 'description': TEXT, 'createdAt': TIME, 'updatedAt': TIME}),
    'Agent': _object({'id': ID, 'name': NAME, 'document': DOCUMENT, 'format': COUNT, 'createdAt': TIME,
                      'updatedAt': TIME}),
    'agents/list#params': _object({}),
    'agents/list#result': _object({'agents': {'type': 'array', 'items': _ref('AgentRow')}}),
    'agents/get#params': {'oneOf': [_object({'id': ID}), _object({'name': NAME})]},
    'agents/get#result': {'oneOf': [{'type': 'null'}, _ref('Agent')]},
    'agents/put#params': _object({'document': DOCUMENT}, {'id': ID}),
    'agents/put#result': _object({'agent': _ref('AgentRow'), 'created': FLAG}),
    'agents/delete#params': _object({'id': ID}),
    'agents/delete#result': _object({'deleted': FLAG}),
    'agents/import#params': _object({'document': DOCUMENT}, {'dryRun': FLAG}),
    'agents/import#result': _object({'findings': FINDINGS}, {'agent': _ref('AgentRow'), 'created': FLAG,
                                                             'skillsNotOn': SKILLS_NOT_ON}),
    # What outside MCP clients may start (WP-360, `agent.allowance`): each saved agent with what it would be allowed with
    # now and its tools for files and commands by what they do; each entry of `mcp_server.agents`, how it stands, what is
    # new of an agent widened since, and the folder no longer granted.
    'Allowance': _object({**{kind: WORDS for kind in ('tools', 'runs', 'models', 'skills', 'recipes')}, 'subagents': FLAG}),
    'ClientAgent': _object({'id': ID, 'name': NAME, 'allowed': _ref('Allowance'), 'outside': FLAG,
                            'reaches': _object({kind: WORDS for kind in ('read', 'change', 'run', 'git')})}),
    'ClientEntry': _object({'agent': ID, 'folder': TEXT, 'folders': WORDS,
                            'state': {'enum': ['offered', 'gone', 'widened', 'notGranted', 'noLimit', 'modelNotAllowed']}},
                           {'new': _ref('Allowance'), 'missing': TEXT}),
    'agents/forClients#params': _object({}),
    'agents/forClients#result': _object({'agents': {'type': 'array', 'items': _ref('ClientAgent')},
                                         'entries': {'type': 'array', 'items': _ref('ClientEntry')}}),
    AGENTS_CHANGED: _object({'agentIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

# Projects (`engine.projects`, step 23): one as a list shows it, `lastActiveAt` when a session of it was last active, and
# whole, with how many sessions, drafts with no session and collections are in it and how many notes are its own (`counts`; `notes`, `plans` and `diagrams` only for a caller that may list the notes). `projects/put` changes
# of `defaults` what it names, null clearing it (`engine.project_defaults`, which says their form and checks it by hand, so that a
# refusal names the member). A folder is a path as the daemon sees it, and `homeConfirmed` the second confirmation the home folder needs, as
# `folders/add` has it. `folders` and `collectionIds` are the whole of them; `addFolders`, `removeFolders` and their like for collections
# change those the project has as the put is written, and go beside no whole list of the same.
NULL_TIME = {'oneOf': [{'type': 'null'}, TIME]}
# The most a project's description holds, in characters, and the most folders beside its main one.
PROJECT_DESCRIPTION, PROJECT_FOLDERS = 2000, 32
# The most folders used already that are offered for projects, and made projects of in one call.
PROJECT_USED_FOLDERS = 200
# How many agents' sessions of a project are looked at for a plan with a step left, those last active; and how many files that are
# not committed are named.
PROJECT_PLANS, PROJECT_FILES = 20, 50
PROJECT_ROW = {'id': ID, 'name': NAME, 'folder': {'type': ['string', 'null']}, 'folders': WORDS,
               'archivedAt': NULL_TIME, 'createdAt': TIME, 'updatedAt': TIME, 'lastActiveAt': NULL_TIME,
               'collectionIds': {'type': 'array', 'items': ID}, 'waiting': COUNT, 'working': COUNT}
DEFS.update({
    'ProjectRow': _object(PROJECT_ROW, {'description': TEXT}),  # given to all but a command Tureen's agent started
    'Project': _object({**PROJECT_ROW, 'defaults': {'type': 'object'},
                        'counts': _object({name: {'type': 'integer', 'minimum': 0}
                                           for name in ('sessions', 'drafts', 'collections')},
                                          {'notes': COUNT, 'rules': COUNT, 'plans': COUNT, 'diagrams': COUNT})}, {'description': TEXT}),
    'projects/list#params': _object({}),
    'projects/list#result': _object({'projects': {'type': 'array', 'items': _ref('ProjectRow')}}),
    'projects/get#params': {'oneOf': [_object({'id': ID}), _object({'name': NAME})]},
    'projects/get#result': {'oneOf': [{'type': 'null'}, _ref('Project')]},
    'projects/put#params': _object({}, {'id': ID, 'name': TEXT, 'description': TEXT, 'folder': {'type': ['string', 'null']},
                                        'folders': WORDS, 'homeConfirmed': FLAG, 'archived': FLAG,
                                        'defaults': {'type': 'object'}, 'defaultsWere': {'type': 'object'},
                                        'defaultsAgreed': {'type': 'array', 'items': {'type': 'object'}}, 'collectionIds': {'type': 'array', 'items': ID},
                                        'addFolders': WORDS, 'removeFolders': WORDS,
                                        'addCollectionIds': {'type': 'array', 'items': ID},
                                        'removeCollectionIds': {'type': 'array', 'items': ID}}),
    'projects/put#result': _object({'project': _ref('Project'), 'created': FLAG}),
    # The working folders of the agents' sessions in no project, by their real paths, and projects made of some of them.
    'projects/usedFolders#params': _object({}),
    'projects/usedFolders#result': _object({
        'folders': {'type': 'array', 'maxItems': PROJECT_USED_FOLDERS, 'items': _object(
            {'folder': TEXT, 'sessions': {'type': 'integer', 'minimum': 1}, 'name': NAME, 'gone': FLAG})},
        'more': FLAG}),
    'projects/fromFolders#params': _object({'folders': {
        'type': 'array', 'minItems': 1, 'maxItems': PROJECT_USED_FOLDERS,
        'items': _object({'folder': TEXT, 'name': TEXT}, {'homeConfirmed': FLAG})}}),
    'projects/fromFolders#result': _object({'folders': {'type': 'array', 'items': {'oneOf': [
        _object({'folder': TEXT, 'project': _ref('Project'), 'sessions': COUNT}),
        _object({'folder': TEXT, 'refused': _object({'code': {'type': 'integer'}, 'message': TEXT,
                                                     'data': {'type': ['object', 'null']}})})]}}}),
    'projects/delete#params': _object({'id': ID}),
    'projects/delete#result': _object({'deleted': FLAG}),
    # What of a project the second half of its page says (WP-441): the agents' sessions with a step of their plan left, and what
    # its runs cost, each absent where there is nothing; and how its main folder's repository stands, nothing for none.
    'projects/overview#params': _object({'id': ID}),
    'projects/overview#result': _object({}, {
        'plans': {'type': 'array', 'minItems': 1, 'maxItems': PROJECT_PLANS, 'items': _object(
            {'contextId': ID, 'title': TEXT, 'done': COUNT, 'steps': {'type': 'integer', 'minimum': 1}})},
        'spending': _object({'days30': _ref('ProjectSpending'), 'all': _ref('ProjectSpending')})}),
    'ProjectSpending': _object({'cost': {'type': 'number', 'minimum': 0}, 'currency': {'const': 'USD'}, 'runs': COUNT,
                                'known': COUNT, 'unknown': COUNT, 'onPlan': COUNT}),
    'projects/repository#params': _object({'id': ID}, {'searchId': SEARCH_ID}),
    'projects/repository#result': {'oneOf': [_object({}), _object({'refused': TEXT}), _object({
        'branch': {'type': ['string', 'null']}, 'head': TEXT, 'files': COUNT,
        'names': {'type': 'array', 'maxItems': PROJECT_FILES, 'items': TEXT}})]},
    PROJECTS_CHANGED: _object({'projectIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

# The plans of a project (`engine.project_plans`, step 25, WP-465): one as a list shows it, whole, and a version of its document. `approved` is the person's approval of
# one version, with the version of each diagram it shows and the revision of each task there was. A section for every agent is kept by its heading
# (`plan_sections.Sections.keep`), and given back as it is to take it out. A task (`project_task_store`) is
# changed from its `revision`, and marked or given a result from its `state` too; its `after` is the number of the task it is to stand right after, null for first.
PLAN_NUMBER = {'type': 'integer', 'minimum': 1}
_TASKS_CHANGED = ('added', 'takenOut', 'reworded', 'otherSection')
_APPROVAL = {'version': PLAN_NUMBER, 'at': TIME, 'diagrams': {'type': 'object', 'additionalProperties': PLAN_NUMBER},
             'tasks': {'type': 'object', 'additionalProperties': PLAN_NUMBER}, 'since': _object(dict.fromkeys(_TASKS_CHANGED, COUNT))}
PROJECT_PLAN_ROW = {
    'id': ID, 'projectId': ID, 'number': PLAN_NUMBER, 'name': NAME, 'createdAt': TIME, 'updatedAt': TIME, 'finishedAt': NULL_TIME,
    'newest': {'oneOf': [{'type': 'null'}, _object({'version': PLAN_NUMBER, 'at': TIME, 'size': COUNT})]},
    'approved': {'oneOf': [{'type': 'null'}, _object(_APPROVAL)]},
    'taskCounts': _object({'count': COUNT, 'done': COUNT}), 'sessions': COUNT}
PROJECT_PLAN_VERSION = {'version': PLAN_NUMBER, 'at': TIME, 'size': COUNT, 'author': {'enum': ['agent', 'person', 'copied', 'file']}, 'seen': FLAG,
                        'links': {'type': 'array', 'items': COUNT}}
PROJECT_PLAN_FROM = {'fileName': TEXT, 'contextId': ID, 'taskId': ID}
KEPT_SECTION = _object({'words': TEXT, 'above': WORDS}, {'alike': {'const': True}, 'place': COUNT, 'of': PLAN_NUMBER, 'text': TEXT})
# The most changes of tasks in one call (`project_task_store.MOST_CHANGES`, written out as `PLAN_SENT` is, a test holding the two together).
PLAN_TASK_CHANGES = 200
PLAN_TASK_STATUS = {'enum': ['pending', 'in_progress', 'done']}
PLAN_TASK_BY = {'at': TIME, 'by': {'enum': ['agent', 'person', 'copied']}}
PLAN_TASK_FROM = {'contextId': ID, 'taskId': ID}
NAMED_SECTION = {'oneOf': [{'type': 'null'}, _object({'version': PLAN_NUMBER, 'name': NAME})]}
AFTER = {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}
NULL_NUMBER = {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}
# The most comments of a plan that no agent read (`project_comment_store.MOST_COMMENTS`), and what each says.
PLAN_COMMENTS = 200
# What a plan has for a person alone: the list of who works on it, how much of it a note may hold, that a text of theirs is not saved, and their comments (`projectPlans/get`). A
# program an agent started is given none of these members, whose names are `names.PLAN_PERSON`; each task says whose it is all the same.
PLAN_FOR_A_PERSON = {
    'workers': {'type': 'array', 'items': _ref('ProjectPlanWorker')}, 'workersMore': COUNT, 'noteShare': {'type': ['integer', 'null'], 'minimum': 1},
    'unsaved': {'oneOf': [{'type': 'null'}, _object({'from': NULL_NUMBER, 'at': TIME})]}, 'comments': {'type': 'array', 'items': _ref('ProjectPlanComment')}}
PLAN_COMMENT = {'version': PLAN_NUMBER, 'quote': TEXT, 'heading': TEXT, 'text': {'type': 'string', 'pattern': r'\S'}, 'diagram': FLAG, 'named': FLAG}
# The most tasks of a plan that the project's page is given (`projectPlans/list`, `overview`).
PLAN_NEXT = 5
_TASK = {
    'number': PLAN_NUMBER, 'text': TEXT, 'revision': PLAN_NUMBER, 'status': PLAN_TASK_STATUS, 'state': PLAN_NUMBER,
    'section': {'oneOf': [{'type': 'null'}, _object({'section': KEPT_SECTION, 'state': {'enum': ['found', 'gone', 'lost']}},
                                                     {'name': NAME, 'tokens': COUNT})]},
    'result': {'oneOf': [{'type': 'null'}, _object({'text': TEXT, 'revision': PLAN_NUMBER, 'before': FLAG, **PLAN_TASK_BY}, PLAN_TASK_FROM)]},
    'doneBy': {'oneOf': [{'type': 'null'}, _object({
        'version': {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}, 'had': {'enum': ['all', 'part', 'none']},
        'section': {'enum': [None, 'same', 'changed', 'gone', 'lost', 'never']}})]},
    'marked': _object(PLAN_TASK_BY, PLAN_TASK_FROM), 'changed': _object(PLAN_TASK_BY, PLAN_TASK_FROM), 'contextId': NULL_ID,
    'holder': {'oneOf': [{'type': 'null'}, _object({'taskId': ID, 'contextId': ID, 'title': TEXT, 'state': {'enum': list(SESSION_STATES)}})]},
    'outAt': NULL_TIME}
# Of a task in progress that no run holds, and there alone: how the run that held it last ended.
_TASK_LAST = {'last': {'oneOf': [{'type': 'null'}, _object({'taskId': ID, 'state': {'enum': ['failed', 'stopped', 'finished']}})]}}
DEFS.update({
    'ProjectTask': _object(_TASK, _TASK_LAST),
    # A session that works on a plan: what for, by its run that is not finished (`taskId`), or else as it is set; the version of the document that run goes by; and whether that run takes a
    # message of this window's now (`SendMessage`).
    'ProjectPlanWorker': _object({
        'contextId': ID, 'title': TEXT, 'state': SESSION_STATE, 'for': {'enum': list(PLAN_PURPOSES)}, 'task': {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}, 'taskId': NULL_ID,
        'version': {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}, 'takesMessage': FLAG}),
    # A comment of the person's on a plan that no agent read. Where it was sent (`sentTo`): the run it went to, that run's session and its title, null where the run was deleted, and whether it
    # is on its way there, or the run ended and did not read it.
    'ProjectPlanComment': _object({'id': PLAN_NUMBER, **PLAN_COMMENT, 'at': TIME, 'sentTo': {'oneOf': [{'type': 'null'}, _object({
        'taskId': ID, 'contextId': NULL_ID, 'title': {'type': ['string', 'null']}, 'onItsWay': FLAG})]}}),
    'ProjectPlanName': _object({'id': ID, 'number': PLAN_NUMBER, 'name': NAME}),
    'ProjectPlanRow': _object(PROJECT_PLAN_ROW),
    'ProjectPlanVersion': _object(PROJECT_PLAN_VERSION, PROJECT_PLAN_FROM),
    # With all of `PLAN_FOR_A_PERSON`, or, for a program an agent started, with none of it.
    'ProjectPlan': _object({
        **PROJECT_PLAN_ROW,
        'approved': {'oneOf': [{'type': 'null'}, _object({**_APPROVAL, 'changed': _object(dict.fromkeys(_TASKS_CHANGED, {'type': 'array', 'items': PLAN_NUMBER}))})]},
        'everyAgent': {'type': 'array', 'items': _object({'section': KEPT_SECTION, 'state': {'enum': ['found', 'gone', 'lost']}},
                                                         {'name': NAME, 'tokens': COUNT})},
        'linksTo': {'type': 'array', 'items': _ref('ProjectPlanName')}, 'linkedFrom': {'type': 'array', 'items': _ref('ProjectPlanName')},
        'versions': {'type': 'array', 'items': _ref('ProjectPlanVersion')},
        'tasks': {'type': 'array', 'items': _ref('ProjectTask')}, 'tasksOut': {'type': 'array', 'items': _ref('ProjectTask')}}, PLAN_FOR_A_PERSON),
    # A task that a version written has left without its section.
    'ProjectTaskLeft': _object({'number': PLAN_NUMBER, 'text': TEXT, 'section': KEPT_SECTION, 'state': {'enum': ['gone', 'lost']}}),
    # What the page of a project shows of a plan that is not finished, where it is asked for (`overview`): the list of the agents at work on it, which a program an agent started is not
    # given, its next tasks, each with whose it is, and how many more are not done.
    'ProjectPlanListed': _object(PROJECT_PLAN_ROW, {
        'workers': {'type': 'array', 'items': _ref('ProjectPlanWorker')}, 'tasksMore': COUNT,
        'next': {'type': 'array', 'maxItems': PLAN_NEXT, 'items': _object({name: _TASK[name] for name in ('number', 'text', 'status', 'contextId', 'marked', 'holder')}, _TASK_LAST)}}),
    'projectPlans/list#params': _object({'projectId': ID}, {'overview': FLAG, 'task': _object({'planId': ID, 'number': PLAN_NUMBER})}),
    'projectPlans/list#result': _object({'plans': {'type': 'array', 'items': _ref('ProjectPlanListed')}}, {'task': {'oneOf': [{'type': 'null'}, _ref('ProjectTask')]}}),
    'projectPlans/get#params': _object({'id': ID}),
    'projectPlans/get#result': _ref('ProjectPlan'),
    'projectPlans/put#params': {'oneOf': [
        _object({'projectId': ID, 'name': TEXT}),
        _object({'id': ID}, {'name': TEXT, 'finished': FLAG, 'removeEveryAgent': {'type': 'array', 'items': KEPT_SECTION},
                             'addEveryAgent': _object({'version': PLAN_NUMBER, 'names': {'type': 'array', 'items': NAME, 'minItems': 1}})})]},
    'projectPlans/put#result': _object({'plan': _ref('ProjectPlan'), 'created': FLAG}),
    'projectPlans/delete#params': _object({'id': ID}),
    'projectPlans/delete#result': _object({'deleted': FLAG}),
    'projectPlans/version#params': _object({'id': ID}, {'version': PLAN_NUMBER}),
    'projectPlans/version#result': {'oneOf': [{'type': 'null'}, _object({
        **PROJECT_PLAN_VERSION, 'text': TEXT, 'sections': {'type': 'array', 'items': _object(
            {'level': {'type': 'integer', 'minimum': 0, 'maximum': 6}, 'words': TEXT, 'name': TEXT, 'tokens': COUNT})}}, PROJECT_PLAN_FROM)]},
    # `keptText`: the revision of the text that was not saved and is this one (`projectPlans/text`).
    'projectPlans/write#params': _object({'id': ID, 'text': TEXT, 'from': NULL_NUMBER}, {'keptText': PLAN_NUMBER}),
    'projectPlans/write#result': _object({'version': {'oneOf': [{'type': 'null'}, _ref('ProjectPlanVersion')]}, 'written': FLAG,
                                             'tasksLeft': {'type': 'array', 'items': _ref('ProjectTaskLeft')}}),
    # The text the person writes and has not saved. `revision`: of the one it was written on, null for none; of what is given up, null too.
    'projectPlans/text#params': _object({'id': ID}),
    'projectPlans/text#result': {'oneOf': [{'type': 'null'}, _object({'text': TEXT, 'from': NULL_NUMBER, 'revision': PLAN_NUMBER, 'at': TIME})]},
    'projectPlans/keepText#params': _object({'id': ID, 'text': {'type': ['string', 'null']}, 'from': NULL_NUMBER, 'revision': NULL_NUMBER}),
    'projectPlans/keepText#result': _object({'revision': NULL_NUMBER}),
    # What the person comments on the plan, before it is sent: each to `change` and to `remove` by the `id` it has now.
    'projectPlans/changeComments#params': {**_object({'id': ID}, {
        'add': {'type': 'array', 'maxItems': PLAN_COMMENTS, 'items': _object(PLAN_COMMENT)},
        'change': {'type': 'array', 'maxItems': PLAN_COMMENTS, 'items': _object({'id': PLAN_NUMBER, **PLAN_COMMENT})},
        'remove': {'type': 'array', 'maxItems': PLAN_COMMENTS, 'items': PLAN_NUMBER}}), 'minProperties': 2},
    'projectPlans/changeComments#result': _object({'comments': {'type': 'array', 'items': _ref('ProjectPlanComment')}}),
    # Those comments, by the `id` each has now, sent to the run `taskId` in one message, `text`.
    'projectPlans/sendComments#params': _object({'id': ID, 'comments': {'type': 'array', 'minItems': 1, 'maxItems': PLAN_COMMENTS, 'items': PLAN_NUMBER}, 'taskId': ID,
                                                 'text': {'type': 'string', 'pattern': r'\S'}}),
    'projectPlans/sendComments#result': _object({'comments': {'type': 'array', 'items': _ref('ProjectPlanComment')}}),
    'projectPlans/restore#params': _object({'id': ID, 'version': PLAN_NUMBER}),
    'projectPlans/restore#result': _object({'version': _ref('ProjectPlanVersion'), 'written': FLAG,
                                               'tasksLeft': {'type': 'array', 'items': _ref('ProjectTaskLeft')}}),
    # `diagrams`: the version of each of the project's diagrams the version shows, by name, as the person was shown them.
    'projectPlans/approve#params': _object({'id': ID, 'version': PLAN_NUMBER}, {'diagrams': {'type': 'object', 'additionalProperties': PLAN_NUMBER}}),
    'projectPlans/approve#result': _object({'plan': _ref('ProjectPlanRow')}),
    'projectPlans/takeBack#params': _object({'id': ID}, {'version': PLAN_NUMBER}),
    'projectPlans/takeBack#result': _object({'plan': _ref('ProjectPlanRow')}),
    'projectPlans/changeTasks#params': _object({'id': ID, 'changes': {'type': 'array', 'minItems': 1, 'maxItems': PLAN_TASK_CHANGES, 'items': {'oneOf': [
        _object({'text': TEXT}, {'section': NAMED_SECTION, 'after': AFTER}),
        {**_object({'number': PLAN_NUMBER, 'revision': PLAN_NUMBER}, {
            'state': PLAN_NUMBER, 'status': PLAN_TASK_STATUS, 'result': TEXT, 'text': TEXT, 'section': NAMED_SECTION, 'after': AFTER, 'out': FLAG}),
         'dependentRequired': {'status': ['state'], 'result': ['state']}}]}}}),
    'projectPlans/changeTasks#result': _object({'tasks': {'type': 'array', 'items': _ref('ProjectTask')}, 'written': FLAG}),
    # `diagrams`: what becomes of each of the session's diagrams by its name, where the project has one of that name: another name, or null for the project's own.
    'projectPlans/copySession#params': _object({'contextId': ID, 'name': TEXT}, {
        'diagrams': {'type': 'object', 'additionalProperties': {'type': ['string', 'null']}}}),
    'projectPlans/copySession#result': _object({'plan': _ref('ProjectPlan')}),
    PROJECT_PLANS_CHANGED: _object({'projectId': ID, 'planIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

# The named diagrams of a project (`engine.project_diagrams`, step 25, WP-468): a version as a session's diagram has one (`DiagramVersion`), but that it says who its `author` is, and where it is from only as
# long as that is there. `approved` of a plan is the version of the diagram its approval names.
DEFS.update({
    'ProjectDiagramVersion': _object({'name': ID, 'version': PLAN_NUMBER, 'at': TIME, 'title': TEXT, 'size': COUNT, 'author': {'enum': ['agent', 'person', 'copied']}, 'seen': FLAG},
                                     {'contextId': ID, 'taskId': ID, 'by': _ref('DiagramAuthor'), 'source': TEXT}),
    'PlanOfDiagram': _object({'id': ID, 'number': PLAN_NUMBER, 'name': NAME, 'approved': {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}}),
    'ProjectDiagram': _object({'id': ID, 'name': ID, 'title': TEXT, 'version': PLAN_NUMBER, 'versions': {'type': 'array', 'items': _ref('ProjectDiagramVersion')},
                               'plans': {'type': 'array', 'items': _ref('PlanOfDiagram')}}),
    'projectDiagrams/list#params': _object({'projectId': ID}),
    'projectDiagrams/list#result': _object({'diagrams': {'type': 'array', 'items': _ref('ProjectDiagram')}}),
    'projectDiagrams/get#params': {'oneOf': [_object({'id': ID}, {'version': PLAN_NUMBER}), _object({'projectId': ID, 'name': ID}, {'version': PLAN_NUMBER})]},
    'projectDiagrams/get#result': _object({'id': NULL_ID, 'diagram': {'oneOf': [{'type': 'null'}, _ref('ProjectDiagramVersion')]},
                                           'versions': {'type': 'array', 'items': _ref('ProjectDiagramVersion')}}),
    'projectDiagrams/remove#params': _object({'id': ID}),
    'projectDiagrams/remove#result': _object({'removed': FLAG, 'plans': {'type': 'array', 'items': _ref('PlanOfDiagram')}}),
    PROJECT_DIAGRAMS_CHANGED: _object({'projectId': ID, 'names': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

# Skills (`engine.skills`, step 13). Outside a project, one is named by its place, its name and, in a further folder the
# person named, that folder's `path`. The places and what each is are `skills.places`' (`CODES`, `STATES`), written out:
# the window's process loads this module and none of that one; a test holds the two together. A reason or a warning is a
# code with its facts (`skills.reading`), and `skills.words` has the words. `hiddenBy` is the place of the skill that is on
# under the same name, or the skill's own place for a second folder of its name there, which is never on; `changed`, that
# its files are not those the person switched on; `scriptsAllowed`, whether its scripts may run now. `changed` and
# `hasScripts` are null, and `scriptsAllowed` false, for a skill whose files there was no time to look at. One of a project (WP-304) has the
# place `project`, is named with a `folder` of it, and is in the same form: on where the folder's switch reads the
# project's, never hidden, reserved or changed, and its scripts allowed, as they are files of the project.
SKILL_PLACES = ('library', 'agents', 'claude', 'codex', 'system', 'folder', 'builtin')
SKILL_PLACE_STATES = ('read', 'missing', 'not_a_folder', 'unreadable', 'not_absolute')
SKILL_NOTE = _object({'code': ID, 'facts': {'type': 'object'}})
SKILL_NOTES = {'type': 'array', 'items': SKILL_NOTE}
SKILL_PLACE = {'place': {'enum': list(SKILL_PLACES)}}
SKILL_PATH = {'path': ID}
SKILL_FOLDER = {'folder': {'type': 'string', 'pattern': '^/'}}
SKILL_OR_PROJECT = {'place': {'enum': [*SKILL_PLACES, 'project']}}
SKILL_HASH = {'type': 'string', 'pattern': '^([0-9a-f]{64})?$'}
FLAG_OR_NULL = {'type': ['boolean', 'null']}
# Of a skill Tureen installed (WP-307): where it came from; how much the check found (`skills.check`), and each finding, whose
# words `skills.words` has; and `changedSinceInstall`, whether its files are still those installed. Null for one put there
# by hand, and where its files were not looked at.
# Of one from GitHub (WP-308): the repository as GitHub named it, the ref as given or the default branch's name, what that is
# (a tag and a commit stay what they are), the commit whose files were installed, the skill's folder there, '' for its top, and
# when they were fetched, in seconds since 1970; `pathCommit` (WP-310), the commit that last changed that folder,
# where it is known, by which a check for an update tells whether there is anything newer; and `via`, where the address was a
# result of a search of SkillsMP (WP-309), with its page there. Of one an agent wrote (WP-312): the id of the session it was
# made in, the session's title then, and when.
SKILL_VIA = _object({'kind': {'const': 'skillsmp'}}, {'page': TEXT})
SKILL_COMMIT = {'type': 'string', 'pattern': '^[0-9a-f]{40}$'}
SKILL_SOURCE = {'oneOf': [_object({'kind': {'enum': ['zip', 'folder']}, 'name': TEXT}), _object(
    {'kind': {'const': 'session'}, 'session': TEXT, 'title': TEXT, 'at': {'type': 'number'}}), _object({
    'kind': {'const': 'github'}, 'owner': ID, 'repo': ID, 'ref': ID, 'refKind': {'enum': ['branch', 'tag', 'commit']},
    'commit': SKILL_COMMIT, 'path': TEXT, 'at': {'type': 'number'}}, {'via': SKILL_VIA, 'pathCommit': SKILL_COMMIT})]}
# What the last check for an update found of a skill (WP-310), null for one never checked since it was installed: nothing newer
# on its branch, something newer with its `commit`, the repository, the branch or the folder no longer there, or that it was
# taken at a tag or a commit and stays there, for which nothing is asked. `checked`, when, in seconds since 1970.
SKILL_UPDATE = _object({'state': {'enum': ['current', 'update', 'gone', 'pinned']}, 'checked': {'type': 'number'}},
                       {'commit': SKILL_COMMIT})
SKILL_COUNTS = _object({'warnings': COUNT, 'notes': COUNT})
SKILL_FINDINGS = {'type': 'array', 'maxItems': 200, 'items': _object(
    {'code': ID, 'level': {'enum': ['warning', 'note']}, 'file': TEXT, 'facts': {'type': 'object'}}, {'line': COUNT})}
# A further folder's path is given for a further folder alone.
PATH_OF_FOLDER = {'if': {'properties': {'place': {'const': 'folder'}}, 'required': ['place']},
                  'then': {'required': ['path']}, 'else': {'properties': {'path': False}}}
PROJECT_FOLDER = {'if': {'properties': {'place': {'const': 'project'}}, 'required': ['place']},
                  'then': {}, 'else': {'properties': {'folder': False}}}
SKILL_ROW = {**SKILL_PLACE, 'name': ID, 'description': TEXT, 'folder': TEXT, 'on': FLAG, 'reserved': FLAG,
             'hiddenBy': {'oneOf': [{'type': 'null'}, {**_object(SKILL_PLACE, SKILL_PATH), **PATH_OF_FOLDER}]},
             'changed': FLAG_OR_NULL, 'hasScripts': FLAG_OR_NULL, 'scriptsAllowed': FLAG, 'version': TEXT, 'license': TEXT,
             'warnings': SKILL_NOTES, 'source': {'oneOf': [{'type': 'null'}, SKILL_SOURCE]},
             'findings': {'oneOf': [{'type': 'null'}, SKILL_COUNTS]}, 'changedSinceInstall': FLAG_OR_NULL,
             'update': {'oneOf': [{'type': 'null'}, SKILL_UPDATE]}}
# A skill of a preview (WP-307), which is not in the library yet: its `folder` is its path in the archive, '' for its top;
# `on`, as it will be once installed. `replaces`: the library's skill of its name, whether that one is `on` now, which the
# new one keeps, and what installing it would change of it, by the names of files, 50 of each kind and how many `more`;
# `compared` false where not every file could be looked at. `hides`: the places whose skill of its name is on and would be
# hidden.
SKILL_PREVIEW = {**SKILL_ROW, 'place': {'const': 'library'}, 'source': SKILL_SOURCE, 'findings': SKILL_COUNTS,
                 'fileCount': COUNT, 'size': COUNT,
                 'hides': {'type': 'array', 'items': {**_object(SKILL_PLACE, SKILL_PATH), **PATH_OF_FOLDER}},
                 'replaces': {'oneOf': [{'type': 'null'}, _object({
                     'folder': TEXT, 'on': FLAG, 'compared': FLAG, 'changedSinceInstall': FLAG_OR_NULL,
                     **{kind: {'type': 'array', 'items': TEXT, 'maxItems': 50} for kind in ('added', 'removed', 'changed')},
                     'more': COUNT})]}}
# What an update would change, beside `replaces`, in the preview of its one skill whole (WP-310): `from`, the commit the skill
# there was installed at; `lines`, the lines of `SKILL.md` that differ with three round each, every hidden character shown and
# each cut at 500 characters, `skipped` being how many lines that are the same were passed over before one, and null where the
# texts are too long to be compared line by line; `more`, how many lines past those given; `findingsBefore`, what the check
# found of the one there as it was installed; `changedHere`, `changedSinceInstall` of it; and `scriptsAllowed`, whether its
# scripts may run now, which the update's may not unless that is said again.
SKILL_UPDATES = _object({
    'from': SKILL_COMMIT, 'more': COUNT, 'findingsBefore': SKILL_FINDINGS, 'changedHere': FLAG_OR_NULL, 'scriptsAllowed': FLAG,
    'lines': {'oneOf': [{'type': 'null'}, {'type': 'array', 'maxItems': 400, 'items': _object(
        {'kind': {'enum': ['same', 'added', 'removed']}, 'text': TEXT}, {'skipped': COUNT})}]}})
# A skill whole, its place, `findings` and what is kept with it aside.
SKILL_WHOLE = {'compatibility': TEXT,
               'metadata': {'type': 'object', 'additionalProperties': TEXT}, 'unused': {'type': 'object'},
               'file': TEXT, 'size': COUNT, 'longer': FLAG, 'bodySize': COUNT, 'text': TEXT,
               'files': {'type': 'array', 'items': _object({'name': TEXT, 'size': COUNT}), 'maxItems': 256},
               'fileCount': COUNT, 'moreFiles': FLAG, 'hash': SKILL_HASH,
               'watched': FLAG, 'watchedWhole': FLAG}
DEFS.update({
    'SkillRow': {**_object(SKILL_ROW, SKILL_PATH), **PATH_OF_FOLDER},
    # `size` and `bodySize` are in bytes, `size` the file's on disk; `longer`: the file is longer than what was read, and
    # `text` is cut there. `unused` holds the fields Tureen does not act on. `files` names the first 256 of `fileCount`,
    # `moreFiles` that there are more than were counted. `hash` is of the files as they are now, empty for a built-in
    # skill; `watched`, that no change of them can go unseen, without which no script may run; `watchedWhole`, that every
    # file's content is in the hash.
    # `findings` are whole here, of the files as they were installed, null with `checkVersion` where it was never checked.
    # `installedAt`, when Tureen installed it, in seconds since 1970; null for one it did not install.
    'Skill': {**_object({**SKILL_ROW, **SKILL_OR_PROJECT, **SKILL_WHOLE, 'checkVersion': {'type': ['integer', 'null']},
                         'installedAt': {'type': ['number', 'null']},
                         'findings': {'oneOf': [{'type': 'null'}, SKILL_FINDINGS]}}, SKILL_PATH), **PATH_OF_FOLDER},
    # `folder`: also the skills of the project there, as an agent's run working in it would find them.
    'skills/list#params': _object({}, SKILL_FOLDER),
    # `unread`: the folders that hold a skill's file and are no skill, or cannot be looked into, each with its reason.
    # A place's `path` is its folder; `cut`: its walk ended at a bound, and there may be more in it. `project` is there
    # where a `folder` was asked about, null where no granted folder holds it: `state`, that grant's switch for its
    # project's skills (`skills` of `folders/list`), and `grant`, its path; the skills found, the nearest to `folder` first,
    # none at `no`, where nothing is looked for; the names `hidden` by a nearer one and those `reserved` for Tureen's
    # built-in ones; how many folders `above` were not looked in; and `cut`, that some were not read.
    'skills/list#result': _object({
        'skills': {'type': 'array', 'items': _ref('SkillRow')},
        'unread': {'type': 'array', 'items': {**_object({**SKILL_PLACE, 'folder': TEXT, 'reason': SKILL_NOTE,
                                                         'warnings': SKILL_NOTES}, SKILL_PATH), **PATH_OF_FOLDER}},
        'places': {'type': 'array', 'items': _object({**SKILL_PLACE, 'path': TEXT,
                                                      'state': {'enum': list(SKILL_PLACE_STATES)}, 'cut': FLAG})}},
        {'project': {'oneOf': [{'type': 'null'}, _object({
            'state': {'enum': ['ask', 'yes', 'no']}, 'grant': TEXT,
            'skills': {'type': 'array', 'items': _object({**SKILL_ROW, 'place': {'const': 'project'}})},
            'hidden': {'type': 'array', 'items': TEXT}, 'reserved': {'type': 'array', 'items': TEXT}, 'above': COUNT,
            'cut': FLAG})]}}),
    'skills/get#params': {**_object({**SKILL_OR_PROJECT, 'name': ID}, {**SKILL_PATH, **SKILL_FOLDER}), **PATH_OF_FOLDER,
                          'allOf': [{**PROJECT_FOLDER, 'then': {'required': ['folder']}}]},
    'skills/get#result': {'oneOf': [{'type': 'null'}, _ref('Skill')]},
    # `hash`: what `skills/get` gave when the person looked; with files that have changed since, nothing is written.
    # One of a project is refused in words: its folder's switch is the one it goes by.
    'skills/update#params': {**_object({**SKILL_OR_PROJECT, 'name': ID},
                                       {**SKILL_PATH, **SKILL_FOLDER, 'on': FLAG, 'scripts': FLAG, 'hash': SKILL_HASH}),
                             **PATH_OF_FOLDER, 'allOf': [PROJECT_FOLDER], 'anyOf': [{'required': ['on']}, {'required': ['scripts']}]},
    'skills/update#result': _object({'skill': _ref('SkillRow')}),
    # `folder` is the row's own, as `skills/list` gave it, by which one of two folders of a name is told; it is compared, and
    # never opened. Any place but the library is refused in words, so each may be named. `delete`: for good, not to the trash.
    'skills/remove#params': _object({**SKILL_OR_PROJECT, 'name': ID, 'folder': TEXT}, {**SKILL_PATH, 'delete': FLAG}),
    # `link`: it was a link, which alone went, to no trash.
    'skills/remove#result': _object({'removed': {'const': True}}, {'link': {'const': True}}),
    # `artifact`: a zip, written with `artifacts/write` and let go once read. `name`: the archive's own, or the folder's it was
    # packed from, which is `kind` `folder`. `refused`: the skills not taken, by their folder in the archive, each with why;
    # `more`, how many it holds past those offered; `left`, the paths passed over, and `moreLeft`, how many past those. The `id` holds nothing where no skill
    # stands.
    'skills/unpack#params': _object({'artifact': ID, 'name': ID}, {'kind': {'enum': ['zip', 'folder']}}),
    # `github`, of one fetched from there: how many questions GitHub still answers this hour, and when that ends, in seconds since
    # 1970, where it is known.
    'SkillImport': _object({
        'id': ID, 'name': TEXT, 'skills': {'type': 'array', 'items': _object(SKILL_PREVIEW)},
        'refused': {'type': 'array', 'items': _object({'folder': TEXT, 'reason': SKILL_NOTE})}, 'more': COUNT,
        'left': {'type': 'array', 'maxItems': 1000, 'items': TEXT}, 'moreLeft': COUNT},
        # `update`: it is of `skills/fetch`'s `update`, and its one skill is that skill's.
        {'github': _object({'remaining': COUNT, 'reset': COUNT}), 'update': {'const': True}}),
    'skills/unpack#result': _ref('SkillImport'),
    # `address`: a public repository's, or a folder's of one, on GitHub (`skills.github_address`). The job, of the kind
    # `skillFetch`, ends with `{id}`, the preview's; failed, its `errorData` is what SkillRefusedError's `data` would be,
    # with `github` as above.
    # `via`: that the address is a result of SkillsMP's, kept with each skill installed; its `page` where that is SkillsMP's.
    # `update`, in place of an address: the name of a skill of the library that came from a branch on GitHub, fetched again from
    # there; what it was `via` is kept.
    'skills/fetch#params': {**_object({}, {'address': {'type': 'string', 'minLength': 1, 'maxLength': 8192}, 'via': SKILL_VIA,
                                           'update': ID}),
                            'oneOf': [{'required': ['address']}, {'required': ['update'], 'properties': {'via': False}}]},
    'skills/fetch#result': _object({'jobId': ID}),
    # Whether the library's skills from GitHub have an update: those of `names`, or every one. The job, of the kind `skillCheck`,
    # ends with `{checked, updates, current, gone, pinned, notAsked}`, each a count, `checked` being those GitHub was asked
    # about and said something of; with `github` as above, and `message`, in words, where some were not asked about.
    'skills/check#params': _object({}, {'names': {'type': 'array', 'minItems': 1, 'maxItems': 1000, 'items': ID}}),
    'skills/check#result': _object({'jobId': ID}),
    # Without `name`, the preview as `skills/unpack` gives it. `updates` is an update's.
    'skills/preview#params': _object({'id': ID}, {'name': ID}),
    # `moreFindings`: how many past those given.
    'skills/preview#result': {'oneOf': [_ref('SkillImport'), _object({
        **SKILL_PREVIEW, **SKILL_WHOLE, 'findings': SKILL_FINDINGS, 'moreFindings': COUNT, 'checkVersion': COUNT,
        'addresses': {'type': 'array', 'maxItems': 100, 'items': _object({'address': TEXT, 'file': TEXT})}},
        {'updates': SKILL_UPDATES})]},
    # `scripts`: whether its scripts may run, no unless said; `replace`: that the library's skill of its name is replaced.
    'skills/install#params': _object({'id': ID, 'skills': {'type': 'array', 'minItems': 1, 'maxItems': 64, 'items': _object(
        {'name': ID}, {'scripts': FLAG, 'replace': FLAG})}}),
    # `old`: what became of the one replaced (`skills.installing.OLD`): `left`, that neither the trash nor a deletion took it,
    # and it stays in the library as `NAME (replaced)`, no skill: `message` says where. `held`: whether the preview has skills
    # left to install.
    'skills/install#result': _object({
        'installed': {'type': 'array', 'items': _object({
            'skill': _ref('SkillRow'), 'replaced': FLAG, 'old': {'enum': [None, 'trash', 'deleted', 'unlinked', 'left']}},
            {'message': TEXT})},
        'failed': {'type': 'array', 'items': _object({'name': TEXT, 'reason': ID, 'message': TEXT})}, 'held': FLAG}),
    'skills/discard#params': _object({'id': ID}),
    'skills/discard#result': _object({'discarded': FLAG}),
    SKILLS_CHANGED: _object({}),
})

# SkillsMP (WP-309, `engine.skillsmp`). `left`: how many searches SkillsMP last said are left of the day, and of how many. The
# token goes in and never comes back.
SKILLSMP_LEFT = _object({'remaining': COUNT}, {'limit': COUNT})
DEFS.update({
    'SkillsMPStatus': _object({'hasToken': FLAG, 'keyring': {'enum': list(KEYRING)}}, {'left': SKILLSMP_LEFT}),
    'skillsmp/status#params': _object({}),
    'skillsmp/status#result': _ref('SkillsMPStatus'),
    'skillsmp/setToken#params': {'oneOf': [_object({'token': {'type': 'string', 'minLength': 1, 'maxLength': 4096}}),
                                           _object({'clear': {'const': True}})]},
    'skillsmp/setToken#result': _ref('SkillsMPStatus'),
    'skillsmp/search#params': _object({'q': {'type': 'string', 'maxLength': 8192}},
                                      {'sort': {'enum': ['stars', 'recent']},
                                       'page': {'type': 'integer', 'minimum': 1, 'maximum': 1000}}),
    # `page` of a result: SkillsMP's own; `address`: one that `skills/fetch` takes, without which it cannot be installed.
    # `dropped`: how many results were left out, which had no name. `without`: the search went without the token, the keyring
    # being locked.
    'skillsmp/search#result': _object({
        'results': {'type': 'array', 'maxItems': 50, 'items': _object({'name': ID}, {
            'author': TEXT, 'description': TEXT, 'stars': COUNT, 'updated': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'},
            'page': TEXT, 'address': TEXT})},
        'page': COUNT, 'more': FLAG, 'dropped': COUNT}, {'left': SKILLSMP_LEFT, 'without': {'const': 'locked'}}),
})

# Outside MCP servers (`engine.servers`): a server as a call gives it and as a record shows it. A secret environment
# value or header is given as `{"secret": "<value>"}`, or as `{"secret": true}` to keep the one kept, and shown only as
# `{"secret": true}`. What fits together is the repository's to say (`mcp_servers.check`), in words.
SERVER_TRANSPORTS = ('stdio', 'http')
SERVER_TRUST = ('ask', 'ask_writes', 'never_ask')
SERVER_SECONDS = {'type': ['number', 'null'], 'exclusiveMinimum': 0}
SECRET_KEPT = _object({'secret': {'const': True}})
# `contained`: whether a server over stdio runs in a sandbox (WP-188), `containedFolders` the further folders its
# sandbox shows, each read-only unless `write`; `containedNetwork` whether that sandbox has the network (WP-224, on);
# `suggestedFolders` (a record's alone) those Tureen suggests for its command and the user has not added. `roots`:
# whether the server is told the folders of an agent's run while one of its calls waits (WP-232, off). `resources`:
# whether its resources and prompts may be asked for (WP-366, off).
SERVER_FOLDERS = {'type': 'array', 'items': _object({'path': {'type': 'string', 'minLength': 1, 'pattern': '^/'},
                                                     'write': FLAG})}
SERVER_FIELDS = {'command': NULL_TEXT, 'arguments': {'type': 'array', 'items': TEXT}, 'workingFolder': NULL_TEXT,
                 'url': NULL_TEXT, 'isEnabled': FLAG, 'isRequired': FLAG, 'modelAnswers': FLAG,
                 'trust': {'enum': list(SERVER_TRUST)}, 'startSeconds': SERVER_SECONDS, 'callSeconds': SERVER_SECONDS,
                 'contained': FLAG, 'containedFolders': SERVER_FOLDERS, 'containedNetwork': FLAG, 'roots': FLAG,
                 'resources': FLAG, 'clientId': NULL_TEXT}
SERVER_VALUES_IN = {'type': 'object', 'additionalProperties': {'oneOf': [
    TEXT, SECRET_KEPT, _object({'secret': {'type': 'string', 'minLength': 1}})]}}
# The secret of `clientId`, the id a server's sign-in server gave the person for Tureen (WP-357): null for none.
CLIENT_SECRET_IN = {'oneOf': [{'type': 'null'}, SECRET_KEPT, _object({'secret': {'type': 'string', 'minLength': 1}})]}
CLIENT_SECRET = {'oneOf': [{'type': 'null'}, SECRET_KEPT]}
SERVER_VALUES = {'type': 'object', 'additionalProperties': {'oneOf': [TEXT, SECRET_KEPT]}}
# How a server is: off by its row, else as the daemon holds it; `message` the words of a failure.
SERVER_STATES = ('off', 'notStarted', 'starting', 'connected', 'failed')
SERVER = {'id': ID, 'name': NAME, 'transport': {'enum': list(SERVER_TRANSPORTS)}, **SERVER_FIELDS,
          'environment': SERVER_VALUES, 'headers': SERVER_VALUES, 'clientSecret': CLIENT_SECRET,
          'protocolForm': NULL_TEXT,
          'protocolProbedAt': {'oneOf': [{'type': 'null'}, TIME]}, 'addedBy': {'enum': list(ADDED_BY)},
          'addedRef': NULL_TEXT, 'addedAt': TIME, 'updatedAt': TIME,
          'state': _object({'state': {'enum': list(SERVER_STATES)}}, {'message': TEXT}),
          'toolCounts': _object({'accepted': COUNT, 'marked': COUNT}), 'suggestedFolders': SERVER_FOLDERS}
# How the sign-in to a server is (WP-358), for one a person may sign in to: `state` is null where it never asked for one,
# `why` it must be done again, `site` the sign-in server's; `failed` is how the last one failed, `words` for a person alone.
SERVER_SIGN_IN = {'signIn': _object({'state': {'enum': ['signedOut', 'signedIn', 'again', None]}, 'waiting': FLAG},
                                    {'why': {'enum': ['ended', 'moved', 'rights']}, 'site': TEXT,
                                     'failed': _object({'code': ID, 'words': TEXT})})}
# Whether a chat may use an outside tool, and why (`tools.types.CHAT_USES`; WP-463).
CHAT_USE = {'enum': ['marked', 'trusted', 'unmarked', 'refused', 'unaccepted']}
# What a window shows of a tool: its title and description, cleaned, whether the server marks it read-only, and whether a
# chat may use it; in a test's result, as it would be once accepted.
SERVER_TOOL_WORDS = {'title': TEXT, 'description': TEXT, 'readOnly': FLAG, 'chat': CHAT_USE}
SERVER_GIVEN = {'name': NAME, 'transport': {'enum': list(SERVER_TRANSPORTS)}, **SERVER_FIELDS,
                'environment': SERVER_VALUES_IN, 'headers': SERVER_VALUES_IN, 'clientSecret': CLIENT_SECRET_IN}
DEFS.update({
    'Server': _object(SERVER, SERVER_SIGN_IN),
    # `leftOut`: why the registry left the tool out, as `tools.mcp.LEFT_OUT` codes it, for the window to word.
    # `fingerprint`: that of the definition accepted, null for none, which `servers/trustTool` takes.
    # `changes`: what of a changed tool differs from what was accepted, and `acceptedDescription` the description then.
    'ServerTool': _object({'name': NAME, 'mark': {'enum': ['new', 'changed', None]},
                           'leftOut': {'enum': ['definition', 'unfit', 'taken', None]},
                           'isEnabled': {'type': ['boolean', 'null']}, 'trust': {'enum': [*SERVER_TRUST, None]},
                           'fingerprint': {'oneOf': [{'type': 'null'}, ID]}, **SERVER_TOOL_WORDS},
                          {'changes': {'type': 'array', 'items': {'enum': ['name', 'description', 'inputSchema',
                                                                            'annotations']}},
                           'acceptedDescription': TEXT}),
    'servers/list#params': _object({}),
    # `sandbox`: whether servers over stdio can run in a sandbox here (WP-188), and why not, for a person.
    'servers/list#result': _object({'servers': {'type': 'array', 'items': _ref('Server')}},
                                   {'sandbox': _object({'available': FLAG}, {'why': TEXT})}),
    'servers/get#params': {'oneOf': [_object({'id': ID}), _object({'name': NAME})]},
    'servers/get#result': {'oneOf': [{'type': 'null'}, _object(
        {**SERVER, 'tools': {'type': 'array', 'items': _ref('ServerTool')}}, SERVER_SIGN_IN)]},
    # `importedFrom`: the name of the file a window imported the server from (WP-157), not a path; the server is
    # then kept off, added by `import`.
    'servers/add#params': _object({'name': NAME, 'transport': {'enum': list(SERVER_TRANSPORTS)}},
                                  {**{name: value for name, value in SERVER_GIVEN.items()
                                      if name not in ('name', 'transport')},
                                   'importedFrom': {'type': 'string', 'minLength': 1, 'maxLength': 255,
                                                    'pattern': '^[^/]+$'}}),
    'servers/add#result': _ref('Server'),
    'servers/update#params': {**_object({'id': ID}, SERVER_GIVEN), 'minProperties': 2},
    'servers/update#result': _object({'server': _ref('Server'), 'reset': FLAG}),
    'servers/remove#params': _object({'id': ID}),
    'servers/remove#result': _object({'removed': FLAG}),
    # A test: the server as given (with `id`, a secret kept is that server's), as a job whose result is `tools`; failed for
    # want of a sign-in, its `errorData` is `{code}`: `signIn`, or `header` (given an `Authorization` header, it is never
    # signed in to); in a sandbox that does not show what its program needs, `{code: 'folders', folders}`, those to add
    # (`SERVER_FOLDERS`, WP-460).
    'servers/test#params': _object({'transport': {'enum': list(SERVER_TRANSPORTS)}},
                                   {'id': ID, **{name: value for name, value in SERVER_GIVEN.items()
                                                 if name != 'transport'}}),
    'servers/test#result': _object({'jobId': ID}),
    'ServerTestResult': _object({'tools': {'type': 'array', 'items': _object({'name': NAME, **SERVER_TOOL_WORDS})}}),
    'servers/accept#params': {'oneOf': [
        _object({'id': ID, 'tools': {'type': 'array', 'items': NAME, 'minItems': 1, 'uniqueItems': True}}),
        _object({'id': ID, 'jobId': ID})]},
    'servers/accept#result': _object({'accepted': COUNT}),
    'servers/setTool#params': _object({'id': ID, 'tool': NAME, 'isEnabled': FLAG},
                                      {'trust': {'enum': [*SERVER_TRUST, None]}}),
    'servers/setTool#result': _object({}),
    # A tool trusted as read-only in chats, or no longer (WP-463): `fingerprint` is the one `servers/get` gave with the
    # definition the person looked at; to take the trust back it is not compared.
    'servers/trustTool#params': _object({'id': ID, 'tool': NAME, 'fingerprint': ID, 'trusted': FLAG}),
    'servers/trustTool#result': _object({}),
    'servers/log#params': _object({'id': ID}),
    'servers/log#result': _object({'text': TEXT, 'cut': FLAG}),
    # What servers offer to read, for a person at the window (WP-367): the servers alone, or one's entries as they are
    # shown, `blanks` null for a template of a form Tureen does not read; `isHidden`: its address holds a sign-in.
    'ServerResource': _object({'name': TEXT, 'address': TEXT, 'isTemplate': FLAG, 'isHidden': FLAG, 'mediaType': TEXT,
                               'description': TEXT, 'blanks': {'oneOf': [{'type': 'null'},
                                                                         {'type': 'array', 'items': TEXT}]}}),
    'servers/resources#params': {'oneOf': [_object({}), _object(
        {'id': ID}, {'query': TEXT, 'offset': COUNT, 'searchId': SEARCH_ID})]},
    'servers/resources#result': {'oneOf': [
        _object({'servers': {'type': 'array', 'items': _object({'id': ID, 'name': NAME})}}),
        _object({'resources': {'type': 'array', 'items': _ref('ServerResource')}, 'count': COUNT, 'offset': COUNT,
                 'cut': FLAG})]},
    # One read, by its address as shown: `artifactId` holds the part that can be attached, for whoever reads it to its
    # end, or `why` says why none can; `left`: how many parts are not among it.
    'servers/readResource#params': _object({'id': ID, 'address': ID}, {'searchId': SEARCH_ID}),
    'servers/readResource#result': {'oneOf': [
        _object({'kind': {'enum': ['text', 'image', 'pdf']}, 'artifactId': ID, 'mediaType': TEXT, 'size': COUNT,
                 'left': COUNT}),
        _object({'kind': {'const': 'none'}, 'why': TEXT, 'left': COUNT})]},
    # Their prompts, for the same person (WP-368): each with the server it is of, its names as they are shown and asked for
    # again by; and what one puts into a message, `attachments` as `servers/readResource` gives one.
    'ServerPrompt': _object({'serverId': ID, 'serverName': NAME, 'name': TEXT, 'title': TEXT, 'description': TEXT,
                             'arguments': {'type': 'array', 'items': _object({'name': TEXT, 'description': TEXT,
                                                                              'isRequired': FLAG})}}),
    'servers/prompts#params': _object({}, {'id': ID, 'searchId': SEARCH_ID}),
    'servers/prompts#result': _object({'prompts': {'type': 'array', 'items': _ref('ServerPrompt')}, 'cut': FLAG}),
    'servers/getPrompt#params': _object({'id': ID, 'name': TEXT}, {
        'arguments': {'type': 'object', 'additionalProperties': TEXT}, 'attach': FLAG, 'searchId': SEARCH_ID}),
    'servers/getPrompt#result': _object({
        'text': TEXT, 'leftOut': {'type': 'array', 'items': TEXT},
        'attachments': {'type': 'array', 'items': _object({
            'kind': {'enum': ['text', 'image', 'pdf']}, 'artifactId': ID, 'mediaType': TEXT, 'size': COUNT, 'name': TEXT,
            'address': TEXT})}}),
    'servers/completePrompt#params': _object({'id': ID, 'name': TEXT, 'argument': TEXT, 'value': TEXT},
                                             {'searchId': SEARCH_ID}),
    'servers/completePrompt#result': _object({'values': {'type': 'array', 'items': TEXT}}),
    # `site`: the sign-in server's; `opens`: the address for the browser of the person who asked, and for nothing else.
    'servers/signIn#params': _object({'id': ID}),
    'servers/signIn#result': _object({'site': TEXT, 'opens': ID}),
    'servers/giveUpSignIn#params': _object({'id': ID}),
    'servers/giveUpSignIn#result': _object({}),
    # `revoked`: whether the sign-in server confirmed that it took the tokens back.
    'servers/signOut#params': _object({'id': ID}),
    'servers/signOut#result': _object({'revoked': FLAG}),
    SERVERS_CHANGED: _object({'serverIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
    TOOLS_CHANGED: _object({'serverIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
})

# The folders granted to the agent (`engine.folders`): a folder as a call gives it and as a record shows it, its path
# resolved. An environment value comes in as text, or as a server's secret one does (`{"secret": "<value>"}`, or
# `{"secret": true}` to keep the one kept); a record shows a value kept in the keyring as `{"secret": true}`.
FOLDER_TRUST = ('read_only', 'ask', 'trusted')
FOLDER_PATH = {'type': 'string', 'minLength': 1, 'pattern': '^/'}
FOLDER_BINDS = {'type': 'array', 'items': FOLDER_PATH, 'uniqueItems': True}
# Whether an agent's run in the folder reads its project's instructions file (WP-264): asked, read, not read.
FOLDER_INSTRUCTIONS = ('ask', 'yes', 'no')
# Whether an agent's run in the folder is offered its project's skills (WP-302): asked, read, not read.
FOLDER_SKILLS = ('ask', 'yes', 'no')
# What the folder keeps of skills by name (WP-305), which `folders/update` alone takes, whole; how many names and what a
# name is are the store's to say (`agent_folders`).
FOLDER_SKILL_CHOICES = {'type': 'object', 'additionalProperties': {'enum': ['off', 'always']}}
FOLDER_GIVEN = {'trust': {'enum': list(FOLDER_TRUST)}, 'network': FLAG,
                'environment': SERVER_VALUES_IN, 'binds': FOLDER_BINDS, 'showSecrets': FLAG}
# `showSecrets`: whether contained commands in the folder may read its files that may hold secrets, which are
# otherwise covered (WP-191). `repositories`: the `.git` entries the folder held when it was last looked through, None
# where none is recorded;
# `gitHeld`: what a check after a command found in it (WP-178). `folders/update` with `repositories: "rescan"` has it
# looked through again, which the git tool waits for. `suggestedBinds`: the bind-backs Tureen suggests for the folder
# and the user has not confirmed; `holdsOwn`: whether it holds one of Tureen's own folders; `networkSentence`: what a
# person is told of the folder's network when it is on (`tools.contain.local_services`) (WP-183), by the Landlock
# rules a command there would have (WP-192). `remotes`: each
# repository with remotes, its remotes as recorded at the last look (name and address with no user part), whether
# they could not be read then, and as they are now where they differ (`tools.git.remotes_shown`, WP-179), or
# `notLooked` where its configuration changed and it was not read again (past `folders/list`'s bound, WP-221). In the
# Flatpak alone (WP-186): `seen`, the path the folder is opened at where it is not its real one (`path`), a folder of
# the file dialog; `place`, where it lies (`flatpak.place`); `placeSentence`, that place's words.
FOLDER_REMOTE = _object({'name': TEXT, 'address': TEXT})
FOLDER_REMOTES = {'type': 'array', 'items': _object({'repository': FOLDER_PATH,
                                                     'remotes': {'type': 'array', 'items': FOLDER_REMOTE},
                                                     'unread': FLAG},
                                                    {'now': {'type': 'array', 'items': FOLDER_REMOTE},
                                                     'notLooked': FLAG})}
DEFS.update({
    'Folder': _object({'id': ID, 'path': FOLDER_PATH, 'trust': {'enum': list(FOLDER_TRUST)}, 'network': FLAG,
                       'environment': SERVER_VALUES, 'binds': FOLDER_BINDS, 'showSecrets': FLAG,
                       'instructions': {'enum': list(FOLDER_INSTRUCTIONS)}, 'skills': {'enum': list(FOLDER_SKILLS)},
                       'skillChoices': FOLDER_SKILL_CHOICES,
                       'addedBy': {'enum': list(ADDED_BY)},
                       'addedRef': NULL_TEXT, 'addedAt': TIME,
                       'repositories': {'type': ['array', 'null'], 'items': FOLDER_PATH},
                       'gitHeld': {'type': 'array', 'items': TEXT}, 'suggestedBinds': FOLDER_BINDS,
                       'holdsOwn': FLAG, 'networkSentence': TEXT, 'remotes': FOLDER_REMOTES},
                      {'seen': FOLDER_PATH, 'place': {'enum': ['workspace', 'dialog', 'permission']},
                       'placeSentence': TEXT}),
    'folders/list#params': _object({}),
    # `containment`: the mode commands are in, as the daemon's start-up check decided it (`tools.contain`), once known;
    # `network`: the Landlock rules a contained command whose folder's network is on runs under (WP-192): abstract
    # sockets `scoped`, the TCP `ports` it may connect to (None: no port rule), and `why` not more, for a person.
    'Containment': _object({'mode': {'enum': ['contained', 'ask_by_rule', 'no_shell']}, 'cause': NULL_TEXT,
                            'sentence': TEXT, 'landlock': COUNT,
                            'network': _object({'scoped': FLAG,
                                                'ports': {'type': ['array', 'null'],
                                                          'items': {'type': 'integer', 'minimum': 1,
                                                                    'maximum': 65535}},
                                                'why': NULL_TEXT})},
                           {'kind': {'enum': ['bubblewrap', 'flatpak', 'host']}}),
    # `workspace`: in the Flatpak, its workspace (WP-185), granted on first use by `folders/add`. `newTrust`: the level a
    # folder is granted at now, as Writing files says for the window's agents (WP-410).
    'folders/list#result': _object({'folders': {'type': 'array', 'items': _ref('Folder')},
                                    'newTrust': {'enum': ['ask', 'trusted']}},
                                   {'containment': _ref('Containment'), 'workspace': FOLDER_PATH}),
    # `homeConfirmed`: the user confirmed a second time that the home folder, or one that holds it, is granted.
    # `shown`: the folder resolved as the person was shown it; refused (`moved`) where `path` resolves elsewhere now.
    # `trust` `trusted` is taken only where Writing files allows it, for the session `contextId` where given; else `ask`.
    'folders/add#params': _object({'path': FOLDER_PATH}, {**FOLDER_GIVEN, 'homeConfirmed': FLAG,
                                                          'shown': FOLDER_PATH, 'contextId': ID}),
    'folders/add#result': _ref('Folder'),
    'folders/update#params': {**_object({'id': ID}, {**FOLDER_GIVEN, 'repositories': {'enum': ['rescan']},
                                                       'instructions': {'enum': list(FOLDER_INSTRUCTIONS)},
                                                       'skills': {'enum': list(FOLDER_SKILLS)},
                                                       'skillChoices': FOLDER_SKILL_CHOICES}),
                              'minProperties': 2},
    'folders/update#result': _ref('Folder'),
    # Who else has an unfinished run in a folder (WP-440): the sessions, but `contextId`'s, with a run of an agent not finished whose working
    # folder is `folder`, one inside it or one that holds it, each by its real path as `folder` is in the answer.
    'folders/workers#params': _object({'folder': FOLDER_PATH}, {'contextId': ID}),
    'folders/workers#result': _object({'folder': FOLDER_PATH, 'sessions': {'type': 'array', 'items': _object(
        {'contextId': ID, 'title': TEXT, 'folder': FOLDER_PATH, 'state': {'enum': list(rec.OPEN)}})}}),
    'folders/remove#params': _object({'id': ID}),
    'folders/remove#result': _object({'removed': FLAG}),
    # The Flatpak's workspace (WP-185): its files, bounded, and an export of them into a folder the person chose.
    'workspace/files#params': _object({}),
    'workspace/files#result': _object({'path': FOLDER_PATH, 'more': FLAG,
                                       'files': {'type': 'array', 'items': _object({'path': TEXT, 'size': COUNT})}}),
    'workspace/export#params': _object({'folder': FOLDER_PATH}, {'overwrite': FLAG}),
    'workspace/export#result': _object({'copied': {'type': 'array', 'items': TEXT},
                                        'leftOut': {'type': 'array', 'items': TEXT}, 'bytes': COUNT,
                                        'cut': {'type': 'array', 'items': TEXT}, 'words': TEXT}),
    FOLDERS_CHANGED: _object({}),
})

# The notes agents keep between sessions, as the person sees them (step 17, WP-375, `engine.notes`): of a `folder`, of a project a
# person made (`projectId`, WP-438), or for every folder with both null. `sessionThere`: whether the session a note was written in, if any, still exists.
NOTE_TEXT = {'type': 'string', 'minLength': 1}
DEFS.update({
    'Note': _object({'id': RULE_ID, 'words': TEXT, 'folder': {'oneOf': [{'type': 'null'}, FOLDER_PATH]}, 'projectId': NULL_ID,
                     'author': {'enum': ['person', 'agent']}, 'agent': NULL_TEXT, 'contextId': NULL_TEXT, 'runId': NULL_TEXT,
                     'sessionThere': FLAG, 'made': TIME, 'changed': TIME}),
    'notes/list#params': {**_object({}, {'folder': FOLDER_PATH, 'projectId': ID, 'everywhere': {'const': True}, 'query': TEXT}),
                          'not': {'anyOf': [{'required': ['folder', 'everywhere']}, {'required': ['folder', 'projectId']},
                                            {'required': ['projectId', 'everywhere']}]}},
    'notes/list#result': _object({'notes': {'type': 'array', 'items': _ref('Note')},
                                  'folders': {'type': 'array', 'items': _object({
                                      'folder': FOLDER_PATH, 'count': COUNT, 'granted': FLAG})},
                                  'projects': {'type': 'array', 'items': _object({
                                      'projectId': ID, 'name': NAME, 'archived': FLAG, 'count': COUNT})},
                                  'everywhere': COUNT}),
    'notes/add#params': {**_object({'words': TEXT}, {'folder': FOLDER_PATH, 'projectId': ID}),
                         'not': {'required': ['folder', 'projectId']}},
    'notes/add#result': _object({'note': _ref('Note')}),
    # Another place: a `folder`, null for everywhere, or a project, one of the two.
    'notes/change#params': {**_object({'id': RULE_ID, 'before': NOTE_TEXT},
                                      {'words': TEXT, 'folder': {'oneOf': [{'type': 'null'}, FOLDER_PATH]}, 'projectId': ID}),
                            'not': {'required': ['folder', 'projectId']}},
    'notes/change#result': _object({'changed': FLAG, 'note': {'oneOf': [{'type': 'null'}, _ref('Note')]}}),
    'notes/forget#params': _object({'id': RULE_ID, 'before': NOTE_TEXT}),
    'notes/forget#result': _object({'forgotten': FLAG}),
    # `shown`: the notes the person was shown, of which those alone go that still read so.
    'notes/forgetAll#params': {'oneOf': [_object(place, {'shown': {'type': 'array', 'items': _object({
        'id': RULE_ID, 'before': NOTE_TEXT})}}) for place in (
            {'folder': FOLDER_PATH}, {'projectId': ID}, {'everywhere': {'const': True}}, {'all': {'const': True}})]},
    'notes/forgetAll#result': _object({'forgotten': COUNT}),
    NOTES_CHANGED: _object({}),
})

# Importing the settings file (step 9, WP-228, `settings_changes`, `engine.settings_import`). `filename` is the file's
# name alone, recorded as what set or added each thing (`set_ref`, `added_ref`), never opened. `applied`: the settings
# set at once, as the file has them. A change that waits: its `id` (its place in the file, `hosts[2]`), its `kind`,
# `action` (`add` or `change`), what it `named`, how it is `now` (null for an add) and what it `becomes`, in the
# file's own fields and forms (a secret only as `{"secret": true}`), for a change only the fields that differ;
# whether it is `importable` here and, if not, the `reason`; `notes` a person should read; what it `needs` that is not
# here (`inFile`: the file adds it, if that change is accepted too). A server's `isEnabled` is only ever true `now` and
# false as it `becomes`: an import switches a server it changes off, and never on. A folder is named by its real path
# here. The kinds in the order a confirmation applies
# them (`settings_changes.KINDS`, written out: the window's process loads this module; a test holds the two together).
IMPORT_KINDS = ('host', 'server', 'folder', 'setting', 'rule', 'allowedModels', 'role')
# A file's name: no `/`, and none of the controls that would break a line or turn the text around where it is shown
# (C0, DEL, C1, the line and paragraph separators, the bidirectional marks, embeddings, overrides and isolates).
NOT_IN_A_NAME = ((0x00, 0x1f), (0x7f, 0x9f), (0x2028, 0x2029), (0x202a, 0x202e), (0x2066, 0x2069), (0x200e, 0x200f),
                 (0x061c, 0x061c))
IMPORT_FILE = {'type': 'string', 'minLength': 1, 'maxLength': 255,
               'pattern': '^[^/' + ''.join(f'{chr(92)}u{low:04x}-{chr(92)}u{high:04x}' for low, high in NOT_IN_A_NAME)
               + ']+$'}
SETTING_PROFILE = {'enum': ['', 'tab', 'cli', 'mcp', 'agent']}
HOST_NAMED = _object({'name': NAME, 'provider': NAME})
# What a change names, and the fields its `now` and `becomes` may hold, by kind.
IMPORT_NAMED = {
    'host': HOST_NAMED, 'server': _object({'name': NAME}), 'folder': _object({'path': FOLDER_PATH}),
    'setting': _object({'key': ID, 'profile': SETTING_PROFILE}),
    'rule': _object({'kind': {'enum': list(RULE_KINDS)}, 'profile': {'enum': list(RULE_PROFILES)}},
                    {'tool': NAME, 'host': {'oneOf': [{'type': 'null'}, HOST_NAMED]}, 'model': NULL_TEXT,
                     'server': NAME, 'prefix': {'type': 'array', 'items': NAME, 'minItems': 1}, 'site': NAME}),
    'allowedModels': _object({'profile': PROFILE}),
    'role': _object({'name': NAME, 'kind': {'enum': list(ALL_ROLE_KINDS)}})}
IMPORT_FIELDS = {
    'host': ('name', 'shortName', 'provider', 'url', 'isDefault', 'paid', 'refusalFallback', 'cacheHour',
             'keepNothing', 'noTraining', 'region', 'maxInputPrice', 'maxOutputPrice'),
    'server': ('name', 'transport', *SERVER_FIELDS, 'environment', 'headers', 'clientSecret'),
    'folder': ('path', *FOLDER_GIVEN),
    'setting': ('value',),
    'rule': ('kind', 'effect', 'profile', 'tool', 'host', 'model', 'server', 'prefix', 'site'),
    'allowedModels': ('models',),
    'role': ('binding',)}
IMPORT_NEEDS = {'type': 'array', 'items': {'oneOf': [_object({'host': HOST_NAMED, 'inFile': FLAG}),
                                                     _object({'server': NAME, 'inFile': FLAG})]}}


def _import_change(kind: str) -> dict:
    shape = {'type': 'object', 'propertyNames': {'enum': list(IMPORT_FIELDS[kind])}}
    return _object({'id': ID, 'kind': {'const': kind}, 'action': {'enum': ['add', 'change']},
                    'named': IMPORT_NAMED[kind], 'now': {'oneOf': [{'type': 'null'}, shape]}, 'becomes': shape,
                    'importable': FLAG},
                   {'reason': TEXT, 'notes': {'type': 'array', 'items': TEXT}, 'needs': IMPORT_NEEDS})


DEFS.update({
    'ImportChange': {'oneOf': [_import_change(kind) for kind in IMPORT_KINDS]},
    'ImportApplied': _object({'key': ID, 'profile': SETTING_PROFILE, 'value': {}}),
    'settings/import#params': _object({'artifactId': ID, 'filename': IMPORT_FILE}),
    'settings/import#result': _object({'applied': {'type': 'array', 'items': _ref('ImportApplied')},
                                       'waiting': {'type': 'array', 'items': _ref('ImportChange')},
                                       'importId': {'type': ['string', 'null'], 'minLength': 1}}),
    # The imports that wait, each as `settings/import` answered it, its changes worked out against the stores now.
    'settings/imports#params': _object({}),
    'settings/imports#result': _object({'imports': {'type': 'array', 'items': _object(
        {'importId': ID, 'filename': IMPORT_FILE, 'at': TIME,
         'applied': {'type': 'array', 'items': _ref('ImportApplied')},
         'waiting': {'type': 'array', 'items': _ref('ImportChange'), 'minItems': 1}})}}),
    # `accept`: the changes to apply, by id, each one the import waits on; none dismisses it. `unchanged`: those that
    # were no change by then; `refused`: each with why, in words.
    'settings/confirmImport#params': _object({'importId': ID, 'accept': {'type': 'array', 'items': ID,
                                                                         'uniqueItems': True}}),
    'settings/confirmImport#result': _object({'applied': {'type': 'array', 'items': ID},
                                              'refused': {'type': 'array', 'items': _object({'id': ID,
                                                                                             'reason': TEXT})},
                                              'unchanged': {'type': 'array', 'items': ID}}),
    IMPORT_WAITING: _object({'importId': ID, 'filename': IMPORT_FILE, 'waiting': {'type': 'integer', 'minimum': 1}}),
})

# What the file tools changed (`engine.changes`): a change as a record shows it, with what its file holds now, and
# what putting back did. `id` names one change; `runId` all of a run's; `contextId` a session's.
CHANGE_NAMED = _object({'id': ID, 'path': FOLDER_PATH})
CHANGE_IDS = {'type': 'array', 'items': ID, 'maxItems': 10000}
DEFS.update({
    'FileChange': _object({'id': ID, 'runId': ID, 'toolCallId': NULL_TEXT, 'path': FOLDER_PATH, 'at': TIME,
                           'created': FLAG, 'reverted': FLAG, 'canRevert': FLAG, 'changedSince': FLAG}),
    'changes/list#params': {'oneOf': [_object({'runId': ID}), _object({'contextId': ID})]},
    'changes/list#result': _object({'changes': {'type': 'array', 'items': _ref('FileChange')}}),
    # What the changes of a run, or of a session, not put back come to, a file at a time: from what it held before the
    # first of them to what the last wrote. `path`: that file's entry alone, and nothing of `outside`. `reverted`: how
    # many files have every change put back, which are not in `files`. A file's `diff` is absent where `notCompared` says
    # why, and its `added` and `removed` where they were not counted.
    'changes/diff#params': {'oneOf': [_object({'runId': ID}, {'path': FOLDER_PATH}),
                                      _object({'contextId': ID}, {'path': FOLDER_PATH})]},
    'ChangedFile': _object({'path': FOLDER_PATH, 'state': {'enum': ['made', 'changed']},
                            'agents': {'type': 'array', 'items': TEXT},
                            'changes': _object({'calls': COUNT, 'ids': {'type': 'array', 'items': ID}}),
                            'changedSince': FLAG},
                           {'added': COUNT, 'removed': COUNT, 'gone': {'const': True}, 'lost': {'const': True},
                            'diff': TEXT, 'notCompared': {'enum': list(NOT_COMPARED)}}),
    # What commands, git or something else changed in the run's repository: `paths`, and `more` past the most kept, said
    # in `words`; `unread`: the repository could not be read, or not in time; `followed` false: a command ran where
    # there is no repository to tell by. A session's may have all three, of different runs.
    # `changedBy`: of `paths`, those a file tool of another run changed while the run worked, with its session and run: not
    # that it alone did. Of any other, nothing is known of who changed it.
    'OutsideChanges': _object({}, {'paths': {'type': 'array', 'items': FOLDER_PATH}, 'more': COUNT, 'words': TEXT,
                                   'changedBy': {'type': 'array', 'items': _object({'path': FOLDER_PATH, 'contextId': ID,
                                                                                    'runId': ID})},
                                   'unread': {'const': True}, 'followed': {'const': False}}),
    'changes/diff#result': _object({'files': {'type': 'array', 'items': _ref('ChangedFile')},
                                    'totals': _object({'files': COUNT, 'added': COUNT, 'removed': COUNT}),
                                    'reverted': COUNT}, {'outside': _ref('OutsideChanges')}),
    CHANGES_REVERTED: _object({'contextId': ID, 'runId': ID,
                               'paths': {'type': 'array', 'items': FOLDER_PATH, 'minItems': 1}}),
    # `force`: put back over every file changed since; `forced`: over those of these changes alone, which a person was
    # shown as changed since (any other found changed since is answered so again, and nothing put back). `path`: the
    # changes of that file alone. `dryRun`: nothing is put back, and `reverted` names what would be.
    'changes/revert#params': {'oneOf': [
        _object({'id': ID}, {'force': FLAG, 'forced': CHANGE_IDS, 'dryRun': FLAG}),
        _object({'runId': ID}, {'path': FOLDER_PATH, 'force': FLAG, 'forced': CHANGE_IDS, 'dryRun': FLAG}),
        _object({'contextId': ID}, {'path': FOLDER_PATH, 'force': FLAG, 'forced': CHANGE_IDS, 'dryRun': FLAG})]},
    'changes/revert#result': _object({
        'reverted': {'type': 'array', 'items': ID},
        'changedSince': {'type': 'array', 'items': CHANGE_NAMED},
        'refused': {'type': 'array', 'items': _object({'id': ID, 'path': FOLDER_PATH,
                                                       'reason': {'enum': list(CHANGE_REASONS)}})}}),
})

# Tureen's tools (`engine.tools`), in MCP's shape: what a `tool` run may call. A tool's risk class is not here. With
# `contextId`, an agent session's tools switched on (its settings', else the default); a session of another kind has
# every tool.
DEFS.update({
    'McpTool': _object({'name': NAME, 'title': TEXT, 'description': TEXT, 'inputSchema': {'type': 'object'}},
                       {'outputSchema': {'type': 'object'},
                        'annotations': _object({}, {'readOnlyHint': {'type': 'boolean'}}),
                        'outside': _object({'serverId': ID, 'server': TEXT, 'tool': TEXT, 'readOnly': FLAG,
                                            'chat': CHAT_USE})}),
    'tools/list#params': _object({}, {'contextId': ID, 'preset': ID, 'clients': FLAG}),
    'tools/list#result': _object({'tools': {'type': 'array', 'items': _ref('McpTool')}}),
})

# The store itself (`engine.upkeep`): what an upgrade owes the user, and a write that failed.
BACKUP = _object({'backupPath': {'type': ['string', 'null']}})
DEFS.update({
    'notices/get#params': _object({}),
    'notices/get#result': _object({}, {'removedSessions': BACKUP, 'upgraded': BACKUP,
                                       'storageFailed': _object({'message': TEXT})}),
    'notices/settle#params': _object({}, {'notice': {'enum': ['removedSessions', 'upgraded']}}),
    'notices/settle#result': _object({}),
    'storage/retry#params': _object({}),
    'storage/retry#result': _object({'retried': FLAG, 'written': FLAG}, {'message': TEXT}),
    'plans/ending#params': _object({}),
    'plans/ending#result': _object({'taskIds': {'type': 'array', 'items': ID}}),
    'plans/prepare#params': {'oneOf': [
        _object({'action': {'const': 'listen'}}),
        _object({'action': {'const': 'list'}, 'hostId': ID}, {'refresh': FLAG, 'generation': COUNT}),
        _object({'action': {'const': 'test'}, 'hostId': ID}, {'generation': COUNT}),
        _object({'action': {'const': 'get'}, 'hostId': ID, 'model': ID})]},
    'plans/prepare#result': {'oneOf': [_object({}), _object({'operationId': ID, 'hostId': ID, 'generation': COUNT,
                                     'action': {'enum': ['list', 'get', 'test']}}, {'model': ID})]},
    PLAN_ASK: _object({'operationId': ID, 'hostId': ID, 'generation': COUNT, 'taskId': ID, 'model': ID,
                       'action': PLAN_ACTION},
                      {'command': FLAG, 'hostName': TEXT}),
    PLAN_USE: _object({'taskId': ID, 'hostId': ID, 'generation': COUNT, 'model': ID, 'action': PLAN_ACTION}),
    'plans/answer#params': _object({'operationId': ID, 'decision': {'enum': ['allow', 'decline']}},
                                    {'afterClose': FLAG}),
    'plans/answer#result': {'oneOf': [_object({}), DEFS['models/list#result'], DEFS['models/get#result'],
                                      DEFS['hosts/test#result']]},
    STORAGE_FAILED: _object({'message': TEXT}),
    # An agent's message to the person (`engine.messages`, WP-372), and what the window that heard it did with it: `sent`,
    # `inView` (the person is looking at the session, so nothing was sent), or `none` (it has no way to send one).
    MESSAGE: _object({'noticeId': ID, 'title': TEXT, 'body': TEXT, 'contextId': ID}),
    'notices/answer#params': _object({'noticeId': ID, 'outcome': {'enum': ['sent', 'inView', 'none']}}),
    'notices/answer#result': _object({'taken': FLAG}),
})

# Diagrams (`engine.diagrams`, WP-395): a Mermaid source drawn in the colours of a scheme, or with `check` only checked, which
# gives neither picture nor text form. A faulty one is a result, `error`: `syntax` is Mermaid's own; `message` and `hint` are
# English, for a model. The names are `diagrams.settings`' and `diagrams.renderer`'s, which the window does not load.
DIAGRAM_SCHEMES = ('light', 'dark')
DIAGRAM_REASONS = ('syntax', 'unsupported', 'limit', 'timeout', 'failed', 'unavailable')
DIAGRAM_SAID = {'title': TEXT, 'description': TEXT}
DIAGRAM_SIZE = {'type': ID, 'width': {'type': 'number'}, 'height': {'type': 'number'}}
DEFS.update({
    'diagrams/draw#params': _object({'source': TEXT, 'scheme': {'enum': list(DIAGRAM_SCHEMES)}}, {'check': FLAG}),
    'diagrams/draw#result': {'oneOf': [
        _object({**DIAGRAM_SIZE, 'svg': ID}, {**DIAGRAM_SAID, 'text': TEXT}), _object(DIAGRAM_SIZE, DIAGRAM_SAID),
        _object({'error': _object({'reason': {'enum': list(DIAGRAM_REASONS)}, 'message': TEXT},
                                  {'line': {'type': 'integer', 'minimum': 1}, 'column': {'type': 'integer', 'minimum': 1},
                                   'hint': TEXT})})]},
})

# What a run came to, by names and numbers alone (`engine.outline`, WP-402). `ending` is read by `run_words.state_words`; a
# sub-agent has `parent`, the one that started it, where that is not the first agent, `by`, the tool that did, and the name of its
# `recipe` where it runs one.
RUN_ENDING = _object({'state': ID, 'figures': _object({}, {name: {'const': True} for name in (
    'unanswered', 'limit', 'stuck', 'contextFull')})}, {'code': TEXT})
RUN_TOOLS = {'type': 'array', 'items': _object({'name': TEXT, 'count': {'type': 'integer', 'minimum': 1}, 'failed': COUNT})}
DEFS.update({
    'runs/outline#params': _object({'taskId': ID}),
    'runs/outline#result': _object({'ended': FLAG, 'ending': RUN_ENDING, 'tools': RUN_TOOLS, 'agents': {
        'type': 'array', 'items': _object({'id': ID, 'name': TEXT, 'ending': RUN_ENDING, 'tools': RUN_TOOLS},
                                          {'parent': ID, 'by': TEXT, 'recipe': TEXT})}}, {'name': TEXT}),
})

# What instructions a run was sent, and what the next would be (step 23, WP-444): parts of `run_instructions.KINDS`, each with its
# text whole and the tokens it is reckoned to take. `asksFirst`: a run asks before it reads what the part is made of: the project's file,
# whose text is not here, or its skills, which are not in the list.
_SENT = {'runId': ID, 'number': {'type': 'integer', 'minimum': 1}, 'at': TIME, 'phase': {'enum': list(run_instructions.PHASES)},
         'model': TEXT, 'host': TEXT}
# The note of a project's plan a run was or would be given (WP-467, `instructions._plan`): its `text` and about how many tokens that takes, whether it is in short or there is no room
# for it, that it goes on from earlier ones, that the conversation is compacted first to make room for it, how the plan was to be sent and was, the sections for every agent that were given and named, and what takes the room, null for what is not known.
_PLAN_TOLD = _object({'planId': ID, 'number': PLAN_NUMBER, 'version': {'oneOf': [{'type': 'null'}, PLAN_NUMBER]}, 'sent': PLAN_SENT, 'sentAs': PLAN_SENT, 'text': TEXT, 'tokens': COUNT,
                      'short': FLAG, 'none': FLAG, 'goesOn': FLAG, 'compacts': FLAG,
                      'everyAgent': _object({'given': {'type': 'array', 'items': TEXT}, 'named': {'type': 'array', 'items': TEXT}, 'more': COUNT}),
                      'room': _object({name: {'oneOf': [{'type': 'null'}, COUNT]} for name in (
                          'context', 'instructions', 'tools', 'conversation', 'notes', 'ownPlan', 'message', 'output', 'result')})})
_PARTS = {'type': 'array', 'items': _object({'kind': {'enum': list(run_instructions.KINDS)}, 'text': TEXT, 'tokens': COUNT},
                                            {'asksFirst': FLAG})}
DEFS.update({
    # `runId` and `number`, both or neither, name an earlier one.
    'runs/instructions#params': {'oneOf': [_object({'contextId': ID}), _object({
        'contextId': ID, 'runId': ID, 'number': _SENT['number']})]},
    'runs/instructions#result': {'oneOf': [
        _object({**_SENT, 'parts': _PARTS, 'earlier': {'type': 'array', 'items': _object(_SENT)}}, {'plan': _PLAN_TOLD}),
        # The last request's could not be kept, sent for the turn `turn` of its run (WP-448).
        _object({'earlier': {'type': 'array', 'items': _object(_SENT)}, 'failed': _object({
            'turn': {'type': 'integer', 'minimum': 1}, **{key: _SENT[key] for key in ('runId', 'at', 'phase', 'model', 'host')}})}),
        # Nothing was sent yet, or by a run from before they were kept (`kept` false).
        _object({'earlier': {'type': 'array', 'items': _object(_SENT)}}, {'runId': ID, 'kept': {'const': False}})]},
    # The params are those of the `SendMessage` that would start the run, checked as that call's are; `works`, the plan a tab with no session works on, as it says it in a draft.
    'runs/instructionsPreview#params': _object({'message': {'type': 'object'}, 'metadata': {'type': 'object'}},
                                               {'configuration': {'type': 'object'}, 'ask': {'type': 'boolean'},
                                                'works': _object({'planId': ID, 'planSent': PLAN_SENT, 'planWork': DRAFT_WORK})}),
    'runs/instructionsPreview#result': {'oneOf': [
        _object({'phase': _SENT['phase'], 'model': TEXT, 'host': TEXT, 'parts': _PARTS},
                {'asks': TEXT, 'unknown': {'const': True}, 'plan': _PLAN_TOLD}), _object({'refused': TEXT})]},
})

# The daemon's own call, served by the daemon and not the engine (`daemon.Daemon`): an older daemon asked by a window
# or a command of a later version to exit (`attach.EXIT`), with the notice it gives every connection as it goes. Fixed
# for every release to come: a field may be added, which a daemon of today passes over, and none taken away or given
# another meaning.
VERSION_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 64}
DEFS.update({
    # `build`: the asker's stamp (`attach.BUILD`), for a daemon of its own version. Any text of a stamp's bounds, so that
    # a later version's is granted whatever form its stamp has.
    'daemon/exit#params': {**_object({'version': VERSION_TEXT, 'reason': {'enum': ['update']}},
                                     {'build': {'type': 'string', 'minLength': 1, 'maxLength': 128}}),
                           'additionalProperties': True},
    'daemon/exit#result': _object({'exiting': {'const': True}, 'version': TEXT, 'working': COUNT}),
    # The data of its refusal (-32004): not later; or, to a command (step 3), what is in use.
    'daemon/exit#refused': {**_object({'reason': {'enum': ['notLater', 'inUse']}, 'version': TEXT}, {
        'held': {'type': 'array', 'minItems': 1, 'uniqueItems': True,
                 'items': {'enum': ['clients', 'working', 'waiting', 'jobs']}},
        'clients': {'type': 'object', 'additionalProperties': {'type': 'integer', 'minimum': 1}}}),
        'additionalProperties': True},
    'notifications/daemon/exiting': _object({'reason': {'enum': ['update']}, 'version': TEXT}),
})
# The daemon's own too (`daemon.Daemon.http_state`, `attach.HTTP`): how its MCP over HTTP is (`mcp.http.STATES`), on
# which port, and why it could not be opened; told to every connection as it changes (`attach.HTTP_CHANGED`). Its token
# (`attach.HTTP_TOKEN`, `NEW_HTTP_TOKEN`), the window's alone: the one held, or none, and what the keyring was found to
# be; a new one made. No pattern nor length is checked of a token, so that no fault would name it.
HTTP_STATE = _object({'state': {'enum': ['off', 'unused', 'noToken', 'keyringLocked', 'noKeyring', 'open', 'portInUse',
                                         'failed']},
                      'port': {'type': ['integer', 'null'], 'minimum': 1, 'maximum': 65535}},
                     {'message': TEXT})
DEFS.update({
    'daemon/http#params': _object({}),
    'daemon/http#result': HTTP_STATE,
    'notifications/daemon/http': HTTP_STATE,
    'daemon/httpToken#params': _object({}),
    'daemon/httpToken#result': _object({'token': {'type': ['string', 'null']}, 'keyring': {'enum': list(KEYRING)}}),
    'daemon/newHttpToken#params': _object({}),
    'daemon/newHttpToken#result': _object({'token': {'type': 'string'}}),
})

# Each call, its name on the engine and its class; the engine's own `sessions/get` is here since its record is.
CALLS = {
    'sessions/get': 'get_session', 'sessions/overview': 'sessions_overview', 'sessions/list': 'list_sessions',
    'sessions/search': 'search_sessions', 'sessions/update': 'update_session',
    'sessions/seen': 'session_seen', 'sessions/attention': 'sessions_attention', 'sessions/moveEffects': 'move_effects',
    'sessions/deleteAll': 'delete_all_sessions', 'sessions/export': 'export_session',
    'sessions/context': 'session_context', 'sessions/plan': 'session_plan',
    'sessions/planDocument': 'session_plan_document', 'sessions/diagrams': 'session_diagrams',
    'sessions/diagram': 'session_diagram', 'runs/outline': 'run_outline',
    'runs/instructions': 'run_instructions', 'runs/instructionsPreview': 'instructions_preview',
    'sessions/clearPlanDocument': 'clear_plan_document', 'sessions/restorePlanDocument': 'restore_plan_document',
    'sessions/compact': 'compact_session',
    'sessions/undoCompact': 'undo_compact', 'sessions/countTokens': 'count_tokens', 'drafts/list': 'list_drafts', 'drafts/get': 'get_draft',
    'drafts/save': 'save_draft', 'drafts/delete': 'delete_draft', 'artifacts/read': 'read_artifact',
    'artifacts/write': 'write_artifact',
    'hosts/status': 'host_status',
    'hosts/signIn': 'sign_in_host',
    'hosts/finishSignIn': 'finish_host_sign_in',
    'hosts/giveUpSignIn': 'give_up_host_sign_in',
    'hosts/signOut': 'sign_out_host',
    'hosts/reviewUsage': 'review_host_usage', 'hosts/planUse': 'set_plan_use',
    'plans/prepare': 'prepare_plan', 'plans/answer': 'answer_plan', 'plans/ending': 'ending_plans',
    'hosts/list': 'list_hosts', 'hosts/get': 'get_host', 'hosts/address': 'host_address', 'hosts/test': 'test_host',
    'hosts/account': 'host_account', 'hosts/add': 'add_host',
    'hosts/update': 'update_host', 'hosts/delete': 'delete_host',
    'models/list': 'list_models', 'models/get': 'get_model', 'models/resolve': 'resolve_model',
    'models/running': 'running_models',
    'models/load': 'load_model', 'models/unload': 'unload_model', 'models/pull': 'pull_model', 'models/delete': 'delete_model',
    'jobs/list': 'list_jobs', 'jobs/get': 'get_job', 'jobs/cancel': 'cancel_job',
    'settings/get': 'get_settings', 'settings/set': 'set_setting', 'settings/clear': 'clear_setting',
    'settings/export': 'export_settings', 'settings/import': 'import_settings',
    'settings/imports': 'waiting_imports', 'settings/confirmImport': 'confirm_import',
    'modelSettings/get': 'get_model_settings', 'modelSettings/set': 'set_model_settings',
    'collections/list': 'list_collections', 'collections/get': 'get_collection',
    'collections/create': 'create_collection', 'collections/update': 'update_collection',
    'collections/build': 'build_collection', 'collections/remove': 'remove_from_collection',
    'collections/delete': 'delete_collection', 'collections/search': 'search_collections',
    'collections/check': 'check_sources', 'collections/cancelSearch': 'cancel_search',
    'documents/list': 'list_documents', 'documents/get': 'get_document', 'documents/update': 'update_document',
    'documents/delete': 'delete_document', 'documents/media': 'document_media',
    'documents/extract': 'extract_document', 'documents/fetch': 'fetch_document', 'documents/preview': 'read_preview',
    'documents/import': 'import_document', 'documents/saveWeb': 'save_web_document',
    'documents/discard': 'discard_preview',
    'indexes/list': 'list_indexes', 'indexes/create': 'create_index', 'indexes/build': 'build_index',
    'indexes/delete': 'delete_index', 'indexes/chunks': 'list_chunks', 'indexes/chunkIds': 'chunk_ids',
    'indexes/vector': 'read_vector', 'indexes/check': 'check_indexes',
    'rules/list': 'list_rules', 'rules/delete': 'delete_rule', 'rules/addNever': 'add_never', 'tools/list': 'list_tools',
    'roles/list': 'list_roles', 'roles/set': 'set_role', 'roles/clear': 'clear_role',
    'allowedModels/list': 'list_allowed_models', 'allowedModels/set': 'set_allowed_models',
    'recipes/list': 'list_recipes', 'recipes/get': 'get_recipe', 'recipes/check': 'check_recipe',
    'recipes/put': 'put_recipe', 'recipes/delete': 'delete_recipe', 'recipes/import': 'import_recipe',
    'agents/list': 'list_agents', 'agents/get': 'get_agent', 'agents/put': 'put_agent',
    'agents/delete': 'delete_agent', 'agents/import': 'import_agent',
    'agents/forClients': 'agents_for_clients',
    'projects/list': 'list_projects', 'projects/get': 'get_project', 'projects/put': 'put_project',
    'projects/delete': 'delete_project', 'projects/usedFolders': 'used_folders', 'projects/fromFolders': 'projects_from_folders',
    'projects/overview': 'project_overview', 'projects/repository': 'project_repository',
    'projectPlans/list': 'list_project_plans', 'projectPlans/get': 'get_project_plan', 'projectPlans/put': 'put_project_plan',
    'projectPlans/delete': 'delete_project_plan', 'projectPlans/version': 'project_plan_version', 'projectPlans/write': 'write_plan_version',
    'projectPlans/restore': 'restore_plan_version', 'projectPlans/approve': 'approve_plan_version', 'projectPlans/takeBack': 'take_back_plan_version',
    'projectPlans/changeTasks': 'change_plan_tasks', 'projectPlans/copySession': 'copy_session_plan',
    'projectPlans/text': 'project_plan_text', 'projectPlans/keepText': 'keep_plan_text', 'projectPlans/changeComments': 'change_plan_comments',
    'projectPlans/sendComments': 'send_plan_comments',
    'projectDiagrams/list': 'list_project_diagrams', 'projectDiagrams/get': 'get_project_diagram', 'projectDiagrams/remove': 'remove_project_diagram',
    'skills/list': 'list_skills', 'skills/get': 'get_skill', 'skills/update': 'update_skill',
    'skills/remove': 'remove_skill', 'skills/unpack': 'unpack_skills', 'skills/fetch': 'fetch_skills',
    'skills/check': 'check_skills', 'skills/preview': 'preview_skill',
    'skills/install': 'install_skills', 'skills/discard': 'discard_skills',
    'skillsmp/status': 'skillsmp_status', 'skillsmp/setToken': 'set_skillsmp_token', 'skillsmp/search': 'search_skillsmp',
    'servers/list': 'list_servers', 'servers/get': 'get_server', 'servers/add': 'add_server',
    'servers/update': 'update_server', 'servers/remove': 'remove_server', 'servers/test': 'test_server',
    'servers/accept': 'accept_server_tools', 'servers/setTool': 'set_server_tool',
    'servers/trustTool': 'trust_server_tool', 'servers/log': 'server_log',
    'servers/resources': 'list_server_resources', 'servers/readResource': 'read_server_resource',
    'servers/prompts': 'list_server_prompts', 'servers/getPrompt': 'get_server_prompt',
    'servers/completePrompt': 'complete_server_prompt',
    'servers/signIn': 'sign_in_server', 'servers/giveUpSignIn': 'give_up_sign_in', 'servers/signOut': 'sign_out_server',
    'folders/list': 'list_folders', 'folders/add': 'add_folder', 'folders/update': 'update_folder',
    'folders/remove': 'remove_folder', 'folders/workers': 'folder_workers', 'workspace/files': 'workspace_files', 'workspace/export': 'export_workspace',
    'changes/list': 'list_changes', 'changes/diff': 'diff_changes', 'changes/revert': 'revert_changes',
    'notes/list': 'list_notes', 'notes/add': 'add_note', 'notes/change': 'change_note', 'notes/forget': 'forget_note',
    'notes/forgetAll': 'forget_all_notes',
    'diagrams/draw': 'draw_diagram',
    'notices/get': 'get_notices', 'notices/settle': 'settle_notices', 'notices/answer': 'answer_notice',
    'storage/retry': 'retry_storage'}
# The calls that carry a key or a secret value inwards, and those of a sign-in: a refusal of their params never quotes what
# was sent.
SECRET = {'hosts/status', 'hosts/signIn', 'hosts/finishSignIn',
          'hosts/giveUpSignIn', 'hosts/signOut', 'hosts/reviewUsage', 'hosts/planUse',
          'plans/prepare', 'plans/answer', 'hosts/test', 'hosts/add', 'hosts/update', 'servers/add', 'servers/update', 'servers/test', 'servers/signIn',
          'servers/giveUpSignIn', 'servers/signOut', 'folders/add', 'folders/update', 'skillsmp/setToken'}


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    if name not in DEFS:
        raise KeyError(name)
    return Draft202012Validator({'$defs': DEFS, **DEFS[name]})  # its own references are to the records


def violation(name: str, value: Any) -> Optional[tuple]:
    """(message, path) of the first fault of `value` against the schema `name`, or None."""
    fault = best_match(validator(name).iter_errors(value))
    if fault is None:
        return None
    path = tuple(fault.absolute_path)
    return f"{'/'.join(str(step) for step in path) or '(top)'}: {fault.message}", path


def params(method: str, value: Any) -> dict:
    """The params of `method`, checked: InvalidParamsError naming the first fault and its path. A call that may
    carry a key (`SECRET`) is refused naming only the path and the rule broken, never a value sent."""
    if method in SECRET:
        fault = best_match(validator(method + '#params').iter_errors(value))
        if fault is not None:
            path = tuple(fault.absolute_path)
            raise invalid(f"{'/'.join(str(step) for step in path) or '(top)'}: does not hold to {fault.validator}",
                          path or None)
        return value
    found = violation(method + '#params', value)
    if found is not None:
        raise invalid(found[0], found[1] or None)
    return value


def result(method: str, value: Any) -> Any:
    """A result checked against its schema: a fault is the engine's own, an AssertionError."""
    found = violation(method + '#result', value)
    assert found is None, f'{method} gave {found[0]}'
    return value


# Cursors: what a list's next page begins after, opaque to a client.

def cursor(*place) -> str:
    return base64.urlsafe_b64encode(json.dumps(place, separators=(',', ':')).encode()).decode('ascii')


def read_cursor(text: Optional[str], shape: tuple) -> Optional[tuple]:
    """The place a cursor names, its parts of the types `shape` gives; InvalidParamsError for one not made here."""
    if text is None:
        return None
    try:
        place = json.loads(base64.urlsafe_b64decode(text.encode('ascii')))
    except (ValueError, binascii.Error, UnicodeError):
        place = None
    if (not isinstance(place, list) or len(place) != len(shape)
            or not all(isinstance(part, kind) and not isinstance(part, bool) for part, kind in zip(place, shape))):
        raise invalid('cursor: not one this listing gave', ('cursor',))
    return tuple(place)


def page(rows: list, limit: int, place) -> tuple:
    """(the page, the next cursor or None) of rows read with one more than `limit`; `place(row)` is where a row is."""
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    return rows, cursor(*place(rows[-1]))


def seconds(text: str) -> float:
    """A record's time (RFC 3339) as seconds since the epoch, for a view to show in local time."""
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


# Records.

def session(row: Optional[dict]) -> Optional[dict]:
    """A session's record from its row."""
    if row is None:
        return None
    settings = row['settings'] if isinstance(row['settings'], dict) else json.loads(row['settings'] or '{}')
    return {'contextId': row['id'], 'kind': row['kind'], 'title': row['title'], 'isPinned': bool(row['is_pinned']),
            'origin': row['origin'], 'settings': settings, 'createdAt': rec.timestamp(row['created_at']),
            'updatedAt': rec.timestamp(row['updated_at']), 'planApproval': plan_approval(row.get('plan_approval')),
            'projectId': row.get('project_id'), 'planId': row['plan_id'],
            'planSent': plan_sent(row), 'planWork': plan_work(row), 'state': row['state'],
            **({'ahead': row['ahead']} if row.get('ahead') is not None else {}),
            **({'nextWork': row['next_work']} if row.get('next_work') is not None else {}),
            **({'removedAt': rec.timestamp(row['removed_at'])} if row.get('removed_at') is not None else {})}


def plan_sent(row: dict) -> str:
    """How the project plan a session or a draft works on is sent, from its row: what was chosen of a plan deleted since is not said."""
    return row['plan_sent'] if row['plan_id'] else 'automatic'


def plan_work(row: dict) -> Optional[dict]:
    """What the work of a session or a draft on its project plan is for, from its row: `{for, task?, mayChangeFiles?, revision?}`, `mayChangeFiles` true for a
    review that may and else left out, the `revision` a draft's, that of the task as it was opened; None for one that works on none."""
    if not row['plan_id']:
        return None
    return {'for': row['plan_purpose'], **({'task': row['plan_task']} if row['plan_task'] is not None else {}),
            **({'mayChangeFiles': True} if row['plan_purpose'] == PLAN_PURPOSES[2] and row['plan_may_change'] else {}),
            **({'revision': row['plan_task_revision']} if row.get('plan_task_revision') is not None else {})}


def plan_approval(value: Any) -> Optional[dict]:
    """A session's approval of its plan as a record gives it (`{at, taskId, version?, diagrams?}`, WP-285, WP-401), from its row's column; None for
    none. Its text is not given here: `sessions/plan` gives it."""
    found = value
    if isinstance(found, str):  # the column's JSON, read here: the window loads this module, and no store
        try:
            found = json.loads(found)
        except ValueError:
            return None
    if not isinstance(found, dict) or not isinstance(found.get('at'), (int, float)) \
            or isinstance(found.get('at'), bool) or not isinstance(found.get('text'), str):
        return None
    task_id, version, diagrams = found.get('taskId'), found.get('version'), found.get('diagrams')
    shown = {name: number for name, number in diagrams.items() if type(number) is int and number > 0} \
        if isinstance(diagrams, dict) else {}
    return {'at': rec.timestamp(found['at']), 'taskId': task_id if isinstance(task_id, str) and task_id else None,
            **({'version': version} if type(version) is int and version > 0 else {}),
            **({'diagrams': shown} if shown else {})}


def plan_version(row: dict) -> dict:
    """A version of a session's plan document from its row (`RunStore.plan_document`), its text where the row has it."""
    made = {'version': row['version'], 'at': rec.timestamp(row['at']), 'taskId': row['run_id'], 'size': row['size'],
            'superseded': row['superseded']}
    return dict(made, text=row['text']) if 'text' in row else made


def diagram_version(row: dict) -> dict:
    """A version of a session's named diagram from its row (`diagram_store`), its source where the row has it."""
    made = {'name': row['name'], 'version': row['version'], 'at': rec.timestamp(row['at']), 'taskId': row['run_id'],
            'title': row['title'], 'size': row['size'], 'superseded': row['superseded']}
    if row['agent_id']:
        made['by'] = {'id': row['agent_id'], **({'name': row['agent_name']} if row['agent_name'] else {})}
    return dict(made, source=row['source']) if 'source' in row else made


def session_row(row: dict) -> dict:
    """A session as the overview lists it, with what a search found in it."""
    made = {'contextId': row['id'], 'kind': row['kind'], 'title': row['title'], 'isPinned': bool(row['is_pinned']),
            'updatedAt': rec.timestamp(row['updated_at']), 'projectId': row.get('project_id'), 'state': row['state']}
    if row.get('match_uid'):
        made['matchId'] = row['match_uid']
    if row.get('snippet'):
        made['snippet'] = row['snippet']
    return made


def attention_row(row: dict) -> dict:
    """A session that asks for a look or is under way (`sessions/attention`)."""
    return {'contextId': row['id'], 'title': row['title'], 'kind': row['kind'], 'origin': row['origin'],
            'state': row['state'], 'projectId': row['project_id'], 'taskId': row['task_id']}


def draft_row(row: dict) -> dict:
    """A draft as a list shows it; `projectId` is its own project, or for a session's draft the session's."""
    made = {'id': row['id'], 'mode': row['mode'], 'title': row['title'] or '',
            'updatedAt': rec.timestamp(row['updated_at']), 'projectId': row.get('project_id')}
    if row.get('chat_id'):
        made['contextId'] = row['chat_id']
    return made


def project_group(group: dict) -> dict:
    """A project's group in a sidebar (`history.project_groups`)."""
    return {'projectId': group['project_id'], 'sessions': [session_row(row) for row in group['rows']], 'more': group['more'],
            'waiting': group['waiting']}


def suggestion(row: dict) -> dict:
    return {'title': row['title'], 'kind': row['kind'], 'isPinned': bool(row['is_pinned']),
            'updatedAt': rec.timestamp(row['updated_at'])}


def hit(row: dict) -> dict:
    made = {'contextId': row['session_id'], 'kind': row['kind'], 'title': row['title'], 'snippet': row['snippet'] or '',
            'projectId': row['project_id']}
    if row['uid']:
        made['messageId'] = row['uid']
    if row['run_id']:
        made['taskId'] = row['run_id']
    return made


def context_message(message: dict) -> dict:
    """A message a chat's next turn is sent after, as an estimate reads it."""
    made = {'role': message['role'], 'content': message.get('content') or ''}
    thinking = message.get('thinking', message.get('thinking_content'))
    if thinking:
        made['thinking'] = thinking
    if message.get('tool_calls'):
        made['toolCalls'] = message['tool_calls']
    if message.get('images'):
        made['images'] = [str(image) for image in message['images']]
    if message.get('documents'):
        made['documents'] = [{'id': str(document['id']), 'pages': document.get('pages') or 0}
                             for document in message['documents']]
    if message.get('texts'):
        made['texts'] = [{'id': str(text['id']), 'tokens': text['tokens']} for text in message['texts']]
    return made


# What each kind of rule names, as its record gives it.
RULE_NAMES = {'tool': ('tool', 'host_id', 'model'), 'mcp_tool': ('tool', 'server_id'), 'command': ('prefix',),
              'site': ('tool', 'site')}
RULE_FIELDS = {'tool': 'tool', 'host_id': 'hostId', 'model': 'model', 'server_id': 'serverId', 'prefix': 'prefix',
               'site': 'site'}


def rule(row: dict) -> dict:
    """A rule's record from its row (`rule_store`)."""
    made = {'id': str(row['id']), 'kind': row['kind'], 'effect': row['effect'], 'profile': row['profile']}
    made.update({RULE_FIELDS[name]: row[name] for name in RULE_NAMES[row['kind']]})
    made.update({'addedBy': row['added_by'], 'addedRef': row['added_ref'], 'addedProfile': row['added_profile'],
                 'addedAt': rec.timestamp(row['added_at']),
                 'lastUsedAt': None if row['last_used_at'] is None else rec.timestamp(row['last_used_at']),
                 'projectId': row['project_id']})
    if row['folders'] is not None:
        made.update({'folders': row['folders'], 'holdsIn': row['holds_in']})
    return made


def capabilities(record: Capabilities) -> dict:
    """A `Capabilities` as JSON."""
    return {name: list(value) if isinstance(value, tuple) else value
            for name, value in dataclasses.asdict(record).items()}


def read_capabilities(value: dict) -> Capabilities:
    """A `Capabilities` from its JSON."""
    fields: dict = {name: tuple(found) if isinstance(found, list) else found for name, found in value.items()}
    return Capabilities(**fields)


class Part:
    """What the parts of `Engine` that make Tureen's own calls use of it (`sessions`, `drafts`, `artifacts`,
    `hosts`, `models`, `jobs`, `settings`, `rules`, `roles`, `recipes`, `agents`, `projects`, `project_plans`, `project_diagrams`, `skills`, `skillsmp`, `tools`)."""
    storage: Any
    context: Any
    run_store: Any
    diagram_store: Any
    settings_store: Any
    rule_store: Any
    recipe_store: Any
    agent_store: Any
    project_store: Any
    project_plan_store: Any
    project_task_store: Any
    project_diagram_store: Any
    project_text_store: Any
    project_comment_store: Any
    plan_work_store: Any
    instructions_store: Any
    skill_store: Any
    server_store: Any
    folder_store: Any
    containment: Any
    server_containment: Any
    change_store: Any
    artifact_store: Any
    host_store: Any
    connections: Any
    queue_limit: int
    _lock: Any
    _skills_lock: Any
    _ids: Any
    _stopped: bool
    _deleted: set
    _in: Callable[[Any], Any]
    _out: Callable[[Any], Any]
    _wrap: Callable[[Any], Any]
    _check_open: Callable[[], None]
    write: Callable[..., Any]
    delete_session: Callable[..., dict]
    _delete_session: Callable[..., bool]
    _delete_if: Callable[..., bool]
    kept: Callable[[str], None]
    _skills_not_on: Callable[[Any], dict]
    later: Callable[..., None]
    _exports: set
    _drop_export: Callable[[str], None]
    _changed: Callable[[str, dict], None]
    _needs_context: Callable[[], Any]
