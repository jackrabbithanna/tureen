"""Tureen's own calls on the remembered answers to approvals, as the engine makes them in process: listing them and
removing one. No call adds a rule: an answer to an approval does, an import the window confirms, or Preferences.

Each change to the rules, made here or by an answer, is told to every listener of `listen_changes` as
`notifications/settings/changed` with the rule's id in `rules` (`engine.settings`)."""
from typing import Any

from . import own


class RuleCalls(own.Part):
    """The engine's calls on rules (`Engine` is made of this)."""

    def list_rules(self, params: Any = None) -> dict:
        """`rules/list`: every rule for everywhere, oldest first, or with `project`, a project's id, every one of that
        project's alone (none for an id no project has); only those of `kind`, and of `profile` ('' or 'mcp'), where given.
        So a caller that names no project is never given a project's rule as one for everywhere. Each says its `projectId`,
        and a project's allowance for a command the `folders` it was given for and those it holds in now (`holdsIn`)."""
        params = own.params('rules/list', self._in(params or {}))
        rows = self.rule_store.rules(params.get('kind'), params.get('profile'), params.get('project'))
        return self._out({'rules': [own.rule(row) for row in rows]})

    def delete_rule(self, params: Any) -> dict:
        """`rules/delete`: forget a rule; whether there was one."""
        params = own.params('rules/delete', self._in(params))
        rule_id = int(params['id'])
        return self._out({'deleted': bool(self.write(lambda: self.rule_store.remove(rule_id)))})
