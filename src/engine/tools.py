"""Tureen's own call on its tools, as the engine makes it in process: `tools/list`, the registered tools in MCP's
shape. Calling one is a run of kind `tool` (`tool_run`), started with `SendMessage`.

The tools are the registry's on the application's context the engine was made with (`context.tools`), outside MCP
servers' accepted tools among them (`tools.mcp`), the OS tools not (`ToolRegistry.listed`: reached by a typed call
alone until the New Agent, WP-180); an engine made without one has none. A tool's risk class is not listed: it is given for each call."""
from gettext import gettext as _
from typing import Any

from ..agent import presets
from ..agent.request import KIND as AGENT
from . import own
from .errors import SessionNotFoundError


class ToolCalls(own.Part):
    """The engine's call on tools (`Engine` is made of this)."""

    def list_tools(self, params: Any = None) -> dict:
        """`tools/list`: `{tools: [{name, title, description, inputSchema, outputSchema?, annotations?, outside?}]}`
        (the annotations of a tool that only looks things up: `readOnlyHint`; for an outside MCP server's tool,
        `outside`: its server's id and name, its own name there, and whether the server marks it read-only), in the
        order the tools were registered. With `contextId`, an agent session's tools switched on, in the order its settings name
        them: their request's `tools`, else its preset's default (`agent.presets.session_tools`), each still
        registered; a session of another kind has every tool, and a session there is not is refused. With `preset`, the
        tools that preset has on by default (`agent.presets.default_tools`), what a new agent session starts with; a
        preset there is not is refused."""
        params = own.params('tools/list', self._in(params or {}))
        registry = self.context.tools if self.context is not None else None
        names = registry.listed() if registry is not None else []
        if 'preset' in params:
            if params['preset'] not in presets.PRESETS:
                raise own.invalid(f"preset: no preset is named {params['preset']}", ('preset',))
            names = presets.default_tools(presets.PRESETS[params['preset']], registry) if registry is not None else []
        if 'contextId' in params:
            session = self.run_store.get_session(params['contextId'])
            if session is None:
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': params['contextId']})
            if registry is not None and session['kind'] == AGENT:
                names = [name for name in presets.session_tools(session['settings'], registry) if name in names]
        tools = registry.tool_set(names).mcp_tools() if registry is not None else []
        for tool in tools:
            found: Any = registry.get(tool['name']) if registry is not None else None
            if getattr(found, 'server_id', None) is not None:
                tool['outside'] = {'serverId': found.server_id, 'server': found.server_name,
                                   'tool': found.real_name, 'readOnly': bool(found.read_only_hint)}
        return self._out({'tools': tools})
