"""A command's session in a project beside the window (step 23, WP-442). What `tureen run --project` sends for a project with every
default set, against what Run of a new tab in that project would: the same settings of the session, the same word of its defaults'
models, the same members of the request, but for what a command's request differs in by itself. And on the project's page a command's
session, marked From a command, with the day it is removed on until it is kept; pressed, it opens. Needs a display."""
import copy
from gettext import gettext as _
import io
import sys
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk

import test_activity_window
import test_cli_project
from src.cli import main as cli
from src.cli import statuses
from src.cli.service import Service
from src.engine import own
from src.engine import records as rec
from src.project_models import PART
from src.widgets.project_page import LISTING
from test_chat_view import answer
from test_project_giving import GivingCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until

# What a command's request has of its own (`cli.runner`), and what it says otherwise than a tab with the same meaning.
OWN = ('canAnswer', 'askWindow', 'yes', 'keep', 'runGrants')


class CommandCase(GivingCase):
    command_client = test_activity_window.ActivityTests.command_client

    def tureen(self, *argv):
        """`tureen ARGV` in this process, over a client of kind `command`: (status, standard error, what its request was sent with)."""
        client, sent = self.command_client(), []
        send = client.send

        def noted(params, *args, **named):
            sent.append(copy.deepcopy(params))
            return send(params, *args, **named)
        with patch.object(client, 'send', noted), patch.object(Service, 'engine', lambda _self: client), \
                patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b''))), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(sys, 'stderr', io.StringIO()) as err:
            status = cli.main(list(argv), '0.0-test')
        return status, err.getvalue(), sent


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RequestTests(CommandCase):
    def test_a_run_in_a_project_is_sent_as_a_new_tab_s_is(self):
        for path in (self.work, self.other):
            self.storage.db.folders.add(path, trust='ask')
        saved = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'system': 'Be brief.', 'settings': {
            'limits.max_tool_calls': 30}}})['agent']
        document = {'format': 1, 'name': 'Den', 'target': self.model(), 'tools': ['read', 'kit_read'], 'memory': {'on': False},
                    'thinking': True, 'skills': {'on': True, 'choices': {'sums': 'off'}}, 'roles': {'writer': self.model('test')},
                    'settings': {'limits.max_turns': 7}}
        project = self.put(MARKUP, folder=self.work, folders=[self.other], defaults={
            'agent': {'agentId': saved['id'], 'preset': None, 'document': document}, 'instructions': 'Use metric units.'})
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        previews = []
        with patch.object(tab, 'engine', type('Noting', (), {
                'list_recipes': self.engine.list_recipes, 'instructions_preview': lambda _self, params: previews.append(params)})()):
            tab._next_run()[1](False)
        shown, = previews
        self.chat.side_effect = answer('Looked.')
        status, err, (sent,) = self.tureen('run', '-', '--project', project)
        self.assertEqual(status, statuses.OK, err)
        message, given = dict(sent['message']), dict(sent['metadata'][rec.EXT])
        theirs = dict(shown['message'])
        first, second = message.pop('metadata')[rec.EXT], theirs.pop('metadata')[rec.EXT]
        self.assertEqual(set(first), {'projectId', 'sessionSettings'})
        # The names of the tools are a set: the tab has them in the order of its switches, the command in the default's.
        for each in (first['sessionSettings']['request'], second['sessionSettings']['request'], given, shown['metadata'][rec.EXT]):
            each['tools'] = sorted(each['tools'])
        self.assertEqual(first, second)
        self.assertEqual(set(first['sessionSettings']), {'agent', 'overrides', 'request', 'roles', PART})
        # And the request's own members: a tab says its host's name too, which the engine takes from the host's row.
        members = shown['metadata'][rec.EXT]
        self.assertEqual(members['target'].pop('hostName'), self.storage.get_all_hosts()[0]['name'])
        self.assertEqual({name: value for name, value in given.items() if name not in OWN}, members)
        message.pop('messageId'), theirs.pop('messageId')
        self.assertEqual((message, sent['configuration']), (theirs, shown['configuration']))
        # What only a run's own record shows: whom it is from, and so whose settings it has.
        kept = self.engine.get_session({'contextId': self.engine.list_tasks({})['tasks'][0]['contextId']})
        self.assertEqual((kept['origin'], kept['projectId']), ('cli', project))


    def first(self, window, mode, project, words):
        """What a new tab in the project sends as its first message."""
        tab, sent = self.new(window, mode, project), []
        send = tab.engine.send

        def noted(params, *args, **named):
            sent.append(copy.deepcopy(params))
            return send(params, *args, **named)
        self.write(tab, words)
        with patch.object(tab.engine.current, 'send', noted):
            self.begins(tab)
        params, = sent
        return params

    def test_a_chat_a_decision_and_an_image_say_of_their_model_what_a_new_tab_does(self):
        project = self.put(MARKUP, defaults={'instructions': 'Name each source.', 'models': {
            'chat': self.model(), 'decision': self.model('blind'), 'image': self.model('painter')}})
        window, _tab = self.opens()
        for mode, argv in (('chat', ('chat', 'Hi.')), ('decision', ('decide', '--state', 'Hi.', '--question', 'bill=noul')),
                           ('image', ('image', 'Hi.', '-o', self.work))):
            with self.subTest(mode=mode):
                self.chat.side_effect = answer('Done.')
                theirs = self.first(window, mode, project, 'Hi.')
                self.chat.side_effect = answer('Done.')
                status, err, (ours,) = self.tureen(*argv, '--project', project)
                self.assertEqual(status, statuses.OK, err)
                shown, said = theirs['message']['metadata'][rec.EXT], ours['message']['metadata'][rec.EXT]
                del shown['draft']  # a tab's alone
                self.assertEqual(said, shown)
                self.assertEqual(set(said['sessionSettings']), {PART})
                shown, said = theirs['metadata'][rec.EXT], ours['metadata'][rec.EXT]
                target = {name: shown['target'][name] for name in ('hostId', 'model')}  # a tab says its host's name and address too
                if mode == 'chat':  # and what its editor shows of Knowledge
                    self.assertEqual({name: value for name, value in said.items() if name not in OWN},
                                     {**{name: value for name, value in shown.items() if name != 'editor'}, 'target': target})
                else:  # a tab sends a run of the kind, a command one call of the kind's tool: the model alone is the same
                    self.assertEqual((shown['kind'], said['kind']), (mode, 'tool'))
                    self.assertEqual(said['arguments']['model'], {'host': target['hostId'], 'name': target['model']})


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PageTests(CommandCase):
    def subtitles(self, part):
        return {session: row.get_subtitle() for session, row in part.rows.items()}

    def page(self, project):
        window, _tab = self.opens()
        window.open_project(project)
        view = window.projects_view
        pump_until(lambda: view.get_mapped() and view.page.still() and self.context.services.idle, timeout=WAIT)
        return window, view.page

    def activity(self, window, session):
        """The Activity window, open on the session."""
        pump_until(lambda: window.activity is not None and window.activity.page is not None
                   and window.activity.page.session_id == session, timeout=WAIT)

    def test_its_row_says_so_and_when_it_is_removed_until_it_is_kept_and_a_press_opens_it(self):
        self.assertEqual(LISTING, test_cli_project.LISTING)
        project = self.put(MARKUP)
        model = ('--host', self.host, '--model', 'test')
        made = {}
        for name, argv in (('kept', ('chat', 'Hi.', *model, '--save')), ('chat', ('chat', 'Hi.', *model)),
                           ('decision', ('decide', '--state', 'x', '--question', 'bill=noul', '--host', self.host, '--model', 'blind',
                                         '--save'))):
            self.chat.side_effect = answer('Done.')
            status, err, _sent = self.tureen(*argv, '--project', MARKUP)
            self.assertEqual(status, statuses.OK, err)
            made[name] = self.engine.list_tasks({})['tasks'][0]['contextId']
        self.chat.side_effect = RuntimeError('It broke.')
        self.assertNotEqual(self.tureen('chat', 'Hi.', *model, '--project', project)[0], statuses.OK)
        made['failed'] = self.engine.list_tasks({})['tasks'][0]['contextId']
        window, page = self.page(project)
        command = _('From a command')
        at = own.seconds(next(each['removedAt'] for each in self.engine.list_sessions({'projectId': project, **LISTING})['sessions']
                              if each['contextId'] == made['chat']))
        day = time.strftime('%Y-%m-%d', time.localtime(at))
        removed = f"{command} · {_('Removed on {date}').format(date=day)}"
        # A saved chat is the history's, as any other; a saved call of one tool is in no sidebar, and is a command's still.
        self.assertEqual(self.subtitles(page.sessions), {made['decision']: command, made['chat']: removed, made['kept']: ''})
        self.assertEqual(self.subtitles(page.attention), {made['failed']: removed})
        self.assertFalse(any(row.get_use_markup() for row in page.sessions.rows.values()))
        left = page.attention.rows[made['failed']]
        left.grab_focus()
        self.assertTrue(left.is_focus())
        left.emit('activated')
        self.activity(window, made['failed'])
        # Read now, as it was opened: it needs no attention any more.
        pump_until(lambda: made['failed'] in page.sessions.rows and not page.attention.rows, timeout=WAIT)
        # The keyboard's focus did not go with the row.
        focus = window.get_focus()
        self.assertIsNotNone(focus)
        self.assertFalse(focus is left or focus.is_ancestor(left))
        self.assertTrue(focus.get_root() is window and focus.get_mapped())
        page.sessions.rows[made['decision']].emit('activated')
        self.activity(window, made['decision'])
        window.activity.close()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
