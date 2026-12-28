"""Tureen's own call on diagrams (step 20, WP-395), as the engine makes it in process: a Mermaid source drawn, or only
checked (`diagrams/draw`), for the window, the command and the tools alike. `diagrams.renderer` says how, and what it
bounds.

It writes nothing and asks nothing outside this computer. The call waits on its caller's own thread (a connection's calls
each have one, `server`), so a diagram that never ends holds up nobody but those who ask for one after it. The helper
that draws ends with the engine."""
from typing import Any

from ..diagrams.renderer import Renderer
from . import own


class DiagramCalls(own.Part):
    """The engine's call on diagrams (`Engine` is made of this)."""

    def _init_diagrams(self) -> None:
        self._diagrams = Renderer()

    def _stop_diagrams(self) -> None:
        self._diagrams.close()

    def draw_diagram(self, params: Any) -> dict:
        """`diagrams/draw`: `source` drawn in the colours of `scheme`, or, with `check`, whether it can be. A faulty diagram
        is a result, `error`, with its reason, line and hint, and never a refusal."""
        params = own.params('diagrams/draw', self._in(params))
        return self._out(self._diagrams.draw(params['source'], params['scheme'], params.get('check', False)))
