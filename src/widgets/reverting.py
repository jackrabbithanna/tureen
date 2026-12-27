"""Putting back what the file tools changed, from a view of an agent's session (step 7, WP-182): Revert on a file step
(a `write` or an `edit` call, a block's among them) and Revert All on a run, in the Agents tab and on the Activity
window's page of a command's session alike, both in the window's process.

What may be put back is the engine's (`changes/list` by the session, `changes/revert`). A step's button is pressable
only where its change can be put back (`canRevert`) and no run of the session works, waits for an answer or is
pending: while one does, a later call could change the file again or a question about it is still open, and the
tooltip says so. Each asks first (an `Adw.AlertDialog`), saying what Revert cannot put back: a command's changes, which
are not tracked; what git changed; folders the file tools made. One change put back puts back the later changes of its
file in the run with it, and the question says how many there are. Revert All acts on the session's newest run: its
question names the run (the first words of its prompt, and when it started), counts the changes that can be put back,
and says in one line how many cannot and why.

Where files changed since the run changed them, nothing is put back: their paths are said, and Revert Anyway or Cancel
offered. Revert Anyway sends the ids of the changes shown (`forced`), so the engine puts back over those files alone;
a file that changed in between is answered as changed since again, and named in the same question again, never
overwritten unseen. A revert may take long (each file under its lock, kept through the storage writer): the call's
deadline is the client's (`engine.client.REVERT_SECONDS`), and past it the step says it is taking long, never that
nothing was put back, and the list is read again.

After a revert each step says how it went for its file (put back, or the reason it was not, `file_changes.REASONS`),
and the list is read again, so a step put back says so (`reverted`). The list is read when the session is first shown,
once each time one of its runs ends or comes to wait for an answer (so that the steps before a question show their
Revert, off), and after each revert: not for each change while a run works, when nothing may be put back.

`changes/revert` is told to every connection (`notifications/changes/reverted`, the directory's `changes`), which this
does not listen to yet: another view of the same session shows what it read until it reads the list again, at its next
run's end or when it is opened again."""
from gettext import gettext as _, ngettext
import logging
from typing import Callable, Dict, List, Optional

from gi.repository import Adw

from ..engine import reader as rd
from ..run_words import walk, when
from . import timeline as tl

log = logging.getLogger(__name__)

# The file tools whose changes are kept (`tools.os_write`).
FILE_TOOLS = ('write', 'edit')
# The reasons a change is not put back (`file_changes.REASONS`, `own.CHANGE_REASONS`), and the word for one put back.
REVERTED, LOST, PROTECTED, MOVED, KEPT, FAILED = 'reverted', 'lost', 'protected', 'moved', 'kept', 'failed'
PUT_BACK = 'putBack'
# A run's states in which nothing of its session is put back: it works, or waits for an answer.
LIVE = (rd.NEW, rd.WORKING, rd.WAITING, rd.PENDING)
# The most characters of a run's prompt Revert All's question names it by.
PROMPT_CHARS = 60


def outcome_words(reason: str) -> str:
    """How putting back one change went for its file, in words."""
    return {PUT_BACK: _('Reverted: the file is as it was before this change.'),
            REVERTED: _('Not reverted again: it was reverted already.'),
            LOST: _('Not reverted: what the file held before was not kept.'),
            PROTECTED: _('Not reverted: the file is in a protected place.'),
            MOVED: _('Not reverted: its path now goes through a link.'),
            KEPT: _('Not removed: the run made this file, and it has changed since, so it was kept.'),
            FAILED: _('Not reverted: the file could not be written.')}.get(reason, tl.plain(reason))


def cannot_words() -> str:
    """What Revert cannot put back, as each question says it."""
    return _('Revert cannot put back what commands changed, which is not tracked, nor what git changed; folders the '
             'file tools made stay.')


def taking_long_words() -> str:
    """What a step says when a revert outlasted its deadline: its outcome is not known yet."""
    return _('It is taking long; the list will show what was put back.')


def ended(reader) -> bool:
    """Whether a run has ended."""
    fields = reader.root.fields
    return not fields.get('truncated') and fields.get('state') not in LIVE


def prompt_of(reader) -> str:
    """The first words of the run's prompt, on one line, cleaned (`timeline.visible`) and cut."""
    for item in walk(reader.root):
        if item.kind == rd.MESSAGE and item.fields.get('role') == 'user':
            words = ' '.join(tl.visible(item.fields.get('text') or '').split())
            return words if len(words) <= PROMPT_CHARS else words[:PROMPT_CHARS - 1] + '…'
    return ''


def timed_out(error) -> bool:
    """Whether a call failed only by outlasting its deadline (`engine.client.CallTimedOut`), its outcome unknown."""
    return type(error).__name__ == 'CallTimedOut' or isinstance(error, TimeoutError)


class Reverting:
    """See the module. Made by a view's `AgentRows` with the window's `engine` and `call(work, then)` (an engine call
    on a worker, `then(result, error)` on the main loop); `session()` is the session shown, or None; `refresh()` draws
    the rows and controls again; `parent()` is the widget the questions are shown over."""

    def __init__(self, engine, call: Callable, session: Callable, refresh: Callable, parent: Callable) -> None:
        self.engine, self.call, self.session, self.refresh, self.parent = engine, call, session, refresh, parent
        self.changes: List[dict] = []  # the session's changes as `changes/list` gave them, in order
        self.read_for: Optional[str] = None  # the session they were read for
        self.outcomes: Dict[str, str] = {}  # how the last revert went, by change id
        self.busy = False  # a revert is being sent
        self.live = False  # a run of the session works, waits or is pending
        self.reads = 0  # how many times the list was asked for, for tests
        self.dialog: Optional[Adw.AlertDialog] = None  # the question shown now, for tests
        self._reading = self._again = False
        self._ended: Optional[set] = None  # the runs seen ended, for the session `_seen_for`
        self._seen_for: Optional[str] = None
        self._waiting: set = set()  # the runs seen waiting for an answer now

    # The list.

    def runs_changed(self, readers) -> None:
        """The session's runs changed: the list read when the session is first seen and once each time one of its
        runs ends (see the module)."""
        readers = list(readers)
        session = self.session()
        self.live = any(not ended(reader) for reader in readers)
        done = {reader.task_id for reader in readers if ended(reader)}
        waiting = {reader.task_id for reader in readers if reader.root.fields.get('state') == rd.WAITING}
        if session != self._seen_for or self._ended is None:
            self._seen_for, self._ended, self._waiting = session, done, waiting
            self.read()
        elif done - self._ended or waiting - self._waiting:
            self._ended |= done
            self._waiting = waiting
            self.read()
        else:
            self._waiting = waiting

    def read(self) -> None:
        """Read the session's changes (`changes/list`), one read at a time, the last asked made last."""
        session = self.session()
        if session is None:
            return
        if self._reading:
            self._again = True
            return
        self._reading = True
        self.reads += 1

        def read(result, error):
            self._reading = False
            if error is not None:
                log.warning('The changes of session %s could not be read: %s', session, error)
            else:
                self.changes, self.read_for = list(result.get('changes') or ()), session
            if self._again:
                self._again = False
                self.read()
            self.refresh()
        self.call(lambda: self.engine.list_changes({'contextId': session}), read)

    def of_call(self, task_id: str, call_id: Optional[str]) -> List[dict]:
        """The changes a call made, in order."""
        return [change for change in self.changes if change.get('runId') == task_id
                and change.get('toolCallId') == call_id] if call_id else []

    def of_run(self, task_id: str) -> List[dict]:
        return [change for change in self.changes if change.get('runId') == task_id]

    def later(self, change: dict) -> List[dict]:
        """The changes of the same file in the same run made after `change`, not yet put back: put back with it."""
        return [other for other in self.of_run(change['runId']) if other.get('path') == change.get('path')
                and int(other['id']) > int(change['id']) and not other.get('reverted')]

    def _why_not(self) -> Optional[str]:
        """Why nothing of the session may be put back now, or None."""
        if self.live:
            return _('A change can be reverted once no run of this session is working or waiting for an answer.')
        return None

    def step(self, reader, call_id: Optional[str]) -> Optional[dict]:
        """What a file step is told: its change (the first the call made), whether Revert may be pressed now, why
        not, whether it was put back, and how the last revert went for it; None for a call that changed nothing."""
        found = self.of_call(reader.task_id, call_id)
        if not found:
            return None
        change = found[0]
        why = None
        if change.get('reverted'):
            why = _('This change was reverted.')
        elif not change.get('canRevert'):
            why = _('This change cannot be reverted.')
        else:
            why = self._why_not()
        words = list(dict.fromkeys(self.outcomes[each['id']] for each in found if each['id'] in self.outcomes))
        return {'change': change, 'can': why is None and not self.busy, 'why': why,
                'reverted': all(each.get('reverted') for each in found), 'outcome': '\n'.join(words) or None}

    def run_state(self, reader) -> tuple:
        """(whether Revert All may be pressed for a run, the changes it has not put back), as its control says."""
        if reader is None:
            return False, []
        left = [change for change in self.of_run(reader.task_id) if not change.get('reverted')]
        return (self._why_not() is None and not self.busy and any(change.get('canRevert') for change in left)), left

    def why_not(self) -> Optional[str]:
        """Why Revert All may not be pressed now, for its tooltip."""
        return self._why_not() or (_('A revert is under way.') if self.busy else None)

    # Putting back.

    def _question(self, heading: str, body: str, action: str, label: str, chosen: Callable) -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response(action, label)
        dialog.set_response_appearance(action, Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def answered(_dialog, choice):
            if self.dialog is dialog:
                self.dialog = None
            if choice == action:
                chosen()
        dialog.connect('response', answered)
        self.dialog = dialog
        parent = self.parent()
        dialog.present(parent.get_root() if parent is not None else None)
        return dialog

    def revert(self, change: dict) -> Optional[Adw.AlertDialog]:
        """Revert on a file step: asked first, saying what it puts back and what it cannot."""
        if self.busy or self._why_not() is not None:
            return None
        later = len(self.later(change))
        body = [_('{0} is put back as it was before this change.').format(tl.visible(change.get('path')))]
        if later:
            body.append(ngettext('{0} later change of this file in the run is put back with it.',
                                 '{0} later changes of this file in the run are put back with it.',
                                 later).format(later))
        body.append(cannot_words())
        return self._question(_('Revert This Change?'), '\n\n'.join(body), 'revert', _('Revert'),
                              lambda: self._send({'id': change['id']}, [change['id'], *(
                                  each['id'] for each in self.later(change))]))

    def revert_all(self, reader) -> None:
        """Revert All on a run: asked first, once when the run started is read (`get_task`), naming the run, counting
        the changes it puts back, saying how many cannot be and why, and what it cannot put back at all."""
        can, left = self.run_state(reader)
        if not can:
            return

        def asked(task, error):
            started = when((task or {}).get('createdAt')) if error is None else ''
            self._ask_all(reader, started)
        self.call(lambda: self.engine.get_task({'id': reader.task_id}), asked)

    def _ask_all(self, reader, started: str) -> Optional[Adw.AlertDialog]:
        can, left = self.run_state(reader)
        if not can:
            return None
        able = [change for change in left if change.get('canRevert')]
        unable = len(left) - len(able)
        files = len({change.get('path') for change in able})
        prompt = prompt_of(reader)
        body = [_('The run “{0}”, started {1}.').format(prompt, started) if prompt and started else
                _('The run “{0}”.').format(prompt) if prompt else
                _('The run started {0}.').format(started) if started else _('The newest run of this session.'),
                ngettext('{0} change it made is put back.', '{0} changes it made are put back, the last first.',
                         len(able)).format(len(able)) + ' ' +
                ngettext('{0} file is affected.', '{0} files are affected.', files).format(files)]
        if unable:
            body.append(ngettext(
                '{0} change cannot be put back: what its file held before was not kept, the file is in a protected '
                'place or behind a link, or the run made the file and it has changed since.',
                '{0} changes cannot be put back: what their files held before was not kept, the files are in a '
                'protected place or behind a link, or the run made them and they have changed since.',
                unable).format(unable))
        body.append(cannot_words())
        return self._question(_('Revert All Changes of This Run?'), '\n\n'.join(body), 'revert', _('Revert All'),
                              lambda: self._send({'runId': reader.task_id}, [change['id'] for change in left]))

    def _send(self, params: dict, ids: List[str], forced: Optional[List[str]] = None) -> None:
        self.busy = True
        self.refresh()
        sent = {**params, **({'forced': list(forced)} if forced else {})}

        def done(result, error):
            self.busy = False
            if error is not None and timed_out(error):
                for change_id in ids:
                    self.outcomes[change_id] = taking_long_words()
            elif error is not None:
                for change_id in ids:
                    self.outcomes[change_id] = _('Not reverted: {0}').format(tl.plain(str(error)))
            else:
                self._answered(params, ids, result, forced or [])
            self.read()
            self.refresh()
        self.call(lambda: self.engine.revert_changes(sent), done)

    def _answered(self, params: dict, ids: List[str], answer: dict, forced: Optional[List[str]] = None) -> None:
        """How a revert went: each change put back, or not with its reason; where files changed since and nothing
        was put back, the question of Revert Anyway, which forces those changes alone (`forced`, with those forced
        before)."""
        for change_id in answer.get('reverted') or ():
            self.outcomes[str(change_id)] = outcome_words(PUT_BACK)
        for refused in answer.get('refused') or ():
            if isinstance(refused, dict) and refused.get('id') is not None:
                self.outcomes[str(refused['id'])] = outcome_words(str(refused.get('reason')))
        since = [found for found in answer.get('changedSince') or () if isinstance(found, dict)]
        for found in since:
            if found.get('id') is not None:
                self.outcomes[str(found['id'])] = _('Not reverted: the file changed after the run changed it.')
        if since and not answer.get('reverted'):
            paths = list(dict.fromkeys(tl.visible(found.get('path')) for found in since))
            shown = list(dict.fromkeys([*(forced or ()), *(str(found['id']) for found in since
                                                            if found.get('id') is not None)]))
            body = ngettext('This file changed after the run changed it: {0}. Revert Anyway puts it back and loses '
                            'what changed since.', 'These files changed after the run changed them: {0}. Revert '
                            'Anyway puts them back and loses what changed since.', len(paths)).format(
                ', '.join(paths))
            self._question(_('Files Changed Since'), '\n\n'.join([body, cannot_words()]), 'force',
                           _('Revert Anyway'), lambda: self._send(params, ids, forced=shown))


__all__ = ['FILE_TOOLS', 'Reverting', 'cannot_words', 'ended', 'outcome_words', 'prompt_of', 'taking_long_words']
