"""A command's link to Tureen's background service: a client of kind `command` (`engine.client.attached`, which
starts the daemon when none serves the data folder), made at the command's first call and closed as it ends. What
went wrong is said on standard error in the window's words (`attach_failure`), with the command's exit status.

The command never runs the engine itself (decision 5 of step 3)."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..attach_failure import explain
from ..engine import attach
from ..engine.client import CallTimedOut, EngineClient, attached
from ..engine.connection import ConnectionClosed
from ..engine.errors import ClientNotPermittedError, EngineError, InvalidParamsError
from . import statuses
from .output import Output


class Failed(Exception):
    """A call did not give its answer; what went wrong has been said. `status` is the command's exit status."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class Service:
    """`call(make)` gives `make(engine)`'s answer, or raises `Failed` once it has said why there is none."""

    def __init__(self, version: str, output: Output, options: Optional[dict] = None, launcher: Optional[str] = None):
        self.version, self.output, self.launcher = version, output, launcher
        self.options = dict(options or {})
        if output.person:
            # What the daemon opening says it does (a backup, an upgrade of the database), for a person waiting.
            self.options.setdefault('progress', output.say)
        self._engine: Optional[EngineClient] = None

    def engine(self) -> EngineClient:
        if self._engine is None:
            if self.launcher is not None:
                attach.LAUNCHER = self.launcher
            try:
                self._engine = attached(self.version, kind='command', **self.options)
            except Exception as error:  # every way attaching fails is the service not reached
                data = self.options.get('data') or attach.data_folder(self.options.get('environ'))
                self.output.say(explain(error, data)[1])
                raise Failed(statuses.NO_SERVICE) from error
        return self._engine

    def call(self, make: Callable[[EngineClient], Any]) -> Any:
        engine = self.engine()
        try:
            return make(engine)
        except ConnectionClosed as error:
            self.output.say(_('The connection to Tureen’s background service was lost before it answered.'))
            raise Failed(statuses.NO_SERVICE) from error
        except CallTimedOut as error:
            self.output.say(_('Tureen’s background service did not answer in time. Try again.'))
            raise Failed(statuses.FAILED) from error
        except EngineError as error:
            self.output.say(str(error))
            status = statuses.REFUSED if isinstance(error, ClientNotPermittedError) else \
                statuses.USAGE if isinstance(error, InvalidParamsError) else statuses.FAILED
            raise Failed(status) from error

    def close(self):
        if self._engine is not None:
            self._engine.close()
            self._engine = None
