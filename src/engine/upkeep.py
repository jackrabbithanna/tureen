"""Tureen's own calls on the store itself, as the engine makes them in process: what an upgrade owes the user, and a
write the store could not make.

`notices/get` gives what the window shows as it opens: the warning that version 19's upgrade removed the sessions of
earlier versions (`removedSessions`), until `notices/settle`; else the backup the upgrade at this engine's start
made (`upgraded`), until a window has shown it and settled it (`notices/settle` with `notice: upgraded`), so that a
window that closed before it showed it is told next time, and no window twice. Each names the backup file for the
user to read, the one path a call gives: the window never opens it.

A write the storage writer could not make holds every write after it until `storage/retry` makes it again. Each
failure is told to every listener of `listen_changes` as `notifications/storage/failed`, with its message (over
the socket, to the connections that may write); a failure standing when a client attaches is in `notices/get`
(`storageFailed`). `storage/retry` waits, `RETRY_SECONDS` at most, for what was held to be written, and says whether
it was (`written`), or why not (`message`): the window holds its quit on it, as it held it on its own writer."""
import time
from typing import Any

from . import own

# How long `storage/retry` waits for the writes held to be made.
RETRY_SECONDS = 10.0
LOOK_SECONDS = 0.05


class UpkeepCalls(own.Part):
    """The engine's calls on the store itself (`Engine` is made of this). Its state: `_upgrade_told`."""

    def _init_upkeep(self):
        self._upgrade_told = False
        self.storage.on_error = self._storage_failed

    def _storage_failed(self, error):
        self._changed(own.STORAGE_FAILED, {'message': _message(error)})

    def get_notices(self, params: Any = None) -> dict:
        """`notices/get`: the warning owed, else this start's upgrade until a window settles it; and a write that
        failed and is not made yet."""
        own.params('notices/get', self._in(params if params is not None else {}))
        found: dict = {}
        owed = self.storage.owed_notice()
        with self._lock:
            told = self._upgrade_told
        if owed is not None:
            found['removedSessions'] = {'backupPath': owed['backup_path']}
        elif not told and self.storage.backup_path:
            found['upgraded'] = {'backupPath': self.storage.backup_path}
        error = self.storage.writer.error
        if error is not None:
            found['storageFailed'] = {'message': _message(error)}
        return self._out(found)

    def settle_notices(self, params: Any = None) -> dict:
        """`notices/settle`: the user has been shown a notice (the warning by default); it is not given again."""
        found = own.params('notices/settle', self._in(params if params is not None else {}))
        if found.get('notice') == 'upgraded':
            with self._lock:
                self._upgrade_told = True
        else:
            self.storage.settle_notice()
        return self._out({})

    def retry_storage(self, params: Any = None) -> dict:
        """`storage/retry`: make again the write that failed, and the ones waiting after it; whether one had, and
        whether all were written within `RETRY_SECONDS`, or the message of the one that failed again."""
        own.params('storage/retry', self._in(params if params is not None else {}))
        writer = self.storage.writer
        retried = writer.error is not None
        writer.retry()
        end = time.monotonic() + RETRY_SECONDS
        while writer.error is None and not writer.idle and time.monotonic() < end:
            time.sleep(LOOK_SECONDS)
        error = writer.error
        found: dict = {'retried': retried, 'written': error is None and writer.idle}
        if error is not None:
            found['message'] = _message(error)
        return self._out(found)


def _message(error) -> str:
    return str(error) or type(error).__name__
