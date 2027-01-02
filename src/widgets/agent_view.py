"""An agent session: the task, the agent's host and model, the tools switched on, its folders, and the session's runs
on the shared timeline, with a run's controls. One kind of agent (step 11, WP-268, WP-270): a run with a working folder
chosen has the tools for files and commands, one without has none of them.

Everything shown of a run comes from its events: the timeline reads the session's log and follows a run that works.
A run is started with `engine.send` (the first makes the session), steered with a message, paused with
`engine.pause`, carried on or answered with a resume, and stopped with `engine.cancel_task`, each on a worker. The
orchestrator's replies are drawn as the chat's bubbles; each turn is a step, its calls one level in as cards whose
results the tools' renderers draw. A turn that said nothing (a reply of reasoning alone asked again, an empty one
nudged, a request that failed) draws no blank bubble: its step says, under its heading, what happened. A question of
the executor's (an approval, a limit) is the large approval card (`approval_card.ApprovalRow`), brought into view as it
arrives while the view follows the newest rows; a pause is the timeline's plain question row. A summary of earlier
work, made to fit the model's context, is a step of its own whose note says how much was summarised and opens to the
summary; what it summarised is still drawn above it. How the runs are drawn is `AgentRows`', which the Activity
window's page of a command's session draws with too.

The tools switched on are the session's settings (`request.tools`); a tab with no session keeps them in its draft.
Nothing switched, a run has the one default: every tool on, the file tools too (`presets.FILE_TOOLS`, which
Tureen's list of tools, the directory's, never names), and those an agent alone has, with a folder or none. A session
or draft kept from before whose settings name Conductor's preset (`_kind`) has Conductor's default, without them, and a
run of it is sent those names.
Nothing the tab writes names a preset but such a draft, which keeps Conductor's while its tools are not read
(`read_draft`).

A run with a file tool on works in a folder (`folder` in its request) and may use further ones (`allowedFolders`),
each a granted folder or one inside a granted folder, chosen with the folder picker (`agent_folders.FolderPicker`),
which shows each one's trust level and grants a folder chosen in the desktop's dialog after saying what that allows;
with none chosen, none granted, or the one chosen no longer granted, Run is off and a line says why and how to go on.
A session's folders are shown read-only while one of its runs is sent or under way, and can be chosen again between.
Closing the tab stops a run that works, keeping what it said; one that waits keeps waiting.

The run's area and the editor are split by a handle the person drags (`RunSplit`, WP-237), the editor with two fifths
of the height to begin with, or its least height where that is more. The editor holds the agent's row (the agent
chosen, its host and model, thinking, and a menu of the draft's and the run's actions), the task with Run at its right
and the line on why Run is off under it, then the folders in a scroller of their own (`folders_scroller`, WP-429), so that the task stays in view over a long list.
Beside both parts, the tab's full height, is the side pane (`side`, WP-412), whose panels are the
session's plan (`plan_panel`, WP-413: `plan_page`, and under it, WP-426, the plan's switches and that of the agent's
question to the person, `ask_switch`, WP-290), what its runs changed (`changes_panel`, WP-414), Memory (`memory_panel`,
WP-427: its switch, then the notes agents keep of the folders chosen, `folder_notes`, WP-382), the tools (`tools_panel`,
WP-415: a search over Tureen's, Files and Commands, and each outside server's), the skills
(`skills_page` in `skills_panel`, WP-420: what a run would be offered and what the session chooses of each), and
Sub-agents, Models, Asking and Limits (`session_panels`, WP-423: the tools of sub-agents and the session's guardrails),
and last Instructions (WP-429): the orchestrator's own for this tab in place of the setting's (`_system`, the
session's `request.system`), under it the four texts a person may change, the session's own (`guards.words`, WP-431), and
Your Instructions, to be read (`own_words`).
In recipe mode the form and the folder picker scroll together above Run, and the run's area has at least half of the
tab's height to begin with. Run stays in view in both, with the line on why it is off.

Saved agents (step 11, WP-272): the agent's drop-down offers the built-in ones, "Agent" and "Small Model" (WP-329,
`agent.saved.small_model`, in no store: its settings are copied like a saved agent's, the model chosen staying, and it
has no mark and no Save Changes, as Agent has none), then each saved agent (`agents/list`). Choosing one copies its
settings into the tab (`choose_agent`): the model, Thinking, the
instructions, the tools, the recipes its sub-agents may run (by name, made the ids of the saved prompt recipes of
those names), the roles, the allowed models and the session's own overrides; never the folders or the task. The
session, or the draft, keeps which agent it took them from and when that agent was last changed (`_agent`, the
settings part `agent`). A mark after the drop-down says the tab differs from the agent as it is now, and the menu then
offers Save Changes; Save as Agent… keeps the tab as a new one. Where the agent has changed since, or was deleted, a
line over the folders says so; nothing of a later change reaches the tab unless Use Its New Settings is pressed.

A message that begins with `/` is offered the names of the skills it may load as they are typed (`completion`, WP-304);
it is sent as it was typed, and the engine takes the name off.

A button at the start of the agent's row (in recipe mode, of Run's) folds the editor to that one line, which then says
what the tab will run and holds Run or Stop, and opens it again to the height it had (WP-269, `fold`); a drag of the
handle to its lowest folds it too, and Run folds it once the engine has the run. Each tab keeps its own fold and
height while it is open; nothing is stored.

The Plan panel (step 12, WP-283) shows the session's plan and the newest run's sub-agents' (`_show_plan`). While a run
is under way it reads them from the run's events as the timeline folds them (`plan-changed`, `run-changed`), with no
call for each; what the run has not written, a plan of an earlier run, from the engine's `sessions/plan`
(`_read_plan`), called once when the tab learns of the run. The plan document, which no event holds, is read beside it
(`sessions/planDocument`, WP-331), and again as a run writes a version and as the engine says the session changed
(`session_noticed`, WP-322b), which is all that tells of a document the person cleared. With no run under way, the panel is that call's answer,
called once when a session is opened in the tab and once when a run ends; an answer to an older call is not drawn.
Its button in the pane carries the count while steps are left. The pane opens by itself at the session's first plan, its
steps or its document, as it is written (`_plan_begun`, WP-413): only in the tab in view, where it would stand beside the run,
and not where the person has closed it in this tab. A recipe's tab has no Plan panel.

The Changes panel (step 22, WP-414), in a recipe's tab the only one, reads by the session's one reading of `changes/diff`
(`changes_reading`) and only while it is seen. The count under its button is of the newest run's files, with no call for it
(`run_changes.RunChanges.count`).

The Tools panel (step 22, WP-415), which a recipe's tab does not have, has under its button how many of its tools are on
of all, once they are read. Where Run is off for a file tool, the line under the task has a button that opens it
(`show_tools_button`); the guardrails' error has one to the panel it is of (`show_refused_button`, WP-423). Under them a
line says which other sessions have an unfinished run in the same folder, one inside it or one that holds it, with Show (`workers`,
`other_sessions.FolderWorkers`, WP-440), in a recipe's tab too. It is read while the tab is in view: as it opens, as its folder is
chosen and as any run moves.

Compact… (step 15, WP-337), in the menu, asks the engine for a look (`sessions/compact`, `dryRun`) and then the person
(`compact_dialog`). While a run works the asking waits for its next request, which a toast and a line under the timeline
say (`_compact_waits`); with none under way it is a run of its own (`answering.compacting`), which the tab follows, says
is at work and stops as it does a run of the agent's, and which is no "newest run" of the session's: how the last run
ended, its plan and its spending are still the agent's (`answering.newest`). Its note has Undo until a message is sent or a
run begins (WP-342, `compact_undo`); undone, the note says so and stays.
"""
from collections import Counter
from decimal import Decimal
from functools import cache, partial
from gettext import gettext as _, ngettext, pgettext
import json
import logging
import uuid
from types import SimpleNamespace
from typing import Any, Callable, Optional
from gi.repository import Adw, GLib, GObject, Gio, Gtk, Pango
from ..artifact_ids import parse_artifact_url
from ..tools import handles, host_search
from ..agent import create_skill, presets
from ..agent.request import RECIPE, recipe_params, send_params, steer_params
from ..agent.saved import SMALL_ID, small_model
from ..decision import Answer, parse_questions
from ..decision_run import questions_from_decide
from ..drafts import DraftController, read_draft, read_image, roles_of
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.artifacts import read_whole
from ..engine.connection import ConnectionClosed
from ..engine.errors import ProjectModelsError, ProjectPlanNotFoundError, ProjectPlanRefusedError
from ..history import display_chat_title
from ..image_generation import OPTIONS as IMAGE_OPTIONS
from ..import_words import thinking_line
from ..model_summary import amount
from ..records import MODEL_DEFAULT, WireOptions, chosen_thinking
from .. import named_diagrams, project_models, project_words, run_instructions as sent_parts, run_words, skill_choice
from ..project_giving import bound, differing, meanings, system_of
from ..run_words import ours as _ours, spending, walk as _walk
from ..sending import check_target
from ..settings_policy import PLAN_FIRST, WRITE_ASKING
from ..settings_registry import AGENT_PROMPT, DELEGATING_INSTRUCTIONS, OWN_INSTRUCTIONS, PLANNING_INSTRUCTIONS
from . import timeline as tl
from .answering import Answering, compacting, follows, group_of, newest, paused
from .agent_folders import FolderPicker, failed_words
from .folder_notes import FolderNotes
from .given_words import OwnWords, ProjectWords, default_line, text_field
from .what_is_sent import PLAN, WhatIsSent
from .works_on import WorksOn
from . import project_windows
from .agent_list import SaveAgentDialog, refused_words
from .changes_panel import ChangesPanel
from .changes_reading import ChangesReading
from .compact_dialog import CompactDialog, looked as compact_looked
from .compact_undo import CompactUndo
from .plan_comment_list import HELD, NEXT, RUN, PlanComments
from .make_project_plan import MakeProjectPlan
from .plan_page import PlanPage
from .other_sessions import FolderWorkers, SessionNames
from .project_button import ProjectButton
from .project_defaults import Says
from .queued_run import QueuedRun, last_run
from .server_button import ServerButton
from .server_prompts import ServerPrompts
from .skill_completion import SkillCompletion
from .skills_page import SkillsPage
from .approval_card import ApprovalRow, check_mark_words, tool_state
from .chat_input import CHOICES, STAYS, ChatInput
from .chat_view import ChatReplyRow, ChatUserRow, find_sent
from .decision_answers import CARDS, answer_card
from .model_target import TargetPicker
from . import chatgpt, feedback, reverting
from .host_look import HostLook
from .run_changes import RunChanges, changed_calls
from .run_split import FORM_LEAST, RUN_AREA_LEAST, RunSplit, page_scroller
from .side_pane import SidePane
from .reverting import FILE_TOOLS, Reverting
from .notes_read import GONE, THERE, Forgetting, NotesRead
from .session_guards import ASKING, GuardPanel
from .tool_switches import AgentSwitches, ToolSwitches, boxed
from .tool_view import figures, show_stored, text_result, tool_renderers

# How a reply's end says what the next turn is to do (`agent.loop.AGAIN`, `REASONED`, `EMPTY`, `CUT`, `CUT_REASONED`),
# that a stuck loop's warning went with its request (`agent.stuck.WARNED`), and its request's size against the model's
# context (`agent.loop.CONTEXT`, `NEAR_FULL`): the loop's names, kept here so the view stays light.
AGAIN, REASONED, EMPTY, CUT, CUT_REASONED, WARNED = 'again', 'reasoned', 'empty', 'cut', 'cutReasoning', 'warned'
CONTEXT, NEAR_FULL = 'context', 'nearFull'
# A run's states (`_status`) while it is under way: the Plan panel then reads its plan from its events.
UNDER_WAY = ('running', 'waiting', 'paused')
# The setting a run's spending is checked against (`settings_policy`).
COST_BUDGET = 'limits.cost_budget'
# A turn's step, the step a summary of earlier work is made in, and a recipe's step (`agent.loop.TURN`,
# `agent.summary.STEP`, `agent.player.STEP`).
TURN, SUMMARY_STEP, RECIPE_STEP = 'turn', 'summary', 'step'
# The step a recipe's check runs in, and the mark its call carries (`agent.player.CHECK_STEP`, `CHECK_MARK`, WP-231).
CHECK_STEP = CHECK_MARK = 'check'
# The profile an agent's run starts from, and the role whose model is the orchestrator's (`settings_store`).
AGENT_PROFILE = 'agent'
ORCHESTRATOR = 'orchestrator'
# What is put into one draft for the handles a call named (`AgentTab._opener`, WP-316): at most this much text in all,
# in bytes, and how long its reading is waited for, in seconds.
PUT_IN_BYTES = 1024 * 1024
PUT_IN_SECONDS = 10
# The height of the field of the tab's instructions, about ten lines, in pixels.
INSTRUCTIONS_HEIGHT = 200

log = logging.getLogger(__name__)


def _same_steps(reader, step_id, fields):
    """The ids of the run's steps that are one with the step `step_id` (its `fields`), in order: those of its name and
    owner with no other step of that owner between, as a turn a later stretch opened again after a question. A turn
    opened again after a summary of earlier work, and each summary, have a heading of their own."""
    groups = []
    for item in _walk(reader.root):
        if item.kind != rd.STEP or item.fields.get('owner') != fields.get('owner'):
            continue
        if groups and groups[-1][0] == item.fields.get('name'):
            groups[-1][1].append(item.id)
        else:
            groups.append((item.fields.get('name'), [item.id]))
    return next((ids for _name, ids in groups if step_id in ids), [step_id])


def _arguments(fields):
    """A call's arguments as an object, or {} where they do not read as one."""
    try:
        value = json.loads(fields.get('arguments') or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _handles_in(value) -> list:
    """Each handle written in the text of a JSON value's strings (`handles.IN_TEXT`), as (handle, path), in order; no kept
    form (`{{=text#1}}`), which names nothing to read."""
    if isinstance(value, str):
        return [match.groups() for match in handles.IN_TEXT.finditer(value)]
    inner = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [found for each in inner for found in _handles_in(each)]


def _put_in(value, texts: dict):
    """A copy of `value` with each handle in its text replaced by its text of `texts`; one with none there is left as
    it is written. The rest as in a call (`handles.replaced`): a kept form loses one `=`, what is put in is not read
    again, and an object's keys are not read."""
    return handles.replaced(value, lambda handle, path: texts.get((handle, path)))


def _held(session) -> dict:
    """The ids of the artifacts a session's runs name, by handle, as its reader (`SessionReader`) holds them: each
    call's result (`artifact` with `artifactUrl`), a sub-agent's calls among them, and each sub-agent's own answer. A
    handle is one artifact's in the whole session, whichever run or agent names it (`RunContext.artifact_named`)."""
    held: dict = {}
    for reader in session.runs.values() if session is not None else ():
        for item in _walk(reader.root):
            if item.kind == rd.TOOL_CALL:
                handle, url = _ours(item.fields).get('artifact'), _ours(item.fields).get('artifactUrl')
            elif item.kind == rd.SUBAGENT and isinstance(item.fields.get('result'), dict):
                handle, url = item.fields['result'].get('handle'), item.fields['result'].get('artifactUrl')
            else:
                continue
            if isinstance(handle, str) and isinstance(url, str):
                try:
                    held[handle] = parse_artifact_url(url)
                except ValueError:
                    pass
    return held


class _Opening:
    """A call being opened as a tab of its own while what its handles name is read: `named`, how often each (handle,
    path) is written; `texts`, what was read for them so far; `finish()`, called on the main loop once."""

    def __init__(self, named: Counter, finish: Callable[[], None]) -> None:
        self.named, self.finish = named, finish
        self.texts: dict = {}
        self.reading = self.ended = False
        self.timer = 0

    def end(self) -> None:
        """Nothing more is read for it, and its deadline is no longer waited for."""
        self.ended = True
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def read(self, engine, held: dict) -> None:
        """On a worker: the texts of the handles, from the artifacts `held` names, as a call is given them
        (`handles.text_of`). One that cannot be had, or would take the texts past `PUT_IN_BYTES`, has none."""
        left = PUT_IN_BYTES
        for handle in dict.fromkeys(handle for handle, _path in self.named):
            if handle not in held or self.ended:
                continue
            try:
                artifact = self._artifact(engine, handle, held[handle])
            except Exception as exc:
                log.warning('The artifact %s could not be read: %s', handle, exc)
                continue
            if artifact.size > PUT_IN_BYTES:
                continue
            for (name, path), times in self.named.items():
                if name != handle or self.ended:
                    continue
                try:
                    text = handles.text_of(artifact, path)
                    size = len(text.encode('utf-8')) * times
                except Exception as exc:  # no text, a path that leads nowhere, or its file gone or damaged
                    log.info('%s%s could not be put in: %s', handle, path, exc)
                    continue
                if size <= left:
                    left -= size
                    self.texts[(name, path)] = text

    @staticmethod
    def _artifact(engine, handle: str, artifact_id: str) -> handles.Artifact:
        """The artifact with its type and size as `artifacts/read` says them, its bytes read once, when wanted."""
        known = engine.read_artifact({'artifactId': artifact_id, 'length': 0})
        return handles.Artifact(handle, artifact_id, known['mediaType'], known['size'],
                                cache(lambda: read_whole(engine, artifact_id)[0]))


def _recipe_in_folder(recipe):
    """Whether a stored recipe works in a folder (`agent.recipe.works_in_folder`, loaded once a recipe is shown)."""
    from ..agent.recipe import works_in_folder
    return works_in_folder(recipe.get('document') if isinstance(recipe, dict) else None)


def _agent_part(value):
    """A session's or draft's `agent` part as the tab keeps it, `{id, name, updatedAt}` each text; None where it does
    not read as one."""
    if not isinstance(value, dict) or set(value) != {'id', 'name', 'updatedAt'} or not all(
            isinstance(part, str) and part for part in value.values()):
        return None
    return dict(value)


def _buffer_text(view):
    buffer = view.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)


def _quiet(fields):
    """Whether a reply is drawn as nothing: it ended having said nothing (reasoning alone, calls alone, an empty
    reply or a failed request), which its step's note or its calls' cards say instead."""
    return fields.get('role') == 'assistant' and not fields.get('text') and not fields.get('open')


def spending_words(reader):
    """The status line of a run's spending and its budget, or '' when there is nothing to say."""
    known, unknown = spending(reader)
    budget = ((reader.root.fields.get('request') or {}).get('settings') or {}).get(COST_BUDGET)
    budget = budget.get('value') if isinstance(budget, dict) else None
    budget = budget if isinstance(budget, (int, float)) and not isinstance(budget, bool) else None
    if known is None and budget is None:
        return ''
    spent = amount(Decimal(str(known or 0)))
    # Translators: what an agent's run has spent so far, in US dollars, and its budget.
    lines = [_('Spent so far: ${0} of a ${1} budget').format(spent, amount(Decimal(str(budget))))
             if budget is not None else _('Spent so far: ${0}').format(spent)]
    if unknown:
        lines.append(_('Some of what the run used has no known cost: its host did not say, and it lists no prices.'))
    return '\n'.join(lines)


def decide_result(fields, host_name=lambda host_id: None):
    """A `decide` call's answers as the decision tab draws them, one card each, from the questions its arguments
    asked and the answers its structured result gives; the words the model read where either does not read. A box
    question is drawn without its image, which the call named by its handle."""
    answers = (_ours(fields).get('structured') or {}).get('answers') if isinstance(
        _ours(fields).get('structured'), dict) else None
    if not isinstance(answers, dict) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    try:
        questions = parse_questions(questions_from_decide(_arguments(fields)['questions']))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for question in questions:
            given = answers.get(question.name)
            if not isinstance(given, dict) or given.get('type') not in CARDS:
                answer = Answer(question.name, 'missing')
            else:
                answer = Answer(question.name, given['type'], given.get('answer'), given.get('confidence'),
                                given.get('probabilities') or {}, given.get('legend') or {}, given.get('box'),
                                given.get('note') or '', given.get('extra') or {})
            box.append(answer_card(question, answer, {'images': []}, lambda image, done: None))
    except Exception:
        return text_result(fields, host_name)
    said = figures(fields, host_name)
    if said is not None:
        box.append(said)
    return box


class AgentStepRow(tl.StepRow):
    """A turn: its heading, and under it what the turn did when it said nothing, and the notice of a request its host
    refused as too long (`refused`), whose words the note gives."""

    def draw(self, fields):
        super().draw(fields)
        said = self.said()
        self.footnote(said.get('note'))
        self.show_refused(said.get('refused'))


class AgentToolRow(tl.ToolRow):
    """A call: its tool's title and state, the role, host and model it used, its arguments collapsed, its result,
    and, for a call that asked a model, a button that opens what it asked in a tab of its own. A file tool's call that
    changed a file (`file`, `reverting.Reverting.step`) has Revert, pressable as that says, says when its change was
    reverted, and how the last revert went for its file. A call that saved a note (`kept`, `notes_read.Forgetting.step`) has
    Forget while the note is as it was saved, and else says how it stands."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.line = tl._caption('', 'dim-label')
        self.card.insert_child_after(self.line, self.name.get_parent())
        self.open_button = Gtk.Button(halign=Gtk.Align.START, visible=False)
        self.open_button.connect('clicked', lambda *args: self._open())
        self.card.append(self.open_button)
        self.revert_button = Gtk.Button(label=_('Revert…'), halign=Gtk.Align.START, visible=False)
        self.revert_button.connect('clicked', lambda *args: self._revert())
        self.card.append(self.revert_button)
        self.forget_button = Gtk.Button(label=_('Forget…'), halign=Gtk.Align.START, visible=False)
        self.forget_button.connect('clicked', lambda *args: self._forget())
        self.card.append(self.forget_button)
        self.reverted = tl._label(css_classes=['dim-label'], visible=False)
        self.card.append(self.reverted)

    def _revert(self):
        found = self.said().get('revert') if self.row is not None else None
        if found is not None:
            found()

    def _forget(self):
        kept = self.said().get('kept') if self.row is not None else None
        if kept is not None:
            kept['forget']()

    def _open(self):
        found = self.said().get('open') if self.row is not None else None
        if found is None:
            return
        try:
            found[1]()
        except Exception:  # what a model asked that the new tab cannot hold: nothing opened, and nothing raised
            log.exception('A step could not be opened as a session of its own')

    def draw(self, fields):
        super().draw(fields)
        said = self.said()
        title = tl.plain(said.get('title') or fields.get('name'))
        self.name.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        # How it stands in the compact card's words: a refused or unanswered call says so, not "Done".
        self.state.set_text(tool_state(fields, bool(said.get('working'))))
        self.line.set_text(tl.plain(said.get('line')))
        self.line.set_visible(bool(said.get('line')))
        found = said.get('open')
        self.open_button.set_visible(found is not None)
        if found is not None:
            self.open_button.set_label(found[0])
            self.open_button.set_sensitive(not said.get('opening'))
        changed = said.get('file')
        self.revert_button.set_visible(changed is not None and not changed['reverted'])
        if changed is not None:
            self.revert_button.set_sensitive(changed['can'])
            self.revert_button.set_tooltip_text(changed['why'])
            if changed['reverted']:
                self.state.set_text(_('Reverted'))
        kept = said.get('kept')
        self.forget_button.set_visible(kept is not None and kept['state'] == THERE)
        if kept is not None and kept['state'] != THERE:
            self.state.set_text(_('Forgotten') if kept['state'] == GONE else _('Changed since'))
        outcome = (changed or kept or {}).get('outcome')
        self.reverted.set_text(outcome or '')
        self.reverted.set_visible(bool(outcome))
        self.footnote(said.get('note'))


# The rows an agent's session is drawn with, by the timeline's kinds (`AgentRows`).
ROW_WIDGETS: dict = {tl.USER: ChatUserRow, tl.ASSISTANT: ChatReplyRow, tl.STEP: AgentStepRow,
                     tl.TOOL: AgentToolRow, tl.INTERRUPT: ApprovalRow}


def agent_heading(agent) -> str:
    """A sub-agent's heading: its name, its recipe's beside it, its model and its thinking, which a record from before it
    was kept does not say."""
    thinking = thinking_line(agent.thinking) if agent.thinking is not None else ''
    return ' · '.join(part for part in (agent.name, agent.recipe, agent.target.get('model'), thinking) if part)


def _the_runs(item) -> bool:
    """Whether a reply or a call is the run's first agent's: a sub-agent's (`owner`) is never the run's answer, nor
    what its note stands under (WP-262). A question is the run's whoever asks."""
    return item.kind == rd.INTERRUPT or not item.fields.get('owner')


def ended_row(reader) -> bool:
    """Whether the run's last stretch has a closing row of its own (stopped, failed, cut off: `EndingRow`), which then
    says how the run's plan stood at its end (`run_words.plan_ended_words`, WP-286)."""
    stretches = reader.root.children
    return bool(stretches) and tl._ending_fields(stretches[-1], reader.root) is not None


def _plan_note(reader) -> list:
    """The words of a run that ended with its plan's steps left (`run_words.plan_ended_words`, WP-286), as a note
    after its closing's (`run_note`), where no closing row of its own says them (`ended_row`)."""
    words = run_words.plan_ended_words(reader.root) if not ended_row(reader) else ''
    return [words] if words else []


def run_note(reader):
    """How a run ended, where its closing says (`note`: a limit, a stuck loop, a question not answered), and then how
    its plan stood where steps are left (`_plan_note`, WP-286): (the id of the row it is shown under, its words), or
    None. It stands under the run's last reply, card or question shown, its first agent's (`_the_runs`); not when it
    only says again the title of the limit's question right above it."""
    said = [stretch.fields.get('figures') or {} for stretch in reader.root.children]
    said = [figures for figures in said if isinstance(figures.get('note'), str) and figures['note']]
    planned = _plan_note(reader)
    if not said and not planned:
        return None
    last = None
    for item in _walk(reader.root):
        if not _the_runs(item):
            continue
        if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' and not _quiet(item.fields):
            last = item
        elif item.kind in (rd.TOOL_CALL, rd.INTERRUPT):
            last = item
    if last is None:
        return None
    if last.kind == rd.INTERRUPT:
        together = group_of(reader, last.fields)
        last = together[0] if together else last  # the others have no card of their own (WP-461)
    if last.kind == rd.INTERRUPT and last.fields.get('reason') == ev.LIMIT:
        said = [figures for figures in said if not figures.get('limit')]  # its question's title says it
    notes = [figures['note'] for figures in said] + planned
    return (last.id, '\n'.join(notes)) if notes else None


def unplaced_note(reader):
    """How a run ended, where its closing says, and how its plan stood (`_plan_note`), where nothing was drawn to
    stand under; else None."""
    said = [(stretch.fields.get('figures') or {}).get('note') for stretch in reader.root.children]
    said = [note for note in said if isinstance(note, str) and note] + _plan_note(reader)
    drawn = any(_the_runs(item) and (
        (item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' and not _quiet(item.fields))
        or item.kind in (rd.TOOL_CALL, rd.INTERRUPT)) for item in _walk(reader.root))
    return '\n'.join(said) if said and not drawn else None


def turn_note(step):
    """What a turn that said nothing did, read from its replies' ends: asked again after reasoning alone, nudged
    after an empty reply, told of a reply cut off as it wrote a call or as it reasoned, a request that failed; and a
    stuck loop's warning sent with it."""
    lines = []
    for item in step.children:
        if item.kind != rd.MESSAGE or item.fields.get('role') != 'assistant':
            continue
        ours = _ours(item.fields)
        if ours.get('status') == 'failed':
            lines.append(_('The request failed: {0}').format(ours.get('error') or _('Error occurred.')))
        elif ours.get(AGAIN) == REASONED:
            lines.append(_('The reply held only reasoning, so the model was asked again.'))
        elif ours.get(AGAIN) == EMPTY:
            lines.append(_('The reply was empty, so the model was asked to answer or call a tool.'))
        elif ours.get(AGAIN) == CUT:
            lines.append(_('The reply was cut off at its length limit while it wrote a tool call, so no call of it '
                           'was run.'))
        elif ours.get(AGAIN) == CUT_REASONED:
            lines.append(_('The reply was cut off as the model reasoned. The model was told.'))
        if ours.get(WARNED):
            lines.append(_('The model was warned that it was repeating a call.'))
        size = ours.get(CONTEXT)
        if ours.get(NEAR_FULL) and isinstance(size, dict) and isinstance(size.get('limit'), int):
            used = (size.get('tokens') or 0) + (size.get('output') or 0)
            words = (_('This request fills {percent} of the model’s context, as the host counted it: {used} of its {limit} '
                       'tokens.') if type(size.get('counted')) is int else
                     _('This request fills about {percent} of the model’s context: about {used} of its '
                       '{limit} tokens.'))
            lines.append(words.format(percent=f"{-(-100 * used // size['limit'])}%", used=used,
                                      limit=size['limit']))
    return '\n'.join(lines) or None


class AgentsList(Gtk.Box):
    """A run's sub-agents the model started (WP-262), as a list under the run: each one's heading
    (`agent_heading`), its state and turns, and Stop while it works under a live run (`run_words.agents`: under one that ended none
    works), which calls `stop(task_id, agent_id, failed)`; `failed()`, called where the stop could not be asked,
    gives the button back. Hidden for a run with none. `show(reader)` draws a run, the newest the owner shows."""

    def __init__(self, stop: Callable[[str, str, Callable[[], None]], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12,
                         visible=False)
        self.stop = stop
        self.heading = Gtk.Label(label=_('Sub-agents'), xalign=0, css_classes=['heading'])
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.append(self.heading)
        self.append(self.list)
        # Stop of each working agent, by its id; what is drawn, so a run changed the same is not drawn again.
        self.buttons: dict = {}
        self._drawn: Optional[tuple] = None

    def show(self, reader) -> None:
        found = run_words.agents(reader.root) if reader is not None else []
        drawn = (reader.task_id if reader is not None else None,
                 [(agent.id, agent.name, agent.recipe, agent.state, agent.turns) for agent in found])
        if drawn == self._drawn:
            return
        self._drawn = drawn
        self.list.remove_all()
        self.buttons = {}
        for agent in found:
            box = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
            name = Gtk.Label(label=tl.plain(agent_heading(agent)), xalign=0, hexpand=True,
                             ellipsize=Pango.EllipsizeMode.END)
            state = Gtk.Label(label=run_words.agent_state_words(agent.state), css_classes=['dim-label'])
            turns = Gtk.Label(label=run_words.turns_words(agent.turns), css_classes=['dim-label'])
            for each in (name, state, turns):
                box.append(each)
            if agent.state == run_words.WORKING:
                button = Gtk.Button(label=_('Stop'), valign=Gtk.Align.CENTER)
                button.update_property([Gtk.AccessibleProperty.LABEL],
                                       [_('Sub-agent {0}: {1}').format(agent.name, _('Stop'))])
                button.connect('clicked', self._stopped, reader.task_id, agent.id)
                self.buttons[agent.id] = button
                box.append(button)
            self.list.append(box)
        self.set_visible(bool(found))

    def _stopped(self, button, task_id, agent_id) -> None:
        button.set_sensitive(False)  # one press asks; the list is drawn again as the agent ends
        self.stop(task_id, agent_id, lambda: button.set_sensitive(True))


class AgentRows:
    """How a session's runs are drawn on a timeline, one way in the Agents tab and on the Activity window's page of a
    command's session (a chat's or a tool run's session there too): the rows (`ROW_WIDGETS`) and the tools'
    renderers (`make_timeline`), the rows left out (`hidden`: a turn opened again after a question, a reply that
    said nothing), and what each row is told (`labels`: a turn's heading and notes, a call's tool title, how it
    stands and the role, host and model it used, a reply's model, how a run ended, and a question's card).

    Made with the window's `engine` and `directory` and `submit(work)`; `opener(name, arguments, ours, row_id)`
    is the tab's (a call opened as a session of its own), None where nothing is opened; `opening` holds the ids of the
    rows whose call is being opened, their button off meanwhile. `answers` (`answering.Answering`) is
    given once the timeline is made; until then a question's card is told nothing. The owner calls `runs_changed()`
    as the timeline's runs change.

    The session's plan document at full size is a window of its own (`session_plan_window.SessionPlanWindow`, WP-332), one at a time,
    opened by the timeline's `open-plan` and `compare-plan` and the tab's Plan panel (`open_plan`); so are the files its runs changed
    (`changes_window.ChangesWindow`, WP-377), opened by a run's line of them (`run_changes`, the timeline's `open-changes`),
    the agent tab's Changes panel and the Activity window's Show Changes (`open_changes`), the panel and the window reading as one
    (`changes_reading`); and each named diagram of the session (`diagram_versions`, WP-401), opened by the
    timeline's `open-diagram`, the tab's Plan panel and a plan that shows it (`open_diagram`). They are the owner's as the timeline is: the owner calls `plan_moved()` as its
    runs or its answers move, `rejoined()` once attached again, `close_windows()` as it ends, and `close()` for good. The person's comments on the document (`comments`, WP-333) are the agent tab's, which has a
    draft to keep them in and a composer; the Activity window's page has none, and its plan's window takes no comment."""

    def __init__(self, engine, directory, submit: Callable, opener: Optional[Callable] = None) -> None:
        self.engine, self.directory, self.submit, self.opener = engine, directory, submit, opener
        self.opening: set = set()
        self.timeline: Optional[tl.Timeline] = None
        self.answers: Optional[Answering] = None
        # The replies drawn as nothing (`_quiet`), by row id: one once quiet stays left out.
        self.quiet: set = set()
        # A command's output as it came, left out once its call has its result (`_output_done`), by row id.
        self.outputs: set = set()
        # Each run's sub-agents the model started (`agents_of`), by its task id, read again as the runs change; the
        # ids of the headings of those announced again, left out.
        self.agents: dict = {}
        self.further: set = set()
        # Putting back what the file tools changed; `changes_read()` the owner's, called once the list is read again.
        self.reverting = Reverting(engine, self.call, self._session_id, self._reverting_changed,
                                   lambda: self.timeline, directory)
        # The line of the files each run changed, and the window that shows them (WP-377), while it is open.
        self.run_changes = RunChanges(engine, self.call, lambda: self.timeline)
        self.reverting.told = self._put_back
        self.changes_window: Any = None
        # The titles of other sessions, for a step or a change that names one (WP-440).
        self.names = SessionNames(engine, self.call)
        self.changes_reading = ChangesReading(engine, self.call, self._session_id, lambda: self.timeline)
        # Forget beside a step that saved a note, and what a run was sent of them, opened from its head (WP-375).
        self.forgetting = Forgetting(engine, directory, self.call, self._relabel, lambda: self.timeline)
        self.notes_dialog: Any = None  # the notes a run was sent, shown last, for tests
        self.stored_dialog: Any = None  # the stored text a line of what was put in opened last, for tests
        self.changes_read: Optional[Callable[[], None]] = None
        # The window of the session's plan document (WP-332), while it is open; and whether it offers to make the session's plan the project's (WP-470), which the Activity window's page does not.
        self.plan_window: Any = None
        self.makes_plans = False
        # The windows of the session's named diagrams (WP-401) that are open, by name.
        self.diagram_windows: dict = {}
        self.comments: Optional[PlanComments] = None
        # The session's compacts that were undone, each with the run that undid it (WP-342), and the agent tab's Undo of the
        # latest; None on the Activity window's page, where a compact is not made either.
        self.undone: dict = {}
        self.compact_undo: Optional[CompactUndo] = None

    def call(self, call, then=None) -> None:
        """An engine call on a worker; `then(result, error)` on the main loop after it."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            if then is not None:
                GLib.idle_add(lambda: then(result, error) and False)
        if not self.submit(work) and then is not None:
            then(None, RuntimeError(_('Error occurred.')))

    def _session_id(self):
        session = self.timeline.session if self.timeline is not None else None
        return session.session_id if session is not None else None

    def _relabel(self) -> None:
        if self.timeline is not None:
            self.timeline.relabel()

    def _reverting_changed(self) -> None:
        self._relabel()
        self._follow_changes()
        if self.changes_read is not None:
            self.changes_read()
        if self.changes_window is not None:
            self.changes_window.reverting_moved()

    def _follow_changes(self) -> None:
        """The line of the files each run that ended changed, read where it is not."""
        session = self.timeline.session if self.timeline is not None else None
        if session is not None:
            self.run_changes.follow(session.ordered(), self.reverting.changes)

    def _put_back(self, params: dict) -> None:
        self.run_changes.put_back(params.get('runId'))
        self.changes_reading.put_back()

    def show_changes_run(self) -> Optional[str]:
        """The run at work, or that waits, once a file tool of it has changed something: what the Activity window's Show Changes
        opens, for its line comes as it ends. None else."""
        reader = newest(self.timeline)
        return reader.task_id if reader is not None and not reverting.ended(reader) and changed_calls(reader) else None

    def open_changes(self, run_id: Optional[str], whole: bool = False) -> None:
        """The changes' window at a run of the session, or at the `whole` of it: the one open, or a new one."""
        if self.timeline is None or self._session_id() is None or run_id is None:
            return
        if self.changes_window is None:
            from .changes_window import ChangesWindow
            self.changes_window = ChangesWindow(self, run_id, whole)
        elif whole:
            self.changes_window.show_session()
        else:
            self.changes_window.show_run(run_id)
        self.changes_window.present()

    def make_timeline(self, **kwargs) -> tl.Timeline:
        """The timeline these rows are drawn on, with the tools' renderers (`decide` as the decision tab draws it)."""
        renderers = dict(tool_renderers(lambda artifact_id: read_image(self.engine, artifact_id), self.submit,
                                        self.host_name, self.names))
        renderers['decide'] = lambda fields: decide_result(fields, self.host_name)
        self.timeline = tl.Timeline(renderers=renderers, labels=self.labels, hide=self.hidden,
                                    row_widgets=ROW_WIDGETS, **kwargs)
        self.timeline.connect('open-plan', lambda _timeline, version: self.open_plan(version))
        self.timeline.connect('compare-plan', lambda _timeline, version: self.open_plan(None, version))
        self.timeline.connect('open-diagram', lambda _timeline, name, version: self.open_diagram(name, version))
        self.timeline.connect('open-project-plan', lambda _timeline, plan_id, version: project_windows.open_plan(plan_id, version or None))
        self.timeline.connect('open-project-diagram', lambda _timeline, diagram_id, name, version: project_windows.open_diagram(
            {'id': diagram_id}, name, version))
        self.timeline.connect('open-changes', lambda _timeline, run_id: self.open_changes(run_id))
        self.timeline.connect('open-notes', lambda _timeline, fields: self.show_notes(fields))
        self.timeline.connect('open-stored', lambda timeline, name, artifact_id: show_stored(
            timeline, name, artifact_id, lambda found: read_image(self.engine, found), self.submit,
            lambda dialog: setattr(self, 'stored_dialog', dialog)))
        self.timeline.connect('open-server', tl.open_server)
        self.timeline.connect_after('answer', lambda *_args: self.plan_moved())  # once the owner has taken it
        return self.timeline

    def show_notes(self, fields: dict) -> None:
        """The notes a run was sent, from its log's item."""
        self.notes_dialog = NotesRead(fields)
        self.notes_dialog.present(self.timeline)

    def open_plan(self, version: Optional[int], against: Optional[int] = None) -> None:
        """The plan's window at a version of the session's document, or at the answer the plan's question asks about (None) against the version `against`: the one open, or a new one."""
        session_id = self._session_id()
        if self.timeline is None or self.answers is None or session_id is None:
            return
        if self.plan_window is None:
            from .session_plan_window import SessionPlanWindow
            window = self.plan_window = SessionPlanWindow(self, session_id, version, against)
        else:
            window = self.plan_window
            if version is None:
                window.show_answer(against)
            else:
                window.show_version(version)
        window.present()

    def open_diagram(self, name: str, version: Optional[int] = None, of_project: bool = False) -> None:
        """The window of one of the session's named diagrams at a version of it, or at its newest: the one open, or a new
        one; or, `of_project`, of one of the project the session is in."""
        session_id = self._session_id()
        if self.timeline is None or session_id is None:
            return
        if of_project:
            def found(session: Any, _error: Any) -> None:
                if session is not None and session.get('projectId') is not None:
                    project_windows.open_diagram({'projectId': session['projectId']}, name, version)
            self.call(lambda: self.engine.get_session({'contextId': session_id}), found)
            return
        window = self.diagram_windows.get(name)
        if window is None:
            from .diagram_versions import named_window
            window = self.diagram_windows[name] = named_window(self, session_id, name, version)
        else:
            window.named.show_version(version)
        window.present()

    def diagram_run(self) -> Optional[str]:
        """The newest run once it has ended, an agent's or a recipe's: what the owner's Show as Diagram draws (WP-402)."""
        reader = newest(self.timeline)
        kind = (reader.root.fields.get('request') or {}).get('kind') if reader is not None else None
        return reader.task_id if kind in ('agent', RECIPE) and reverting.ended(reader) else None

    def show_run(self, opener: Gtk.Widget, said: Callable[[str], None]) -> None:
        """That run as a diagram in its window, titled as the session is; `said(words)` where it could not be read."""
        run_id, session_id, engine = self.diagram_run(), self._session_id(), self.engine
        if run_id is None:
            return
        from ..diagrams.agentflow import of_run
        from .diagram_window import show_flow

        def read():
            session = engine.get_session({'contextId': session_id}) or {}
            return (tl.plain(display_chat_title(session.get('title') or '')),
                    of_run(engine.run_outline({'taskId': run_id})))
        show_flow(opener, self.call, read, run_id, lambda _found, error: said(str(error)))

    def plan_moved(self) -> None:
        for window in list(self.diagram_windows.values()):
            window.named.moved()
        if self.comments is not None and self.timeline is not None:
            self.comments.moved(self.timeline.session)
        if self.plan_window is not None:
            self.plan_window.moved()
        self.changes_reading.moved()

    def rejoined(self) -> None:
        self.run_changes.again()
        self.reverting.read()  # what was put back meanwhile was not told
        self.changes_reading.again()
        if self.plan_window is not None:
            self.plan_window.rejoin()
        for window in list(self.diagram_windows.values()):
            window.named.rejoin()

    def close_windows(self) -> None:
        for window in (*self.diagram_windows.values(), self.plan_window, self.changes_window):
            if window is not None:
                window.close()

    def close(self) -> None:
        """The view is closed for good: nothing more is followed."""
        self.close_windows()
        self.forgetting.close()
        self.reverting.close()
        self.run_changes.close()
        self.changes_reading.close()

    def host_name(self, host_id):
        return (self.directory.host(host_id) or {}).get('name')

    def reader_of(self, row):
        session = self.timeline.session if self.timeline is not None else None
        return session.runs.get(row.task_id) if session is not None else None

    def _output_done(self, row) -> bool:
        """Whether a row is a command's output as it came whose call has its result now, which shows the output, or
        whose run has ended (a stopped run's call that never got one)."""
        if row.kind != tl.NOTE or tl.progress_output(row.fields) is None:
            return False
        reader = self.reader_of(row)
        if reader is None:
            return False
        if reverting.ended(reader):
            return True
        call_id = (row.fields.get('content') or {}).get('toolCallId')
        item = reader.item(f'{row.task_id}/{rd.TOOL_CALL}:{call_id}') if call_id else None
        return item is not None and item.fields.get('state') == rd.CALL_ANSWERED

    def agents_of(self, reader) -> dict:
        """A run's sub-agents the model started, by id (`run_words.agents`), read again once `runs_changed`."""
        found = self.agents.get(reader.task_id)
        if found is None:
            found = self.agents[reader.task_id] = {agent.id: agent for agent in run_words.agents(reader.root)}
        return found

    def hidden(self, row) -> bool:
        if row.kind == tl.SUBAGENT:
            # A sub-agent announced again (a later stretch, more sent to it) is the same agent going on: the reader's
            # further item for it, placed under the same call after the first, is drawn under the first's heading.
            reader = self.reader_of(row)
            agent = self.agents_of(reader).get(row.fields.get('subagentRunId')) if reader is not None else None
            return agent is not None and agent.items[0].id != row.id
        if row.kind == tl.NOTE:
            return (row.id in self.outputs or self._output_done(row)
                    or row.fields.get('name') == ev.COMPACT_UNDONE)  # said on the note of the compact it undid
        if row.kind == tl.STEP:
            # A turn the engine opened again in a later stretch (after a question was answered) is the same turn:
            # no second heading, its rows simply follow; after a summary it has its heading again.
            reader = self.reader_of(row)
            return reader is not None and _same_steps(reader, row.id, row.fields)[:1] != [row.id]
        if row.kind == tl.INTERRUPT:
            reader = self.reader_of(row)
            return reader is not None and follows(reader, row.fields)  # drawn on the card of its group's first (WP-461)
        return row.kind == tl.ASSISTANT and (row.id in self.quiet or _quiet(row.fields))

    def runs_changed(self) -> None:
        """The timeline's runs changed: a reply that has come to say nothing is left out from now on; the runs'
        sub-agents are read again, and a sub-agent's heading announced again left out."""
        self.agents = {}
        session = self.timeline.session if self.timeline is not None else None
        quiet, further = set(), set()
        for reader in (session.runs.values() if session is not None else ()):
            quiet |= {item.id for item in _walk(reader.root) if item.kind == rd.MESSAGE and _quiet(item.fields)}
            further |= {item.id for agent in self.agents_of(reader).values() for item in agent.items[1:]}
        outputs = {row.id for row in (self.timeline.store if self.timeline is not None else ())
                   if row.kind == tl.NOTE and row.id not in self.outputs and self._output_done(row)}
        regroup, self.further = further != self.further, further
        if not quiet <= self.quiet or outputs or regroup:
            self.quiet |= quiet
            self.outputs |= outputs
            if self.timeline is not None:
                self.timeline.refilter()
        self.reverting.runs_changed(session.runs.values() if session is not None else ())
        self._follow_changes()
        undone = run_words.undone(reader.root for reader in (session.ordered() if session is not None else ()))
        if undone != self.undone:
            self.undone = undone
            if self.timeline is not None:
                self.timeline.relabel()

    def note_of(self, row):
        reader = self.reader_of(row)
        found = run_note(reader) if reader is not None else None
        return found[1] if found is not None and found[0] == row.id else None

    def _tool_labels(self, row, reader):
        fields = row.fields
        name = fields.get('name') or ''
        tool = self.directory.tool(name)
        arguments = _arguments(fields)
        ours = _ours(fields)
        parts = []
        if isinstance(arguments.get('role'), str) and arguments['role']:
            parts.append(_('Role: {0}').format(arguments['role']))
        model = arguments.get('model') if isinstance(arguments.get('model'), dict) else {}
        host = (self.host_name(ours['host']) or ours['host']) if isinstance(ours.get('host'), str) else model.get('host')
        used = ours.get('model') if isinstance(ours.get('model'), str) else model.get('name')
        parts += [str(each) for each in (host, used) if each]
        came = ours.get('outside') if isinstance(ours.get('outside'), dict) else None
        if came is not None:  # an outside server's tool: said so, by its server, as the record kept it
            parts.insert(0, _('From outside Tureen: the server {0}, its tool {1}').format(
                came.get('server') or '', came.get('tool') or ''))
        if ours.get(CHECK_MARK) is True:  # a recipe's check, Tureen's call after the answer (WP-231)
            parts.insert(0, check_mark_words())
        run = reader.root.fields
        said = {'title': tool['title'] if tool else name, 'line': ' · '.join(parts), 'note': self.note_of(row),
                'working': run.get('state') in (rd.NEW, rd.WORKING) and not run.get('truncated')}
        if name in FILE_TOOLS:
            prefix = f'{row.task_id}/{rd.TOOL_CALL}:'
            step = self.reverting.step(reader, row.id[len(prefix):] if row.id.startswith(prefix) else None)
            if step is not None:
                said['file'] = step
                said['revert'] = lambda change=step['change']: self.reverting.revert(change)
        if name == presets.MEMORY_TOOLS[0]:  # `remember`
            said['kept'] = self.forgetting.step(fields)
        # Only a call that ended well asked something that reads: one refused or failed is not opened.
        opened = (self.opener(name, arguments, ours, row.id)
                  if self.opener is not None and fields.get('ending') == ev.ENDED_OK else None)
        if opened is not None:
            said['open'] = opened
            if row.id in self.opening:
                said['opening'] = True
        return said

    def _refused(self, items, reader) -> list:
        """The requests among a run's `items` that their host refused as too long (`run_words.refusal_of`)."""
        found = (run_words.refusal_of(reader.root, item, list(self.agents_of(reader).values())) for item in items)
        return [refused for refused in found if refused is not None]

    def labels(self, row):
        if row.kind == tl.USER:
            return {'read': lambda artifact_id: read_image(self.engine, artifact_id), 'submit': self.submit}
        reader = self.reader_of(row)
        if reader is None:
            return None
        if row.kind == tl.STEP:
            name = row.fields.get('name') or ''
            head, _space, number = name.partition(' ')
            # The notes of the turn, its steps in every stretch, under its one heading.
            steps = [reader.item(found) for found in _same_steps(reader, row.id, row.fields)]
            notes = [note for note in (turn_note(step) for step in steps if step is not None) if note]
            said = {'note': '\n'.join(notes) or None,
                    'refused': self._refused([item for step in steps if step is not None for item in step.children],
                                             reader)}
            count, _colon, tool = number.partition(': ')
            if head == TURN and number.isdigit():
                said['heading'] = _('Turn {0}').format(int(number))
            elif head == RECIPE_STEP and count.isdigit() and tool:
                # A recipe's step, `step 2: Generate Text`: its number and its tool's title.
                said['heading'] = _('Step {0}: {1}').format(int(count), tl.plain(tool))
            elif name == SUMMARY_STEP:
                said['heading'] = _('Compacting earlier work')
                fields = reader.root.fields
                if run_words.is_compact(fields) and fields.get('state') not in (rd.NEW, rd.WORKING):
                    # Between runs it is the run's one step: what it cost, summary or none, once it ended.
                    known, unknown = spending(reader)
                    if known is not None:  # as the tab's own spending: nothing said where no part of it is known
                        said['note'] = '\n'.join(filter(None, (said['note'], run_words.cost_words(known, unknown))))
            elif head == CHECK_STEP and number.isdigit():
                # A recipe's check (WP-231), by its run: `check 2`.
                said['heading'] = _('The recipe’s check, run {0}').format(int(number))
            return said
        if row.kind == tl.TOOL:
            return self._tool_labels(row, reader)
        if row.kind == tl.INTERRUPT:
            return self.answers.labels(row, reader, self.note_of(row)) if self.answers is not None else None
        if row.kind == tl.SUBAGENT:
            agent = self.agents_of(reader).get(row.fields.get('subagentRunId'))
            if agent is None:
                return None
            # The agent once, whatever stretch: its name, its state and turns as of its last item, Stop while it
            # works.
            return {'heading': agent_heading(agent), 'state': run_words.agent_state_words(agent.state),
                    'error': agent.error,
                    'line': run_words.turns_words(agent.turns),
                    'stop': agent.state == run_words.WORKING and reader.root.fields.get('state') in (rd.NEW,
                                                                                                    rd.WORKING)}
        if row.kind == tl.RUN_WORDS:
            agents = self.agents_of(reader)
            ended = run_words.told(row.fields)
            if ended is not None:
                return {'words': run_words.told_words(agents[ended].name if ended in agents else ended)}
            agent = agents.get(row.fields.get('owner'))
            return {'words': _('{0}: {1}').format(agent.name if agent else row.fields.get('owner'),
                                                  row.fields.get('text') or '')}
        if row.kind == tl.ENDING:
            # The run's closing row, its last stretch's, says how its plan stood after how it ended (WP-286).
            stretches = reader.root.children
            last = stretches[-1].id if stretches else None
            # A chat's turn has no steps (a command's session in the Activity window): the notice of its refused request
            # stands under its ending, which gives the host's words.
            stretch = next((each for each in stretches if row.id == f'end:{each.id}'), None)
            said = {'refused': self._refused(stretch.children, reader)} if stretch is not None else {}
            if row.id == f'end:{last}':
                said['plan'] = run_words.plan_ended_words(reader.root)
            return said
        if row.kind == tl.NOTE and row.fields.get('name') == ev.SUMMARY and run_words.is_compact(reader.root.fields):
            return {'undone': run_words.undone_words() if row.task_id in self.undone else None,
                    'undo': self.compact_undo.offered(row.task_id) if self.compact_undo is not None else None}
        if row.kind != tl.ASSISTANT:
            return None
        target = (reader.root.fields.get('request') or {}).get('target') or {}
        agent = self.agents_of(reader).get(row.fields.get('owner')) if row.fields.get('owner') else None
        if agent is not None:
            # A sub-agent's reply, under its heading: its own host and model, never the run's answer, so no note of
            # how the run ended under it.
            target = agent.target
            host = target.get('hostName') or self.host_name(target.get('hostId'))
            return {'model': target.get('model'), 'host': host, 'format': None, 'show_stats': True}
        # The model the log says the reply's stretch was asked of where it says one (WP-289), else the record's.
        target = run_words.model_at(reader.root, row.id) or target
        host = target.get('hostName') or self.host_name(target.get('hostId'))
        return {'model': target.get('model'), 'host': host, 'format': None, 'show_stats': True,
                'error': reader.root.fields.get('error'), 'note': self.note_of(row)}


class AgentTab(Gtk.Box):
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None, recipe=None, checked=None, agent=None):
        """`agent`: the id of a saved agent a new tab is opened with, chosen as it is read (`choose_agent`)."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.context, self.engine, self.mode = context, engine, 'agent'
        # In recipe mode (`recipe`, a stored recipe as `recipes/get` gives it, and `checked`, what `recipes/check`
        # found of it): the editor is the recipe's form (`recipe_form.RecipeForm`), and Run runs it.
        self.plan_use = chatgpt.Questions(self, context.directory)
        self.recipe, self.form = recipe, None
        # The preset whose default the tools are while none is named (`_kind`): the one default, but Conductor's for a
        # draft kept from before that names it; a saved session's is read with its settings; in recipe mode the one
        # default.
        drafted = ((draft or {}).get('settings') or {}).get('preset') if draft else None
        self._kind = presets.CONDUCTOR if drafted == presets.CONDUCTOR and saved is None and recipe is None \
            else presets.AGENT
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved else None, deleted=False)
        self.title = saved['title'] if saved else _('New Agent')
        if recipe is not None:
            self.title = recipe['name']
        # The orchestrator's instructions for this tab, the editable part of the system prompt in place of the
        # setting's (the Instructions panel; the session's `request.system`): None for none, which a run leaves to the
        # setting. The save dialog open, while it is.
        self._system = None
        self._showing_system = False  # while the field is given the instructions, which is no edit
        self._system_unwritten = False  # edited since the session's settings were last written with them
        self.save_dialog = None
        # The saved agents listed for the drop-down (`agents/list`; None until read), the one the tab took its
        # settings from (the session's or draft's part `agent`: {id, name, updatedAt}; None for Agent, the built-in), that
        # agent as it is now (`agents/get`, with its document; None until read, or where it is gone, `_agent_gone`),
        # and what choosing it left out, said on the line over the folders.
        self._agents = None
        self._agent = None
        self._agent_now = None
        self._agent_gone = False
        self._agent_said = []
        self._agents_asked = self._choosing = 0
        self._agents_reading = False  # while the latest read of them is out (`_read_agents`)
        self._listing = False  # while the drop-down's list or choice is set, which is no choice of the person's
        self._marked = False  # whether the drop-down's accessible description says the mark
        self._saving_agent = False  # while Save Changes is put
        # The saved prompt recipes' names by id, as read: the recipes an agent keeps are named (WP-271); None for an id
        # no saved prompt recipe has any longer.
        self._recipe_names = {}
        # The newest ended run's calls a recipe's steps would be saved from, by its task id (`_steps_of`); the roles
        # this tab's form bound in its session, which only it may clear.
        self._saved_calls = (None, (None, []))
        self._roles_set = set()
        self.closing = self._disposed = self._close_saving = False
        self._close_callback = None
        self._discard_on_close = False
        # A saved session is read before anything can be sent into it.
        self.loading = saved is not None
        self._shutting_down = False
        # The run being sent, from Run until the engine has it.
        self.sending = None
        self.error = ''
        # A pause asked, and a stop asked.
        self._pausing = self._stopping = False
        self._found = None
        self._shown_state = None
        # The tools switched on: a list of names, or None for the default of `_kind`, which `tools/list` names for
        # it (`_default`, None until read). A session's choice is read from its settings; until both are read the
        # switches do not say what a run gets, and Run waits (`tools_unread`).
        self._tools = None
        self._default = None
        # The tools the switches list beyond Tureen's, as `tools/list` gives them for the one default: the file tools,
        # those an agent alone has (a server's resource read, keeping in a collection, a message to the person), and
        # the loop's own.
        self._default_tools = None
        # The recipes the session's sub-agents may run (`agentRecipes`; None: none chosen), and the saved prompt
        # recipes as listed for the switches (`_read_recipes`). Whether the tools of sub-agents are on is `_tools`'
        # (`agents_on`).
        self._agent_recipes = None
        # What is chosen of skills (the request's `skills`, None: nothing): the session's or the saved agent's, kept as
        # it came until the person changes it on the Skills panel.
        self._skill_choice = None
        # Whether the agent has the notes kept between sessions (the request's `memory`, None: as the setting says).
        self._memory = None
        self._recipes_asked = 0
        self._recipes_key = None
        # The directory, with the titles of those tools too: what the recipe form and the save dialog name tools by.
        from .recipe_form import PresetTitles
        self.titled = PresetTitles(context.directory, lambda: self._default_tools)
        # The working folder (None: none chosen) and the further folders, as the picker has them.
        self._folder = None
        self._allowed = []
        # What a project gave the tab (`take_project`): its instructions, `{project, text}` (`project_words`), sent beside the
        # agent's own; whether the file tools are to be switched off once the tools are read, and those that were, so that a
        # folder chosen later finds them off and Save as Project Defaults saves them on, until one is switched on; and how the project's folders among those chosen stand (`folder_state`).
        self._project_given = None
        self._files_wait, self._files_left_off = False, []
        self._folders_stand = {}
        self._folders_asked = 0
        self._default_asked = 0
        self._tools_reading = self._default_reading = self._tools_failed = False
        # A send whose answer was lost with the connection, until the session says whether it was received.
        self._unanswered = None
        self._writing = self._write_again = self._write_unread = False
        # The host and model the draft knows of. A list that arrives selects a model, which is no edit.
        self._target = None
        self._draft_target = bool(draft and (draft.get('settings') or {}).get('target'))
        # The role orchestrator's binding the picker started from (`_read_orchestrator`), or None.
        self._role_target = None
        self._role_reading = False
        # Which of `CHOICES` the session's settings may hold, as last read or being written: a request at Standard speed
        # or Automatic detail names none, so a run waits for the write that takes the one held out of them
        # (`_run_waits`).
        self._choices_held = set()
        self._run_waits = False
        self.draft = DraftController(engine, self.mode, self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=saved['id'] if saved else None)
        # Which project the tab is in, first in the agent's row, and in recipe mode in Run's.
        self.project = ProjectButton(self, saved)
        self.draft.restoring = True
        self.draft.plan_gone = lambda plan_id: self.works_on.gone(plan_id) if self.works_on is not None else None
        self.draft.task_gone = lambda number: self.works_on.task_gone(number) if self.works_on is not None else None
        # What a tab opened on a project's plan began with (`begin_on`): the plan's id, what the work is for and the message; None for another.
        self.begun_with = None

        # The session's runs as an agent's are drawn (`AgentRows`), a call that asked a model opened as a tab.
        self.rows = AgentRows(engine, context.directory, self._submit,
                              lambda name, arguments, ours, row_id: self._opener(name, arguments, ours, row_id))
        # The calls being opened as tabs while what their handles name is read (`_Opening`), by their rows' ids.
        self._openings: dict = {}
        self.timeline = self.rows.make_timeline(vexpand=True)
        self.compact_undo = self.rows.compact_undo = CompactUndo(self, self._may_undo)
        self.timeline.connect('run-changed', lambda *args: self._run_changed())
        self.timeline.connect('plan-changed', lambda *args: self._plan_moved())
        self.timeline.connect('loaded', lambda *args: self._loaded())
        self.timeline.connect('loaded', lambda *args: self._read_openings())
        # What the run asks, answered from its cards (`answering`).
        self.answers = self.rows.answers = Answering(
            engine, context.directory, self.timeline, self._call, session=lambda: self.strategy.chat_id,
            profile=AGENT_PROFILE, closing=lambda: self.closing, blocked=lambda: self.closing or self._shutting_down,
            gone=lambda: self._disposed, said=self._said, refresh=self._refresh, cancel=self._cancel,
            ask=lambda params, error, done, over: self.project.giving.ask_answer(params, error, done, over))
        self.timeline.connect('answer', lambda _timeline, task_id, interrupt_id, payload:
                              self.answers.answered(task_id, interrupt_id, payload))
        self.timeline.connect('stop', lambda *args: self.stop())
        # An outside server's start for a run, cancelled alone (`runs/stopSubagent`).
        self.timeline.connect('stop-subagent', lambda _timeline, task_id, subagent: self._call(
            lambda: engine.stop_subagent({'taskId': task_id, 'subagentRunId': subagent})))
        self.append(self.timeline)
        # The person's comments on the session's plan document, not sent yet (WP-333): kept in the draft. In recipe mode
        # there is no composer and nothing is kept.
        self._comments_unsaved = False
        if recipe is None:
            self.rows.comments = PlanComments(self._save_comments, self._comments_go, self._steer_with, self._put_in_task,
                                              self._writes_plan)

        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                margin_start=12, margin_end=12, visible=False, css_classes=['error'])
        self.progress = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, visible=False,
                                  css_classes=['dim-label'])
        # The newest run's spending, and its budget where one is set.
        self.spending = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, visible=False,
                                  css_classes=['dim-label'])
        # While a run works: a message for the orchestrator, given between turns, and its controls.
        self.steer_box = Gtk.Box(spacing=6, margin_start=12, margin_end=12, visible=False)
        self.steer_entry = Gtk.Entry(hexpand=True, placeholder_text=_('Tell the orchestrator something'))
        self.steer_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Tell the orchestrator something')])
        self.steer_entry.connect('activate', self.steer)
        self.steer_button = Gtk.Button(label=_('Send Message'))
        self.steer_button.connect('clicked', self.steer)
        self.steer_box.append(self.steer_entry)
        self.steer_box.append(self.steer_button)
        self.controls = Gtk.Box(spacing=6, margin_start=12, margin_end=12, visible=False)
        self.pause_button = Gtk.Button(label=_('Pause'))
        self.continue_button = Gtk.Button(label=_('Continue'), css_classes=['suggested-action'])
        self.pause_button.connect('clicked', self.pause)
        self.continue_button.connect('clicked', lambda *args: self.carry_on())
        self.controls.append(self.pause_button)
        self.controls.append(self.continue_button)
        for child in (self.notice, self.progress, self.spending, self.steer_box, self.controls):
            self.append(child)

        # The editor (WP-268): the agent's row, the task with Run at its right, and the folders.
        self.editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=12, margin_end=12,
                              margin_bottom=12)
        self.chat_input = ChatInput()
        self.chat_input.discovery_enabled = False
        self.chat_input.connection_box.set_visible(False)
        self.chat_input.attach_button.get_parent().set_visible(False)
        self.chat_input.send_button.set_visible(False)
        self.chat_input.capability_notice.set_visible(False)  # the task's field has no model of its own
        self.chat_input.entry.set_placeholder_text(_('Describe the task for the orchestrator.'))
        self.chat_input.entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Task')])
        self.chat_input.entry.connect('activate', self.start)
        inner = self.chat_input.entry.get_parent().get_parent()
        for side in ('start', 'end', 'top', 'bottom'):
            inner.set_property('margin-' + side, 0)
        # Run, and Stop in its place while a run is sent or works, at the task's right, where a chat's send is.
        self.run_button = Gtk.Button(label=_('Run'), valign=Gtk.Align.END, css_classes=['suggested-action'])
        self.run_button.connect('clicked', self.start)
        self.stop_button = Gtk.Button(label=_('Stop'), valign=Gtk.Align.END, visible=False,
                                      css_classes=['destructive-action'])
        self.stop_button.connect('clicked', lambda *args: self.stop())
        self.task_row = self.chat_input.send_button.get_parent()
        # Attach from a Server (WP-367): the message takes no attachment, so the name and address of what is chosen are written
        # into it, for the agent to open.
        attaching = self.chat_input.attach_button.get_parent()
        attaching.remove(self.chat_input.server_button)
        self.chat_input.server_button.set_valign(Gtk.Align.END)
        self.task_row.append(self.chat_input.server_button)
        self.from_server = ServerButton(self.chat_input, context.directory, engine, inserts=True)
        self.task_row.append(self.run_button)
        self.task_row.append(self.stop_button)
        # The button that folds the lower part to one line and opens it again (WP-269), first in the agent's row (in
        # recipe mode, in Run's): that row is the line (`line`), which says, folded, what the tab will run
        # (`line_words`), with Run and Stop moved into it.
        self.fold_button = Gtk.ToggleButton(icon_name='tureen-bottom-panel-symbolic', active=True,
                                            tooltip_text=_('Toggle Bottom Panel'), valign=Gtk.Align.CENTER)
        self.fold_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle Bottom Panel')])
        self.line_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, visible=False)
        self._fold_dragged = False  # while a drag of the handle folds or opens it (`fold`)
        # The agent's, the draft's and the run's actions, in the menu at the agent's row's end; each closes it as it is
        # clicked. The tab kept as a new saved agent, and its changes kept in the agent it took its settings from,
        # shown while the mark is (WP-272).
        self.save_agent_button = Gtk.Button(label=_('Save as Agent…'), css_classes=['flat'])
        self.save_changes_button = Gtk.Button(label=_('Save Changes to “{name}”').format(name=''),
                                              css_classes=['flat'], visible=False)
        self.save_defaults_button = Gtk.Button(label=_('Save as Project Defaults'), css_classes=['flat'], visible=False)
        self.discard_button = Gtk.Button(label=_('Discard Draft'), css_classes=['flat'])
        # The session's earlier work replaced by a summary for its later requests (WP-337).
        self.compact_button = Gtk.Button(label=_('Compact…'), css_classes=['flat'])
        self._compact_asking = False  # the engine is asked for a look, or to compact
        self._compact_waits = None  # the run asked, and how many compacts its log had told of (`_compacts_told`)
        # A finished run's calls saved as a recipe's steps, and the task as a prompt recipe (`recipe_dialogs`).
        self.save_run_button = Gtk.Button(label=_('Save Run as Recipe…'), css_classes=['flat'])
        self.save_task_button = Gtk.Button(label=_('Save Task as Recipe…'), css_classes=['flat'])
        # The newest run's file changes put back, once asked (`reverting`); shown while it has some not put back.
        self.revert_all_button = Gtk.Button(label=_('Revert All…'), css_classes=['flat'], visible=False)
        # The newest run, once it has ended, and the agent chosen, as it is stored, drawn by Tureen (WP-402): the built-in
        # agents have no row in the sidebar, so this is where theirs is.
        self.run_diagram_button = Gtk.Button(label=_('Show as Diagram'), css_classes=['flat'], visible=False)
        self.agent_diagram_button = Gtk.Button(label=_('Show Agent as Diagram'), css_classes=['flat'])
        self.actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.menu_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'),
                                          valign=Gtk.Align.CENTER, popover=Gtk.Popover(child=self.actions))
        self.menu_button.update_property([Gtk.AccessibleProperty.LABEL], [_('More Actions')])
        for button in (self.save_agent_button, self.save_changes_button, self.save_defaults_button, self.discard_button,
                       self.compact_button, self.save_run_button, self.save_task_button, self.run_diagram_button,
                       self.agent_diagram_button, self.revert_all_button):
            button.get_child().set_xalign(0)
            button.connect('clicked', lambda _button: self.menu_button.popdown())
            button.connect('notify::visible', lambda *_args: self._show_menu())
            self.actions.append(button)
        self.save_agent_button.connect('clicked', lambda *_args: self.save_agent())
        self.save_changes_button.connect('clicked', lambda *_args: self.save_changes())
        self.save_defaults_button.connect('clicked', lambda *_args: self.project.giving.save())
        if recipe is None:
            self.project.giving.entry = self.save_defaults_button
            self.project.draw()
        self.discard_button.connect('clicked', self.discard_draft)
        self.compact_button.connect('clicked', self.compact)
        self.save_run_button.connect('clicked', self.save_run)
        self.save_task_button.connect('clicked', self.save_task)
        self.revert_all_button.connect('clicked', lambda *args: self.rows.reverting.revert_all(self._newest()))
        self.run_diagram_button.connect('clicked', lambda *_args: self.rows.show_run(self.menu_button, self._diagram_failed))
        self.agent_diagram_button.connect('clicked', lambda *_args: self.show_agent_diagram())
        self.rows.changes_read = self._changed
        # The agent's row: its host and model, Thinking beside the model, the model's prices and context, the menu.
        target = ((draft or {}).get('settings') or {}).get('target')
        self.host_look = HostLook(self)
        self.picker = TargetPicker(context, self._target_changed, target if isinstance(target, dict) else None, look=self.host_look)
        # Thinking, right of the model: the composer's own list, for a model that offers more than its default. What is
        # chosen is the composer's `thinking`, None for Model default.
        chosen = self.picker.input
        self.plan_bar = chatgpt.PlanBar(context.directory, self.picker.refresh if recipe is None else None)
        if recipe is None:
            chosen.plan_bar = self.plan_bar
            self.plan_bar.select(self.picker.panel.get_selected_host())
        self.thinking_row = chosen.thinking_dropdown.get_parent()
        self.thinking_cell = self.thinking_row.get_parent()
        self.thinking_cell.set_visible(False)
        chosen.thinking_dropdown.update_property([Gtk.AccessibleProperty.LABEL], [_('Thinking')])
        # One line: each choice's label at its left, the model's prices and context beside them.
        for column in (self.picker.panel.host_row, chosen.model_dropdown.get_parent()):
            column.set_orientation(Gtk.Orientation.HORIZONTAL)
            column.set_spacing(6)
            column.get_first_child().set_valign(Gtk.Align.CENTER)
        chosen.model_summary.set_valign(Gtk.Align.CENTER)
        chosen.model_summary.set_margin_bottom(0)
        # The speed and Reply Detail after Thinking, each for a model that has it; a recipe's run is at Standard and
        # Automatic.
        for box in (self.thinking_row, chosen.speed_box, chosen.verbosity_box):
            box.set_orientation(Gtk.Orientation.HORIZONTAL)
            box.set_spacing(6)
            box.get_first_child().set_valign(Gtk.Align.CENTER)
        chosen.connection_box.set_max_children_per_line(6)
        chosen.await_model(True)  # until the session's runs and the role orchestrator's binding are read (`_model_read`)
        if self.recipe is None:
            chosen.offer_choices()
            chosen.keep_thinking()
        chosen.connect('choice-changed', self._choice_changed)
        # Close together: at the window's first width the server and the model then keep two lines in a tab in no project. The
        # name of a project takes from their width, and they stand in more lines.
        self.agent_row = Gtk.Box(spacing=6)
        # The agent chosen (WP-272): the built-in ones, then each saved agent by name; after it the mark, shown
        # while the tab's settings differ from the agent's as it is now.
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda _factory, item: item.set_child(
            Gtk.Label(ellipsize=Pango.EllipsizeMode.END, width_chars=4, max_width_chars=24, xalign=0)))
        factory.connect('bind', lambda _factory, item: item.get_child().set_text(item.get_item().get_string()))
        self.agent_choice = Gtk.DropDown(model=Gtk.StringList.new([_('Agent'), _('Small Model')]), factory=factory,
                                         valign=Gtk.Align.CENTER)
        self.agent_choice.update_property([Gtk.AccessibleProperty.LABEL], [_('Agent')])
        self.agent_choice.connect('notify::selected', lambda *_args: self._agent_picked())
        marked = _('This tab’s settings differ from the saved agent’s.')
        self.agent_mark = Gtk.Label(label='•', visible=False, tooltip_text=marked, css_classes=['accent', 'heading'])
        self.agent_mark.update_property([Gtk.AccessibleProperty.DESCRIPTION], [marked])
        self.agent_box = Gtk.Box(spacing=4)
        self.agent_box.append(self.agent_choice)
        self.agent_box.append(self.agent_mark)
        for child in (self.agent_box, self.picker, self.menu_button):
            self.agent_row.append(child)
        # The folders, granted ones or one granted here, and why Run is off without one (WP-183).
        self.folders = FolderPicker(context)
        self.folders.connect('changed', self._folder_chosen)
        self.folders.grantable = self._of_project
        self.folders.missing = lambda path: self._of_project(path) and self._folders_stand.get(path) == 'gone'
        # Who else has an unfinished run in the working folder (WP-440), under the task or a recipe's form.
        self.workers = FolderWorkers(engine, self._call, self)
        self.queued = QueuedRun(engine, context.services.control.submit, lambda: last_run(self.timeline.session),
                                lambda: self.strategy.chat_id, self._changed)
        self.folders.connect('listed', lambda *_args: (self._show_skills_folder(), self._look_at_folders(),
                                                               self._changed()))
        # The tools: a search, Tureen's own (`tools_list`), then each group (`tool_groups`): the file tools', then each
        # outside server's, folded at first.
        self.tool_search = Gtk.SearchEntry(placeholder_text=_('Search tools'))
        self.tool_search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search tools')])
        self.tool_search.connect('search-changed', lambda entry: self.switches.filter(entry.get_text()))
        self.tools_list = boxed(_('Tools'))
        self.tool_groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.switches = ToolSwitches(self.tools_list, self._switched, flat=self.tool_groups)
        tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=12, margin_end=12)
        # Whether the agent has the notes kept between sessions (WP-374), and under it those of the folders chosen (WP-382), in
        # a panel of their own (WP-427); a recipe's run never has them.
        self.memory_switch = Adw.SwitchRow(title=_('Memory'), use_markup=False, title_lines=2, subtitle=_(
            'The agent is sent the notes kept from earlier sessions, and may save new ones, which asks you each time.'))
        self._memory_restoring = False
        self.memory_switch.connect('notify::active', lambda *_args: self._memory_switched())
        self.memory_list = boxed(_('Memory'))
        self.memory_list.append(self.memory_switch)
        self.folder_notes = None if recipe is not None else FolderNotes(context, self.folders, self.project.project)
        memory = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        memory.append(self.memory_list)
        if self.folder_notes is not None:
            memory.append(self.folder_notes.row)
        self.memory_panel = page_scroller(memory)  # placed as the tools are
        # The agent's question to the person (WP-290), a tool's switch, under the plan's (WP-426); a recipe's run never has it.
        self.ask_switch = Adw.SwitchRow(title=_('Ask a Question'), use_markup=False, title_lines=2,
                                        subtitle=_('The agent may ask you a question with options to pick from, when a '
                                                   'choice is yours to make.'))
        self._ask_restoring = False
        self.ask_switch.connect('notify::active',
                                lambda *_args: None if self._ask_restoring else self._agents_switched())
        self.ask_list = boxed(_('Ask a Question'))
        self.ask_list.append(self.ask_switch)
        self.ask_list.set_visible(recipe is None)
        # The tools of sub-agents and the recipes they may run (WP-262); the session's plan as it stands (WP-265, WP-283),
        # with its switches and the question's under it (WP-426). What the panel's plan was read for (`_plan_key`), the reads
        # of `sessions/plan` asked, and the newest answer with what it was asked for.
        self.agents_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.agent_switches = AgentSwitches(self.agents_list, self._agents_switched)
        self.plan_page = PlanPage(self._agents_switched, self._plan_again, self.rows.open_plan, self._clear_plan,
                                  self.rows.open_diagram, self._make_project_plan)
        self.rows.makes_plans = recipe is None
        self.plan_page.list.set_visible(recipe is None)
        # Which plan of the project the runs work on, over the session's own (WP-467).
        self.works_on = None if recipe is not None else WorksOn(self, self.plan_page.switch.grab_focus)
        if self.works_on is not None:
            self.plan_page.prepend(self.works_on)
        self.show_project_plans(self.project.project_id)
        # The switches apart from the plan, which stays to be read while they are not to be used (`_changed`).
        self.plan_switches = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.plan_switches.append(self.plan_page.list)
        self.plan_switches.append(self.ask_list)
        plan = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        plan.append(self.plan_page)
        plan.append(self.plan_switches)
        self.plan_panel = page_scroller(plan)  # placed as the tools are
        for child in (self.tool_search, self.tools_list, self.tool_groups):
            tools.append(child)
        self.tools_panel = page_scroller(tools)  # placed in the side pane, but in a recipe's tab, which shows no switches
        self._plan_key = None
        self._plan_asked = 0
        self._plan_reading = False  # a read is on its way, and the session's change was noticed meanwhile
        self._plan_noticed = False
        self._plan_read = (None, None)
        # Whether the session's first plan is still to be written: None while a session opened is not read yet.
        self._plan_awaited = None if saved is not None else recipe is None
        # What the session chooses of skills (WP-304), and their names as they are typed in the message;
        self.skills_page = SkillsPage(engine, self._call, self._skills_chosen, self._skills_listed, self._present)
        self.skills_panel = page_scroller(self.skills_page)  # placed as the tools are
        # beside them the prompts of outside MCP servers (WP-368), of which the message takes the text alone.
        self.completion = None if recipe is not None else SkillCompletion(
            self.chat_input.entry, self.skills_page.names, self.skills_page.need,
            ServerPrompts(self.chat_input, self.from_server, context.directory, engine, attaches=False))
        # The session's guardrails: the roles' models, the models it may use, when to ask, and its limits.
        self.guards = GuardPanel(engine, context.directory, self._call, profile=AGENT_PROFILE, look=self.host_look)
        self.guards.connect('changed', lambda *args: (self.draft.chose(), self._show_agent()))
        self.folders.asking = lambda: (self.guards.session, self.guards.own_overrides.get(WRITE_ASKING))
        self.guards.role_bound = lambda role, binding: self.project.giving.role_chosen(role, binding)
        self.guards.connect('shown', lambda *args: self._show_agent())
        self.guards.connect('overridden', lambda _guards, key, words:
                            self.plan_page.say(words) if key == PLAN_FIRST else None)
        if recipe is None:
            self.plan_page.place_plan_first(self.guards.plan_first.row)
        # The orchestrator's instructions for this tab (answer 10), a panel of the side pane (WP-429): the field, which
        # scrolls by itself, and under it the line that says what an empty one means, with Start from the Default while it
        # is empty, and why the engine refused them. Then the four texts of the session's (WP-431) and Your Instructions.
        self.instructions, field = text_field(_('Instructions'), INSTRUCTIONS_HEIGHT)
        self.instructions.get_buffer().connect('changed', lambda *_args: self._instructions_edited())
        self.from_default = Gtk.Button(label=_('Start from the Default'), valign=Gtk.Align.CENTER)
        self.from_default.connect('clicked', lambda *_args: self.start_from_default())
        self.instructions_line = default_line(
            Gtk.Label(label=_('Left empty, Tureen’s default instructions for an agent are used.'), wrap=True, xalign=0,
                      css_classes=['dim-label']), self.from_default)
        self.instructions_notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, visible=False,
                                             css_classes=['error'])
        own = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (field, self.instructions_line, self.instructions_notice):
            own.append(child)
        self.own_words = OwnWords()
        self.guards.connect('shown', lambda guards: self.own_words.show_words(
            (guards.values_of.get(OWN_INSTRUCTIONS) or {}).get('value')))
        instructions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.project_words = ProjectWords()
        # What the last run was sent of all of them, and what the next would be (WP-444).
        self.what_is_sent = WhatIsSent(engine, context.directory, self._call, self._preview_apart, lambda: self.strategy.chat_id,
                                       self._next_run, lambda: self.project.project_id, self._go_to_sent, self._sent_leads)
        self.guards.connect('overridden', lambda *_args: self.what_is_sent.again() if self.what_is_sent.previewing else None)
        for child in (own, self.guards.words_list, self.own_words, self.project_words, self.what_is_sent):
            instructions.append(child)
        # The line over the folders (WP-272): the agent the tab took its settings from changed since, with Use Its New
        # Settings, or deleted; and what choosing it left out.
        self.agent_line = Gtk.Box(spacing=12, margin_bottom=6, visible=False)
        self.agent_words = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, hexpand=True)
        self.use_new_button = Gtk.Button(label=_('Use Its New Settings'), valign=Gtk.Align.CENTER)
        self.use_new_button.connect('clicked', lambda *_args: self.use_new_settings())
        self.agent_line.append(self.agent_words)
        self.agent_line.append(self.use_new_button)
        # The settings that stand in the side pane beside the tools and the skills, placed as those are, by name.
        self.session_panels = {'agents': page_scroller(self.agents_list), 'models': page_scroller(self.guards.models_page),
                               'asking': page_scroller(self.guards.asking_page),
                               'limits': page_scroller(self.guards.limits_page),
                               'instructions': page_scroller(instructions)}
        # Come into view, a read of the recipes that failed is tried again (`_read_recipes`).
        self.session_panels['agents'].connect('map', lambda *_args: None if self._disposed else self._recipes_for())
        self.folders.remove(self.folders.note)
        if recipe is not None:
            # Recipe mode: the recipe's form, and Run and Stop under it, in place of the task and the agent; for a
            # recipe that works in a folder, the folder picker between them, which Run needs.
            from .recipe_form import RecipeForm
            self.form = RecipeForm(engine, self.titled, self._call, recipe, checked, changed=self._changed, look=self.host_look)
            for button in (self.save_agent_button, self.save_changes_button, self.discard_button,
                           self.compact_button, self.save_run_button, self.save_task_button, self.agent_diagram_button):
                button.set_visible(False)
            # The form and the folder picker scroll together in what Run leaves of the editor's height (WP-237).
            self.form_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.form_box.append(self.form)
            self.form_box.append(self.folders)
            self.form_scroller = Gtk.ScrolledWindow(child=self.form_box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                                    min_content_height=FORM_LEAST, propagate_natural_height=True,
                                                    vexpand=True)
            self.editor.append(self.form_scroller)
            # The folder picker's line on why Run is off, then the fold's button, Run and the menu, never scrolled out
            # of view: the line.
            self.editor.append(self.folders.note)
            self.editor.append(self.workers)
            self.line = Gtk.Box(spacing=6)
            self.line.append(self.project)
            self.line.append(self.fold_button)
            self.line.append(self.line_label)
            for button in (self.run_button, self.stop_button):
                button.set_valign(Gtk.Align.FILL)
                self.task_row.remove(button)
                self.line.append(button)
            self.agent_row.remove(self.menu_button)  # the agent's row is not shown in recipe mode: the menu is here
            self.line.append(self.menu_button)
            self.editor.append(self.line)
            # What the line leaves out, folded.
            self._unfolded = [self.form_scroller]
        else:
            self.line = self.agent_row
            self.agent_row.prepend(self.fold_button)
            self.agent_row.prepend(self.project)
            self.agent_row.insert_child_after(self.line_label, self.picker)
            self.editor.append(self.agent_row)
            self.editor.append(self.works_on.line)  # which task of a plan the next run is for (WP-472)
            self.editor.append(self.chat_input)
            # The line on why Run is off, under the task, with a button to the tools where one of them is why; the
            # guardrails' error under it, with a button to the panel it is of.
            self.show_tools_button = Gtk.Button(label=_('Show Tools'), valign=Gtk.Align.CENTER, visible=False)
            self.show_tools_button.connect('clicked', lambda *_args: self.side.show_panel('tools'))
            self.folders.note.set_hexpand(True)
            note_line = Gtk.Box(spacing=12)
            note_line.append(self.folders.note)
            note_line.append(self.show_tools_button)
            # The project's folder that is not granted, granted by the question a folder chosen here is asked about with.
            self.grant_button = Gtk.Button(label=_('Grant…'), valign=Gtk.Align.CENTER, visible=False)
            self.grant_button.connect('clicked', lambda *_args: self.folders.grant(self._folder))
            note_line.append(self.grant_button)
            self.folders.note.bind_property('visible', note_line, 'visible', GObject.BindingFlags.SYNC_CREATE)
            self.editor.append(note_line)
            self.show_refused_button = Gtk.Button(valign=Gtk.Align.CENTER, visible=False)
            self.show_refused_button.connect('clicked', lambda *_args: self.side.show_panel(self.guards.place))
            self.guards.connect('said', self._refused)
            self.guards.notice.set_hexpand(True)
            refused_line = Gtk.Box(spacing=12)
            refused_line.append(self.guards.notice)
            refused_line.append(self.show_refused_button)
            self.guards.notice.bind_property('visible', refused_line, 'visible', GObject.BindingFlags.SYNC_CREATE)
            self.editor.append(refused_line)
            self.editor.append(self.workers)
            # The folders, which take the height left and scroll in it, and the agent's line over them.
            self.folders_scroller = page_scroller(self.folders)
            rest = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
            rest.append(self.agent_line)
            rest.append(self.project.giving.note)
            self.project.giving.watch(self.picker.panel, self.picker.input)
            rest.append(self.folders_scroller)
            self.editor.append(rest)
            self._unfolded = [self.agent_box, self.picker, self.chat_input, rest]
        self.editor.insert_child_after(self.plan_bar, self.line)
        for note in (self.folders.note, self.guards.notice):
            note.connect('notify::visible', self._note_shown)
        self._show_menu()
        # The run's area and the editor, split by a handle to drag (`RunSplit`): the timeline and the run's lines and
        # controls under it above, as they were, the editor below.
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (self.timeline, self.notice, self.progress, self.spending, self.steer_box, self.controls):
            self.remove(child)
            top.append(child)
        top.append(self.plan_use.using)
        self.timeline.set_size_request(-1, RUN_AREA_LEAST)
        self.split = RunSplit(top, self.editor, share=2 / 5 if recipe is None else None,
                              dragged=lambda folded: self.fold(folded, dragged=True))
        # The pane beside the run and the editor, the tab's full height: one `add_panel` for each of its panels.
        self.side = SidePane(self.split)
        if recipe is None:
            self.side.add_panel('plan', _('Plan'), 'tureen-plan-symbolic', self.plan_panel)
        self.changes_panel = ChangesPanel(self.rows)
        changes = page_scroller(self.changes_panel)
        # At its natural height, else each diff in it, a scroller too, would be squeezed to the least of one.
        changes.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        self.side.add_panel('changes', pgettext('window', 'Changes'), 'tureen-changes-symbolic', changes)
        if recipe is None:
            self.side.add_panel('memory', _('Memory'), 'tureen-memory-symbolic', self.memory_panel)
            self.side.add_panel('tools', _('Tools'), 'tureen-tools-symbolic', self.tools_panel)
            self.side.add_panel('skills', _('Skills'), 'tureen-skills-symbolic', self.skills_panel)
            for name, title in (('agents', _('Sub-agents')), ('models', _('Models')), ('asking', _('Asking')),
                                ('limits', _('Limits')), ('instructions', _('Instructions'))):
                icon = 'subagents' if name == 'agents' else name
                self.side.add_panel(name, title, f'tureen-{icon}-symbolic', self.session_panels[name])
        self.rows.run_changes.told = self._count_changes
        self.append(self.side)
        self.fold_button.connect('notify::active', lambda *_args: self._folded())

        directory = context.directory
        self._tools_heard = directory.connect('tools', self._directory_tools)
        # The saved recipes changed (one saved, deleted, made steps): those the sub-agents may run are read again.
        self._recipes_heard = directory.connect('recipes', lambda *_args: self._recipes_changed())
        # The saved agents changed (one saved, renamed, deleted, by any client): the drop-down and the agent the tab
        # took its settings from are read again.
        self._agents_heard = directory.connect('agents', lambda *_args: self._read_agents())
        # A project's diagram was drawn or removed: the session's plan may show it by its name.
        self._diagrams_heard = directory.connect('project-diagrams', self._diagrams_noticed)
        # A skill switched, or a folder's switch for its project's: the Skills panel's list is read again.
        self._skills_heard = [directory.connect(signal, lambda *_args: self.skills_page.again())
                              for signal in ('skills', 'folders')]
        if directory.tools is None:
            directory.reload_tools()
        self._read_default()
        self._read_folders()
        if draft:
            self._apply_draft(draft)
        self._show_tools()
        self.chat_input.entry.connect('changed', self._edited)
        self.draft.restoring = False
        if saved:
            self.timeline.open(engine, saved['id'])
            self._read_saved(saved['id'])
            self.guards.set_session(saved['id'])
        self._read_orchestrator()
        self._read_agents()
        if agent is not None and recipe is None:
            self.choose_agent(agent)
        self._changed()

    # The draft.

    def read_draft(self):
        # No preset is written: a draft of Conductor's default keeps it as the names its switches show. Only while
        # those are not read is the mark it was read with kept as it was (`_kind`), so that it keeps its meaning.
        tools = list(self._tools) if self._tools is not None else self.tool_names()
        settings = dict(target=self.picker.value(), tools=None if tools is None else list(tools),
                        folder=self._folder, allowedFolders=list(self._allowed))
        if tools is None and self._kind == presets.CONDUCTOR:
            settings['preset'] = presets.CONDUCTOR
        if self.picker.input.thinking is not None:
            settings['thinking'] = self.picker.input.thinking
        settings.update(self.picker.input.choices())
        if self._agent_recipes is not None:
            settings['agentRecipes'] = list(self._agent_recipes)
        if self._skill_choice is not None:
            settings['skills'] = self._skill_choice
        if self._memory is not None:
            settings['memory'] = self._memory
        if self._system is not None:
            settings['system'] = self._system
        if self._agent is not None:
            settings['agent'] = dict(self._agent)
        if self._project_given is not None:
            settings[project_words.FIELD] = self._project_given
        if self._files_left_off:
            settings['filesLeftOff'] = list(self._files_left_off)
        if self.strategy.chat_id is None:
            settings['guards'] = self.guards.values()  # a session's are its settings'
        if self.rows.comments is not None and self.rows.comments.all:
            settings['planComments'] = self.rows.comments.all
        return dict(text=self.chat_input.entry.read_draft(), settings=settings)

    def _apply_draft(self, draft):
        self.chat_input.entry.restore_draft(draft.get('text', ''))
        settings = draft.get('settings') or {}
        target = settings.get('target')
        if isinstance(target, dict) and target.get('model'):
            self._draft_target = True
            self.picker.select(target)
        # A session's tools are its settings', which its runs get; a draft's are kept only before there is one, with
        # Conductor's default while it names none where it names that preset (one kept from before), else the one
        # default.
        if self.strategy.chat_id is None and self.recipe is None and settings:
            kind = presets.CONDUCTOR if settings.get('preset') == presets.CONDUCTOR else presets.AGENT
            if kind != self._kind:
                self._kind = kind
                self._read_default()
        if self.strategy.chat_id is None and 'tools' in settings:
            self._tools = presets.tool_names(settings.get('tools'))
        if self.strategy.chat_id is None and 'agentRecipes' in settings:
            self._agent_recipes = presets.names(settings.get('agentRecipes'))
        if self.strategy.chat_id is None and skill_choice.reads(settings.get('skills')):
            self._skill_choice = settings['skills']
        if self.strategy.chat_id is None:
            self._memory = presets.memory_of(settings.get('memory'), settings.get('agent')) or self._memory
        if self.strategy.chat_id is None and 'guards' in settings:
            self.guards.restore(settings.get('guards'))
        if self.strategy.chat_id is None and 'folder' in settings:
            self._folder = settings['folder'] if isinstance(settings['folder'], str) and settings['folder'] else None
            self._allowed = presets.names(settings.get('allowedFolders')) or []
            self._show_folders()
        # The instructions and the agent the settings were taken from, a session's in its settings.
        if self.strategy.chat_id is None and self.recipe is None and 'system' in settings:
            self._set_system(system_of(settings.get('system')))
        if self.strategy.chat_id is None and self.recipe is None and 'agent' in settings:
            self._agent = _agent_part(settings.get('agent'))
        if self.strategy.chat_id is None and self.recipe is None and project_words.reads(settings.get(project_words.FIELD)):
            self._show_given(settings[project_words.FIELD])
        self._files_left_off = presets.tool_names(settings.get('filesLeftOff')) or []
        if self.strategy.chat_id is None and any(name in settings for name in (*CHOICES, 'thinking')):
            self.picker.input.load_choices(settings.get('speed'), settings.get('verbosity'),
                                           chosen_thinking(settings.get('thinking')))
        self._restore_comments(settings)
        self.draft.restored(draft)
        if self.works_on is not None:
            self.works_on.redraw()

    def restore_draft(self, draft):
        # An open editor keeps edits more recent than the saved draft.
        if self.draft.dirty or self.sending is not None:
            if self.sending is None and self.rows.comments is not None and not self.rows.comments.all:
                # Its comments on the plan stay all the same, and the edits are saved over it with them.
                self._restore_comments(draft.get('settings') or {})
                self.draft.revision = max(self.draft.revision, draft.get('revision', 0))
            return
        restoring, self.draft.restoring = self.draft.restoring, True
        self._apply_draft(draft)
        self._show_tools()
        self.draft.restoring = restoring
        self._read_agents()
        self._changed()

    def begin_on(self, plan, work, text, task=None, comments=()):
        """A tab just made is opened on a project's plan, with the message written out (`window.new_agent_on_plan`), made of the person's `comments` on it, by their ids, where it is: the person goes on with it and presses Run."""
        self.begun_with = plan['id'], work, text
        self.carries(comments)
        self.works_on.begin(plan, work, task)
        entry = self.chat_input.entry
        entry.restore_draft(text)
        buffer = entry.view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter())
        entry.grab_focus()
        self.draft.flush()  # kept at once: the words of its task are known to the store only while they are the newest

    def carries(self, comments):
        """The ids of the comments that the message is made of: one that was changed and changed back has another."""
        if self.draft.carries != list(comments):
            self.draft.carries = list(comments)
            self.draft.changed()

    def untouched(self) -> bool:
        """Whether such a tab is for the same still, and its message as it was written out and not sent."""
        plan_id, work, text = self.begun_with
        stands = self.draft.plan if self.strategy.chat_id is None and self.sending is None and self._unanswered is None and not self.closing else None
        return stands is not None and stands['planId'] == plan_id and self.chat_input.entry.read_draft() == text and all(stands['planWork'].get(key) == work.get(key) for key in ('for', 'task', 'mayChangeFiles'))

    def discard_draft(self, *args):
        if self.sending is not None:
            return
        self.draft.consumed()
        self.draft.delete()
        self.draft.carries = []
        self.draft.restoring = True
        self.chat_input.entry.clear_draft()
        self.draft.restoring = False
        if self.rows.comments is not None and self.rows.comments.all:
            self._save_comments()  # the comments on the plan are no part of what is discarded
        self.error = ''
        self.emit('chat-updated', '', '')
        self._changed()

    # The comments on the session's plan document (`plan_comment_list.PlanComments`, WP-333).

    def _restore_comments(self, settings):
        if self.rows.comments is not None and self.strategy.chat_id is not None:
            self.rows.comments.restore(settings.get('planComments'))

    def _save_comments(self):
        """The comments moved: the draft written at once; while a task is sent, which consumes the draft at the revision it
        was sent with, once it was (`_sent`)."""
        if self.sending is not None:
            self._comments_unsaved = True
        elif self.rows.comments is not None and (self.rows.comments.all or self.strategy.chat_id is not None):
            self.draft.changed()
            self.draft.flush()

    def _comments_go(self):
        """Where comments can go now, the plan's question aside: to the run at work, as Send Message; into the next task;
        or nowhere, while a run is sent, stops, waits or takes no message."""
        reader = self._newest()
        status = self._status(reader) if reader is not None else None
        if self.sending is not None or self.loading or self.closing or self._unanswered is not None:
            return HELD
        if status == 'running':
            return RUN if self._steers(reader) and not self._stopping else HELD
        return HELD if status in UNDER_WAY else NEXT

    def _writes_plan(self):
        """Whether the agent the comments go to may write the plan document, as far as the tab knows: the plan is among the
        tools of the run under way, or of the next. A deny rule for `write_plan` is not seen here."""
        reader = self._newest()
        if reader is None or self._status(reader) not in UNDER_WAY:
            return self.plan_on()
        tools = presets.tool_names((reader.root.fields.get('request') or {}).get('tools'))
        return tools is None or presets.PLAN in tools

    def _put_in_task(self, text):
        """`text` into the task, after what it holds, a blank line between, and the tab raised with the focus in it."""
        entry = self.chat_input.entry
        held = entry.read_draft()
        entry.restore_draft(f'{held.rstrip()}\n\n{text}' if held.strip() else text)
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            if hasattr(root, 'select_tab'):
                root.select_tab(self)
            root.present()
        self.fold(False)
        buffer = entry.view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter())
        entry.grab_focus()

    def _edited(self, *args):
        self.draft.changed()
        self.error = ''
        self._changed()

    def _read_orchestrator(self):
        """With no target named by the draft or the session's runs, the picker starts from the role orchestrator's
        binding as the session's runs would resolve it (`roles/list`'s `applies`); a run started while it still shows
        that sends no target, so the role decides (`_role_target`)."""
        session = self.strategy.chat_id
        params = {'profile': AGENT_PROFILE, **({'contextId': session} if session else {})}

        def read(result, error):
            self._role_reading = False
            take(result, error)
            self._model_read()

        def take(result, error):
            # A draft that is dirty for its text, or for what its project gave, has no model chosen by the person.
            if error is not None or result is None or self._disposed or self._draft_target \
                    or self.draft.dirty and self.draft.chosen:
                return
            reader = self._newest()
            if reader is not None and ((reader.root.fields.get('request') or {}).get('target') or {}).get('model'):
                return  # the session's runs name their model
            found = next((role.get('applies') for role in result['roles'] if role['name'] == ORCHESTRATOR), None)
            if not found:
                return
            value = {'host_id': found['hostId'], 'model': found['model']}
            restoring, self.draft.restoring = self.draft.restoring, True
            self._target = None  # what comes to be selected is the role's, and no change of the person's
            self.picker.select(value)
            self.draft.restoring = restoring
            self._role_target = value
            self._changed()
        self._role_reading = True
        self._call(lambda: self.engine.list_roles(params), read)

    def _model_read(self):
        """Once the session's runs and the role's binding are read, either of which may name the model the picker is to
        start from: a choice the model does not have goes back from here on, and not before, for a model that only
        stood in its place."""
        if not self._disposed and not self.closing:
            self.picker.input.await_model(self.loading or self._role_reading)

    def _target_changed(self, *args):
        if not hasattr(self, 'split'):
            return
        value = self.picker.value()
        # While a list is on its way to the model it was asked for, what it selects first is not a choice.
        if value['model'] and value != self._target and not self.picker.input.pending_model_selection:
            chosen, self._target = self._target is not None, value
            if chosen:
                self.draft.chose()
        self._changed()

    def _read_saved(self, session):
        """Read, on a worker, the session's draft and the tools its settings switch on (None: none named, so the
        default); each shown when it comes, the draft's text winning."""
        mark = self.works_on.mark() if self.works_on is not None else 0

        def work():
            found = tools = made = None
            try:
                found = read_draft(self.engine, session)
            except Exception:
                found = None
            try:
                made = self.engine.get_session({'contextId': session})
                given = presets.requested(made['settings'] if made else {})
                tools = SimpleNamespace(names=given.get('tools'), thinking=given.get('thinking'),
                                        speed=given.get('speed'), verbosity=given.get('verbosity'),
                                        system=given.get('system'), preset=given.get('preset'),
                                        folder=given.get('folder'), allowed=given.get('allowedFolders'),
                                        recipes=given.get('agentRecipes'), skills=given.get('skills'),
                                        memory=given.get('memory'), project=given.get(project_words.FIELD),
                                        agent=((made or {}).get('settings') or {}).get('agent'))
            except Exception:
                tools = None
            GLib.idle_add(read, found, tools, made)

        def read(found, tools, made):
            self._tools_reading = False
            if self._disposed:
                return False
            self._tools_failed = tools is None
            if self.works_on is not None:
                self.works_on.take(made, mark)
            if tools is not None:
                self._tools = tools.names
                self._agent_recipes = tools.recipes
                self._skill_choice = tools.skills
                self._memory = tools.memory
                self._show_given(tools.project)
                self._set_system(system_of(tools.system))
                if self.recipe is None:
                    self._agent = _agent_part(tools.agent)
                # Whose default its stored tools are while they name none: Conductor's where its settings name it (a
                # session from before), else the one default; a recipe's run is given its folders as it is sent.
                kind = presets.CONDUCTOR if tools.preset == presets.CONDUCTOR else presets.AGENT
                if self.recipe is None and kind != self._kind:
                    self._kind = kind
                    self._read_default()
                if self.recipe is None:
                    self._folder, self._allowed = tools.folder, list(tools.allowed or [])
                    self._show_folders()
            if found and not self.draft.dirty:
                self.restore_draft(found)
            if tools is not None:
                # After all the above and before a write held for this read: each writes the session's request whole.
                self._choices_held = {name for name in CHOICES if getattr(tools, name)}
                self.picker.input.load_choices(tools.speed, tools.verbosity,
                                               STAYS if tools.thinking is None else chosen_thinking(tools.thinking))
            self._tools_listed()
            self._read_agents()
            self._changed()
            return False
        self._tools_reading = True
        if not self._submit(work):
            self._tools_reading, self._tools_failed = False, True

    def _read_default(self):
        """Read, on a worker, the tools the switches list beyond Tureen's (`tools/list` with the one default) and the
        tools `_kind` has on by default (`tools/list` with it): what a run of a session that switched none gets, in
        recipe mode the file tools left out for a recipe that works in no folder. Read again when Tureen's tools
        change; the last asked wins."""
        self._default_asked += 1
        asked, kind, engine = self._default_asked, self._kind, self.engine
        folder = self.recipe is None or self.works_in_folders()
        self._default_reading = True

        def work():
            found = engine.list_tools({'preset': presets.AGENT})['tools']
            return found, found if kind == presets.AGENT else engine.list_tools({'preset': kind})['tools']

        def read(result, error):
            if asked != self._default_asked or self._disposed:
                return
            self._default_reading = False
            if error is None:
                self._default_tools, default = result
                self._default = [tool['name'] for tool in default
                                 if (folder or tool['name'] not in presets.FILE_TOOLS)
                                 and (self.recipe is None or tool['name'] != presets.SEARCH)]
            self._tools_failed = self._tools_failed or error is not None
            self._tools_listed()
            self._changed()
        self._call(work, read)

    def tools_unread(self):
        """Whether the switches do not yet say what a run would get: the session's choice, the default or Tureen's
        tools are being read, or could not be."""
        return (self._tools_reading or self._default_reading or self._tools_failed
                or self.context.directory.tools is None or (self._tools is None and self._default is None))

    def _read_tools_again(self):
        """After a read that failed: everything the switches are drawn from read again."""
        self._tools_failed = False
        if self.context.directory.tools is None:
            self.context.directory.reload_tools()
        self._read_default()
        if self.strategy.chat_id:
            self._read_saved(self.strategy.chat_id)

    # The tools.

    def _tools_listed(self, *args):
        restoring, self.draft.restoring = self.draft.restoring, True
        try:
            self._show_tools()
        finally:
            self.draft.restoring = restoring
        if self._files_wait and not self.tools_unread():
            self._files_off()
        if self._write_unread and not self.tools_unread():
            self._write_unread = False
            self._write_request()

    def _directory_tools(self):
        """Tureen's tools changed (registered, or read again): the default with them."""
        self._tools_listed()
        self._read_default()
        self._changed()

    def _show_tools(self):
        """A switch for each of Tureen's tools, as the directory lists them, and for each only the default lists, on as
        `_tools` says, or as the default does while it is None."""
        listed = self.context.directory.tools
        if listed is not None:
            # The tools only the default lists (the file tools, and those an agent alone has), after Tureen's list; the
            # loop's own in it, the plan and the tools of sub-agents, are `plan_page`'s and `agent_switches`', not
            # switches of their own, and the skill the agent writes is added below in a person's words.
            known = {tool.get('name') for tool in listed}
            listed = [*listed, *(tool for tool in self._default_tools or ()
                                 if tool.get('name') not in known and tool.get('name') not in presets.OWN_TOOLS
                                 and tool.get('name') not in (host_search.NAME, create_skill.NAME)
                                 and (self.recipe is None or tool.get('name') not in presets.MEMORY_TOOLS))]
            # The host's search (WP-254), in a person's words: on in an agent's default (WP-379), off in a recipe's.
            if host_search.NAME not in known:
                listed.append(host_search.listing())
            # The skill the agent writes (WP-312), an agent's own: on in its default (WP-422), never a recipe's.
            if self.recipe is None:
                listed.append(create_skill.listing())
        limit = getattr(self.context.directory, 'tool_limit', None)
        files = self.file_tools()
        if listed != self.switches.tools or limit != self.switches.limit or files != self.switches.files:
            self.switches.set_tool_list(listed, limit, files)
        self.switches.set_names(self._tools if self._tools is not None else self._default or [])
        self.agent_switches.set_on(self.agents_on())
        self.plan_page.set_on(self.plan_on())
        self.plan_page.set_plans_on(self.plans_on())
        self._ask_restoring = True
        try:
            self.ask_switch.set_active(self.ask_on())
        finally:
            self._ask_restoring = False
        self.agent_switches.set_chosen(self._agent_recipes or [])
        self.skills_page.set_value(self._skill_choice)
        self._memory_restoring = True
        try:
            self.memory_switch.set_active(skill_choice.is_on(self._memory))
        finally:
            self._memory_restoring = False
        self._count_tools()
        self._recipes_for()

    def file_tools(self) -> list:
        """The default's file tools, by name (`presets.FILE_TOOLS`): those a run with no working folder is not given.
        The others only the default lists, a server's resource read, the two that keep in a collection and the message to
        the person, are given to a run with no folder too, and are rows of the plain list. None while the tools are not
        read."""
        if self.context.directory.tools is None:
            return []
        return [tool['name'] for tool in self._default_tools or () if tool.get('name') in presets.FILE_TOOLS]

    def _count_tools(self) -> None:
        """How many of the tools are on, of all, under the button of the Tools panel, once that is known."""
        if self.recipe is None:
            self.side.set_count('tools', '' if self.tools_unread() else
                                f'{len(self.switches.on())}/{len(self.switches.switches)}')

    def _default_own(self) -> list:
        """The loop's own tools with no row in the list (`presets.OWN_TOOLS`) that the default has (`Preset.own`), where
        nothing names the tools: the plan, the question to the person and the five of sub-agents in the one default, the plan
        alone in Conductor's; none in a recipe's run."""
        return [name for name in presets.preset(self._kind).own if name in presets.OWN_TOOLS] if self.recipe is None else []

    def _own_part(self) -> list:
        """The loop's own tools a run would have, the plan and the tools of sub-agents: those `_tools` names (some,
        all or none, as stored), or the default's while it names none."""
        if self._tools is None:
            return self._default_own()
        return [name for name in self._tools if name in presets.OWN_TOOLS]

    def agents_on(self) -> bool:
        """Whether the tools of sub-agents are on: all five named, or nothing named and the default has them (the one
        default). A session whose stored tools name only some shows them off, and keeps them as stored until a tool is
        switched."""
        return self.recipe is None and set(presets.AGENT_TOOLS) <= set(self._own_part())

    def plan_on(self) -> bool:
        """Whether the agent's plan is on (WP-265): named, or nothing named (the one default, and Conductor's of a
        session from before)."""
        return self.recipe is None and presets.PLAN in self._own_part()

    def plans_on(self) -> bool:
        """Whether the agent has the plans of its project (WP-466), as `ask_on`; a session in no project keeps it so, and its runs have none."""
        return self.recipe is None and presets.PROJECT_PLANS in self._own_part()

    def show_project_plans(self, project_id: Optional[str]) -> None:
        """The project the tab is in now, None for none: the switch for its plans and which of them it works on with it (`ProjectButton.draw`)."""
        page = getattr(self, 'plan_page', None)
        if page is None:
            return
        news = page.show_project(project_id is not None)
        if self.works_on is not None:
            news = self.works_on.show_project(project_id) or news
        if news and self.get_root() is not None:
            self._changed()  # how many tools are on, in the folded line

    def ask_on(self) -> bool:
        """Whether the agent's question to the person is on (WP-290): named, or nothing named and the default has it
        (the one default). A session or saved agent that stored its tools before it was added does not have it."""
        return self.recipe is None and presets.ASK in self._own_part()

    def tool_names(self):
        """The names of the tools switched on, in the list's order, the loop's own after them, as a run is sent them;
        None for the one default, which the run is given (`fill`: with the file tools where it has a working folder),
        or while the tools are not read (`tools_unread`): never names drawn from half a list. Conductor's default (a
        session or draft from before that names it) is sent as its names, since no preset is."""
        if self._tools is None and (self._kind == presets.AGENT or self.tools_unread()):
            return None
        return self._offered()

    def agent_recipes(self, stored: bool = False) -> Optional[list]:
        """The ids of the recipes the session's sub-agents may run, while the tools of sub-agents are on and some
        are chosen; else None. Sent with a run only once the saved recipes are read, those the latest read holds
        (the session's own, kept, are its runs' otherwise); `stored`, what the session keeps: as chosen."""
        if not self.agents_on():
            return None
        if not stored and self.agent_switches.recipes is None:
            return None
        return self.agent_switches.recipe_ids() or None

    def searches_collections(self):
        """Whether the tab's next run may search collections, and so is told of its project's; None where the session's stored
        tools say it: while the tools are not read, and for a recipe that does not leave the search out."""
        if self.recipe is not None:
            document = self.recipe['document']
            return False if 'steps' in document or project_words.SEARCH not in document.get('tools', (project_words.SEARCH,)) else None
        return None if self.tools_unread() else project_words.SEARCH in self._offered()

    def told_of_plans(self):
        """Whether the tab's next run is told of its project's plans, by the switch as it stands; None where the session's stored tools say it."""
        return None if self.recipe is None and self.tools_unread() else self.plans_on()

    def has_memory(self):
        """Whether the tab leaves its next run the notes kept between sessions, its project's among them: never a recipe's; the
        setting for every agent may still have it none."""
        return self.recipe is None and skill_choice.is_on(self._memory)

    def _offered(self):
        """The names a run would be offered: those switched on, or the default's, in the list's order and the loop's
        own after them."""
        if self._tools is None:
            return [*(name for name in self._default or () if name in self.switches.switches), *self._default_own()]
        others = self.switches.on() if self.switches.tools is not None else [
            name for name in self._tools if name not in presets.OWN_TOOLS]
        return [*others, *self._own_part()]

    def _agents_switched(self):
        """The plan, the question to the person (WP-290), a project's plans, the tools of sub-agents or a recipe switched. The first
        three and the group are a choice of tools, stored as any is: named with the others; where that is the
        default again, nothing is named. One of the three switched keeps the tools of sub-agents as they were,
        some of the five a session stored among them."""
        on, plan, ask = self.agent_switches.on(), self.plan_page.on(), self.ask_switch.get_active()
        plans = self.plan_page.plans_on()
        if on != self.agents_on() or plan != self.plan_on() or ask != self.ask_on() or plans != self.plans_on():
            agents = list(presets.AGENT_TOOLS) if on else [] if self.agents_on() else [
                name for name in self._own_part() if name in presets.AGENT_TOOLS]
            chosen = [*self.switches.on(), *([presets.PLAN] if plan else []), *([presets.ASK] if ask else []),
                      *([presets.PROJECT_PLANS] if plans else []), *agents]
            default = [*(name for name in self._default or () if name in self.switches.switches),
                       *self._default_own()]
            self._tools = None if set(chosen) == set(default) else chosen
            self._count_tools()
        # The recipes as chosen, in the order chosen: those switched on, and those chosen that cannot run now (unfit,
        # or not listed) kept as they were (WP-272), which a run is not sent.
        switched = self.agent_switches.recipe_ids()
        fit = {found[0] for found in self.agent_switches.recipes or () if found[3] is None}
        before = list(self._agent_recipes or ())
        self._agent_recipes = [*(recipe_id for recipe_id in before if recipe_id in switched or recipe_id not in fit),
                               *(recipe_id for recipe_id in switched if recipe_id not in before)]
        self._recipes_for()
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _recipes_changed(self):
        if self._disposed:
            return
        self._recipes_key = None
        self._recipes_for()

    def _recipes_for(self):
        """The recipes listed again for the tools on now, while the tools of sub-agents are on and what a run would
        get is known."""
        if not self.agents_on() or self.tools_unread():
            return
        key = (self.works_in_folders(), tuple(self._offered()))
        if key != self._recipes_key:
            self._recipes_key = key
            self._read_recipes()

    def _read_recipes(self):
        """Read, on a worker, the saved prompt recipes, each with why it cannot run as one of this session's
        sub-agents (`recipe.unfit_as_subagent`: its form, its checks, whether it works in a folder where none is
        chosen, the tools it needs), for the switches. Read again as the group is switched on; the last asked wins."""
        self._recipes_asked += 1
        asked, folder, tools = self._recipes_asked, self.works_in_folders(), list(self._offered())

        session = self.strategy.chat_id

        def work():
            from ..agent import recipe as recipes  # the recipe's checks, loaded only once asked
            # The role orchestrator's binding as the session's runs would resolve it (`_read_orchestrator`); a recipe
            # that binds its own needs none. Whether the run's allowed models take the model is the run's to say.
            roles = self.engine.list_roles({'profile': AGENT_PROFILE, **({'contextId': session} if session else {})})
            bound = any(role.get('applies') for role in roles['roles'] if role['name'] == ORCHESTRATOR)
            made = []
            for row in self.engine.list_recipes()['recipes']:
                if row.get('kind') != recipes.PROMPT:
                    continue  # a list of steps never runs as a sub-agent: not listed
                found = self.engine.get_recipe({'id': row['id']})
                if found is None:
                    continue
                document = found['document']
                unfit = recipes.unfit_as_subagent(
                    document, lambda: self.engine.check_recipe({'document': document})['findings'], folder, tools)
                if unfit is None and not bound and not (document.get('roles') or {}).get(ORCHESTRATOR):
                    unfit = (recipes.UNFIT_ROLE, None)
                made.append((row['id'], row['name'], row.get('description') or '',
                             recipes.unfit_words(*unfit) if unfit is not None else None))
            return made

        def read(found, error):
            if asked != self._recipes_asked or self._disposed:
                return
            if error is not None:
                self._recipes_key = None  # tried again at the next change, or the next opening of the tools
                return
            self._recipe_names.update((recipe_id, name) for recipe_id, name, *_rest in found)
            self.agent_switches.set_recipes(found)
            self.agent_switches.set_chosen(self._agent_recipes or [])
            self._show_agent()
        self._call(work, read)

    def _switched(self):
        self._tools = [*self.switches.on(), *self._own_part()]
        if self.needs_folder():
            self._files_left_off = []
        self._count_tools()
        self._recipes_for()
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _skills_chosen(self):
        """The person chose on the Skills panel: kept as every choice of the tab is."""
        self._skill_choice = self.skills_page.value
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _memory_switched(self):
        """The person switched Memory: kept as every choice of the tab is."""
        if self._memory_restoring:
            return
        # Switched on in a tab that took its settings from Small Model, it is said: nothing said is off there
        # (`presets.memory_of`).
        on = self.memory_switch.get_active()
        self._memory = {'on': False} if not on else {'on': True} if self._is_small() else None
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _skills_listed(self):
        """The skills were read: a name being typed is offered them."""
        if self.completion is not None:
            self.completion.refresh()

    def _choice_changed(self, *args):
        """The person chose Thinking, a speed or a Reply Detail, or the model chosen does not have it: kept as every choice of the
        tab is."""
        if not hasattr(self, 'split'):
            return
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _request_part(self):
        """What the session's settings keep for its next run (`request`): the tools switched on, once chosen, Thinking
        where it is not at Model default, Fast and Reply Detail where they are chosen, the instructions given, the folders chosen, what is
        chosen of skills, Memory switched off and the project's instructions as the tab took them; None when there is none of these. No preset is kept: Conductor's default of a session from
        before is kept as its names (`tool_names`)."""
        tools, choices, thinking = self.tool_names(), self.picker.input.choices(), self.picker.input.thinking
        recipes = self.agent_recipes(stored=True)
        if (tools is None and thinking is None and not choices and not self._folder
                and not self._allowed and not recipes and self._system is None and self._skill_choice is None
                and self._memory is None and self._project_given is None):
            return None
        part = {'kind': 'agent'}
        if tools is not None:
            part['tools'] = list(tools)
        if recipes:
            part['agentRecipes'] = recipes
        if self._skill_choice is not None:
            part['skills'] = self._skill_choice
        if self._memory is not None:
            part['memory'] = self._memory
        if thinking is not None:
            part['thinking'] = thinking
        part.update(choices)
        if self._system is not None:
            part['system'] = self._system
        if self._project_given is not None:
            part[project_words.FIELD] = self._project_given
        if self._folder:
            part['folder'] = self._folder
        if self._allowed:
            part['allowedFolders'] = list(self._allowed)
        return part

    def _write_request(self):
        """Keep the tools switched on, thinking, the speed, Reply Detail and the instructions in the session's settings
        (`request`), the other settings as they are; one write at a time, the last switched written last. A part that
        came to hold nothing (the tools the default again, nothing else chosen) removes what the session kept. Held
        while the tools are being read or could not be (`tools_unread`), and written once a read, or one asked again
        (`_read_tools_again`), succeeds (`_tools_listed`): written before, it would drop the session's stored tools or
        the Conductor's mark it keeps, which is worse than a write held."""
        session = self.strategy.chat_id
        if session is None:
            return
        if self._tools is None and self.tools_unread():
            self._write_unread = True
            return
        if self._writing:
            self._write_again = True
            return
        self._writing, part = True, self._request_part()
        instructed, self._system_unwritten = self._system_unwritten, False
        kept = {name for name in CHOICES if (part or {}).get(name)}
        self._choices_held |= kept

        def written(_result, error):
            self._writing = False
            if self._disposed:
                return
            waits, self._run_waits = self._run_waits, False
            if instructed or error is None:
                self._say_instructions(str(error) if error is not None else '')
            if error is not None:
                self._system_unwritten |= instructed
                self.error = str(error)
                self._changed()
            else:
                self._choices_held = kept
            if self._write_again:
                self._write_again, self._run_waits = False, waits
                self._write_request()
            elif waits and error is None:
                self.start()
        # In the guardrails' queue: one write of the session's settings at a time, none lost between two.
        self.guards.change_parts({'request': part}, written, 'instructions' if instructed else '')

    def _say_instructions(self, words):
        """Why the tab's instructions were refused, under their field, or nothing."""
        self.instructions_notice.set_text(tl.plain(words))
        self.instructions_notice.set_visible(bool(words))

    def _write_last_request(self):
        """As the tab closes or the application quits: what was changed while a write was being made (the end of
        instructions typed) queued behind it, since nothing follows a write once the tab is closed."""
        if self._write_again and not self.guards.closed:
            self._write_again = False
            self.guards.change_parts({'request': self._request_part()})

    # The instructions (answer 10).

    def _set_system(self, text):
        """The instructions shown as `text` (None for none), which is no edit of the person's."""
        self._system = text
        if _buffer_text(self.instructions) != (text or ''):
            showing, self._showing_system = self._showing_system, True
            try:
                self.instructions.get_buffer().set_text(text or '')
            finally:
                self._showing_system = showing
        self.from_default.set_visible(self._system is None)

    def _instructions_edited(self):
        """The instructions typed: kept as the other choices are, in the draft and in the session's settings."""
        if self._showing_system:
            return
        system, self._system = self._system, system_of(_buffer_text(self.instructions))
        self.from_default.set_visible(self._system is None)
        if system == self._system:
            return
        self._system_unwritten = True
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def start_from_default(self):
        """Read, on a worker, the setting's instructions (`agent.system_prompt`, as the tab's runs have it) and put them
        in the field to be edited, while it is still empty."""
        engine = self.engine

        def read(result, error):
            if self._disposed or self._system is not None:
                return
            if error is not None:
                self.error = str(error) or _('Error occurred.')
                self._changed()
                return
            text = (((result or {}).get('values') or {}).get(AGENT_PROMPT) or {}).get('value')
            if isinstance(text, str) and text.strip():
                self.instructions.get_buffer().set_text(text)  # an edit, kept as one typed
        self._call(lambda: engine.get_settings({'keys': [AGENT_PROMPT], 'profile': AGENT_PROFILE}), read)

    # Saved agents (WP-272).

    def _read_agents(self):
        """Read, on a worker, the saved agents for the drop-down, the one the tab took its settings from as it is now
        (`agents/get`; None where it was deleted), and the saved prompt recipes' names where the tab holds a recipe not
        named yet; the last asked wins, `_agents_reading` while it is out."""
        if self.recipe is not None or self._disposed or self.closing:
            return
        self._agents_asked += 1
        self._agents_reading = True
        asked, chosen, engine = self._agents_asked, self._agent, self.engine
        small = self._is_small()
        unnamed = [recipe_id for recipe_id in self._agent_recipes or () if recipe_id not in self._recipe_names]

        def work():
            listed = engine.list_agents()['agents']
            now = small_model() if small else engine.get_agent({'id': chosen['id']}) if chosen is not None else None
            names = {row['id']: row['name'] for row in engine.list_recipes()['recipes']
                     if row.get('kind') == 'prompt'} if unnamed else None
            return listed, now, names

        def read(result, error):
            if asked != self._agents_asked or self._disposed:
                return
            self._agents_reading = False
            if error is not None:
                return  # read again at the next notice
            self._agents, now, names = result
            if names is not None:
                self._recipe_names.update({recipe_id: None for recipe_id in unnamed}, **names)
            if chosen is not None and self._agent is not None and chosen['id'] == self._agent['id']:
                self._agent_now, self._agent_gone = now, now is None
            self._show_agents()
            self._show_agent()
        self._call(work, read)

    def _is_small(self):
        """Whether the tab took its settings from the built-in Small Model, which no store holds."""
        return self._agent is not None and self._agent['id'] == SMALL_ID

    def _choice_held(self):
        """Whether a saved agent's settings may not be put in the tab now: a run is being sent (the choice would be
        lost), the session's settings are being read or could not be (what they hold would be lost, or put back over
        the choice), or the tab is loading or closing."""
        return (self.recipe is not None or self._disposed or self.closing or self.loading or self.project.giving.taking
                or self.sending is not None or self._tools_reading or self._tools_failed)

    def _show_agents(self):
        """The drop-down: "Agent" and "Small Model", then each saved agent by name, the one chosen selected; one not
        listed (deleted, or not read yet) after them, by the name the tab took."""
        ids = [None, SMALL_ID, *(agent['id'] for agent in self._agents or ())]
        names = [_('Agent'), _('Small Model'), *(tl.visible_line(agent['name']) for agent in self._agents or ())]
        chosen = (self._agent or {}).get('id')
        index = ids.index(chosen) if chosen in ids else 0
        if chosen is not None and not index:
            names.append(tl.visible_line(self._agent['name']))
            index = len(names) - 1
        model = self.agent_choice.get_model()
        listing, self._listing = self._listing, True
        try:
            if [model.get_string(number) for number in range(model.get_n_items())] != names:
                model.splice(0, model.get_n_items(), names)
            if self.agent_choice.get_selected() != index:
                self.agent_choice.set_selected(index)
        finally:
            self._listing = listing

    def _agent_picked(self):
        """The person chose in the drop-down: a built-in agent, or a saved one; the one by the name the tab took, not
        listed, is no choice."""
        index = self.agent_choice.get_selected()
        if self._listing or self._disposed or index == Gtk.INVALID_LIST_POSITION:
            return
        if self._choice_held() or self.tools_unread():
            self._show_agents()  # no choice now: back on the agent the tab has
            return
        ids = [None, SMALL_ID, *(agent['id'] for agent in self._agents or ())]
        if index < len(ids):
            self.choose_agent(ids[index])

    def agent_name(self):
        """The name of the agent the tab took its settings from, as listed now, else as it took it; None for Agent, the
        built-in."""
        if self._agent is None:
            return None
        if self._is_small():
            return _('Small Model')
        return next((agent['name'] for agent in self._agents or () if agent['id'] == self._agent['id']),
                    self._agent['name'])

    def choose_agent(self, agent_id):
        """Copy a saved agent's settings into the tab (answer 12), read on a worker; for None ("Agent", the built-in),
        its defaults, and for `SMALL_ID` the built-in Small Model's, neither read from a store. Asks nothing; the folders
        and the task stay as they are. The last chosen wins."""
        if self.recipe is not None or self._disposed:
            return
        self._choosing += 1
        if agent_id is None or agent_id == SMALL_ID:
            self._take_agent(None if agent_id is None else small_model())  # the model chosen stays
            self.project.giving.agent_chosen(None)
            return
        asked, engine = self._choosing, self.engine
        hosts = {host['id']: host['provider'] for host in self.context.directory.hosts or ()}

        def work():
            found = engine.get_agent({'id': agent_id})
            if found is None:
                return None
            document = found['document']
            # The saved prompt recipes, by id: an agent keeps them by name.
            names = {row['id']: row['name'] for row in engine.list_recipes()['recipes']
                     if row.get('kind') == 'prompt'} if document.get('agentRecipes') else {}
            # Its model, where the host has it (a host that cannot list its models has none here); without one, the
            # role orchestrator's, its own binding first.
            target, place = document.get('target'), None
            if isinstance(target, dict):
                try:
                    listed = engine.list_models({'hostId': target['hostId'], 'kind': 'chat'})['models'] \
                        if target['hostId'] in hosts and hosts[target['hostId']] != 'chatgpt' else []
                except Exception:
                    listed = []
                here = hosts.get(target['hostId']) == 'chatgpt' or any(
                    model.get('name') == target['model'] for model in listed)
                place = ('target' if here else 'missing', {'host_id': target['hostId'], 'model': target['model']})
            else:
                role = bound(document.get('roles')).get(ORCHESTRATOR) or next(
                    (each.get('applies') for each in engine.list_roles({'profile': AGENT_PROFILE})['roles']
                     if each['name'] == ORCHESTRATOR), None)
                if role:
                    place = ('role', {'host_id': role['hostId'], 'model': role['model']})
            return found, names, place

        def read(result, error):
            if asked != self._choosing or self._disposed or self.closing:
                return
            if self._choice_held():
                self._show_agents()  # chosen as a run was sent, or as the session is read: not taken
                return
            if error is not None or result is None:
                self.error = _('This agent no longer exists.') if error is None else str(error) or _('Error occurred.')
                self._show_agents()  # back on the agent the tab has
                self._changed()
                return
            self._take_agent(*result)
            place = result[2]
            self.project.giving.agent_chosen(place[1] if place is not None and place[0] == 'target' else None,
                                             bound((result[0]['document'] or {}).get('roles')))
        self._call(work, read)

    def _take_agent(self, found, names=None, place=None, document=None):
        """Put a saved agent's settings in the tab (`found`, as `agents/get` gives it; `names`, the saved prompt
        recipes' names by id; `place`, where its model is), or the built-in's defaults for None, and keep which agent
        the tab took them from: the draft's, or the session's settings' part `agent`, written with its roles,
        allowed models and overrides in one change, then its request. `document`, where a project's default gives it, is put in
        place of the agent's own."""
        document = document if document is not None else found['document'] if found is not None else {}
        said = []
        if place is not None:
            kind, value = place
            if kind == 'missing':
                said.append(_('The agent’s model, {model}, is not here, so the model chosen stays.').format(
                    model=tl.visible_line(value['model'])))
            else:
                self._draft_target = True
                self.picker.select(value)
                self._role_target = value if kind == 'role' else None
        self._set_system(system_of(document.get('system')))
        if self._kind != presets.AGENT:
            self._kind = presets.AGENT
            self._read_default()
        self._tools = presets.tool_names(document.get('tools'))
        ids = {name.casefold(): recipe_id for recipe_id, name in (names or {}).items()}
        self._recipe_names.update(names or {})
        wanted = [name for name in document.get('agentRecipes') or () if isinstance(name, str)]
        missing = [name for name in wanted if name.casefold() not in ids]
        self._agent_recipes = [ids[name.casefold()] for name in wanted if name.casefold() in ids] or None
        self._skill_choice = document['skills'] if skill_choice.reads(document.get('skills')) else None
        self._memory = document['memory'] if skill_choice.reads_memory(document.get('memory')) else None
        if missing:
            said.append(_('Left out, as no saved prompt recipe has its name: {names}.').format(
                names=', '.join(tl.visible_line(name) for name in missing)))
        self._agent = None if found is None else {'id': found['id'], 'name': found['name'],
                                                   'updatedAt': found['updatedAt']}
        self._agent_now, self._agent_gone, self._agent_said = found, False, said
        self._recipes_key = None
        self._show_tools()
        session = self.strategy.chat_id

        def replaced(_result, error):
            # The request written once the parts are; refused, the tab shows what the session holds, read again.
            if self._disposed or self.closing or session != self.strategy.chat_id:
                return
            if error is None:
                self._write_request()
                return
            self.error = str(error) or _('Error occurred.')
            self._changed()
            self._read_saved(session)
        self.guards.replace({'roles': bound(document.get('roles')), 'allowedModels': document.get('allowedModels'),
                             'overrides': document.get('settings')},
                            {'agent': self._agent} if session else None, replaced if session else None)
        self.picker.input.load_choices(document.get('speed'), document.get('verbosity'),
                                       chosen_thinking(document.get('thinking')))
        self.draft.chose()
        self._show_agents()
        self._read_agents()  # the agent as stored now: another client may have put it since it was read
        self._changed()

    def use_new_settings(self):
        """Use Its New Settings: the agent the tab took its settings from copied again, as it is now."""
        if self._agent is not None:
            self.choose_agent(self._agent['id'])

    def agent_fields(self):
        """The tab as a saved agent's document holds it (answer 12), each field only where the tab holds one: the
        model a run would be sent, Thinking where it is not at Model default, Fast and Reply Detail where they are chosen, the instructions
        given, the tools named, the recipes chosen for its sub-agents by name, what is chosen of skills, the session's
        own roles, allowed models and overrides. Not the folders, not the task. None while the tools, or a chosen
        recipe's name, are not known."""
        if self.recipe is not None or self.tools_unread():
            return None
        fields = {}
        value = self.picker.value()
        if value.get('host_id') and value.get('model') and value != self._role_target:
            fields['target'] = {'hostId': value['host_id'], 'model': value['model']}
        if self.picker.input.thinking is not None:
            fields['thinking'] = self.picker.input.thinking
        fields.update(self.picker.input.choices())
        if self._system is not None:
            fields['system'] = self._system
        tools = self.tool_names()
        if tools is not None:
            fields['tools'] = list(tools)
        # The recipes as chosen (`_agent_recipes`), whether or not they can run now and whether or not the tools of
        # sub-agents are on; one no saved prompt recipe has any longer left out.
        chosen = list(self._agent_recipes or ())
        if any(recipe_id not in self._recipe_names for recipe_id in chosen):
            return None
        named = [self._recipe_names[recipe_id] for recipe_id in chosen if self._recipe_names[recipe_id] is not None]
        if named:
            fields['agentRecipes'] = named
        if self._skill_choice is not None:
            fields['skills'] = self._skill_choice
        if self._memory is not None:
            fields['memory'] = self._memory
        own = self.guards.values()
        if own.get('roles'):
            fields['roles'] = own['roles']
        if own.get('allowedModels') is not None:
            fields['allowedModels'] = own['allowedModels']
        if own.get('overrides'):
            fields['settings'] = own['overrides']
        return fields

    def agent_differs(self):
        """Whether the tab's settings differ from the saved agent's it took them from, as that agent is now: the mark.
        Never for a built-in, nor while the agent or the tab's model or tools are being read."""
        return self._compared_agent(self.agent_fields()) is True

    def _compared_agent(self, fields):
        """Whether the tab's settings (`fields`, `agent_fields`') differ from the agent's as it is now: True or False,
        None while that cannot be told (a built-in, the agent or the tab's model or tools being read)."""
        now = self._agent_now
        if (self._agent is None or self._is_small() or now is None or fields is None
                or self.picker.input.pending_model_selection):
            return None
        default = self._default_names()
        return meanings(fields, default) != meanings(now['document'], default)

    def _default_names(self):
        """The names of the one default's tools, which an agent that names none has."""
        return [*(tool['name'] for tool in self._default_tools or () if tool['name'] in self.switches.switches),
                *presets.OWN_TOOLS]

    # A project's defaults (WP-436, `project_defaults`).

    def take_project(self, given, untouched):
        """The project's folders chosen, granted or not, its agent with what differs from it, and its instructions; with no
        folder chosen, none of the file tools on, so that a run can start, but in a tab whose settings the person changed, which
        keeps its switches as they are."""
        restoring, self.draft.restoring = self.draft.restoring, True
        try:
            folder, further = given.folders
            if folder or further:
                self._folder, self._allowed = folder or self._folder, further
                self._show_folders()
            if given.has_agent:
                self._choosing += 1  # one being read is not taken over it
                kind, model = ('target', given.model) if given.model is not None else ('role', given.role_model)
                place = None if model is None else (kind, {'host_id': model.host_id, 'model': model.model})
                self._take_agent(given.agent, given.names, place, given.document)
                if place is not None:
                    self._target = place[1]
                elif ORCHESTRATOR in given.roles:
                    self._role_target = None  # its model is gone: the one shown is what a run is sent, not the role's
            if given.instructions is not None:
                self._show_given(given.instructions)
            if untouched and self._folder is None:
                self._files_off()
        finally:
            self.draft.restoring = restoring
        self.draft.took()
        self._changed()

    def leave_project(self):
        words = self._project_given
        self._show_given(None)
        return words

    def put_back(self, words):
        self._show_given(words)

    def replaced(self, given):
        parts = []
        folder, further = given.folders
        if (folder or further) and (folder or self._folder, further) != (self._folder, self._allowed):
            parts.append('folders')
        value, default = self.picker.value(), self._default_names()
        if given.has_agent:
            fields = self.agent_fields()
            if fields is None or (self._agent or {}).get('id') != (given.agent or {}).get('id') or \
                    meanings(fields, default)[1:] != meanings(given.document, default)[1:]:  # but its model
                parts.append('agent')
        if given.model is not None and (value.get('host_id'), value.get('model')) != given.model[:2]:
            parts.append('model')
        if given.instructions is not None and given.instructions['text'] != (self._project_given or {}).get('text'):
            parts.append('instructions')
        return parts

    def default_part(self):
        fields, value = self.agent_fields(), self.picker.value()
        chosen = self._agent if not self._agent_gone else None  # one deleted since: the built-in, with all that differs
        if fields is None or self.picker.input.pending_model_selection or chosen is not None and self._agent_now is None:
            return None
        from ..agent.saved import BUILT_IN, FORMAT, SMALL_MODEL
        if self._files_left_off and 'tools' in fields and not self.needs_folder():
            fields['tools'] = [*fields['tools'], *(name for name in self._files_left_off if name not in fields['tools'])]
        base = self._agent_now['document'] if chosen is not None else {}
        if 'target' not in fields and base.get('target') and value.get('host_id') and value.get('model'):
            fields['target'] = {'hostId': value['host_id'], 'model': value['model']}  # the role's, in place of the agent's
        document, without = differing(fields, base, self._default_names())
        saved = chosen is not None and not self._is_small()
        preset = None if saved else BUILT_IN if chosen is None else SMALL_MODEL
        return {'agent': {'agentId': chosen['id'] if saved else None, 'preset': preset,
                          'document': {'format': FORMAT, 'name': self._agent_now['name'] if saved else preset, **document},
                          **({'without': without} if without else {})}}

    def _files_off(self):
        """The file tools switched off, by nobody: once the tools are read, where they are not yet."""
        self._files_wait = self._tools is None and self.tools_unread()
        if self._files_wait:
            return
        on = self._tools if self._tools is not None else self._offered()
        kept = [name for name in on if name not in presets.FILE_TOOLS]
        if len(kept) != len(on):
            self._tools, self._files_left_off = kept, [name for name in on if name in presets.FILE_TOOLS]
            self._show_tools()

    def _show_given(self, words):
        """The project's instructions the tab took, `{project, text}`, None for none, shown in the Instructions panel."""
        self._project_given = words
        self.project_words.show_words(words)

    def _of_project(self, path):
        """Whether a folder chosen is one of the tab's project's."""
        project = self.project.project
        return project is not None and path is not None and path in (project['folder'], *project['folders'])

    def _look_at_folders(self):
        """Look, on a worker, how the project's folders among those chosen stand: one that is not there any more is said to be
        gone."""
        from .project_page import folder_state
        paths = [path for path in (self._folder, *self._allowed) if self._of_project(path)]
        self._folders_asked += 1
        asked, granted = self._folders_asked, self.folders.granted
        if self.recipe is not None or granted is None or not paths:
            return

        def read(found, _error):
            if asked == self._folders_asked and not self._disposed and found is not None and found != self._folders_stand:
                self._folders_stand = found
                self.folders.show_missing()
                self._changed()
        self._call(lambda: {path: folder_state(path, granted) for path in paths}, read)

    def _show_agent(self):
        """The mark and Save Changes, as the tab is against the agent it took its settings from; and the line over the
        folders: that agent changed since, with Use Its New Settings, or deleted, and what choosing it left out."""
        if self.recipe is not None or self._disposed or not hasattr(self, 'split'):
            return
        self.what_is_sent.settings_moved()
        if self.works_on is not None:
            self.works_on.settings_moved()
        fields = self.agent_fields()
        compared = self._compared_agent(fields)
        part, now = self._agent, self._agent_now
        if (compared is False and not self._agent_gone and not self.closing and now['updatedAt'] > part['updatedAt']
                and now['id'] == part['id']):
            # Changed since in its name or description alone, or back to what the tab holds: nothing new to take. The
            # tab keeps the agent as it is now, in the draft or the session's settings.
            self._agent = part = {'id': part['id'], 'name': now['name'], 'updatedAt': now['updatedAt']}
            self.draft.changed()
            if self.strategy.chat_id:
                self.guards.change_parts({'agent': dict(part)})
        differs = compared is True
        self.agent_mark.set_visible(differs)
        if differs != self._marked:
            # The mark said to a screen reader, as the drop-down's description, while it shows.
            self._marked = differs
            if differs:
                self.agent_choice.update_property([Gtk.AccessibleProperty.DESCRIPTION],
                                                  [self.agent_mark.get_tooltip_text()])
            else:
                self.agent_choice.reset_property(Gtk.AccessibleProperty.DESCRIPTION)
        self.save_changes_button.set_visible(differs)
        self.save_changes_button.set_label(_('Save Changes to “{name}”').format(
            name=tl.visible_line(now['name']) if now is not None else ''))
        self.save_changes_button.set_sensitive(self.sending is None and not self._saving_agent)
        self.save_agent_button.set_sensitive(fields is not None and not self._saving_agent)
        # Chosen only while choosing is safe: not while a run is sent, nor while the session's settings or the tools
        # are being read or could not be, and only as the model is.
        choosable = not self._choice_held() and not self.tools_unread() and self.picker.get_sensitive()
        self.agent_choice.set_sensitive(choosable)
        self.use_new_button.set_sensitive(choosable)
        lines = []
        newer = differs and not self._agent_gone and now['updatedAt'] > part['updatedAt']
        if part is not None and self._agent_gone:
            lines.append(_('“{name}” was deleted. This tab keeps the settings it took from it.').format(
                name=tl.visible_line(part['name'])))
        elif newer:
            lines.append(_('“{name}” has changed since this tab took its settings.').format(
                name=tl.visible_line(now['name'])))
        lines += self._agent_said
        self.agent_words.set_text('\n'.join(lines))
        self.agent_line.set_visible(bool(lines))
        self.use_new_button.set_visible(newer)

    def save_agent(self, *args):
        """Save as Agent…: the tab kept as a new saved agent, named in a dialog; the tab then has it chosen."""
        if self.recipe is not None or self.save_dialog is not None or self.agent_fields() is None:
            return None
        from ..agent.saved import FORMAT

        def document(name, description):
            fields = self.agent_fields()
            if fields is None:
                return None
            return {'format': FORMAT, 'name': name, **({'description': description} if description else {}),
                    **fields}
        return self._present(SaveAgentDialog(self.engine, self._call, document, self._agent_saved))

    def _agent_saved(self, row, document):
        if self._disposed:
            return
        self._took(row, document)
        window = self.get_root()
        if hasattr(window, 'say'):
            window.say(_('Agent saved'))

    def save_changes(self, *args):
        """Save Changes: the tab put in the saved agent it took its settings from, under its id, its name and
        description kept. A refusal is said on the tab's error line."""
        part, now = self._agent, self._agent_now
        fields = self.agent_fields()
        if (self.recipe is not None or part is None or self._is_small() or now is None or fields is None
                or self._saving_agent):
            return
        from ..agent.saved import FORMAT
        kept = now['document']
        document = {'format': FORMAT, 'name': now['name'],
                    **({'description': kept['description']} if isinstance(kept.get('description'), str) else {}),
                    **fields}
        agent_id, engine = part['id'], self.engine
        self._saving_agent = True

        def done(result, error):
            self._saving_agent = False
            if self._disposed:
                return
            if error is not None:
                self.error = refused_words(error)
                self._changed()
                return
            self._took(result['agent'], document)
        self._changed()
        self._call(lambda: engine.put_agent({'document': document, 'id': agent_id}), done)

    def _took(self, row, document):
        """The tab has the agent stored as `row` (`agents/put`'s) chosen, holding `document`: kept as the agent it took
        its settings from, in the draft and the session's settings."""
        self._agent = {'id': row['id'], 'name': row['name'], 'updatedAt': row['updatedAt']}
        self._agent_now = {**row, 'document': document}
        self._agent_gone, self._agent_said = False, []
        self.draft.chose()
        if self.strategy.chat_id:
            self.guards.change_parts({'agent': dict(self._agent)})
        self._read_agents()
        self._show_agents()
        self._changed()

    # Running.

    @property
    def request(self):
        """The run being sent or working, while it is; a closed tab's run, or one working as the application
        quits, is the engine's, no longer the tab's."""
        if self.sending is not None or self.closing or self._shutting_down:
            return self.sending
        reader = self._live()
        if reader is not None and self._status(reader) == 'running':
            return SimpleNamespace(task_id=reader.task_id)
        return None

    def _ready(self):
        if self.recipe is not None:
            return self.form is not None and self.form.ready() and self.folder_chosen()
        return (bool(self.chat_input.entry.read_draft().strip()) and bool(self.picker.input.get_selected_model())
                and self.picker.panel.get_selected_host() is not None and not self.picker.input.capabilities_loading
                and self.folder_chosen())

    # The folders.

    def works_in_folders(self):
        """Whether a run is sent a working folder: one is chosen, or in recipe mode, the recipe works in one
        (`recipe.works_in_folder`: its folder chosen for each run, never the recipe's)."""
        if self.recipe is not None:
            return _recipe_in_folder(self.recipe)
        return self._folder is not None

    def needs_folder(self):
        """Whether a run may not be sent without a working folder: a file tool is on; in recipe mode, the recipe works
        in a folder."""
        if self.recipe is not None:
            return self.works_in_folders()
        files = set(self.switches.files)
        return any(name in files for name in self._offered())

    def folder_chosen(self):
        """Whether a run may be sent as far as its folder goes: the one chosen is one of the granted folders, or in
        one; with none chosen, whether the run needs none."""
        if self._folder is None and self.recipe is None:
            return not self.needs_folder()
        return not self.works_in_folders() or self.folders.holder(self._folder) is not None

    def folder_words(self):
        """Why Run is off for want of a working folder, for a person, and how to go on; '' when it is not, or while
        the granted folders are being read (once their read failed, that)."""
        granted = self.folders.paths()
        if self._folder is None and not self.needs_folder():
            return ''
        if granted is None:
            return failed_words() if self.folders.failed else ''
        project = self._of_project(self._folder)
        if project and self._folders_stand.get(self._folder) == 'gone':
            return _('The project’s folder {path} is not there any more. Choose another under the task.').format(
                path=tl.visible_line(self._folder))
        if project and self.folders.holder(self._folder) is None:
            return _('The project’s folder {path} is not granted to the agent, so the run cannot start yet. Grant it, or choose '
                     'another under the task.').format(path=tl.visible_line(self._folder))
        if self._folder is not None and self.folders.holder(self._folder) is None:
            return _('The working folder {path} is no longer granted. Choose another, or grant it again with Choose '
                     'Folder… or in Preferences, under Folders.').format(path=tl.visible_line(self._folder))
        if self._files_unused():
            return _('Files and Commands is off, so the agent cannot use the folder chosen. It is switched on under Tools in the '
                     'side pane.')
        if self._folder is not None:
            return ''
        if not granted and self.recipe is not None:
            # A recipe that works in a folder, whose file tools are not the tab's to switch off.
            return _('No folder is granted to the agent yet, so this recipe, which works in a folder, cannot run.')
        if not granted:
            return _('No folder is granted to the agent yet. Grant one with Choose Folder… under the task, or '
                     'switch off Files and Commands under Tools in the side pane.')
        if self.recipe is not None:
            return _('Choose a working folder: this recipe works in one of the granted folders.')
        return _('A file tool is on, so the run needs a working folder. Choose one under the task, or switch '
                 'off Files and Commands under Tools in the side pane.')

    def _tools_named(self) -> bool:
        """Whether `folder_words` are those that say to switch the file tools off, or on."""
        if self._files_unused():
            return self.folders.holder(self._folder) is not None
        return self.recipe is None and self._folder is None and self.folders.paths() is not None and self.needs_folder()

    def _files_unused(self):
        """Whether a folder is chosen in a tab whose file tools its project left off, and they still are."""
        return bool(self._files_left_off) and self._folder is not None and not self.needs_folder()

    def _read_folders(self):
        """Read, on a worker, the granted folders (`folders/list`) a run may work in: under the task, and in
        recipe mode for a recipe that works in a folder."""
        self.folders.active = self.recipe is None or self.works_in_folders()
        self.folders.refresh()

    def _show_folders(self):
        """The picker shows the folders chosen."""
        self.folders.set_values(self._folder, self._allowed)
        self._look_at_folders()
        if self.folder_notes is not None:
            self.folder_notes.chosen()
        self._show_skills_folder()

    def _show_skills_folder(self):
        """The Skills panel shows the working folder's: its project's skills, and what the granted folder that holds it
        keeps of skills by name (WP-305)."""
        self.skills_page.set_folder(self._folder)
        unread = '' if self.folders.loaded else failed_words() if self.folders.failed else _('Loading…')
        self.skills_page.set_grant(self.folders.holder(self._folder), unread)

    def _allowed_granted(self):
        """The further folders a run is sent: those still granted or in a granted folder, the working folder not among
        them."""
        return [path for path in self._allowed if self.folders.holder(path) is not None and path != self._folder]

    def _folder_chosen(self, *args):
        self._folder, self._allowed = self.folders.working, list(self.folders.further)
        if self.recipe is not None:
            self._changed()  # a recipe's run is given its folders as it is sent; nothing keeps them
            return
        self._show_skills_folder()
        self._look_at_folders()
        # Whether a run works in a folder follows the working folder: the recipes its sub-agents may run are read
        # again.
        self._recipes_for()
        self.draft.chose()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def start(self, *args):
        if self.recipe is not None:
            self._start_recipe()
            return
        reader = self._live()
        busy = reader is not None and self._status(reader) in ('running', 'waiting', 'paused')
        if (self.closing or self.loading or self.sending is not None or busy or self._unanswered is not None
                or self._tools_reading or self._default_reading or self.project.giving.taking or not self._ready()):
            return
        if self.tools_unread():
            # Not sent with switches that do not say what the run would get: what they are drawn from is read again.
            self.error = _("Tureen's tools could not be read. Try again.")
            self._read_tools_again()
            self._changed()
            return
        choices = self.picker.input.choices()
        if self.strategy.chat_id is not None and self._choices_held - set(choices):
            # The session still holds Fast, or a Reply Detail, which the run would take from it: started once Standard,
            # or Automatic, is written.
            self._run_waits = True
            if not self._writing:
                self._write_request()
            return
        prompt = self.chat_input.entry.read_draft()
        value = self.picker.value()
        host = self.picker.panel.get_selected_host()
        try:
            # As the chat checks a turn before anything is stored: the address, a model chosen and not unloading;
            # and the model takes the tools it would be offered.
            check_target(self.context, host, value['model'])
            self.picker.capabilities().require(WireOptions(tools=self._offered()), host, value['model'])
        except ValueError as exc:
            self.error = str(exc) or _('Error occurred.')
            self._changed()
            return
        if self.works_on is not None and self.works_on.holds():
            return  # the plan it works on, just chosen, is written first; started once it is
        sends = self._run_params()
        target = sends['target']
        if self.strategy.chat_id is None:
            self._choices_held = set(choices)
        self.draft.flush()
        session, draft_id, revision = self.strategy.chat_id, self.draft.id, self.draft.revision
        project = self.project.begins()
        # A new session's id is chosen here, so that a send whose answer is lost can be looked for in it.
        context = session or str(uuid.uuid4())
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable(), expected=(host, value['model']))
        says = sending.says = self.project.giving.says(session, *((value['host_id'], value['model']) if target else (None, None)))
        self.error = ''
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, error='', title=None, params=None, unanswered=None, asked=None, made=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                if sending.cancel.is_cancelled():
                    return
                self.draft.settle()  # the draft's writes asked before are stored first
                if sending.cancel.is_cancelled():
                    return
                sends['agent_recipes'] = self._prompts_alone(sends['agent_recipes'])
                sent.params = send_params(prompt, context_id=context, draft=(draft_id, revision), project_id=project, **sends)
                sent.task = self.engine.send(says.of(sent.params))
                sent.made = made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                if sent.task is None and sent.params is not None and isinstance(exc, (ConnectionClosed, TimeoutError)):
                    sent.unanswered = sent.params  # sent, perhaps received: the answer is what was lost
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
                if isinstance(exc, (ProjectPlanNotFoundError, ProjectPlanRefusedError)):
                    # Its task is another than the tab showed, or the session is there for none: what it is now, so that Run pressed again is for that.
                    sent.refusal, sent.made = exc, self._session_now(session) if session else None
            finally:
                GLib.idle_add(self._sent, sending, sent, draft_id, revision)
        if not self._submit(work):
            self.sending = None
            self._changed()

    def _session_now(self, session) -> Optional[dict]:
        """The session as `sessions/get` gives it, on a worker; None where it cannot be read."""
        try:
            return self.engine.get_session({'contextId': session})
        except Exception:
            return None

    def _run_params(self) -> dict:
        """What a run is sent of the tab's choices, by the names `send_params` gives them: all but the task, the session, its
        draft and its project. Run sends it, and What Is Sent asks what a run sent it would begin with."""
        value, host = self.picker.value(), self.picker.panel.get_selected_host()
        target = rec.target(value['host_id'], value['model'], host.get('name')) if host is not None and value['model'] else None
        if self._role_target is not None and value == self._role_target:
            target = None  # the role orchestrator's, untouched: the role decides as the run starts
        # A new session is made with the draft's guardrails, its tools switched on, its instructions and the agent it
        # took them from as its settings: its first run's session layer, as every later run's.
        session, carried = self.strategy.chat_id, None
        if session is None:
            carried = self.guards.values()
            if self._request_part() is not None:
                carried['request'] = self._request_part()
            if self._agent is not None:
                carried['agent'] = dict(self._agent)
        # Thinking as its list shows it, Model default by name too: the session's settings may still hold another while
        # the write of them is on its way. Nothing where the list is not shown.
        thinking = None
        if self.thinking_row.get_visible():
            chosen = self.picker.input.thinking
            thinking = MODEL_DEFAULT if chosen is None else chosen
        works = self.works_in_folders()
        return {'target': target, 'thinking': thinking, 'session_settings': carried or None,
                # The instructions as given, none leaving them to the session's and then to the setting.
                'task_revision': self.works_on.revision() if self.works_on is not None else None,
                'carried': self.draft.carries,
                'system': self._system, 'tools': self.tool_names(), 'agent_recipes': self.agent_recipes(),
                'folder': self._folder if works else None,
                # With no working folder, no further folder either, named: the folders go together (`AgentKind.fill`), so the
                # run is in none, though the session's settings keep one the person has just cleared and not yet written.
                'allowed_folders': (self._allowed_granted() or None) if works else [],
                # What is chosen of skills as the page shows it, nothing too: a session keeps its choice by a write of its own,
                # which may be on its way as the run is sent. A new one is made with it (`carried`). Of the notes alike.
                'skills': (self._skill_choice or {}) if session is not None else None,
                'memory': (self._memory or {}) if session is not None else None, **self.picker.input.choices()}

    def _prompts_alone(self, chosen):
        """Those of the recipes chosen that are still saved as prompt recipes now, on a worker: one deleted or made steps since
        is not named, which the run would refuse (the session's own are left out by the run itself)."""
        if not chosen:
            return chosen
        prompts = {row['id'] for row in self.engine.list_recipes()['recipes'] if row.get('kind') == 'prompt'}
        return [recipe_id for recipe_id in chosen if recipe_id in prompts] or None

    # What Is Sent (`what_is_sent`).

    def _next_run(self):
        """What Run would send now, to be compared, and the call that asks what that run would begin with; None while the tab is
        read. The task is left out: a run's instructions do not hold it."""
        if self.loading or self.closing or self.tools_unread():
            return None
        works = self.works_on
        if works is not None and works.writing:
            return None  # the engine has not got what was just chosen
        stands, told = (works.stands(), works.told()) if works is not None else (None, None)
        session, project, sends = self.strategy.chat_id, self.project.project_id, self._run_params()
        value = self.picker.value()
        says = self.project.giving.says(session, *((value['host_id'], value['model']) if sends['target'] else (None, None)))

        def ask(host_too):
            recipes = self._prompts_alone(sends['agent_recipes'])
            params = says.of(send_params('-', context_id=session, project_id=None if session else project,
                                         **{**sends, 'agent_recipes': recipes}))
            return self.engine.instructions_preview({**params, **({'works': told} if told is not None else {}), **({'ask': True} if host_too else {})})
        return (session, project, sends, says.led, says.chosen, stands), ask

    def _preview_apart(self, call, then):
        """A preview's call: Refresh has it wait on a host, so it is made in a lane of the tab's own, never on a worker that Stop
        and Run need."""
        try:
            self.context.directory.call_apart(('instructions', id(self)), call, then)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            refused = exc
            GLib.idle_add(lambda: then(None, refused) and False)

    def _sent_leads(self, kind):
        """Whether there is anywhere to change that part of the instructions now."""
        if kind in (sent_parts.FOLDER, sent_parts.AGENTS_FILE):
            return self.folders.holder(self._folder) is not None
        return self.project.project_id is not None if kind in (sent_parts.PROJECT, sent_parts.COLLECTIONS, sent_parts.PLANS) else True

    def _go_to_sent(self, kind):
        """To where that part of the instructions is changed."""
        window, words = self.get_root(), {sent_parts.SUBAGENTS: DELEGATING_INSTRUCTIONS, sent_parts.PLANNING: PLANNING_INSTRUCTIONS}
        if kind in words:
            section = self.guards.words[words[kind]]
            section.row.set_expanded(True)
            section.field.grab_focus()
        elif kind == sent_parts.AGENT:
            self.instructions.grab_focus()
        elif kind in (sent_parts.ROLES, sent_parts.NOTES, sent_parts.SERVERS, PLAN):
            self.side.show_panel({sent_parts.ROLES: 'models', sent_parts.NOTES: 'memory', PLAN: 'plan'}.get(kind, 'tools'))
        elif kind == sent_parts.OWN:
            window.show_own_instructions()
        elif kind == sent_parts.SKILLS:
            window.show_skill_manager()
        elif self._sent_leads(kind):
            if kind in (sent_parts.PROJECT, sent_parts.COLLECTIONS, sent_parts.PLANS):
                window.open_project(self.project.project_id)
            else:
                window.show_folder(self.folders.holder(self._folder)['id'])

    def _sent(self, sending, sent, draft_id, revision):
        if getattr(sent, 'asked', None) is not None and not self._disposed and not sending.cancel.is_cancelled():
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, sending.says, partial(self._sent, sending, sent, draft_id, revision))
            return False
        if self.sending is sending:
            self.sending = None
        task = sent.task
        if task is not None and (self.closing or self._shutting_down or sending.cancel.is_cancelled()) and \
                task['status']['state'] not in rec.TERMINAL:
            self._cancel(task['id'])  # closed, or stopped, while it was sent: stopped now the engine has it
        if self._disposed:
            return False
        if task is None:
            self._stopping = False
            self._read_of_next(sent, False)
            if sent.unanswered is not None:
                self._unanswered = SimpleNamespace(params=sent.unanswered, prompt=self.chat_input.entry.read_draft(),
                                                   draft_id=draft_id, revision=revision, says=sending.says)
                self.error = _('The connection was lost as this was sent. Once Tureen has reconnected, this tab '
                               'shows whether it was received.')
                if not self.engine.stopped:
                    self._find_unanswered()  # attached again already
            elif not sending.cancel.is_cancelled():
                refusal = getattr(sent, 'refusal', None)
                said = refusal is not None and self.works_on is not None and self.works_on.refused(refusal, sent.made is not None)
                self.error = '' if said else sent.error
            if self._comments_unsaved:
                self._comments_unsaved = False
                self._save_comments()
            self._changed()
            return False
        refused = task['status']['state'] == rec.REJECTED
        if not refused:
            self.draft.carries = []  # the run took them
        if not refused and self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; edits made since stay, and are saved
            restoring, self.draft.restoring = self.draft.restoring, True
            self.chat_input.entry.clear_draft()
            self.draft.restoring = restoring
        session = task['contextId']
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            self.title = sent.title or self.title
            # From here on a draft is the session's, kept under its id.
            self.draft.id = self.draft.chat_id = session
            if draft_id != session:
                self.draft.delete(draft_id)
            if self.draft.revision != revision:
                self.draft.dirty = True
            if not self.closing:
                self.timeline.open(self.engine, session)
            # The draft's guardrails and tools went with the send, as the new session's settings: read back from it.
            self.guards.set_session(session)
        self._read_of_next(sent, not refused)
        if refused:
            # Refused: the run consumed the draft, so what was written stays in the entry, saved again as the
            # session's draft; the run that said why is not drawn.
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.')
            self.draft.dirty = True
        else:
            self._stopping = sending.cancel.is_cancelled()
        if self._comments_unsaved or self.rows.comments is not None and self.rows.comments.all:
            self._comments_unsaved = False
            self.draft.dirty = True  # the run consumed the draft, which kept them: saved again
        if self.draft.dirty:
            self.draft.flush()
        if not self.closing:
            self.plan_use.follow(task['id'], getattr(sending, 'expected', None))
            self.timeline.follow(task['id'])
        self._fold_sent(sending, refused)
        if not refused:
            self.project.giving.sent(sending.says)
        self.emit('chat-updated', session, self.title)
        self._changed()
        return False

    def _read_of_next(self, sent, begun):
        """The session as it was read once the message was sent, or refused: the plan it works on, and what its task is now. Where no run has `begun`, that is of the next one."""
        made = getattr(sent, 'made', None)
        if self.works_on is None:
            return
        if begun:
            self.works_on.begun()
        else:
            self.works_on.set_busy(False)  # before it is taken, which a run's end makes past, and before it says why none was made
        if made is not None:
            self.works_on.take(made)

    def _fold_sent(self, sending, refused):
        """Run folds the lower part once the engine has the run (WP-269); not where it refused it, nor one stopped as
        it was sent. Nothing opens it again but the person."""
        if not refused and not sending.cancel.is_cancelled() and not self.closing and not self._shutting_down:
            self.fold()

    def _find_unanswered(self):
        """Whether the engine stored the send whose answer was lost (`chat_view.find_sent`). Stored, the tab goes
        on as if it had been answered; not, the entry keeps the task for Run."""
        lost = self._unanswered
        message = lost.params['message']
        engine = self.engine

        def work():
            try:
                task, title = find_sent(engine, message['contextId'], message['messageId'])
            except Exception:
                return  # read again once attached
            GLib.idle_add(lambda: self._unanswered_read(lost, task, title) and False)
        if not self._submit(work):
            self._unanswered = None

    def _unanswered_read(self, lost, task, title):
        if self._unanswered is not lost or self._disposed:
            return False
        self._unanswered = None
        self.error = ''
        if task is None:
            self.error = _('It was not received. Send it again.')
            self._changed()
            return False
        if self.recipe is not None:
            return self._recipe_sent(SimpleNamespace(cancel=Gio.Cancellable(), says=lost.says), SimpleNamespace(task=task, title=title))
        unchanged = self.chat_input.entry.read_draft() == lost.prompt
        return self._sent(SimpleNamespace(cancel=Gio.Cancellable(), says=lost.says), SimpleNamespace(task=task, title=title),
                          lost.draft_id, self.draft.revision if unchanged else lost.revision)

    def _submit(self, work):
        """Run `work` on a worker; False, and nothing run, once the workers were shut down as the application
        quit."""
        try:
            self.context.services.control.submit(work)
            return True
        except RuntimeError:
            return False

    def _call(self, call, then=None):
        """An engine call on a worker; `then` on the main loop after it, with what it returned and what it raised
        (None if nothing). Whatever it raises is handed back, so no control is left waiting."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            finally:
                if then is not None:
                    GLib.idle_add(lambda: then(result, error) and False)
        try:
            self.context.services.control.submit(work)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            refused = exc
            if then is not None:
                GLib.idle_add(lambda: then(None, refused) and False)

    def _cancel(self, task_id):
        def stopped(_result, error):
            # Refused (it had ended first), the control is free again.
            if not self._disposed and error is not None and self._stopping:
                self._stopping = False
                self._changed()
        self._call(lambda: self.engine.cancel_task({'id': task_id}), stopped)

    def _done(self, error):
        if self._disposed:
            return
        self.error = str(error) if error is not None else ''
        self._changed()

    def pause(self, *args):
        reader = self._newest()
        if reader is None or self._status(reader) != 'running' or self._pausing:
            return
        task_id = reader.task_id
        self._pausing = True
        self._changed()

        def paused(_result, error):
            if self._disposed:
                return
            # Refused, the run had ended or waits already.
            if error is not None:
                self._pausing = False
            self._changed()
        self._call(lambda: self.engine.pause({'taskId': task_id}), paused)

    def carry_on(self):
        """Continue a paused run: its pause answered `resolved`, so it goes on from its log."""
        self.answers.carry_on()

    def stop(self):
        if self.sending is not None:
            # Pressed while it is sent: stopped once the engine has it (`_sent`).
            self.sending.cancel.cancel()
            self._stopping = True
            self._changed()
            return
        reader = self._live()
        if reader is None or self._status(reader) not in ('running', 'waiting', 'paused') or self._stopping:
            return
        task_id = reader.task_id
        self._stopping = True
        self._changed()
        self._cancel(task_id)  # done, the run's events say it stopped

    def steer(self, *args):
        reader, text = self._newest(), self.steer_entry.get_text()
        if reader is None or self._status(reader) != 'running' or not text.strip():
            return
        self.steer_entry.set_text('')

        def sent(error):
            if self._disposed:
                return
            if error is not None and not self.steer_entry.get_text():
                self.steer_entry.set_text(text)  # refused: what was typed is there to send again
            self._done(error)
        self._steer_with(text, sent)

    def _steer_with(self, text, done):
        """A message to the run at work, which it is given between turns; `done(error)` once the engine took it or not."""
        reader, session = self._newest(), self.strategy.chat_id
        self._call(lambda: self.engine.send(steer_params(reader.task_id, session, text)), lambda _result, error: done(error))

    # Answering what a run asks (`answering`).

    @property
    def _answering(self):
        return self.answers.answering

    @property
    def _generations(self):
        return self.answers.generations

    def _may_answer(self, task_id):
        return self.answers.may_answer(task_id)

    def _said(self, words):
        self.error = words

    def _refresh(self):
        if not self._disposed:
            self.timeline.relabel()
            self.rows.plan_moved()
            self._changed()

    # What the timeline shows.

    def _newest(self):
        """The session's newest run's reader, or None; never a compact's between runs."""
        return newest(self.timeline)

    def _live(self):
        """The reader of what is at work: a compact between runs while one is, else the newest run's."""
        return compacting(self.timeline) or self._newest()

    def _status(self, reader):
        fields = reader.root.fields
        if fields.get('truncated'):
            return 'interrupted'
        state = fields.get('state')
        if state in (rd.NEW, rd.WORKING):
            return 'running'
        if state in (rd.WAITING, rd.PENDING):
            return 'paused' if paused(reader) is not None else 'waiting'
        return {rd.FINISHED_STATE: 'complete', rd.CANCELLED: 'stopped'}.get(state, 'failed')

    def _run_changed(self):
        if self._disposed:
            return
        self.compact_undo.read()
        self.rows.runs_changed()
        reader = self._newest()
        live = self._live()
        if live and not self.sending and self._status(live) in ('running', 'waiting', 'paused'):
            self.plan_use.follow(live.task_id)
        state = (live.task_id, self._status(live), len(live.root.children)) if live is not None else None
        changed = state != self._shown_state
        sent = self._newest()
        if sent is not None:
            self.what_is_sent.moved(self.strategy.chat_id, sent.task_id, self._status(sent), run_words.instructions_number(sent),
                                    any(item.kind == rd.STEP for item in _walk(sent.root)))
        if changed:
            before, self._shown_state = self._shown_state, state
            if self.strategy.chat_id is not None and before is not None:
                self.guards.load()  # a role's model chosen for the session is written by the run, as it is answered
            self._pausing = self._pausing and state is not None and state[1] == 'running'
            if state is None or state[1] not in ('running', 'waiting', 'paused'):
                self._stopping = False  # a stop asked holds until the run has ended
            if state is not None and state[1] == 'waiting' and self.timeline.following:
                # A question has come: its card is the stretch's last row, brought into view as going to the end
                # does, which gives way to the person's own moves; a view they moved away from stays.
                self.timeline.go_to_end()
            if state is not None and state[1] in ('complete', 'stopped', 'failed', 'interrupted') and (
                    before is not None and before[1] == 'running'):
                self.emit('chat-updated', self.strategy.chat_id or '', self.title)
        self.answers.moved(reader, changed)
        self.timeline.relabel()
        self.rows.plan_moved()
        self._plan_moved()
        self._count_changes()
        self._changed()

    def _count_changes(self) -> None:
        """How many files the newest run changed, under the button of the Changes panel; nothing for none."""
        if self._disposed:
            return
        reader = self._newest()
        count = self.rows.run_changes.count(reader) if reader is not None else 0
        self.side.set_count('changes', str(count) if count else '')

    # The Plan panel (WP-283).

    def _plan_moved(self):
        """The session's plan read again (`_read_plan`) where the session, its newest run or whether that run is under
        way has changed since it was last read: a session opened, a run learned of, a run ended; then drawn. A
        session with no run read yet has none to read."""
        if self._disposed:
            return
        reader = self._newest()
        session = self.strategy.chat_id
        # An answer to the plan's question (WP-285) is read again too: the session's approval is written before it.
        answers = sum(1 for item in _walk(reader.root) if item.kind == rd.CUSTOM
                      and item.fields.get('name') == ev.PLAN_ANSWERED) if reader is not None else 0
        # And so is a version of the plan document as it is written (WP-331), and of a named diagram (WP-401), the project's too (WP-468).
        version = max((int((item.fields.get('content') or {}).get('version') or 0) for item in _walk(reader.root)
                       if item.fields.get('activityType') == run_words.PLAN_DOCUMENT), default=0) if reader is not None else 0
        drawn = tuple(sorted((item.fields['activityType'], str(item.fields['content'].get('name')), item.fields['content'].get('version') or 0)
                             for item in _walk(reader.root) if item.fields.get('activityType') in (run_words.NAMED_DIAGRAM, run_words.PROJECT_DIAGRAM)
                             and isinstance(item.fields.get('content'), dict))) if reader is not None else ()
        key = (session, reader.task_id, self._status(reader) in UNDER_WAY, answers, version, drawn) \
            if session is not None and reader is not None else None
        if key != self._plan_key:
            self._plan_key = key
            if key is not None:
                self._read_plan(key)
        self._show_plan()
        if version or reader is not None and run_words.plan_of(reader.root.children):
            self._plan_begun()

    def _plan_begun(self):
        """The session has a plan. Where it is its first, written now, the pane opens by itself at it (WP-413): in the tab in
        view, beside the run and never over it, and not where the pane is open, whatever it shows, or was closed by the
        person in this tab."""
        first, self._plan_awaited = self._plan_awaited, False
        window = self.get_root()
        if first and not self.side.open and not self.side.dismissed and window is not None \
                and window.pane_fits(self.side, 'plan'):
            self.side.show_panel('plan')

    def session_noticed(self):
        """The engine said the tab's session changed (`WindowLink`): its plan document is read again, which the person may
        have cleared or restored (WP-418) here or in another window (WP-322b), with no run to say so. One call a notice: after a read under
        way, not beside it."""
        if self._disposed or self.recipe is not None:
            return
        if self.what_is_sent.previewing:
            self.what_is_sent.again()  # its settings, or its project, may be what changed
        if self._plan_key is None:
            return
        if self._plan_reading:
            self._plan_noticed = True
        else:
            self._read_plan(self._plan_key, document_alone=True)

    def _diagrams_noticed(self, notice: dict):
        """Diagrams of a project were drawn or removed, by any session or the person (WP-468): what the session's plan shows of them is read again, where it names one of them."""
        names = (self._plan_read[1] or {}).get('names') or {}
        shown = {name for each in names.values() for name, found in each.items() if found is None or found.of_project}
        if self._disposed or self._plan_key is None or notice['projectId'] not in (None, self.project.project_id):
            return
        if shown & set(notice['names']) or shown and notice['projectId'] is None:
            self.session_noticed()
        if self.rows.plan_window is not None:
            self.rows.plan_window.renew_names()

    def _read_plan(self, key, document_alone=False):
        """`sessions/plan` for the session of `key`, its plan document (`document`) and its named diagrams (`diagrams`), on a
        worker; its answer kept with `key` and drawn, unless another
        read was asked since or the tab holds another session. With `document_alone` the document's call alone, its answer
        put over the one kept. A failure leaves the page as it was, and so does a session that is gone."""
        if self.recipe is not None:
            return
        self._plan_asked += 1
        self._plan_reading = True
        asked, engine, project = self._plan_asked, self.engine, self.project.project_id
        last = self._plan_read[1] if document_alone and isinstance(self._plan_read[1], dict) else {}

        def read(result, error):
            if asked != self._plan_asked:
                return
            self._plan_reading = False
            noticed, self._plan_noticed = self._plan_noticed, False
            if self._disposed or key[0] != self.strategy.chat_id:
                return
            if error is not None or not isinstance(result, dict):
                log.warning('The plan of session %s could not be read: %s', key[0], error)
            elif not document_alone:
                if self._plan_awaited is None:
                    self._plan_awaited = not (result.get('plan') or result['versions'] or result.get('approval'))
                self._plan_read = (key, result)
                self._show_plan()
            elif result['versions'] and self._plan_read[0] is not None and self._plan_read[0][0] == key[0]:
                # No version at all: there never was a document, or the session is gone, whose tab stays as it is.
                self._plan_read = (self._plan_read[0], {**self._plan_read[1], **result})
                self._show_plan()
            if noticed:
                self.session_noticed()

        def asks():
            found = {} if document_alone else engine.session_plan({'contextId': key[0]})
            read = engine.session_plan_document({'contextId': key[0]})
            versions = read.get('versions') or []
            stands = next((row for row in versions if not row.get('superseded')), None)
            plan = {**last, **found}
            names = {'document': named_diagrams.read(engine, key[0], (read.get('document') or {}).get('text'), project_id=project),
                     'approved': named_diagrams.read(engine, key[0], plan.get('text'),
                                                     (plan.get('approval') or {}).get('diagrams'), project)}
            return {**found, 'names': names, 'document': read.get('document'), 'versions': versions,
                    'cleared': stands is not None and not stands.get('size'), 'clearedBy': read.get('clearedBy'),
                    'diagrams': engine.session_diagrams({'contextId': key[0]}).get('diagrams') or []}
        self._call(asks, read)

    def _clear_plan(self):
        """Clear Plan (WP-322b), once the person said yes: the session's plan document cleared by the engine, whose notice
        of the session's change draws the page again (`session_noticed`); a refusal is said in a toast."""
        session, engine = self.strategy.chat_id, self.engine
        if session is None or self.recipe is not None:
            return
        self.plan_page.clear.set_sensitive(False)  # one press

        def done(_result, error):
            if self._disposed:
                return
            self.plan_page.clear.set_sensitive(True)
            if error is not None:
                log.warning('The plan of session %s was not cleared: %s', session, error)
                feedback.toast(self, _('The plan was not cleared: {0}').format(error))
        self._call(lambda: engine.clear_plan_document({'contextId': session}), done)

    def _make_project_plan(self):
        """Make Project Plan (WP-470): the session's own plan copied to the project it is in, which its later runs then work on; the notices of the plans and of the session draw the panel again."""
        session = self.strategy.chat_id
        if session is not None and self.recipe is None:
            self._present(MakeProjectPlan(self.engine, self._call, session))

    def _plan_again(self):
        """Plan Again (WP-285): the session's approval of its plan taken away (`sessions/update`'s `planAgain`), so
        that its next run plans first; then the plan read again. A failure is said on the panel."""
        session = self.strategy.chat_id
        if session is None or self.recipe is not None:
            return
        engine = self.engine

        def done(_result, error):
            if self._disposed:
                return
            if error is not None:
                log.warning('Plan Again failed for session %s: %s', session, error)
            self.plan_page.say(str(error) if error is not None else '')
            if self._plan_key is not None:
                self._read_plan(self._plan_key)
        self.guards.queue(lambda: engine.update_session({'contextId': session, 'planAgain': True}), done)

    def _show_plan(self):
        """The Plan panel and the count on its button. While the newest run is under way: the plan its first agent wrote, cleared or
        not, else the session's plan of an earlier run as `sessions/plan` gave it; and its sub-agents' as the run's
        events give them. With none under way: the newest answer of `sessions/plan` asked since; until it comes, as
        it was drawn from the run. A draft with no session has none."""
        if self._disposed or self.recipe is not None:
            return
        key, found = self._plan_read
        reader = self._newest() if self._plan_key is not None else None
        if self._plan_key is not None and key == self._plan_key and not self._plan_key[2]:
            self.plan_page.show(found.get('plan'), not found.get('current'),
                                [(agent.get('id'), agent.get('name'), agent.get('state'), agent.get('plan'))
                                 for agent in found.get('agents') or () if isinstance(agent, dict)])
        elif reader is not None:
            own = run_words.plan_of(reader.root.children, cleared=True)
            earlier = own is None and key is not None and key[0] == self._plan_key[0] \
                and found.get('taskId') not in (None, reader.task_id)
            self.plan_page.show(found.get('plan') if earlier else own, earlier,
                                [(agent.id, agent.name, agent.state, run_words.plan_of(agent.items, agent.id))
                                 for agent in run_words.agents(reader.root)])
        else:
            self.plan_page.show(None)
        # The newest run ended with its plan's steps left (WP-286): its words, under the count.
        self.plan_page.show_ended(run_words.plan_ended_words(reader.root) if reader is not None else '')
        read = found if isinstance(found, dict) and self._plan_key is not None and key is not None \
            and key[0] == self._plan_key[0] else {}
        self.plan_page.show_document(read.get('document'), read.get('approval'), read.get('text'),
                                     self.guards.plan_first.row.get_active(), bool(read.get('cleared')),
                                     reader is not None and self._status(self._live()) in UNDER_WAY, read.get('names'),
                                     read.get('versions') or (), read.get('clearedBy'))
        self.plan_page.show_diagrams(read.get('diagrams'))
        self.side.set_count('plan', self.plan_page.count())

    def _loaded(self):
        self.loading = False
        self._run_changed()
        reader = self._newest()
        record = (reader.root.fields.get('request') or {}) if reader is not None else {}
        target = record.get('target') or {}
        if target.get('model') and not self._draft_target and not self.draft.dirty:
            restoring, self.draft.restoring = self.draft.restoring, True
            self.picker.select({'host_id': target.get('hostId'), 'model': target.get('model')})
            self.draft.restoring = restoring
        self._model_read()
        if self._found:
            uid, self._found = self._found, None
            self.show_message(uid)
        self._changed()

    # Compact (WP-337).

    @staticmethod
    def _compacts_told(reader):
        """How many compacts asked for the run's log has told of: made, or not made and why."""
        return sum(1 for item in _walk(reader.root) if item.kind == rd.CUSTOM and (
            item.fields.get('name') == ev.COMPACT and not (item.fields.get('value') or {}).get('auto')
            or run_words.asked_for(item.fields)))

    def _compact_refused(self, reader, waiting, between):
        """Why the session cannot be compacted now, in words, '' where there is nothing to say; None where it can. A
        session with no run begun holds no message; a run of fixed steps asks no model and takes none."""
        if between:
            return _('This session is being compacted already.')
        if waiting:
            return _('A run of this session waits for an answer. Answer it or stop it first, then compact.')
        if reader is None or not reader.root.children or self.strategy.chat_id is None or self._compact_asking \
                or self._status(reader) == 'running' and not self._steers(reader):
            return ''
        return None

    def compact(self, *_args):
        """Compact…: what it would do, read from the engine, then the dialog."""
        session, engine = self.strategy.chat_id, self.engine
        if session is None or self._compact_asking or self.closing:
            return
        self._compact_asking = True
        self._changed()

        def looked(result, error):
            self._compact_asking = False
            if self._disposed or self.closing:
                return
            if error is not None:
                self._not_compacted(error)
            else:
                self._present(CompactDialog(result['state'], result.get('figures') or {}, self._compact_with,
                                            writer=result.get('writer'), rebuild=result.get('rebuild')))
            self._changed()
        self._call(lambda: compact_looked(engine, session), looked)

    def _compact_with(self, words, rebuild=False, agreed=None):
        """The session compacted with the person's `words`, or with `rebuild` from its full history: a run of its
        own followed, or the run at work asked. `agreed`, the models they said yes to for it."""
        session, engine, reader = self.strategy.chat_id, self.engine, self._newest()
        told = (reader.task_id, self._compacts_told(reader)) if reader is not None else None
        self._compact_asking = True
        self._changed()

        def done(result, error):
            self._compact_asking = False
            if self.closing or self._disposed:
                if error is None and result['state'] == 'started' and not self._discard_on_close:
                    self._cancel(result['taskId'])  # closed while it was asked: stopped, as a run sent then is
                return
            if isinstance(error, ProjectModelsError):
                self._compact_asking = True  # until they have answered
                self.project.giving.ask_models(SimpleNamespace(asked=error, error=''), None, refused,
                                               lambda models: self._compact_with(words, rebuild, models))
            elif error is not None:
                self._not_compacted(error)
            elif result['state'] == 'started':
                self.plan_use.follow(result['taskId'])
                self.timeline.follow(result['taskId'])
            elif result['state'] == 'waits':
                self._compact_waits = told
                feedback.toast(self, _('Compact waits for the run’s next request.'))
            else:
                feedback.toast(self, _('There is too little earlier work to compact.'))
            self._changed()

        def refused():  # the person said no, or the tab is closing
            self._compact_asking = False
            if not self._disposed:
                self._changed()
        params = {'contextId': session, **({'keepWords': words} if words else {}),
                  **({'rebuild': True} if rebuild else {}),
                  **({project_models.AGREED: project_models.answer(agreed)} if agreed else {})}
        self._call(lambda: engine.compact_session(params), done)

    def _may_undo(self):
        """Whether the engine could be asked now to undo the session's last compact: when Compact… could be pressed."""
        reader = None if self.loading else self._newest()
        status = self._status(reader) if reader is not None else None
        return (self.recipe is None and self._compact_refused(
                    reader, status in ('waiting', 'paused'), compacting(self.timeline) is not None) is None
                and self.sending is None and self._unanswered is None and not self.loading and not self.closing
                and not self._shutting_down and not self._disposed and not self.engine.stopped)

    def run_noticed(self, task_id):
        """The engine said a run of the tab's session moved (`WindowLink`)."""
        self.compact_undo.noticed(task_id)

    def runs_moved(self):
        """Runs moved, of any session, or a session changed (`WindowLink`, once for a burst of notices)."""
        if not self._disposed:
            self.workers.moved()

    def _not_compacted(self, error):
        log.warning('The session %s was not compacted: %s', self.strategy.chat_id, error)
        feedback.toast(self, _('The session was not compacted: {0}').format(error))

    # Recipes.

    def _steers(self, reader):
        """Whether a run takes a message while it works: an agent's, or a prompt recipe's; not fixed steps'."""
        record = (reader.root.fields.get('request') or {}) if reader is not None else {}
        if record.get('kind') != RECIPE and (self.recipe is None or record):
            return True
        document = record.get('document')
        if not isinstance(document, dict):
            document = (self.recipe or {}).get('document')
        return isinstance(document, dict) and 'prompt' in document

    def _run_calls(self, reader):
        """The calls of a run a recipe's steps are saved from (`agent.saving.Call`): each that ended `ok`, in order;
        a subagent's, the engine's own and the loop's own (the plan, the tools of sub-agents and of skills, a search for a tool, a skill written) are not
        steps."""
        from ..agent.saving import Call, made_by, takes_role
        calls = []
        for item in _walk(reader.root):
            fields = item.fields
            if (item.kind != rd.TOOL_CALL or fields.get('owner') or fields.get('origin') == ev.ENGINE
                    or fields.get('ending') != ev.ENDED_OK or not fields.get('name')
                    or fields['name'] in (*presets.LOOP_TOOLS, *presets.SKILL_TOOLS, *presets.FINDING_TOOLS)):
                continue
            ours = _ours(fields)
            made, stored = made_by(ours)
            tool = self.context.directory.tool(fields['name']) or {}
            calls.append(Call(fields['name'], tool.get('title') or fields['name'], _arguments(fields), made, stored,
                              takes_role(tool.get('inputSchema'))))
        return calls

    @staticmethod
    def _wrote_skill(reader):
        """Whether the run's first agent installed a skill it wrote, which is no step of a recipe."""
        return any(item.kind == rd.TOOL_CALL and not item.fields.get('owner') and item.fields.get('ending') == ev.ENDED_OK
                   and item.fields.get('name') == presets.CREATE_SKILL for item in _walk(reader.root))

    @staticmethod
    def _skills_loaded(reader):
        """The names of the skills a run's first agent had loaded, by its model or by Tureen, each once in the order
        they came: what a recipe of the session's task is offered (WP-303)."""
        from ..agent.recipe import MOST_SKILLS
        found = {}
        for item in _walk(reader.root) if reader is not None else ():
            fields = item.fields
            if fields.get('owner'):
                continue
            if item.kind == rd.CUSTOM and fields.get('name') == ev.SKILLS_GIVEN:
                value = fields.get('value')
                given = value.get('given') if isinstance(value, dict) else None
                found.update(dict.fromkeys(given if isinstance(given, list) else ()))
            elif item.kind == rd.TOOL_CALL and fields.get('name') == presets.SKILL_TOOLS[0] \
                    and fields.get('ending') == ev.ENDED_OK:
                found[(_ours(fields).get('facts') or {}).get('skill')] = None
        return [name for name in found if skill_choice.usable_name(name)][:MOST_SKILLS]

    @staticmethod
    def _filled(reader):
        """Whether a run's calls were filled from a recipe's steps (its request a steps recipe's, or a call marked
        filled): their arguments are what the steps put in, not what a model wrote, and are not saved as steps."""
        record = reader.root.fields.get('request') or {}
        document = record.get('document')
        if record.get('kind') == RECIPE and not (isinstance(document, dict) and 'prompt' in document):
            return True
        return any(item.kind == rd.TOOL_CALL and _ours(item.fields).get('filled') for item in _walk(reader.root))

    def _run_in_folder(self, reader):
        """Whether the newest run worked in a folder, as its request says (its `folder`, a recipe's run's too, or
        the preset `agent` an old record names); with no run, whether a run would now."""
        if reader is None:
            return self.works_in_folders()
        record = reader.root.fields.get('request') or {}
        return presets.works_in_folders(record) or record.get('preset') == presets.AGENT

    def _steps_of(self, reader, ended):
        """(why the newest run cannot be saved as steps, or None; its calls), read once for each ended run: one that
        worked in a folder never is, whatever folder is chosen since."""
        if self._run_in_folder(reader):
            return (_('A run that worked in a folder is not saved as steps: a recipe’s fixed steps write no file and '
                      'run no command. Save Task as Recipe saves its task instead.'), [])
        if reader is None or not ended:
            return _('Only a finished run with a call that succeeded can be saved as steps.'), []
        if self._saved_calls[0] != reader.task_id:
            if self._filled(reader):
                found = (_('A recipe’s fixed steps ran here: their arguments were filled in, so this run cannot be '
                           'saved as steps again.'), [])
            else:
                calls = self._run_calls(reader)
                found = (None if calls else _('Only a finished run with a call that succeeded can be saved as '
                                              'steps.'), calls)
            self._saved_calls = (reader.task_id, found)
        return self._saved_calls[1]

    def _savable(self, reader, status, sending):
        """Save Run as Recipe for a finished run with a call that succeeded, not filled from a recipe's steps, else
        insensitive and saying why; Save Task as Recipe for a task written."""
        ended = status in ('complete', 'stopped', 'failed', 'interrupted') and not sending and not self.loading
        why, _calls = self._steps_of(reader, ended)
        self.save_run_button.set_sensitive(why is None)
        self.save_run_button.set_tooltip_text(why)
        self.save_task_button.set_sensitive(not self.loading and bool(self.chat_input.entry.read_draft().strip()))

    def save_run(self, *args):
        """The newest run's calls, saved as a recipe's steps once the person has named it."""
        reader = self._newest()
        ended = reader is not None and not self.loading and self._status(reader) in (
            'complete', 'stopped', 'failed', 'interrupted')
        why, calls = self._steps_of(reader, ended)
        if why is not None:
            return None
        from .recipe_dialogs import SaveDialog
        return self._present(SaveDialog(self.engine, self.context.directory, self._call, self._recipe_saved,
                                        name=self.title if self.strategy.chat_id else '', steps=calls,
                                        leaves=self._wrote_skill(reader)))

    def save_task(self, *args):
        """The task, saved as a prompt recipe with the tools switched on and the session's own settings and allowed
        models; its roles saved unbound. With a file tool on, a recipe that works in a folder, its folders not saved;
        no preset; the skills the newest run had loaded named (`_skills_loaded`)."""
        prompt = self.chat_input.entry.read_draft()
        if not prompt.strip() or self.loading:
            return None
        from .recipe_dialogs import SaveDialog
        own = self.guards.values()
        # The loop's own tools, the plan and the tools of sub-agents, are an agent's run's, never a recipe's
        # (`presets.AGENTS`); nor is the search a model's host runs where it is on by the default alone, which no recipe
        # has (WP-379). That the skill the agent writes is left out is said where the session names its tools alone.
        offered = self._offered()
        tools = [name for name in offered if name not in presets.LOOP_TOOLS
                 and (name != presets.SEARCH or self._tools is not None)]
        # The asking choices alone, which the dialog shows: the longest reply is the session's, not the recipe's.
        asking = {key: value for key, value in (own.get('overrides') or {}).items() if key in ASKING}
        data = {'prompt': prompt, 'system': self._system, 'tools': tools,
                'settings': asking, 'allowed': own.get('allowedModels'),
                'roles': list(own.get('roles') or ()), 'skills': self._skills_loaded(self._newest())}
        return self._present(SaveDialog(self.engine, self.titled, self._call, self._recipe_saved,
                                        name=self.title if self.strategy.chat_id else '', prompt=data,
                                        leaves=self._tools is not None and presets.CREATE_SKILL in offered))

    def _present(self, dialog):
        """A dialog of the tab's shown, one that saves or one skill's, and forgotten once it closes."""
        self.save_dialog = dialog
        dialog.connect('closed', lambda closed: setattr(self, 'save_dialog', None)
                       if self.save_dialog is closed else None)
        dialog.present(self.get_root())
        return dialog

    def _recipe_saved(self, recipe):
        window = self.get_root()
        if hasattr(window, 'say'):
            window.say(_('Recipe saved'))

    def _recipe_target(self):
        if self.form is None or 'prompt' not in self.form.document:
            return None
        binding = ((self.form.document.get('roles') or {}).get(ORCHESTRATOR)
                   or self.form.bindings().get(ORCHESTRATOR)
                   or next((role.get('applies') for role in self.form.roles or () if role['name'] == ORCHESTRATOR), None))
        if binding:
            return self.context.directory.host(binding['hostId']), binding['model']
        return None

    def _start_recipe(self):
        """Run the recipe with the form's values, once it is read again and is still what the form shows: its files
        sent with the run, a role's model chosen here written as the session's own. The session's tools are its
        own (for a new session, those its switches name, else the default): a recipe's only narrow them."""
        reader = self._newest()
        busy = reader is not None and self._status(reader) in ('running', 'waiting', 'paused')
        if (self.closing or self.loading or self.sending is not None or busy or self._unanswered is not None
                or not self._ready()):
            return
        from ..agent.recipe import RecipeError
        try:
            values, files = self.form.values()
        except RecipeError:
            return  # said on the form
        bindings, picked = self.form.bindings(), dict(self.form.picked)
        session, engine, recipe_id = self.strategy.chat_id, self.engine, self.recipe['id']
        shown, document = self.recipe.get('updatedAt'), self.recipe.get('document')
        # The folders of a recipe that works in one, as the picker has them now: the run's alone, kept nowhere else.
        folder = self._folder if self.works_in_folders() else None
        allowed = (self._allowed_granted() or None) if self.works_in_folders() else None
        context = session or str(uuid.uuid4())
        carried = None
        if session is None:
            carried = {}
            named = self.tool_names()
            if named is not None:
                carried['request'] = {'kind': 'agent', 'tools': named}
            chosen = {name: binding for name, binding in bindings.items() if binding}
            if chosen:
                carried['roles'] = chosen
        project = self.project.begins()
        says = Says(None, None, roles_of(picked) or None, roles=picked)
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable(), expected=self._recipe_target(), says=says, bound={
            name for name, binding in bindings.items() if binding} if session is None else set())
        self.error = ''
        self.form.say('')
        self._changed()
        forms_own = set(self._roles_set)

        def work():
            sent = SimpleNamespace(task=None, error='', title=None, params=None, unanswered=None, changed=None,
                                   set=set(), cleared=set(), asked=None)
            try:
                found = engine.get_recipe({'id': recipe_id})
                if found is None or found.get('updatedAt') != shown or found.get('document') != document:
                    # Changed since the form was drawn, or gone: shown again, never run unseen.
                    sent.changed = (found, engine.check_recipe({'document': found['document']})
                                    if found is not None else None)
                    return
                if session:
                    if engine.get_session({'contextId': session}) is None:
                        raise ValueError(_('Conversation no longer exists.'))
                    for name, binding in bindings.items():
                        if binding:
                            engine.set_role({'name': name, **binding, 'contextId': session})
                            sent.set.add(name)
                        elif name in forms_own:
                            engine.clear_role({'name': name, 'contextId': session})
                            sent.cleared.add(name)
                parts = [self._file_part(name, path) for name, path in files]
                if sending.cancel.is_cancelled():
                    return
                sent.params = recipe_params(recipe_id, values=values, files=parts, context_id=context,
                                            session_settings=carried or None, folder=folder, allowed_folders=allowed,
                                            project_id=project)
                sent.task = engine.send(says.of(sent.params))
                made = engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                if sent.task is None and sent.params is not None and isinstance(exc, (ConnectionClosed, TimeoutError)):
                    sent.unanswered = sent.params
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._recipe_sent, sending, sent)
        if not self._submit(work):
            self.sending = None
            self._changed()

    def _file_part(self, variable, path):
        """A file a variable names, read and sent with the run: in the message when it is small, else stored first.
        RecipeError naming the variable for one that cannot be read or is too large."""
        from ..agent.recipe import RecipeError
        from ..engine.artifacts import write_whole
        from ..sent_files import MOST_BYTES, RAW_BYTES, media_of, size_words
        name, field = GLib.path_get_basename(path), f'variables.{variable}'
        try:
            with open(path, 'rb') as stream:
                data = stream.read(MOST_BYTES + 1)
        except OSError as exc:
            raise RecipeError(field, _('{field}: the file {0} could not be read: {1}').format(
                name, exc.strerror or exc, field=field)) from None
        if len(data) > MOST_BYTES:
            raise RecipeError(field, _('{field}: {0} is larger than {1}, the most a file sent to Tureen may '
                                       'hold.').format(name, size_words(MOST_BYTES), field=field))
        media = media_of(path, data)
        if len(data) <= RAW_BYTES:
            return rec.raw_part(data, media, name)
        return rec.url_part(write_whole(self.engine, data, media)['url'], media, name)

    def _form_tools(self):
        """The form told the session's tools once they are read: what a run would be offered."""
        if self.form is not None and not self.form.closed and not self.tools_unread() and not self.loading:
            self.form.set_session_tools(self._offered())

    def _show_recipe(self, recipe, checked):
        """The recipe drawn again on a new form, as it is stored now; the values written are not kept."""
        from .recipe_form import RecipeForm
        old, was = self.form, self.works_in_folders()
        old.close()
        self.recipe = recipe
        self.title = recipe['name']
        self.form = RecipeForm(self.engine, self.titled, self._call, recipe, checked,
                               changed=self._changed, look=self.host_look)
        self.form_box.remove(old)
        self.form_box.prepend(self.form)
        if self.works_in_folders() != was:
            # Made to work in a folder, or no longer: the default with the file tools or without, and its folder
            # picker or none.
            self._read_default()
            self._read_folders()
        self._form_tools()

    def _recipe_sent(self, sending, sent):
        if getattr(sent, 'asked', None) is not None and not self._disposed and not sending.cancel.is_cancelled():
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, sending.says, partial(self._recipe_sent, sending, sent))
            return False
        if self.sending is sending:
            self.sending = None
        task = sent.task
        if task is not None and (self.closing or self._shutting_down or sending.cancel.is_cancelled()) and \
                task['status']['state'] not in rec.TERMINAL:
            self._cancel(task['id'])
        if self._disposed:
            return False
        self._roles_set |= getattr(sent, 'set', set()) | (getattr(sending, 'bound', set()) if task is not None else set())
        self._roles_set -= getattr(sent, 'cleared', set())
        if getattr(sent, 'changed', None) is not None:
            found, checked = sent.changed
            if found is None:
                self.form.say(_('This recipe no longer exists.'))
            else:
                self._show_recipe(found, checked)
                self.form.say(_('This recipe changed since it was shown. It is shown again as it is now: check it '
                                'and run it again.'))
            self._changed()
            return False
        if task is None:
            self._stopping = False
            if sent.unanswered is not None:
                self._unanswered = SimpleNamespace(params=sent.unanswered, says=sending.says)
                self.form.say(_('The connection was lost as this was sent. Once Tureen has reconnected, this tab '
                                'shows whether it was received.'))
                if not self.engine.stopped:
                    self._find_unanswered()
            elif not sending.cancel.is_cancelled():
                self.form.refused(sent.error)
            self._changed()
            return False
        session = task['contextId']
        if self.form is not None:
            self.form.sent(sending.says.roles)
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            if not self.closing:
                self.timeline.open(self.engine, session)
        refused = task['status']['state'] == rec.REJECTED
        if refused:
            # Refused as it started: said at the form, the values kept, the variable it names marked.
            said = task['status'].get('message') or {}
            self.form.refused(''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.'))
        else:
            self._stopping = sending.cancel.is_cancelled()
        if not self.closing:
            self.plan_use.follow(task['id'], getattr(sending, 'expected', None))
            self.timeline.follow(task['id'])
        self._fold_sent(sending, refused)
        self.emit('chat-updated', session, self.title)
        self._changed()
        return False

    # A step opened as a session of its own.

    def _opener(self, name, arguments, ours, row_id=None):
        """(the button's words, what it does) for a call whose request can be opened in a tab of its own: a
        `generate_text` as a chat, a `decide` as a decision, a `generate_image` as an image; None for any other. A
        handle in its text is replaced by what the call was given for it (`_open_call`); `row_id`, its row."""
        prompt = arguments.get('prompt') if isinstance(arguments.get('prompt'), str) else None
        host_id = ours.get('host') if isinstance(ours.get('host'), str) else None
        model = ours.get('model') if isinstance(ours.get('model'), str) else None
        target = dict(host_id=host_id, model=model) if host_id and model else None
        # A recipe's step was filled before it was written: no handle in its text was replaced.
        filled = ours.get('filled') is True
        if name == 'generate_text' and prompt:
            settings = dict(host_id=host_id, model=model) if target else {}
            return _('Open as Chat'), lambda: self._open_call(
                'chat', prompt, lambda text: dict(text=text, settings=settings), row_id, filled)
        if name == 'decide' and isinstance(arguments.get('state'), str) and isinstance(arguments.get('questions'), dict):
            try:
                questions_from_decide(arguments['questions'])
            except (KeyError, TypeError, AttributeError):
                return None

            def decision(given):
                settings = dict(questions=questions_from_decide(given['questions']), state_mode='text',
                                **({'target': target} if target else {}))
                return dict(text=given['state'], settings=settings)
            asked = {key: arguments[key] for key in ('state', 'questions')}
            return _('Open as Decision'), lambda: self._open_call('decision', asked, decision, row_id, filled)
        if name == 'generate_image' and prompt:
            given = arguments.get('options') if isinstance(arguments.get('options'), dict) else {}
            # Only settings of the image tab's, each a plain value: a bool is no count, nor any other setting.
            options = {key: value for key, value in given.items() if key in IMAGE_OPTIONS
                       and isinstance(value, (str, int, float)) and not isinstance(value, bool)}
            if isinstance(arguments.get('aspect_ratio'), str):
                options['aspect_ratio'] = arguments['aspect_ratio']
            count = arguments.get('count')
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                options['n'] = count
            settings = dict(options=options, **({'target': target} if target else {}))
            return _('Open as Image'), lambda: self._open_call(
                'image', prompt, lambda text: dict(text=text, settings=settings), row_id, filled)
        return None

    def _open_call(self, mode, asked, values, row_id, filled):
        """Open a tab of `mode` on what a call asked: `values(asked)` is its draft. Where the text of `asked` names
        handles, what they stand for is read first on a worker, for `PUT_IN_SECONDS` at most, the row's button off
        meanwhile; one that cannot be put in stays as it was written, and a toast names it."""
        if row_id in self._openings:
            return None
        named = Counter([] if filled else _handles_in(asked))
        if not named:
            return self._open_draft(mode, values(asked if filled else _put_in(asked, {})))

        def finish():
            self._openings.pop(row_id, None)
            self.rows.opening.discard(row_id)
            self.timeline.relabel()
            if self._shutting_down:
                return
            texts = dict(opening.texts)
            try:
                tab = self._open_draft(mode, values(_put_in(asked, texts)))
            except Exception:  # what a model asked that the new tab cannot hold: nothing opened, and nothing raised
                log.exception('A step could not be opened as a session of its own')
                return
            missing = list(dict.fromkeys(handle for handle, path in named if (handle, path) not in texts))
            if tab is not None and missing:
                feedback.toast(self, ngettext(
                    '{0} could not be put in. The tab holds its name as the agent wrote it.',
                    '{0} could not be put in. The tab holds their names as the agent wrote them.',
                    len(missing)).format(', '.join(missing)))
        opening = self._openings[row_id] = _Opening(named, finish)

        def late():
            opening.timer = 0
            self._end_opening(opening)
            return False
        opening.timer = GLib.timeout_add(round(PUT_IN_SECONDS * 1000), late)
        self.rows.opening.add(row_id)
        self.timeline.relabel()
        self._read_openings()
        return None

    def _read_openings(self):
        """Read what the calls being opened name, once the timeline holds the results that gave it: at once, or,
        while older runs are still being read, when the last of them is in."""
        waiting = [opening for opening in self._openings.values() if not opening.reading]
        held = _held(self.timeline.session) if waiting else {}
        for opening in waiting:
            if not self.timeline.complete and any(handle not in held for handle, _path in opening.named):
                continue
            opening.reading = True

            def work(opening=opening):
                try:
                    opening.read(self.engine, held)
                finally:
                    GLib.idle_add(lambda: self._end_opening(opening) and False)
            if not self._submit(work):
                self._end_opening(opening)

    def _end_opening(self, opening):
        """The tab of a call being opened, with what was read by now; once, and not of a tab closed meanwhile."""
        if not opening.ended:
            opening.end()
            opening.finish()

    def _open_draft(self, mode, values):
        """A new tab of `mode` holding a draft made of what a call asked: nothing is sent, and no run is written."""
        window = self.get_root()
        if window is None or not hasattr(window, '_add_tab'):
            return None
        draft = dict(values, images=[], id=str(uuid.uuid4()), mode=mode, revision=0, project_id=self.project.carried())
        if mode == 'chat':
            from .chat_view import ChatTab
            tab = ChatTab(self.context, self.engine, draft=draft)
        elif mode == 'decision':
            from .decision_view import DecisionTab
            tab = DecisionTab(self.context, self.engine, draft=draft)
        else:
            from .image_view import ImageTab
            tab = ImageTab(self.context, self.engine, draft=draft)
        return window._add_tab(tab)

    # The controls.

    def _changed(self):
        if self._disposed:
            return
        self._form_tools()
        if self.form is not None:
            self.plan_bar.select(*(self._recipe_target() or (None, None)))
            if host_search.NAME in (self.form.document.get('tools') or ()) and self.form.tools.rows:
                self.form.tools.rows[0].set_subtitle(host_search.plan_notice() if self.plan_bar.get_visible() else '')
        else:
            search = self.switches.switches.get(host_search.NAME)
            if search is not None:
                plan = self.plan_bar.get_visible()
                notice = host_search.listing(plan)['description']
                search.set_subtitle(notice if plan else '')
                search.set_tooltip_text(notice)
                search.set_sensitive(not plan or bool(self.picker.input.get_selected_model()
                                                      and self.picker.capabilities().web_search))
        self.plan_use.check()
        reader = None if self.loading else self._newest()
        status = self._status(reader) if reader is not None else None
        sending = self.sending is not None
        running, waiting = status == 'running', status in ('waiting', 'paused')
        between = not self.loading and compacting(self.timeline) is not None  # a compact between runs is at work
        busy = running or waiting or between
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))
        editing = not self.loading and not self.closing
        self.editor.set_sensitive(editing)
        for panel in (self.plan_switches, self.memory_panel, self.tools_panel, self.skills_panel,
                      *self.session_panels.values()):
            panel.set_sensitive(editing)
        reading = self._tools_reading or self._default_reading
        self.picker.set_sensitive(not sending and not self._tools_reading)
        self.folders.set_visible(self.recipe is None or self.works_in_folders())
        # A session's folders are its runs': shown, not changed, while one is sent or under way; chosen again between.
        self.folders.set_read_only(sending or busy)
        self.folders.set_note(self.folder_words())
        if self.works_on is not None:
            self.works_on.set_busy(sending or busy or self._unanswered is not None)
        # Not asked while the session is being made: the engine may have it before the tab knows it for its own.
        making = self.strategy.chat_id is None and (sending or self._unanswered is not None)
        self.workers.tell(self._folder if self.works_in_folders() and not making else None, self.strategy.chat_id)
        if self.recipe is None:
            self.show_tools_button.set_visible(self._tools_named())
            self.grant_button.set_visible(self._of_project(self._folder) and self.folders.loaded
                                          and self.folders.holder(self._folder) is None
                                          and self._folders_stand.get(self._folder) != 'gone')
            self.grant_button.set_sensitive(not self.folders.busy)
            self.save_defaults_button.set_sensitive(self.default_part() is not None)
        if self.folder_notes is not None:
            self.folder_notes.tell(skill_choice.is_on(self._memory), sending or busy)
        for listed in (self.tools_list, self.tool_groups, self.agents_list):
            listed.set_sensitive(not sending and not self.tools_unread())
        self._count_tools()
        self.line_label.set_text(self.line_words())
        self.run_button.set_sensitive(editing and not sending and not busy and not reading
                                      and self._unanswered is None and not self.project.giving.taking and self._ready())
        # Stop in Run's place while a run is sent or under way.
        self.stop_button.set_visible(sending or busy)
        self.run_button.set_visible(not self.stop_button.get_visible())
        self.stop_button.set_sensitive(not self._stopping)
        self.discard_button.set_sensitive(not sending)
        if self.recipe is None:
            self._savable(reader, status, sending)
            why = self._compact_refused(reader, waiting, between)
            self.compact_button.set_sensitive(why is None and not sending and editing)
            self.compact_button.set_tooltip_text(why or None)
        self.run_diagram_button.set_visible(self.rows.diagram_run() is not None)
        can, left = self.rows.reverting.run_state(reader)
        self.revert_all_button.set_visible(bool(left))
        self.revert_all_button.set_sensitive(can and not sending)
        self.revert_all_button.set_tooltip_text(self.rows.reverting.why_not())
        self.steer_box.set_visible(running and self._steers(reader))
        self.steer_box.set_sensitive(not self._stopping)
        self.controls.set_visible(running or status == 'paused')
        self.pause_button.set_visible(running)
        self.pause_button.set_sensitive(not self._pausing and not self._stopping)
        self.continue_button.set_visible(status == 'paused')
        self.continue_button.set_sensitive(reader is not None and self._may_answer(reader.task_id))
        words = {'paused': _('Paused'), 'waiting': _('Waiting for an answer'), 'stopped': _('Stopped'),
                 'complete': _('Complete'), 'failed': _('Failed'), 'interrupted': _('Interrupted')}
        text = _('Starting…') if sending else words.get(status or '', '')
        if running:
            text = self.queued.now() or _('Working…')
            if self._pausing:
                text = _('Pausing after this turn…')
            if self._compact_waits == (reader.task_id, self._compacts_told(reader)):
                text += '\n' + _('Compact waits for the next request…')
        if self._stopping and busy:
            text = _('Stopping…')
        elif between:
            text = self.queued.now() or _('Compacting…')
        elif reader is not None and not sending and not running:
            # A run that ended before anything was drawn to stand under (a first request too large to send).
            unplaced = unplaced_note(reader)
            text = f'{text}\n{unplaced}' if text and unplaced else text or unplaced or ''
        # The head of a run that has sub-agents: how many, and how many work.
        count = run_words.agents_words(list(self.rows.agents_of(reader).values())) if reader is not None else ''
        if count:
            text = f'{text}\n{count}' if text else count
        self.progress.set_text(text)
        self.progress.set_visible(bool(text))
        target = ((reader.root.fields.get('request') or {}).get('target') or {}) if reader is not None else {}
        if reader is not None and not self.plan_use.using.get_visible():
            for chosen in (target, run_words.first_model(reader.root) or {}):
                host = self.context.directory.host(chosen.get('hostId'))
                if host and host.get('provider') == 'chatgpt':
                    self.plan_use.using.select(host, chosen.get('model'))
                    break
        plan = self.plan_use.using.get_visible() or (not target and self.plan_bar.get_visible())
        said = spending_words(reader) if reader is not None and not plan else ''
        self.spending.set_text(said)
        self.spending.set_visible(bool(said))
        for dropdown in (self.picker.input.thinking_dropdown, self.picker.input.speed_dropdown,
                         self.picker.input.verbosity_dropdown):
            dropdown.set_sensitive(not sending)
        self._show_agent()
        self.compact_undo.redraw()
        self.emit('request-changed')
        self._finish_close()

    def _show_menu(self):
        """The menu, shown while one of its actions is and the lower part is open."""
        self.menu_button.set_visible(self.fold_button.get_active() and any(button.get_visible() for button in (
            self.save_agent_button, self.save_changes_button, self.save_defaults_button, self.discard_button,
            self.compact_button, self.save_run_button, self.save_task_button, self.run_diagram_button, self.agent_diagram_button,
            self.revert_all_button)))

    def show_agent_diagram(self) -> None:
        """The agent chosen in the drop-down, as it is stored, as a diagram in its window."""
        from ..diagrams.agentflow import read_agent
        from .diagram_window import show_flow
        engine, agent_id = self.engine, (self._agent or {}).get('id')
        show_flow(self.menu_button, self._call, lambda: read_agent(engine, agent_id), agent_id or 'agent',
                  lambda _found, error: self._diagram_failed(
                      str(error) if error is not None else _('This agent no longer exists.')))

    def _diagram_failed(self, words: str) -> None:
        if not self._disposed:
            self.error = words
            self._changed()

    # The lower part folded to one line and opened again (WP-269).

    @property
    def folded(self) -> bool:
        return not self.fold_button.get_active()

    def fold(self, folded: bool = True, dragged: bool = False) -> None:
        """Fold the lower part to its line, or open it, as its button does; `dragged`, as a drag of the handle did
        (`RunSplit.fold`)."""
        self._fold_dragged = dragged
        try:
            self.fold_button.set_active(not folded)
        finally:
            self._fold_dragged = False

    def _folded(self):
        """The button pressed, or the lower part folded or opened for it: the line alone shown, Run and Stop moved
        into it, and the keyboard's focus on the button where it was in what is hidden; or all shown again, Run and
        Stop back at the task's right. Then the handle (`RunSplit.fold`)."""
        folded = self.folded
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if folded and focus is not None and any(focus.is_ancestor(part) for part in [*self._unfolded, self.workers, *([self.works_on.line] if self.works_on is not None else [])]):
            self.fold_button.grab_focus()  # before what holds the focus is hidden, which would leave it nowhere
        for part in self._unfolded:
            part.set_visible(not folded)
        for note in (self.folders.note, self.guards.notice):
            note.set_visible(not folded and bool(note.get_text()))
        self.workers.fold(folded)
        if self.works_on is not None:
            self.works_on.line.fold(folded)
        self.line_label.set_visible(folded)
        if self.recipe is None:
            source, row = (self.task_row, self.line) if folded else (self.line, self.task_row)
            for button in (self.run_button, self.stop_button):
                if button.get_parent() is source:
                    source.remove(button)
                    row.append(button)
        self._show_menu()
        self.split.fold(folded, self._fold_dragged)

    def _note_shown(self, note, _spec):
        """Folded, neither the line on why Run is off nor the guardrails' error shows (`_folded` shows them again)."""
        if self.folded and note.get_visible():
            note.set_visible(False)

    def _refused(self, _guards):
        """The guardrails' error said: its button opens the panel the error is of, and does not show where it is of none."""
        words = {'models': _('Show Models'), 'asking': _('Show Asking'), 'limits': _('Show Limits'),
                 'instructions': _('Show Instructions'), 'plan': _('Show Plan')}.get(self.guards.place)
        self.show_refused_button.set_label(words or '')
        self.show_refused_button.set_visible(words is not None)

    def line_words(self) -> str:
        """What the tab will run, for its folded line: the agent chosen ("Agent", or a saved agent's name), its model,
        the working folder's last part (or that none is chosen) and how many tools are on; in recipe mode the recipe's
        name, and its folder where it works in one."""
        folder = tl.visible_line(GLib.path_get_basename(self._folder)) if self._folder else _('No folder chosen')
        if self.recipe is not None:
            return ' · '.join([self.recipe['name'], *([folder] if self.works_in_folders() else [])])
        named = self.agent_name()
        task = self.works_on.line.drawn.title if self.works_on is not None else ''
        words = [*([task] if task else []), tl.visible_line(named) if named else _('Agent'), self.picker.value().get('model') or '', folder]
        if not self.tools_unread():
            count = len([name for name in self._offered() if name != presets.PROJECT_PLANS or self.project.project_id is not None])
            words.append(ngettext('{0} tool', '{0} tools', count).format(count))
        return ' · '.join(word for word in words if word)

    def show_message(self, uid):
        """Bring a search hit, by its message's id, into view, once the page holding it is in."""
        session = self.timeline.session
        for task_id in (session.runs if session is not None else {}):
            if self.timeline.show_row(f'{task_id}/message:{uid}'):
                return
        if not self.timeline.complete:
            self._found = uid

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        self.picker.panel.update_hosts()

    def rejoin(self):
        """Attached again after a lost connection: the runs cut off as they were followed are followed again."""
        if self._disposed or self.closing:
            return
        self.rows.rejoined()
        self.workers.moved()
        if self._unanswered is not None:
            self._find_unanswered()
        else:
            self.timeline.rejoin()

    def working_runs(self):
        reader = self._live()
        return [reader.task_id] if reader is not None and self._status(reader) == 'running' else []

    def waiting_runs(self):
        reader = self._newest()
        return [reader.task_id] if reader is not None and self._status(reader) in ('waiting', 'paused') else []

    def prepare_shutdown(self, keep_runs=False):
        """Stop work and close dialogs so the application can quit; a run working is the engine's, which carries
        it on (`keep_runs`) or stops it, as the other tabs'."""
        self._shutting_down = True
        self.rows.close_windows()
        self._write_last_request()
        self.guards.flush()
        self.draft.flush()
        self.picker.close()
        if self.sending is not None:
            self.sending.cancel.cancel()
        self._changed()

    @property
    def writing(self):
        """Whether a write of the session's settings waits to be made: the application's quit waits for it."""
        return self.guards.writing

    def cancel_shutdown(self):
        """The application stays open after all (Keep Open): a run working is the tab's again."""
        if self._shutting_down:
            self._shutting_down = False
            self._changed()

    def close_session(self, on_done, delete=False):
        """Close the tab. A run working is stopped, keeping what it said; the engine is asked first, since one that
        has come to wait or ended since the tab last read it stays as it is. One closed before it is read, or while
        it is sent, is stopped as it is found."""
        session = self.strategy.chat_id
        if not delete:
            self._write_last_request()
            self.guards.flush()
            reader = self._live()
            if reader is not None and self._status(reader) == 'running':
                task_id = reader.task_id

                def stop_if_working():
                    if self.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in (
                            rec.SUBMITTED, rec.WORKING):
                        self.engine.cancel_task({'id': task_id})
                self._call(stop_if_working)
            elif self.loading and session:
                def stop_working():
                    for task in self.engine.list_tasks({'contextId': session, 'status': rec.WORKING})['tasks']:
                        try:
                            self.engine.cancel_task({'id': task['id']})
                        except Exception:
                            pass  # it ended first
                self._call(stop_working)
        self.closing, self._discard_on_close = True, delete
        for opening in self._openings.values():
            opening.end()
        self._openings.clear()
        self._close_callback = on_done
        if self._tools_heard is not None:
            self._tools_heard()
            self._tools_heard = None
        if self._recipes_heard is not None:
            self._recipes_heard()
            self._recipes_heard = None
        self.what_is_sent.close()
        if self.works_on is not None:
            self.works_on.close()
        if self._agents_heard is not None:
            self._agents_heard()
            self._agents_heard = None
            self._diagrams_heard()
        for heard in self._skills_heard:
            heard()
        self._skills_heard = []
        if self.completion is not None:
            self.completion.shut()
        self.from_server.close()
        self.skills_page.close()
        self.guards.close(discard=delete)
        self.folders.close()
        self.workers.close()
        if self.folder_notes is not None:
            self.folder_notes.close()
        self.plan_use.close()
        self.answers.close()
        self.rows.close()
        if self.form is not None:
            self.form.close()
        self.split.forget()
        self.prepare_shutdown()
        self._changed()

    def _finish_close(self):
        if self.closing and self.sending is None and self._close_callback and not self._close_saving:
            self._close_saving = True
            self.timeline.close()
            self.draft.close(discard=self._discard_on_close)

            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                self.project.close()
                callback()
            self.draft.after(complete)  # once the draft's writes asked so far are stored
