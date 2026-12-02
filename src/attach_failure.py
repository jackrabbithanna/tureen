"""The words for a failure to reach Tureen's background service, which the window shows (`startup`, `window_link`)
and a command prints (`cli`): `explain(error, data)`. Headless: it imports no toolkit."""
import os
from gettext import gettext as _

from .engine import attach
from .engine.errors import ExtensionSupportRequiredError, VersionNotSupportedError
from .engine.lock import FolderInUse

# The daemon's exit code when another engine holds the data folder (`daemon.DATA_IN_USE`).
DATA_IN_USE = 5


def no_runtime_folder(error: attach.NoRuntimeFolder) -> str:
    """Why there is no runtime folder, and how to get one."""
    return _('There is no folder for the socket of Tureen’s background service: XDG_RUNTIME_DIR is not set, and {0} '
             'is not a folder of yours alone. Log in to this computer, or let your services run without a login '
             '(loginctl enable-linger), or set XDG_RUNTIME_DIR to a folder only you can enter.').format(error.looked)


def explain(error, data):
    """What is said when no engine could be reached for the data folder `data`: (title, text)."""
    title = _('Could Not Start Tureen')
    if isinstance(error, attach.NoRuntimeFolder):
        return title, no_runtime_folder(error)
    if isinstance(error, attach.WrongDataFolder):
        return title, _('The Tureen background service of this session uses another data folder. Close what uses '
                        'it, then try again.')
    if isinstance(error, attach.OtherVersion):
        if error.newer:
            return title, _('Tureen was updated to version {0} while this window was open. Close Tureen and start '
                            'it again.').format(error.version)
        if error.unordered:
            return title, _('Tureen {0} is running in the background, and which version is the later cannot be '
                            'told. Close every Tureen window, wait until it exits, and try again.').format(error.version)
        # An earlier version that did not take the request to make way.
        return title, _('Tureen {0} is still running in the background. Wait until its work ends: about half a '
                        'minute after that, it exits and Tureen can open.').format(error.version)
    if isinstance(error, attach.TakeOverFailed):
        return title, _('Tureen {0} is still running in the background and did not exit to make way for this '
                        'version within {1} seconds. Try again in a moment; if it still runs, log out and back in '
                        'to end it.').format(error.version, round(error.seconds))
    if isinstance(error, (VersionNotSupportedError, ExtensionSupportRequiredError)):
        return title, _('Another version of Tureen is running in the background. Try again once it has finished '
                        'its work and exited.')
    if isinstance(error, TimeoutError):
        return title, _('Tureen’s background service did not answer in time. Try again.')
    if isinstance(error, attach.DaemonFailed):
        if error.code == DATA_IN_USE:
            return title, str(FolderInUse(data))
        failure = attach.read_failure(data)
        if failure is not None:
            text = failure['message']
            if failure['backupPath']:
                text += '\n\n' + _('Database backup: {0}').format(failure['backupPath'])
            return _('Could Not Open the Database'), text
        return title, _('Tureen’s background service stopped as it started. Its log is {0}.').format(
            os.path.join(data, 'daemon.log'))
    return title, str(error)
