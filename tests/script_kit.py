"""Runs of the tests that have a list of skills with scripts (step 13, WP-301): the list put into a scripted agent's log
as a run's own is, a skill loaded with `load_skill` itself, and what the person said of its scripts in the store. The
one script a test here may run is `SAY`, two lines of `sh` that write one word, in a skill the test wrote."""
import contextlib
import os
import stat
import subprocess
from unittest.mock import patch

from skill_kit import write_skill
from src.agent import skill_list, skill_tools
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import ASKING
from src.skills import files, places
from src.tools import commands, os_shell, paths, policy
from src.tools.types import Caller, ToolContext, ToolError
from test_command_policy import settings
from test_os_read import HOST_ID, MODEL
from test_os_shell import BY_RULE, CONTAINED, ShellCase, shell
from test_tool_executor import call, ours

SAY = '#!/bin/sh\necho ran\n'

# Commands of every kind the policy tells apart, none of which names a skill. `{work}` and `{far}` are put in.
COMMANDS = ('ls -la', 'cat a.txt', 'cat {far}/x.txt', 'cat out/x.txt', 'cat .git/config', 'cat .env', './say.sh',
            './say.sh {far}/x.txt', 'wc --files0-from={far}/x.txt', 'cat ~nobody/x', 'grep -f/etc/x a.txt', 'echo hello',
            'make && make install', 'cat a.txt | wc -l', 'echo $HOME', 'cat *.txt', 'cat a.txt > b.txt', 'sh -c "cat a.txt"',
            'git status', 'git commit -m x', 'sudo true', 'cat ~/.agents/skills/none/SKILL.md', 'env A=1 ./say.sh', '~/x')


def hashed(folder) -> str:
    return files.digest(files.look(str(folder))).hash


class ScriptCase(ShellCase):
    """A scripted agent run in a working folder, its home folder the test's own; `skill` writes a skill with a script
    under the home folder's `.agents/skills`, `listed` is what the run's list keeps."""

    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)
        self.skills = self.place('home/.agents/skills')
        self.listed: list = []

    def skill(self, name='sums', script=SAY, allowed=None, on=True, where=None, place=places.AGENTS, listed=True):
        """A skill with `scripts/say.sh` (none for no `script`), in the run's list; `allowed` keeps the person's word
        on its scripts, for its files as they are now."""
        folder = write_skill(where or self.skills, name, {'name': name, 'description': f'What {name} does.'},
                             f'# {name}\n\nRun scripts/say.sh.\n')
        if script is not None:
            path = folder / 'scripts' / 'say.sh'
            path.parent.mkdir(exist_ok=True)
            path.write_text(script)
            os.chmod(path, stat.S_IRWXU)
        if listed:
            self.listed.append({'name': name, 'description': f'What {name} does.', 'place': place, 'folder': str(folder)})
        if allowed is not None:
            self.say(name, on=on, scripts=allowed, place=place)
        return folder

    def say(self, name, place=places.AGENTS, **said):
        folder = next(entry['folder'] for entry in self.listed if entry['name'] == name)
        self.db.skills.say(place, name, files=hashed(folder), **said)

    def value(self):
        return {'form': skill_list.WHOLE, 'count': len(self.listed), 'skills': [dict(one) for one in self.listed],
                'content': 'A list.', 'text': 'Offered skills.'}

    def listing(self):
        """An action that keeps the run's list in its log, as the run's first agent does before its first request."""
        def action(context):
            context.emit(ev.custom(ev.SKILLS, self.value()))
        return action

    def tools_of(self, context):
        value = skill_list.kept(event for _s, event in context.history())
        return skill_tools.offering(self.tools(), value, context, self.db.skills, self.executor.project(context))

    def calling(self, calls, parent=None):
        def action(context):
            made = self.executor.run_calls(context, self.tools_of(context), calls, parent,
                                           caller=Caller(HOST_ID, MODEL, True))
            self.rounds.append(made)
            self.settled.append(made.settled)
            return made.ask
        return action

    def resuming(self):
        def action(context):
            made = self.executor.resume(context, self.tools_of(context), caller=Caller(HOST_ID, MODEL, True))
            if made is not None:
                self.rounds.append(made)
            return made.ask if made is not None else None
        return action

    def loading(self, *names):
        """An action that loads the skills `names` as the model's own calls."""
        load = self.calling([call(skill_tools.LOAD, {'name': name}) for name in names])

        def action(context):
            load(context)
            for one in self.settled.pop():
                assert one.ending == 'ok', one.content
        return action

    def begin(self, *loads):
        return [self.listing(), *([self.loading(*loads)] if loads else [])]

    def after(self, *calls, loads=(), then=(), record=None, **more):
        """The calls of one reply in a run with the list, the skills `loads` loaded: each settled. `then` are actions
        between the load and the calls."""
        self.run_script([[*self.begin(*loads), *then, self.calling(list(calls))]], record or self.record(), **more)
        return self.settled[-1]

    def questions(self, *calls, loads=(), record=None):
        """The calls asked about, as `asking`, in a run with the list."""
        task_id = self.run_script([[*self.begin(*loads), self.calling(list(calls))], [self.resuming()]],
                                  record or self.record(), state=rec.AUTH_REQUIRED)
        return task_id, self.asked(task_id)

    @contextlib.contextmanager
    def no_process(self):
        """Any way this process has to start another fails the test while this lasts."""
        named = [(subprocess, 'Popen'), *((os, name) for name in ('posix_spawn', 'posix_spawnp', 'fork', 'forkpty', 'system',
                                                                  'execv', 'execve') if hasattr(os, name))]
        with contextlib.ExitStack() as stack:
            for module, name in named:
                stack.enter_context(patch.object(module, name, side_effect=AssertionError(f'{name} was called')))
            yield

    def passed(self, lines, loads=()):
        """What the run's own check makes of each command, in runs with the list and `loads` loaded: every question asked,
        whole, then how each call ended once every one asked about was refused."""
        made: list = []
        for part in (lines[:11], lines[11:]):  # a run makes 20 calls at most
            task_id = self.run_script([[*self.begin(*loads), self.calling([shell(line) for line in part])],
                                       [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
            made += [(item['message'], ours(item)) for item in self.asked(task_id)]
            self.refused_all(task_id, len(self.asked(task_id)))
            made += [(found['ending'], found.get('allowedBy'), found.get('code'))
                     for _id, _said, found in self.results(task_id)[len(loads):]]
        return made

    # The policy's table.

    def fill(self):
        """The files `COMMANDS` name."""
        self.write('a.txt', 'inside\n')
        self.write('x.txt', 'far\n', self.elsewhere)
        self.write('.git/config', '[core]\n')
        self.write('.env', 'KEY=made-up\n')
        self.script()
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))

    def lines(self):
        return [line.replace('{far}', self.elsewhere).replace('{work}', self.work) for line in COMMANDS]

    def weighed(self, look, lines=None, work=None):
        """What the tool says of each command, uncontained and contained: its risk with every field and the question's
        facts and words, or the words it is refused with; and what the policy says under each asking. `look` is the call's
        `ToolContext.skill_scripts`, `work` the working folder."""
        work = work or self.work
        grant = paths.Grant(work, 'ask', self.folder_id)
        given = {} if look is None else {'skill_scripts': look}
        ctx = ToolContext(folders=paths.Folders(work, (grant,)), settings={}, caller=Caller(HOST_ID, MODEL, True),
                          **given)
        tool = self.runtime.context.tools.get('shell')
        found = []
        for check in (BY_RULE, CONTAINED):
            self.mode(check)
            for line in self.lines() if lines is None else lines:
                try:
                    risk = tool.risk({'command': line}, ctx)
                    seen = tool.preview({'command': line}, ctx, risk)
                    said = [policy.check(policy.Call(tool, risk, {'command': line}, 'agent', 'tab', settings(execute=asking),
                                                     can_ask=True, source='os')) for asking in ASKING]
                    found.append((check.mode, line, repr(risk), {
                        name: value for name, value in seen.facts.items() if name not in ('scriptText', 'scriptMore')},
                        seen.words, commands.blocked_text(line),
                        [(type(one).__name__, getattr(one, 'by', None), getattr(one, 'code', None)) for one in said]))
                except ToolError as exc:
                    found.append((check.mode, line, str(exc)))
        self.mode(BY_RULE)
        return found


__all__ = ['BY_RULE', 'COMMANDS', 'CONTAINED', 'SAY', 'ScriptCase', 'hashed', 'os_shell', 'ours', 'shell']
