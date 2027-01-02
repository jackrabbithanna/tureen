"""The question over an answer that would let a call change something once a task of the project's plan the run works on was changed (step 25, WP-465): both texts, as plain
text, and whether what waited is run (`task_words`). The daemon has taken nothing of the answer: `Answering` sends it again with what the person chose. Closed with neither, the run
waits on as it did."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw

from .. import task_words

DO_NOT_RUN, RUN = 'do-not-run', 'run'


class TaskQuestion:
    """One question at a time, over a view. `close` takes it away with the view."""

    def __init__(self) -> None:
        self.dialog: Optional[Adw.AlertDialog] = None

    def ask(self, tasks: list, parent: Any, done: Callable[[Optional[bool]], None], over: Any = None) -> None:
        """`done(run)`: True for Run It All the Same, False for Do Not Run, None for neither. Over the window `over` while that is open, else over `parent`."""
        words = _('You allowed something the agent asked for before that. Do Not Run tells the agent that it was not run, with the task as it is now.')
        dialog = Adw.AlertDialog(heading=_('Run It All the Same?'), body='\n\n'.join(part for part in (task_words.body(tasks), words) if part),
                                 heading_use_markup=False, body_use_markup=False)
        dialog.add_response(DO_NOT_RUN, _('Do Not Run'))
        dialog.add_response(RUN, _('Run It All the Same'))
        dialog.set_default_response(DO_NOT_RUN)
        dialog.set_close_response('close')

        def answered(_dialog: Any, response: str) -> None:
            if self.dialog is not dialog:
                return
            self.dialog = None
            done({DO_NOT_RUN: False, RUN: True}.get(response))
        dialog.connect('response', answered)
        self.dialog = dialog
        if over is None or not over.get_mapped():
            dialog.present(parent)
            return
        # That window closed is neither answer: the dialog goes with it, and would say nothing.
        closing = over.connect('close-request', lambda _window: dialog.force_close() if self.dialog is dialog else None)
        dialog.connect('response', lambda *_args: over.disconnect(closing))
        dialog.present(over)

    def close(self) -> None:
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.force_close()


__all__ = ['DO_NOT_RUN', 'RUN', 'TaskQuestion']
