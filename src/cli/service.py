"""A command's link to Tureen's background service: a client of kind `command` (`engine.client.attached`, which
starts the daemon when none serves the data folder), made at the command's first call and closed as it ends. What
went wrong is said on standard error in the command's words (`attach_failure`), with the command's exit status.

A daemon of another version (`engine_of`): an earlier one is asked to make way (`attach.take_over`, as the window
does) and the command attaches to the daemon of its own version that then starts; the earlier daemon grants it
only when nothing is in use (decision 7 of step 3), and otherwise the command says what is in the way and stops. A
later daemon, or one whose order cannot be told, is never asked: the command says so and stops. A daemon of the
command's own version and another build (`attach.another_build`) is asked the same way; when it does not make way, the
command goes on with it and says so in one line on standard error. Nothing is
interrupted, signalled or waited out.

The command never runs the engine itself (decision 5 of step 3)."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..attach_failure import COMMAND, another_build, explain
from ..engine import attach
from ..engine.client import CallTimedOut, EngineClient, attached
from ..engine.connection import ConnectionClosed
from ..engine.errors import (ClientNotPermittedError, EngineError, FolderRefusedError, InvalidParamsError, ProjectModelsError,
                             ProjectRefusedError, SkillRefusedError)
from ..engine.names import MARKED, NOT_COMMANDS, NOT_YOURS, PLANS_ELSEWHERE, PLANS_NOT_GIVEN, PLANS_UNTOLD
from ..hidden_text import visible
from . import statuses
from .output import Output


def _served(engine: EngineClient) -> str:
    return str((engine.connection.server or {}).get('serverInfo', {}).get('version'))


def engine_of(version: str, **options) -> tuple:
    """(engine, what to say of it, or None): a client of kind `command` of the daemon for the data folder, at this
    command's `version`: see the module.
    `attach.OtherVersion` for a later daemon, one that cannot be ordered, or an earlier one still there once asked;
    `attach.TakeOverFailed` when the earlier one refused, or did not go. Neither for another build of this version, which
    is gone on with where it stays: that is what is said."""
    engine = attached(version, kind='command', **options)
    served = _served(engine)
    rebuilt = served == version and attach.another_build(engine.connection.server)
    if served == version and not rebuilt:
        return engine, None
    refused = None
    try:
        if not rebuilt and attach.compare_versions(served, version) != -1:
            raise attach.OtherVersion(served, version)
        attach.take_over(engine.connection, version, served, build=attach.BUILD if rebuilt else None)
    except attach.TakeOverFailed as failed:
        if not rebuilt:
            raise
        refused = failed
    finally:
        engine.close()
    engine = attached(version, kind='command', **options)
    if _served(engine) != version:
        engine.close()
        raise attach.OtherVersion(_served(engine), version)
    # Another build still, or again: gone on with. Its own where the other went after all.
    stays = attach.another_build(engine.connection.server)
    return engine, another_build(version, refused) if stays else None


def marked(error: Exception) -> bool:
    """Whether `error` is the daemon's refusal of a call that writes to a command its agent started (C38): such a
    command may only read."""
    data = getattr(error, 'data', None)
    return isinstance(error, ClientNotPermittedError) and isinstance(data, dict) and data.get('reason') == MARKED


def marked_words() -> str:
    return _('This command was started by Tureen’s agent, and such a command may only read: it cannot start a run '
             'or change anything.')


def not_yours(error: Exception) -> bool:
    """Whether `error` is the daemon's refusal of an answer to a run that neither a window nor this command's own
    connection started (decision 12 of step 4)."""
    data = getattr(error, 'data', None)
    return isinstance(error, ClientNotPermittedError) and isinstance(data, dict) and data.get('reason') == NOT_YOURS


def not_yours_words() -> str:
    return _('Only Tureen’s window, or the command that started the run, may answer its question.')


def not_commands(error: Exception) -> bool:
    """Whether `error` is the daemon's refusal of a change to the settings of a session no command made (decision 8
    of step 5): a command changes only a command's session's."""
    data = getattr(error, 'data', None)
    return isinstance(error, ClientNotPermittedError) and isinstance(data, dict) and data.get('reason') == NOT_COMMANDS


def not_commands_words() -> str:
    return _('Only Tureen’s window may change the settings of a session a command did not make.')


def no_plans_words(error: Exception) -> Optional[str]:
    """Where `error` is the daemon's refusal of a project's plans to a command its agent started, why, as it says it (`Engine._plans_refusal`); None for any other. None of them
    says anything of a plan, nor that such a command may only read: reading is what it was refused."""
    data = getattr(error, 'data', None)
    if not isinstance(error, ClientNotPermittedError) or not isinstance(data, dict):
        return None
    return {PLANS_UNTOLD: _('This command was started by Tureen, and it cannot be told for which agent, so it may read no plans.'),
            PLANS_NOT_GIVEN: _('This command was started by an agent that is not given the plans of a project, so it may read none.'),
            PLANS_ELSEWHERE: _('This command was started by an agent of another project, and may read the plans of its own project alone.')}.get(str(data.get('reason')))


class Failed(Exception):
    """A call did not give its answer; what went wrong has been said. `status` is the command's exit status."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class Service:
    """`call(make)` gives `make(engine)`'s answer, or raises `Failed` once it has said why there is none."""

    def __init__(self, version: str, output: Output, options: Optional[dict] = None, launcher: Optional[str] = None,
                 build: Optional[str] = None):
        self.version, self.output, self.launcher, self.build = version, output, launcher, build
        self.options = dict(options or {})
        if output.person:
            # What the daemon opening says it does (a backup, an upgrade of the database), for a person waiting.
            self.options.setdefault('progress', output.say)
        self._engine: Optional[EngineClient] = None
        # A folder's refusal the command asks about itself and so does not say (`tureen run --folder`'s home folder,
        # `folders.confirm_home`): given the error, whether it is one.
        self.asks_about: Optional[Callable[[Exception], bool]] = None

    def engine(self) -> EngineClient:
        if self._engine is None:
            if self.launcher is not None:
                attach.LAUNCHER = self.launcher
            if self.build is not None:
                attach.BUILD = self.build
            try:
                self._engine, said = engine_of(self.version, **self.options)
            except Exception as error:  # every way attaching fails is the service not reached
                data = self.options.get('data') or attach.data_folder(self.options.get('environ'))
                self.output.say(explain(error, data, COMMAND)[1])
                raise Failed(statuses.NO_SERVICE) from error
            if said is not None:
                self.output.say(said)
        return self._engine

    def call(self, make: Callable[[EngineClient], Any]) -> Any:
        engine = self.engine()
        try:
            return make(engine)
        except (EngineError, ValueError) as error:
            raise self.failure(error) from error

    def failure(self, error: Exception) -> Failed:
        """Say why a call gave no answer (`error`, which the call raised), and give the `Failed` to raise. A call
        that writes, a run's start among them, refused to a command Tureen's agent started is said in one sentence of
        the command's own (`marked_words`), with the status for a refusal, whichever command made it; so are an answer
        to another's run (`not_yours_words`), a project's plans that such a command may not read (`no_plans_words`) and a
        change to a session's settings a command may not make (`not_commands_words`). A folder refused (`FolderRefusedError`: a folder granted for one run, WP-184) is said in
        the engine's words, with the status for a refusal, but where `asks_about` takes it; so is a skill not switched as
        asked (`SkillRefusedError`), a compact whose model's host is another than the session knew (`ProjectModelsError`), and a project
        that takes no new session (`ProjectRefusedError`). A call
        that could not be written (`ValueError`: a value JSON cannot hold, a message over the wire's limit) fails.
        One not answered in time is said with "try again", which fits a call that changes nothing; a run's start,
        which may have been made all the same, is the runner's to say."""
        if isinstance(error, ConnectionClosed):
            self.output.say(_('The connection to Tureen’s background service was lost before it answered.'))
            return Failed(statuses.NO_SERVICE)
        if isinstance(error, CallTimedOut):
            self.output.say(_('Tureen’s background service did not answer in time. Try again.'))
            return Failed(statuses.FAILED)
        if isinstance(error, ValueError):
            self.output.say(_('The request could not be sent: {0}').format(error))
            return Failed(statuses.FAILED)
        if isinstance(error, FolderRefusedError):  # a folder a run was to work in: refused, in the engine's words
            if self.asks_about is None or not self.asks_about(error):
                self.output.say(str(error))
            return Failed(statuses.REFUSED)
        if isinstance(error, ProjectModelsError):  # a compact; a message's is said by `in_project.models_refused`
            from ..project_giving import line
            from ..project_models import body
            self.output.say(body(error.data['models'], line))
            # The words stand here and not beside the option's (`in_project`): that module leads to the commands that start a run, and
            # this one is among what the engine's kinds load (`test_checklist`, point 7).
            self.output.say(_('To go on, continue this session in Tureen’s window, where you are asked.'))
            return Failed(statuses.REFUSED)
        if isinstance(error, (SkillRefusedError, ProjectRefusedError)):  # they may name a file, a skill or a project as another wrote it
            self.output.say(visible(str(error)))
            return Failed(statuses.REFUSED)
        if isinstance(error, ClientNotPermittedError):
            self.output.say(marked_words() if marked(error) else not_yours_words() if not_yours(error)
                            else not_commands_words() if not_commands(error) else no_plans_words(error) or str(error))
            return Failed(statuses.REFUSED)
        self.output.say(str(error))
        return Failed(statuses.USAGE if isinstance(error, InvalidParamsError) else statuses.FAILED)

    def close(self):
        if self._engine is not None:
            self._engine.close()
            self._engine = None
