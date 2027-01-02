"""Tureen's own calls on sessions, drafts and artifacts, in both forms of the engine (`engine_modes`): paging to the
end while others write, search and find in session, rename, pin and delete all, drafts and their revisions,
artifacts read and written in pieces up to the largest image the window takes, a missing and a damaged artifact,
the sessions' list_changed notice beside the tasks', and export equal to the pinned files. Over the socket only:
what a marked connection and a client that is no window are refused, and every message checked against the
calls' schemas."""
import base64
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_engine
import test_export_files as export_files
import walkthroughs as walks
from engine_kind import WAIT, until
from pdf_kit import TWO_PAGES, locked
from src.engine import own
from src.engine import sessions as sessions_module
from src.engine import records as rec
from src.engine.artifacts import read_whole, write_whole
from src.engine.calls import OWN_ACCESS, EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ArtifactDamagedError, ArtifactMissingError, ArtifactNotFoundError,
                               ClientNotPermittedError, DraftConflictError, EngineError, InvalidParamsError,
                               SessionNotFoundError, UnsupportedOperationError, UploadNotFoundError)
from src.engine.server import READ, WINDOW, Server
from src.export import export_json, export_markdown
from archive_kit import archive, skill
from host_kit import MemoryKeys
from skill_kit import write_skill
from test_socket import Checker
from tool_kit import kit_tools

# The largest image the window takes (widgets/chat_input.py), written and read back whole.
LARGEST_IMAGE = 50 * 1024 * 1024
PNG = export_files.PNG
# Calls with params any session may be given, for the access tables: each method's least valid params.
SOME = {
    'hosts/status': {'id': 'x'}, 'hosts/signIn': {'id': 'x', 'generation': 0, 'consent': False},
    'hosts/giveUpSignIn': {'id': 'x', 'attemptId': 'a'}, 'hosts/finishSignIn': {'id': 'x', 'attemptId': 'a'},
    'hosts/signOut': {'id': 'x', 'generation': 0}, 'hosts/reviewUsage': {'id': 'x', 'generation': 0},
    'hosts/planUse': {'id': 'x', 'generation': 0, 'ask': False}, 'plans/ending': {},
    'plans/prepare': {'hostId': 'x', 'action': 'list'}, 'plans/answer': {'operationId': 'x', 'decision': 'decline'},
    'sessions/get': {'contextId': 'x'}, 'sessions/overview': {}, 'sessions/list': {}, 'sessions/search': {'query': 'a'},
    'sessions/context': {'contextId': 'x'}, 'sessions/plan': {'contextId': 'x'},
    'sessions/planDocument': {'contextId': 'x'}, 'sessions/clearPlanDocument': {'contextId': 'x'},
    'sessions/restorePlanDocument': {'contextId': 'x', 'version': 1},
    'sessions/diagrams': {'contextId': 'x'}, 'sessions/diagram': {'contextId': 'x', 'name': 'flow'},
    'sessions/compact': {'contextId': 'x'},
    'sessions/undoCompact': {'contextId': 'x'}, 'sessions/countTokens': {'message': {}, 'metadata': {}},
    'sessions/export': {'contextId': 'x', 'format': 'json'},
    'sessions/update': {'contextId': 'x', 'title': 'T'}, 'sessions/deleteAll': {'kinds': ['image']},
    'drafts/list': {}, 'drafts/get': {'id': 'x'},
    'drafts/save': {'draft': {'id': 'x', 'mode': 'chat', 'revision': 1}}, 'drafts/delete': {'id': 'x'},
    'artifacts/read': {'artifactId': '00000000-0000-4000-8000-000000000000'}, 'artifacts/write': {'mediaType': 'image/png', 'data': ''},
    'hosts/list': {}, 'hosts/get': {'id': 'x'}, 'hosts/address': {'id': 'x'}, 'hosts/test': {'id': 'x'},
    'hosts/account': {'id': 'x'},
    'hosts/add': {'name': 'n', 'url': 'not a url', 'provider': 'ollama'}, 'hosts/update': {'id': 'x', 'name': 'n'},
    'hosts/delete': {'id': 'x'}, 'models/list': {'hostId': 'x', 'kind': 'chat'}, 'models/get': {'hostId': 'x', 'model': 'm'},
    'models/resolve': {'model': {'host': 'x', 'name': 'm'}}, 'models/running': {'hostId': 'x'}, 'models/unload': {'hostId': 'x', 'model': 'm'},
    'models/load': {'hostId': 'x', 'model': 'm'},
    'models/pull': {'hostId': 'x', 'model': 'm'}, 'models/delete': {'hostId': 'x', 'model': 'm'},
    'jobs/list': {}, 'jobs/get': {'id': 'x'}, 'jobs/cancel': {'id': 'x'}, 'settings/get': {'keys': ['limits.max_turns']},
    'settings/set': {'key': 'x', 'value': 1}, 'settings/clear': {'key': 'x'},
    # The settings file (`test_settings_file` reads it): a Read call, made by a marked connection too.
    'settings/export': {},
    # Importing it (`test_settings_import` makes them work): no artifact of this id, no import of that one.
    'settings/import': {'artifactId': '00000000-0000-4000-8000-000000000000', 'filename': 'tureen-settings.json'},
    'settings/imports': {}, 'settings/confirmImport': {'importId': 'x', 'accept': []},
    'runs/outline': {'taskId': 'none'},
    'runs/instructions': {'contextId': 'x'}, 'runs/instructionsPreview': {'message': {}, 'metadata': {}},
    'rules/list': {}, 'rules/delete': {'id': '999'}, 'rules/addNever': {'project': 'x', 'from': {'rule': '999'}}, 'tools/list': {}, 'diagrams/draw': {'source': 'pie', 'scheme': 'light'},
    # For every session, so the window's alone (`test_role_calls` has a session's own).
    'roles/list': {}, 'roles/set': {'name': 'writer', 'hostId': 'x', 'model': 'm'}, 'roles/clear': {'name': 'poet'},
    'allowedModels/list': {}, 'allowedModels/set': {'models': [{'hostId': 'x', 'model': None}]},
    # Recipes (`test_recipe_calls` makes them work): a document no check passes, stored by none.
    'recipes/list': {}, 'recipes/get': {'id': 'x'}, 'recipes/check': {'document': {}},
    'recipes/put': {'document': {}}, 'recipes/delete': {'id': 'x'}, 'recipes/import': {'document': {}},
    # Saved agents (`test_agent_calls` makes them work): a document no check passes, stored by none.
    'agents/list': {}, 'agents/get': {'id': 'x'}, 'agents/put': {'document': {}}, 'agents/delete': {'id': 'x'},
    'agents/import': {'document': {}},
    # What outside clients may start (`test_agent_allowance` makes it work).
    'agents/forClients': {},
    # Projects (`test_project_calls` makes them work): one with no name, and none of this id.
    'projects/list': {}, 'projects/get': {'id': 'x'}, 'projects/put': {}, 'projects/delete': {'id': 'x'},
    'projects/usedFolders': {}, 'sessions/seen': {'contextId': 'x'}, 'sessions/attention': {},
    'sessions/moveEffects': {'contextId': 'x', 'projectId': None}, 'projects/fromFolders': {'folders': [{'folder': '/nowhere', 'name': ''}]},
    'projects/overview': {'id': 'x'}, 'projects/repository': {'id': 'x'},
    # The plans of a project (`test_project_plan_calls` makes them work): none of this id.
    'projectPlans/list': {'projectId': 'x'}, 'projectPlans/get': {'id': 'x'}, 'projectPlans/put': {'id': 'x'}, 'projectPlans/delete': {'id': 'x'},
    'projectPlans/version': {'id': 'x'}, 'projectPlans/write': {'id': 'x', 'text': 'One', 'from': None},
    'projectPlans/restore': {'id': 'x', 'version': 1}, 'projectPlans/approve': {'id': 'x', 'version': 1}, 'projectPlans/takeBack': {'id': 'x'},
    'projectPlans/changeTasks': {'id': 'x', 'changes': [{'text': 'One'}]}, 'projectPlans/copySession': {'contextId': 'x', 'name': 'One'},
    'projectPlans/text': {'id': 'x'}, 'projectPlans/keepText': {'id': 'x', 'text': 'One', 'from': None, 'revision': None},
    'projectPlans/changeComments': {'id': 'x', 'remove': [1]},
    'projectPlans/sendComments': {'id': 'x', 'comments': [1], 'taskId': 'y', 'text': 'Look.'},
    'projectDiagrams/list': {'projectId': 'x'}, 'projectDiagrams/get': {'id': 'x'}, 'projectDiagrams/remove': {'id': 'x'},
    # Skills outside a project (`test_skill_calls` makes them work): none of this name in the run's own home folder.
    'skills/list': {'folder': '/nowhere'}, 'skills/get': {'place': 'agents', 'name': 'x'},
    'skills/update': {'place': 'agents', 'name': 'x', 'on': True},
    'skills/remove': {'place': 'library', 'name': 'x', 'folder': '/nowhere/x'},
    # From an archive (`test_skill_imports` makes them work): no artifact of this id, and no preview.
    'skills/unpack': {'artifact': '00000000-0000-4000-8000-000000000000', 'name': 'x.zip'},
    'skills/preview': {'id': 'x', 'name': 'x'}, 'skills/install': {'id': 'x', 'skills': [{'name': 'x'}]},
    'skills/discard': {'id': 'x'},
    # From GitHub (`test_skill_github` makes it work): an address that is not taken.
    'skills/fetch': {'address': 'https://example.org/owner/repo'},
    # Whether one of the library has something newer (`test_skill_updates` makes it work): none of this name.
    'skills/check': {'names': ['x']},
    # On SkillsMP (`test_skillsmp` makes them work): no words, and what is no token. The keys are in memory.
    'skillsmp/status': {}, 'skillsmp/setToken': {'token': 'not one'}, 'skillsmp/search': {'q': ' '},
    # Outside MCP servers (`test_mcp_servers` makes them work): none of this id, and one no row could hold.
    'servers/list': {}, 'servers/get': {'id': 'x'}, 'servers/add': {'name': 'tureen', 'transport': 'stdio'},
    'servers/update': {'id': 'x', 'trust': 'ask'}, 'servers/remove': {'id': 'x'},
    'servers/test': {'transport': 'stdio'}, 'servers/accept': {'id': 'x', 'tools': ['t']},
    'servers/setTool': {'id': 'x', 'tool': 't', 'isEnabled': True}, 'servers/log': {'id': 'x'},
    'servers/trustTool': {'id': 'x', 'tool': 't', 'fingerprint': 'f', 'trusted': False},
    # What servers offer to read (`test_server_resources` makes them work).
    'servers/resources': {}, 'servers/readResource': {'id': 'x', 'address': 'doc://x'},
    # Their prompts (`test_server_prompts`).
    'servers/prompts': {}, 'servers/getPrompt': {'id': 'x', 'name': 'greet'},
    'servers/completePrompt': {'id': 'x', 'name': 'greet', 'argument': 'who', 'value': ''},
    # Signing in (`test_mcp_sign_in_calls` makes them work).
    'servers/signIn': {'id': 'x'}, 'servers/giveUpSignIn': {'id': 'x'}, 'servers/signOut': {'id': 'x'},
    'folders/list': {}, 'folders/add': {'path': '/'}, 'folders/update': {'id': 'x', 'trust': 'ask'},
    'folders/remove': {'id': 'x'}, 'folders/workers': {'folder': '/nowhere'},
    # The Flatpak's workspace (`test_flatpak_workspace` makes them work): there is none natively.
    'workspace/files': {}, 'workspace/export': {'folder': '/'},
    # What the file tools changed (`test_os_write` makes them work): no change of this id.
    'changes/list': {'runId': 'x'}, 'changes/diff': {'runId': 'x'}, 'changes/revert': {'id': 'x'},
    # The notes agents keep (`test_memory_calls` makes them work): no folder granted, no note of this id.
    'notes/list': {}, 'notes/add': {'words': 'w', 'folder': '/nowhere'}, 'notes/change': {'id': '999', 'before': 'w'},
    'notes/forget': {'id': '999', 'before': 'w'}, 'notes/forgetAll': {'all': True},
    # A model's own settings (`test_edit_blocks` makes them work): no host of this id.
    'modelSettings/get': {'hostId': 'x', 'model': 'm'}, 'modelSettings/set': {'hostId': 'x', 'model': 'm', 'editFormat': 'block'},
    # The library's: each refused before any host or page is asked (`test_library_calls` makes them work).
    'collections/list': {}, 'collections/get': {'id': 'x'},
    'collections/create': {'name': 'n', 'host': 'not a url', 'model': 'm', 'digest': 'd'},
    'collections/update': {'id': 'x', 'name': 'n'}, 'collections/build': {'id': 'x'},
    'collections/remove': {'id': 'x', 'documentId': 'y'}, 'collections/delete': {'id': 'x'},
    'collections/search': {'options': {}, 'query': 'q'}, 'collections/cancelSearch': {'searchId': 'x'},
    'collections/check': {'options': {}, 'query': 'q'},
    'documents/list': {}, 'documents/get': {'id': 'x'}, 'documents/update': {'id': 'x', 'title': 't'},
    'documents/delete': {'id': 'x'}, 'documents/media': {'documentId': 'x'},
    'documents/extract': {'artifactId': '00000000-0000-4000-8000-000000000000', 'filename': 'a.txt'},
    'documents/fetch': {'url': 'ftp://example.invalid/'}, 'documents/preview': {'previewId': 'x'},
    'documents/import': {'previewId': 'x', 'collectionId': 'y'},
    'documents/saveWeb': {'previewId': 'x', 'collectionId': 'y', 'title': 't'}, 'documents/discard': {'previewId': 'x'},
    'indexes/list': {'documentId': 'x'},
    'indexes/create': {'documentId': 'x', 'host': 'not a url', 'model': 'm', 'digest': 'd'},
    'indexes/build': {'id': 'x'}, 'indexes/delete': {'id': 'x'}, 'indexes/chunks': {'indexId': 'x'},
    'indexes/chunkIds': {'indexId': 'x'}, 'indexes/vector': {'chunkId': 'x'}, 'indexes/check': {'ids': ['x']},
    'notices/get': {}, 'notices/settle': {}, 'notices/answer': {'noticeId': 'x', 'outcome': 'none'},
    'storage/retry': {}}

# The classes of the calls: these write (export too: it stores its text), and this one is the window's alone.
WRITES = {'plans/prepare', 'plans/answer', 'sessions/update', 'sessions/clearPlanDocument', 'sessions/restorePlanDocument', 'sessions/compact',
          'sessions/undoCompact', 'sessions/export', 'drafts/save', 'drafts/delete', 'artifacts/write', 'models/unload',
          'models/load', 'models/pull', 'jobs/cancel', 'collections/create', 'collections/update', 'collections/build',
          'collections/remove', 'collections/delete', 'documents/update', 'documents/delete', 'documents/extract',
          'documents/import', 'documents/saveWeb', 'documents/discard', 'indexes/create', 'indexes/build',
          'indexes/delete', 'recipes/put', 'recipes/delete', 'recipes/import', 'settings/import', 'agents/delete',
          'agents/import', 'skills/update', 'skills/remove', 'skills/unpack', 'skills/fetch', 'skills/check', 'skills/preview',
          'skills/install', 'skills/discard', 'skillsmp/search', 'modelSettings/set',
          'changes/revert',  # the window's and the person's terminal's (`tureen revert`, WP-377)
          'projects/repository',  # it writes nothing, but runs a program (WP-441)
          'notes/list'}  # the list writes nothing, and is the person's: no command an agent runs is given it
WINDOW_CALLS = {'hosts/status', 'hosts/signIn', 'hosts/finishSignIn',
                'hosts/giveUpSignIn', 'hosts/signOut', 'hosts/reviewUsage', 'hosts/planUse', 'plans/ending',
                'sessions/deleteAll', 'sessions/countTokens', 'hosts/address', 'hosts/add', 'hosts/update', 'hosts/delete', 'models/delete',
                'settings/set', 'settings/clear', 'rules/delete', 'rules/addNever', 'documents/fetch', 'notices/get', 'notices/settle', 'notices/answer', 'storage/retry',
                'servers/add', 'servers/update', 'servers/remove', 'servers/test', 'servers/accept', 'servers/setTool',
                'servers/trustTool', 'servers/log', 'servers/resources', 'servers/readResource', 'servers/prompts',
                'servers/getPrompt', 'servers/completePrompt', 'servers/signIn', 'servers/giveUpSignIn',
                'servers/signOut',
                'folders/add', 'folders/update', 'folders/remove', 'folders/workers',
                'notes/add', 'notes/change', 'notes/forget', 'notes/forgetAll',
                'workspace/files', 'workspace/export', 'settings/imports', 'settings/confirmImport', 'agents/put',
                'sessions/seen', 'sessions/attention', 'sessions/moveEffects', 'runs/instructions', 'runs/instructionsPreview',
                'agents/forClients', 'projects/put', 'projects/delete', 'projects/usedFolders', 'projects/fromFolders',
                'projectPlans/put', 'projectPlans/delete', 'projectPlans/write', 'projectPlans/restore', 'projectPlans/approve', 'projectPlans/takeBack', 'projectPlans/changeTasks', 'projectPlans/copySession',
                'projectPlans/text', 'projectPlans/keepText', 'projectPlans/changeComments', 'projectPlans/sendComments',
                'projectDiagrams/list', 'projectDiagrams/get', 'projectDiagrams/remove',
                'skillsmp/setToken'}
# These write, and for every session (no `contextId`) only the window may make them; a session's own, any writer.
WINDOW_UNLESS_OWN = {'roles/set', 'roles/clear', 'allowedModels/set'}
# These anyone may read but a marked connection whose run is given no plans, or none of theirs (`Engine._plans_refusal`): one with no run is refused them all.
PLANS_OF_A_RUN = {'projectPlans/list', 'projectPlans/get', 'projectPlans/version'}


def seed(db, count, kind='chat', prefix='s', at=1000.0):
    """`count` listed sessions, made one a second from `at`, each with its title's search entry."""
    made = []
    with db._get_conn() as conn:
        for index in range(count):
            session_id = f'{prefix}-{index:03}'
            conn.execute('INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,?,?,?,?)',
                         (session_id, kind, f'Title {prefix} {index}', at + index, at + index))
            conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (session_id, f'Title {prefix} {index}'))
            made.append(session_id)
        conn.commit()
    return made


def say(db, session_id, uid, text):
    """A message's search entry (as the derived rows keep it)."""
    with db._get_conn() as conn:
        conn.execute('INSERT INTO message_search(session_id,message_uid,content) VALUES (?,?,?)', (session_id, uid, text))
        conn.commit()


def stray(db):
    """The files in the artifacts' folder that no row names."""
    with db._get_conn() as conn:
        rows = {row[0] for row in conn.execute('SELECT id FROM artifacts')}
    return [name for _folder, _dirs, names in os.walk(db.artifacts.folder) for name in names if name not in rows]


class OwnCase(test_engine.EngineCase):
    mode = 'in-process'

    """A runtime and its engine (or, in the socket mode, a client of it), with the calls' results checked
    against their schemas as they come."""

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def pages(self, name, params, key, before_each=lambda index: None):
        found, cursor, index = [], None, 0
        while True:
            before_each(index)
            page = self.call(name, dict(params, **({'cursor': cursor} if cursor else {})))
            found += page[key]
            cursor, index = page.get('nextCursor'), index + 1
            if cursor is None:
                return found, index


class SessionCallTests(OwnCase):
    def test_a_list_pages_to_its_end_once_each_while_sessions_are_made_changed_and_deleted(self):
        first = seed(self.db, 23)
        gone = first[3]  # on the last page, deleted while the first is read
        moved = first[20]  # on the first page, renamed and pinned while the others are read

        def meanwhile(index):
            if index == 1:
                self.runtime.engine.delete_session({'contextId': gone})
                self.runtime.engine.update_session({'contextId': moved, 'title': 'Renamed', 'isPinned': True})
                seed(self.db, 3, prefix='new', at=5000.0)  # newer: before the first page, never in this listing
        found, pages = self.pages('list_sessions', {'limit': 5}, 'sessions', meanwhile)
        ids = [session['contextId'] for session in found]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, [session_id for session_id in reversed(first) if session_id != gone])
        self.assertEqual(pages, 5)
        self.assertEqual(next(s for s in found if s['contextId'] == moved)['title'], 'Title s 20')  # read before
        again = self.call('list_sessions', {'pinned': True})
        self.assertEqual([(s['contextId'], s['title'], s['isPinned']) for s in again['sessions']],
                         [(moved, 'Renamed', True)])
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'cursor': 'not a cursor'})
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'limit': own.PAGE_MOST + 1})

    def test_search_finds_titles_then_messages_page_by_page_and_find_in_session_keeps_to_its_session(self):
        sessions = seed(self.db, 4)
        for index, session_id in enumerate(sessions):
            for turn in range(3):
                say(self.db, session_id, f'{session_id}-m{turn}', f'Lantern number {index} turn {turn}')
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO title_search(session_id,title) VALUES (?, 'Lantern lit')", (sessions[0],))
            conn.commit()
        found, pages = self.pages('search_sessions', {'query': 'lant', 'limit': 5}, 'hits')
        self.assertEqual(len(found), 13)
        self.assertEqual(pages, 3)
        self.assertNotIn('messageId', found[0])  # the title, before every message
        self.assertEqual(len({hit.get('messageId') for hit in found[1:]}), 12)
        inside = self.call('search_sessions', {'query': 'lantern', 'contextId': sessions[2]})['hits']
        self.assertEqual(sorted(hit['messageId'] for hit in inside), [f'{sessions[2]}-m{turn}' for turn in range(3)])
        self.assertEqual({hit['contextId'] for hit in inside}, {sessions[2]})
        self.assertIn('turn', inside[0]['snippet'])
        self.assertEqual(self.call('search_sessions', {'query': '  '})['hits'], [])

    def test_the_overview_has_each_section_and_the_titles_that_complete_a_query(self):
        seed(self.db, 7, kind='image', prefix='img')
        seed(self.db, 2)
        overview = self.call('sessions_overview', {'query': 'title', 'expanded': ['image']})
        sections = {section['name']: section for section in overview['sections']}
        self.assertEqual(len(sections['image']['items']), 7)
        self.assertEqual((len(sections['chat']['items']), sections['chat']['more']), (2, False))
        self.assertTrue(overview['suggestions'])
        collapsed = {s['name']: s for s in self.call('sessions_overview', {})['sections']}
        self.assertEqual((len(collapsed['image']['items']), collapsed['image']['more']), (5, True))

    def test_update_renames_pins_and_refuses_what_it_cannot(self):
        session_id, = seed(self.db, 1)
        made = self.call('update_session', {'contextId': session_id, 'title': 'New', 'isPinned': True})
        self.assertEqual((made['title'], made['isPinned']), ('New', True))
        self.assertEqual(self.call('get_session', {'contextId': session_id}), made)
        with self.assertRaises(SessionNotFoundError):
            self.engine.update_session({'contextId': 'none', 'title': 'x'})
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': session_id})  # nothing to change

    def test_delete_all_takes_the_listed_sessions_made_by_then(self):
        old = seed(self.db, 3, kind='decision', prefix='d')
        kept = seed(self.db, 2, kind='image', prefix='i')
        later = seed(self.db, 1, kind='decision', prefix='late', at=time.time() + 3600)
        until = rec.timestamp(time.time())
        self.assertEqual(self.call('delete_all_sessions', {'kinds': ['decision'], 'until': until}), {'deleted': 3})
        left = {session['contextId'] for session in self.call('list_sessions')['sessions']}
        self.assertEqual(left, set(kept + later))
        self.assertFalse(left & set(old))

    def test_the_context_of_a_chat_is_what_its_next_turn_is_sent_after(self):
        session_id, = seed(self.db, 1)
        self.assertEqual(self.call('session_context', {'contextId': session_id}), {'messages': []})

    def test_each_kind_exports_the_pinned_files_and_the_export_goes_with_its_session(self):
        pinned = json.loads(export_files.FIXTURE.read_text(encoding='utf-8'))
        stores = SimpleNamespace(db=SimpleNamespace(hosts=SimpleNamespace(add_host=lambda *args: None),
                                                    runs=self.db.runs, artifacts=self.db.artifacts))
        for name, build in export_files.WALKS.items():
            export_files.store(stores, build())
            for format, write in (('markdown', export_markdown), ('json', export_json)):
                with self.subTest(type=name, format=format):
                    made = self.call('export_session', {'contextId': walks.THREAD, 'format': format})
                    data, media_type = read_whole(self.engine, made['artifactId'])
                    self.assertEqual(data.decode('utf-8'), pinned[name][format])
                    self.assertEqual(media_type, made['mediaType'])
            self.assertTrue(self.engine.delete_session({'contextId': walks.THREAD})['deleted'])
            with self.assertRaises(ArtifactNotFoundError):  # removed with its session
                self.engine.read_artifact({'artifactId': made['artifactId']})
        with self.assertRaises(SessionNotFoundError):
            self.engine.export_session({'contextId': walks.THREAD, 'format': 'json'})

    def test_an_export_read_to_its_end_is_gone_and_one_left_unread_goes_after_a_while(self):
        session_id, = seed(self.db, 1)
        made = self.call('export_session', {'contextId': session_id, 'format': 'json'})
        read_whole(self.engine, made['artifactId'])
        with self.assertRaises(ArtifactNotFoundError):
            self.engine.read_artifact({'artifactId': made['artifactId']})
        with patch.object(sessions_module, 'EXPORT_SECONDS', 0.2):
            left = self.call('export_session', {'contextId': session_id, 'format': 'markdown'})
        until(lambda: self.db.artifacts.get(left['artifactId']) is None, WAIT)

    def test_a_session_deleted_while_it_is_exported_is_refused_and_leaves_nothing(self):
        session_id, = seed(self.db, 1)
        real = sessions_module.session_snapshot

        def deleting(*args):
            made = real(*args)
            self.runtime.engine.delete_session({'contextId': session_id})
            return made
        with patch.object(sessions_module, 'session_snapshot', deleting):
            with self.assertRaises(SessionNotFoundError):
                self.engine.export_session({'contextId': session_id, 'format': 'markdown'})
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts').fetchone()[0], 0)
        self.assertEqual(stray(self.db), [])

    def test_delete_all_refuses_a_bad_time_and_tells_one_notice_naming_every_session(self):
        made = seed(self.db, 3, kind='decision', prefix='n')
        for bad in ('2026-13-01T00:00:00Z', 'x2026-01-01T00:00:00Z', '2026-01-01T00:00:00Zjunk'):
            with self.assertRaises(InvalidParamsError):
                self.engine.delete_all_sessions({'until': bad})
        notices = []
        self.engine.listen_sessions(notices.append)
        self.assertEqual(self.call('delete_all_sessions', {'kinds': ['decision']}), {'deleted': 3})
        until(lambda: notices, WAIT)
        time.sleep(0.2)  # any other notice would have come by now
        self.assertEqual([sorted(notice['contextIds']) for notice in notices], [sorted(made)])

    def test_events_read_in_pages_of_a_limit(self):
        task = self.start([[test_engine.finishing]])
        self.reach(task['id'], rec.COMPLETED)
        every = self.engine.read_events({'taskId': task['id']})
        pages, after = [], 0
        while True:
            page = self.engine.read_events({'taskId': task['id'], 'after': after, 'limit': 2})
            pages.append(page)
            if len(page) < 2:
                break
            after = page[-1]['sequence']
        self.assertEqual([row for page in pages for row in page], every)
        with self.assertRaises(InvalidParamsError):
            self.engine.read_events({'taskId': task['id'], 'limit': 0})


class NoticeTests(OwnCase):
    def test_each_kind_of_write_is_told_to_another_connection_and_a_new_session_is_told_as_both(self):
        sessions, tasks = [], []
        self.engine.listen_sessions(sessions.append)
        self.engine.listen(tasks.append)
        engine = self.runtime.engine  # the writes come from elsewhere: in the socket mode, not this connection
        a, b, c = seed(self.db, 3)

        def told(write, context_id):
            del sessions[:]
            write()
            until(lambda: any(context_id in notice['contextIds'] for notice in sessions), WAIT)
        told(lambda: engine.update_session({'contextId': a, 'title': 'Renamed'}), a)
        told(lambda: engine.update_session({'contextId': a, 'isPinned': True}), a)
        told(lambda: engine.update_session({'contextId': a, 'settings': {}}), a)
        told(lambda: engine.delete_session({'contextId': b}), b)
        told(lambda: engine.delete_all_sessions({'kinds': ['chat']}), c)
        del tasks[:], sessions[:]
        task = self.start([[test_engine.finishing]])
        until(lambda: any(task['contextId'] in notice['contextIds'] for notice in sessions), WAIT)  # made: both
        until(lambda: any(notice['contextId'] == task['contextId'] for notice in tasks), WAIT)
        self.reach(task['id'], rec.COMPLETED)
        # A draft's write and an artifact's are no session's: nothing is told.
        del sessions[:]
        self.engine.save_draft({'draft': {'id': 'quiet', 'mode': 'chat', 'text': 'x', 'revision': 1}})
        self.engine.write_artifact({'mediaType': 'image/png', 'data': base64.b64encode(PNG).decode()})
        last, = seed(self.db, 1, kind='image', prefix='last')
        engine.update_session({'contextId': last, 'title': 'Last'})
        until(lambda: sessions, WAIT)
        self.assertEqual(sessions, [{'contextIds': [last]}])


class DraftCallTests(OwnCase):
    def draft(self, revision, **fields):
        return {'draft': dict({'id': 'd1', 'mode': 'chat', 'text': f'Revision {revision}', 'revision': revision},
                              **fields)}

    def test_an_older_revision_is_refused_and_a_newer_one_kept(self):
        self.assertEqual(self.call('save_draft', self.draft(2)), {'id': 'd1', 'revision': 2})
        with self.assertRaises(DraftConflictError) as raised:
            self.engine.save_draft(self.draft(1))
        self.assertEqual(raised.exception.data, {'revision': 2})
        self.assertEqual(self.call('get_draft', {'id': 'd1'})['text'], 'Revision 2')
        with self.assertRaises(DraftConflictError):
            self.engine.delete_draft({'id': 'd1', 'expectedRevision': 1})
        self.assertEqual(self.call('delete_draft', {'id': 'd1', 'expectedRevision': 2}), {'deleted': True})
        self.assertEqual(self.call('delete_draft', {'id': 'd1'}), {'deleted': False})
        self.assertIsNone(self.call('get_draft', {'id': 'd1'}))

    def test_attachments_are_named_by_id_and_another_session_s_are_refused(self):
        made = write_whole(self.engine, PNG, 'image/png', draft_id='d1')
        again = write_whole(self.engine, PNG, 'image/png', draft_id='d1')
        self.call('save_draft', self.draft(1, attachments=[made['artifactId']]))
        self.assertEqual(write_whole(self.engine, PNG, 'image/png', draft_id='d1')['artifactId'], made['artifactId'])
        self.assertNotEqual(again['artifactId'], made['artifactId'])  # written before the draft named the first
        found = self.call('get_draft', {'id': 'd1'})
        self.assertEqual(found['attachments'], [{'artifactId': made['artifactId'], 'mediaType': 'image/png'}])
        other, = seed(self.db, 1)
        theirs = write_whole(self.engine, b'GIF89a', 'image/gif', context_id=other)
        with self.db._get_conn() as conn:
            conn.execute('UPDATE artifacts SET session_id=? WHERE id=?', (other, theirs['artifactId']))
            conn.commit()
        with self.assertRaises(InvalidParamsError):
            self.engine.save_draft(self.draft(2, attachments=[theirs['artifactId']]))
        with self.assertRaises(SessionNotFoundError):
            self.engine.save_draft(self.draft(3, contextId='gone'))

    def test_an_untaken_artifact_another_draft_holds_cannot_be_named(self):
        made = write_whole(self.engine, PNG, 'image/png', draft_id='d1')
        self.call('save_draft', self.draft(1, attachments=[made['artifactId']]))
        with self.assertRaises(InvalidParamsError):
            self.engine.save_draft({'draft': {'id': 'other', 'mode': 'chat', 'revision': 1,
                                              'attachments': [made['artifactId']]}})
        self.assertIsNone(self.call('get_draft', {'id': 'other'}))

    def test_drafts_list_in_pages_newest_saved_first(self):
        for index in range(7):
            self.call('save_draft', {'draft': {'id': f'p{index}', 'mode': 'chat', 'text': f'Draft {index}',
                                               'revision': 1}})
            with self.db._get_conn() as conn:
                conn.execute('UPDATE drafts SET updated_at=? WHERE id=?', (100.0 + index, f'p{index}'))
                conn.commit()
        found, pages = self.pages('list_drafts', {'limit': 3}, 'drafts')
        self.assertEqual([draft['id'] for draft in found], [f'p{index}' for index in reversed(range(7))])
        self.assertEqual(pages, 3)


class ArtifactCallTests(OwnCase):
    def test_the_largest_image_is_written_and_read_in_pieces(self):
        data = os.urandom(1024) * (LARGEST_IMAGE // 1024)
        made = write_whole(self.engine, data, 'image/png')
        self.assertEqual((made['size'], made['sha256']), (len(data), hashlib.sha256(data).hexdigest()))
        self.assertEqual(made['url'], f'tureen:artifact/{made["artifactId"]}')
        piece = self.call('read_artifact', {'artifactId': made['artifactId'], 'offset': own.PIECE, 'length': 10})
        self.assertEqual(base64.b64decode(piece['data']), data[own.PIECE:own.PIECE + 10])
        read, media_type = read_whole(self.engine, made['artifactId'])
        self.assertEqual((read == data, media_type), (True, 'image/png'))
        past = self.call('read_artifact', {'artifactId': made['artifactId'], 'offset': len(data) + 5})
        self.assertEqual(past['data'], '')
        with self.assertRaises(InvalidParamsError):
            self.engine.read_artifact({'artifactId': made['artifactId'], 'length': own.PIECE_MOST + 1})

    def test_an_upload_is_finished_once_and_an_unknown_one_refused(self):
        first = self.call('write_artifact', {'mediaType': 'text/plain', 'data': base64.b64encode(b'ab').decode(),
                                             'more': True})
        last = self.call('write_artifact', {'uploadId': first['uploadId'], 'data': base64.b64encode(b'cd').decode()})
        self.assertEqual(read_whole(self.engine, last['artifactId'])[0], b'abcd')
        with self.assertRaises(UploadNotFoundError):
            self.engine.write_artifact({'uploadId': first['uploadId'], 'data': ''})
        with self.assertRaises(InvalidParamsError):
            self.engine.write_artifact({'mediaType': 'text/plain', 'data': 'not base64!'})

    def test_a_pdf_s_pages_are_the_daemon_s_count_and_pages_are_refused_for_anything_else(self):
        """WP-253: `pages` at the call: refused for a non-PDF and under 1; a client's wrong count is not kept."""
        data = base64.b64encode(TWO_PAGES).decode()
        for params in ({'mediaType': 'image/png', 'data': data, 'pages': 2},
                       {'mediaType': 'application/pdf', 'data': data, 'pages': 0}):
            with self.subTest(params=params['mediaType']), self.assertRaises(InvalidParamsError):
                self.call('write_artifact', params)
        for media_type in ('application/pdf', 'application/PDF; x=y'):
            with self.subTest(media_type=media_type):
                made = self.call('write_artifact', {'mediaType': media_type, 'data': data, 'pages': 7})
                self.assertEqual(self.db.artifacts.get(made['artifactId'])['pages'], 2)
        made = self.call('write_artifact', {'mediaType': 'application/pdf', 'data': base64.b64encode(locked()).decode(),
                                            'pages': 3})
        self.assertIsNone(self.db.artifacts.get(made['artifactId'])['pages'])

    def test_an_upload_is_capped_swept_when_late_and_refused_once_the_engine_stops(self):
        piece = base64.b64encode(b'x' * 10).decode()
        with patch.object(own, 'MOST_UPLOAD_BYTES', 15):
            first = self.engine.write_artifact({'mediaType': 'text/plain', 'data': piece, 'more': True})
            with self.assertRaises(InvalidParamsError):
                self.engine.write_artifact({'uploadId': first['uploadId'], 'data': piece})
        with self.assertRaises(UploadNotFoundError):  # dropped with its file
            self.engine.write_artifact({'uploadId': first['uploadId'], 'data': piece})
        with patch.object(own, 'UPLOAD_SECONDS', 0.1):
            self.engine.write_artifact({'mediaType': 'text/plain', 'data': piece, 'more': True})
            until(lambda: not self.runtime.engine._uploads, WAIT)
        self.assertEqual(stray(self.db), [])
        self.runtime.engine.stop()
        with self.assertRaises(EngineError):
            self.engine.write_artifact({'mediaType': 'text/plain', 'data': piece})

    def test_a_finished_upload_whose_row_cannot_be_written_leaves_no_file(self):
        with patch.object(self.db.runs, 'adopt', side_effect=OSError('The disk is full (a test)')):
            with self.assertRaises(EngineError if self.mode == 'socket' else OSError):
                self.engine.write_artifact({'mediaType': 'text/plain', 'data': base64.b64encode(b'abc').decode()})
        self.assertEqual(stray(self.db), [])

    def test_a_missing_artifact_a_gone_file_and_a_damaged_one_are_told_apart(self):
        with self.assertRaises(ArtifactNotFoundError):
            self.engine.read_artifact({'artifactId': str(uuid.uuid4())})
        gone = write_whole(self.engine, PNG, 'image/png')['artifactId']
        os.remove(self.db.artifacts._path(gone))
        with self.assertRaises(ArtifactMissingError):
            self.engine.read_artifact({'artifactId': gone})
        shorter = write_whole(self.engine, b'0123456789', 'text/plain')['artifactId']
        with open(self.db.artifacts._path(shorter), 'wb') as file:
            file.write(b'01234')
        with self.assertRaises(ArtifactDamagedError):
            self.engine.read_artifact({'artifactId': shorter})
        changed = write_whole(self.engine, b'0123456789', 'text/plain')['artifactId']
        with open(self.db.artifacts._path(changed), 'wb') as file:
            file.write(b'9876543210')
        with self.assertRaises(ArtifactDamagedError):
            self.engine.read_artifact({'artifactId': changed})
        with self.assertRaises(ArtifactDamagedError):
            read_whole(self.engine, changed)


class LaneTests(unittest.TestCase):
    def test_a_job_that_ends_its_thread_leaves_the_lane_going(self):
        from src.drafts import Lane

        class Ended(BaseException):
            pass
        lane, done = Lane(), []

        def ending():
            raise Ended()
        lane.submit(ending)
        lane.submit(lambda: done.append(1))
        self.assertTrue(lane.wait(WAIT))
        self.assertEqual((done, lane.idle), ([1], True))


class ControllerTests(OwnCase):
    def test_a_restored_draft_s_images_are_not_written_again(self):
        from src.drafts import DraftController, read_draft
        image = base64.b64encode(PNG).decode()
        first = DraftController(self.engine, 'chat', lambda: {}, id='r1')
        first._store({'id': 'r1', 'mode': 'chat', 'text': 'x', 'images': [image], 'revision': 1})
        again = DraftController(self.engine, 'chat', lambda: {}, id='r1')
        again.restored(read_draft(self.engine, 'r1'))
        with patch.object(self.engine, 'write_artifact', side_effect=AssertionError('written again')):
            again._store({'id': 'r1', 'mode': 'chat', 'text': 'y', 'images': [image], 'revision': 2})
        self.assertEqual(self.call('get_draft', {'id': 'r1'})['text'], 'y')

    def test_a_save_naming_an_artifact_gone_since_writes_its_images_afresh(self):
        from src.drafts import DraftController
        image = base64.b64encode(PNG).decode()
        draft = DraftController(self.engine, 'chat', lambda: {}, id='g1')
        draft._store({'id': 'g1', 'mode': 'chat', 'text': 'x', 'images': [image], 'revision': 1})
        self.call('delete_draft', {'id': 'g1'})  # by another way than this controller's: its cache is stale
        draft._store({'id': 'g1', 'mode': 'chat', 'text': 'y', 'images': [image], 'revision': 2})
        self.assertEqual(len(self.call('get_draft', {'id': 'g1'})['attachments']), 1)


class RuleCallTests(OwnCase):
    """The remembered answers to approvals: listed, filtered and removed, each removal told."""

    def setUp(self):
        super().setUp()
        rules = self.db.rules
        self.tool = rules.add('tool', tool='generate_text', host_id='a41d', model='qwen3', added_ref='run-1',
                              added_profile='tab', at=1000.0)
        self.site = rules.add('site', 'deny', tool='fetch_url', site='Example.org', at=1001.0)
        self.free = rules.add('tool', profile='mcp', tool='list_models', added_by='import', added_ref='rules.json',
                              at=1002.0)
        rules.mark_used([self.tool], at=1003.5)

    def test_rules_are_listed_with_what_each_names_and_how_it_arrived(self):
        found = self.call('list_rules', {})['rules']
        self.assertEqual(found, [
            {'id': str(self.tool), 'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'generate_text',
             'hostId': 'a41d', 'model': 'qwen3', 'addedBy': 'approval', 'addedRef': 'run-1', 'addedProfile': 'tab',
             'addedAt': '1970-01-01T00:16:40.000Z', 'lastUsedAt': '1970-01-01T00:16:43.500Z', 'projectId': None},
            {'id': str(self.site), 'kind': 'site', 'effect': 'deny', 'profile': '', 'tool': 'fetch_url',
             'site': 'example.org', 'addedBy': 'approval', 'addedRef': None, 'addedProfile': None,
             'addedAt': '1970-01-01T00:16:41.000Z', 'lastUsedAt': None, 'projectId': None},
            {'id': str(self.free), 'kind': 'tool', 'effect': 'allow', 'profile': 'mcp', 'tool': 'list_models',
             'hostId': None, 'model': None, 'addedBy': 'import', 'addedRef': 'rules.json', 'addedProfile': None,
             'addedAt': '1970-01-01T00:16:42.000Z', 'lastUsedAt': None, 'projectId': None}])
        self.assertEqual(self.call('list_rules'), {'rules': found})
        self.assertEqual(self.call('list_rules', {'kind': 'site'})['rules'], [found[1]])
        self.assertEqual(self.call('list_rules', {'profile': 'mcp'})['rules'], [found[2]])
        self.assertEqual(self.call('list_rules', {'kind': 'tool', 'profile': ''})['rules'], [found[0]])
        self.assertEqual(self.call('list_rules', {'kind': 'command'})['rules'], [])
        command = self.db.rules.add('command', prefix=['meson', 'test'], at=1004.0)
        made, = self.call('list_rules', {'kind': 'command'})['rules']
        self.assertEqual((made['id'], made['prefix']), (str(command), ['meson', 'test']))
        self.assertNotIn('tool', made)
        for params in ({'kind': 'url'}, {'profile': 'tab'}, {'kind': 'tool', 'more': 1}):
            with self.subTest(params=params):
                with self.assertRaises(InvalidParamsError):
                    self.engine.list_rules(params)

    def test_a_rule_deleted_is_told_and_gone_and_an_unknown_one_is_no_error(self):
        notices = engine_modes.heard(self.engine, WAIT)  # setUp's adds told before
        self.assertEqual(self.call('delete_rule', {'id': str(self.site)}), {'deleted': True})
        until(lambda: notices, WAIT)
        self.assertEqual(notices, [{'method': own.SETTINGS_CHANGED, 'params': {'rules': [str(self.site)]}}])
        self.assertEqual([rule['id'] for rule in self.call('list_rules')['rules']], [str(self.tool), str(self.free)])
        self.assertIsNone(self.db.rules.get(self.site))
        self.assertEqual(self.call('delete_rule', {'id': str(self.site)}), {'deleted': False})
        self.assertEqual(self.call('delete_rule', {'id': '99999999'}), {'deleted': False})
        for rule_id in ('', 'x', '0', '-1', '01', 7, '1' * 19):
            with self.subTest(id=rule_id):
                with self.assertRaises(InvalidParamsError):
                    self.engine.delete_rule({'id': rule_id})
        # A rule an answer writes is told the same way.
        added = self.db.rules.add('site', tool='fetch_url', site='docs.example.org')
        until(lambda: len(notices) >= 2, WAIT)
        self.assertEqual(notices[1]['params'], {'rules': [str(added)]})
        self.assertEqual(len(self.call('list_rules')['rules']), 3)


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), OwnCase, EXCLUDED)


class AccessTests(test_engine.EngineCase):
    """Over the socket alone: who may make each call, and every message checked."""

    def open(self):
        runtime = super().open()
        runtime.context.storage.credentials = MemoryKeys()  # SkillsMP's calls ask the keyring
        return runtime

    def connect(self, marked, kind='window'):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def answers(self, client):
        found = {}
        for method, params in SOME.items():
            try:
                client._call(method, params, WAIT)
                found[method] = 'ok'
            except EngineError as error:
                found[method] = error.code
        return found

    def test_every_call_is_in_the_access_table(self):
        self.assertEqual(set(SOME), set(OWN_ACCESS))
        self.assertEqual(set(OWN_ACCESS), set(own.CALLS))

    def test_a_command_sets_a_model_s_own_settings_as_a_window_does_and_a_marked_one_does_not(self):
        named = {'hostId': 'a41d', 'model': 'one'}
        for size, kind, marked in ((4096, 'window', False), (8192, 'command', False), (None, 'command', True)):
            client, checker = self.connect(marked, kind)
            with self.subTest(kind=kind, marked=marked):
                change = {**named, 'contextSize': size, 'editFormat': 'tool'}
                if marked:
                    with self.assertRaises(ClientNotPermittedError):
                        client.set_model_settings(change)
                else:
                    self.assertEqual(client.set_model_settings(change), {'changed': True})
                self.assertEqual(client.get_model_settings(named)['contextSize'], size or 8192)
                checker.assertClean(self)

    def test_a_marked_connection_may_read_and_nothing_else(self):
        client, checker = self.connect(True)
        answers = self.answers(client)
        refused = {method for method, answer in answers.items() if answer == ClientNotPermittedError.code}
        self.assertEqual(refused, WRITES | WINDOW_CALLS | WINDOW_UNLESS_OWN | PLANS_OF_A_RUN, answers)
        self.assertEqual(refused - PLANS_OF_A_RUN, {method for method, access in OWN_ACCESS.items() if access != READ})
        checker.assertClean(self)

    def test_a_client_that_is_no_window_is_refused_the_window_s_calls(self):
        client, checker = self.connect(False, kind='command')
        answers = self.answers(client)
        refused = {method for method, answer in answers.items() if answer == ClientNotPermittedError.code}
        # A command may make the two plan calls only for its own operation.
        self.assertEqual(refused.intersection(WRITES), {'plans/prepare', 'plans/answer'})
        refused -= WRITES
        self.assertEqual(refused, WINDOW_CALLS | WINDOW_UNLESS_OWN, answers)
        self.assertEqual(refused - WINDOW_UNLESS_OWN, {method for method, access in OWN_ACCESS.items() if access == WINDOW})
        checker.assertClean(self)

    def test_a_connection_s_uploads_are_dropped_when_it_closes(self):
        client, _checker = self.connect(False)
        client.write_artifact({'mediaType': 'text/plain', 'data': base64.b64encode(b'abc').decode(), 'more': True})
        self.assertEqual(len(self.engine._uploads), 1)
        client.close()
        # The upload's file goes after its entry does: wait for both.
        until(lambda: not self.engine._uploads and not stray(self.db), WAIT)
        self.assertEqual(stray(self.db), [])

    def test_the_traffic_of_every_call_passes_the_schemas(self):
        client, checker = self.connect(False)
        session_id, = seed(self.db, 1)
        say(self.db, session_id, 'm1', 'Lantern')
        notices = []
        client.listen_sessions(notices.append)
        made = write_whole(client, PNG, 'image/png', draft_id='d')
        client.save_draft({'draft': {'id': 'd', 'mode': 'chat', 'text': 'x', 'revision': 1,
                                     'attachments': [made['artifactId']]}})
        client.get_draft({'id': 'd'})
        client.list_drafts({'query': 'x'})
        client.sessions_overview({'query': 'lan'})
        client.list_sessions({'limit': 1})
        client.search_sessions({'query': 'lantern', 'contextId': session_id})
        client.update_session({'contextId': session_id, 'title': 'Lantern room'})
        client.session_context({'contextId': session_id})
        client.session_plan({'contextId': session_id})
        client.session_plan_document({'contextId': session_id})
        self.assertEqual(client.clear_plan_document({'contextId': session_id}), {'cleared': False})
        exported = client.export_session({'contextId': session_id, 'format': 'markdown'})
        read_whole(client, exported['artifactId'])
        client.delete_draft({'id': 'd'})
        self.runtime.context.tools.register('kit', kit_tools())
        self.assertEqual(len(client.list_tools({'contextId': session_id})['tools']), len(kit_tools()) + len(self.runtime.context.tools.names('tureen')))
        self.assertEqual(client.resolve_model({'model': {'host': 'Local', 'name': 'one'}}),
                         {'hostId': 'a41d', 'model': 'one'})
        client.list_roles({'contextId': session_id})
        client.set_role({'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': session_id})
        client.clear_role({'name': 'writer'})
        client.list_allowed_models({'contextId': session_id})
        client.set_allowed_models({'models': [{'hostId': 'a41d', 'model': None}], 'contextId': session_id})
        recipe = {'format': 1, 'name': 'Ask', 'prompt': 'Say hi.'}
        client.check_recipe({'document': recipe})
        client.import_recipe({'document': recipe, 'dryRun': True})
        found = client.import_recipe({'document': dict(recipe, skills=['gone']), 'dryRun': True})
        self.assertEqual(found['skillsNotOn'], ['gone'])
        made = client.put_recipe({'document': recipe})['recipe']
        client.list_recipes()
        client.get_recipe({'name': 'Ask'})
        client.delete_recipe({'id': made['id']})
        agent = {'format': 1, 'name': 'Reviewer', 'thinking': True}
        client.import_agent({'document': agent, 'dryRun': True})
        found = client.import_agent({'document': dict(agent, skills={'choices': {'gone': 'always'}}), 'dryRun': True})
        self.assertEqual(found['skillsNotOn'], ['gone'])
        made = client.put_agent({'document': agent})['agent']
        client.list_agents()
        client.get_agent({'name': 'Reviewer'})
        client.delete_agent({'id': made['id']})
        self.db.skills.environ = {'HOME': os.path.join(self.folder, 'home')}
        write_skill(os.path.join(self.folder, 'home', '.agents', 'skills'), 'sums', {'description': 'Adds.'}, 'Add.\n')
        self.assertEqual([skill['name'] for skill in client.list_skills()['skills']], ['sums'])
        client.update_skill({'place': 'agents', 'name': 'sums', 'on': True})
        client.get_skill({'place': 'agents', 'name': 'sums'})
        self.db.skills.say('library', 'gone', on=True)
        client.remove_skill({'place': 'library', 'name': 'gone', 'folder': os.path.join(self.db.skills.library, 'gone')})
        packed = write_whole(client, archive(*skill('two', 'two'), *skill('three', 'three')), 'application/zip')
        held = client.unpack_skills({'artifact': packed['artifactId'], 'name': 'x.zip'})
        client.preview_skill({'id': held['id'], 'name': 'two'})
        client.preview_skill({'id': held['id']})
        client.fetch_skills({'address': 'owner/repo'})  # its job fails: no test reaches GitHub (`skills.github.TESTS`)
        client.install_skills({'id': held['id'], 'skills': [{'name': 'two'}, {'name': 'none'}]})
        client.check_skills()  # none of the library came from GitHub: nothing is asked
        client.discard_skills({'id': held['id']})
        client.skillsmp_status()
        client.set_skillsmp_token({'token': 'made-up'})
        client.set_skillsmp_token({'clear': True})
        with self.assertRaises(EngineError):  # no test reaches SkillsMP (`skills.reaching.TESTS`)
            client.search_skillsmp({'q': 'sums'})
        # A server with no secret: the keyring is not asked.
        server = client.add_server({'name': 'notes', 'transport': 'stdio', 'command': 'notes-server'})
        client.list_servers()
        client.get_server({'name': 'notes'})
        client.update_server({'id': server['id'], 'trust': 'ask_writes'})
        client.remove_server({'id': server['id']})
        # A folder granted, beside a home folder of the test's own.
        granted = tempfile.mkdtemp(prefix='tureen-folder-')
        self.addCleanup(shutil.rmtree, granted, True)
        self.db.folders.environ = {'HOME': os.path.join(self.folder, 'home')}
        folder = client.add_folder({'path': granted, 'trust': 'trusted'})
        client.list_folders()
        client.update_folder({'id': folder['id'], 'network': True})
        client.remove_folder({'id': folder['id']})
        for natively_none in (lambda: client.workspace_files(), lambda: client.export_workspace({'folder': granted})):
            with self.assertRaises(UnsupportedOperationError):
                natively_none()
        client.list_changes({'contextId': session_id})
        client.diff_changes({'contextId': session_id})
        self.assertEqual(client.revert_changes({'runId': 'none'}), {'reverted': [], 'changedSince': [], 'refused': []})
        client.set_model_settings({'hostId': 'a41d', 'model': 'one', 'editFormat': 'block'})
        self.assertEqual(client.get_model_settings({'hostId': 'a41d', 'model': 'one'}),
                         {'editFormat': 'block', 'layer': 'model', 'contextSize': None, 'fallbacks': []})
        with self.assertRaises(EngineError):
            client.run_outline({'taskId': 'none'})
        client.draw_diagram({'source': 'graph TD\n  A --> B', 'scheme': 'dark', 'check': True})
        client.delete_all_sessions({})
        until(lambda: len(notices) >= 2, WAIT)
        self.assertEqual(self.answers(client)['sessions/get'], 'ok')
        checker.assertClean(self)
        seen = {method for (_direction, _kind, method) in checker.seen}
        self.assertLessEqual(set(own.CALLS) | {own.SESSIONS_CHANGED}, seen)


if __name__ == '__main__':
    unittest.main()
