"""Tureen's own call on its tools, as the engine makes it in process: `tools/list`, the registered tools in MCP's
shape. Calling one is a run of kind `tool` (`tool_run`), started with `SendMessage`.

The tools are the registry's on the application's context the engine was made with (`context.tools`), outside MCP
servers' accepted tools among them (`tools.mcp`); an engine made without one has none. The OS tools, the tools for
files and commands, are listed only where a default or a session names them (`ToolRegistry.listed`, `agent.presets`),
so that an agent's tab can show them; never with neither, which is what `tureen tools list`, `--tools all` and Tureen's
MCP server ask (that server leaves them out besides, `mcp.server`). `shell` is listed only where the daemon decided
commands can run (`presets.has_shell`). A tool's risk class is not listed: it is given for each call."""
from gettext import gettext as _
from typing import Any

from ..agent import presets
from ..agent.request import KIND as AGENT
from ..tools.registry import CLIENTS
from . import own
from .errors import SessionNotFoundError


class ToolCalls(own.Part):
    """The engine's call on tools (`Engine` is made of this)."""

    def list_tools(self, params: Any = None) -> dict:
        """`tools/list`: `{tools: [{name, title, description, inputSchema, outputSchema?, annotations?, outside?}]}`
        (the annotations of a tool that only looks things up: `readOnlyHint`; for an outside MCP server's tool,
        `outside`: its server's id and name, its own name there, whether the server marks it read-only, and whether a chat
        may use it, and why (`chat`, one of `tools.types.CHAT_USES`)), in the
        order the tools were registered. With `contextId`, an agent session's tools switched on, in the order its
        settings name them, as a run of it that names none gets them (`agent.presets.session_tools`: their request's
        `tools`, else the default of the preset they name, else the one default, the file tools left out where they
        name no working folder), each still registered and one an agent's run may name, and the tool that reads a project's plans only where the session is in one; a session of another kind has
        every tool, and a session there is not is refused. With `preset`, the tools that preset has on by default
        (`agent.presets.default_tools`, with the loop's own it has on): `agent`'s, the one default, what a new agent
        session starts with with a working folder, and `conductor`'s, what an old session that names it has; a preset
        there is not is refused. The search a model's host runs is listed with either alone, where it is on. With `clients`,
        the tools for outside MCP clients alone (`registry.CLIENTS`) are listed too: what Tureen's MCP server offers, and
        what the person switches on and off for it."""
        params = own.params('tools/list', self._in(params or {}))
        registry = self.context.tools if self.context is not None else None
        names = registry.listed((CLIENTS,) if params.get('clients') else ()) if registry is not None else []
        shell = presets.has_shell(self.containment)
        if 'preset' in params:
            if params['preset'] not in presets.PRESETS:
                raise own.invalid(f"preset: no preset is named {params['preset']}", ('preset',))
            names = presets.default_tools(presets.PRESETS[params['preset']], registry, shell,
                                          self.containment, agents=True) \
                if registry is not None else []
        if 'contextId' in params:
            session = self.run_store.get_session(params['contextId'])
            if session is None:
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': params['contextId']})
            if registry is not None and session['kind'] == AGENT:
                known = set(presets.listed(registry, shell, self.containment, agents=True))
                names = [name for name in presets.session_tools(session['settings'], registry) if name in known
                         and (name != presets.PROJECT_PLANS or session['project_id'] is not None)]
        tools = registry.tool_set(names).mcp_tools(hosted=bool(params)) if registry is not None else []
        for tool in tools:
            found: Any = registry.get(tool['name']) if registry is not None else None
            if getattr(found, 'server_id', None) is not None:
                tool['outside'] = {'serverId': found.server_id, 'server': found.server_name,
                                   'tool': found.real_name, 'readOnly': bool(found.read_only_hint),
                                   'chat': found.chat_use()}
        return self._out({'tools': tools})
