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


class InvalidParamsError(EngineError):
    code, name = -32602, 'InvalidParamsError'


class TaskNotFoundError(EngineError):
    code, name = -32001, 'TaskNotFoundError'


class TaskNotCancelableError(EngineError):
    code, name = -32002, 'TaskNotCancelableError'


class UnsupportedOperationError(EngineError):
    code, name = -32004, 'UnsupportedOperationError'


class ContentTypeNotSupportedError(EngineError):
    code, name = -32005, 'ContentTypeNotSupportedError'


class TaskGenerationMismatchError(EngineError):
    """A2A 1.1: the run has moved on since the generation the sender saw."""
    code, name = -32010, 'TaskGenerationMismatchError'


ERRORS = {error.code: error for error in (EngineError, InvalidParamsError, TaskNotFoundError, TaskNotCancelableError,
                                          UnsupportedOperationError, ContentTypeNotSupportedError,
                                          TaskGenerationMismatchError)}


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
