"""What the file tools changed in a session, read from a terminal (step 17, WP-377): the body of `tureen history changes`, and
what it shares with `tureen revert` (`cli.revert`).

`history changes ID` prints the engine's `changes/diff` of the newest run of the session that changed something, of the run
`--run` names, or with `--session` of the whole session: a line a file, whether it was made or changed, its lines added and
removed, and its path, whole; the totals; and what commands, git or something else changed, by name, with the
session whose file tool changed one of them too, by its title now (WP-440). In a pipe a file is a row
of cells parted by tabs, the fourth saying that it changed since. `--diff` prints each file's diff after, or why there is none:
a file that may hold secrets shows no line, whoever asks. `--json` prints the call's result as it is. It only reads, so a
command an agent runs may use it.

What a path, a name or a diff holds is another's: every character of it that could work a terminal or change how it reads is
shown as its code point (`output.visible`)."""
from gettext import gettext as _
from typing import Any, Iterator, Optional

from .. import change_words
from ..run_words import when
from . import statuses
from .output import INDENT, pad, visible, visible_line, width_of, wrap

# The most runs a page of the session's runs holds.
PAGE = 100


def tasks_of(service: Any, session_id: str) -> Iterator[dict]:
    """The session's runs, newest first, read a page at a time as they are asked for."""
    token = None
    while True:
        params = {'contextId': session_id, 'pageSize': PAGE, 'historyLength': 0, **({'pageToken': token} if token else {})}
        page = service.call(lambda engine: engine.list_tasks(params))
        yield from page['tasks']
        token = page.get('nextPageToken')
        if not token:
            return


def standing(service: Any, session_id: str) -> list:
    """The session's changes not put back, in the order made."""
    found = service.call(lambda engine: engine.list_changes({'contextId': session_id}))['changes']
    return [change for change in found if not change['reverted']]


def run_of(service: Any, session_id: str, run_id: str) -> Optional[dict]:
    """The run a person named, where it is the session's; None once it has been said that it is not."""
    run = service.call(lambda engine: engine.get_run({'taskId': run_id}))
    if run is None or run.get('session_id') != session_id:
        service.output.say(_('This session has no run {0}.').format(visible_line(run_id)))
        return None
    return run


def run_line(service: Any, run_id: str) -> str:
    """A run, as a terminal names it: its id, which `--run` takes, and when it started."""
    task = service.call(lambda engine: engine.get_task({'id': run_id, 'historyLength': 0}))
    # Translators: {run} is a run's id, {when} the date and time it started.
    return _('Run {run}, started {when}').format(run=run_id, when=when(task.get('createdAt')))


def _newest(service: Any, session_id: str) -> Optional[dict]:
    """The `runId` whose changes are listed: the newest run that changed something, by a file tool or by a command git tells
    of; None where no run did."""
    changed = {change['runId'] for change in standing(service, session_id)}
    for task in tasks_of(service, session_id):
        named = {'runId': task['id']}
        if task['id'] in changed or change_words.others(service.call(lambda engine: engine.diff_changes(named))):
            return named
    return None


def show(arguments: Any, service: Any) -> int:
    from .history import _session
    output, session_id = service.output, arguments.session
    if _session(service, session_id) is None:
        return statuses.USAGE
    named: Optional[dict]
    if arguments.whole:
        named = {'contextId': session_id}
    elif arguments.run_id is not None:
        if run_of(service, session_id, arguments.run_id) is None:
            return statuses.USAGE
        named = {'runId': arguments.run_id}
    else:
        named = _newest(service, session_id)
        if named is None:
            named = {'contextId': session_id}  # no run's: what there is to say of commands is the session's
    found = service.call(lambda engine: engine.diff_changes(named))
    if arguments.json:
        output.json(found)
        return statuses.OK
    whole = 'contextId' in named
    width = output.width() if output.terminal else None

    def line(text: str, lead: str = '') -> None:
        for part in ([text] if width is None else wrap(text, max(8, width - len(lead)))):
            output.answer(lead + part)
    if not whole:
        line(run_line(service, named['runId']))
    files = found['files']
    if output.terminal:
        states = max([width_of(change_words.state_words(entry)) for entry in files], default=0)
        counted = max([width_of(change_words.counts(entry)) for entry in files], default=0)
        for entry in files:
            lead = pad(change_words.state_words(entry), states) + '  ' + pad(change_words.counts(entry), counted) + '  '
            since = change_words.since_words(entry)
            path = visible_line(entry['path']) + (f' ({since})' if since else '')
            parts = wrap(path, max(8, output.width() - width_of(lead)))
            for number, part in enumerate(parts):
                output.answer((lead if number == 0 else ' ' * width_of(lead)) + part)
    else:
        for entry in files:
            output.answer('\t'.join((change_words.state_words(entry), change_words.counts(entry),
                                     visible_line(entry['path']), change_words.since_words(entry))).rstrip('\t'))
    line(change_words.totals_words(found) or (_('This session has no changes of files.') if whole else
                                              _('This run has no changes of files.')))
    outside = found.get('outside') or {}
    if outside.get('paths'):
        from .history import titles
        known = change_words.changed_by(found)
        titled = titles(service)
        line(change_words.outside_heading() + ':')
        for path in outside['paths']:
            line(visible_line(path), INDENT)
            if path in known:
                line(change_words.also_changed_words(titled(known[path])), INDENT * 2)
        if outside.get('more'):
            line(change_words.more_words(outside['more']), INDENT)
        unknown = change_words.unknown_words(found)
        if unknown:
            line(unknown)
    for words in change_words.outside_notes(found, whole):
        line(words)
    if arguments.diff:
        for entry in files:
            _print_diff(service, named, entry)
    return statuses.OK


def _print_diff(service: Any, named: dict, entry: dict) -> None:
    """A file's diff under its path, or why there is none; one left out of a long answer is asked for by its path."""
    output, path = service.output, entry['path']
    if entry.get('notCompared') == change_words.ASK:
        alone = service.call(lambda engine: engine.diff_changes({**named, 'path': path}))['files']
        entry = alone[0] if alone else entry
    output.answer()
    output.answer(visible_line(path))
    words = change_words.not_shown_words(entry)
    if words:
        output.answer(words)
        return
    for line in entry['diff'].split('\n'):
        output.answer(visible(line))


__all__ = ['run_line', 'run_of', 'show', 'standing', 'tasks_of']
