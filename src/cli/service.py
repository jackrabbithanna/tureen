"""A command's link to Tureen's background service: a client of kind `command` (`engine.client.attached`, which
starts the daemon when none serves the data folder), made at the command's first call and closed as it ends. What
went wrong is said on standard error in the command's words (`attach_failure`), with the command's exit status.

A daemon of another version (`engine_of`): an earlier one is asked to make way (`attach.take_over`, as the window
does) and the command attaches to the daemon of its own version that then starts; the earlier daemon grants it
only when nothing is in use (decision 7 of step 3), and otherwise the command says what is in the way and stops. A
later daemon, or one whose order cannot be told, is never asked: the command says so and stops. Nothing is
interrupted, signalled or waited out.

The command never runs the engine itself (decision 5 of step 3)."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..attach_failure import COMMAND, explain
from ..engine import attach
from ..engine.client import CallTimedOut, EngineClient, attached
from ..engine.connection import ConnectionClosed
from ..engine.errors import ClientNotPermittedError, EngineError, InvalidParamsError
from . import statuses
from .output import Output


def _served(engine: EngineClient) -> str:
    return str((engine.connection.server or {}).get('serverInfo', {}).get('version'))


def engine_of(version: str, **options) -> EngineClient:
    """A client of kind `command` of the daemon for the data folder, at this command's `version`: see the module.
    `attach.OtherVersion` for a later daemon, one that cannot be ordered, or an earlier one still there once asked;
    `attach.TakeOverFailed` when the earlier one refused, or did not go."""
    engine = attached(version, kind='command', **options)
    served = _served(engine)
    if served == version:
        return engine
    try:
        if attach.compare_versions(served, version) != -1:
            raise attach.OtherVersion(served, version)
        attach.take_over(engine.connection, version, served)
    finally:
        engine.close()
    engine = attached(version, kind='command', **options)
    if _served(engine) != version:
        engine.close()
        raise attach.OtherVersion(_served(engine), version)
    return engine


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
                self._engine = engine_of(self.version, **self.options)
            except Exception as error:  # every way attaching fails is the service not reached
                data = self.options.get('data') or attach.data_folder(self.options.get('environ'))
                self.output.say(explain(error, data, COMMAND)[1])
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
