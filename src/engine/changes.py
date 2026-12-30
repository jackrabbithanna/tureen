"""Tureen's own calls on what the file tools changed (step 7, WP-174), as the engine makes them in process: the list of
a run's or a session's changes, what they come to a file at a time, and putting one back, or all of a run's or of a
session's, of every file or of one (`file_changes`).

Any client may list, and compare (step 17, WP-376); a window and the person's terminal may put back (`calls.OWN_ACCESS`),
and no command an agent runs and no MCP client. A change's path is a file's, as the daemon sees it. Putting back
answers what it did: the changes put back, the files changed since (none put back then, unless `force`), and the changes
it would not put back, each with its reason (`file_changes.REASONS`), and every connection is told which files of which run
were put back (`names.CHANGES_REVERTED`).

**Comparing** (`changes/diff`): each file's changes not put back are one diff, from what the file held before the first
of them to what the last wrote, whatever it holds now (`changedSince` says so where it holds something else). The lines
are cleaned as a change's card cleans them. The work is bounded: a file over `COMPARED_BYTES` on either side is not
compared, one that takes over `COMPARE_SECONDS` is given up (`line_diff.Late`, on this thread: nothing is left working),
and past `ANSWER_BYTES` of diffs, or `ANSWER_SECONDS` of comparing, the files left are to be asked one at a time by
`path`. A file that may hold secrets gives its name and the counts, and no line of it, to whoever asks: the change's own
card shows none to the person either. **What else changed** (`outside`) is `file_changes`' record of the run's
repository; its `changedBy` names the session and the run whose file tool changed one of its `paths` while the run worked
(WP-440), not that it alone did: a command may have changed it too. Of a path it does not name, nothing is known of who did."""
import time
from gettext import gettext as _
from typing import Any, Optional

from .. import line_diff
from ..cli.output import clean
from ..file_changes import OUTSIDE_MOST, protected, state
from ..settings_registry import SECRET_PATTERNS
from ..tools.os import secret
from ..tools.os_write import diff_counts
from ..tools.paths import own_folders
from . import own
from . import records as rec
from .errors import invalid


# The bounds of `changes/diff` (see the module): the most bytes of a side that is compared, the time one file and all
# of them may take, and the most bytes of diffs in one answer.
COMPARED_BYTES = 1024 * 1024
COMPARE_SECONDS = 2.0
ANSWER_SECONDS = 10.0
ANSWER_BYTES = 4 * 1024 * 1024
# The tools whose calls change files that nothing names where there is no repository.
COMMANDS = ('shell', 'command')


def change(row: dict, own_paths: tuple, now: Optional[str], last: str, workspace: Optional[str] = None) -> dict:
    """A change's record from its row, with what its file holds now (`now`, `file_changes.state`): whether the file
    changed since the last change of its path in the run not put back (`last`, the hash it wrote) and whether it can be
    put back (`canRevert`, perhaps only with `force`; putting it back puts back the later ones with it). A change that
    made its file removes it when put back, which a file changed since never is."""
    made = row['before_mode'] is None
    reverted = row['reverted_at'] is not None
    changed = not reverted and now != last
    lost = not made and row['before_sha256'] is None
    can = (not reverted and not lost and not protected(row['path'], own_paths, workspace)
           and now not in ('moved', 'unreadable')
           and not (made and changed and now is not None))
    return {'id': str(row['id']), 'runId': row['run_id'], 'toolCallId': row['tool_call_id'], 'path': row['path'],
            'at': rec.timestamp(row['changed_at']), 'created': made, 'reverted': reverted, 'canRevert': can,
            'changedSince': changed}


def _text(data: Optional[bytes]) -> Optional[str]:
    """A side of a comparison as text, '' for no file; None where it is not text."""
    if data is None:
        return ''
    if b'\0' in data:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def compared(path: str, before: Optional[bytes], after: bytes) -> dict:
    """The one diff of a file, `before` None where the run made it: `{added, removed, diff}`, or `{notCompared}`."""
    old, new = _text(before), _text(after)
    if old is None or new is None:
        return {'notCompared': 'binary'}
    if max(len(before or b''), len(after)) > COMPARED_BYTES:
        return {'notCompared': 'large'}
    name = clean(path)
    try:
        diff = line_diff.unified(clean(old).splitlines(), clean(new).splitlines(), name, name,
                                 time.monotonic() + COMPARE_SECONDS)
    except line_diff.Late:
        return {'notCompared': 'slow'}
    added, removed = diff_counts(diff)
    return {'added': added, 'removed': removed, 'diff': '\n'.join(diff)}


def _id(text: str) -> int:
    if not (text.isascii() and text.isdigit()):
        raise invalid(_('There is no such change.'), ('id',))
    return int(text)


class ChangeCalls(own.Part):
    """The engine's calls on the changes the file tools made (`Engine` is made of this)."""

    def _own_paths(self) -> tuple:
        store = self.folder_store
        return own_folders(store.environ, store.data)

    def list_changes(self, params: Any) -> dict:
        """`changes/list`: a run's changes (`runId`), or a session's (`contextId`), in the order made."""
        params = own.params('changes/list', self._in(params))
        rows = (self.change_store.changes(run_id=params['runId']) if 'runId' in params
                else self.change_store.changes(session_id=params['contextId']))
        own_paths, last, now = self._own_paths(), {}, {}
        for row in rows:  # the last change of each path in its run not put back, and what the file holds now
            if row['reverted_at'] is None:
                last[row['run_id'], row['path']] = row['after_sha256']
                if row['path'] not in now:
                    now[row['path']] = state(row['path'])
        workspace = self.folder_store.workspace()
        return self._out({'changes': [change(row, own_paths, now.get(row['path']),
                                             last.get((row['run_id'], row['path']), ''), workspace) for row in rows]})

    def diff_changes(self, params: Any) -> dict:
        """`changes/diff`: what a run's changes not put back (`runId`), or a session's (`contextId`), come to, a file at
        a time, or that of one file (`path`); see the module."""
        params = own.params('changes/diff', self._in(params))
        named = ({'run_id': params['runId']} if 'runId' in params else {'session_id': params['contextId']})
        rows = [row for row in self.change_store.changes(**named) if params.get('path') in (None, row['path'])]
        standing: dict = {}  # a path: its changes not put back, the paths in the order of their first
        for row in rows:
            if row['reverted_at'] is None:
                standing.setdefault(row['path'], []).append(row)
        calls = self.run_store.calls_of(**named)
        agents = {(call['run_id'], call['id']): call['agent'] for call in calls}
        first = self._first_agent(rows[0]['session_id']) if rows else ''
        patterns = self._guarded_patterns()
        files, held, until = [], 0, time.monotonic() + ANSWER_SECONDS
        for path, made in standing.items():
            entry = self._entry(path, made, [agents.get((row['run_id'], row['tool_call_id'])) or first for row in made])
            if any(row['guarded'] for row in made) or secret(path, patterns):
                found = self._compare(path, made)
                found.pop('diff', None)
                entry.update(found, notCompared='guarded')
            elif time.monotonic() > until:
                entry['notCompared'] = 'answer'
            else:
                found = self._compare(path, made)
                size = len(found.get('diff', '').encode('utf-8', 'replace'))
                if 'path' not in params and held + size > ANSWER_BYTES:
                    del found['diff']
                    found['notCompared'] = 'answer'
                else:
                    held += size
                entry.update(found)
            files.append(entry)
        answer = {'files': files, 'reverted': len({row['path'] for row in rows} - set(standing)),
                  'totals': {'files': len(files), 'added': sum(entry.get('added', 0) for entry in files),
                             'removed': sum(entry.get('removed', 0) for entry in files)}}
        outside = self._outside(params, calls) if 'path' not in params else None
        if outside:
            answer['outside'] = outside
        return self._out(answer)

    def _entry(self, path: str, rows: list, agents: list) -> dict:
        now = state(path)
        entry = {'path': path, 'state': 'made' if rows[0]['before_mode'] is None else 'changed',
                 'agents': list(dict.fromkeys(agents)),
                 'changes': {'calls': len(rows), 'ids': [str(row['id']) for row in rows]},
                 'changedSince': now != rows[-1]['after_sha256']}
        if now is None:
            entry['gone'] = True
        return entry

    def _compare(self, path: str, rows: list) -> dict:
        """The one diff of a file's changes `rows` (`compared`), or that a side of it is lost."""
        before, after = self.change_store.before(rows[0]), self.change_store.after(rows[-1])
        if after is None or before is None and rows[0]['before_mode'] is not None:
            return {'notCompared': 'lost', 'lost': True}
        return compared(path, before, after)

    def _first_agent(self, session_id: str) -> str:
        """What a session's own agent is called: the saved agent it was laid out from, else the session's title."""
        session = self.run_store.get_session(session_id) or {}
        kept = (session.get('settings') or {}).get('agent')
        name = kept.get('name') if isinstance(kept, dict) else None
        return clean(str(name or session.get('title') or _('Agent')))

    def _guarded_patterns(self) -> list:
        """The person's own patterns of files that may hold secrets, as they are now."""
        try:
            found = self.settings_store.resolve_global(SECRET_PATTERNS, 'agent').value
        except Exception:
            return []
        return [pattern for pattern in found if isinstance(pattern, str)] if isinstance(found, list) else []

    def _outside(self, params: dict, calls: list) -> dict:
        """What commands, git or something else changed in the repository of a run, or of a session's runs; {} where
        nothing is to be said."""
        if 'runId' in params:
            run = self.run_store.get_run(params['runId'])
            runs = [run] if run is not None else []
        else:
            runs = self.run_store.list_runs(session_id=params['contextId'])[0]
        commanded = {call['run_id'] for call in calls if call['tool'] in COMMANDS}
        paths: set = set()
        changed_by: dict = {}  # a path: whose file tool changed it too, None where a run that names it knows of none
        answer: dict = {}
        read, more = False, 0
        for run in runs:
            kept = self.change_store.outside(run['id'])
            if kept is None:
                if run['id'] in commanded:
                    answer['followed'] = False
            elif kept['unread'] or kept['looked_at'] is None and run['state'] in rec.TERMINAL:
                answer['unread'] = True  # one that ended with the daemon was never looked at again
            elif kept['looked_at'] is not None:
                read, more = True, more + kept['more']
                for path in kept['paths']:
                    by = kept['changed_by'].get(path)
                    changed_by[path] = by if changed_by.get(path, by) is not None else None
                paths.update(kept['paths'])
        if read:
            named = sorted(paths)[:OUTSIDE_MOST]
            answer.update(paths=named, more=more + max(0, len(paths) - OUTSIDE_MOST),
                          words=_('by a command, by git or by something else'))
            known = [{'path': path, 'contextId': by['session_id'], 'runId': by['run_id']}
                     for path, by in ((path, changed_by[path]) for path in named) if by is not None]
            if known:
                answer['changedBy'] = known
        return answer

    def revert_changes(self, params: Any) -> dict:
        """`changes/revert`: put back one change (`id`), or every change of a run (`runId`) or of a session (`contextId`)
        not yet put back, those of one file alone with `path`, the last first; with `dryRun`, say what would be and put
        nothing back; with `force`, a file changed since too; with `forced`, the files of those changes alone. The files are
        put back on this thread, under each one's lock, and only what the store keeps of it on the writer
        (`FileChangeDatabase.revert`)."""
        params = own.params('changes/revert', self._in(params))
        store, own_paths, force = self.change_store, self._own_paths(), params.get('force') is True
        dry = params.get('dryRun') is True
        forced = [int(each) for each in params.get('forced') or () if each.isascii() and each.isdigit()]
        if 'id' in params:
            change_id = _id(params['id'])
            named = {'run_id': (store.get(change_id) or {}).get('run_id')}
            try:
                answer = store.revert(change_id=change_id, force=force, own=own_paths, submit=self.write,
                                      workspace=self.folder_store.workspace(),
                                      forced=forced, dry_run=dry)
            except KeyError:
                raise invalid(_('There is no such change.'), ('id',)) from None
        else:
            named = {'run_id': params['runId']} if 'runId' in params else {'session_id': params['contextId']}
            answer = store.revert(**named, path=params.get('path'), force=force, own=own_paths, submit=self.write,
                                  workspace=self.folder_store.workspace(),
                                  forced=forced, dry_run=dry)
        if answer['reverted'] and not dry:
            back = {str(each) for each in answer['reverted']}
            told: dict = {}  # each run some of whose changes were put back: their files
            for row in store.changes(**named):  # none where the session was deleted meanwhile
                if str(row['id']) in back:
                    told.setdefault((row['session_id'], row['run_id']), {})[row['path']] = None
            for (session_id, run_id), files in told.items():
                self._changed(own.CHANGES_REVERTED, {'contextId': session_id, 'runId': run_id, 'paths': list(files)})
        return self._out(answer)

