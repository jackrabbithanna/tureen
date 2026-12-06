"""Whether Tureen runs in the Flatpak (CF4), and what that means for outside MCP servers and for the folders the agent
is given (WP-186). Headless, with nothing but the standard library, so that the MCP client (`mcp.client`) and a
command (`cli.folders`) can ask without loading anything else.

`in_flatpak` looks for the file every Flatpak sandbox has (`FLATPAK_INFO`) at each call. The engine refuses to keep a
stdio server on or to test one (`engine.servers`), the holder of connections refuses to start one
(`mcp.client.Servers`), and the page does not offer one (`widgets.mcp_servers`). The tests run in the Flatpak's build
folder, which has that file: they set `FLATPAK_INFO` to a file of their own, there or not.

**A granted folder in the Flatpak** (WP-186) is one of three places (`place`): the workspace (`WORKSPACE`, WP-185);
a folder chosen in the file dialog alone (`DIALOG`), which the Flatpak sees under the document portal's mount and not
at its real path; or a folder the Flatpak sees through a real mount, at its real path (`PERMISSION`), because the
user gave it a filesystem permission. The inner sandbox commands run in takes the workspace and a permission's folder
and cannot take a dialog's (D3): there the file tools work and there is no shell (`dialog_words`). The document
portal's mount (`doc_mounts`) is read from the environment the Flatpak gives (`XDG_RUNTIME_DIR/doc`, a link to
`/run/flatpak/doc` inside, as measured on 2026-12-06) and from the mounts of type `fuse.portal` in
`/proc/self/mountinfo` (`PORTAL_FS`, measured there at `/run/flatpak/doc`): no call on the bus, which could block a
tool. A permission given read-only shows as a mount that is read-only (`read_only`: `statvfs`'s `ST_RDONLY`, as
measured with `--filesystem=…:ro`).

**The real path** of a dialog's folder is the document portal's extended attribute `user.document-portal.host-path`
(`HOST_PATH`), which the portal sets on each document and on every file inside a folder document (xdg-desktop-portal's
`org.freedesktop.portal.Documents` interface, `GetHostPaths`: "The host filesystem path is also available in the
`user.document-portal.host-path` extended file attribute", version 5): read with one `getxattr`, never a call on the
bus (`host_path`). The file dialog adds its documents to the store as persistent ones, so a folder's document path
stays the same after Tureen or the session starts again.

**The mapping** between a real path and the path Tureen opens (`to_seen`, `to_real`) is by whole parts of the path,
after it is normalised, never by the prefix of its text: a table of (real, seen) pairs, the deepest first. A path no
pair holds is given back as it is. `tools.paths` keeps the daemon's table (the granted folders') and maps with these;
a command maps with the table `folders/list` gives."""
import os
import posixpath
from gettext import gettext as _
from typing import Iterable, Mapping, Optional

# The file every Flatpak sandbox has.
FLATPAK_INFO = '/.flatpak-info'
# The app's id where the environment does not give it (`FLATPAK_ID`).
APP_ID = 'io.github.jackrabbithanna.Tureen'
# The document portal's folder in the runtime folder, the type of its mount, and the attribute with a document's real
# path.
DOC, PORTAL_FS = 'doc', 'fuse.portal'
HOST_PATH = 'user.document-portal.host-path'
MOUNTINFO = '/proc/self/mountinfo'
# Where a granted folder lies in the Flatpak (`place`).
WORKSPACE, DIALOG, PERMISSION = 'workspace', 'dialog', 'permission'


def in_flatpak() -> bool:
    """Whether Tureen runs in the Flatpak, by `FLATPAK_INFO`, read at each call."""
    return os.path.exists(FLATPAK_INFO)


def stdio_refused() -> str:
    """Why a server over stdio is not started in the Flatpak, in words."""
    return _('In the Flatpak, Tureen reaches MCP servers over HTTP only: a server started over stdio would run '
             'outside the sandbox.')


def app_id(environ: Optional[Mapping[str, str]] = None) -> str:
    """The Flatpak's app id: `FLATPAK_ID`, else `APP_ID`."""
    environ = os.environ if environ is None else environ
    return environ.get('FLATPAK_ID') or APP_ID


def _unescaped(field: str) -> str:
    """A path as `/proc/self/mountinfo` writes it, its space, tab, newline and backslash as octal escapes, read back."""
    for code, mark in (('\\040', ' '), ('\\011', '\t'), ('\\012', '\n'), ('\\134', '\\')):
        field = field.replace(code, mark)
    return field


def doc_mounts(environ: Optional[Mapping[str, str]] = None, mountinfo: Optional[str] = None) -> tuple:
    """The document portal's mount, each form of it once (see the module): `XDG_RUNTIME_DIR/doc` as given and
    resolved, and every mount point of type `PORTAL_FS` in `mountinfo` (the text of `/proc/self/mountinfo`, read
    where None; nothing where it cannot be read)."""
    environ = os.environ if environ is None else environ
    found = []
    runtime = environ.get('XDG_RUNTIME_DIR', '')
    if os.path.isabs(runtime):
        given = os.path.join(runtime, DOC)
        found += [posixpath.normpath(given), os.path.realpath(given)]
    if mountinfo is None:
        try:
            with open(MOUNTINFO, encoding='utf-8', errors='surrogateescape') as file:
                mountinfo = file.read()
        except OSError:
            mountinfo = ''
    for line in mountinfo.splitlines():
        fields = line.split(' ')
        if '-' in fields[6:]:
            kind = fields[fields.index('-', 6) + 1:][:1]
            if kind == [PORTAL_FS] and len(fields) > 4 and fields[4].startswith('/'):
                found.append(_unescaped(fields[4]))
    return tuple(dict.fromkeys(found))


def _parts(path: str) -> list:
    return [part for part in posixpath.normpath(path).split('/') if part]


def _within(parts: list, folder: list) -> bool:
    return len(parts) >= len(folder) and parts[:len(folder)] == folder


def under_doc(path: str, mounts: Iterable[str]) -> bool:
    """Whether `path` is, or lies in, one of the document portal's `mounts`, part for part."""
    parts = _parts(path)
    return any(_within(parts, _parts(mount)) for mount in mounts)


def place(opened: str, workspace: Optional[str], mounts: Iterable[str]) -> str:
    """Where a granted folder lies in the Flatpak (see the module), from the path Tureen opens it at (`opened`,
    resolved), the Flatpak's `workspace` and the document portal's `mounts`: `WORKSPACE`, `DIALOG` or
    `PERMISSION`."""
    parts = _parts(opened)
    if workspace is not None and _within(parts, _parts(workspace)):
        return WORKSPACE
    return DIALOG if under_doc(opened, mounts) else PERMISSION


def host_path(opened: str) -> Optional[str]:
    """The real path of `opened`, a path under the document portal's mount, from its attribute `HOST_PATH`; None where
    it has none or it cannot be read, or it is not a full path (see the module)."""
    try:
        raw = os.getxattr(opened, HOST_PATH)
    except (OSError, AttributeError, ValueError):
        return None
    found = os.fsdecode(raw.rstrip(b'\0'))
    if not os.path.isabs(found) or '\0' in found:
        return None
    return posixpath.normpath(found)


def trust(given: str, opened: str) -> str:
    """A granted folder's trust in the Flatpak: read-only where the mount that holds `opened` (the path Tureen opens
    it at) is (`read_only`), else `given`."""
    return 'read_only' if read_only(opened) else given


def read_only(opened: str) -> bool:
    """Whether the mount that holds `opened` is read-only (`ST_RDONLY`): a filesystem permission given read-only;
    False where it cannot be told."""
    try:
        return bool(os.statvfs(opened).f_flag & os.ST_RDONLY)
    except (OSError, ValueError):
        return False


def _mapped(path: str, pairs: Iterable[tuple]) -> Optional[str]:
    """`path` taken from the first folder of `pairs` ((from, to) pairs) that holds it, part for part, to the other;
    None where none does. The deepest first."""
    parts = _parts(path)
    best = None
    for start, end in pairs:
        folder = _parts(start)
        if _within(parts, folder) and (best is None or len(folder) > len(best[0])):
            best = (folder, _parts(end))
    if best is None:
        return None
    return '/' + '/'.join(best[1] + parts[len(best[0]):])


def to_seen(path: str, views: Iterable[tuple]) -> str:
    """The path Tureen opens for the real `path`, by the table `views` of (real, seen) pairs (see the module); `path`
    itself, as given, where no pair holds it."""
    if not views or not isinstance(path, str) or not path.startswith('/'):
        return path
    found = _mapped(path, views)
    return path if found is None else found


def to_real(path: str, views: Iterable[tuple]) -> str:
    """The real path of `path`, a path Tureen opens, by the table `views` of (real, seen) pairs; `path` itself, as
    given, where no pair holds it."""
    if not views or not isinstance(path, str) or not path.startswith('/'):
        return path
    found = _mapped(path, [(seen, real) for real, seen in views])
    return path if found is None else found


def override_command(real: str, environ: Optional[Mapping[str, str]] = None) -> str:
    """The command a person types to give the Flatpak a filesystem permission for the folder `real`; Tureen never runs
    it."""
    quoted = real if all(mark.isalnum() or mark in '/._-+,@%' for mark in real) else "'" + real.replace("'", "'\\''") + "'"
    return f'flatpak override --user --filesystem={quoted} {app_id(environ)}'


def dialog_words(real: Optional[str], environ: Optional[Mapping[str, str]] = None) -> str:
    """Why commands do not run in a folder chosen in the file dialog, and what would let them: a filesystem permission
    for it, typed as a command (`real`, the folder's real path; None where it is not known), or the workspace."""
    said = _('Commands cannot run in this folder: it was chosen in the file dialog, and the Flatpak’s sandbox for '
             'commands can be given only folders Tureen sees at their real place. The file tools work here.')
    return said + ' ' + dialog_remedy(real, environ)


def dialog_remedy(real: Optional[str], environ: Optional[Mapping[str, str]] = None) -> str:
    """What would let commands run in a folder chosen in the file dialog, for a person (`dialog_words`): a
    filesystem permission for it (`real`, its real path; None where it is not known), or the workspace."""
    if real is None:
        return _('Its real place on this computer is not known. To run commands in it, give Tureen a '
                 'filesystem permission for the folder with flatpak override --user --filesystem=FOLDER '
                 '{app}, or work in the workspace.').format(app=app_id(environ))
    return _('To run commands here, give Tureen a filesystem permission for it by typing this in a '
             'terminal, then start Tureen again: {command}. Or work in the workspace.').format(
        command=override_command(real, environ))


def permission_words(read_only_mount: bool, where: Optional[str] = None) -> str:
    """Where commands run in a folder Tureen sees through a filesystem permission (`where`, else the Flatpak's
    sandbox's words), and, `read_only_mount`, that the permission is read-only."""
    said = where or _('Commands here run in the Flatpak’s sandbox, with the Flatpak runtime’s tools alone: a shell, '
                      'the usual text tools and Python, but no git and no compiler.')
    if read_only_mount:
        said += ' ' + _('Tureen’s permission for this folder is read-only, so neither commands nor the file tools can '
                        'change it.')
    return said
