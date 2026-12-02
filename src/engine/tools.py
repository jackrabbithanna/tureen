"""Tureen's own call on its tools, as the engine makes it in process: `tools/list`, every registered tool in MCP's
shape. Calling one is a run of kind `tool` (`tool_run`), started with `SendMessage`.

The tools are the registry's on the application's context the engine was made with (`context.tools`); an engine
made without one has none. A tool's risk class is not listed: it is given for each call."""
from typing import Any

from . import own


class ToolCalls(own.Part):
    """The engine's call on tools (`Engine` is made of this)."""

    def list_tools(self, params: Any = None) -> dict:
        """`tools/list`: `{tools: [{name, title, description, inputSchema, outputSchema?}]}`, in the order the
        tools were registered. `contextId` is taken and changes nothing yet: a session's own set of tools is step
        4's, and until then every session has every tool."""
        own.params('tools/list', self._in(params or {}))
        registry = self.context.tools if self.context is not None else None
        tools = registry.tool_set(registry.names()).mcp_tools() if registry is not None else []
        return self._out({'tools': tools})
