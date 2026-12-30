"""The command line's commands by name, and which branch of the launcher (`tureen.in`) the arguments go to. It
imports nothing, as the launcher reads it before anything else is loaded.

`COMMANDS` is the one list: the parser (`cli.main`) registers a module of this package for each name, and the
launcher sends each to the command line. A later command adds its module and its name here."""

COMMANDS = ('agents', 'chat', 'collections', 'decide', 'diagram', 'history', 'hosts', 'image', 'memory', 'models', 'projects', 'recipe', 'revert', 'rules', 'run', 'search', 'settings', 'skills', 'tools')
# The hidden command, in no help: the names a shell's completion offers (`cli.complete`).
COMPLETE = 'complete'
# The bridge an MCP client starts (`cli.bridge`): a branch of its own, before the parser, which has no module for it.
MCP = 'mcp'
# The desktop search's provider, which the bus starts (`search_provider`): a branch of its own, in no help.
SEARCH_PROVIDER = 'search-provider'
# The one word the window takes (step 8, WP-210): `tureen quick-ask` alone opens quick ask, on the application running
# or in a start with no main window (`main.main`); with anything after it, the command line refuses it in words.
QUICK_ASK = 'quick-ask'
# The command line's own options with no command, which the window (GApplication) no longer takes: `--help` is the
# command line's, and GApplication's help stays at `--help-all` and `--help-gapplication`.
OPTIONS = ('-h', '--help', '--version')

DAEMON, COMMAND, WINDOW, BRIDGE, PROVIDER = 'daemon', 'command', 'window', 'bridge', 'provider'
# What a link the window opens begins with (`session_links`): the desktop hands one to `tureen %U`.
LINK = 'tureen:'
# What a file the desktop hands over begins with (`tureen %U`, Open With): the window attaches it (`open_files`).
FILE = 'file:'


def branch(arguments) -> str:
    """Where the launcher sends `arguments` (those after the program's name): `DAEMON` for `tureen daemon`; `BRIDGE`
    for `tureen mcp`; `PROVIDER` for `tureen search-provider`; `WINDOW` for `QUICK_ASK` alone, and with none, when
    the first is an option of GApplication's (any but `OPTIONS`), a link (`LINK`) or a file's URI (`FILE`), each in
    either case, which the window opens or refuses in words, with every argument after it; else `COMMAND`. That is a
    known command, `COMPLETE`, an option in `OPTIONS`, `QUICK_ASK` with anything after it, and every other first
    word, a bare path too: the window takes a file only as the desktop hands it over, as a URI. The command line says
    what is wrong with such a word."""
    if not arguments:
        return WINDOW
    first = arguments[0]
    if first == 'daemon':
        return DAEMON
    if first == MCP:
        return BRIDGE
    if first == SEARCH_PROVIDER:
        return PROVIDER
    if first == QUICK_ASK:
        return WINDOW if len(arguments) == 1 else COMMAND
    if first[:len(LINK)].lower() == LINK or first[:len(FILE)].lower() == FILE:
        return WINDOW
    if first in COMMANDS or first == COMPLETE or first in OPTIONS:
        return COMMAND
    return WINDOW if first.startswith('-') and first != '-' else COMMAND


def looks_like_command(word: str) -> bool:
    """Whether a first word not in `COMMANDS` was meant as a command (a word in lower case: `tols`, `chats`) rather
    than a question (`"why is the sky blue"`, anything with a space or any other character)."""
    return bool(word) and word[0].isascii() and word[0].isalpha() and all(
        character.isascii() and (character.isalnum() or character == '-') for character in word) and word.islower()
