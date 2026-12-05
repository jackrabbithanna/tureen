"""Whether Tureen runs in the Flatpak (CF4), and what that means for outside MCP servers: none is started over stdio
there, since its program would run outside the sandbox. Headless, with nothing but the standard library, so that the
MCP client (`mcp.client`) can ask without loading anything else.

`in_flatpak` looks for the file every Flatpak sandbox has (`FLATPAK_INFO`) at each call. The engine refuses to keep a
stdio server on or to test one (`engine.servers`), the holder of connections refuses to start one
(`mcp.client.Servers`), and the page does not offer one (`widgets.mcp_servers`). The tests run in the Flatpak's build
folder, which has that file: they set `FLATPAK_INFO` to a file of their own, there or not.
"""
import os
from gettext import gettext as _

# The file every Flatpak sandbox has.
FLATPAK_INFO = '/.flatpak-info'


def in_flatpak() -> bool:
    """Whether Tureen runs in the Flatpak, by `FLATPAK_INFO`, read at each call."""
    return os.path.exists(FLATPAK_INFO)


def stdio_refused() -> str:
    """Why a server over stdio is not started in the Flatpak, in words."""
    return _('In the Flatpak, Tureen reaches MCP servers over HTTP only: a server started over stdio would run '
             'outside the sandbox.')
