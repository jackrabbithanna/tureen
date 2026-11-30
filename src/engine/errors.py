"""The errors the engine's calls refuse with: JSON-RPC's and A2A's, by the names and codes the specification gives.

Each is an exception that carries its code, so a socket can send it as a JSON-RPC error unchanged.
"""
from typing import Any, Optional


class EngineError(Exception):
    """A call refused. `code` and `name` are the specification's; `data` is plain JSON, or None."""
    code = -32603
    name = 'InternalError'

    def __init__(self, message: str, data: Any = None):
        super().__init__(message)
        self.message = message
        self.data = data

    def to_error(self) -> dict:
        """The JSON-RPC error object."""
        error: dict = {'code': self.code, 'message': self.message}
        if self.data is not None:
            error['data'] = self.data
        return error


class ParseError(EngineError):
    """JSON-RPC: a line that is not JSON in UTF-8."""
    code, name = -32700, 'JSONParseError'


class InvalidRequestError(EngineError):
    """JSON-RPC: a message that is not a request, a notification or a response; or one this binding refuses."""
    code, name = -32600, 'InvalidRequestError'


class MethodNotFoundError(EngineError):
    code, name = -32601, 'MethodNotFoundError'


class InvalidParamsError(EngineError):
    code, name = -32602, 'InvalidParamsError'


class TaskNotFoundError(EngineError):
    code, name = -32001, 'TaskNotFoundError'


class TaskNotCancelableError(EngineError):
    code, name = -32002, 'TaskNotCancelableError'


class UnsupportedOperationError(EngineError):
    code, name = -32004, 'UnsupportedOperationError'


class PushNotificationNotSupportedError(EngineError):
    code, name = -32003, 'PushNotificationNotSupportedError'


class ContentTypeNotSupportedError(EngineError):
    code, name = -32005, 'ContentTypeNotSupportedError'


class InvalidAgentResponseError(EngineError):
    """A2A: the agent's answer does not hold to the specification."""
    code, name = -32006, 'InvalidAgentResponseError'


class ExtendedAgentCardNotConfiguredError(EngineError):
    code, name = -32007, 'ExtendedAgentCardNotConfiguredError'


class ExtensionSupportRequiredError(EngineError):
    """A2A: the card marks an extension required and the client did not declare it."""
    code, name = -32008, 'ExtensionSupportRequiredError'


class VersionNotSupportedError(EngineError):
    code, name = -32009, 'VersionNotSupportedError'


class TaskGenerationMismatchError(EngineError):
    """A2A 1.1: the run has moved on since the generation the sender saw."""
    code, name = -32010, 'TaskGenerationMismatchError'


class ClientNotPermittedError(EngineError):
    """Tureen: a call that writes, refused to a connection that comes from something the daemon started."""
    code, name = -32050, 'ClientNotPermittedError'


class SessionNotFoundError(EngineError):
    """Tureen: no session of that id that the call can act on (none, or one the history does not list)."""
    code, name = -32051, 'SessionNotFoundError'


class DraftConflictError(EngineError):
    """Tureen: the draft is stored at a newer revision than the write names; `data.revision` is the stored one."""
    code, name = -32052, 'DraftConflictError'


class ArtifactNotFoundError(EngineError):
    """Tureen: no artifact of that id."""
    code, name = -32053, 'ArtifactNotFoundError'


class ArtifactMissingError(EngineError):
    """Tureen: the artifact's row is there and its file is gone."""
    code, name = -32054, 'ArtifactMissingError'


class ArtifactDamagedError(EngineError):
    """Tureen: the artifact's file differs from its row's size or sha256."""
    code, name = -32055, 'ArtifactDamagedError'


class UploadNotFoundError(EngineError):
    """Tureen: no upload of that id is open: it was finished, or dropped after waiting too long for its next piece."""
    code, name = -32056, 'UploadNotFoundError'


ERRORS = {error.code: error for error in (EngineError, ParseError, InvalidRequestError, MethodNotFoundError,
                                          InvalidParamsError, TaskNotFoundError, TaskNotCancelableError,
                                          PushNotificationNotSupportedError, UnsupportedOperationError,
                                          ContentTypeNotSupportedError, InvalidAgentResponseError,
                                          ExtendedAgentCardNotConfiguredError,
                                          ExtensionSupportRequiredError, VersionNotSupportedError,
                                          TaskGenerationMismatchError, ClientNotPermittedError,
                                          SessionNotFoundError, DraftConflictError, ArtifactNotFoundError,
                                          ArtifactMissingError, ArtifactDamagedError, UploadNotFoundError)}


def from_error(error: dict) -> EngineError:
    """The exception a JSON-RPC error object names; an unknown code is an `EngineError` with that code."""
    code = error.get('code')
    kind = ERRORS.get(code, EngineError) if isinstance(code, int) else EngineError
    made = kind(error.get('message', ''), error.get('data'))
    if kind is EngineError:
        made.code = error.get('code', EngineError.code)
    return made


def invalid(message: str, path: Optional[tuple] = None) -> InvalidParamsError:
    return InvalidParamsError(message, {'path': list(path)} if path else None)
