"""`--folder` and `--allow-folder` (step 7, WP-184): the folders a command's run (`tureen run`) or a typed call
(`tureen tools call`) works in. A folder is never implied by the current directory (decision 7): only these options
give one.

**A path** is taken as the person typed it: made absolute against the terminal's working directory, then resolved,
every link and `..` followed (`resolved`), and that resolved path is what is shown and what is sent; the daemon
refuses one that resolves elsewhere by the time the run starts (`moved`). One that is no folder is bad arguments.
`--allow-folder` without `--folder` is bad arguments: the working folder comes first.

**A folder a grant holds** (itself, or the deepest granted folder above it, as `folders/list` gives them: `holder`)
is used under that grant, as the window's picker uses it. **For a run, a folder no grant holds** is asked about on the
terminal (`grant_for_run`), for this run alone: answered yes, it goes in the request's `runGrants`, which the daemon
checks as it checks a folder granted in the window and keeps with the run only, never in the list. Its refusals are
the engine's, in its words (`/`, Tureen's own folders, a path that moved); the home folder, or one that holds it, is
asked about a second time in the engine's words (`second_question`), and sent again with `homeConfirmed`. With no
terminal, or answered no, nothing is granted and the run is not started: refused, in words that say how to grant it
(Tureen's window, Preferences, Folders; no command grants a folder). `--yes` grants nothing: a grant is not a call's
question.

**For a typed call** (decision 6, typing is the approval) the folders must already be granted: one that is not is
refused in the same words, with nothing asked.

**In the Flatpak** (WP-186) a folder chosen in the window's file dialog is seen by Tureen at another path than its
real one: a path typed real or as Tureen sees it is taken the same way, mapped by the granted folders' paths as
`folders/list` gives them (`path`, the real one, and `seen`), and the real path is what is shown and sent
(`flatpak.to_seen`, `flatpak.to_real`). Natively nothing is mapped and the list is not read for it.

**The Flatpak's workspace** (WP-185) is made on first use by `folders/add` of its path, which the window's picker
calls. For a run (WP-237), `--folder` or `--allow-folder` naming it where it is not there yet makes it here, as the
path is first checked (`made_workspace`): the one place every later check of the path (the question, the engine's
check of `runGrants` as the run starts) finds it. It is then asked about as any folder no grant holds, and nothing
is written to the list. Any other missing folder is refused as before; a typed call makes nothing."""
import os
from gettext import gettext as _
from typing import NamedTuple, Optional

from .. import flatpak
from . import statuses
from .output import INDENT, PROGRAM, visible_line

# The reason of the daemon's refusal that asks the second question (`agent_folders.HOME`).
HOME = 'home'
YES, NO = 'y', 'n'


class Chosen(NamedTuple):
    """The folders the options gave, resolved: the working folder (None: none) and the further ones, each once."""
    working: Optional[str] = None
    allowed: tuple = ()

    @property
    def all(self) -> list:
        return [path for path in dict.fromkeys([self.working, *self.allowed]) if path is not None]


def add(parser, working: str, allowed: str):
    """Add `--folder PATH` (help `working`) and `--allow-folder PATH`, as often as wanted (help `allowed`)."""
    parser.add_argument('--folder', metavar=_('PATH'), help=working)
    parser.add_argument('--allow-folder', dest='allow_folder', action='append', default=[], metavar=_('PATH'),
                        help=allowed)


def resolved(given: str, views: tuple = ()) -> str:
    """`given` made absolute against the current directory and resolved, every link and `..` followed; real or seen,
    the real path by `views` (see the module)."""
    return flatpak.to_real(os.path.realpath(flatpak.to_seen(os.path.abspath(given), views)), views)


def listed(service) -> dict:
    """In the Flatpak, what `folders/list` gives (a Read call); natively nothing, and nothing is read."""
    if service is None or not flatpak.in_flatpak():
        return {}
    return service.call(lambda engine: engine.list_folders())


def views(service, listing: Optional[dict] = None) -> tuple:
    """In the Flatpak, the granted folders' (real, seen) pairs as `folders/list` gives them (see the module), from
    `listing` where given; natively none, and nothing is read."""
    listing = listed(service) if listing is None else listing
    return tuple((folder['path'], folder['seen']) for folder in listing.get('folders') or ()
                 if isinstance(folder, dict) and isinstance(folder.get('path'), str)
                 and isinstance(folder.get('seen'), str))


def made_workspace(output, given: str, path: str, place) -> Optional[bool]:
    """For a run in the Flatpak (WP-237): where `given`, made absolute, or `path`, the folder it resolves to, is the
    workspace `place` (as `folders/list` names it, compared as `folders/add` compares it) and the workspace is not
    there yet, it is made as `folders/add` makes it on first use (`tools.workspace.make`, mode 0o700; a link in its
    place refused). True when it was made, None once a refusal was said, False where `path` is no workspace to make.
    Nothing is granted: the folder is then asked about as any folder no grant holds."""
    if not isinstance(place, str) or place not in (os.path.normpath(os.path.abspath(given)), os.path.normpath(path)):
        return False
    if os.path.isdir(place) and not os.path.islink(place):
        return False
    from ..tools import workspace
    try:
        workspace.make(os.path.dirname(os.path.dirname(place)))
    except OSError as error:
        output.say(_('The workspace could not be made ({error}).').format(error=error.strerror or error))
        return None
    return True


def read(arguments, output, service=None, run: bool = False) -> Optional[Chosen]:
    """The folders the options give, resolved; None once what is wrong has been said (bad arguments): a further folder
    with no working folder, a path that is no folder. `service` gives the granted folders, for the Flatpak's paths.
    For a `run` in the Flatpak, the workspace named and not there yet is made first (`made_workspace`)."""
    if arguments.allow_folder and arguments.folder is None:
        output.say(_('--allow-folder needs --folder: the folder the run works in comes first.'))
        return None
    found = []
    listing = listed(service) if arguments.folder is not None else {}
    pairs = views(service, listing)
    place = listing.get('workspace') if run else None
    for given in [arguments.folder, *arguments.allow_folder] if arguments.folder is not None else []:
        if not given or '\0' in given:
            output.say(_('A folder is a path that is not empty.'))
            return None
        path = resolved(given, pairs)
        if place is not None:
            made = made_workspace(output, given, path, place)
            if made is None:
                return None
            if made:
                path = place
        if not os.path.isdir(flatpak.to_seen(path, pairs)):
            output.say(_('There is no folder at {path}.').format(path=visible_line(path)))
            return None
        found.append(path)
    if not found:
        return Chosen()
    return Chosen(found[0], tuple(path for path in dict.fromkeys(found[1:]) if path != found[0]))


def granted(service) -> list:
    """The granted folders, as `folders/list` gives them (a Read call)."""
    return list(service.call(lambda engine: engine.list_folders()).get('folders') or [])


def holder(folders: list, path: str) -> Optional[dict]:
    """The granted folder that holds `path` (resolved), the deepest where grants nest; None for none."""
    found = None
    for folder in folders:
        given = folder.get('path') if isinstance(folder, dict) else None
        if isinstance(given, str) and (path == given or path.startswith(given.rstrip('/') + '/')):
            if found is None or len(given) > len(found['path']):
                found = folder
    return found


def how_words() -> str:
    """How a folder is granted: in the window, as no command grants one."""
    return _('Grant it in Tureen’s window, under Folders in Preferences.')


def not_granted(output, path: str, terminal: bool = False) -> int:
    """Say that `path` is no granted folder and how to grant it (`terminal`: that a terminal could have granted it for
    a run); the status for a refusal."""
    said = _('{path} is not a granted folder.').format(path=visible_line(path))
    if terminal:
        said = _('{path} is not a granted folder, and there is no terminal here to ask whether to grant it for this '
                 'run.').format(path=visible_line(path))
        output.say(f'{said} {how_words()} ' + _('Or run the command on a terminal, where it is asked.'))
    else:
        output.say(f'{said} {how_words()}')
    return statuses.REFUSED


def must_be_granted(service, chosen: Chosen) -> Optional[int]:
    """For a typed call: None when a grant holds each folder; else the status for a refusal, said."""
    if not chosen.all:
        return None
    folders = granted(service)
    for path in chosen.all:
        if holder(folders, path) is None:
            return not_granted(service.output, path)
    return None


def grant_words() -> str:
    """What granting a folder at `ask` allows: the window's words."""
    return _('The agent may then list, search and read every file in it without asking, and change files there after '
             'asking once in each run. Its commands may run there as Preferences says under Folders, at the head of '
             'Commands.')


def _choices() -> list:
    from .approver import REJECT_ONCE
    return [(YES, 'yes', _('yes')), (NO, REJECT_ONCE, _('no'))]


def _asked(terminal, items: list) -> Optional[bool]:
    """Whether `items`, the question, was answered yes on `terminal` (Enter alone, the end of input or anything but
    y is no); None when a signal came (said: the status is the caller's to give)."""
    from . import files
    from .approver import prompt_line
    choices = _choices()
    items = [*items, *((INDENT, f'{key} = {words}') for key, _option, words in choices)]
    with files.interruptible():
        line = terminal.ask_line(items, prompt_line(choices))
    return isinstance(line, str) and line.strip().lower() == YES


def first_question(path: str) -> list:
    """The question that grants `path` for this run: its lines, as (lead, text)."""
    return [(f'{PROGRAM}: ', _('Grant this folder for this run only?')), (INDENT, visible_line(path)),
            (INDENT, grant_words()),
            (INDENT, _('It is not added to the granted folders: once the run has ended, it is granted no longer.'))]


def second_question(words: str) -> list:
    """The second question, for the home folder or one that holds it: the engine's words."""
    return [(f'{PROGRAM}: ', visible_line(words))]


def ask(output, questions: list) -> tuple:
    """Each of `questions` (each a question's lines) asked in turn on the terminal: (status or None, how many were
    answered yes). With no terminal, nothing is asked: (None, 0). A no ends the asking: said, the status for a
    refusal; a signal, 128 and its number."""
    from . import files
    from .approver import terminal as find_terminal
    asking = find_terminal(output)
    if asking is None:
        return None, 0
    count = 0
    try:
        for items in questions:
            try:
                yes = _asked(asking, items)
            except files.Interrupted as stopped:
                output.say(_('Stopped before anything was sent.'))
                return 128 + stopped.number, count
            if not yes:
                output.say(_('Nothing was granted, so the run was not started.'))
                return statuses.REFUSED, count
            count += 1
    finally:
        asking.close()
    return None, count


def grant_for_run(service, chosen: Chosen) -> tuple:
    """For a run: (status or None, the request's `runGrants`) once each folder no grant holds was asked about on the
    terminal and granted for this run (see the module); with no terminal, refused in words."""
    output = service.output
    folders = granted(service)
    needed = [path for path in chosen.all if holder(folders, path) is None]
    if not needed:
        return None, []
    status, count = ask(output, [first_question(path) for path in needed])
    if status is not None:
        return status, []
    if count < len(needed):
        return not_granted(output, needed[0], terminal=True), []
    return None, [{'path': path} for path in needed]


def home_refused(error, grants: list) -> Optional[str]:
    """The folder of `grants` the daemon's refusal `error` asks the second question about (its reason `home`, its
    `data.path` one of them not yet confirmed); None for any other refusal."""
    data = getattr(error, 'data', None)
    if not isinstance(data, dict) or data.get('reason') != HOME:
        return None
    named = data.get('path')
    return named if any(entry['path'] == named and not entry.get('homeConfirmed') for entry in grants) else None


def confirm_home(service, error, grants: list) -> tuple:
    """The second question, for the folder of `grants` the daemon refused as the home folder (`error`, its words
    shown): (status or None, `grants` with that folder confirmed)."""
    output = service.output
    named = home_refused(error, grants)
    status, count = ask(output, [second_question(str(error))])
    if status is not None:
        return status, grants
    if count < 1:
        output.say(str(error))
        return statuses.REFUSED, grants
    return None, [{**entry, 'homeConfirmed': True} if entry['path'] == named else entry for entry in grants]
