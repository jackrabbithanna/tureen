"""Tureen's own calls on saved agents (step 11, WP-271), as the engine makes them in process: listing and reading the
agents kept, putting one (new, or replacing one by its id, which renames it), deleting one, and importing one:
checked, then put unless the checks found something or it is only tried (`dryRun`).

A document is checked as it is loaded (`agent.saved.check`) against the tools the engine's context has, the settings
store and the saved recipes. One put is the person's own, saved in the window, and is not narrowed: it holds what the
person set, as a session's settings do; only the window puts one. One imported comes from elsewhere, and may only
narrow and tighten what every profile a run of it may have allows (`saved.RUN_PROFILES`), whoever imports it, as a
recipe's may for its own. A refusal names the field. Listing and reading are the Read class; deleting and importing write. Nothing reads a
saved agent when a run starts but the MCP server, for a client's (`agents/forClients` says of which). The built-in agents are in no store and in none of these calls (`saved.small_model`,
which the window and the command read there). Each change is told to every listener of `listen_changes` as
`notifications/agents/list_changed` with the agent's id."""
from gettext import gettext as _
from typing import Any, Optional

from .. import skill_choice
from ..agent import allowance, saved
from ..agent import recipe as recipes
from ..agent_store import NameTaken
from ..tools.registry import ToolRegistry
from . import own
from . import records as rec
from .errors import AgentNotFoundError, AgentRefusedError


def row(found: dict) -> dict:
    """An agent as a list shows it: its name and its words."""
    document = found['document']
    return {'id': found['id'], 'name': found['name'], 'description': document.get('description') or '',
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at'])}


def whole(found: dict) -> dict:
    """An agent with its document."""
    return {'id': found['id'], 'name': found['name'], 'document': found['document'], 'format': found['format'],
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at'])}


def _taken(name: str) -> dict:
    return recipes.finding('name', _('{field}: another agent is named {name}.').format(field='name', name=name))


class AgentCalls(own.Part):
    """The engine's calls on saved agents (`Engine` is made of this)."""

    def _agent_checked(self, document: Any, imported: bool = False, agent_id: Optional[str] = None,
                       held: Optional[str] = None) -> list:
        """What the checks find in a document: for one imported, for every profile a run of it may have; for one put
        in place of the agent `agent_id`, with the name that one has allowed; `held`, a name allowed for one of no such agent's
        (a project's default, which may be a built-in's: `engine.project_defaults`)."""
        stored = self.agent_store.get(agent_id) if agent_id is not None else None
        registry = self.context.tools if self.context is not None else None
        return saved.check(document, registry if registry is not None else ToolRegistry(), self.settings_store,
                           self.recipe_store, imported, stored['name'] if stored is not None else held)

    def _agent_put(self, document: dict, agent_id: Optional[str]) -> tuple:
        """Store a checked document; (its row, whether it is new), told."""
        try:
            found, created = self.write(lambda: self.agent_store.put(document, agent_id))
        except KeyError:
            raise AgentNotFoundError(_('There is no such agent.'), {'id': agent_id}) from None
        self._changed(own.AGENTS_CHANGED, {'agentIds': [found['id']]})
        return row(found), created

    def list_agents(self, params: Any = None) -> dict:
        """`agents/list`: every agent kept, by name: `{id, name, description, createdAt, updatedAt}`."""
        own.params('agents/list', self._in(params or {}))
        return self._out({'agents': [row(found) for found in self.agent_store.agents()]})

    def get_agent(self, params: Any) -> Optional[dict]:
        """`agents/get`: the agent of `id`, or of `name` (case set aside), with its document; null where there is
        none."""
        params = own.params('agents/get', self._in(params))
        found = self.agent_store.get(params['id']) if 'id' in params else self.agent_store.named(params['name'])
        return self._out(None if found is None else whole(found))

    def put_agent(self, params: Any) -> dict:
        """`agents/put`: keep a document as the person set it, new, or with `id` in place of that agent (renamed when
        its name is another); `{agent, created}`. AgentRefusedError when its checks find something or another agent
        has its name; AgentNotFoundError for an id no agent has."""
        params = own.params('agents/put', self._in(params))
        document = params['document']
        found = self._agent_checked(document, agent_id=params.get('id'))
        if found:
            raise AgentRefusedError(found[0]['message'], {'findings': found})
        try:
            made, created = self._agent_put(document, params.get('id'))
        except NameTaken as exc:
            taken = _taken(exc.name)
            raise AgentRefusedError(taken['message'], {'findings': [taken]}) from None
        return self._out({'agent': made, 'created': created})

    def delete_agent(self, params: Any) -> dict:
        """`agents/delete`: forget an agent; whether there was one. A session made from it keeps what it took."""
        params = own.params('agents/delete', self._in(params))
        deleted = bool(self.write(lambda: self.agent_store.delete(params['id'])))
        if deleted:
            self._changed(own.AGENTS_CHANGED, {'agentIds': [params['id']]})
        return self._out({'deleted': deleted})

    def agents_for_clients(self, params: Any = None) -> dict:
        """`agents/forClients`: what Preferences shows of the agents outside MCP clients may start (WP-360,
        `agent.allowance`): `agents`, each saved agent by name with what it would be allowed with now (`allowed`), its
        tools for files and commands by what they do (`reaches`) and whether it has an outside server's (`outside`);
        `entries`, those of `mcp_server.agents` in their order, each with how it stands (`state`), what is new of one
        widened since it was allowed (`new`), and the folder no longer granted (`missing`)."""
        own.params('agents/forClients', self._in(params or {}))
        around = allowance.Around(self)
        registry = self.context.tools if self.context is not None else None
        agents, saved_now = [], {held['id']: whole(held) for held in self.agent_store.agents()}
        for found in saved_now.values():
            reaches, outside = allowance.reaches(allowance.tools_of(found, around), registry)
            agents.append({'id': found['id'], 'name': found['name'], 'allowed': allowance.allowance(found, around),
                           'reaches': reaches, 'outside': outside})
        values, entries = allowance.profile_values(self), []
        for one in allowance.standings(self, around, saved_now):
            state, missing = allowance.state_of(self, one, values)
            entries.append({'agent': one.entry['agent'], 'folder': one.entry['folder'], 'folders': one.entry['folders'],
                            'state': state, **({'new': one.new} if state == allowance.WIDENED else {}),
                            **({'missing': missing} if missing is not None else {})})
        return self._out({'agents': agents, 'entries': entries})

    def import_agent(self, params: Any) -> dict:
        """`agents/import`: a document from elsewhere, checked as one that may only narrow and tighten for every
        profile a run of it may have, whoever imports it, and kept as a new agent when the checks find nothing; `{findings}`, and `agent` and
        `created` when it was kept. A name another agent has is a finding (case set aside, naming the agent as it is
        named). With `dryRun`, it is only checked: nothing is stored. Where nothing was found wrong, `skillsNotOn` has
        the skills it offers or loads that are not on here (`Engine._skills_not_on`), which its runs go without."""
        params = own.params('agents/import', self._in(params))
        document = params['document']
        found = self._agent_checked(document, imported=True)
        holder = None if found else self.agent_store.named(document['name'])
        if holder is not None:
            found = [_taken(holder['name'])]
        made: dict = {'findings': found}
        if not found and not params.get('dryRun'):
            try:
                made['agent'], made['created'] = self._agent_put(document, None)
            except NameTaken as exc:  # stored by another between the look and the write
                made['findings'] = [_taken(exc.name)]
        if not made['findings']:
            made.update(self._skills_not_on(skill_choice.wanted(document.get('skills'))))
        return self._out(made)
