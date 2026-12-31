"""`tureen history`: the sessions Tureen keeps, read from a terminal. `history list` makes one Read call,
`sessions/list`, and prints a session a row: its id (what `--continue`, `show` and `export` take), when it was
started, its kind and its title, newest first; without `--activity` the history's (origin `window`, the window's
sidebar), with it the activity's (origins `cli` and `mcp`, what commands and outside MCP clients did, their tool runs
among them), as the Activity window lists it. One page of the call:
`--limit` sessions, `LIMIT` without it and `MOST` at the most (the call's own bound); that there are older ones is
said on standard error, and `--json` gives the call's result, its `nextCursor` with it.

`history show ID` reads the session (`sessions/get`) and its runs (`sessions/read`, a page of `run_words.PAGE` runs
at a time, from the end) and prints each run as the reader folds its events (`reader.SessionReader.fold`): its prompt and
reply in full, one that cites documents or passages with its `[1]` and what each cites under it; reasoning, a tool call and its result each summarised on one line (a call's name, how it ended, its
arguments as the terminal's approver cuts them); a file's change (its path and counts), a command (and how it ended) and a git operation each on a line of their own
(`runner.ran_words`, as a run says them as it goes); the notes a run gives a person (uncommitted changes where it
started, the other edit format), each a line; a decision's state, its questions and the answers; an image's
prompt and the files it made, by id, type and size (`artifacts/read` of no bytes); a tool run's tool, arguments,
ending and result in full; an agent's plan as it last stood, once, under its agent's heading (WP-265); why a run
did not complete; why a plan was not approved (WP-285); and, last, the words of a run that ended with its plan's
steps left (WP-286). A session says where it is kept: in the history, or in the activity, made by a command or by an
MCP client. A file is never read whole. With `--json`, one JSON object: `{"session": sessions/get's record, "runs":
every run as sessions/read gives it, oldest first}`.

**Text from a session is a stranger's.** The lines that are the program's start at the start of a line (a session's
and a run's heading) or after `INDENT` (a label); what a session holds is on a label's line made one line and
cleaned (`cell_text`), or in a block under it whose every line starts two indents in, so that no stored reply can
make a line look like a heading or a label. The block is cleaned for a terminal and as written in a pipe, as an
answer is; on a terminal every line is broken to the width, a broken line going on further in.

`history plan ID` (WP-287, WP-335) reads an agent's session's plan as it stands (`sessions/plan` and
`sessions/planDocument`, two Read calls) and prints its plan document under a line with its version and what that is
(`run_words.plan_version_words`), one the agent cleared as that line alone; then the steps as the Plan panel shows them:
how many are done, "From an earlier run." where the newest run did not write them, their explanation, a line a step with
its mark; then each sub-agent's of the newest run under its name and state. `--version N` prints that version in the
document's place, one from a replaced turn too; a number the session does not keep is bad arguments. `--versions` lists
those kept instead, newest first. A session with neither document nor steps says so and ends with 0; a session of
another kind is bad arguments, as one not found is. With `--json`, the first call's result with the second's `document`
and `versions`.

`history changes ID [--run ID | --session] [--diff | --json]` (WP-377, `cli.changes`) lists the files a run of the session,
or the whole session, changed (`changes/diff`, a Read call).

`history compact ID [--keep WORDS] [--rebuild] [--dry-run]` (WP-344) compacts a chat or an agent's session as the window's
Compact… does (`sessions/compact`, a Write call): what the next request would hold and what else the dialog says first, from
a look at it (`dryRun`), then the compact followed to its end as any run a command starts is (`runner.Runner.follow`: its
step on standard error, Ctrl+C stopping it) and what came of it, in the timeline's words. With too little to compact it says so
and ends with 0, as a session with no plan does; while a run of the session works the compact is left to that run, which is said
and not waited for. `--undo` undoes the newest compact (`sessions/undoCompact`). A session of another kind is bad arguments, in the
engine's words. With `--json`, no look is made first, and one JSON object is printed: the call's answer, and with it, once a
summary was written, its figures as `compact` (`COMPACT_FIGURES` of its record, never its text).

`history export ID [--format markdown|json] [-o FILE]` asks the daemon to write the session out
(`sessions/export`, a Write call: a command Tureen's agent started is refused it) and reads the text back
(`artifacts/read`): to standard output (cleaned for a terminal), or with `-o` to a new file by `files`' rules (never
replaced, never through a link, a taken name numbered). A tool run is not exported, a command's or an MCP client's
session of them alike: `show --json` gives it whole."""
import json
import time
from gettext import gettext as _
from typing import Callable, Optional

from .. import run_words
from ..run_words import ending_words, state_words, when
from . import files, statuses
from .output import INDENT, cell_text, cut, visible_line, width_of, wrap

# How long another session's title is waited for (`title_now`).
TITLE_SECONDS = 2.0

# The kinds `--kind` takes: the history's (`history.LISTED`) and a tool run's (`history.ACTIVITY_KINDS`).
KINDS = ('chat', 'comparison', 'conversation', 'decision', 'image', 'agent', 'tool')
# The kinds a session of which is a conversation of turns, and those that export (`history.LISTED`).
TURNS = ('chat', 'comparison', 'conversation')
EXPORTED = ('chat', 'comparison', 'conversation', 'decision', 'image', 'agent')
HISTORY, ACTIVITY, OUTSIDE = 'window', 'cli', 'mcp'
# A recipe's run (`agent.request.RECIPE`), shown with its recipe's name and its steps.
RECIPE = 'recipe'
# The kind of an agent's session, the one kind that keeps a plan (`plan`).
AGENT = 'agent'
# The kinds of session a compact is made in (`engine.COMPACTED`).
COMPACTED = ('chat', AGENT)
# What `compact --json` gives of a summary's record (`agent.summary`), where it holds it.
COMPACT_FIGURES = ('tokens', 'usage', 'cost', 'writer', 'insteadOf', 'fitted', 'rebuilt', 'truncated')
# How many sessions `list` gives without `--limit`, and the most it may (`own.PAGE_MOST`).
LIMIT, MOST = 20, 100
# The most cells a summary takes (reasoning, a call's result, a question).
SUMMARY = 100
# The pattern of a file's name that `export -o` writes when it names a folder: `tureen-session-<date>-<time>.<ext>`.
PREFIX = 'tureen-session'
FORMATS = ('markdown', 'json')
CONTENT = INDENT * 2


def add(commands):
    history = commands.add_parser('history', help=_('List, show and export the sessions Tureen keeps'),
                                  description=_('The sessions Tureen keeps: the history, which the window shows, and '
                                                'the activity, what commands and MCP clients did.'))
    actions = history.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    history.set_defaults(run=None, parser=history)
    listing = actions.add_parser('list', help=_('List the sessions, newest first'),
                                 description=_('List the sessions of the history, newest first: the id that show, '
                                               'export and chat --continue take, when each was started, its kind '
                                               'and its title.'))
    listing.add_argument('--activity', action='store_true',
                         help=_('List what commands and MCP clients did instead, their tool runs among them'))
    listing.add_argument('--kind', choices=KINDS, metavar=_('KIND'),
                         help=_('Only sessions of this kind: {0}').format(', '.join(KINDS)))
    listing.add_argument('--limit', type=int, metavar=_('N'),
                         help=_('The most sessions to list, from 1 to {0}; {1} without it').format(MOST, LIMIT))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_sessions)
    show = actions.add_parser('show', help=_('Show a session'),
                              description=_('Show a session: each turn’s prompt and reply, and what each run did.'))
    show.add_argument('session', metavar=_('ID'), help=_('The session’s id, as tureen history list gives it'))
    show.add_argument('--json', action='store_true', help=_('Print the session and its runs as JSON'))
    show.set_defaults(run=show_session)
    plan = actions.add_parser('plan', help=_('Show a session’s plan'),
                              description=_('Show the plan of an agent’s session as it stands, and the plan of each '
                                            'sub-agent of its newest run.'))
    plan.add_argument('session', metavar=_('ID'), help=_('The session’s id, as tureen history list gives it'))
    which = plan.add_mutually_exclusive_group()
    which.add_argument('--version', type=int, metavar=_('N'),
                       help=_('Show this version of the plan document in place of the newest'))
    which.add_argument('--versions', action='store_true',
                       help=_('List the versions kept of the plan document, newest first'))
    plan.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    plan.set_defaults(run=show_plan)
    changes = actions.add_parser('changes', help=_('List the files a session’s runs changed'),
                                 description=_('List the files the file tools changed in the newest run of a session that '
                                               'changed something, and those that commands or git changed. Nothing is put '
                                               'back: tureen revert does that.'))
    changes.add_argument('session', metavar=_('ID'), help=_('The session’s id, as tureen history list gives it'))
    whose = changes.add_mutually_exclusive_group()
    whose.add_argument('--run', dest='run_id', metavar=_('ID'), help=_('The files of this run instead'))
    whose.add_argument('--session', dest='whole', action='store_true', help=_('The files of the whole session'))
    form = changes.add_mutually_exclusive_group()
    form.add_argument('--diff', action='store_true', help=_('Print each file’s changes after the list'))
    form.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    changes.set_defaults(run=show_changes)
    compact = actions.add_parser('compact', help=_('Compact a chat or an agent’s session'),
                                 description=_('Replace the older part of a chat or of an agent’s session, in what the '
                                               'model is sent, by a summary the model writes. Nothing is removed from the '
                                               'session. The request for the summary is made at the host’s price, without '
                                               'asking.'))
    compact.add_argument('session', metavar=_('ID'), help=_('The session’s id, as tureen history list gives it'))
    compact.add_argument('--keep', metavar=_('WORDS'), help=_('What the summary must not lose, in your words'))
    compact.add_argument('--rebuild', action='store_true',
                         help=_('Write the summary from the full history, and not from the earlier summary'))
    compact.add_argument('--dry-run', dest='dry_run', action='store_true',
                         help=_('Say what the next request would hold, and compact nothing'))
    compact.add_argument('--undo', action='store_true',
                         help=_('Undo the newest compact, while no message was sent and no run began since'))
    compact.add_argument('--json', action='store_true',
                         help=_('Print the call’s result as JSON, with the figures of the compact made'))
    compact.set_defaults(run=compact_session)
    export = actions.add_parser('export', help=_('Write a session out as Markdown or JSON'),
                                description=_('Write a session of the history out, as the window exports it: to '
                                              'standard output, or to a new file with -o.'))
    export.add_argument('session', metavar=_('ID'), help=_('The session’s id, as tureen history list gives it'))
    export.add_argument('--format', choices=FORMATS, default='markdown', metavar=_('FORMAT'),
                        help=_('markdown or json; markdown without it'))
    files.add_output(export, _('A new file, or a folder, to write the session to. Without it, standard output'))
    export.set_defaults(run=export_session)


# list

def list_sessions(arguments, service) -> int:
    output = service.output
    limit = LIMIT if arguments.limit is None else arguments.limit
    if not 1 <= limit <= MOST:
        output.say(_('--limit is a number from 1 to {0}.').format(MOST))
        return statuses.USAGE
    params: dict = {'origin': [ACTIVITY, OUTSIDE] if arguments.activity else HISTORY, 'limit': limit}
    if arguments.kind is not None:
        params['kinds'] = [arguments.kind]
    listed = service.call(lambda engine: engine.list_sessions(params))
    if arguments.json:
        output.json(listed)
        return statuses.OK
    rows = [[session.get('contextId'), when(session.get('createdAt')), session.get('kind'), session.get('title')]
            for session in listed.get('sessions') or []]
    if rows:
        output.table([_('ID'), _('Started'), _('Kind'), _('Title')], rows)
    elif arguments.activity:
        output.say(_('Nothing is in the activity.'))
    else:
        output.say(_('No session is in the history.'))
    if listed.get('nextCursor'):
        output.say(_('Only the newest {0} are listed; there are older ones.').format(limit))
    return statuses.OK


# show

def _session(service, session_id: str) -> Optional[dict]:
    """The session's record; None once it has been said that there is none."""
    found = service.call(lambda engine: engine.get_session({'contextId': session_id}))
    if found is None:
        from .runner import no_session_words
        service.output.say(no_session_words(session_id))
    return found


def read_runs(service, session_id: str) -> list:
    """Every run of the session, oldest first, as `sessions/read` gives them (`run_words.read_runs`)."""
    return run_words.read_runs(lambda params: service.call(lambda engine: engine.read_session(params)), session_id)


def show_session(arguments, service) -> int:
    output = service.output
    session = _session(service, arguments.session)
    if session is None:
        return statuses.USAGE
    runs = read_runs(service, arguments.session)
    if arguments.json:
        output.json({'session': session, 'runs': runs})
        return statuses.OK
    from ..engine.reader import SessionReader
    trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
    hosts = {host.get('id'): host.get('name') for host in
             service.call(lambda engine: engine.list_hosts()).get('hosts') or []}
    width = output.width() if output.terminal else None
    shown = Shown(session, lambda artifact_id: artifact_words(service, artifact_id), hosts,
                  titles(service))
    for line in shown.lines(trees):
        for fitted in fit(line, width):
            output.answer(fitted)
    return statuses.OK


def fit(line: str, width: Optional[int]) -> list:
    """`line` broken to `width` cells (None: not broken), each line after the first indented `INDENT` further than
    the line's own indent."""
    if width is None or width_of(line) <= width:
        return [line]
    stripped = line.lstrip(' ')
    lead = line[:len(line) - len(stripped)]
    rows = wrap(stripped, max(8, width - len(lead)), max(8, width - len(lead) - len(INDENT)))
    return [lead + rows[0]] + [lead + INDENT + row for row in rows[1:]]


def size_text(size: int) -> str:
    if size < 1024:
        return _('{0} bytes').format(size)
    if size < 1024 * 1024:
        return _('{0} KiB').format(f'{size / 1024:.1f}')
    return files.size_words(size)


def artifact_words(service, artifact_id: str) -> str:
    """A file a run holds, by its id, its media type and its size, asked of the daemon with none of its bytes."""
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import EngineError

    def asked(engine):
        try:
            return engine.read_artifact({'artifactId': artifact_id, 'length': 0})
        except ConnectionClosed:
            raise
        except EngineError:
            return None
    found = service.call(asked)
    if found is None:
        return _('{0} (its file is gone)').format(cell_text(artifact_id))
    return ' · '.join([cell_text(artifact_id), cell_text(found.get('mediaType')), size_text(int(found.get('size') or 0))])


def summary(text) -> str:
    """Text from a session on one line, cleaned, and cut to `SUMMARY` cells."""
    return cut(cell_text(text), SUMMARY)


def content_text(content) -> str:
    """The text of a message's or a result's content: as it is, or its text parts joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(part.get('text', '') for part in content if isinstance(part, dict) and part.get('type') == 'text')
    return '' if content is None else json.dumps(content, ensure_ascii=False)


def block(text: str, lead: str) -> list:
    """`text` as lines each starting with `lead`, its blank lines at the start and the end dropped: every kind of line
    break starts a line, so none can start where the program's lines start."""
    lines = str(text or '').splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return [(lead + line).rstrip() for line in lines]


def title_now(engine, session_id: str) -> Optional[str]:
    """Another session's title as it is now, on one line, every mark visible; None where it is gone or could not be read in time. A line says less without it,
    and nothing else is lost: nothing is said of the failure."""
    from ..engine.errors import EngineError
    try:
        session = engine.get_session({'contextId': session_id}, timeout=TITLE_SECONDS)
    except (EngineError, ValueError):
        return None
    return visible_line(session.get('title') or '') if session is not None else None


def titles(service) -> Callable[[str], Optional[str]]:
    """`title_now` for one print, each session read once."""
    found: dict = {}

    def titled(session_id: str) -> Optional[str]:
        if session_id not in found:
            found[session_id] = title_now(service.engine(), session_id)
        return found[session_id]
    return titled


class Shown:
    """The lines `show` prints for a session: its heading, then each run's (`lines`). `artifact(id)` gives a file's
    words; `hosts` the hosts' names by their ids, for a host the run's request does not name;
    `titled(id)` another session's title as it is now, None for one that is gone."""

    def __init__(self, session: dict, artifact: Callable[[str], str], hosts: Optional[dict] = None,
                 titled: Optional[Callable[[str], Optional[str]]] = None):
        self.session, self.artifact, self.hosts, self.titled = session, artifact, hosts or {}, titled
        self.kind = session.get('kind')
        # The run's sub-agents by id (`run_words.agents`), and those headed already: one announced again goes on
        # under its heading.
        self.agents: dict = {}
        self.headed: set = set()

    def lines(self, trees: list) -> list:
        session = self.session
        made = [_('Session {0}').format(cell_text(session.get('contextId'))),
                INDENT + _('Title: {0}').format(cell_text(session.get('title'))),
                INDENT + _('Kind: {0}').format(cell_text(self.kind)),
                INDENT + (_('In the history') if session.get('origin') == HISTORY else
                          _('In the activity: made by an MCP client') if session.get('origin') == OUTSIDE else
                          _('In the activity: made by a command')),
                INDENT + _('Started {0}, last active {1}').format(when(session.get('createdAt')),
                                                                 when(session.get('updatedAt')))]
        if not trees:
            made += ['', _('No run is kept in this session.')]
        # What undid a compact is no entry of its own: it is said under the compact (WP-342).
        undone = run_words.undone(tree for _run, tree in trees)
        trees = [(run, tree) for run, tree in trees if tree['fields'].get('taskId') not in undone.values()]
        for number, (run, tree) in enumerate(trees, 1):
            made.append('')
            made += self.run(number, run, tree)
            if tree['fields'].get('taskId') in undone:
                made.append(INDENT + run_words.undone_words())
        return made

    # A run.

    def run(self, number: int, row: dict, tree: dict) -> list:
        fields = tree['fields']
        self.agents, self.headed = {agent.id: agent for agent in run_words.agents(tree)}, set()
        heading = _('Turn {0}') if self.kind in TURNS else _('Run {0}')
        if run_words.is_compact(fields):
            heading = _('Compact {0}')  # between runs, no run of the agent's (WP-337)
        made = [' · '.join([heading.format(number), when(row.get('created_at')), state_words(fields)])]
        error = fields.get('error') or (fields.get('statusMessage') if fields.get('state') == 'rejected' else None)
        record = fields.get('request') or row.get('request') or {}
        target = record.get('target') if isinstance(record.get('target'), dict) else None
        # A run that planned first with the planner's model says that model, and its note where the orchestrator's
        # took over (WP-289).
        target = run_words.first_model(tree) or target
        if record.get('kind') == RECIPE:
            made.append(INDENT + _('{0}: {1}').format(_('Recipe'), cell_text((record.get('recipe') or {}).get('name')
                                                                            or (record.get('document') or {}).get('name'))))
        if target:
            made.append(INDENT + _('Model: {0} on {1}').format(
                cell_text(target.get('model')),
                cell_text(target.get('hostName') or self.hosts.get(target.get('hostId')) or target.get('hostId'))))
        # The run's first agent's plan as it last stood (WP-265), once, under the run's heading.
        made += self.plan(run_words.plan_of(tree['children']), INDENT)
        if self.kind == 'tool':
            made += self.tool_run(record, tree)
        else:
            for stretch in tree['children']:
                made += self.items(stretch['children'], record, INDENT)
        if error and fields.get('state') != 'finished':
            made.append(INDENT + _('Why: {0}').format(summary(error)))
        # A plan not approved (WP-285): why, in the words of its closing's figure, before how far the plan came.
        missing = (fields.get('figures') or {}).get('planNotApproved')
        if isinstance(missing, str) and missing:
            from ..agent.plan_first import unapproved_words
            made.append(INDENT + unapproved_words(missing))
        # The run's first agent's plan with steps left at the run's end (WP-286), after how it ended.
        planned = run_words.plan_ended_words(tree)
        if planned:
            made.append(INDENT + planned)
        return made

    # What a run holds.

    def items(self, items: list, record: dict, lead: str) -> list:
        from .runner import step_lead, step_words
        made: list = []
        for item in items:
            kind, fields = item['kind'], item['fields']
            if kind == 'message' and fields.get('role') == 'user' and 'steps' in (record.get('document') or {}):
                # A steps recipe's message is its name, said above: only its files.
                made += [lead + _('Attached: {0}').format(self.artifact(artifact))
                         for artifact in fields.get('artifacts') or []]
            elif kind == 'message':
                made += self.message(fields, lead)
            elif kind == 'reasoning' and fields.get('text'):
                made.append(lead + _('Reasoning: {0}').format(summary(fields['text'])))
            elif kind == 'tool_call':
                made += self.call(fields, record, lead)
                # What the call started, under it: a sub-agent's work (WP-257), a server's question put to nobody.
                made += self.items(item['children'], record, lead + INDENT)
            elif kind == 'interrupt':
                made += self.question(fields, lead)
            elif kind == 'step' and step_lead(fields.get('name')) != step_words(fields.get('name')):
                # A recipe's step, by its number and its tool's title, over what it holds.
                made.append(lead + step_words(fields.get('name')))
                made += self.items(item['children'], record, lead + INDENT)
            elif kind == 'step':  # an agent's turn: what it holds, in its place
                made += self.items(item['children'], record, lead)
            elif kind == 'subagent' and isinstance(elicited(fields), dict):
                made += self.elicited(fields, lead)
            elif kind == 'subagent' and isinstance(started(fields), dict):
                # An outside server's start for the run: by its server, and why it did not start where it did not.
                made.append(lead + _('Starting the MCP server {0}').format(summary(started(fields).get('server')
                                                                                   or fields.get('name') or '')))
                if fields.get('error'):
                    made.append(lead + INDENT + _('Why: {0}').format(summary(fields['error'])))
            elif kind == 'subagent' and fields.get('subagentRunId') in self.agents:
                made += self.agent(item, record, lead)
            elif kind == 'subagent':
                made.append(lead + _('Subagent {0}').format(summary(fields.get('name') or fields.get('subagentRunId'))))
                made += self.items(item['children'], record, lead + INDENT)
                if fields.get('error'):
                    made.append(lead + INDENT + _('Why: {0}').format(summary(fields['error'])))
            elif kind == 'custom' and run_words.asked_for(fields):
                # A compact the person asked for: its figures, never the summary's text.
                made += [lead + line for line in run_words.summary_words(fields['value']).splitlines()]
            elif kind == 'custom' and (trimmed := run_words.trimmed_words(fields)) is not None:
                made.append(lead + trimmed)
            elif kind == 'custom':
                from .runner import note_text
                said = note_text({'type': 'CUSTOM', 'name': fields.get('name'), 'value': fields.get('value')})
                if said is not None:
                    made.append(lead + _('Note: {0}').format(summary(said)))
        return made

    def agent(self, item: dict, record: dict, lead: str) -> list:
        """A sub-agent the model started (WP-262), under the call that started it: once headed by its name (and its
        recipe's), its state and its turns (its last item's: `run_words.agents`), and its plan as it last stood
        (WP-265); its work, each time it was announced, under that heading."""
        fields = item['fields']
        agent = self.agents[fields['subagentRunId']]
        made: list = []
        if agent.id not in self.headed:
            self.headed.add(agent.id)
            name = ' · '.join(summary(part) for part in (agent.name, agent.recipe) if part)
            made.append(lead + _('Sub-agent {0}: {1}').format(name, ' · '.join(
                (run_words.agent_state_words(agent.state), run_words.turns_words(agent.turns)))))
            made += self.plan(run_words.plan_of(agent.items, agent.id), lead + INDENT)
        made += self.items(item['children'], record, lead + INDENT)
        # Why it failed, once, after the work of the item where it failed: the agent's last.
        if agent.error and item is agent.items[-1]:
            made.append(lead + INDENT + _('Why: {0}').format(summary(agent.error)))
        return made

    @staticmethod
    def plan(content, lead: str) -> list:
        """An agent's plan as it last stood (WP-265), as `tureen run` says the whole: `Plan:`, then a line a step,
        its mark and its text; none for no plan."""
        lines = run_words.plan_lines(content)
        return [lead + _('Plan:'), *(lead + INDENT + cell_text(line) for line in lines)] if lines else []

    def message(self, fields: dict, lead: str) -> list:
        made: list = []
        ended = run_words.told(fields)
        if ended is not None:
            # The run's words to its agent that a sub-agent ended, not the user's.
            agent = self.agents.get(ended)
            return [lead + _('Note: {0}').format(run_words.told_words(summary(agent.name if agent else ended)))]
        if fields.get('role') == 'user' and fields.get('owner'):
            # A sub-agent's task, or what its parent sent it: the run's words, not the user's.
            agent = self.agents.get(fields['owner'])
            label = _('Sent to {0}:').format(summary(agent.name if agent else fields['owner']))
        elif fields.get('role') == 'user':
            label = _('State:') if self.kind == 'decision' else _('Prompt:')
        elif fields.get('name'):
            label = _('Reply from {0}:').format(summary(fields['name']))
        else:
            label = _('Reply:')
        said, found = str(fields.get('text') or ''), []
        ours = (fields.get('metadata') or {}).get('tureen')
        if fields.get('role') != 'user' and isinstance(ours, dict) and ours.get('citations'):
            from .. import citations
            found = citations.marks(said, ours['citations'])
            said = citations.numbered(said, found)
        text = block(said, lead + INDENT)
        if text:
            made += [lead + label, *text]
        if found:
            # What its `[1]` cite, a line each, and the words quoted.
            made.append(lead + _('Cited:'))
            for number, heading, url, quotes in citations.listed(found):
                made.append(lead + INDENT + cell_text(' · '.join(filter(None, (f'[{number}] {heading}', url)))))
                for words, cut_off in quotes:
                    made += block(words.strip() + (' […]' if cut_off else ''), lead + INDENT * 2)
        made += [lead + _('Attached: {0}').format(self.artifact(artifact)) for artifact in fields.get('artifacts') or []]
        return made

    def call(self, fields: dict, record: dict, lead: str) -> list:
        from .approver import arguments_shown
        name = fields.get('name')
        if self.kind == 'decision' and name == 'decide':
            return self.answers(fields, record, lead)
        if self.kind == 'image' and name == 'generate_image':
            return self.images(fields, lead)
        made = [lead + _('Tool call {0} ({1}): {2}').format(summary(name), ending_words(fields),
                                                            arguments_shown(fields.get('arguments'))[0])]
        made += came_from(fields, lead + INDENT) + ran(fields, lead + INDENT, self.titled)
        result = content_text(fields.get('result'))
        if result.strip():
            made.append(lead + INDENT + _('Result: {0}').format(summary(result)))
        made += [lead + INDENT + _('File: {0}').format(self.artifact(artifact))
                 for artifact in fields.get('artifacts') or []]
        return made

    def answers(self, fields: dict, record: dict, lead: str) -> list:
        """A decision's questions, each with its answer: the host's answer as it came, the value of its type."""
        asked = record.get('questions')
        questions: dict = asked if isinstance(asked, dict) else {}
        try:
            given = json.loads(fields.get('result') or 'null')
        except (TypeError, ValueError):
            given = None
        answers = given.get('answers') if isinstance(given, dict) else None
        found: dict = answers if isinstance(answers, dict) else {}
        made = [lead + _('Answers:')]
        for name in [*questions, *(name for name in found if name not in questions)]:
            made.append(lead + INDENT + f'{summary(name)}: {summary(answer_text(found.get(name)))}')
        return made + self.ended(fields, lead)

    def images(self, fields: dict, lead: str) -> list:
        """An image run's call: what the host said beside its images, and each image it made."""
        said = block(content_text(fields.get('result')), lead + INDENT)
        made = [lead + _('Reply:'), *said] if said else []
        made += [lead + _('Image: {0}').format(self.artifact(artifact)) for artifact in fields.get('artifacts') or []]
        return made + self.ended(fields, lead)

    def ended(self, fields: dict, lead: str) -> list:
        """How a run's own call ended, when it did not end well."""
        if fields.get('ending') in (None, 'ok') and fields.get('state') == 'answered':
            return []
        return [lead + _('How the call ended: {0}').format(ending_words(fields))]

    def elicited(self, fields: dict, lead: str) -> list:
        """A server's question that was put to nobody (WP-159): who asked, its words, and how it was answered: by
        the model, or declined, saying why."""
        from .approver import form_answer_words
        asked = elicited(fields) or {}
        made = [lead + _('Question from the MCP server {0}, during its tool {1}').format(
            summary(asked.get('server') or ''), summary(asked.get('tool') or ''))]
        if asked.get('words'):
            made.append(lead + INDENT + _('The server’s words: {0}').format(summary(asked['words'])))
        given = fields.get('result')
        result: dict = given if isinstance(given, dict) else {}
        if fields.get('error'):
            made.append(lead + INDENT + _('Answer: {0}').format(form_answer_words('decline')))
            made.append(lead + INDENT + _('Why: {0}').format(summary(fields['error'])))
        elif result.get('action'):
            made.append(lead + INDENT + _('Answered by the model: {0}').format(form_answer_words(result['action'])))
            if isinstance(result.get('content'), dict):
                made.append(lead + INDENT + _('Sent: {0}').format(summary(json.dumps(result['content'],
                                                                                   ensure_ascii=False))))
        return made

    def question(self, fields: dict, lead: str) -> list:
        made = [lead + _('Asked: {0}').format(summary(fields.get('message') or fields.get('reason')))]
        given = fields.get('payload')
        payload: dict = given if isinstance(given, dict) else {}
        server = (fields.get('metadata') or {}).get('elicitation')
        if isinstance(server, dict) and server.get('words'):
            made.append(lead + INDENT + _('The server’s words: {0}').format(summary(server['words'])))
        if isinstance(server, dict) and payload.get('action'):
            from .approver import form_answer_words
            made.append(lead + INDENT + _('Answer: {0}').format(form_answer_words(str(payload['action']))))
            if isinstance(payload.get('content'), dict):
                made.append(lead + INDENT + _('Sent: {0}').format(summary(json.dumps(payload['content'],
                                                                                   ensure_ascii=False))))
        elif isinstance(payload.get('answers'), list):
            # The agent's questions (WP-290): each with its answer, as the card says them.
            asked = run_words.asked_questions(fields.get('metadata')) or []
            made += [lead + INDENT + _('Answer: {0}').format(summary(line))
                     for line in run_words.answer_lines(asked, payload)]
        elif payload.get('optionId'):
            # The option by its name, as the question offered it and its card says it; else by its id.
            name = next((option.get('name') for option in fields.get('options') or () if isinstance(option, dict)
                         and option.get('optionId') == payload['optionId'] and option.get('name')), None)
            made.append(lead + INDENT + _('Answer: {0}').format(summary(name or payload['optionId'])))
            if isinstance((fields.get('metadata') or {}).get('planApproval'), dict) \
                    and isinstance(payload.get('message'), str) and payload['message'].strip():
                # The words a plan was sent back with (WP-285), which the run took as the person's message.
                made.append(lead + INDENT + _('Words: {0}').format(summary(payload['message'])))
        elif fields.get('state') == 'open':
            made.append(lead + INDENT + _('Not answered yet'))
        else:
            made.append(lead + INDENT + _('Not answered'))
        return made

    def tool_run(self, record: dict, tree: dict) -> list:
        """A tool run: its tool, its arguments, how its call ended and its result in full."""
        from .approver import arguments_shown
        calls = [item['fields'] for stretch in tree['children'] for item in stretch['children']
                 if item['kind'] == 'tool_call']
        call = calls[0] if calls else {}
        # The result's text as the run gave it (`RUN_FINISHED.result`, what `tools call` prints), else the call's.
        finished = [stretch['fields'].get('result') for stretch in tree['children']]
        given = next((found['text'] for found in reversed(finished)
                      if isinstance(found, dict) and isinstance(found.get('text'), str)), None)
        arguments = call.get('arguments') or json.dumps(record.get('arguments') or {}, ensure_ascii=False)
        made = [INDENT + _('Tool: {0}').format(summary(call.get('name') or record.get('name'))),
                INDENT + _('Arguments: {0}').format(arguments_shown(arguments)[0])]
        made += came_from(call, INDENT) + ran(call, INDENT, self.titled)
        if call:
            made.append(INDENT + _('Ending: {0}').format(ending_words(call)))
        result = block(given if given is not None else content_text(call.get('result')), CONTENT)
        if result:
            made += [INDENT + _('Result:'), *result]
        made += [INDENT + _('File: {0}').format(self.artifact(artifact)) for artifact in call.get('artifacts') or []]
        return made


def _tureens(fields: dict) -> dict:
    found = run_words.ours(fields)
    return found if isinstance(found, dict) else {}


def elicited(fields: dict):
    """What a server's question put to nobody keeps on its subagent (`tools.questions.KEY`), or None."""
    return _tureens(fields).get('elicitation')


def started(fields: dict):
    """What an outside MCP server's start for a run keeps on its subagent (`tools.starting.START`), or None."""
    return _tureens(fields).get('serverStart')


def came_from(fields: dict, lead: str) -> list:
    """A call of an outside server's tool: a line naming the server and the tool's own name there, as the record
    kept them (`executor.outside_of`); none for Tureen's own."""
    found = _tureens(fields).get('outside')
    if not isinstance(found, dict):
        return []
    return [lead + _('From outside Tureen: the server {0}, its tool {1}').format(summary(found.get('server') or ''),
                                                                               summary(found.get('tool') or ''))]


def ran(fields: dict, lead: str, titled: Optional[Callable[[str], Optional[str]]] = None) -> list:
    """An OS tool's file, command or git step: a line saying what it changed or ran (`runner.ran_words`: the file
    and its counts, the command or the git operation and how it ended; or why it
    wrote nothing over a file that changed), as the run said it; none for another call."""
    from .runner import ran_words
    said = ran_words(fields.get('name'), fields.get('arguments'), _tureens(fields).get('facts'), titled)
    return [lead + _('Step: {0}').format(said)] if said else []


def answer_text(answer) -> str:
    """A decision host's answer to one question, as it came: the value of its type, or that it was refused or not
    given; else the answer as JSON."""
    if answer is None:
        return _('not answered')
    if isinstance(answer, dict):
        kind = answer.get('type')
        if kind == 'refusal':
            return _('refused')
        if isinstance(kind, str) and kind in answer:
            value = answer[kind]
            if isinstance(value, float):
                return f'{value:.2f}'
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return json.dumps(answer, ensure_ascii=False)


# plan

def show_plan(arguments, service) -> int:
    output = service.output
    session = _session(service, arguments.session)
    if session is None:
        return statuses.USAGE
    if session.get('kind') != AGENT:
        output.say(_('A session of the kind {0} has no plan: only an agent’s session keeps one.').format(
            cell_text(session.get('kind'))))
        return statuses.USAGE
    asked = {'contextId': arguments.session}
    found = service.call(lambda engine: engine.session_plan(asked))
    read = service.call(lambda engine: engine.session_plan_document(asked))
    document, versions = read['document'], read['versions']
    if arguments.version is not None:
        document = None
        if any(row['version'] == arguments.version for row in versions):
            document = service.call(lambda engine: engine.session_plan_document(
                {**asked, 'version': arguments.version}))['document']
        if document is None:
            output.say(_('This session keeps no version {0} of a plan document.').format(arguments.version))
            return statuses.USAGE
    if arguments.json:
        output.json({**found, 'document': document, 'versions': versions})
        return statuses.OK
    if arguments.versions:
        if versions:
            output.table([_('Version'), _('Written'), _('Size'), _('What it is')],
                         version_rows(versions, found.get('approval')))
        else:
            output.say(_('This session has no plan document.'))
        return statuses.OK
    if document is None:
        # The newest that stands, where the agent cleared the document with it: its line alone.
        document = next((row for row in versions if not row['superseded']), None)
    if arguments.version is None and not (document or {}).get('text') \
            and not run_words.plan_steps(found.get('plan')):
        output.say(_('This session has no plan.'))
    width = output.width() if output.terminal else None
    for line in plan_shown(found, document):
        for fitted in fit(line, width):
            output.answer(fitted)
    return statuses.OK


def show_changes(arguments, service) -> int:
    from . import changes
    return changes.show(arguments, service)


def version_rows(versions: list, approval: Optional[dict]) -> list:
    """A row a version of the plan document kept (`sessions/planDocument`'s `versions`): its number, when it was written,
    its size and what it is, in the words of the window's list of them."""
    newest = next((row['version'] for row in versions if not row['superseded']), None)
    approved = (approval or {}).get('version')
    return [[row['version'], when(row['at']), size_text(row['size']), ', '.join(words for words, said in (
        (_('cleared'), not row['size']), (_('newest'), row['size'] and row['version'] == newest),
        (_('approved'), row['size'] and row['version'] == approved), (_('from a replaced turn'), row['superseded']))
        if said)] for row in versions]


def plan_shown(found: dict, document: Optional[dict] = None) -> list:
    """The lines `plan` prints: the plan document's version `document` (as `sessions/planDocument` gives one, None for
    none) under its line, its text in a block two indents in, each line as written; then of `sessions/plan`'s answer
    (`found`) the session's steps (`plan_block`), said to be from an earlier run where the newest did not write them,
    and, where they were approved with no version of a document to name (WP-285), when, over the text approved; then each
    sub-agent's of the newest run under its name and state, as `show` heads one."""
    made: list = []
    approval = found.get('approval')
    if document is not None:
        made.append(run_words.plan_version_words(document, approval))
        made += [CONTENT + line if line else '' for line in str(document.get('text') or '').splitlines()]
    plan = found.get('plan')
    if isinstance(plan, dict) and run_words.plan_steps(plan):
        if made:
            made.append('')
        steps = plan_block(plan, '')
        if not found.get('current'):
            steps.insert(1, INDENT + _('From an earlier run.'))
        made += steps
        text = found.get('text')
        if isinstance(approval, dict) and approval.get('version') is None and isinstance(text, str) and text.strip():
            date = when(approval.get('at'))
            made.append(INDENT + (_('Approved on {date}').format(date=date) if date else
                                  _('This session’s plan was approved.')))
            made += block(text, CONTENT)
    for agent in found.get('agents') or ():
        if not isinstance(agent, dict) or not run_words.plan_steps(agent.get('plan')):
            continue
        if made:
            made.append('')
        made.append(_('Sub-agent {0}: {1}').format(summary(agent.get('name') or agent.get('id') or ''),
                                                   run_words.agent_state_words(str(agent.get('state') or ''))))
        made += plan_block(agent['plan'], INDENT)
    return made


def plan_block(content: dict, lead: str) -> list:
    """A plan as `plan` prints it: `Plan:` and how many steps are done, its explanation in a block two indents in,
    then a line a step with its mark, as `show` and `tureen run` print them."""
    made = [lead + _('{0}: {1}').format(_('Plan'), run_words.plan_done_words(content))]
    explanation = content.get('explanation')
    if isinstance(explanation, str):
        made += block(explanation, lead + CONTENT)
    return made + [lead + INDENT + cell_text(line) for line in run_words.plan_lines(content)]


# compact

def compact_session(arguments, service) -> int:
    output = service.output
    if arguments.undo and (arguments.keep is not None or arguments.rebuild or arguments.dry_run):
        output.say(_('--undo takes none of --keep, --rebuild and --dry-run.'))
        return statuses.USAGE
    session = _session(service, arguments.session)
    if session is None:
        return statuses.USAGE
    from .service import Failed
    try:
        return (_undo_compact if arguments.undo else _compact)(arguments, service, session)
    except Failed as failed:
        if session.get('kind') not in COMPACTED and failed.status == statuses.FAILED:
            return statuses.USAGE  # refused, in the engine's words, for its kind
        raise


def _said(output, words: list):
    """Lines of the answer, broken to a terminal's width, there before what follows is said on standard error."""
    width = output.width() if output.terminal else None
    for line in words:
        for fitted in fit(line, width):
            output.answer(fitted)
    output.flush()


def _undo_compact(arguments, service, _session_record: dict) -> int:
    undone = service.call(lambda engine: engine.undo_compact({'contextId': arguments.session}))
    if arguments.json:
        service.output.json(undone)
    else:
        _said(service.output, [run_words.undone_words(), run_words.compact_size_words(undone.get('figures') or {})])
    return statuses.OK


def _compact(arguments, service, session: dict) -> int:
    output = service.output
    params: dict = {'contextId': arguments.session, **({'keepWords': arguments.keep} if arguments.keep is not None else {}),
                    **({'rebuild': True} if arguments.rebuild else {})}
    if arguments.dry_run or not arguments.json:
        look = service.call(lambda engine: engine.compact_session({**params, 'dryRun': True}))
        if arguments.json:
            output.json(look)
            return statuses.OK
        nothing = look['state'] == 'nothing'
        _said(output, [run_words.compact_size_words(look.get('figures') or {}), *([] if nothing else look_lines(look))])
        if nothing or arguments.dry_run:
            _not_made(output, look['state'], session)
            return statuses.OK
    from .options import Options
    from .runner import Runner
    answered: dict = {}

    def start(engine) -> Optional[str]:
        answered.update(engine.compact_session(params))
        return answered.get('taskId')
    unanswered = _('Tureen’s background service had not answered, and the compact may be made all the same: tureen history '
                   'show {0} says whether it was.').format(cell_text(arguments.session))
    runner = Runner(service, Options(), titles=None if arguments.json else {})
    status = runner.follow(start, unanswered, unanswered)
    made = runner.summary if status == statuses.OK else None
    if arguments.json:
        if answered:
            output.json({**answered, **({'compact': {key: made[key] for key in COMPACT_FIGURES if key in made}}
                                        if made else {})})
    elif made:
        _said(output, run_words.summary_words(made).splitlines())
    elif status == statuses.OK:
        _not_made(output, str(answered.get('state')), session)
    return status


def look_lines(look: dict) -> list:
    """What `sessions/compact`'s look says besides the next request's size, as the window's dialog does: that pictures,
    PDFs and attached texts are no longer sent, which other model writes, and about how many requests a rebuild takes."""
    return [*([run_words.compact_files_words()] if look.get('attached') is True else []),
            *([run_words.compact_writer_words(look['writer'])] if look.get('writer') else []),
            *([run_words.compact_requests_words(look['requests'])] if look.get('requests') else []),
            *([run_words.compact_unasked_words(refused=True)] if look.get('writerChanged') is True else [])]


def _not_made(output, state: str, session: dict):
    """Why no compact was made here, by the state `sessions/compact` answered: too little to win, or a run under way that is to
    make it."""
    if state == 'nothing':
        output.say(run_words.compact_nothing_words(session.get('kind') != AGENT))
    elif state == 'waits':
        output.say(run_words.compact_waits_words())


# export

def export_session(arguments, service) -> int:
    output = service.output
    target = None
    if arguments.to is not None:
        target = files.target(arguments.to, output)
        if target is None:
            return statuses.USAGE
    session = _session(service, arguments.session)
    if session is None:
        return statuses.USAGE
    if session.get('kind') not in EXPORTED:
        output.say(_('A session of the kind {0} cannot be exported. tureen history show {1} --json gives it '
                     'whole.').format(cell_text(session.get('kind')), arguments.session))
        return statuses.USAGE
    made = service.call(lambda engine: engine.export_session({'contextId': arguments.session,
                                                              'format': arguments.format}))
    try:
        with files.interruptible():
            try:
                data, media_type = files.read_artifact(service, made['artifactId'])
                if target is None:
                    output.put(data.decode('utf-8', 'replace'))
                    return statuses.OK
                path, _number = files.write(target, data, media_type, PREFIX, time.strftime('%Y%m%d-%H%M%S'))
            except (OSError, ValueError) as error:
                output.say(_('The session could not be written out: {0}').format(
                    getattr(error, 'strerror', None) or error))
                return statuses.FAILED
    except files.Interrupted as stopped:
        output.say(_('Stopped before the session was written out.'))
        return 128 + stopped.number
    output.answer(path)
    return statuses.OK
