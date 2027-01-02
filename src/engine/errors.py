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


class HostNotFoundError(EngineError):
    """Tureen: no host of that id."""
    code, name = -32057, 'HostNotFoundError'


class HostError(EngineError):
    """Tureen: the host could not be reached, or answered with an error; the message says which, never with a key."""
    code, name = -32058, 'HostError'


class HostTimedOutError(EngineError):
    """Tureen: the host did not answer within the call's time; `data.seconds` is that time."""
    code, name = -32059, 'HostTimedOutError'


class CredentialRefusedError(EngineError):
    """Tureen: the key was refused, or the keyring could not keep, find or remove it. The host is left as it was."""
    code, name = -32060, 'CredentialRefusedError'


class ModelBusyError(EngineError):
    """Tureen: the model is in use, or another operation holds it; the message says what uses it."""
    code, name = -32061, 'ModelBusyError'


class JobNotFoundError(EngineError):
    """Tureen: no job of that id since the engine started."""
    code, name = -32062, 'JobNotFoundError'


class SettingRefusedError(EngineError):
    """Tureen: the settings store refused the value; the message is its own, for the row to show."""
    code, name = -32063, 'SettingRefusedError'


class KnowledgeNotFoundError(EngineError):
    """Tureen: no collection, document, index, chunk or preview of that id; `data` names which was asked."""
    code, name = -32064, 'KnowledgeNotFoundError'


class KnowledgeBusyError(EngineError):
    """Tureen: a job of the knowledge library works on what the call would change; the message says what to wait
    for or cancel."""
    code, name = -32065, 'KnowledgeBusyError'


class KnowledgeRefusedError(EngineError):
    """Tureen: the knowledge library refused what it was given (a file it cannot read, one too large, a source not
    ready, a model of another digest); the message is the library's own, for the view to show."""
    code, name = -32066, 'KnowledgeRefusedError'


class RecipeNotFoundError(EngineError):
    """Tureen: no recipe of that id (or name); `data` names which was asked."""
    code, name = -32067, 'RecipeNotFoundError'


class RecipeRefusedError(EngineError):
    """Tureen: a recipe that cannot be stored: its checks found something, or another recipe has its name. The
    message is the first finding's; `data.findings` holds each, `{field, message}`."""
    code, name = -32068, 'RecipeRefusedError'


class ServerNotFoundError(EngineError):
    """Tureen: no outside MCP server of that id; `data` names it."""
    code, name = -32069, 'ServerNotFoundError'


class FolderRefusedError(EngineError):
    """Tureen: a folder that may not be granted (`/`, Tureen's own, the home folder unconfirmed, none there, one
    granted already); `data.reason` says which (`agent_folders.REASONS`), the message says it in words."""
    code, name = -32070, 'FolderRefusedError'


class FolderNotFoundError(EngineError):
    """Tureen: no granted folder of that id; `data` names it."""
    code, name = -32071, 'FolderNotFoundError'


class ImportRefusedError(EngineError):
    """Tureen: a settings file not imported, nothing of it applied (step 9, WP-228): one that is not a settings file
    this version reads, `data.field` naming where, or one whose changes would wait while `data.reason` `waiting`: as many
    imports as are kept wait already. The message says why, in words."""
    code, name = -32072, 'ImportRefusedError'


class ImportNotFoundError(EngineError):
    """Tureen: no import of that id waits: it was confirmed or dismissed, or the daemon has stopped since; `data`
    names it."""
    code, name = -32073, 'ImportNotFoundError'


class AgentNotFoundError(EngineError):
    """Tureen: no saved agent of that id (step 11, WP-271); `data` names which was asked."""
    code, name = -32074, 'AgentNotFoundError'


class AgentRefusedError(EngineError):
    """Tureen: a saved agent that cannot be stored: its checks found something, or another agent has its name. The
    message is the first finding's; `data.findings` holds each, `{field, message}`."""
    code, name = -32075, 'AgentRefusedError'


class SkillNotFoundError(EngineError):
    """Tureen: no skill of that name in that place (step 13, WP-296); `data` names what was asked."""
    code, name = -32076, 'SkillNotFoundError'


class SkillRefusedError(EngineError):
    """Tureen: a skill not switched, or its scripts not let run, as asked; the message says why, in words, and
    `data.reason` is `reserved` (its name is kept for Tureen's built-in skills), `builtin` (a built-in skill's scripts
    always may), `changed` (its files are not those the caller's `hash` is of), `noScripts`, `notWatched` (a change
    to one of its files could go unseen) or `project` (a project's skills go by their folder's switch). Or a skill not
    removed (WP-306): `place` (it is not in Tureen's library, or that is kept in another place's folder), `inside` (it is
    not directly in it), `noTrash` (the trash refused, and the folder is as it was), `tooMuch` or `notDeleted` (nothing
    went, and it is as it was; or a part is left, and its row is dropped: the message says which). Or skills not brought in
    (WP-307): `archive` (it is not taken: `data.code` and `data.facts` are `skills.words.FAULTS`'), `notUnpacked`, `late`,
    `stopped`, `tooMany` (previews held) and `place`; and, as the reason of one skill that failed in `skills/install`,
    `exists`, `several`, `inside`, `taken`, `changed`, `noScripts` or `notInstalled`. Or one not updated or checked for an
    update (WP-310): `pinned`, `notGitHub`, `renamed` (its folder there now holds a skill of another name) or `checking` (another
    check is on its way). Or a search of SkillsMP
    with no answer to give (WP-309): `search`, `data.code` and `data.facts` being `skills.words.FAULTS`' (`facts.said` is what
    SkillsMP said), or `stopped`."""
    code, name = -32077, 'SkillRefusedError'


class SignInRefusedError(EngineError):
    """Tureen: a sign-in to an outside MCP server not begun, or not undone (step 16, WP-358): the message says why, for a
    person; `data` names the server and `code` is `mcp.oauth_http.SignInFailed`'s; with `busy`, `server` is the name of the
    server whose sign-in is under way."""
    code, name = -32078, 'SignInRefusedError'


class ServerReadError(EngineError):
    """Tureen: what an outside MCP server offers to read not listed, or one of it not read, for a person (step 17, WP-367): the
    message says why, in words; `data` names the server and its `code` is `off` (it, or its switch, is off), `signIn`
    (it asks for a sign-in), `notOffered` (it declares none), `notListed` (it does not offer that address, or that prompt),
    `refused` (the message is then the server's own words), `stopped`, or `failed`."""
    code, name = -32079, 'ServerReadError'


class ProjectNotFoundError(EngineError):
    """Tureen: no project of that id (step 23, WP-432); `data` names it."""
    code, name = -32080, 'ProjectNotFoundError'


class ProjectRefusedError(EngineError):
    """Tureen: a project that cannot be kept as given, `data.field` naming where (another project has its name, or something
    of it does not fit; `data.reason` `taken` and `data.name` for a name another has), or that takes no session, `data.reason` `archived`; the message says why, in words."""
    code, name = -32081, 'ProjectRefusedError'


class ProjectBusyError(EngineError):
    """Tureen: a project not deleted, since runs that began in it are not finished: `data.runs` holds each, `{taskId,
    contextId, title, kind, origin, state}`, the title, kind and origin its session's."""
    code, name = -32082, 'ProjectBusyError'


class ProjectModelsError(EngineError):
    """Tureen: nothing sent, since a model the session would use is not what the person knew its host as, and they have not said yes to it
    (step 23, WP-436, WP-445, `engine.project_models`). The message says all of it, in words. `data.project` is the id of the project whose
    default the session was begun with, null for none, and `data.models` each that is asked about: `{role, hostId, model, hostName, hostType, typeName, address, near,
    paid, was}`, `role` null for the session's own model, `was` what the default kept, or, with `chosen` true, what the person chose, or, with
    `sent` true, what an earlier run of the session kept. `among` is true for one of several models of a comparison or a conversation."""
    code, name = -32083, 'ProjectModelsError'


class ToolTrustRefusedError(EngineError):
    """Tureen: a tool of an outside MCP server not trusted as read-only in chats (step 24, WP-463): the message says why, in
    words; `data` names the server, and its `code` is one of `mcp_servers.TRUST_REFUSED`: `unavailable` (not listed, not
    accepted, not readable, or it or its server is off), `stale` (not the definition the person looked at), or `ineligible`
    (its server does say whether it is read-only)."""
    code, name = -32084, 'ToolTrustRefusedError'


class ProjectPlanNotFoundError(EngineError):
    """Tureen: no plan of a project of that id (step 25, WP-465); `data` names it, but where a run was sent for a task of one and its
    session works on none now."""
    code, name = -32085, 'ProjectPlanNotFoundError'


class ProjectPlanRefusedError(EngineError):
    """Tureen: a plan of a project not kept as given; the message says why, in words. `data.reason` is `taken` (`name` the other's), `many` (`most`),
    `long` (`size` and `most`, in bytes), `newer` (`newest`, the version written since), `versionGone` or `versionEmpty` (`version`), or `elsewhere`, for a
    session or a draft that is to work on a plan of another project than its own; `data.field` names where, for a name that does not fit too. Of a task: `taskChanged`,
    `taskMarked` and `taskOut` (`task`, as it is now), `taskGone` (`number`),
    and for a run that is not made besides `taskHeld`, `taskDone` (`task`) and `finished`, of the plan (`id`, `name`), with `was` the words the message was sent for, `{revision, text, section}` or null, beside
    `taskChanged` and `taskOut`, and `workChanged`, where it was sent for a task and its session is there for none now; `manyTasks` (`most`), and `empty` or `long` (`number`, null for a new one; `size` and `most`, in
    characters). Of a session's plan that is to be copied: `noProject` and `noPlan`."""
    code, name = -32086, 'ProjectPlanRefusedError'


class ProjectTaskChangedError(EngineError):
    """Tureen: an answer that would let a call of a run change something was not taken, since a task the run works on was changed since what it goes by (step 25, WP-465); the run
    waits on. The message says all of it, in words. `data.tasks` is each such task: `{planId, number, revision, done, out, reworded, was, now}`, `was` and `now` `{revision, text, section}`.
    A window answers again with what the person chose (`records.TASKS_AGREED`)."""
    code, name = -32088, 'ProjectTaskChangedError'


class ProjectPlanBusyError(EngineError):
    """Tureen: a plan of a project not deleted, since runs that work on it, or hold one of its tasks, are not finished: `data.runs` as in ProjectBusyError."""
    code, name = -32087, 'ProjectPlanBusyError'


ERRORS = {error.code: error for error in (EngineError, ParseError, InvalidRequestError, MethodNotFoundError,
                                          InvalidParamsError, TaskNotFoundError, TaskNotCancelableError,
                                          PushNotificationNotSupportedError, UnsupportedOperationError,
                                          ContentTypeNotSupportedError, InvalidAgentResponseError,
                                          ExtendedAgentCardNotConfiguredError,
                                          ExtensionSupportRequiredError, VersionNotSupportedError,
                                          TaskGenerationMismatchError, ClientNotPermittedError,
                                          SessionNotFoundError, DraftConflictError, ArtifactNotFoundError,
                                          ArtifactMissingError, ArtifactDamagedError, UploadNotFoundError, HostNotFoundError,
                                          HostError, HostTimedOutError, CredentialRefusedError, ModelBusyError,
                                          JobNotFoundError, SettingRefusedError, KnowledgeNotFoundError,
                                          KnowledgeBusyError, KnowledgeRefusedError, RecipeNotFoundError,
                                          RecipeRefusedError, ServerNotFoundError, FolderRefusedError,
                                          FolderNotFoundError, ImportRefusedError, ImportNotFoundError,
                                          AgentNotFoundError, AgentRefusedError, SkillNotFoundError,
                                          SkillRefusedError, SignInRefusedError, ServerReadError,
                                          ProjectNotFoundError, ProjectRefusedError, ProjectBusyError, ProjectModelsError,
                                          ToolTrustRefusedError, ProjectPlanNotFoundError, ProjectPlanRefusedError,
                                          ProjectPlanBusyError, ProjectTaskChangedError)}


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
