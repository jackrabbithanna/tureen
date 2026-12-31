"""Tureen's own calls on the remembered answers to approvals, as the engine makes them in process: listing them, removing
one, and adding a project's Never. No other call adds a rule: an answer to an approval does, or an import the window confirms.

**A project's Never without a card** (`rules/addNever`, step 23, WP-439): what is allowed everywhere is never asked about, so no
card could offer to refuse it in one project. The call can only refuse: the effect is no parameter, and the one place here that
writes a rule writes a `deny` of the project named, never a rule for everywhere.

Each change to the rules, made here or by an answer, is told to every listener of `listen_changes` as
`notifications/settings/changed` with the rule's id in `rules` (`engine.settings`)."""
import shlex
from gettext import gettext as _
from typing import Any

from ..project_store import ProjectError
from ..rule_words import one_command_words
from ..tools.commands import first_words
from . import own
from .errors import ProjectRefusedError
from .projects import refused


def _fault(reason: str, words: str) -> ProjectRefusedError:
    return ProjectRefusedError(words, {'field': 'from', 'reason': reason})


class RuleCalls(own.Part):
    """The engine's calls on rules (`Engine` is made of this)."""

    def list_rules(self, params: Any = None) -> dict:
        """`rules/list`: every rule for everywhere, oldest first, or with `project`, a project's id, every one of that
        project's alone (none for an id no project has), or with `ofProjects` every one that is a project's, of whichever; only
        those of `kind`, and of `profile` ('' or 'mcp'), where given. So a caller that names no project is never given a
        project's rule as one for everywhere. Each says its `projectId`, and a project's allowance for a command the `folders`
        it was given for and those it holds in now (`holdsIn`)."""
        params = own.params('rules/list', self._in(params or {}))
        kind, profile = params.get('kind'), params.get('profile')
        rows = (self.rule_store.of_projects(kind, profile) if params.get('ofProjects')
                else self.rule_store.rules(kind, profile, params.get('project')))
        return self._out({'rules': [own.rule(row) for row in rows]})

    def delete_rule(self, params: Any) -> dict:
        """`rules/delete`: forget a rule; whether there was one."""
        params = own.params('rules/delete', self._in(params))
        rule_id = int(params['id'])
        return self._out({'deleted': bool(self.write(lambda: self.rule_store.remove(rule_id)))})

    def add_never(self, params: Any) -> dict:
        """`rules/addNever`, the window's alone: refuse something in one project (`project`, its id), in any folder: what a rule
        that allows it everywhere names (`from.rule`, its id), or every command that begins with these words (`from.command`).
        `{rule, replaced}`: the project's rule as it is now, and whether it was an allowance of the project for the same thing,
        which becomes the Never. The rule for everywhere stays as it is. ProjectNotFoundError for a project that is gone;
        ProjectRefusedError for an archived one, as it takes no note, and with `data.reason` for what no Never is made of:
        `unknown`, a rule that is not there; `rule`, one that is no allowance of the person's own work for everywhere; `command`,
        words that begin no command. Nothing is then written."""
        params = own.params('rules/addNever', self._in(params))
        project_id, given = params['project'], params['from']
        store = self.rule_store

        def work() -> tuple:  # one job of the one writer: the project and the rule are there as the Never is written
            self.project_store.check_open(project_id)
            named = self._command(given['command']) if 'command' in given else self._allowed_everywhere(int(given['rule']))
            before = {row['id']: row['effect'] for row in store.rules(project_id=project_id)}
            rule_id = store.add(effect='deny', project_id=project_id, added_by='preferences', **named)
            return store.get(rule_id), before.get(rule_id) == 'allow'
        try:
            row, replaced = self.write(work)
        except ProjectError as exc:
            raise refused(exc) from None
        return self._out({'rule': own.rule(row), 'replaced': replaced})

    @staticmethod
    def _command(words: list) -> dict:
        """What a `command` rule of these words names, checked: they are how one command begins."""
        if not words or first_words(shlex.join(words)) != tuple(words):
            raise _fault('command', one_command_words())
        return {'kind': 'command', 'prefix': words}

    def _allowed_everywhere(self, rule_id: int) -> dict:
        """What the rule names, which allows it in the person's own work, everywhere."""
        row = self.rule_store.get(rule_id)
        if row is None:
            raise _fault('unknown', _('There is no such rule. It may have been removed meanwhile.'))
        if row['effect'] != 'allow' or row['project_id'] is not None or row['profile'] != '':
            raise _fault('rule', _('Only a rule that allows something everywhere can be made a Never of a project.'))
        return {'kind': row['kind'], **{name: row[name] for name in own.RULE_NAMES[row['kind']]}}
