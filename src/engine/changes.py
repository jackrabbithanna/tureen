"""Tureen's own calls on what the file tools changed (step 7, WP-174), as the engine makes them in process: the list of
a run's or a session's changes, and putting one back, or all of a run's (`file_changes`).

Any client may list; only a window that is not marked may put back (`calls.OWN_ACCESS`): no command and no MCP
client. A change's path is a file's, as the daemon sees it. Putting back answers what it did: the changes put back,
the files changed since (none put back then, unless `force`), and the changes it would not put back, each with its
reason (`file_changes.REASONS`)."""
from gettext import gettext as _
from typing import Any, Optional

from ..file_changes import protected, state
from ..tools.paths import own_folders
from . import own
from . import records as rec
from .errors import invalid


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

    def revert_changes(self, params: Any) -> dict:
        """`changes/revert`: put back one change (`id`), or every change of a run not yet put back (`runId`), the last
        first; with `force`, a file changed since too; with `forced`, the files of those changes alone. The files are
        put back on this thread, under each one's lock, and only what the store keeps of it on the writer
        (`FileChangeDatabase.revert`)."""
        params = own.params('changes/revert', self._in(params))
        store, own_paths, force = self.change_store, self._own_paths(), params.get('force') is True
        forced = [int(each) for each in params.get('forced') or () if each.isascii() and each.isdigit()]
        if 'id' in params:
            change_id = _id(params['id'])
            try:
                answer = store.revert(change_id=change_id, force=force, own=own_paths, submit=self.write,
                                      workspace=self.folder_store.workspace(),
                                      forced=forced)
            except KeyError:
                raise invalid(_('There is no such change.'), ('id',)) from None
        else:
            answer = store.revert(run_id=params['runId'], force=force, own=own_paths, submit=self.write,
                                  workspace=self.folder_store.workspace(),
                                  forced=forced)
        return self._out(answer)

