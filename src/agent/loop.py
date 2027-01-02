"""An agent's run: one model, the orchestrator, asked again and again with Tureen's tools until it answers. The
system prompt and the kind; no widgets. What a client sends to start one is `agent.request`'s.

One stretch is conductor.md's loop. A later stretch first takes up what the executor left waiting
(`Executor.resume`); then, for as long as the model calls tools: the messages are built from the log (`chat_run`'s
context: nothing is kept between stretches, an approval's answer included), the model is asked with the run's tools
switched on, and its calls go to the executor as one round (`Executor.run_calls`), which checks them: a call that cannot be
read, names no tool or does not fit one is settled with an error the model reads. The run completes when a reply
calls nothing, waits when the executor or the turn limit asks, and fails when a request fails twice running.

The run's tools and the editable part of its system prompt are fixed as it starts, in its own record
(`AgentKind.fill`): the request's, else the session's settings', else the default (`presets`). The model is offered
the tools switched on; every other registered tool is in the executor's set switched off, so a call to one is refused
in words the model reads (`policy.SWITCHED_OFF`), whatever it was offered, and a name no tool has is unknown.
Over `mcp_client.max_tools` outside tools, their definitions are held back and the model is offered `find_tools`, and
`call_tool`, through which it calls what it finds: the tools it is sent are the same in every request (`tools.finding`).

A file tool needs a working folder (`presets.works_in_folders`): a run whose record names one may have the OS tools,
and a run with none has none of them, so a call of one there is an unknown tool's, as a chat's is. A request that names
one with no folder, or a folder no granted folder holds, does not start (`refuse`); `shell` is not offered at all where
the daemon decided no command can run, and the system prompt of a run with a folder holds the folder's rules
(`folder_rules`) between the roles and the editable part. A tool that asks a model (`generate_text`, `decide`,
`generate_image`) asks it with no tools, so nothing it asks reaches the OS tools or the folders.

The edit format (step 7, WP-181, C8): each stretch reads its model's `edit_format` (`model_settings`, `edit_form`). In
the block form, `edit` is held back (callable, not offered), the folder's rules describe search/replace blocks
(`agent.blocks.prompt`), and each block of a reply's text is a call of `edit` Tureen makes in the reply's round, before
the reply's own calls (`Executor.run_calls(blocks=)`), so that it is checked, asked about, kept and counted as the tool
form's; a block that is no edit fails in words. A reply with blocks is a turn whose results go back to the model as the
user's words after its reply (`chat_run.context_of`), and the run goes on; one with neither blocks nor calls is the
answer. A model in the tool form whose text holds a block gets no edit from it, and no hint. After
`agent.blocks.SUGGEST_AFTER` edits that did not match in the run's form, the run suggests the other form to the person,
once (`_suggest`, a `CUSTOM` event `events.EDIT_FORMAT`).

A turn is one request of the model, with the round of calls its reply made, and a step of the run (`turn N`). Every
request is one: asking again after a failed request, after a reply of reasoning alone, and the nudge after an empty
one each make a new turn, checked against the limit before it is sent. The turns are counted from the steps in the
log, so the count holds across stretches and a restart. A turn whose round waited on a question goes on in the next
stretch under the same step's name, so a turn's step may be in two stretches (one in each, never empty). At
`limits.max_turns` the executor asks to allow more, as it does for tool calls (`Executor.request_limit`); with nobody to
ask, or no answer, the run completes with the limit named.

What the next request is to do is read from the log, so a question between two requests changes nothing: how many
requests in a row have failed since the agent's last `user` message (a failed reply's end), and what the last reply that did not fail asks of the next (its
end's `again`: `reasoned`, asked again once; `empty`, nudged once; `cut`, its calls cut off at the output cap; or
`cutReasoning`, cut off there as the model reasoned). A reply of this run that ended failed is never sent back to the
model, though it is kept in the log.

Small models (architecture.md, "Small local models"): a reply of reasoning alone is asked again once, and one with
nothing at all is nudged once, told to use a tool or answer, before either is a failure. A reply of reasoning alone
cut off at the output cap (`chat_run.cut_reasoning`) is told so once (`CUT_REASONING`), and a second fails the run
with the code `length`, in words that name the cap sent; where its reasoning holds tool calls as text, the note and
the failure say that Tureen does not run them, and nothing of them is parsed. Each note, and the stuck loop's warning,
once sent stays in every later request that sends its reply, in its place: after the reply and its results, read from
the replies' ends in the log (`told`), in every run of the session, until a summary takes that part of the history.

Before each request (WP-106): the turn limit, then the cost budget, then the run's time limit (WP-263,
`limits.max_minutes`, every agent's time worked; with nobody to ask the run fails in words) (`Executor.request_limit`):
what the run spent,
its replies' and its tools', where known; each reply's cost is what its host said, else its tokens at the prices its
model's details list (`chat_run.reply_cost`), kept on the reply's end, and a host that says neither leaves it not
known, which stops nothing. Then the request is built and measured against the context the model is loaded with
(`agent.context.window`; a size the person gave the model is read as each stretch checks its model, and is
sent as `num_ctx` where the host sets the context per request, WP-323; for Ollama with none, asked of its running
models once a stretch, and not known until then, which refuses nothing; elsewhere, where neither the host nor the
person says, the size assumed, WP-324) (`fullness`): one
that would not fit is not sent: the older part of what it would send is summarised by the same model, and the request
built again from the summary on (`agent.summary`); where a summary cannot help (nothing older to summarise), where one
was made for it already, or where the summary's request fails, the run completes as at a limit nobody raised, its last
reply that said something its answer, with `contextFull` and words saying why. Where the context is only assumed, a
request a summary cannot help is sent as it is, and the host decides (`GOES`). A request the host refuses as too long
(`providers.too_long`, marked on the failed reply's end) is summarised for once and tried again in the same turn; refused
so again, the run ends the same way. A summary is no turn: its request is made in a step of its own (`summary`), and
what it cost is the run's, counted against the budget. With Autocompact on (`agent.autocompact`, WP-339) one is made
before a request that reaches the last part of the context is sent (`AgentKind._early`), and the request built again.
Before any of these, large old results of tools are sent in short where the run can read them again with `read_result`
(`agent.trimming`, WP-341, `AgentKind._trim`), and where that makes room enough no summary is made. The first request
that reaches the last part of the context is marked on its reply's end (`nearFull`), which the timeline shows on its turn. Each request asks for at most the
output cap worked out from `agent.max_output_tokens` for the model and its context (`capped`), worked out again where
the context is learned after the run's first request, and for the thinking the record asks for, the model's
default unless the request or the session chose another (`sent_thinking`). The model's context is also what its calls' results are
measured by (`types.Caller.context`, WP-278): the stretch's as it stands when a reply's calls are run; calls taken up
in a later stretch are measured as their round was when it asked, which the executor keeps on its question
(`executor.RESULT_KEY`); and a recipe's check, made after the answer, by the context the answer's request was measured
against, as its reply's end keeps it (`kept_window`).

Between turns, after a round's results and before the next request, is the run's safe point. There the messages sent
to the working run are taken (`RunContext.steering`: the engine writes each into the log as the user's, so the next
request holds it), a pause asked is taken (the stretch ends with a `tureen:paused` interrupt, and an answer carries the
run on from the log; one that walks away stops it), and the log is read for a loop that is stuck (`agent.stuck`): such
a run completes as one at a limit nobody raised does, its last reply its answer, with `stuck` naming the rule. The
messages are taken before every end the kind writes, so one taken is in the log; one that came while the answer was
said is answered by another turn instead. A compact the person asks for while the run works (`RunContext.compact_asked`,
WP-337) is taken a little later, by the run's first agent, once the next request is built and measured: the earlier work
is summarised as for one that would not fit, with the person's words, less kept word for word
(`agent.summary.share_kept`, `early_limit`), and the request built again. Too little to win, or a failure, is said in
the log (`events.COMPACT`) and the run goes on; one never taken is said by the engine as the stretch closes.

The loop is one agent of its run (`agent.owner`): it reads the log as the agent whose events it writes, the owner of
what it is handed (`owner.of`: None, the run's first agent, for a `RunContext`), and writes through it. Its turns,
replies, summaries, measure, stuck check and context are that agent's; the run's tool calls, cost, answers and limits
raised are counted over every agent (`Executor`).

A project's instructions file (step 10, WP-264, `agent.instructions`): for a run with the OS tools, its first agent
decides once, in a stretch before the run's first request (its first, or one that answers that question, which is
`fresh` as one that answers a server's start is), after its target is checked and before the outside servers start,
whether `AGENTS.md` at the top of its working folder is read: by the grant's switch, or a question that ends the
stretch. Read, it is kept as a `CUSTOM` event `events.INSTRUCTIONS` before the run's first request, and every request
of the run, every agent's, sends it from the log in its system prompt, after the folder's rules (`_project`).

The person's own instructions for every agent (step 17, WP-373, `agent.own_instructions`): taken from the run's settings
by its first agent in the same stretch, kept as a `CUSTOM` event `events.OWN_INSTRUCTIONS`, and sent from the log by every
agent of the run after the project's file. Not in a run that serves an outside client. After them come those the session
took from its project of Tureen's own as it was made (step 23, WP-436, `project_words`), from the run's record, which has them
from the session's settings (`fill`).

The notes kept from earlier sessions (step 17, WP-374, `agent.notes`), those of the project the run began in among them (step 23,
WP-438): taken by the run's first agent in the same stretch,
kept as a `CUSTOM` event `events.NOTES`, and sent from the log by every agent of the run after the person's instructions,
the same bytes whichever model it asks. With them go the tools of `tools.memory`, a sub-agent's `recall` alone. None of it
in a run with memory off, a recipe's (one run as a sub-agent too), or one that serves an outside client
(`offers_memory`).

The collections of the project the run began in (step 23, WP-437, `project_words.collections_block`): their names, after the
notes, for every agent of the run with `search_collection` on, from the run's record, which the engine wrote them into as the run
was stored, a recipe's run too. Not in one that serves an outside client. And after them its plans that are not finished (step 25,
WP-467, `project_words.plans_block`), from the record too, for every agent of the run with `project_plans` on.

The note of the project's plan (step 25, WP-467, `agent.project_note`): a run that works on a plan of its project, and is told of its project's plans at
all (`presets.told_of_plans`), is given that plan by its first agent, before its first request (`_give_note`). Last of all, since it is made for the
room there is: the first request is built with everything else in it, trimmed or summarised where it is too long or nearly so, and measured; the room is
reckoned (`_note_room`); where the note would only be in short, the earlier conversation is made shorter first; the note is made and kept as a `CUSTOM` event
`events.PROJECT_NOTE`; and the request is built again with it. It stands after the run's first message in each request, the same bytes, of that run and of the
session's later ones on that plan in that project (`summary.project_notes` decides which stand, `_details` alone applies it). So a later run's note has only
what the request has not (`project_note.beside`); where the earlier ones take more room than there is for them they are left out, all of them, before anything is
trimmed or summarised for it (`events.PROJECT_NOTES_LEFT`). A summary takes all of them along, the run's own too: one is due whenever none of the run
stands, so a whole one is made anew then, from the plan as it is. Where the model's context is known and has no room for the least of it, the run ends there.
One change of the plan reaches such a run as it works (`_give_news`, `agent.project_news`): that of a task it holds or reviews, or of that task's section, by somebody else. It is told once,
with the next request, as an `events.PROJECT_NEWS` that stands after all there was then, and stays and goes with the run's note.

A project's skills (step 13, WP-302, `agent.project_skills`): decided at the same place, for a run that is offered skills
and whose model calls tools: by the grant's switch, or a question. A run that asks about both stops once, with both, and a
stretch that answers either is `fresh`; the list below is taken only in a stretch that does not stop.

The list of skills (step 13, WP-298, `agent.skill_list`): an agent's run, by its first agent, is offered the skills that
are on outside a project and those of its project where they are read, taken once before the run's first request, last
of what precedes it but the session's plan, so
that it is fitted to the model that request asks (the planner's where the run plans first). It is kept as a `CUSTOM`
event `events.SKILLS`, and every request of an agent that has the tools below sends it from the log in its system
prompt, after the project's file (`_skills`): the same bytes in each. Where the log has the list, the run's agents have
the tools that load and read those skills (WP-299, `agent.skill_tools`, `_with_skills`), the first from its first
request on; a model known to call no tool is given neither. What the record's `skills` chooses (WP-303, `skill_choice`)
leaves a skill out of the list or has Tureen load it before the run's first request (`_give_skills`), once a run; with
`on` false the run has no skills at all. What it says nothing of goes by what the granted folder the run works in keeps
(WP-305, `_folder_skills`), read once, as the list is taken, and copied into no record. A recipe's run is offered those
the recipe names, and one run as a sub-agent none (`offers_skills`). A sub-agent has the list and the tools beside
what its spawn narrowed it to, never what the session always loads: Tureen loads for it, before its first request,
what its spawn named. Its loads are its own. A summary that takes in the text of skills the agent had loaded reads
them again and gives them after its plan (WP-300, `_kept_skills`), kept in its record. A skill named for the run
alone, by `/NAME` at the head of the message that starts it (`begin`, `agent.by_name`, WP-304) or by its record's
`loadSkills`, is loaded in the same call before those, one at `off` for the session too. What Tureen itself loads for
a run (`agent.skill_tools.give`) is kept in the log as a `CUSTOM` event `events.SKILLS_GIVEN`, sent after the person's
message in every request as the plan's note is.

Sub-agents (step 10, WP-257 to WP-259, `agent.subagents`): a run whose record switches on one of the tools of
sub-agents has the loop's own of them in place of their placeholders, and its system prompt says when to delegate
(`subagents.PARENT`). A child is this loop on a thread of its own (`_stretch`, handed a `subagents.Child`), with the
words for a child (`subagents.CHILD`), never the tools of this part; in a run that works in folders, each with the
words for agents in one folder after them (`subagents.words`, WP-260); what the parent sends it is taken at its safe
point as the run's steering is. Every agent's calls, and the host's search, are asked about as the run's are. An
agent's question ends the stretch: none begins a new request once one has asked (`Agents.before_request`), the parent
ends its part at its safe point (`subagents.Asking`), and the stretch ends with every question open
(`Agents.settle`). In a later stretch the parent's own calls are taken up first (`_waiting`), and the children that
were working are started again only once that has not ended the run (`Agents.start_again`). The run waits for its
agents (decision 30): the parent is told at its safe point of each child that ended (`subagents.Parent.steering`),
and a reply of the parent's that calls nothing while a child works is kept as it is and is not the run's end: the loop waits, with no request and
no turn, until a child ends, a message comes for the run, a pause is asked or the run is stopped, and goes round
(`subagents.Agents.wait_for_any`); a stretch that begins after such a reply waits first (the host's searches written
after it are not the model's calls). A reply with nothing at all in it, to a request made after such an answer only to
tell the parent that a child ended, is nothing to add: neither nudged nor a failure, its end asks nothing of the next,
and the run goes on as after the answer, which stays its last that said something (`_said_last`). The run ends on a
reply with no call when no child works and every ending was told; one that ends otherwise (a limit nobody raised, a stuck loop, a
full context, a failure, a stop) stops each child still working. A recipe's run has none of this (`offers_agents`);
a recipe may run as a sub-agent of an agent's run (WP-261): the record's `agentRecipes` say which, each checked as the
run starts (`refuse`), and those that can run are named after the parent's words (`subagents.Agents.recipes_words`).

The agent's plan (step 10, WP-265, `agent.plan`): a run whose record switches on `update_plan` has the live one in
place of its placeholder, for its first agent and for each sub-agent, each writing its own plan; never a recipe's run.
A summary that takes in an agent's newest plan keeps it, and its note gives it after the summary (`agent.summary`).
The plan is the session's (step 12, WP-282): a run whose first agent has it on is given, once, before its first
request, the session's plan an earlier run wrote and left with steps not completed (`_give_plan`, `agent.plan.given`),
kept in the log and sent from there after the person's message in every request; a summary that takes that note in
keeps the newest plan of the part it takes in, whichever run wrote it (`_kept_plan`). A sub-agent may be started with
a plan of its parent's (WP-284, `agent.subagents`), refused where the run has the plan off or a deny rule refuses
`update_plan` (`plan_denied`). With `update_plan` on, the run's first agent has `write_plan` too, by which it writes the
session's plan document (step 14, WP-330, `agent.plan_document`); a sub-agent's call of it ends in words. The note of the
session's plan gives the document after the checklist, or alone where there is none (WP-334): once, and a line in each later run as long as
its text stands in the conversation (WP-477, `agent.own_note`), so it is made from a request that is built and has none (`_give_plan`), after a compact that is due and before the note of a
project's plan. One too long for a result of the model's is given by its beginning and the list of its sections, and what has no room by one sentence, of which the person is told too. One whose
checklist is completed is named in one line. A sub-agent whose spawn asked for it (`planDocument` in its record, `planSection` for one section) has it after its task (`_hand_document`), and a
summary keeps it where its text is sent no more (`_kept_document`). What each of these gives of the plan, and what a page of `read_result` gives of a handle they name, says so, and the agent's calls
go by what the request they answer held of it (`_Request.looks`, `agent.own_plan`, WP-477): it replaces neither its steps nor the document where it was not given all of it.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from gettext import gettext as _, ngettext
import json
import logging
import math
import os
import sys
import time
from typing import Any, NamedTuple, Optional

from gi.repository import Gio

from .. import flatpak, project_words, run_instructions as prompts, skill_choice
from ..chat_run import (COMPLETE, FAILED, GIVEN, INTERRUPTED, PROJECT_NEWS, PROJECT_NOTE, TOO_LONG, CannotSend, Spent, agui_tools, ask_model, asking,
                        attached_kinds, calls_as_text, chat_title, check_target, cited_on_end, close, context_of, counted,
                        cut_reasoning, encoder, exported_runs, found_on_end, holds_files, measured, page_figure, plan_failure, prepare,
                        reads_documents, reply_cost, reply_figures, round_end, said_nothing, search_offered,
                        summary_message, transcript, window_of, with_sizes, write_searches)
from ..citations import Citable
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.names import LIMIT as LIMIT_CODE
from ..engine.run import Ask, Begun, Fail, Paused, RunKind
from ..providers import (REFUSAL, ProviderError, RequestCancelled, carried_for, sent_speed, sent_verbosity, supports,
                         thinking_values)
from ..records import MODEL_DEFAULT, WireOptions
from ..project_models import NotAgreed
from ..project_store import REVIEW, ProjectError
from ..project_task_store import DONE, IN_PROGRESS
from ..run_instructions import Prompt
from ..settings_policy import MAX_MINUTES
from ..settings_registry import (AUTOCOMPACT, DEFAULT_AGENT_PROMPT, DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS,
                                 LIST_SHARE, MAX_OUTPUT, MAX_RESULT, NOTIFY_AGENT_MESSAGE, PLANNING_INSTRUCTIONS,
                                 RESULT_SHARE, SUMMARY_INSTRUCTIONS, switched, words_of)
from ..settings_store import ORCHESTRATOR, PLANNER
from ..skills import offered
from ..tools import contain, finding, memory, paths, starting, switched_off
from ..tools import git as git_tool
from ..tools import target as targets
from ..tools.plan_looks import PlanLooks
from ..tools.plan_rewrite import most_rewritten
from ..tools.project_plan_changes import plan_changing_tools
from ..tools.executor import can_ask, outside_off, released, spent_by
from ..tools.policy import EDIT_TOOL
from ..tools.tureen import ReadResult
from ..tools.types import (FORGET, NEVER_OUTSIDE, NOTIFY, DRAW_PROJECT_DIAGRAM, PLAN_CHANGES, PLAN_GIVEN, PROJECT_PLANS, READ_RESOURCE, READ_RESULT, REMEMBER, ROLE, WRITE_PROJECT_PLAN, Caller, begins_in)
from . import ask_user as asks
from . import create_skill
from . import blocks, by_name
from . import context as contexts
from . import instructions
from . import notes as session_notes
from . import own_instructions
from . import own_note
from . import own_plan
from . import owner as owners
from . import plan as plans
from . import draw_diagram, plan_document
from . import plan_first
from . import presets
from . import project_news
from . import project_note
from .own_plan import HELD, STEPS_HELD
from .preview import Held
from . import project_skills
from . import questions
from . import recipe as recipes
from . import skill_list
from . import skill_tools
from . import stuck as stuck_loops
from . import subagents
from . import summary as summaries
from . import trimming
from .request import KIND, request_message, request_record, send_params

log = logging.getLogger(__name__)
# The name of a turn's step, and its number in it.
TURN = 'turn'
# What a model reads after a reply with nothing in it (conductor.md, "How a turn ends"), in every later request.
NUDGE = 'Your last reply was empty. Use a tool, or answer.'
# How many requests in a row may fail before the run does.
TRIES = 2
# What a reply's end says the next request is to do (`again`): ask again after reasoning alone, nudge, say that the
# reply's calls were cut off at the output cap and not run, or that it was cut off there as the model reasoned.
AGAIN, REASONED, EMPTY, CUT, CUT_REASONED = 'again', 'reasoned', 'empty', 'cut', 'cutReasoning'
# What a model reads after a reply cut off at the output cap while it wrote a call.
CUT_OFF = ('Your last reply was cut off at its length limit while you wrote a tool call, so no call of it was run. '
           'Make the call again, shorter, or answer.')
# Added to it where one of those calls was to write a document of a project's plan (WP-466), which a reply's end marks (`CUT_PLAN`).
CUT_PLAN_NOTE = ('Write a long document of a plan in parts: one section in each call of write_project_plan, or one passage with old_text and '
                 'new_text.')
CUT_PLAN = 'cutPlan'
# What a model reads after a reply cut off at the output cap while it was still reasoning (`chat_run.cut_reasoning`).
CUT_REASONING = ('Your last reply was cut off at its length limit while you were still reasoning, so it gave no answer '
                 'and no tool call. Reason briefly, then answer or call a tool. Tool calls go in the tool-call channel, '
                 'never as text in your reasoning.')
# Added to it where that reasoning held tool calls as text, which a reply's end marks (`CALLS_AS_TEXT`).
CALLS_AS_TEXT_NOTE = 'You wrote tool calls as text in your reasoning. Those are never run.'
CALLS_AS_TEXT = 'callsAsText'
# What a request's reply end keeps of its size against the context (`agent.context.Fullness.figures`), and the mark
# of the one that crossed into its last part (`agent.context.near_share`).
CONTEXT, NEAR_FULL = 'context', 'nearFull'
# The number in its run of the system prompt its request was sent with (`run_instructions`).
INSTRUCTIONS = 'instructions'
# What the closing of a run ended before a request too large for the context says of it.
CONTEXT_FULL = 'contextFull'


# The system prompt: the part Tureen writes, which a person cannot change, then theirs.

RULES = """You work through tools.
- Call a tool by its name, with its arguments as a JSON object that fits its parameters.
- A call that cannot be read, names no tool you have, or has arguments that do not fit comes back as an error. Read \
the error and correct the call; do not send the same call again.
- A call may be refused, or wait for the user's approval. A refusal says why; do not try to get around it.
- When you are done, answer in plain text and call no tool.

What a tool makes is kept under a handle its result names, such as text#1 or image#2. To use it in a later call, \
write {{text#1}} inside a text argument, and the text is put in its place, or give {"ref": "image#2"} as an \
argument's value to pass the file itself. A path reaches into a result: {{decision#3.answers.age_fit.answer}}. \
To send such braces as they are, write {{=text#1}}."""


# The folder's rules, the part Tureen writes for a run with a working folder (WP-180), between the roles
# and the editable part. The edit format's own part is `EDIT_FORMAT` in the tool form, and the block form's words
# (`agent.blocks.prompt`) for a model whose edit format is `block` (WP-181, `folder_rules(edit=)`).
EDIT_FORMAT = ('To change part of a file, call edit with its path, old_text copied exactly from what read gave, and '
               'new_text to put in its place. old_text must be found once: give enough lines around the change.')
FILES = ('Look before you change: ls, find and grep find files, and read reads one. Read a file before you edit it, '
         'and edit only from what read gave. write makes a new file, or replaces a whole one. An image that read '
         'finds is kept as image#n: look at it with view_image.')
NO_INPUT = 'There is no terminal and no input, so a command must not wait for an answer.'
# Said after it where the run has the `command` tool (WP-266), with the longest a command may run.
KEPT = ('A command still running at its time limit is not ended: its result gives a handle, and the command tool waits '
        'for it, reads what it writes, sends it input (one started with stdin) or stops it. It is ended when the run '
        'ends, and at the latest {seconds} seconds after it started.')
GIT = ('.git is read-only to commands. Use the git tool for status, diff, log, show, add, commit, branch, switch, '
       'restore and stash, and for fetch, pull (fast-forward only) and push (asked every time); remotes are reached '
       'over SSH with the user\'s SSH agent, or https for a public fetch.')
GUARDED = ('A file that may hold keys or passwords (.env, key files and the like) is asked about each time it is '
           'read or changed.')
# Said in its place in the Flatpak, which has no git (WP-185; host access is WP-187's).
NO_GIT = 'There is no git here: no git tool, and no git for commands.'
# Said in its place in the Flatpak with host access (WP-187): this computer's git, for local work alone; or none.
GIT_HOST = ('.git is read-only to commands. Use the git tool for status, diff, log, show, add, commit, branch, switch, '
            'restore and stash; fetch, pull and push are not offered here.')
NO_GIT_HOST = 'There is no git tool here.'
# Said in place of `GIT` and `GIT_HOST` in a run that reviews a task of a project's plan, whether it may change files or not: the git tool only reads there.
GIT_REVIEW = ('.git is read-only to commands. Use the git tool for status, diff, log and show. This run reviews a task, and a review '
              'stages, commits and pushes nothing.')
# Said in its place in the Flatpak, whose sandbox shows a folder whole (WP-185).
GUARDED_FLATPAK = ('A file that may hold keys or passwords (.env, key files and the like) is asked about when read, '
                   'edit or write use it; commands can read it unasked.')
# Said in place of where commands run, in the Flatpak, where the working folder was chosen in the file dialog (WP-186).
NO_SHELL_DIALOG = ('There is no shell in your working folder: it was chosen in the file dialog, and the Flatpak\'s '
                   'sandbox for commands cannot be given it. Work with the file tools.')
# Said in its place where commands are contained and the working folder does not show such files to them (WP-191).
GUARDED_HIDDEN = ('A file that may hold keys or passwords (.env, key files and the like) is hidden from commands; read, '
                  'edit and write ask first.')


def _commands(mode: Any, network: bool) -> str:
    """What the folder's rules say of commands, in the daemon's mode (`tools.contain`) with the working folder's
    network switch."""
    if not presets.has_shell(mode):
        return 'There is no shell here, so no command can run: work with the file tools' + (
            ' and git.' if presets.has_git(mode) else '.')
    if mode.mode == contain.CONTAINED and getattr(mode, 'kind', None) == contain.HOST:
        where = ('shell runs a command line in the working folder, in a sandbox on this computer with its own '
                 'programs, where nothing outside these folders can be changed. ')
        if network:
            return where + 'The network is on for this folder, so each command is asked about first. ' + NO_INPUT
        return where + 'There is no network. ' + NO_INPUT
    if mode.mode == contain.CONTAINED and getattr(mode, 'kind', None) == contain.FLATPAK_SANDBOX:
        where = ('shell runs a command line in the working folder, in the Flatpak\'s sandbox, which has only sh, '
                 'coreutils, grep, sed, awk, find and python3 with its standard library: no compiler. ')
        if network:
            return where + 'The network is on for this folder, so each command is asked about first. ' + NO_INPUT
        return where + 'There is no network. ' + NO_INPUT
    if mode.mode == contain.CONTAINED:
        where = ('shell runs a command line in the working folder, in a sandbox where nothing outside these '
                 'folders can be changed. ')
        if network:
            return where + 'The network is on for this folder, so each command is asked about first. ' + NO_INPUT
        return where + 'There is no network. ' + NO_INPUT
    return ('shell runs a command line in the working folder, on this computer and not in a sandbox, with the '
            'network on, so each command may be asked about before it runs. ' + NO_INPUT)


def uncommitted_words(folder: str) -> str:
    """The warning of C10 (`events.UNCOMMITTED`), in a person's words."""
    return _('The repository in {0} has uncommitted changes. Git cannot tell them apart from the changes this run '
             'makes, and Revert puts back only what Tureen’s file tools changed, not what commands or git '
             'changed.').format(folder)


def folder_rules(folders: paths.Folders, mode: Any, edit: str = EDIT_FORMAT, kept: Optional[float] = None) -> str:
    """The folder's rules (see `EDIT_FORMAT`): the working folder and the other folders of the run (`folders`, with
    their grants), read-only ones said so; reading before editing; the edit format's own part (`edit`); where
    commands run, from the daemon's `mode` and the working folder's network switch (in the Flatpak, none in a
    working folder chosen in the file dialog, WP-186), and with `kept`, the longest a command may run, where the run
    has the `command` tool, that one still running at its limit is kept (`KEPT`, WP-266); git, which a review only reads
    with (`GIT_REVIEW`); files that hold keys.
    Words a model reads: English."""
    working = folders.working or ''
    grant = folders.where(working).grant if working else None
    lines = [f'Your working folder is {working}; a relative path is taken from there.'
             + (' It is read-only: its files can be read, not changed.' if grant and grant.trust == 'read_only'
                else '')]
    others = [found for found in folders.granted if found.path != working]
    if others:
        lines.append('You may also use ' + ', '.join(
            found.path + (' (read-only)' if found.trust == 'read_only' else '') for found in others) + '.')
    flat = presets.has_shell(mode) and mode.mode == contain.CONTAINED \
        and getattr(mode, 'kind', None) == contain.FLATPAK_SANDBOX
    dialog = flat and bool(working) and folders.place(working) == flatpak.DIALOG
    refused = _host_dialog(folders, mode)
    hidden = presets.has_shell(mode) and mode.mode == contain.CONTAINED and not (grant and grant.show_secrets) \
        and not flat and refused is None
    commands = _commands(mode, bool(grant and grant.network))
    if kept is not None and presets.has_shell(mode):
        commands += ' ' + KEPT.format(seconds=f'{kept:g}')
    lines += ['A path outside these folders is asked about every time, and may be refused.', FILES, edit,
              NO_SHELL_DIALOG if dialog else refused if refused is not None else commands,
              *([] if refused is not None else [_git_rules(mode, folders.reviews)]),
              GUARDED_HIDDEN if hidden else GUARDED_FLATPAK if flat and not dialog else GUARDED]
    return '\n'.join(lines)


def _host_dialog(folders: paths.Folders, mode: Any) -> Optional[str]:
    """With host access, where the working folder was chosen in the file dialog and is not given to commands or the
    git tool on this computer (`tools.host.dialog_fault`): what the folder's rules say in place of both; else None."""
    from ..tools import host
    facts = host.mode(mode)
    working = folders.working
    if facts is None or not working or folders.place(working) != flatpak.DIALOG:
        return None
    fault = host.dialog_fault(working, facts, [grant.path for grant in folders.granted if grant.trust != 'read_only'])
    if fault is None:
        return None
    return (f'There is no shell and no git tool in your working folder: it was chosen in the file dialog, and '
            f'{fault[0]}. Work with the file tools.')


def _git_rules(mode: Any, reviews: bool) -> str:
    """What the folder's rules say of git, in the daemon's mode, and for a run that `reviews` a task of a project's plan."""
    if reviews and presets.has_git(mode):
        return GIT_REVIEW
    if getattr(mode, 'kind', None) == contain.HOST and getattr(mode, 'mode', None) == contain.CONTAINED:
        return GIT_HOST if presets.has_git(mode) else NO_GIT_HOST
    return GIT if presets.has_git(mode) else NO_GIT


def _formed(tools, form: str):
    """The run's set as the model is offered it in its edit format: in blocks, `edit` held back (callable, not
    offered, `ToolSet.holding`), its blocks being its edits."""
    return tools.holding([EDIT_TOOL]) if form == blocks.BLOCK else tools


def _same_model(one: dict, other: dict) -> bool:
    """Whether two targets (or a `events.STRETCH_MODEL`'s value and a target) name the same model on the same host."""
    return (one.get('hostId'), one.get('model')) == (other.get('hostId'), other.get('model'))


def _model(host: Optional[str], model: Optional[str]) -> str:
    if host is None:
        return 'any model on any host'
    if model is None:
        return f'any model on {host}'
    return f'{model} on {host}'


def asks_models(tools) -> bool:
    """Whether a tool of the set that is on, held back or not, takes a role or a model by name: the schemas of those
    that ask a model have `types.ROLE` (as `agent.saving` tells them), `model` beside it."""
    return any((tool.input_schema.get('properties') or {}).get('role') == ROLE
               for tool in map(tools.get, tools.names()) if tool is not None)


def system_prompt(editable: str, roles: Optional[list], allowed: list, folder: Optional[str] = None,
                  part: Optional[str] = None, project: Optional[str] = None, planning: Optional[str] = None,
                  skills: Optional[str] = None, own: Optional[str] = None,
                  kept_notes: Optional[str] = None, given: Optional[str] = None,
                  collections: Optional[str] = None, servers: Optional[str] = None,
                  plans_told: Optional[str] = None) -> Prompt:
    """The orchestrator's system prompt, joined of its parts and of nothing else (`run_instructions.Prompt`, which keeps them,
    each with its kind, WP-444): the rules of tools and handles, the words of sub-agents where there are any
    (`part`: `agent.subagents.CHILD` for a sub-agent, `PARENT` for an agent offered `spawn_agent`), the roles with the
    model each is bound to and the models a call may name (`roles` None: neither, for a run with no tool that takes
    one, `asks_models`), the folder's rules where the run has the OS tools (`folder`,
    `folder_rules`), the project's instructions file where the run read one (`project`, `agent.instructions.block`),
    the person's own instructions for every agent (`own`, `agent.own_instructions.block`), those the session took from its
    project as it was made (`given`, `project_words.block`),
    the notes kept from earlier sessions (`kept_notes`, `agent.notes.block`), the names of the project's collections
    (`collections`, `project_words.collections_block`), its plans that are not finished (`plans_told`, `project_words.plans_block`),
    the list of skills where the run is offered any (`skills`, `agent.skill_list.block`),
    the outside servers with tools switched off or left out of the run (`servers`, `tools.switched_off`, WP-456): after what a
    session's runs share, as a switch may change it between two of them, and before what changes within a run,
    the instructions of a run that plans first while its plan is not approved (`planning`, `agent.plan_first`, WP-285),
    then `editable`. `roles` are (name, kind, (host, model) or None); `allowed` are (host or None, model or None), None
    for any. Words a model reads: English."""
    parts = [(prompts.RULES, RULES), (prompts.SUBAGENTS, part)]
    if roles is not None:
        lines = ['Roles: a tool that asks a model takes a role, and uses the model bound to it.']
        for name, kind, bound in roles:
            lines.append(f'- {name} ({kind}): ' + (_model(*bound) if bound else 'bound to no model'))
        lines += ['', 'A tool also takes a model by name, as {"model": {"host": ..., "name": ...}}. You may name '
                  + (', '.join(_model(host, model) for host, model in allowed) if allowed else 'no model') + '.']
        parts.append((prompts.ROLES, '\n'.join(lines)))
    parts += [(prompts.FOLDER, folder), (prompts.AGENTS_FILE, project), (prompts.OWN, own), (prompts.PROJECT, given),
              (prompts.NOTES, kept_notes), (prompts.COLLECTIONS, collections), (prompts.PLANS, plans_told), (prompts.SKILLS, skills),
              (prompts.SERVERS, servers), (prompts.PLANNING, planning), (prompts.AGENT, editable.strip())]
    return Prompt.of((kind, text) for kind, text in parts if text)


def turn_of(name) -> int:
    """The number of a turn's step from its name, 0 for a step that is no turn's."""
    head, _space, number = str(name or '').partition(' ')
    return int(number) if head == TURN and number.isdigit() else 0


def turns(context, owner=None) -> int:
    """How many turns the agent `owner` (`agent.owner`) has made: the last turn's number among its steps."""
    return max((turn_of(event.get('stepName')) for _s, event in context.history()
                if event['type'] == ev.STEP_STARTED and owners.mine(event, owner)), default=0)


def _ours(item: dict) -> dict:
    return (item.get('metadata') or {}).get(ev.TUREEN) or {}


def replies(context, owner=None) -> list:
    """The replies of the agent `owner` (`agent.owner`) in the order they began, each as (message id, Tureen's
    metadata on its end: `status`, `again`, ...)."""
    started, ended = [], {}
    for _s, event in context.history():
        if not owners.mine(event, owner):
            continue
        if event['type'] == ev.TEXT_MESSAGE_START and event.get('role') != 'user':
            started.append(event['messageId'])
        elif event['type'] == ev.TEXT_MESSAGE_END:
            ended[event['messageId']] = _ours(event)
    return [(message_id, ended.get(message_id, {})) for message_id in started]


def _since_user(context, owner=None) -> set:
    """The ids of the replies of the agent `owner` begun after its last `user` message."""
    since: set = set()
    for _s, event in context.history():
        if event['type'] == ev.TEXT_MESSAGE_START and owners.mine(event, owner):
            if event.get('role') == 'user':
                since = set()
            else:
                since.add(event['messageId'])
    return since


def state(context, owner=None) -> tuple:
    """What the next request of the agent `owner` is to do, from the log: (how many of its requests in a row have
    failed since its last `user` message, what its last reply that did not fail asks of the next (`again`), the ids
    of its replies that failed or an interrupt cut, none of which is sent back). A request the host refused as too
    long (`TOO_LONG`) is no failure in the count: it is summarised for and tried again once, so a turn makes at most
    three requests of the orchestrator (the refused one, and the try again with one more after it fails) and two of
    the summary's. A sub-agent's reply an interrupt cut (`chat_run.INTERRUPTED` on its end, WP-258) is passed over: no
    failure in the count, and nothing it asks of the next. A message to the agent begins the count again: a sub-agent
    started again after failed requests (`send_input`) has its tries again."""
    every = replies(context, owner=owner)
    found = [(message_id, ours) for message_id, ours in every if not ours.get(INTERRUPTED)]
    since = _since_user(context, owner)
    failed = 0
    for message_id, ours in reversed(found):
        if ours.get('status') != FAILED or message_id not in since:
            break
        if not ours.get(TOO_LONG):
            failed += 1
    again = next((ours.get(AGAIN) for _id, ours in reversed(found) if ours.get('status') != FAILED), None)
    cut = {message_id for message_id, ours in every if ours.get(INTERRUPTED)}
    return failed, again, {message_id for message_id, ours in found if ours.get('status') == FAILED} | cut


def told(warn: Optional[str] = None):
    """What the model was told after its replies, for `chat_run.context_of`'s `notes`: after a reply whose end asks
    the next request to nudge (`EMPTY`), to say that its calls were cut off (`CUT`, with `CUT_PLAN_NOTE` where its end marks one that wrote a plan) or that it was cut off as it
    reasoned (`CUT_REASONED`, with `CALLS_AS_TEXT_NOTE` where its end marks calls written as text), those words;
    after the reply that made a call a stuck loop's warning was sent for (`stuck.WARNED` on a later reply's end, or
    `warn`, the call the request being built sends it for), `stuck.WARNING`. So a note sent once is sent again in
    its place with every later request that sends its reply, read from the log alone."""
    def notes(ends: dict, parents: dict) -> dict:
        found: dict = {}
        for message_id, ours in ends.items():
            if ours.get('status') == FAILED:
                continue
            again = ours.get(AGAIN)
            if again == EMPTY:
                found.setdefault(message_id, []).append(NUDGE)
            elif again == CUT:
                found.setdefault(message_id, []).append(CUT_OFF + (' ' + CUT_PLAN_NOTE if ours.get(CUT_PLAN) else ''))
            elif again == CUT_REASONED:
                found.setdefault(message_id, []).append(
                    CUT_REASONING + (' ' + CALLS_AS_TEXT_NOTE if ours.get(CALLS_AS_TEXT) else ''))
        warned = [ours.get(stuck_loops.WARNED) for ours in ends.values()] + [warn]
        for call_id in dict.fromkeys(call_id for call_id in warned if isinstance(call_id, str)):
            if parents.get(call_id) is not None:
                found.setdefault(parents[call_id], []).append(stuck_loops.WARNING)
        return found
    return notes


def _names(call) -> Any:
    """The name of the tool a call of a reply is of, as the model wrote it; None for none."""
    function = call.get('function') if isinstance(call, dict) else None
    return function.get('name') if isinstance(function, dict) else None


def reasoning_cut_off(cap: int, marked: bool) -> str:
    """What a person reads of a run failed on a second reply cut off as the model reasoned: the output cap `cap` that
    was sent, or that the host cut it where none was (0); with the sentence on calls written as text where the
    reasoning held them (`marked`)."""
    if cap:
        words = _('The model’s reply was cut off at its length limit of {0} tokens while it was still reasoning, even '
                  'when told so. Raise Maximum reply length, or turn thinking off for this model.').format(cap)
    else:
        words = _('The host cut the model’s reply off at its length limit while it was still reasoning, even when '
                  'told so. Turn thinking off for this model, or use a model with more room for a reply.')
    return calls_as_text(words, marked)


def _said_last(context, owner=None) -> str:
    """The text of the last reply of the agent `owner` that did not fail and said something: a reply that only
    called tools is passed over for the one before it. Empty when no reply of it said anything. A sub-agent's
    messages are under its item in the run's tree, each marked with its owner."""
    dropped = state(context, owner=owner)[2]
    found = ''
    for item in rd.find_all(context.tree(), rd.MESSAGE):
        if item['fields'].get('role') != 'user' and owners.mine(item['fields'], owner) \
                and item['id'].rpartition(rd.MESSAGE + ':')[2] not in dropped:
            text = item['fields'].get('text')
            if isinstance(text, str) and text.strip():
                found = text
    return found


# What follows the last answer of the run's first agent (`_since_answer`): nothing, or only tellings of its
# sub-agents' endings.
NOTHING, TELLINGS = 'nothing', 'tellings'


def _since_answer(context) -> Optional[str]:
    """What came after the last reply of the run's first agent where that reply called nothing and was whole (no
    failure, no note asked of the next, no call of the model's after it: the host's searches and their permit are
    not): `NOTHING`, or `TELLINGS` where only messages telling it that a sub-agent ended came (`subagents.TOLD`).
    None where its last reply is no such answer, or a message of the person's came after it (WP-258)."""
    last, after = None, NOTHING
    for _s, event in context.history():
        if not owners.mine(event):
            continue
        kind = event['type']
        if kind == ev.TEXT_MESSAGE_START and event.get('role') != 'user':
            last, after = event['messageId'], NOTHING
        elif kind == ev.TEXT_MESSAGE_START:
            if subagents.TOLD in _ours(event):
                after = TELLINGS
            else:
                last = None
        elif kind == ev.TEXT_MESSAGE_END and event['messageId'] == last:
            ours = _ours(event)
            if ours.get('status') != COMPLETE or ours.get(AGAIN) or ours.get(INTERRUPTED):
                last = None
        elif kind == ev.TOOL_CALL_START and not (_ours(event).get('hosted') is True
                                                 or _ours(event).get('permit') is True):
            last = None
    return after if last is not None else None


def sent_thinking(wish: Any, details: Any) -> Any:
    """The thinking a request is sent for the run's record's `thinking` (`wish`): the wish where the model's details
    offer it (`providers.thinking_values`, as the chat's menu offers them), else the model's default (None), which it
    is also where the details are not known and where the record asks for it by name (`records.MODEL_DEFAULT`)."""
    if wish == MODEL_DEFAULT:
        return None
    if details is None or wish is None:
        return None
    return wish if any(wish is value or (isinstance(wish, str) and wish == value)
                       for value in thinking_values(details)) else None


def ready_writer(app, context, target, asked: WireOptions, spent, cancel) -> Any:
    """The model of `target` ready to write a summary (`agent.summary.Writer`), its request sent with `asked` and the
    settings' size of context for it; `agent.summary.Unmade` where it cannot be asked (`chat_run.check_target`)."""
    try:
        _host, connection, _sees, details = check_target(app, target, asked, cancellable=cancel,
                                                         access=getattr(context, 'plan_access', None), action='summary',
                                                         led=getattr(context, 'led', None))
        wire, sizes = with_sizes(app, connection, target['model'], details, asked, context.settings, cancel)
    except RequestCancelled:
        raise
    except (ValueError, ProviderError) as exc:
        host = app.storage.get_host(target['hostId']) if target.get('hostId') else None
        return summaries.Unmade(str(exc) or _('Error occurred.'), fallback=not host or host.get('provider') != 'chatgpt')
    return summaries.Writer(connection, target['model'], details, wire, sent_thinking(False, details), spent,
                            window_of(connection, details, wire, sizes).limit)


def other_writer(app, context, target, spent, cancel) -> Any:
    """`ready_writer` of another model than the session's own: loaded as its own settings say, no more asked of it than it
    writes; `Unmade` too where its context is not known."""
    by = ready_writer(app, context, target, WireOptions(), spent, cancel)
    if not isinstance(by, summaries.Writer):
        return by
    if by.limit is None:
        # Sent with no size of its own, a host that sets it per request would cut the older part and not say so.
        return summaries.Unmade(_('Its context is not known: give the model its Context Size in Manage Models.'))
    by.most = contexts.most_written(by.details, by.wire.sent_fallbacks())
    return by


def fullness(context, messages: list, tools: Optional[list], limit: Optional[int],
             output: int = 0, most: Optional[int] = None, page_tokens: int = 0, owner=None,
             source: Optional[str] = None) -> contexts.Fullness:
    """How full a request of `messages` and `tools` makes the model's context of `limit` tokens, the one it is
    loaded with (None where not known; `source`, where that comes from; `most`, the most it takes, only told),
    `output` kept for its reply: the estimate, made truer by what the host counted of the run's request before
    (`agent.context.measure`), since its latest summary or trimming; with no count since, by how much higher the
    host counted than the estimate before it.
    `Fullness.used` and `.limit` are what summarising asks. A PDF's page is counted at `page_tokens`, the host's
    type's figure. What the host counted is of the agent `owner`'s requests (`agent.owner`)."""
    previous, scale = _counted(context, owner=owner)
    return contexts.measure(messages, tools, limit, output, previous, most, scale, page_tokens, source,
                            contexts.near_share(context.settings))


def _counted(context, owner=None) -> tuple:
    """(the estimate and the host's count of the latest request of the agent `owner` counted since its latest summary
    or trimming of old results (`agent.trimming`), each of which makes the request unlike the one counted, or None; where
    none, how much higher the host counted its latest request before it, `agent.context.ratio`)."""
    since: list = []
    earlier: list = []
    for _s, event in context.history():
        if _is_summary(event, owner=owner) or _is_summary(event, owner=owner, name=ev.TRIMMED):
            earlier += since
            since = []
        elif event['type'] == ev.TEXT_MESSAGE_END and owners.mine(event, owner):
            since.append(_ours(event))
    previous = contexts.before(since)
    return previous, 1.0 if previous is not None else contexts.ratio(contexts.before(earlier))


def _over_http(connection):
    """A stretch's `connection` for a request that is no reply of the run's own conversation (a summary, an answer to a
    server's question): on a ChatGPT plan it goes over HTTP, and not on the run's own WebSocket (`chatgpt_lines`)."""
    return replace(connection, seat=None) if connection.kind == 'chatgpt' else connection


def _loaded(connection, model: str, cancel) -> Optional[int]:
    """The context the host says `model` is loaded with now (Ollama's running models, `/api/ps`); None where it
    lists no such model or no size, or cannot be asked. Asking loads nothing."""
    def same(name):
        return isinstance(name, str) and (name == model or name == f'{model}:latest' or f'{name}:latest' == model)
    try:
        listed = connection.running(timeout=5, cancellable=cancel)
    except (ProviderError, ValueError, TypeError, AttributeError):
        return None
    for entry in listed if isinstance(listed, list) else ():
        if isinstance(entry, dict) and (same(entry.get('name')) or same(entry.get('model'))):
            length = entry.get('context_length')
            return length if type(length) is int and length > 0 else None
    return None


def _near_before(context, owner=None) -> bool:
    """Whether the request before of the agent `owner`, since its latest summary, was in the last part of the context
    already: its warning is not given again until a request falls below and crosses once more."""
    kept = [ours[CONTEXT] for ours in _since_summary(context, owner=owner) if isinstance(ours.get(CONTEXT), dict)]
    return bool(kept) and contexts.was_near(kept[-1], contexts.near_share(context.settings))


def kept_window(context, owner=None) -> Optional[int]:
    """The context the latest request of the agent `owner` was measured against, as its reply's end keeps it
    (`CONTEXT`'s `limit`); None where it was not known, or no request was measured."""
    kept = None
    for _s, event in context.history():
        if event['type'] == ev.TEXT_MESSAGE_END and owners.mine(event, owner):
            figures = _ours(event).get(CONTEXT)
            if isinstance(figures, dict):
                limit = figures.get('limit')
                kept = limit if type(limit) is int and limit > 0 else None
    return kept


def kept_caller(context, target) -> Caller:
    """The caller of calls made after the stretch's replies, where the stretch's context is not at hand (a recipe's
    check, `agent.player`): the model of `target`, or for the run's first agent the model the log last says a stretch
    was asked of (`events.STRETCH_MODEL`, WP-289), whether it sees images not known, and the context its last request
    was measured against (`kept_window`), read from the log with no host asked."""
    from ..run_words import stretch_model
    owner = owners.of(context)
    if owner is None:
        for _s, event in context.history():
            target = stretch_model(event) or target
    return Caller(target['hostId'], target['model'], None, kept_window(context, owner=owner))


def _is_summary(event: dict, owner=None, name: str = ev.SUMMARY) -> bool:
    """Whether an event is a summary of the agent `owner`; with `name` `events.TRIMMED`, a trimming of its old results."""
    return event['type'] == ev.CUSTOM and event.get('name') == name and owners.mine(event, owner)


def _since_summary(context, owner=None) -> list:
    """Tureen's metadata on the ends of the messages of the agent `owner` since its latest summary, in order: what
    the host counted of a request before the summary is no measure of one after it."""
    ends: list = []
    for _s, event in context.history():
        if _is_summary(event, owner=owner):
            ends = []
        elif event['type'] == ev.TEXT_MESSAGE_END and owners.mine(event, owner):
            ends.append(_ours(event))
    return ends


def summarised(context, owner=None, name: str = ev.SUMMARY) -> Optional[str]:
    """Why the latest summary of the agent `owner` was made (its `reason`), when it was made
    since its last turn began; None when a turn began since, or it made none. A request that does not fit right after
    a summary is not summarised again; one after a refusal's summary is that turn's request tried again. With `name`
    `events.TRIMMED`, the same of its latest trimming of old results."""
    found = None
    for _s, event in context.history():
        if event['type'] == ev.STEP_STARTED and owners.mine(event, owner) and turn_of(event.get('stepName')):
            found = None
        elif _is_summary(event, owner=owner, name=name):
            value = event.get('value')
            found = value.get('reason') if isinstance(value, dict) else summaries.FULL
    return found


def _since_compact(context, found, owner=None, trimmed: Optional[int] = None) -> tuple:
    """What Autocompact goes by of the compact before it of the agent `owner`, read from the log (WP-339): (whether one
    failed and no request was sent since, the tokens the request must have grown from, or None). After one that failed,
    asked for or not, those of the first request sent since; else those the latest summary `found` says the request came
    down to (`tokens.after`), whichever run of the session made it; or those the newest trimming of old results since that
    summary did, `trimmed` (`agent.trimming.left`)."""
    failed, sent = False, None
    for _s, event in context.history():
        if _is_summary(event, owner=owner) or _is_summary(event, owner=owner, name=ev.TRIMMED):
            failed, sent = False, None
        elif _compact_state(event, owner) == ev.COMPACT_FAILED:
            failed, sent = True, None
        elif failed and sent is None and event['type'] == ev.TEXT_MESSAGE_END and owners.mine(event, owner):
            sent = (_ours(event).get(CONTEXT) or {}).get('tokens')
    if failed:
        return sent is None, sent
    return False, trimmed if trimmed is not None else summaries.left(found)


def _compact_state(event: dict, owner=None) -> Optional[str]:
    """The state an event of the agent `owner` says a compact came to (`events.COMPACT`); None for any other event."""
    if event['type'] != ev.CUSTOM or event.get('name') != ev.COMPACT or not owners.mine(event, owner):
        return None
    return (event.get('value') or {}).get('state')


def _said_fixed(context, owner=None) -> bool:
    """Whether the run's log says already that Autocompact does nothing for the agent `owner`."""
    return any(_compact_state(event, owner) == ev.COMPACT_FIXED for _s, event in context.history())


def _summarised_in(context, number: int, owner=None, name: str = ev.SUMMARY) -> bool:
    """Whether a summary of the agent `owner` was made since its turn `number` first began: its request was tried
    again after one. With `name` `events.TRIMMED`, whether its old results were trimmed since."""
    began = False
    for _s, event in context.history():
        if (event['type'] == ev.STEP_STARTED and event.get('stepName') == f'{TURN} {number}'
                and owners.mine(event, owner)):
            began = True
        elif began and _is_summary(event, owner=owner, name=name):
            return True
    return False


def capped(context, connection, wire, details, window) -> WireOptions:
    """`wire` with the output cap (`agent.context.output_cap`) of the run's `agent.max_output_tokens`, for the model
    of `details` loaded with `window`, as its maximum output tokens (`num_predict`); with none where there is no
    cap."""
    takes = 'num_predict' not in connection.model_capabilities(details).left_out
    share, ceiling = contexts.auto_output(context.settings)
    cap = contexts.output_cap(context.settings.get(MAX_OUTPUT), window, details, takes, share, ceiling,
                              wire.sent_fallbacks())
    options = {key: value for key, value in (wire.options or {}).items() if key != 'num_predict'}
    if cap is not None:
        options['num_predict'] = cap
    return replace(wire, options=options)


def _fixed(stretch) -> int:
    """The tokens every request of the stretch holds, by estimate: its system prompt and its tools."""
    return contexts.estimate([{'role': 'system', 'content': stretch.wire.system or ''}], stretch.wire.tools)


def project_note_in(context) -> Optional[dict]:
    """The value of the run's newest `events.PROJECT_NOTE`, once it has one; None for none."""
    return next((event['value'] for _s, event in reversed(context.history()) if event['type'] == ev.CUSTOM and event.get('name') == ev.PROJECT_NOTE), None)


def _refused_at(context) -> Optional[int]:
    """The tokens of the request its host refused as too long, where the run's earlier work was summarised for that and no turn began since; None else."""
    found, made = None, False
    for _s, event in context.history():
        if event['type'] == ev.STEP_STARTED and owners.mine(event, None) and turn_of(event.get('stepName')):
            found, made = None, False
        elif (_is_summary(event) or _is_summary(event, name=ev.TRIMMED)) and (event.get('value') or {}).get('reason') == summaries.REFUSED:
            made = made or event.get('name') == ev.SUMMARY
            found = found if found is not None else (event['value'].get('tokens') or {}).get('before')
    return found if made and type(found) is int else None


def _note_tokens(text: str) -> float:
    """What the note of a project's plan adds to a request, by estimate, joined as it is to the message before it (`chat_run._joined`)."""
    return len(json.dumps(f'\n\n{text}', ensure_ascii=False).encode('utf-8')[1:-1]) / contexts.RESULT_BYTES_PER_TOKEN


def _held(context, stretch) -> int:
    """The tokens every request of the stretch holds whatever is summarised: `_fixed`, and for the run's first agent the note of the project's plan, which is
    made anew after a summary (WP-467)."""
    value = project_note_in(context) if owners.of(context) is None else None
    return _fixed(stretch) + (math.ceil(_note_tokens(value['content'])) if value is not None else 0)


def no_room(figures: dict, needs: int, began: bool = False) -> str:
    """What a person reads of a run that was not begun, or that `began` and went no further after a summary of its work, since its model's context has no room for
    the note of the project's plan it works on (`figures`, `AgentKind._note_room`'s), which `needs` so many tokens at the least."""
    return '\n'.join([
        _('The run ended after its earlier work was compacted: the model’s context has no room for what the agent has to be told of the project’s plan.')
        if began else
        _('The run’s first request was not sent: the model’s context has no room for what the agent has to be told of the project’s plan.'),
        _('Context: {0} tokens. Instructions: about {1}. Tools: about {2}. Earlier conversation: about {3}. Your message with what is attached: about {4}. '
          'Kept for the reply: {5}. Kept for a tool’s result: {6}. Needed for the project’s plan: at least {7}.').format(
              figures['context'], figures['instructions'], figures['tools'], figures['conversation'] + figures['ownPlan'] + figures['notes'], figures['message'],
              figures['output'], figures['resultShort'], needs),
        _('What would help: fewer tools, the agent Small Model, or a model with a larger context.')])


def too_large(found: contexts.Fullness) -> str:
    """What a person reads of a request not sent because it would not fit the model's context."""
    if found.output:
        return _('The next request was not sent: with {0} tokens kept for the reply it would need about {1} tokens, '
                 'and the model’s context holds {2}.').format(found.output, found.used + found.output, found.limit)
    return _('The next request was not sent: it would need about {0} tokens, and the model’s context holds '
             '{1}.').format(found.used, found.limit)


def _waits_on_calls(context) -> bool:
    """Whether the stretch before ended on a question about calls of a round of the agent of `context`
    (`agent.owner`): an approval of its call, or a limit with its calls waiting on it (the turn limit's has none)."""
    asked = context.asked()
    if not asked:
        return False
    owner = owners.of(context)
    mine = {event['toolCallId'] for _s, event in context.history()
            if event['type'] == ev.TOOL_CALL_START and owners.mine(event, owner)}
    return any(item.get('toolCallId') in mine or any(call_id in mine for call_id in _ours(item).get('calls') or ())
               for item in asked)


def abandoned(context) -> bool:
    """Whether the answer that opened this stretch walked away from a pause: the run is then stopped."""
    paused = {item['id'] for item in context.asked() if item.get('reason') == ev.PAUSED}
    return any(entry.get('interruptId') in paused and entry.get('status') == ev.CANCELLED for entry in context.resume)


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of an agent's session: its title; the tools switched on and the editable part of the system
    prompt its last run used, a compact between runs passed over; and each run whose host was asked as its messages: the task and every
    message sent while it worked, each reply with its calls and its model (where a stretch's model is written,
    WP-289, that one), each call's result, each summary of earlier work where it was made (role `summary`), the messages it summarised still there, one of a
    compact that was undone (WP-342) marked `undoneBy` with the id of the run that undid it, and each agent's plan as it last stood
    (role `plan`, `_with_plans`). `runs` are the session's runs as
    `read_session` gives them."""
    encoded = encoder(read_artifact)
    messages: list = []
    record: dict = {}
    from ..run_words import stretch_model, undone
    trees = list(exported_runs(runs))
    gone = undone(trees)
    for tree in trees:
        own = tree['fields'].get('request') or {}
        if own.get('kind') != rec.COMPACT:  # which has no tools and no system prompt of the session's
            record = own
        target = own.get('target')
        # Each reply's model: the record's, else from where the log says a stretch's model (WP-289), in its place.
        model = {'model': target['model']} if isinstance(target, dict) and target.get('model') else {}

        def custom(fields, model=model):
            taken = stretch_model(fields)
            if taken is not None:
                model['model'] = taken['model']
            return summary_message(fields)
        made = _with_plans(tree, transcript(tree, encoded, lambda text, thinking, metadata, model=model: dict(
            role='assistant', **model, content=text, thinking_content=thinking, response_metadata=metadata),
            custom))
        if tree['fields'].get('taskId') in gone:
            for message in made:
                if message['role'] == 'summary':
                    message['undoneBy'] = gone[tree['fields']['taskId']]
        messages += made
    system = record.get('system')
    if system is None:
        resolved = (record.get('settings') or {}).get(presets.stored(record.get('preset')).prompt)
        system = resolved.get('value') if isinstance(resolved, dict) else None
    return dict(id=session['id'], title=session['title'], kind=KIND, created_at=session['created_at'],
                updated_at=session['updated_at'], tools=presets.tool_names(record.get('tools')) or [],
                system=system if isinstance(system, str) else None, messages=messages)


def _with_plans(tree: dict, made: list) -> list:
    """A run's messages as export writes them (`made`) with each agent's plan as it last stood (WP-265), once, as a
    message of the role `plan`: a line a step, its mark and its text (`run_words.plan_lines`), and the plan as written
    (`plan`); a sub-agent's, marked with its name, after its last message, the run's first agent's after the run's."""
    from ..run_words import agents, plan_lines, plan_of
    for agent in agents(tree):
        content = plan_of(agent.items, agent.id)
        if content is not None:
            at = max((index for index, message in enumerate(made) if message.get('agent') == agent.name),
                     default=len(made) - 1)
            made.insert(at + 1, dict(role='plan', agent=agent.name, content='\n'.join(plan_lines(content)),
                                     plan=plans.written(content)))
    content = plan_of(tree['children'])
    if content is not None:
        made.append(dict(role='plan', content='\n'.join(plan_lines(content)), plan=plans.written(content)))
    return made


class _Answer:
    """A turn's reply that called nothing: the run's answer, unless a message came meanwhile; with its message's id."""

    def __init__(self, text, message_id=None):
        self.text = text
        self.message_id = message_id


# What `AgentKind._full` gives for a request that would not fit a context only assumed, where a summary cannot help, and
# `_early` where none is made early: it is sent as it is.
GOES = object()
# Whose context the room for the note of a project's plan was reckoned for (`AgentKind._note_window`): the model's that is asked now, as known or as an earlier run
# learned it, or the model's that goes on once the plan is approved; or what is left of it by a request its host refused (`AgentKind._refused_within`).
STRETCH, EARLIER, OTHER, WITHIN = 'model', 'earlierRun', 'orchestrator', 'refused'
# The tokens of a result a note in short leaves room for.
SHORT_RESULT = 256
# How many times a host is asked to count the requests of one turn (`AgentKind._exact`).
COUNTS = 2


class _TooLong:
    """A turn whose request the host refused as too long for the model's context, with what it said."""

    def __init__(self, error):
        self.error = error


class _Stretch:
    """What one stretch knows as it goes: the model, its details, the context it has (`window`, None where not
    known), the host's name, what was spent, and whether the host has been asked in the run yet (`first`) and since
    when."""

    def __init__(self, context, target, connection, host_name, sees, tools, wire, spent, details, sizes):
        self.target, self.connection, self.host_name, self.tools, self.wire = target, connection, host_name, tools, wire
        self.model = target['model']
        self.sees = sees
        self.spent = spent
        self.details = details
        able = connection.model_capabilities(details)
        # A host that sets the context per request (Ollama) is asked once a stretch, after the run's first request
        # has loaded the model, what it is loaded with, where its details do not say (`agent.context`).
        self.lists_running = bool(able.running_models and able.context_size) and hasattr(connection, 'running')
        self.sizes = sizes  # the settings' sizes of context (`with_sizes`); `wire` is sent with the one given already
        self.window = window_of(connection, details, wire, sizes)
        self.output = (wire.options or {}).get('num_predict') or 0
        self.first = context.first
        self.asked_loaded = False
        self.own_asked = False  # the stretch's own model was asked by this agent: a summary may ask another (WP-340)
        self.asked_at: Optional[float] = None
        self.form = blocks.TOOL  # the model's edit format (`AgentKind.edit_form`)
        self.folder_skills: dict = {}  # what the run's folder keeps of skills by name (`AgentKind._folder_skills`)
        # Autocompact: the size below which a request is not measured for it again, after the summary it was built from
        # (`AgentKind._early`), so that a run past the share with too little to win does not read its history each turn.
        self.early: tuple = (None, 0)
        # What the host counted of a turn's requests (`AgentKind._exact`): the turn, how many times it was asked, and the
        # messages and tools of the last with their count, None for one that did not come.
        self.turn = 0
        self.counts: tuple = (0, 0, None, None)
        self.prompt: tuple = (None, None)  # the system prompt last sent, and its number in the run (`AgentKind._kept`)
        self.telling = False  # the request only tells the parent, after its answer, that a sub-agent ended
        self.works: Optional[tuple] = None  # the plan and the project whose note each request is to have (`AgentKind._note_due`)
        # The newest version of that plan's document whose sections of the run's tasks were looked at, with the numbers of these (`AgentKind._give_news`), and the hashes of them by then.
        self.looked: Optional[tuple] = None
        self.prints: Optional[project_news.Prints] = None
        self.own_due = False  # the run was not given the session's plan yet, nor a sub-agent the document it is handed (`AgentKind._give_plan`)
        self.looks: Any = None  # what the request that its last reply answered held of plans (`_Request.looks`)
        self.previewed = False  # it is none of a run, but of a preview, which asks no host (`AgentKind.preview`)

    @property
    def caller(self) -> Caller:
        """The model whose calls these are, with the context it has now: what its results are measured by; and, where it may change a project's plans, how much of one it can rewrite in the request as it is
        sent (`tools.plan_rewrite`), and where it is offered the session's document to write, how much of that: each in a member of its own, since a review and a sub-agent change no
        plan of the project, and are to read one of any length."""
        changes, writes = WRITE_PROJECT_PLAN in self.tools.names(), plan_document.NAME in self.tools.offered()
        most = most_rewritten(self.window.limit, _fixed(self), self.output) if changes or writes else None
        return Caller(self.target['hostId'], self.model, self.sees, self.window.limit, rewrites=most if changes else None, rewrites_own=most if writes else None)


@dataclass(frozen=True)
class _Request:
    """The next request, built before it is sent: its messages, what its reply's end says however it ends (`base`),
    its size against the context, and what the log says it is to do (requests failed running, `again`)."""
    messages: list
    base: dict
    size: contexts.Fullness
    failed: int
    again: Any
    notes: Any  # what the model is told after its replies (`told`), for a summary's cut to read the same messages
    given: Any  # what the host is given of what the replies carried (`carried_for`), for the cut to measure the same
    found: Any  # the latest summary it is built from (`agent.summary.Summary`), or None
    trimmed: Optional[int]  # what the newest trimming since that summary left (`agent.trimming.left`), or None
    warn: Any  # the call a stuck loop's warning is sent for with it, for it to be built again
    citable: Citable  # the PDFs it holds, which its reply may cite
    looks: PlanLooks  # what it holds of the plans of the run's project, and of the agent's own, which its reply's calls go by
    gave: tuple  # the same, each piece with what it came from (`chat_run.context_of`): (the facts, the call's id or the note's origin)
    noted: dict  # the notes of the project's plan it holds (`events.PROJECT_NOTE`), by their runs, in their order
    news: tuple  # the news of it that it holds (`events.PROJECT_NEWS`), in their order: (the run's id, the value)


class Previewed(NamedTuple):
    """What the next run would begin with (`AgentKind.preview`)."""
    prompt: Prompt
    planning: bool
    target: dict
    asks_first: tuple  # the kinds of part the run would ask about before it reads what they are made of, which is not read
    unknown: bool  # the list of skills goes by details of the model that are not held, and its host was not asked
    plan: Optional[dict] = None  # the note of the project's plan it would be given (`AgentKind._previewed_plan`); None for none


def _calls_tools(connection, details) -> bool:
    """Whether a model may call tools, as far as is known."""
    return bool(connection.model_capabilities(details).tools) and supports(details, 'tools') is not False


class AgentKind(RunKind):
    """An agent's run: the orchestrator, named by the record's `target` or bound to the role `orchestrator`,
    asked with the run's tools until it answers (see the module). A message sent while it works is taken, and a
    pause, at the safe point between turns.

    Constructed with the application's context, for its hosts, providers, model claims, settings, tools and
    executor."""
    name = KIND
    steerable = True
    pausable = True
    # Whether the run may have the tools of sub-agents (`agent.subagents`, WP-257): an agent's run, never a recipe's.
    offers_agents = True

    def offers_skills(self, record: dict) -> bool:
        """Whether the run of `record` is offered skills (`agent.skill_list`, WP-298): an agent's run is, those that are
        on, unless its record switches them off (`skill_choice`)."""
        return skill_choice.is_on(record.get('skills'))

    def offers_memory(self, record: dict) -> bool:
        """Whether the run of `record` has the notes kept between sessions (`agent.notes`, WP-374): an agent's run, unless
        its record or the setting switches them off; never a recipe's."""
        return self.offers_agents and session_notes.is_on(record, self.settings)

    def skills_named(self, record: dict) -> Optional[list]:
        """The names of the only skills the run of `record` is offered; None for no such bound, an agent's run's."""
        return None

    def compacts(self, record: dict) -> bool:
        return True  # before its next request (`_compact_asked`)

    def released(self, task_id: str) -> None:
        released(task_id)  # a server's question it held (WP-159)

    def __init__(self, context):
        self.app = context
        db = context.storage.db
        self.settings, self.skills = db.settings, db.skills

    def check(self, record):
        # A preset is still taken from a client of before (`agent.presets`), and read where nothing names the tools.
        if 'preset' in record and record['preset'] not in presets.PRESETS:
            raise rec.InvalidRequest(f"preset: {record['preset']!r} is not a preset", ('preset',))
        names = record.get('tools') or []
        if len(set(names)) != len(names):
            raise rec.InvalidRequest('tools: a tool is named more than once', ('tools',))
        chosen = record.get('agentRecipes') or []
        if len(set(chosen)) != len(chosen):
            raise rec.InvalidRequest('agentRecipes: a recipe is named more than once', ('agentRecipes',))
        if len(skill_choice.loads(record)) > skill_choice.MOST_LOADS:
            raise rec.InvalidRequest(f'loadSkills: at most {skill_choice.MOST_LOADS} skills are loaded by name for a run',
                                     ('loadSkills',))

    def fill(self, record, session):
        """The run's tools, system prompt, thinking, speed, Reply Detail, folders, the recipes its sub-agents may run
        (`agentRecipes`), what is chosen of skills (`skills`) and whether it has notes (`memory`), fixed as it starts: the request's; else, in an agent's
        session, the session's settings' (`presets.requested`); else the default (`presets.default_tools`, with the
        loop's own tools it has on: the plan, the tools of sub-agents and the one that writes a skill) of the preset the request or the session names
        (old data, `presets.stored`), or the one default; the system prompt then left out (its setting is read from the
        run's settings), thinking at the model's default, Standard speed, Automatic detail, no folder, no recipe and nothing chosen of
        skills. The folders are taken together: a request that names one names the run's. Where the run has no working
        folder, the file tools are left out of what came from the session or a default; one the request itself names is
        refused (`refuse`). The record keeps no preset."""
        given = presets.requested(session['settings']) if session is not None and session['kind'] == KIND else {}
        filled = {key: value for key, value in record.items() if key != 'preset'}
        if 'folder' not in filled and 'allowedFolders' not in filled:  # the folders go together
            filled.update({field: given[field] for field in ('folder', 'allowedFolders') if field in given})
        if 'tools' not in filled:
            tools = given['tools'] if 'tools' in given else presets.default_tools(
                presets.stored(record.get('preset') or given.get('preset')), self.app.tools,
                containment=self._mode(), agents=self.offers_agents)
            filled['tools'] = presets.file_tools_left_out(tools, self.app.tools, presets.works_in_folders(filled))
        if 'system' not in filled and 'system' in given:
            filled['system'] = given['system']
        if 'thinking' not in filled:
            filled['thinking'] = given.get('thinking', MODEL_DEFAULT)  # unless the request or the session says
        for name in ('speed', 'verbosity'):
            if name not in filled and name in given:
                filled[name] = given[name]
        if 'agentRecipes' not in filled and 'agentRecipes' in given:
            # The session's: one deleted or made a list of steps since it was chosen is left out, the run starting
            # with those that remain (the request's own are refused instead, `refuse`).
            filled['agentRecipes'] = [recipe_id for recipe_id in given['agentRecipes']
                                      if self._prompt_recipe(recipe_id)]
        if 'skills' not in filled and 'skills' in given:
            filled['skills'] = given['skills']
        if 'memory' not in filled and 'memory' in given:
            filled['memory'] = given['memory']
        if project_words.FIELD not in filled and project_words.FIELD in given:
            filled[project_words.FIELD] = given[project_words.FIELD]
        filled.update(self.hour_hosts())
        return filled

    def hour_hosts(self) -> dict:
        """What the record of a run that starts now keeps of the hosts' switches for a cache kept an hour (WP-350):
        `cacheHourHosts`, the ids of those that have it on, or nothing where none has. Every host's, since a run may ask
        several (the planner's, a role's, a sub-agent's, whose record has its parent's)."""
        found = [host['id'] for host in self.app.storage.get_all_hosts() if host.get('cache_hour')]
        return {'cacheHourHosts': found} if found else {}

    def begin(self, record, message, profile):
        """A skill named at the message's head, `/NAME the task`, taken off it and loaded for this run
        (`agent.by_name`, WP-304); any other message as it was typed. An outside MCP client's task (`mcp.agent_runs`)
        is taken as it is, slash and all: which skills a run loads is the person's to say, and the agent's."""
        if profile == 'mcp':
            if any(name in NEVER_OUTSIDE for name in record.get('tools') or ()):  # nor its agent's (WP-366, WP-370)
                record = dict(record, tools=[name for name in record['tools'] if name not in NEVER_OUTSIDE])
            return Begun(record, message)
        return by_name.begun(record, message, self.settings, self.skills, self.app.executor)

    def refuse(self, record, settings):
        """Why the run cannot start, in words; None when it can. Its tools are those an agent's run may name
        (`presets.sources`, and the loop's own where the kind offers them), and its recipes saved prompt recipes; a run
        with a working folder, or one that names a file tool, needs a folder a granted folder holds (`_unfoldered`)."""
        registry = self.app.tools
        registered = set(registry.listed(presets.sources(agents=self.offers_agents)))
        for name in record.get('tools') or []:
            if name not in registered:
                return _('There is no tool named {0}.').format(name)
        for recipe_id in record.get('agentRecipes') or []:
            if not self._prompt_recipe(recipe_id):
                return _('{0} is not the id of a saved prompt recipe, so this run cannot offer it to its '
                         'sub-agents.').format(recipe_id)
        if presets.works_in_folders(record) or presets.file_tools(record.get('tools'), registry):
            return self._unfoldered(record)
        return None

    def _prompt_recipe(self, recipe_id) -> bool:
        """Whether `recipe_id` is the id of a saved prompt recipe."""
        store = self.recipe_store()
        row = store.get(recipe_id) if store is not None else None
        return row is not None and isinstance(row['document'], dict) and \
            recipes.form(row['document']) == recipes.PROMPT

    def recipe_store(self) -> Any:
        """The saved recipes (`recipe_store.RecipeDatabase`), where the application has an engine; else None."""
        return getattr(getattr(self.app, 'engine', None), 'recipe_store', None)

    def _unfoldered(self, record) -> Optional[str]:
        """Why a run that works in a folder cannot start in the one its record names: it names none, or one no granted
        folder holds (as `agent_folders.holding` finds it) nor any granted for the run alone (`runGrants`, WP-184); None
        when it can. A recipe's run that works in a folder is refused with these words too (`agent.player`)."""
        folder = record.get('folder')
        if not folder:
            return _('A run with tools for files and commands works in a folder, and none was chosen. Choose one of '
                     'the granted folders as its working folder.')
        store = self.app.executor.folders
        grants = paths.grants_of_run(record, store)
        if not os.path.isabs(folder) or store is None or \
                paths.Folders(granted=tuple(grants), own=store.own(), workspace=store.workspace()).where(folder).grant \
                is None:
            return _('{0} is not a granted folder, so a run cannot work in it.').format(folder)
        return None

    def _mode(self) -> Any:
        """The mode commands are in, as the daemon decided it (`Engine.containment`); None where nothing did."""
        engine = getattr(self.app, 'engine', None)
        return getattr(engine, 'containment', None)

    def tools(self, record):
        """The tools the run offers the model as it starts: those its record switches on; over the most outside
        tools a run may send, `find_tools` and `call_tool` in their place (`tools.finding`); without `edit` where the model the record
        names edits in blocks (`edit_form`). A run bound by role learns its model only as it runs: its list here keeps
        `edit`, though the model is not sent it in the block form. A run's list of skills is not taken yet, so
        `spawn_agent` is as in a run with none; and the project it is in is not known by its record, so `remember` is as in a run
        in none, and the tool that reads a project's plans is not there."""
        tools = self.tool_set(record).putting([subagents.SpawnAgent(self.app, self.settings, skills=False)])
        if not self.offers_skills(record):
            tools = tools.without((create_skill.NAME,))
        target = record.get('target')
        form = self.edit_form(record, target) if isinstance(target, dict) else blocks.TOOL
        tools = _formed(finding.searching(tools, finding.over(tools, record.get('settings'))), form)
        return agui_tools(tools.wire_tools()) or None

    def edit_form(self, record, target) -> str:
        """How the run's model states a change to a file (WP-181, C8): its own `edit_format` (`model_settings`), read
        as each stretch starts, for a run with a working folder; `tool` for any other run."""
        if not presets.works_in_folders(record):
            return blocks.TOOL
        return blocks.form_of(self.settings.model_setting(target['hostId'], target['model'], blocks.KEY,
                                                          blocks.TOOL))

    def left_out(self, record, events):
        """The names of the tools of the outside servers this run left out (`tools.starting`): no longer offered."""
        return starting.left_out_names(self.app.tools, events)

    def title(self, record, message):
        return chat_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def _reads_resources(self) -> bool:
        """Whether an outside MCP server that is on has its resources switched on, now (WP-366)."""
        servers = getattr(self.app, 'outside_tools', None)
        return servers is not None and bool(servers.readable())

    def tool_set(self, record, profile=None, in_project=False):
        """The run's set: the tools its record switches on that are registered now, and every other registered tool
        switched off; of the tools a run may name (`presets.listed`), so the OS tools only in a run with a working
        folder, and `shell` there only where commands can run. A name no longer registered or not listed is left out,
        and a call to it is settled as unknown. The plan's one switch, `update_plan`, brings `write_plan` and
        `draw_diagram` with it (`presets.with_document`, WP-330, WP-401). `read_resource` is left out, neither offered nor known, in a run with no server
        whose resources are switched on, so that such a run pays nothing for it, and `notify` while its switch is off
        (WP-372), and those of the notes kept between sessions while the run has none (`offers_memory`, WP-374); and all of
        these, the tools that keep something in the library and the one that writes a skill (`NEVER_OUTSIDE`) in one of an outside client's (`profile`),
        whatever its record names (WP-366, WP-370). `project_plans`, the two that change those plans and the one that draws the project's diagrams, which are under its
        switch, are left out as `read_resource` is, unless the run began in a project (`in_project`, WP-466), which its record does not say."""
        registry = self.app.tools
        mode = self._mode()
        registered = presets.listed(registry, presets.has_shell(mode), mode, agents=self.offers_agents,
                                    folder=presets.works_in_folders(record))
        if profile == 'mcp':
            registered = [name for name in registered if name not in NEVER_OUTSIDE]
        else:
            if READ_RESOURCE in registered and not self._reads_resources():
                registered.remove(READ_RESOURCE)
            if NOTIFY in registered and not self.settings.resolve_global(NOTIFY_AGENT_MESSAGE, 'agent').value:
                registered.remove(NOTIFY)
            if not self.offers_memory(record):
                registered = [name for name in registered if name not in presets.MEMORY_TOOLS]
            if not in_project:
                registered = [name for name in registered if name not in (PROJECT_PLANS, *PLAN_CHANGES)]
        on = [name for name in presets.with_document(presets.run_tools(record, registry)) if name in registered]
        return registry.tool_set(on, off=[name for name in registered if name not in on])

    def run(self, context):
        """One stretch; what was sent to the run meanwhile is taken before it ends, a pause too, so that it is in the log. A run with
        the tools of sub-agents on has them for the stretch (`agent.subagents.Agents`): those working when the stretch
        before ended go on first, and each is brought to its end before the stretch's (`Agents.settle`): to its safe
        point where the stretch ends to ask, else stopped."""
        if abandoned(context):
            return context.cancelled()
        try:
            with self.following(context):
                outcome = self._worked(context)
        except Paused:
            self._take_all(context)  # what was sent as the sub-agents came to rest and git was asked
            raise
        self._take_all(context)
        return outcome

    @staticmethod
    def _take_all(context):
        """Take what was sent to the run, and what comes as that is written: once it has ended to wait, nothing more is."""
        while context.steering():
            pass

    def _worked(self, context):
        """The stretch, with the run's sub-agents brought to their end where it has the tools of them (see `run`)."""
        if not (self.offers_agents and subagents.delegates(context.request)):
            return self._stretch(context)
        agents = subagents.Agents(self, context)
        try:
            agents.read()
            outcome = self._stretch(agents.parent)
        except Paused:
            # A child that asked as the pause was taken: the stretch ends with its questions alone, the pause dropped.
            asked = agents.settle(None, waiting=True)
            if asked is None:
                raise
            outcome = asked
        except subagents.Asking:
            # `Agents.gate` raised it on a question open, which `settle` keeps whatever comes after.
            outcome = agents.settle(None, waiting=True)
            if outcome is None:
                raise RuntimeError(f'The agents of run {context.task_id} were to ask and nothing was asked')
        except BaseException:
            agents.settle(None, waiting=False)
            raise
        else:
            outcome = agents.settle(outcome, waiting=isinstance(outcome, Ask))
        return outcome

    @contextmanager
    def following(self, context):
        """While a stretch of the run works, what commands and git change in its repository is followed (WP-376,
        `file_changes`): which files differ is asked once before the run's first request, and once as each of its
        stretches ends, however it ends. Only for a run with a tool that may change files unseen (`shell`, `command`
        or `git`) and a repository at the top of its working folder. One that could not be read, or not in time, is
        kept as such and not asked again for the run. The run goes on whatever fails here."""
        found = self._repository(context)
        if found is not None and context.first:
            self._look(context, found, first=True)
        try:
            yield
        finally:
            if found is not None:
                self._look(context, found, first=False)

    def _repository(self, context) -> Optional[tuple]:
        """The git tool and the run's folders, where its repository is followed (`following`); else None."""
        record = context.request
        if not presets.works_in_folders(record) or not record.get('folder'):
            return None
        try:
            tool = self.app.tools.get(git_tool.Git.name)
            if not isinstance(tool, git_tool.Git) or not {presets.SHELL, presets.COMMAND, presets.GIT}.intersection(
                    self.tool_set(record, context.profile).names()):
                return None
            folders = self.app.executor.run_folders(context)
            return (tool, folders) if tool.repository_at(folders) else None
        except Exception:
            log.exception('Whether run %s works in a repository could not be found', context.task_id)
            return None

    def _look(self, context, found: tuple, first: bool) -> None:
        tool, folders = found
        engine, run_id = self.app.engine, context.task_id
        try:
            store = engine.change_store
            if first:
                before = tool.differing(folders)
                engine.write(lambda: store.begin_outside(run_id, before))
            elif store.follows_outside(run_id):
                after = tool.differing(folders)
                paths_changed = store.outside_paths(run_id, after) if after is not None else None
                engine.write(lambda: store.end_outside(run_id, paths_changed))
        except Exception:
            log.exception('What else changed in the repository of run %s could not be kept', run_id)

    def _stretch(self, context):
        """The model is counted in use from here until the stretch ends, however it ends; so is the model that takes
        over in the stretch where its model changes (`_run`, WP-289)."""
        found = self._target(context)
        if isinstance(found, Fail):
            return found
        claims: list = []
        try:
            self._claim(found, claims)
            return self._run(context, found, claims)
        finally:
            for claim in claims:
                claim.release()

    def _claim(self, target, claims: list) -> None:
        """Count the model of `target` in use until the stretch ends, its claim kept in `claims`."""
        host = self.app.storage.get_host(target['hostId'])
        if host is not None:
            try:
                claims.append(self.app.services.models.claim(self.app.connection(host), target['model']))
            except ValueError:
                pass  # an address that is no address: the checks say so

    def _target(self, context):
        """The stretch's model: while the run plans first (`planning`), for its first agent, the model bound to the
        role planner as the run may use it (`_planner`, WP-289), where one is bound; else the orchestrator: the
        record's target, or the role's binding as the run may use it; or the failure."""
        if owners.of(context) is None and self.planning(context):
            found = self._planner(context)
            if found is not None:
                return found
        return self._orchestrator(context)

    def _orchestrator(self, context):
        """The orchestrator's model: the record's target, or the role's binding as the run may use it; or the
        failure."""
        record = context.request
        if 'target' in record:
            return record['target']
        storage = self.app.storage
        try:
            host_id, model = targets.target({}, 'chat', ORCHESTRATOR, storage.get_all_hosts, self.settings,
                                            lambda name: self.app.executor.role(context, name))
        except targets.NoTarget:
            if self.app.executor.binding(context, ORCHESTRATOR) is not None:
                said = _('The model bound to the role orchestrator is not allowed here. Bind an allowed one, or name a '
                         'host and a model.')
            else:
                said = _('No model is bound to the role orchestrator. Bind one, or name a host and a model.')
            return context.fail(said, metadata=ev.tureen_metadata(asked=False) if context.first else None)
        host = storage.get_host(host_id) or {}
        return rec.target(host_id, model, host.get('name'), host.get('hostname'))

    def _planner(self, context):
        """The model bound to the role planner as the run may use it, resolved as a role is for the run (the nearest
        layer, a model chosen for it in the run first); None where none is bound; the failure where the one bound is
        not allowed (WP-289)."""
        storage, executor = self.app.storage, self.app.executor
        try:
            host_id, model = targets.target({}, 'chat', PLANNER, storage.get_all_hosts, self.settings,
                                            lambda name: executor.role(context, name))
        except targets.NoTarget:
            if executor.binding(context, PLANNER) is None:
                return None
            return context.fail(_('The model bound to the role planner is not allowed here. Bind an allowed one, or '
                                  'clear the role.'),
                                metadata=ev.tureen_metadata(asked=False) if context.first else None)
        host = storage.get_host(host_id) or {}
        return rec.target(host_id, model, host.get('name'), host.get('hostname'))

    def _wire(self, context, tools, form=blocks.TOOL):
        record = context.request
        prompt = presets.stored(record.get('preset')).prompt
        editable = record['system'] if 'system' in record else context.settings.get(prompt, DEFAULT_AGENT_PROMPT)
        child = owners.of(context) is not None
        # Each decided from the record's tools switched on (`ToolSet.names`, held back or not), which no stretch of a
        # run changes: the same bytes in every request of it.
        part = subagents.words(child, presets.works_in_folders(record), plans.NAME in tools.names(),
                               words_of(context.settings, DELEGATING_INSTRUCTIONS)) \
            if child or subagents.SPAWN in tools.names() else None
        agents = getattr(context, 'agents', None)
        if part is not None and not child and isinstance(agents, subagents.Agents):
            named = agents.recipes_words()  # the recipes a sub-agent may run, after the parent's words (WP-261)
            part = f'{part}\n\n{named}' if named else part
        # While the run plans first and its plan is not approved (WP-285): its instructions, gone once it is, the
        # one change of the system prompt within a run.
        planning = (plan_first.CHILD if child else plan_first.instructions(
            asks.NAME in tools.names(), self.writes_document(context, tools),
            words_of(context.settings, PLANNING_INSTRUCTIONS))) \
            if self.planning(context) else None
        system = system_prompt(editable if isinstance(editable, str) else '',
                               self._roles(context) if asks_models(tools) else None,
                               self._allowed(context), self._folder_rules(context, form), part,
                               self._project(context), planning,
                               self._skills(context) if tools.source(skill_tools.LOAD) == skill_tools.SOURCE else None,
                               self._own(context), self._notes(context), self._given(context),
                               self._collections(context, tools), self._servers(context), self._plans_told(context, tools))
        return WireOptions(system=system, tools=tools.wire_tools() or None)

    def _folder_rules(self, context, form=blocks.TOOL) -> Optional[str]:
        """The folder's rules for a run with a working folder (`folder_rules`), from the folders its calls are held to
        (`Executor.run_folders`), the edit format's part in the run's `form`; None for a run without one."""
        record = context.request
        if not presets.works_in_folders(record):
            return None
        folders = self.app.executor.run_folders(context)
        kept = None
        if presets.COMMAND in (record.get('tools') or ()):
            # The runner is the daemon's alone (it starts commands through the reaper): asked for here, where a run
            # works, and not as this module loads, which the window's process does too.
            from ..tools import runner
            kept = runner.most(context.settings)
        return folder_rules(folders, self._mode(),
                            blocks.prompt(folders.working) if form == blocks.BLOCK else EDIT_FORMAT, kept)

    @staticmethod
    def _project(context) -> Optional[str]:
        """The project's instructions file as the run kept it, for a run with a working folder
        (`agent.instructions`): read from the log, every agent of the run alike; None where it read none, and for a run
        without one."""
        if not presets.works_in_folders(context.request):
            return None
        return instructions.block(instructions.kept(event for _s, event in context.history()))

    @staticmethod
    def _own(context) -> Optional[str]:
        """The person's own instructions as the run kept them (`agent.own_instructions`), read from the log, every agent of
        the run alike; None where it kept none."""
        return own_instructions.block(own_instructions.kept(event for _s, event in context.history()))

    @staticmethod
    def _given(context) -> Optional[str]:
        """The instructions the session took from its project (`project_words`), from the run's record, a sub-agent's as its
        parent's; None where it has none, and in a run that serves an outside MCP client, as Your Instructions are not sent
        there."""
        if context.profile == 'mcp' or rec.started_for(context.request) is not None:
            return None
        return project_words.block(context.request.get(project_words.FIELD))

    def _collections(self, context, tools) -> Optional[str]:
        """The names of the collections of the project the run began in (`project_words`), from the run's record, a sub-agent's as its
        parent's, for an agent that may search collections, a recipe's run too: they are what its session's project has, and no
        words of the person's. None for a run that serves an outside MCP client, whose record has none."""
        named = tools.names()
        if project_words.SEARCH not in named or context.profile == 'mcp' \
                or rec.started_for(context.request) is not None:
            return None
        return project_words.collections_block(context.request.get(project_words.COLLECTIONS), project_words.LIST in named)

    def _plans_told(self, context, tools) -> Optional[str]:
        """The plans of the project the run began in that were not finished then (`project_words`), from the run's record, so the same bytes in
        every request of it, for each agent that is given them (`presets.given_plans`): a sub-agent too, unless it was started without the
        tool that reads them."""
        if not presets.given_plans(tools.names(), context.request, context.profile):
            return None
        return project_words.plans_block(context.request.get(project_words.PLANS))

    def _servers(self, context) -> Optional[str]:
        """What the agent is told of outside servers (`tools.switched_off`), from the run's log and the agent's record: a sub-agent
        reads of the switches what its parent does. A recipe's tools are its document's, which no panel switches: its agent,
        one run as a sub-agent too, is told of a server left out alone. None in a run that serves an outside MCP client."""
        if switched_off.for_a_client(context):
            return None
        return switched_off.words([event for _s, event in context.history()],
                                  presets.run_tools(context.request, self.app.tools), off=self.offers_agents)

    def _take_switched(self, context, tools) -> None:
        """How many outside tools are switched off, kept in the log as the run begins (`tools.switched_off.take`)."""
        if self.offers_agents:
            switched_off.take(context, self.app, tools)

    def _notes(self, context) -> Optional[str]:
        """The notes of earlier sessions as the run kept them (`agent.notes`), read from the log, every agent of the run
        alike, whichever model it asks; None where it kept none, and for a recipe's, one run as a sub-agent of such a run
        too (`offers_agents`), whose words are its own."""
        if not self.offers_agents:
            return None
        return session_notes.block(session_notes.kept(event for _s, event in context.history()))

    @staticmethod
    def _skills(context) -> Optional[str]:
        """The list of skills as the run kept it (`agent.skill_list`), read from the log; None where it was offered
        none."""
        return skill_list.block(skill_list.kept(event for _s, event in context.history()))

    def _take_skills(self, context, stretch) -> bool:
        """The skills the run is offered, found once, before its first request, and fitted to the context of the model
        that request asks (`agent.skill_list.take`): whether a list was kept now. The run's own thread looks through the
        places (`skills.places`), with no hold and nothing of the store's writer taken."""
        def find():
            read = self.project(context).read(event for _s, event in context.history()) \
                if presets.works_in_folders(context.request) else None
            return offered.offered(offered.everything(self.settings, self.skills).skills, self.skills.rows(), read,
                                   self.skills_named(context.request))
        return skill_list.take(context, find, (context.settings or {}).get(LIST_SHARE), stretch.caller.context,
                               stretch.folder_skills, skill_choice.choices(context.request.get('skills')))

    def _folder_skills(self, context) -> dict:
        """What the deepest granted folder that holds the run's working folder keeps of skills by name (`agent_folders`'
        `skill_choices`, WP-305), the layer under the record's: none for a run in no folder, for one in a folder granted
        for it alone, which has no row, and for a recipe's, which names its own."""
        record = context.request
        if not presets.works_in_folders(record) or self.skills_named(record) is not None:
            return {}
        try:
            held = self.project(context).held()
        except Exception:
            log.exception('What the folder of run %s keeps of skills could not be read', context.task_id)
            return {}
        return held.row['skill_choices'] if held is not None and held.row is not None else {}

    def _give_skills(self, context, stretch) -> None:
        """The skills Tureen loads for the agent as it begins (`agent.skill_tools.give`, WP-303), once, before its first
        request: for the run's first agent those named for this run alone (`skill_choice.loads`, WP-304), then those the
        record always loads, then those the run's folder does and the record says nothing of (`_folder_skills`); for a
        sub-agent those its spawn named, which its own record holds in the same form (`agent.subagents`). Where some are
        named for the run and it has no skills, or its model calls no tool, none is loaded and the run's head says why
        (`skill_tools.not_given`)."""
        record = context.request
        owner, on = owners.of(context), self.offers_skills(record)
        named = skill_choice.loads(record)
        always = skill_choice.always(record.get('skills'), stretch.folder_skills) if on else ()
        names = list(dict.fromkeys([*named, *always]))
        if not names or any(event['type'] == ev.CUSTOM and event.get('name') == ev.SKILLS_GIVEN
                            and owners.mine(event, owner) for _s, event in context.history()):
            return
        if named and not (on and _calls_tools(stretch.connection, stretch.details)):
            skill_tools.not_given(context, names, skill_tools.NO_TOOLS if on else skill_tools.NO_SKILLS)
        else:
            skill_tools.give(context, self.skills, names, self.result_bytes(context, stretch), self.project(context))

    def project(self, context) -> project_skills.Project:
        """The project whose skills the run may read (`agent.project_skills`)."""
        return self.app.executor.project(context)

    def _with_skills(self, context, tools, target):
        """`tools` with the tools of skills (`agent.skill_tools`, WP-299), where the log has a list for the run: read
        from the log, so that every stretch offers the same. A sub-agent has them where its model, `target`, calls
        tools."""
        if not self.offers_skills(context.request):
            return tools
        kept = skill_list.kept(event for _s, event in context.history())
        if kept is None or owners.of(context) is not None and not self._target_calls_tools(context, target):
            return tools
        return skill_tools.offering(tools, kept, context, self.skills, self.project(context))

    def _skilled(self, context, stretch, plain, search, form):
        """The run's tools `plain` with those of skills, by its log as it is now, and `stretch` asking with them."""
        plain = self._with_skills(context, plain, stretch.target)
        tools = _formed(finding.searching(plain, search), form)
        stretch.tools = tools
        stretch.wire = replace(stretch.wire, system=self._wire(context, tools, form).system,
                               tools=tools.wire_tools() or None)
        return plain

    def _target_calls_tools(self, context, target) -> bool:
        """Whether the model `target` may call tools, as far as is known before it is checked (`_checked_target`, whose
        failure is the one that is said): its details are the catalog's, which that check then has kept."""
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        try:
            found = self.details_of(target['hostId'], target['model'], cancel, getattr(context, 'led', None))
        except (ValueError, ProviderError):
            return True
        return found is None or _calls_tools(*found)

    def details_of(self, host_id, model, cancel, led=None) -> Optional[tuple]:
        """(connection, details) of a model, its details as the catalog holds them, else asked of its host, as
        `chat_run.check_target` has them: off the main loop, until `cancel` is set. None for a host there is not;
        ValueError or ProviderError where they cannot be had, the first also where the run may not ask that host now (`led`, `RunContext.led`):
        it is asked nothing."""
        host = self.app.storage.get_host(host_id)
        if not host:
            return None
        refused = led(host, model) if led is not None else None
        if refused is not None:
            raise NotAgreed(refused)
        if host.get('provider') == 'chatgpt':
            # Previews run before the tool policy. No catalogue or credential lookup.
            from ..providers.chatgpt import describe
            return self.app.connection(host), describe(model)
        connection, catalog = self.app.connection(host), self.app.services.catalog
        details = dict(catalog.models(connection, cancel)).get(model)
        return connection, catalog.details(connection, model, cancel) if details is None else details

    def _instructions(self, context) -> Optional[Ask]:
        """For a run with the OS tools, the decision on its project's instructions file, before its first request
        (`agent.instructions.decide`): None once it is made, else the question that ends the stretch."""
        record = context.request
        if not record.get('folder'):
            return None
        try:
            folders = self.app.executor.run_folders(context)
        except paths.PathError:
            return None
        return instructions.decide(context, self.app.executor.folders, folders)

    @staticmethod
    def _sending(context, connection, wire, details, sizes):
        """The wire every request of the stretch is sent with, once the model's details are known: the output cap
        (`capped`) as the request's maximum output tokens, and the thinking (`sent_thinking`), the speed
        (`providers.sent_speed`) and the Reply Detail (`providers.sent_verbosity`) the record asks for, each where the
        model has it.
        `wire` holds the context size the person gave the model already, one of `sizes` (`chat_run.with_sizes`)."""
        window = window_of(connection, details, wire, sizes)
        return replace(capped(context, connection, wire, details, window),
                       thinking=sent_thinking(context.request.get('thinking'), details),
                       speed=sent_speed(context.request.get('speed'), details),
                       verbosity=sent_verbosity(context.request.get('verbosity'), details))

    def _host_names(self):
        return {host['id']: host.get('name') or host['id'] for host in self.app.storage.get_all_hosts()}

    def _roles(self, context):
        names = self._host_names()
        made = []
        rows = self.settings.roles()
        bindings = self.app.executor.roles(context, [row['name'] for row in rows])
        for row in rows:
            bound = bindings[row['name']]
            made.append((row['name'], row['kind'], (names.get(bound[0], bound[0]), bound[1]) if bound else None))
        return made

    def _allowed(self, context):
        names = self._host_names()
        return [(names.get(host_id, host_id) if host_id else None, model)
                for host_id, model in self.app.executor.allowed(context)]

    def _in_project(self, context) -> bool:
        """Whether the run began in a project that is there still, wherever its session is now; a preview's, whether it would."""
        db = self.app.storage.db
        return db.projects.of_run(context.task_id, begins_in(context)) is not None

    def _reviews(self, context) -> bool:
        """Whether the run is for the review of a task of a project's plan; a preview's, whether it would be."""
        return self.app.executor.review(context) is not None

    def _own_tools(self, context, target, agents):
        """The tools of the agent of `context` as a stretch of it begins, asked of the model `target`: its record's, and those the
        loop adds; `agents` the run's, as parent or child, None for one with none."""
        tools = self.tool_set(context.request, context.profile, self._in_project(context))
        if owners.of(context) is not None:
            # No children of children, no question of a sub-agent's (WP-290), no skill it writes (WP-312), no
            # notification it sends (WP-372), no note it keeps or forgets (WP-374) and no change of a project's plan
            # (WP-466), whatever its record names.
            tools = tools.without((*subagents.NAMES, asks.NAME, create_skill.NAME, NOTIFY, REMEMBER, FORGET, *PLAN_CHANGES))
        else:
            # The skill it writes (WP-312), where the run has it on, is offered skills and asks a model that calls tools.
            if create_skill.NAME in tools and not tools.is_off(create_skill.NAME) and not (
                    self.offers_skills(context.request) and self._target_calls_tools(context, target)):
                tools = tools.without((create_skill.NAME,))
            tools = tools.putting([create_skill.CreateSkill(getattr(self.app, 'engine', None))])
            if agents is not None:
                tools = tools.putting(agents.tools())
                agents.offered(tools.names())
            # The agent's question to the person (WP-290), the run's first agent's alone, where the run has it on.
            tools = tools.putting([asks.AskUser(context)])
            # The project's plans (WP-466) and its diagrams (WP-468): the first agent's to change, and a run that reviews a task only adds tasks.
            tools = tools.putting(plan_changing_tools(self.app, context))
            if WRITE_PROJECT_PLAN in tools and self._reviews(context):
                tools = tools.without((WRITE_PROJECT_PLAN, DRAW_PROJECT_DIAGRAM))
            # A note may be for the project the run began in (WP-438).
            tools = memory.for_run(tools, self.app, context.task_id, begins_in(context))
        # The agent's plan (WP-265), the parent's or a sub-agent's own, where the run has it on; the plan document's
        # tool (WP-330), which a sub-agent is not offered; that of the session's diagrams (WP-401), which it is; and
        # the reading of stored results, which knows the handles that hold the agent's plan (WP-477).
        return self._with_skills(context, tools.putting([
            plans.UpdatePlan(context), plan_document.WritePlan(context), draw_diagram.DrawDiagram(context),
            ReadResult(lambda handle: own_plan.holds(context.context_details(), owners.of(context)).get(handle))]), target)

    def _run(self, context, target, claims: Optional[list] = None):
        app = self.app
        claims = [] if claims is None else claims
        # Whose events this loop reads and writes (`agent.owner`): None for the run's first agent.
        owner, task_id = owners.of(context), context.task_id
        agents = getattr(context, 'agents', None)
        agents = agents if isinstance(agents, subagents.Agents) else None  # the run's agents, as parent or child
        tools = self._own_tools(context, target, agents)
        # Over the most outside tools a run may send, they are held back and the model finds among them, the run's
        # tools as it started deciding (`tools.finding`).
        search = finding.over(tools, context.settings)
        # The outside servers the run's tools need are started before the host is asked, once its target is checked:
        # on its first stretch, and on one that answers a start's question, which has not asked the host either
        # (`tools.starting`).
        question = starting.answered(context)
        # A stretch that answers whether to read the project's instructions file, or its skills, has not asked the host
        # either.
        fresh = context.first or question is not None or (owner is None and (
            instructions.answered(context) is not None or project_skills.answered(context)))
        if context.first:
            context.spent(None, ev.tureen_metadata(asked=False))  # a stop before the host is asked says so
            self._uncommitted(context)
        if not fresh:
            tools = starting.without(tools, starting.left_out(context))
        plain = tools
        form, tools = self._offered(context, target, plain, search)
        wire = self._wire(context, tools, form)
        turn = turns(context, owner=owner)
        spent = Spent()
        hub = agents if owner is None else None
        # A stretch that answers the plan's question (WP-285) takes the answer up before the host is asked.
        planned = plan_first.answered(context) if owner is None and not fresh else None
        if planned is not None:
            outcome = self._plan_answered(context, planned, spent)
            if outcome is not None:
                return outcome
            # Approved, the orchestrator's model goes on from here where the planner's planned (WP-289).
            taken = self._target(context)
            if isinstance(taken, Fail):
                return taken
            if _same_model(taken, target):
                wire = self._wire(context, tools, form)
            else:
                target = taken
                form, tools, wire = self._taking(context, target, plain, search, claims)
        elif not fresh:
            outcome = self._waiting(context, tools, target, spent, wire, turn)
            # The parent's own calls taken up: the children that were working go on, unless that ended the run.
            if hub is not None and (outcome is None or isinstance(outcome, Ask)):
                hub.start_again()
            if outcome is not None:
                return outcome
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        images, documents = attached_kinds(context.message) if fresh else (False, False)
        not_asked = ev.tureen_metadata(asked=False) if fresh else None
        checked = self._checked_target(context, target, wire, images, documents, cancel, fresh)
        if not isinstance(checked, tuple):
            return checked
        host, connection, sees, details, wire, sizes = checked
        give = False
        if fresh:
            if owner is None and presets.works_in_folders(context.request):
                # The project's instructions file, decided once before the run's first request (WP-264): asked, or
                # kept in the log, from which every request's system prompt reads it.
                asked = self._instructions(context)
                # And whether its skills are read (WP-302), asked in the same stop.
                skills = project_skills.decide(context, self.project(context)) \
                    if self.offers_skills(context.request) and _calls_tools(connection, details) else None
                if asked is not None or skills is not None:
                    return context.ask([*(asked.interrupts if asked is not None else ()),
                                        *([skills] if skills is not None else ())])
                wire = replace(wire, system=self._wire(context, tools, form).system)
            if owner is None and own_instructions.take(context):
                wire = replace(wire, system=self._wire(context, tools, form).system)
            if owner is None and self.offers_memory(context.request) and session_notes.take(
                    context, app.storage.db, app.executor.folders, tools):
                wire = replace(wire, system=self._wire(context, tools, form).system)
            if owner is None:
                self._take_switched(context, plain)
            # The run's other checks passed: the servers its tools need are started, and those left out go from
            # what the host is offered, which is told of them.
            plain, started = starting.start(app, context, plain, question, not_asked)
            if started is not None:
                return started
            tools = _formed(finding.searching(plain, search), form)
            wire = replace(wire, tools=tools.wire_tools() or None)
            if question is not None or self._servers(context) is not None:
                wire = replace(wire, system=self._wire(context, tools, form).system)
            give = owner is None and self.plan_offered(context, tools)
            if owner is None and self._begin_planning(context, give):
                # The run plans first: from here, the planner's model where one is bound (WP-289), checked as the
                # orchestrator's was.
                taken = self._target(context)
                if isinstance(taken, Fail):
                    return taken
                if _same_model(taken, target):
                    wire = replace(wire, system=self._wire(context, tools, form).system)
                else:
                    target = taken
                    form, tools, wire = self._taking(context, target, plain, search, claims)
                    checked = self._checked_target(context, target, wire, images, documents, cancel, fresh)
                    if not isinstance(checked, tuple):
                        return checked
                    host, connection, sees, details, wire, sizes = checked
        if owner is None:
            self._stretch_model(context, target)
        stretch = _Stretch(context, target, connection, host.get('name') or target['hostId'], sees, tools, wire, spent,
                           details, sizes)
        listed = None
        if fresh and owner is None and self.offers_skills(context.request):
            stretch.folder_skills = self._folder_skills(context)
        # A model known to call no tool is given no list: it could load nothing of it, and its host may refuse the tools.
        if fresh and owner is None and self.offers_skills(context.request) and _calls_tools(connection, details) \
                and self._take_skills(context, stretch):
            # The list is kept: its tools are the run's from here, as in every later stretch, and a spawn may name its
            # skills.
            listed = plain if agents is None else plain.putting(agents.tools())
            plain = self._skilled(context, stretch, listed, search, form)
        if fresh and owner is None:
            self._tell_done(context)
        if fresh or owner is not None:
            self._give_skills(context, stretch)
            if listed is not None and skill_choice.loads(context.request):
                # Where every skill of the list is off for the run, whether it has the tools of skills goes by whether one
                # was loaded by its name, which the log says now, and in every later stretch.
                plain = self._skilled(context, stretch, listed, search, form)
        # The note of the project's plan the run works on (WP-467), made in the loop once the rest of a request is there that has none of the run's.
        stretch.works = self._note_due(context) if owner is None else None
        # And before it that of its own plan, or what a sub-agent is handed of it (WP-477), of an agent that has asked its host nothing yet.
        stretch.own_due = plans.given_in(context.history(), owner) is None and not replies(context, owner)
        # Whether this agent has not asked its host yet: the run's first stretch, or a sub-agent with no turn of its own
        # (its `context.first` is False, as it has none of the run's first-stretch duties), so that what the host has
        # loaded is asked after its first request, not before it (WP-257).
        stretch.first = fresh or (owner is not None and turn == 0)
        stretch.own_asked = not stretch.first
        stretch.form = form
        if hub is not None and not fresh and _since_answer(context) == NOTHING:
            hub.wait_for_any()  # the stretch before ended as the parent waited for its agents: it waits on first
        while True:
            # The safe point: a pause asked is taken, and what was sent to the run, before the log is read.
            try:
                context.safe_point()
            except Paused:
                context.steering()
                raise
            context.steering()
            history = context.history()
            rule = stuck_loops.stuck(history, owner=owner)
            if rule is not None:
                return self._completing(context, _said_last(context, owner=owner), stretch.spent, stuck=rule,
                                        note=stuck_loops.note(rule))
            self._suggest(context, stretch, history)
            # The request a host refused as too long, summarised for or its old results trimmed since, is tried again in
            # the same turn: no turn more is made, and only the budget can stop it.
            again = summaries.REFUSED in (summarised(context, owner=owner),
                                          summarised(context, owner=owner, name=ev.TRIMMED))
            limited = app.executor.request_limit(context, turn - 1 if again else turn)
            if limited is not None:
                if limited.ask is not None:
                    return limited.ask
                return self._limited(context, limited.limit, stretch.spent)
            # The host's search, where the session has it on, the model can, calls are left and the run's permit let
            # it: asked once for the run, by whichever agent needs it first, before the first request that would
            # offer it (`chat_run.search_offered`); left unanswered, the run goes on without it.
            entry, ask = search_offered(app, context, stretch.connection, stretch.details, stretch.tools,
                                        stretch.caller)
            if ask is not None:
                return ask
            if agents is not None:
                agents.before_request(owner)  # where an agent asked meanwhile, no new request
            stretch.wire = replace(stretch.wire, tools=[*([entry] if entry else []),
                                                        *stretch.tools.wire_tools()] or None)
            warn = stuck_loops.warning_due(history, owner=owner)
            stretch.turn = turn if again else turn + 1
            request = self._request(context, stretch, warn, cancel)
            if not isinstance(request, _Request):
                return request
            if owner is None and not again and self._give_news(context, stretch, request):
                continue
            if owner is None and not again:
                # A compact the person asked for as the run worked (WP-337), made before the request is sent: the request
                # is then built again. One asked for as a refused request is tried again waits for the next.
                asked = context.compact_asked()
                if asked is not None:
                    outcome = self._compact_asked(context, stretch, cancel, request, asked['words'])
                    if outcome is not None:
                        return outcome
                    continue
            due = stretch.works is not None and task_id not in request.noted
            if due and request.noted and (request.size.over or request.size.near):
                # Earlier notes of the plan go before anything is trimmed or summarised: the run's own is then made with none beside it.
                self._leave_notes(context, stretch, request)
                continue
            if request.size.over:
                # Not sent, nor a turn: the earlier work is summarised and the request built again; where a summary
                # cannot help, or one was made for it already, the run ends as at a limit, its last reply that said
                # something its answer; or, the context only assumed, the request is sent as it is.
                outcome = self._full(context, stretch, cancel, request)
                if outcome is None:
                    continue
                if isinstance(outcome, _Request):
                    request = outcome
                elif outcome is not GOES:
                    return outcome
            elif not again:
                # Autocompact (WP-339): a request that would nearly fill the context is built again after a compact.
                outcome = self._early(context, stretch, cancel, request)
                if outcome is None:
                    continue
                if isinstance(outcome, _Request):
                    request = outcome
                elif outcome is not GOES:
                    return outcome
            if stretch.own_due:
                stretch.own_due = False
                if (self._give_plan if owner is None else self._hand_document)(context, stretch, cancel, request):
                    stretch.counts = (0, 0, None, None)  # the request with the note in it may be counted by its host as any other
                    continue
            if due:
                outcome = self._give_note(context, stretch, cancel, request)
                if outcome is None:
                    continue
                if outcome is not GOES:
                    return outcome
            if not again:
                turn += 1
            # A request made only to tell the parent, after its answer, that a sub-agent ended: an empty reply to it
            # is nothing to add (WP-258).
            stretch.telling = hub is not None and _since_answer(context) == TELLINGS
            request = self._kept(context, stretch, request)
            with context.step(f'{TURN} {turn}'):
                outcome = self._turn(context, stretch, cancel, warn, request)
            if isinstance(outcome, _TooLong):
                outcome = self._refused(context, stretch, cancel, request, turn, outcome.error)
                if outcome is None:
                    continue
            if isinstance(outcome, _Answer):
                # Said with no call: the answer, unless a message came as it was said; then another turn has it. A
                # kind built on the loop may give the model another turn instead (a recipe's check that failed).
                if context.steering():
                    continue
                # The run waits for its agents (WP-258): the reply is kept as it is, and the parent goes round once a
                # child has ended or a message, a pause or a stop came.
                if hub is not None and hub.wait_for_any():
                    continue
                ended = self._answered(context, outcome, stretch)
                if ended is None:
                    continue
                return ended
            if outcome is not None:
                return outcome

    def preview(self, context) -> 'Previewed':
        """What a run of `context` (`agent.preview.Preview`) would begin with, by the steps `_run` takes before its first request
        and by the same `_wire`: its tools, the project's file, the person's instructions, the notes, whether it plans first and
        so whose model, and the list of skills fitted to that model. Nothing is asked and nothing written. The file a run asks
        about first is only looked for, a project's skills it asks about first are not in it, and no outside server is started. The
        words of a skill named for the run are no part of the system prompt: they go with the conversation. The model's host is
        asked nothing unless the context says so (`Preview.ask`), and then the model is checked as the run checks it. The note of the project's plan is that which the
        run would be given for an empty message and the conversation as it stands (`_previewed_plan`). ValueError or
        ProviderError, in words, where the run would find no model."""
        agents = subagents.Agents(self, context) if self.offers_agents and subagents.delegates(context.request) else None
        context = context if agents is None else agents.parent
        target = self._previewed_target(context)
        plain = self._own_tools(context, target, agents)
        search = finding.over(plain, context.settings)
        form, tools = self._offered(context, target, plain, search)
        found = self._previewed_model(context, target, self._wire(context, tools, form))
        asks_first, folders = [], presets.works_in_folders(context.request)
        if folders:
            try:
                if instructions.preview(context, self.app.executor.folders, self.app.executor.run_folders(context)):
                    asks_first.append(prompts.AGENTS_FILE)
            except paths.PathError:
                pass  # as `_instructions`: the folder is refused as the run starts
            if self.offers_skills(context.request) and _calls_tools(found[0], found[2]) \
                    and project_skills.asks_first(context, self.project(context)):
                asks_first.append(prompts.SKILLS)
        own_instructions.take(context)
        if self.offers_memory(context.request):
            session_notes.take(context, self.app.storage.db, self.app.executor.folders, plain)
        self._take_switched(context, plain)
        if self._begin_planning(context, self.plan_offered(context, tools)):
            taken = self._previewed_target(context)
            if not _same_model(taken, target):
                target = taken
                form, tools = self._offered(context, target, plain, search)
                found = self._previewed_model(context, target, self._wire(context, tools, form))
        connection, host_name, details, wire, sizes, known = found
        wire = replace(wire, system=self._wire(context, tools, form).system)
        listed = False
        stretch = _Stretch(context, target, connection, host_name, None, tools, wire, Spent(), details, sizes)
        stretch.previewed = True
        if self.offers_skills(context.request) and _calls_tools(connection, details):
            stretch.folder_skills = self._folder_skills(context)
            listed = self._take_skills(context, stretch)
            if listed:
                self._skilled(context, stretch, plain if agents is None else plain.putting(agents.tools()), search, form)
        return Previewed(stretch.wire.system, self.planning(context), target, tuple(asks_first),
                         not known and (listed or prompts.SKILLS in asks_first), self._previewed_plan(context, stretch))

    def _previewed_plan(self, context, stretch) -> Optional[dict]:
        """The note of the plan a run of `context` would work on (`Preview.works`), for an empty message and the conversation as it stands: the value of its event, without what is the
        log's alone; None where it works on none, is told of none, or the plan is gone. As `_give_note` makes it, but for what that does to make room: nothing is trimmed or
        summarised, earlier notes are left out of the reckoning alone, and nothing is written. Where the run would make the conversation shorter first (`_shortens`), it is the note with
        none of that there, which is as much as there may be (`compacts`). No host is asked (`_note_window`)."""
        works = context.works
        if works is None or not presets.told_of_plans(context.request, context.profile) or works['project_id'] != begins_in(context):
            return None
        stretch.wire = replace(stretch.wire, tools=stretch.tools.wire_tools() or None)
        given = self._plan_given(works, '', stretch.caller.rewrites)
        if given is None:
            return None
        of = works['plan_id'], works['project_id']
        again = [task['number'] for task in given.reading.tasks if works['done'] is None and task['session_id'] == context.context_id and task['status'] == IN_PROGRESS
                 and task['holder'] is None and given.plan['finished_at'] is None and works['purpose'] != REVIEW]  # those the session had in progress, which its run has back
        given = self._after_notes(context, context.context_details(), of, given._replace(tasks=tuple(dict.fromkeys([*given.tasks, *again])), done_task=works['done']))
        cancel, made = Gio.Cancellable(), None
        for earlier in (of, None):
            request = self._previewed_request(context, stretch, earlier)
            if earlier is not None and request.noted and (request.size.over or request.size.near):
                continue
            room, figures, measure = self._note_room(context, stretch, cancel, request, request.noted)
            made = project_note.beside(given, room, measure, self._standing(given, request, figures['notes'])) if request.noted else project_note.make(given, room, measure)
            if made is not None:
                break
        assert made is not None  # the second has no earlier one to leave out
        longer = self._shortens(context, request, given, room, figures, measure, made)
        made = longer or made
        return {**self._note_value(given, made, figures), 'content': made.content or '', 'none': made.content is None, 'compacts': longer is not None}

    def _previewed_request(self, context, stretch, works) -> _Request:
        """The first request of that run as far as it is measured, without the run's note: with the earlier ones of the plan `works`, None for without."""
        details, found = self._details(context, (), works)
        gave: list = []
        origins: list = []
        said = context_of(summaries.without(details, found), context.task_id, origins, notes=told(), gave=gave, earlier=True)[0]
        self._own_notes(details, None, said, origins, [*self._summary_gave(found), *gave])
        if found is not None:
            said.insert(0, found.note())
        if not reads_documents(stretch.connection, stretch.details):
            for message in said:
                message.pop('documents', None)
        messages = measured([*said, {'role': 'user', 'content': ''}], stretch.wire, stretch.connection, stretch.model)
        window = stretch.window
        size = fullness(context, messages, stretch.wire.tools, window.limit, stretch.output, window.most, page_figure(stretch.connection, stretch.details), source=window.source)
        return _Request(messages, {}, size, 0, None, None, None, found, trimming.left(details, found), None, Citable(), PlanLooks(look for _round, look, _source in gave),
                        tuple((look, source) for _round, look, source in gave), self._noted(details, origins), self._news(details, origins))

    def _previewed_model(self, context, target, wire) -> tuple:
        """What a preview goes by of the model `target`: (connection, its host's name, its details, None for none, the wire and the
        sizes of context for it, whether the details are known). Checked as the run checks it (`_checked_target`), its host asked,
        where the context says so; else as the catalogue holds it (`agent.preview.Held`), and what it does not hold is None, with
        which a run goes on too. A ChatGPT plan's is never asked: only a run is let to."""
        plan = (self.app.storage.get_host(target['hostId']) or {}).get('provider') == 'chatgpt'
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        if context.ask and not plan:
            checked = self._checked_target(context, target, wire, False, False, cancel, True)
            if not isinstance(checked, tuple):
                raise ValueError(checked.message)
            host, connection, _sees, details, wire, sizes = checked
            return connection, host.get('name') or target['hostId'], details, wire, sizes, True
        host, held = self.app.storage.get_host(target['hostId']), Held(self.app)
        if not host:
            raise ValueError(_('No host configured.'))
        connection = self.app.connection(host)
        if plan:
            from ..providers.chatgpt import describe
            details = describe(target['model'])
        else:
            details = held.cached_details(connection, target['model'])
        wire, sizes = with_sizes(held, connection, target['model'], details, wire, context.settings, cancel)
        return (connection, host.get('name') or target['hostId'], details,
                self._sending(context, connection, wire, details, sizes), sizes, not held.missing)

    def _previewed_target(self, context) -> dict:
        found = self._target(context)
        if isinstance(found, Fail):
            raise ValueError(found.message)
        return found

    def _kept(self, context, stretch, request):
        """`request` as it is sent: its system prompt kept beside the run where it is not the one this agent was sent last
        (`run_instructions`, WP-444), before the turn's step is written, and the prompt's number in the run among what its
        reply's end says (`INSTRUCTIONS`), however it ends. What could not be kept never stops a request: the log says so
        (`events.INSTRUCTIONS_NOT_KEPT`, WP-448), its reply says no number, and the next request tries again."""
        prompt, number = stretch.prompt
        if prompt != stretch.wire.system:
            prompt, number = stretch.wire.system, None
            phase = prompts.PLANNED if self.planning(context) else prompts.WORKED
            try:
                number = context.keep_instructions(prompt.parts, phase, stretch.target['hostId'], stretch.host_name, stretch.model,
                                                   owners.of(context))
            except Exception:
                log.exception('The instructions run %s sends could not be kept', context.task_id)
                stretch.prompt = None, None  # those before are the last no more, should the next request be sent them again
                context.emit(ev.custom(ev.INSTRUCTIONS_NOT_KEPT, {'turn': stretch.turn, 'phase': phase, 'model': stretch.model,
                                                                  'hostName': stretch.host_name}))
            else:
                stretch.prompt = prompt, number
        return request if number is None else replace(request, base=dict(request.base, **{INSTRUCTIONS: number}))

    def _checked_target(self, context, target, wire, images, documents, cancel, fresh):
        """The checks of the stretch's model `target` before it is asked (`chat_run.check_target`, the request's
        wire for it and the host's own check): (host, connection, sees images, details, the wire to send, the settings'
        sizes of context, `chat_run.with_sizes`), or the failure. Those sizes are read here alone, so that the wire and the
        stretch's window cannot differ."""
        not_asked = ev.tureen_metadata(asked=False) if fresh else None
        try:
            agent = owners.of(context)
            action = 'subagent' if agent is not None else None
            if action is None and self.planning(context) and isinstance(self._planner(context), dict):
                action = 'planner'
            host, connection, sees, details = check_target(
                self.app, target, wire, images, cancel, documents, getattr(context, 'plan_access', None),
                action, agent, getattr(context, 'led', None))
            wire, sizes = with_sizes(self.app, connection, target['model'], details, wire, context.settings, cancel)
            if connection.kind == 'chatgpt' and context.settings.get(MAX_OUTPUT):
                connection.capabilities.require(WireOptions(options={'num_predict': context.settings[MAX_OUTPUT]}), host)
            wire = self._sending(context, connection, wire, details, sizes)
            connection.check(wire, host, target['model'], details)
            if connection.capabilities.cache_hour:
                # The host's switch as it was when the run began, whatever it is by now (`hour_hosts`).
                connection = replace(connection, cache_hour=target['hostId'] in context.request.get('cacheHourHosts', ()))
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled', metadata=not_asked)
        except (ValueError, ProviderError) as exc:
            if owners.of(context) is not None and isinstance(exc, CannotSend):
                # A sub-agent's: its reason is kept, for its parent's model to read in English (`subagents`, WP-276).
                return context.fail(str(exc), metadata=ev.tureen_metadata(asked=False if fresh else None,
                                                                          cannotSend=exc.reason))
            return context.fail(str(exc) or _('Error occurred.'), plan_failure(exc), metadata=not_asked)
        return host, connection, sees, details, wire, sizes

    def _taking(self, context, target, plain, search, claims: list) -> tuple:
        """The stretch's model changed to `target` before its first request (WP-289): the model claimed, and the edit
        format, the tools and the wire made for it, as for the model the stretch began with: (form, tools, wire)."""
        self._claim(target, claims)
        form, tools = self._offered(context, target, plain, search)
        return form, tools, self._wire(context, tools, form)

    def _offered(self, context, target, plain, search) -> tuple:
        """The run's tools `plain` as the model `target` is offered them: (its edit format, WP-181: in blocks, `edit` is held back,
        callable and not offered; the tools)."""
        form = self.edit_form(context.request, target)
        return form, _formed(finding.searching(plain, search), form)

    def _stretch_model(self, context, target) -> None:
        """For the run's first agent, before the stretch's first request: its model written to the log
        (`events.STRETCH_MODEL`, WP-289) where it is the planner's as the run plans first, and from then on where it
        is not the model the log said last, so that each reply is read under its own model. Nothing is written in a
        run that never planned with a model bound to the planner: its record says its model."""
        from ..run_words import AT_APPROVAL, BY_PLANNER, CHANGED, stretch_model
        planning = self.planning(context)
        said = None
        for _s, event in context.history():
            said = stretch_model(event) or said
        if said is None and not (planning and isinstance(self._planner(context), dict)):
            return
        if said is not None and _same_model(said, target):
            return
        # At the approval where the model said last was the planner's; a change after that is no approval.
        why = BY_PLANNER if planning else AT_APPROVAL if (said or {}).get('why') == BY_PLANNER else CHANGED
        value = {'hostId': target['hostId'], 'model': target['model'], 'why': why}
        if isinstance(target.get('hostName'), str):
            value['hostName'] = target['hostName']
        with context.holding():
            context.emit(ev.custom(ev.STRETCH_MODEL, value))

    def plan_offered(self, context, tools) -> bool:
        """Whether the run's first agent is offered the live `update_plan` in its requests, and may call it: among
        the tools its requests offer (`ToolSet.offered`, as the wire is made of it), and no deny rule of the run's
        profile refuses it (`tools.policy`: a deny rule refuses it whatever the rest says). What both the plan's note
        (`_give_plan`) and whether the run begins by planning (`_begin_planning`, WP-285) go by."""
        return plans.NAME in tools.offered() and not self.plan_denied(context)

    def _begin_planning(self, context, offered: bool) -> bool:
        """Once, before the run's first request, for its first agent: whether the run begins by planning
        (`agent.plan_first.starts`, from its record, its settings, the session's mark as it is now and `offered`,
        `plan_offered`), kept as a `CUSTOM` event `events.PLANNING_BEGUN` where it does, which every later stretch and
        the executor read; nothing is written where it does not. True where the event was written now."""
        if any(plan_first.begun(event) for _s, event in context.history()):
            return False
        run = getattr(context, 'run_request', None)
        request = run() if callable(run) else context.request
        settings = {key: item['value'] for key, item in (request.get('settings') or {}).items()
                    if isinstance(item, dict)}
        approval = context.plan_approval()
        approval = plan_first.stands(approval, approval is not None and context.plan_document_cleared())
        if not plan_first.starts(settings, request, context.kind, approval, offered):
            return False
        with context.holding():
            context.emit(plan_first.began(request))
        return True

    def writes_document(self, context, tools) -> bool:
        """Whether the agent of `context` may write the plan document: the run's first agent, with `write_plan` among its
        tools switched on and no deny rule refusing it. What a planning run's instructions go by
        (`agent.plan_first.instructions`, WP-331), and the words of a call refused while it plans
        (`tools.policy.Call.documents`, WP-322a)."""
        return (owners.of(context) is None and plan_document.NAME in tools.names()
                and not self.plan_denied(context, plan_document.NAME))

    def draws(self, context, tools) -> bool:
        """Whether the agent of `context` may call `draw_diagram`: among its tools switched on, and refused by no deny rule."""
        return draw_diagram.NAME in tools.names() and not tools.is_off(draw_diagram.NAME) \
            and not self.plan_denied(context, draw_diagram.NAME)

    def plan_denied(self, context, tool: str = plans.NAME) -> bool:
        """Whether a deny rule that binds the run refuses `update_plan`, or the other tool of its switch named
        (`tools.policy`: a deny rule refuses it whatever the rest says), for every agent of the run: one for everywhere, or
        of the project it began in."""
        executor = self.app.executor
        try:
            found = executor.rules_for(context, executor.rules_project(context))(tool=tool)
        except ValueError:
            found = []
        return any(rule.get('effect') == 'deny' for rule in found)

    def _give_plan(self, context, stretch, cancel, request) -> bool:
        """Once, before the run's first request is sent, and from that as it is built (`request`), for its first agent with the plan on: the session's plan an earlier run
        wrote and left with a step not completed (`agent.plan.given`), and after it, or alone, the session's plan document
        of an earlier run (WP-334, `agent.own_note`), kept as one `CUSTOM` event `events.PLAN_GIVEN`, from
        which every request of the run sends its note. Whether there is one: the request is then to be built again.

        The document is given by what the request holds of it and has room for (`_session_plan`); where the session's checklist is completed, by one
        line with its title and its handle, unless the document was written in a run after the one that completed the
        checklist, whose steps are then not the document's.

        After those, or alone, which named diagrams the session has (WP-401, `agent.draw_diagram.noted`), where the run may call
        `draw_diagram`. All of that only with the plan on (`plan_offered`)."""
        value, held = self._session_plan(context, stretch, cancel, request) if self.plan_offered(context, stretch.tools) else (None, {})
        return self._emit_given(context, value, held)

    @staticmethod
    def _tell_done(context) -> None:
        """Once, before the first request of a run that is told nothing of its project's plans: that the task its session was for is done (WP-465), in one
        sentence with nothing of the plan, kept as an `events.PROJECT_NOTE` that says it is that alone (`doneAlone`). A run that is told has it in its note."""
        if presets.told_of_plans(context.request, context.profile) or project_note_in(context) is not None:
            return
        done = context.done_task()
        if done is not None:
            with context.holding():
                context.emit(ev.custom(ev.PROJECT_NOTE, {'doneAlone': done['number'], 'content': project_note.done_alone(done['number'])}))
            context.done_task_told(done['number'])

    def _note_due(self, context) -> Optional[tuple]:
        """(The plan's id, the project's) whose note each request of the run is to have (WP-467), so that one is due in a round whose request has none of the run's;
        None for none. Of a run that has had one, that note's, whatever became of the plan or the session since. Before its first reply, that it works on by its
        own row in the project it began in, where it is told of its project's plans: a run that began with none is never given one later. By the
        replies and not by the turns: a call that waited before the first request opened the step of a turn."""
        value = project_note_in(context)
        if value is not None:
            return (value['planId'], value['projectId']) if value.get('planId') else None
        if replies(context) or not presets.told_of_plans(context.request, context.profile):
            return None
        db = self.app.storage.db
        work = db.plan_work.of_run(context.task_id)
        project = db.projects.of_run(context.task_id, begins_in(context)) if work is not None else None
        return (work['plan_id'], work['project_id']) if project is not None and project['id'] == work['project_id'] else None

    def _leave_notes(self, context, stretch, request) -> None:
        """Keep that the earlier notes of the run's plan that `request` holds are sent no more (`events.PROJECT_NOTES_LEFT`), for it to be built again without them."""
        measure, (plan_id, project_id) = self._measure(request), stretch.works
        with context.holding():
            context.emit(ev.custom(ev.PROJECT_NOTES_LEFT, {'planId': plan_id, 'projectId': project_id, 'notes': list(request.noted),
                                                           'tokens': sum(measure(content) for content in self._standing_notes(request))}))
        stretch.counts = (0, 0, None, None)  # the request without them may be counted by its host as any other

    def _give_note(self, context, stretch, cancel, request):
        """Before a request of a run on a project's plan that is built (`request`) and has no note of the run's: the run's first, and one after a summary took its note along.
        The note of that plan (`agent.project_note`), for the room there is then (`_note_room`), kept as `events.PROJECT_NOTE`. None where the request is to be
        built again: the note is written, or earlier notes are left out or the conversation was summarised for it, and it is then made; `GOES` where the
        plan is gone; or the run's end, where the context is known and has not even room for the least of it.

        Where earlier notes of the plan stand, it has only what the request has not (`project_note.beside`), and where they leave no room for that they go first.
        Where the note would be in short, or there is no room, and it would not be without the earlier conversation, old results are trimmed first, and
        then that conversation is summarised, as Autocompact does it, and only with that on where a note in short fits: none is tried again just after one."""
        given = self._noted_plan(context, stretch)
        if given is None:
            stretch.works = None  # the store is not asked again in each round
            return None if request.noted else GOES
        was = request
        room, figures, measure = self._note_room(context, stretch, cancel, request, request.noted)
        if request.noted:
            made = project_note.beside(given, room, measure, self._standing(given, request, figures['notes']))
            if made is None:
                self._leave_notes(context, stretch, request)
                return None
        else:
            made = project_note.make(given, room, measure)
        if self._shortens(context, request, given, room, figures, measure, made):  # never with earlier ones there, beside which none is in short for want of room
            fresh = self._trim(context, stretch, cancel, request, summaries.AUTO, figures['context'])
            if isinstance(fresh, _Request):
                request = fresh
                room, figures, measure = self._note_room(context, stretch, cancel, request)
                made = project_note.make(given, room, measure)
            elif fresh is not None:
                return fresh
            if made.short:
                def failed(error):
                    context.emit(summaries.not_made(ev.COMPACT_FAILED, error, auto=True))
                    return GOES
                outcome = self._summarise(context, stretch, cancel, request, summaries.AUTO, figures['context'], lambda: GOES, failed,
                                          trimmed=max(0, was.size.used - request.size.used))
                if outcome is not GOES:
                    return outcome
        if made.content is None:
            return self._ended(context, stretch, no_room(figures, made.tokens, given.again), request.size.figures())
        value = {**self._note_value(given, made, figures), 'taskSection': made.task_section, PLAN_GIVEN: made.facts, 'content': made.content}
        if given.done_task is not None:
            value['doneTask'] = given.done_task
        with context.holding():
            context.emit(ev.custom(ev.PROJECT_NOTE, value))
        if given.done_task is not None:
            context.done_task_told(given.done_task)
        stretch.counts = (0, 0, None, None)  # the request with the note in it may be counted by its host as any other
        return None

    def _note_value(self, given, made, figures) -> dict:
        """What is said of a note beside its words, in its event and in a preview."""
        return {'planId': given.plan['id'], 'projectId': given.plan['project_id'], 'number': given.plan['number'], 'version': given.reading.version,
                'purpose': given.purpose, 'task': given.tasks[0] if given.tasks else None, 'sent': given.sent, 'sentAs': made.sent, 'whole': made.whole,
                'restsOn': self._rests_on(made.rests), 'short': made.short, 'rows': list(made.rows), 'sections': list(made.sections), 'named': list(made.named),
                'everyAgent': made.every or {'given': [], 'named': [], 'more': 0}, 'left': list(made.left), 'tokens': made.tokens, 'room': figures}

    def _give_news(self, context, stretch, request) -> bool:
        """Before a request of a run that holds the note of its plan (`request`): what somebody else changed of the tasks it holds or reviews, or of their sections, since its agent was told of
        them (`agent.project_news`), kept as one `events.PROJECT_NEWS`. True where there is some: the request is then to be built again. In each round the tasks' rows and the number of the
        newest version are read, and the plan alone where a task changed or that version was not looked at yet: a long document takes its time."""
        note = request.noted.get(context.task_id)
        if note is None:
            return False
        db, plan_id = self.app.storage.db, note['planId']
        rows, newest = db.plan_work.watched(context.task_id)
        said = project_news.told(note, [value for run_id, value in request.news if run_id == context.task_id])
        numbers = tuple(row['number'] for row in rows)
        known = stretch.looked == (newest, numbers) or all(
            (said.bases[number][0] if number in said.bases else said.version) == (newest or 0) for number in numbers)
        if known and not any(project_news.due(row, request.looks, plan_id, said.entries.get(row['number'], {})) for row in rows):
            return False
        work = db.plan_work.of_run(context.task_id)
        given = self._plan_given(work, '', stretch.caller.rewrites, context.task_id) if work is not None else None
        if given is None:
            return False  # the plan is gone
        stretch.looked = given.reading.version, numbers
        # All that the agent read and wrote in the session, whatever became of it since: what it knows is no news.
        details, gave = context.context_details(), []  # type: Any, list
        context_of(dict(details, events=[event for event in details['events'] if event.get('name') != ev.TRIMMED]), context.task_id, gave=gave, earlier=True)
        read = PlanLooks(look for _round, look, _source in gave)
        if stretch.prints is None:
            stretch.prints = project_news.Prints(lambda version: (db.project_plans.version(plan_id, version) or {}).get('text'))
        made = project_news.find(given, rows, said, (note.get('room') or {}).get('own') or contexts.UNKNOWN_RESULT, self._measure(request), request.looks, read,
                                 self._texts(given, request.looks, read), stretch.prints)
        if made is None:
            return False
        with context.holding():
            context.emit(ev.custom(ev.PROJECT_NEWS, {
                'planId': plan_id, 'projectId': note['projectId'], 'number': given.plan['number'], 'version': given.reading.version, 'tasks': list(made.tasks),
                'taskSection': made.task_section, 'tokens': made.tokens, PLAN_GIVEN: made.facts, 'content': made.content}))
        stretch.counts = (0, 0, None, None)  # the request with it may be counted by its host as any other
        return True

    @staticmethod
    def _rests_on(sources) -> dict:
        """What a note goes by that has not all of the document it speaks of, from what `chat_run.context_of` says it came from: earlier notes, by their runs, the news a run was told among
        its note, and the calls of reads and writes."""
        notes = [source[len(PROJECT_NOTE):] if source.startswith(PROJECT_NOTE) else source[len(PROJECT_NEWS):].rpartition(':')[0] for source in sources
                 if source.startswith((PROJECT_NOTE, PROJECT_NEWS))]
        return {'notes': list(dict.fromkeys(notes)), 'reads': [source for source in sources if not source.startswith((PROJECT_NOTE, PROJECT_NEWS))]}

    @staticmethod
    def _standing_notes(request) -> list:
        """The words of the notes of the project's plan that `request` holds, and of the news after them."""
        return [value['content'] for value in (*request.noted.values(), *(value for _run_id, value in request.news))]

    def _texts(self, given, *looks) -> dict:
        """The text of each older version of the plan's document that these `looks` speak of."""
        plan_id, db = given.plan['id'], self.app.storage.db
        versions = {version for each in looks for version in each.versions(plan_id)} - {given.reading.version}
        return {version: (db.project_plans.version(plan_id, version) or {}).get('text') for version in versions}

    def _standing(self, given, request, tokens: int) -> project_note.Standing:
        """What of the plan stands in `request`, whose notes of it take `tokens`, with the text of each older version something was given of."""
        return project_note.Standing(request.looks, self._texts(given, request.looks), request.gave, tokens)

    def _noted_plan(self, context, stretch) -> Optional[project_note.Given]:
        """What the run's note is made of, as it stands now; None for a plan that is gone. In the run's middle what its earlier note said of a done task is said again."""
        db = self.app.storage.db
        work = db.plan_work.of_run(context.task_id)
        if work is None:
            return None
        details = context.context_details()
        message = next((row['content'] for row in details['messages'] if row['run_id'] == context.task_id and row['role'] == 'user'), '')
        given = self._plan_given(work, message or '', stretch.caller.rewrites, context.task_id)
        if given is None:
            return None
        earlier, done = project_note_in(context), context.done_task()
        number = done['number'] if done is not None else (earlier or {}).get('doneTask')
        if done is None and not any(task['number'] == number and task['status'] == DONE for task in given.reading.tasks):
            number = None  # opened again meanwhile
        return self._after_notes(context, details, stretch.works, given._replace(done_task=number, again=earlier is not None))

    def _plan_given(self, work: dict, message: str, rewrites: Optional[int], run_id: Optional[str] = None) -> Optional[project_note.Given]:
        """What a note is made of for a run that works on a plan so (`work`, as `PlanWorkDatabase.of_run` gives it) and has this `message`, whether it is there (`run_id`) or not yet;
        None for a plan that is gone."""
        db = self.app.storage.db
        plan: Any = None
        reading: Any = None
        for _try in range(3):  # the two are read one after the other, and a version may be written between them
            plan = db.project_plans.get(work['plan_id'])
            try:
                reading = db.project_tasks.reading(work['plan_id']) if plan is not None else None
            except ProjectError:
                reading = None
            if plan is None or reading is None:
                return None
            if (plan['newest'] or {}).get('version') == reading.version:
                break
        mine = [task['number'] for task in reading.tasks if run_id is not None and task['holder'] is not None and task['holder']['run_id'] == run_id]
        own = [work['task']] if work['task'] is not None else []
        others = [(other['number'], other['tasks']['done'], other['tasks']['count']) for other in db.project_plans.plans(work['project_id'])
                  if other['id'] != plan['id'] and other['finished_at'] is None]
        return project_note.Given(plan, reading, work['purpose'], tuple(dict.fromkeys([*own, *mine])), others, work['may_change'], sent=work['sent'], message=message,
                                  rewrites=rewrites, run_id=run_id)

    def _after_notes(self, context, details, works, given: project_note.Given) -> project_note.Given:
        """`given` with what the session's agent was told of the plan `works` before: the version of its document that the newest note spoke of, with that version's text, None where it is no
        longer kept (`before`); and where there was no such note, whether the plan was made of this session's own (`began_here`). By the log, as if there were no summary and nothing was left
        out: what changed since is said also where no note stands, and what is said once is not said again."""
        notes = [event for event in details['events'] if event['type'] == ev.CUSTOM and event.get('name') == ev.PROJECT_NOTE and owners.mine(event, None)
                 and ((event['ours'] or {}).get('planId'), (event['ours'] or {}).get('projectId')) == works]
        origins: list = []
        if notes:
            mine = {id(event) for event in notes}
            context_of(dict(details, events=[event for event in details['events'] if event.get('name') != ev.PROJECT_NOTE or id(event) in mine]), context.task_id, origins, earlier=True)
        told = {origin[len(PROJECT_NOTE):] for origin in origins if origin.startswith(PROJECT_NOTE)}
        said = [event['ours'] for event in notes if event['run_id'] in told]
        if not said:
            return given._replace(began_here=not given.again and project_note.was_made_of(given, context.context_id))
        version, db = said[-1].get('version'), self.app.storage.db
        return given._replace(before=None if version is None else (version, (db.project_plans.version(works[0], version) or {}).get('text')))

    @staticmethod
    def _measure(request) -> Any:
        """What measures a text as `request` does, which a note of a plan adds to it."""
        size = request.size
        scale = max(1.0, size.used / size.estimate) if size.estimate else 1.0
        return lambda text: math.ceil(scale * _note_tokens(text))

    def _note_room(self, context, stretch, cancel, request, noted: Optional[dict] = None) -> tuple:
        """(The room for the note of the project's plan in `request`, which has none of the run's (`project_note.Room`), every figure it comes of, what measures a text as
        the request does). By the smallest context among the models the run is set to use (`_note_window`), and after a summary of a request its host refused by
        no more than that was made for (`_refused_within`). `noted`: the earlier notes of the plan it holds, with which the news of it is counted. The conversation is what the rest leaves of what
        the request holds, so that the parts are the whole."""
        size, settings = request.size, context.settings or {}
        window, output, whose = self._note_window(context, stretch, cancel)
        refused = _refused_at(context)
        if refused is not None:
            within = self._refused_within(context, stretch, refused)
            if window.limit is None or within < window.limit:
                window, whose = replace(window, limit=within), WITHIN
        scale = max(1.0, size.used / size.estimate) if size.estimate else 1.0
        pages = page_figure(stretch.connection, stretch.details)
        measure = AgentKind._measure(request)

        def counted(messages, tools=None) -> int:
            return math.ceil(scale * contexts.estimate(messages, tools, pages)) if messages or tools else 0
        # Each part is held to what the ones before it leave of the whole, which a host may have counted lower than the estimate.
        instructions = min(size.used, counted([{'role': 'system', 'content': stretch.wire.system or ''}]))
        tools = min(size.used - instructions, counted([], stretch.wire.tools))
        given = plans.given_in(context.history())
        own = measure(given[1]['content']) if given is not None and isinstance(given[1].get('content'), str) else 0
        own = min(size.used - instructions - tools, own)
        # The person's message is what stands after the last message of a model's or a tool's; a summary that stands right before it is conversation, and so are notes.
        last = max((index for index, message in enumerate(request.messages) if message['role'] != 'user'), default=-1)
        contents = self._standing_notes(request) if noted else []
        notes = min(size.used - instructions - tools - own, sum(measure(content) for content in contents))
        said = counted(request.messages[last + 1:]) - own - sum(measure(content) for content in contents if any(
            content in str(message.get('content')) for message in request.messages[last + 1:]))
        if last >= 1 and project_note_in(context) is not None:  # in the run's middle, after a summary, its first message stands right after that
            first = next((index for index, message in enumerate(request.messages) if message['role'] not in ('system', 'user')), last)
            said += counted([message for message in request.messages[:first] if message['role'] == 'user'])
            last = 0
        if request.found is not None and last < 1:
            said -= counted([request.found.note()])
        said = max(0, min(said, size.used - instructions - tools - own - notes))
        limit, share = window.limit, contexts.near_share(settings)
        result = contexts.result_tokens(settings.get(RESULT_SHARE), settings.get(MAX_RESULT), limit)
        figures = {'context': limit, 'source': window.source, 'of': whose, 'mark': share, 'output': output, 'instructions': instructions, 'tools': tools,
                   'conversation': size.used - instructions - tools - own - notes - said, 'message': said, 'ownPlan': own, 'notes': notes, 'used': size.used,
                   'result': result, 'resultShort': SHORT_RESULT}
        if limit is None:
            return project_note.Room(sure=False), figures, measure
        room = project_note.Room(result, max(0, limit * 3 // 16 - own), limit * share // 100 - output - size.used - result,
                                 limit - output - size.used - SHORT_RESULT, whose == STRETCH and window.source != contexts.ASSUMED)
        figures.update(own=room.own, both=room.both, left=room.left, short=room.short)
        return room, figures, measure

    def _note_window(self, context, stretch, cancel) -> tuple:
        """(The context the note's room is reckoned for, the output cap with it, whose it is): the stretch's model's, or, where its host does not say before it has
        loaded it, the one an earlier run learned (`RunStore.learned_context`); and while the run plans first, the orchestrator's where that is smaller."""
        window, output, whose = stretch.window, stretch.output, STRETCH
        if window.limit is None:
            db = self.app.storage.db
            learned = db.runs.learned_context(stretch.target['hostId'], stretch.model)
            if learned is not None:
                window, whose = contexts.Window(learned, window.most, contexts.HOST), EARLIER
                output = (capped(context, stretch.connection, stretch.wire, stretch.details, window).options or {}).get('num_predict') or 0
        other = self._orchestrator(context) if self.planning(context) else None
        if not isinstance(other, dict) or _same_model(other, stretch.target):
            return window, output, whose
        try:
            if stretch.previewed:
                connection, _host_name, details, wire, sizes, _known = self._previewed_model(context, other, WireOptions())
            else:
                _host, connection, _sees, details = check_target(self.app, other, WireOptions(), cancellable=cancel, access=getattr(context, 'plan_access', None),
                                                                 led=getattr(context, 'led', None))
                wire, sizes = with_sizes(self.app, connection, other['model'], details, WireOptions(), context.settings, cancel)
        except RequestCancelled:
            context.check()
            raise
        except (ValueError, ProviderError):
            return window, output, whose  # it is said where it is to be asked
        found = window_of(connection, details, wire, sizes)
        if found.limit is None or window.limit is not None and window.limit <= found.limit:
            return window, output, whose
        return found, (capped(context, connection, wire, details, found).options or {}).get('num_predict') or 0, OTHER

    @staticmethod
    def _shortens(context, request, given, room, figures, measure, made) -> Optional[project_note.Note]:
        """The note as it would be with the earlier conversation gone, where that is to be made shorter for the note `made`: which is in short, or there is none, and would be longer so;
        and no compact was just made, or failed, nor, where a note in short fits, is Autocompact off or too little added since the last. None for not."""
        if not made.short or room.full is None or not figures['conversation'] or summarised(context) is not None:
            return None
        tried, since = _since_compact(context, request.found, None, request.trimmed)
        if tried or made.content is not None and (not switched(context.settings, AUTOCOMPACT) or request.size.used < summaries.grown_to(request.size, since)):
            return None
        most = figures['conversation']
        best = project_note.make(given, room._replace(left=room.left + most, short=room.short + most), measure)
        return best if best.content is not None and (not best.short or made.content is None) else None

    def _own_room(self, context, stretch, cancel, request) -> own_note.Room:
        """What there is in `request` for the note of the agent's own plan, which has none of it: by the smallest context among the models the run is set to use (`_note_window`), a
        sub-agent's by its own. Where the context is not known, or only assumed, all that the model reads of one result."""
        window, output, whose = self._note_window(context, stretch, cancel) if owners.of(context) is None else (stretch.window, stretch.output, STRETCH)
        most = self.result_bytes(context, stretch)
        if whose == OTHER:
            most = min(most, self.result_bytes(context, stretch, window.limit))
        if window.limit is None or window.source == contexts.ASSUMED:
            return own_note.Room(most, lambda _text: True)
        left, measure = max(0, window.limit - output - request.size.used - SHORT_RESULT), self._measure(request)
        return own_note.Room(min(most, left * contexts.RESULT_BYTES_PER_TOKEN), lambda text: measure(text) <= left)

    @staticmethod
    def _reads(stretch) -> bool:
        """Whether the agent can read what is stored under a handle."""
        return READ_RESULT in stretch.tools.names() and not stretch.tools.is_off(READ_RESULT)

    @staticmethod
    def _steps_left(context, stretch, plan: dict, name: str) -> tuple:
        """(The sentence in the place of the steps of `plan`, as written, where they have no room, called `name`; the handle it names, as `STEPS_HELD`, {} for none.)"""
        text = own_plan.steps_text(plan['plan'])
        held = own_plan.held(context, own_plan.STEPS, own_plan.steps_version(text), text, True, old=False) if AgentKind._reads(stretch) else None
        return own_note.no_room(name.format(len(plan['plan'])), text, held), {STEPS_HELD: held} if held is not None else {}

    @staticmethod
    def _document_of(context, stretch, document: dict, head: str, name: str, approved: str = '') -> own_note.Document:
        """The plan document `document`, a row of the store, as a note is to give it: under `head` where that is its text, and as `name` else."""
        version, text = document['version'], document['text']
        return own_note.Document(version, text, approved, head, name, lambda: own_plan.held(
            context, own_plan.SESSION, version, text, True, old=False) if AgentKind._reads(stretch) else None)

    @staticmethod
    def _text_of(context) -> Any:
        """What gives the text of a version of the session's plan document, None for one that is no longer kept."""
        return lambda version: (context.plan_document(version) or {}).get('text')

    def _session_plan(self, context, stretch, cancel, request) -> tuple:
        """What `_give_plan` gives of the session's own plan beside what `request` holds: (the event's value, what to keep beside it: the handles it names, `HELD` and `STEPS_HELD`),
        (None, {}) for none."""
        found = plans.session_plan(context.newest_activity(plans.TYPE))
        value, document, held = plans.given(found, context.task_id), context.plan_document(), {}  # type: Any, Any, dict
        if document is not None and document['run_id'] == context.task_id:
            document = None
        room = self._own_room(context, stretch, cancel, request) if value is not None or document is not None else None
        if value is not None and room is not None:
            if not room.holds(value['content']):
                words, held = self._steps_left(context, stretch, value['plan'], plans.NAMED)
                value = plans.left_out(value, words)
            room = room.after(value['content'])
        if document is not None and room is not None:
            version, approval = document['version'], context.plan_approval()
            last = words_of(context.settings, LATER_TASK_INSTRUCTIONS) if not self.plan_denied(context, plan_document.NAME) else ''
            if found.task_id is not None and plans.finished(found.plan) and not (
                    document['run_id'] != found.task_id and context.began_after(document['run_id'], found.task_id)):
                kept = own_plan.held(context, own_plan.SESSION, version, document['text'], self._reads(stretch))
                value, held = plan_document.finished(value, document, kept['words'], approval, last), {**held, HELD: kept}
            else:
                approved = plan_document.approval_words(version, approval)
                answers = [event['ours'].get('messageId') for event in context.context_details()['events']
                           if event['type'] == ev.CUSTOM and event.get('name') == ev.PLAN_ANSWERED and isinstance(event.get('ours'), dict)]
                given = own_note.document(self._document_of(context, stretch, document, plan_document.GIVEN.format(version, approved), plan_document.NAMED.format(version, approved), approved),
                                          room.after(last), [(look, source) for look, source in request.gave], self._text_of(context), answers)
                value, held = plan_document.noted(value, document, given, last), {**held, **({HELD: given.held} if given.held is not None else {})}
        if self.draws(context, stretch.tools):
            value = draw_diagram.noted(value, [row for row in context.named_diagrams() if row['run_id'] != context.task_id])
        return value, held

    def _hand_document(self, context, stretch, cancel, request) -> bool:
        """Once, before a sub-agent's first request is sent, where its spawn asked for the session's plan document (its record's
        `planDocument`, the version as it stood then; WP-334): the document after the sub-agent's own first plan, where it
        was given one, kept as its `events.PLAN_GIVEN` (`agent.own_note`), by what its
        own model reads of one result and its request has room for; or the one section of it that the spawn named (`planSection`, WP-477). Whether there is one, as `_give_plan`."""
        version, heading, history = context.request.get('planDocument'), context.request.get('planSection'), context.history()
        if type(version) is not int:
            return False
        plan, held = plans.newest(history, owners.of(context)), {}
        value = plans.started(plan) if plan is not None else None
        document = context.plan_document(version)
        if document is not None:  # no longer kept only where fifty versions were written since
            room = self._own_room(context, stretch, cancel, request).after(value['content'] if value is not None else '')
            if heading is not None:
                index, name, words = own_note.section_of(document['text'], heading)
                given = own_note.section(self._document_of(context, stretch, document, plan_document.SECTION.format(version, words), plan_document.SECTION_NAMED.format(version, words)),
                                         index, name, room)
            else:
                given = own_note.document(self._document_of(context, stretch, document, plan_document.STARTED.format(version), plan_document.STARTED_NAMED.format(version)), room)
            value, held = plan_document.noted(value, document, given), {HELD: given.held} if given.held is not None else {}
        return self._emit_given(context, value, held)

    @staticmethod
    def _emit_given(context, value: Optional[dict], held: dict) -> bool:
        if value is None:
            return False
        with context.holding():
            context.emit(ev.custom(ev.PLAN_GIVEN, {**value, **held}))
        return True

    @staticmethod
    def result_bytes(context, stretch, limit: Optional[int] = None) -> int:
        """The most the stretch's model reads of one result, in bytes, as its calls' results are measured (WP-278): what
        a note of Tureen's may give of a text, the plan document's or the skills' (`agent.skill_tools.give`); or one of the context `limit`."""
        settings = context.settings or {}
        return contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(
            settings.get(RESULT_SHARE), settings.get(MAX_RESULT), limit if limit is not None else stretch.caller.context)

    @staticmethod
    def planning(context) -> bool:
        """Whether the run plans first and its plan is not approved yet (`agent.plan_first.planning`), for every agent
        of it alike, from the run's log alone (a sub-agent's reads see the whole run's events)."""
        return plan_first.planning(event for _s, event in context.history())

    def _plan_answered(self, context, found: dict, spent):
        """The person's answer to the plan's question (`agent.plan_first.answered`), taken up: approved, the session
        is marked with the version of the plan document it was asked about and its text (WP-331), and the model told;
        sent back, the words are the person's message, or the
        model is told there were none; stopped, the run is cancelled; no answer, the run ends with the answer and says
        why. None for the model to be asked again, else the outcome."""
        choice, message_id = found['choice'], found.get('messageId')
        # The question carries the beginning of the answer alone.
        answer = _said_last(context) or found.get('answer') or ''

        def gave(document) -> dict:
            """What the answer gave of the document, where it is kept as that: its reply is where the model read it (`agent.own_plan`)."""
            facts = plan_document.answer_gave(context.history(), document)
            return {PLAN_GIVEN: facts} if facts is not None else {}
        if choice == plan_first.APPROVE:
            version = found.get('version')
            if version is None:  # the answer is kept once it is approved (WP-477), or asked before questions named one
                version = plan_document.keep_answer(context, answer, found.get('replaces') is not None)
            document = context.plan_document(version) if version is not None else None
            context.approve_plan(document['text'] if document is not None else answer, version)
            with context.holding():
                context.emit(ev.custom(ev.PLAN_ANSWERED, {'messageId': message_id, 'choice': plan_first.APPROVED,
                                                          'content': plan_first.APPROVED_NOTE, **gave(document)}))
            return None
        if choice == plan_first.REVISE:
            words, version = found['words'], found.get('version')
            told = gave(context.plan_document(version) if version is not None else None)
            with context.holding():
                context.emit(ev.custom(ev.PLAN_ANSWERED, {'messageId': message_id, 'choice': plan_first.SENT_BACK,
                                                          'content': '' if words else plan_first.SENT_BACK_NOTE, **told}))
                if words:
                    sent = context.new_id()
                    context.emit(ev.text_message_start(sent, 'user'))
                    context.emit(ev.text_message_content(sent, words))
                    context.emit(ev.text_message_end(sent))
            return None
        if choice == plan_first.STOP:
            return context.cancelled(spent.usage(), spent.metadata())
        return self._completing(context, answer, spent,
                                note=plan_first.unapproved_words(found['missing']),
                                **{plan_first.NOT_APPROVED: found['missing'], plan_first.REPLACES: found.get('replaces')})

    def _uncommitted(self, context) -> None:
        """Once, as a run with the OS tools starts (its first stretch), a warning that the repository at the top of its
        working folder has uncommitted changes (C10): a `CUSTOM` event `events.UNCOMMITTED` the timeline shows, which
        never goes to the model. The git tool looks (`Git.uncommitted`: hardened, bounded by its seconds); where it
        would refuse, there is no repository or no git, or no answer came in time, nothing is said, and the run goes
        on either way."""
        record = context.request
        if not presets.works_in_folders(record):
            return
        tool = self.app.tools.get(git_tool.Git.name)
        store = self.app.executor.folders
        if not isinstance(tool, git_tool.Git) or store is None or not record.get('folder'):
            return
        try:
            folders = self.app.executor.run_folders(context)
            dirty = tool.uncommitted(folders)
        except Exception:
            log.exception('Whether the working folder of run %s has uncommitted changes could not be found',
                          context.task_id)
            return
        if dirty and folders.working is not None:
            with context.holding():
                context.emit(ev.custom(ev.UNCOMMITTED, {'folder': folders.working, 'text': uncommitted_words(
                    folders.working)}))

    def _suggest(self, context, stretch, history):
        """Once a run, after `blocks.SUGGEST_AFTER` edits that did not match in the form the run uses, suggest the
        other form to the person (`ev.EDIT_FORMAT`, a `CUSTOM` event the timeline shows), naming the model."""
        owner = owners.of(context)
        if not presets.works_in_folders(context.request) or \
                blocks.suggested(history, owner=owner):
            return
        count = blocks.failures(history, stretch.form, owner=owner)
        if count < blocks.SUGGEST_AFTER:
            return
        with context.holding():
            context.emit(ev.custom(ev.EDIT_FORMAT, blocks.suggestion(stretch.target['hostId'], stretch.model,
                                                                     stretch.form, count)))

    def _waiting(self, context, tools, target, spent, wire, turn):
        """What the executor left waiting, taken up first in a later stretch, before the host is asked anything:
        calls of a round in the step of the turn whose round it is, the turn limit's question in none. The outcome
        that ends the stretch or the run, or None for the model to be asked. A kind built on the loop may take up
        what it asked itself (a recipe's check)."""
        if _waits_on_calls(context):
            with context.step(f'{TURN} {max(turn, 1)}'):
                return self._resumed(context, tools, target, spent, wire)
        return self._resumed(context, tools, target, spent, wire)

    def _resumed(self, context, tools, target, spent, wire):
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        owner = owners.of(context)
        waited = self.app.executor.resume(context, tools, caller=Caller(target['hostId'], target['model'], None),
                                          answerer=questions.answerer(self.app, target, wire, cancel, led=getattr(context, 'led', None)),
                                          owner=owner,
                                          documents=lambda: self.writes_document(context, tools),
                                          looks=lambda round_id: self._looks(context, round_id))
        return None if waited is None else self._after(context, waited, spent,
                                                       lambda context: _said_last(context, owner=owner))

    def _looks(self, context, round_id) -> PlanLooks:
        """What the request held of plans, those of the run's project and the agent's own, that was answered with the calls marked `round_id`, the last
        reply's, which waited: worked out from the log as `_request` did, since what that says of the time before the reply is the same, without the results of the
        reply's own calls that ran before it waited."""
        owner = owners.of(context)
        details, found = self._details(context, ())
        gave = self._summary_gave(found)
        context_of(summaries.without(details, found, owner=owner), context.task_id, owner=owner, gave=gave, earlier=True)
        return PlanLooks(look for mark, look, _source in gave if mark is None or mark != round_id)

    @staticmethod
    def _summary_gave(found) -> list:
        """What the summary a request begins with gives of the agent's own plan, first of what `chat_run.context_of` says of the request (`gave`), which does not see it."""
        return [] if found is None else [(None, facts, ev.SUMMARY) for facts in found.gave]

    def _request(self, context, stretch, warn, cancel):
        """The next request, built from the log and measured against the model's context; or the run's failure.
        What it is to do after a failed request, a reply of reasoning alone, an empty one or one cut off as it wrote a
        call is read from the log (`state`); `warn` is the call a stuck loop's warning is for (`stuck.warning_due`),
        sent with the request. Each note, once sent, is sent again in its place with every later request that sends
        its reply (`told`, through `chat_run.context_of`). Its reply's end keeps its size (`context`), and, the first
        time since the run's requests were below it, that it reached the last part of the context (`nearFull`)."""
        owner = owners.of(context)
        failed, again, dropped = state(context, owner=owner)
        details, found = self._details(context, dropped, stretch.works)
        notes = told(warn)
        gave = self._summary_gave(found)
        origins: list = []
        said = context_of(summaries.without(details, found, owner=owner), context.task_id, origins, notes=notes,
                          owner=owner, gave=gave, earlier=True)[0]
        self._own_notes(details, owner, said, origins, gave)
        if found is not None:
            said.insert(0, found.note(stretch.connection.kind in summaries.JOINED))
        if stretch.window.limit is None and stretch.lists_running and stretch.own_asked and not stretch.asked_loaded:
            # The context learned after the run's first request: the cap is worked out again for it, and the wire
            # and the measure follow, before the request is estimated.
            stretch.asked_loaded = True
            stretch.window = window_of(stretch.connection, stretch.details, stretch.wire, stretch.sizes,
                                       _loaded(stretch.connection, stretch.model, cancel))
            stretch.wire = capped(context, stretch.connection, stretch.wire, stretch.details, stretch.window)
            stretch.output = (stretch.wire.options or {}).get('num_predict') or 0
        citable = Citable()
        prepared = prepare(self.app, context, said, stretch.wire, None, stretch.sees, stretch.first,
                           stretch.connection, stretch.model, reads_documents(stretch.connection, stretch.details),
                           stretch.window, citable=citable)
        if not isinstance(prepared, tuple):
            return prepared
        messages, base = prepared
        size = fullness(context, messages, stretch.wire.tools, stretch.window.limit, stretch.output,
                        stretch.window.most, page_figure(stretch.connection, stretch.details), owner=owner,
                        source=stretch.window.source)
        size = size.counted_by(self._exact(context, stretch, messages, size, cancel))
        near = size.near and not _near_before(context, owner=owner)
        connection, model = stretch.connection, stretch.model

        def given(messages):
            return carried_for(messages, connection.capabilities, connection.host_id, connection.kind, model,
                               getattr(connection, 'registration', None))
        return _Request(messages, dict(base, **{CONTEXT: size.figures(), NEAR_FULL: True if near else None}), size,
                        failed, again, notes, given, found, trimming.left(details, found, owner), warn, citable,
                        PlanLooks(look for _round, look, _source in gave), tuple((look, source) for _round, look, source in gave),
                        self._noted(details, origins), self._news(details, origins))

    @staticmethod
    def _own_notes(details, owner, said: list, origins: list, gave: list) -> None:
        """Put right the notes of the agent's own plan in a request, whose messages `said` have these `origins` and give this of plans: one that says of the document that it stands above,
        where the request has it no more, as after a summary that does not give it or once it was cleared, is sent without what it says of that (`agent.own_note.fallen`)."""
        values: dict = {}
        for event in details['events']:
            if plans.is_given(event, owner) and isinstance(event.get('ours'), dict):
                values.setdefault(event['run_id'], event['ours'])
        looks = [(look, source) for _round, look, source in gave]
        for index in reversed(range(len(origins))):
            value = values.get(origins[index][len(GIVEN):]) if origins[index].startswith(GIVEN) else None
            if value is None or not own_note.fallen(value, looks):
                continue
            words = own_note.without_document(value)
            if words:
                said[index] = {**said[index], 'content': words}
            else:
                del said[index], origins[index]

    @staticmethod
    def _exact(context, stretch, messages, size, cancel) -> Optional[int]:
        """The tokens the host counts in a request of `messages`, `size` by the estimate (WP-349); None where the estimate
        stands. Asked only of a type that counts, for the agent's first request where it holds a picture or a PDF, and
        for one the estimate says is nearly full or too large; at most `COUNTS` times a turn, whose request is built again
        after a summary or a trimming. A request built again the same is not asked about again: what was said of it holds, a
        count that did not come too."""
        if not stretch.connection.capabilities.exact_count or not (
                size.near or size.over or stretch.first and holds_files(messages)):
            return None
        turn, times, asked, tokens = stretch.counts
        now = (messages, stretch.wire.tools)
        if turn != stretch.turn:
            times, asked = 0, None
        if asked == now:
            return tokens
        if times >= COUNTS:
            return None
        tokens = counted(stretch.connection, stretch.model, messages, stretch.wire, cancel)
        context.check()
        stretch.counts = (stretch.turn, times + 1, now, tokens)
        return tokens

    @staticmethod
    def _noted(details, origins) -> dict:
        """The notes of the project's plan that are in a request (`_Request.noted`), by its messages' `origins`: one of a run that is not sent, as it was dropped before its
        host was asked, is among its `details` and not in it."""
        runs = [origin[len(PROJECT_NOTE):] for origin in origins if origin.startswith(PROJECT_NOTE)]
        values = {event['run_id']: event['ours'] for event in details['events'] if event['type'] == ev.CUSTOM and event.get('name') == ev.PROJECT_NOTE}
        return {run_id: values[run_id] for run_id in runs if values[run_id].get('planId')}

    @staticmethod
    def _news(details, origins) -> tuple:
        """The news of that plan that is in the request (`_Request.news`), in its order."""
        values = {f'{PROJECT_NEWS}{event["run_id"]}:{event["sequence"]}': (event['run_id'], event['ours']) for event in details['events']
                  if event['type'] == ev.CUSTOM and event.get('name') == ev.PROJECT_NEWS}
        return tuple(values[origin] for origin in origins if origin.startswith(PROJECT_NEWS))

    def _details(self, context, dropped, works=None):
        """The session's context details (`RunContext.context_details`) without the agent's replies that failed
        (`dropped`), and its latest summary (`agent.summary.latest`) as it is sent now (`agent.summary.standing`), or
        None. For the run's first agent, of the notes of project's plans (`events.PROJECT_NOTE`) and the news of them those alone that stand (`agent.summary.project_notes`): of the plan
        its own newest note is of, else of the one it is to be given (`works`), none for a run on none; and the one sentence of a run that is told of no plan, its own. What the result of
        a call that was not made says of a task of such a plan goes by the same rule (`agent.summary.without_task_words`), and the line in place of a trimmed read of a plan names it
        where the run can read it again (`agent.trimming.of_plans_elsewhere`)."""
        details = context.context_details()
        if dropped:
            details = dict(details, messages=[row for row in details['messages'] if row['uid'] not in dropped])
        owner = owners.of(context)
        if owner is None and any(event.get('name') == ev.PROJECT_NOTE or ev.PLAN_TASK in (event.get('ours') or ()) for event in details['events']):
            value = project_note_in(context) or {}
            of = (value['planId'], value['projectId']) if value.get('planId') else works
            details = summaries.without_task_words(details, context.task_id, of)
            stand = {id(event) for event in summaries.project_notes(details, *of)} if of is not None else set()
            details = dict(details, events=[event for event in details['events'] if event.get('name') not in (ev.PROJECT_NOTE, ev.PROJECT_NEWS) or id(event) in stand
                                            or event['run_id'] == context.task_id and not (event.get('ours') or {}).get('planId')])
        if owner is None:
            details = trimming.of_plans_elsewhere(details, lambda: context.project_id() if presets.told_of_plans(context.request, context.profile) else None,
                                                  lambda: not self._reviews(context))
        found = summaries.latest(details, owner=owner)
        # A sub-agent's plan document is what it was handed as it started, not the session's as it stands.
        return details, found if owner is not None else summaries.standing(found, context.plan_document_cleared)

    def _ended(self, context, stretch, note, figures):
        """The run completed, as at a limit nobody raised, because its next request does not fit: its last reply
        that said something its answer, `note` the words, `figures` the request's size (`contextFull`)."""
        return self._completing(context, _said_last(context, owner=owners.of(context)), stretch.spent, note=note,
                                **{CONTEXT_FULL: figures})

    def _full(self, context, stretch, cancel, request):
        """A request that would not fit: the earlier work summarised (None, and the request is built again), or the
        run's end: where one summary was made for it already (Autocompact's was made for one that fit, before a message
        came), or a summary cannot help. A context only assumed ends no
        run: there it is `GOES`, and the request is sent as it is. Old results are trimmed first (`_trim`): None where
        that is enough, and the request built after it in place of `GOES`."""
        def ended(words):
            return GOES if request.size.source == contexts.ASSUMED else self._ended(context, stretch, words,
                                                                                    request.size.figures())
        if summarised(context, owner=owners.of(context)) not in (None, summaries.AUTO):
            return ended(summaries.still_too_large(too_large(request.size)))
        was = request
        fresh = self._trim(context, stretch, cancel, request, summaries.FULL, stretch.window.limit)
        if isinstance(fresh, _Request):
            if not fresh.size.over:
                return None
            request = fresh
        elif fresh is not None:
            return fresh
        outcome = self._summarise(context, stretch, cancel, request, summaries.FULL, stretch.window.limit,
                                  lambda: ended(too_large(request.size)), ended,
                                  trimmed=max(0, was.size.used - request.size.used))
        return request if outcome is GOES and request is not was else outcome

    def _early(self, context, stretch, cancel, request):
        """Autocompact (WP-339), before a request that would nearly fill the context is sent: None once the summary is
        written; `GOES`, the request sent as it is, where the run has it off, the request is below the share or its
        context not known, too little was added since the last one (`_since_compact`), there is too little to win, or it
        could not be made, which is said in the log and ends no run; or the run's stop. Where what every request holds
        reaches the share alone (`agent.summary.fixed_alone`) nothing is made, which is said once in a run.

        Nothing is measured below the share. Past it, the log is read for the last compact and the older part measured
        once, and not again in the stretch before the request holds what it must (`grown_to`), or, with too little to
        win, an eighth of the least worth it more (`_Stretch.early`).

        Old results are trimmed first (`_trim`): None where the request is then below the share, else the summary is made
        over what is left, and the request built after the trimming is given in place of `GOES`. Until the request has
        grown by the least worth it from what a trimming left, nothing is trimmed or summarised early again."""
        size, owner = request.size, owners.of(context)
        if not size.near or not switched(context.settings, AUTOCOMPACT):
            return GOES
        made = (request.found.task_id, request.found.sequence) if request.found is not None else None
        if stretch.early[0] == made and size.used < stretch.early[1]:
            return GOES
        fixed = _held(context, stretch)
        if summaries.fixed_alone(size, fixed):
            if not _said_fixed(context, owner):
                context.emit(summaries.not_made(ev.COMPACT_FIXED, auto=True, percent=replace(size, used=fixed).percent, noted=fixed > _fixed(stretch)))
            stretch.early = (made, stretch.window.limit)
            return GOES
        tried, since = _since_compact(context, request.found, owner, request.trimmed)
        if tried:
            return GOES
        least = summaries.grown_to(size, since)
        if size.used < least:
            stretch.early = (made, least)
            return GOES
        fresh = self._trim(context, stretch, cancel, request, summaries.AUTO, stretch.window.limit)
        if isinstance(fresh, _Request):
            if not fresh.size.near:
                return None
            request, size = fresh, fresh.size
        elif fresh is not None:
            return fresh

        def nothing():
            stretch.early = (made, size.used + summaries.least_worth(size.output, summaries.early_limit(size)) // 8)
            return GOES

        def failed(error):
            context.emit(summaries.not_made(ev.COMPACT_FAILED, error, auto=True))
            return GOES
        outcome = self._summarise(context, stretch, cancel, request, summaries.AUTO, stretch.window.limit, nothing, failed)
        return request if outcome is GOES and request is fresh else outcome

    def _refused(self, context, stretch, cancel, request, number, error):
        """A request of the turn `number` the host refused as too long (`error`, its words): the earlier work
        summarised (None, and the turn's request is tried again), or the run's end: where it was the request tried
        again after a summary, or a summary cannot help. A host that gives no context is taken to hold less than
        the request refused: its system prompt and tools, and three quarters of its messages, by estimate. Old results are
        trimmed first (`_trim`), once for the turn: where the request then fits that, it is tried again with no summary."""
        figures = dict(request.size.figures(), refused=True)
        if _summarised_in(context, number, owner=owners.of(context)):
            return self._ended(context, stretch, summaries.refused_again(error), figures)
        limit = self._refused_within(context, stretch, request.size.used)
        was = request
        if not _summarised_in(context, number, owner=owners.of(context), name=ev.TRIMMED):
            fresh = self._trim(context, stretch, cancel, request, summaries.REFUSED, limit)
            if isinstance(fresh, _Request):
                if fresh.size.used + fresh.size.output <= limit:
                    return None
                request = fresh
            elif fresh is not None:
                return fresh
        return self._summarise(context, stretch, cancel, request, summaries.REFUSED, limit,
                               lambda: self._ended(context, stretch, summaries.refused_alone(error), figures),
                               lambda words: self._ended(context, stretch, words, request.size.figures()),
                               trimmed=max(0, was.size.used - request.size.used))

    @staticmethod
    def _refused_within(context, stretch, used) -> int:
        """The context a request of `used` tokens that the host refused as too long leaves the model: what every request holds and three quarters of the rest."""
        fixed = _held(context, stretch)
        limit = fixed + max(0, used - fixed) * 3 // 4
        return limit if stretch.window.limit is None else min(limit, stretch.window.limit)

    def _trim(self, context, stretch, cancel, request, reason, limit):
        """The large old results of the part a summary of `request` made for `reason`, for a context of `limit` tokens, would
        take in, trimmed (`agent.trimming`): the request built and measured again (`_request`, or what that ended with)
        once the record is written; None, and nothing written, where there is none to trim or the run can read none of them
        again: a stored result with `read_result`, what was read of a project's plan with `project_plans`."""
        stored = READ_RESULT in stretch.tools.names() and not outside_off(context, READ_RESULT)
        plans_read = self._plans_read(context, stretch)
        if not stored and plans_read is None:
            return None
        owner = owners.of(context)
        details, found = self._details(context, state(context, owner=owner)[2], stretch.works)
        results = trimming.find(context, details, found, context.task_id, self._whole(
            context, stretch, request, limit if reason not in summaries.EARLY else summaries.early_limit(request.size)),
            summaries.share_kept(reason, context.settings), owner=owner, stored=stored, plans=plans_read)
        if not results:
            return None
        context.check()
        with context.holding():
            context.emit(ev.custom(ev.TRIMMED, trimming.value(reason, results, request.size.used)))
        return self._request(context, stretch, request.warn, cancel)

    def _plans_read(self, context, stretch) -> Optional[trimming.PlansRead]:
        """What of a project's plans may be trimmed: what was read of those of the project the run began in, which is what its `project_plans` reads again; None where it has not that tool. And of its
        diagrams, where it has the tool that reads those."""
        if PROJECT_PLANS not in stretch.tools.names() or outside_off(context, PROJECT_PLANS):
            return None
        db = self.app.storage.db
        project = db.projects.of_run(context.task_id, begins_in(context))
        if project is None:
            return None
        return trimming.PlansRead(project['id'], trimming.least_read(self.result_bytes(context, stretch)), DRAW_PROJECT_DIAGRAM in stretch.tools.names())

    def _compact_asked(self, context, stretch, cancel, request, words):
        """The compact the person asked for, with their `words` on what to keep: None once it is written, and as much
        where there is too little to win or it could not be made, which is said in the log and ends no run; or the run's
        stop."""
        def told(state, error=None):
            context.emit(summaries.not_made(state, error))
        return self._summarise(context, stretch, cancel, request, summaries.ASKED, stretch.window.limit,
                               lambda: told(ev.COMPACT_NOTHING), lambda error: told(ev.COMPACT_FAILED, error), words)

    def _summarise(self, context, stretch, cancel, request, reason, limit, helpless, ended, words=None, trimmed=0):
        """Summarise the older part of what `request` would send, for a context of `limit` tokens
        (`agent.summary.make`): None once the summary is written; `helpless()` where there is too little to win;
        `ended(words)` where it could not be made; or the run's stop. One made early (`agent.summary.EARLY`) is worked
        out for less (`early_limit`); its outline is the run's (`agent.summary_instructions`), and one asked for has the
        person's `words` after it. The stretch's own model
        writes it, or the one the run's settings name (`agent.summary.chosen`), counted in use while it does. `trimmed`:
        the tokens trimming took out of that part just before (`agent.summary.Whole`)."""
        owner = owners.of(context)
        details, found = self._details(context, state(context, owner=owner)[2], stretch.works)
        if owner is None and stretch.works is not None:  # the model that writes is given none of a plan: the note made after the summary has the run's task as it is
            details = summaries.without_task_words(details)
        way = summaries.Way(summaries.outline_with(words_of(context.settings, SUMMARY_INSTRUCTIONS), words), summaries.ASK,
                            summaries.share_kept(reason, context.settings), reason)
        by = summaries.Writer(_over_http(stretch.connection), stretch.model, stretch.details, stretch.wire,
                              sent_thinking(False, stretch.details), stretch.spent, limit, stretch.asked_at)
        choice = summaries.chosen(context.settings, stretch.target, lambda *model: self.app.executor.allows(context, *model))
        claims: list = []
        others: list = []
        named = self.named_writer(context, choice, stretch.spent, cancel, claims, others, stretch.target) if choice is not None else None
        try:
            whole = self._whole(context, stretch, request, limit if reason not in summaries.EARLY else
                                summaries.early_limit(request.size))
            # What the plan has room for is not what a compact made early is worked out for, but what the model holds, where that is known; and after a refusal no more than `limit` beside the
            # reply's room, which was no part of the request it comes from.
            most = stretch.window.limit if stretch.window.limit is not None and stretch.window.source != contexts.ASSUMED else sys.maxsize
            most = min(most, limit + stretch.output) if reason == summaries.REFUSED else most
            left = SHORT_RESULT if stretch.own_due else 0  # for the run's own note, which is made after the summary
            made = summaries.make(self.app, context, details, found, context.task_id, replace(whole, trimmed=trimmed),
                                  way, by, cancel,
                                  lambda cut, fits: self._beside(context, stretch, details, cut, found, lambda kept, plan=False: fits(kept, most, left) if plan else fits(kept)), owner=owner,
                                  named=named)
        finally:
            for claim in claims:
                claim.release()
        stretch.own_asked = stretch.own_asked or by.asked_at is not None
        asked_at = next((each.asked_at for each in (*others, by) if each.asked_at is not None), None)
        if asked_at is not None:
            stretch.asked_at, stretch.first = stretch.asked_at or asked_at, False
        if made is summaries.NOTHING:
            return helpless()
        return ended(made.words) if isinstance(made, summaries.Unmade) else made

    def named_writer(self, context, choice, spent, cancel, claims: list, others: list, own=None) -> summaries.Named:
        """The model the setting names to write a summary (`agent.summary.chosen`), as `agent.summary.make` asks it: loaded
        as its own settings say, its request within its own context. One the session may not use, whose host or model is
        not there, or whose context is not known, is not asked. Its claim is added to `claims`, its writer to `others`."""
        host = self.app.storage.get_host(choice.target['hostId']) or {}
        target = rec.target(choice.target['hostId'], choice.target['model'], host.get('name'))

        def ready():
            if host and not choice.allowed:  # a host deleted has no model allowed: `check_target` says it is gone
                return summaries.Unmade(_('This model is not allowed.'))
            self._claim(target, claims)
            by = other_writer(self.app, context, target, spent, cancel)
            if isinstance(by, summaries.Writer):
                others.append(by)
            return by
        access = getattr(context, 'plan_access', None)
        involved = (choice.target, own)
        plan = any(named and ((access and named['hostId'] in access.hosts) or
                             (self.app.storage.get_host(named['hostId']) or {}).get('provider') == 'chatgpt')
                   for named in involved)
        return summaries.Named(target, ready, fallback=not plan)

    @staticmethod
    def _whole(context, stretch, request, limit) -> summaries.Whole:
        """The request `request` of the stretch as a summary for a context of `limit` tokens shortens it. A PDF's pages
        are counted as the request's measure counted them: none for a model that reads none (they are not sent)."""
        return summaries.Whole(request.size, _held(context, stretch), stretch.output, limit, request.notes, request.given,
                               page_figure(stretch.connection, stretch.details))

    def _beside(self, context, stretch, details, made, found, fits) -> summaries.Beside:
        """What goes with a summary of the agent's work: its plan, its plan document, which diagrams the session has and its
        skills. `fits(kept)` says whether the request after it holds that as far as it was worked out for, and with `plan` what the model holds."""
        kept = self._kept_own(context, stretch, details, made, self._kept_plan(context, details, made, found), lambda kept: fits(kept, plan=True), context.task_id)
        kept = replace(kept, diagrams=self._kept_diagrams(context, stretch, made))
        return replace(kept, skills=self._kept_skills(context, stretch, details, made, found, lambda skills: fits(replace(kept, skills=skills))))

    @staticmethod
    def _kept_own(context, stretch, details, made, plan: Optional[dict], fits, run_id: Optional[str]) -> summaries.Beside:
        """What a summary keeps of the agent's own plan: the steps `plan` (`_kept_plan`), or one sentence in their place where they have no room, and its document (`_kept_document`), with what
        they give and the handles they name. `fits` says whether the request after it holds so much; `run_id` is the run that sends it, None for one after them all."""
        kept, more = summaries.Beside(plan), {}  # type: Any, dict
        if plan is not None and not fits(kept):
            left, more = AgentKind._steps_left(context, stretch, plan, plans.SUMMARISED_NAMED)
            kept = replace(kept, plan_left=left)
        document, gave = AgentKind._kept_document(context, stretch, details, made, lambda document: fits(replace(kept, document=document)), run_id)
        return replace(kept, document=document, more=plans.kept_gave(plan, {**more, **gave}, kept.plan_left))

    def _kept_diagrams(self, context, stretch, made) -> Optional[dict]:
        """Which of the session's named diagrams a summary names (WP-401, `agent.draw_diagram.kept`), as they are now, where
        the agent may call `draw_diagram`; None for none, and where the note the run was given of them is still sent."""
        if not self.draws(context, stretch.tools):
            return None
        note = plans.given_in(context.history(), owners.of(context))
        if note is not None and note[1].get('diagrams') and not (
                made.task_id == context.task_id and made.through is not None and note[0] <= made.through):
            return None
        return draw_diagram.kept(context.named_diagrams())

    @staticmethod
    def _kept_plan(context, details, made, found) -> Optional[dict]:
        """The plan a summary keeps (WP-265, WP-282): the agent's newest plan in the part it takes in, whichever run
        wrote it: the run's own up to the summary's range; else, for the run's first agent, the newest written in the
        earlier runs it takes in whole, read from the store without folding their logs; else the plan of the newest
        note of the session's plan it takes in (`events.PLAN_GIVEN`), of whichever run; else what the earlier summary
        kept. None where there is none, or the newest is one cleared. It follows the summary's note word for word."""
        owner = owners.of(context)
        plan = plans.newest(context.history(), owner, made.through) \
            if made.task_id == context.task_id and made.through is not None else None
        taken = {'runs': list(made.runs), 'taskId': made.task_id, 'from': made.start, 'through': made.through}
        if plan is None and owner is None and made.runs:
            earlier = context.newest_activity(plans.TYPE, list(made.runs)).get('found')
            plan = plans.written(earlier.get('content')) if isinstance(earlier, dict) else None
        if plan is None and owner is None:
            notes = [event['ours']['plan'] for event in summaries.without(details, found)['events']
                     if plans.is_given(event)
                     and isinstance(event.get('ours'), dict) and isinstance(event['ours'].get('plan'), dict)
                     and summaries.covers(taken, event['run_id'], event['sequence'])]
            plan = notes[-1] if notes else None
        if plan is None and found is not None:
            plan = found.plan
        return None if plans.cleared(plan) else plan

    @staticmethod
    def _kept_document(context, stretch, details, made, fits, run_id: Optional[str]) -> tuple:
        """The plan document a summary keeps (WP-334), with a checklist or without: (what its record holds,
        `agent.plan_document.kept`, what to keep beside it: the handle it names, `HELD`, and what it gives of the document, a `types.PLAN_GIVEN`), its text whole where it
        fits one result and the request after it, else as a note has it then (`agent.own_note`); (None, {}) for none. For the run's first agent: the newest version it wrote in
        the part the summary takes in, none where that cleared the document; else the one the run was given as it began,
        where the summary takes in that note, in the same words where they are the one
        line of a finished plan, or the text that the note says stands above; else, for a run given none (its plan is off, or it is not given it yet), the session's document where it was written
        in an earlier run the summary takes in whole. None where that is still sent after the summary (`_looks_after`): the note's own text, what its line rests on, or a text that the next run's
        note can say stands above. For a sub-agent: what it was given, in the same words."""
        owner, history = owners.of(context), context.history()
        here = made.task_id == context.task_id and made.through is not None
        note = plans.given_in(history, owner)
        given = plan_document.words_in(note[1]) if note is not None else None
        wrote = plan_document.newest(history, made.through) if here and owner is None else None
        if wrote is not None:
            document = context.plan_document(wrote['version']) if wrote.get('size') else None
        elif note is not None and given is not None:
            sent = not here or note[0] > made.through
            if sent and not own_note.fallen(note[1], AgentKind._looks_after(context, details, made, run_id)):
                return None, {}
            if not sent and (owner is not None or note[1]['document'].get('finished')):
                if owner is None and context.plan_document(given['version']) is None:
                    return None, {}  # cleared or written anew since, between two runs (`agent.compact_run`)
                gave = [facts for facts in note[1].get(PLAN_GIVEN) or () if facts.get('plan') == own_plan.SESSION]
                return given, {**({HELD: note[1][HELD]} if HELD in note[1] else {}), **({PLAN_GIVEN: gave} if gave else {})}
            document = context.plan_document(given['version'])
        else:
            document = context.plan_document() if owner is None else None
            if document is not None and (document['run_id'] not in made.runs or any(own_note.standing(
                    AgentKind._looks_after(context, details, made, run_id), document['version'], AgentKind._text_of(context), part=part) is not None for part in (False, True))):
                document = None
        if document is None:
            return None, {}
        approved = plan_document.approval_words(document['version'], context.plan_approval())
        names = [words.format(document['version'], approved) for words in (plan_document.SUMMARISED, plan_document.SUMMARISED_NAMED)]
        found = own_note.document(AgentKind._document_of(context, stretch, document, *names),
                                  own_note.Room(AgentKind.result_bytes(context, stretch), lambda words: fits(plan_document.kept(document, words))))
        return plan_document.kept(document, found.words, found.sent), {**({HELD: found.held} if found.held is not None else {}), **({PLAN_GIVEN: [found.facts]} if found.facts is not None else {})}

    @staticmethod
    def _looks_after(context, details, made, run_id: Optional[str]) -> list:
        """What the messages of the run's first agent that are still sent once the summary `made` of the session's `details` is there give of plans, as `_Request.gave`, without the summary's own."""
        taken = summaries.Summary('', 0, {'runs': list(made.runs), 'taskId': made.task_id, 'from': made.start, 'through': made.through})
        gave: list = []
        context_of(summaries.without(details, taken), run_id, gave=gave, earlier=True)
        return [(look, source) for _round, look, source in gave]

    def _kept_skills(self, context, stretch, details, made, found, fits) -> Optional[dict]:
        """The skills a summary keeps (WP-300): those the agent had loaded whose text the part it takes in holds, and
        those the earlier summary (`found`) gave again, read again now (`agent.skill_tools.again`), and those that one
        named for want of room and nobody loaded since, named again; None where there is none. `fits` says whether the
        next request holds what is given."""
        owner = owners.of(context)
        taken = {'runs': list(made.runs), 'taskId': made.task_id, 'from': made.start, 'through': made.through}
        every = skill_tools.loaded(details, owner)
        names = [load.name for load in every
                 if load.sequence is None or summaries.covers(taken, load.run_id, load.sequence)]
        known = {load.name for load in every}
        named = [name for name in skill_tools.unloaded(found.skills if found is not None else None) if name not in known]
        if not names and not named:
            return None
        kept = skill_list.kept(event for _s, event in context.history())
        return skill_tools.again(kept, context, self.skills, names, named, self.result_bytes(context, stretch), fits,
                                 self.project(context))

    def _turn(self, context, stretch, cancel, warn, request):
        """One turn: the request `request` of the model, and the round of calls its reply made; the run's outcome,
        an `_Answer`, or None for the next turn. A reply cut off at the output cap while it wrote a call (`length`)
        has none of its calls run: the next request says so after it, and every later one keeps the words in their
        place (`told`); cut off so again, the run fails. So does a reply cut off there as the model reasoned
        (`chat_run.cut_reasoning`), with the cap sent in its words."""
        app = self.app
        failed, again, base = request.failed, request.again, request.base
        stretch.asked_at = stretch.asked_at or time.monotonic()
        asking(context, stretch.spent, stretch.asked_at, base)
        stretch.first, stretch.own_asked = False, True
        given = ask_model(app, context, stretch.connection, stretch.model, request.messages, stretch.wire, cancel, base,
                          agent_turn=True)
        plan = stretch.connection.kind == 'chatgpt'
        if isinstance(given, Fail):
            if plan:
                return given  # Never submit an uncertain request again.
            # A refusal as too long is summarised for, not asked again as it was (`_refused`).
            found = replies(context, owner=owners.of(context))
            if found and found[-1][1].get(TOO_LONG):
                return _TooLong(given.message)
            # A request the model declined is not asked again: the run fails with its code.
            if given.code == REFUSAL:
                return given
            # Its figures are what `asking` told: what the stretch spent before, and how long the host was asked.
            return given if failed + 1 >= TRIES else None
        if not isinstance(given, tuple):
            return given
        reply, piece, done = given
        metrics, usage, figures = reply_figures(stretch.connection.kind, stretch.model, reply, done)
        cost = reply_cost(stretch.details, usage, done, stretch.wire.fallbacks)
        # What it cost is the stretch's at once, before its reply's end: a stop that comes now keeps it.
        stretch.spent.replied(usage, figures, cost)
        context.spent(stretch.spent.usage(), stretch.spent.metadata())
        with context.holding():
            reply.write(*piece)
            unsaid, reasoned, failure = said_nothing(reply, done, again == REASONED, stretch.host_name)
            # Nothing at all, not cut short at its length: nudged once before it is a failure (the nudge stays after it).
            # Said to a telling after the parent's answer, it is nothing to add: neither (WP-258).
            empty = unsaid and not reasoned and not reply.thought and done.get('done_reason') != 'length'
            quiet = empty and stretch.telling
            nudge = empty and again != EMPTY and not quiet and not plan
            if nudge or quiet:
                failure = None
            elif empty and failure is None:
                failure = _('The response failed.') if plan else _(
                    'The model gave no answer and called no tool, even when told to.')
            # Reasoning alone, cut off at its length: told once (the words stay after it), then a failure. Nothing in
            # the reasoning is run.
            cutting = cut_reasoning(reply, done)
            # Calls of a reply cut off at its length are never run: the last may be half written.
            cut = len(reply.calls) if reply.calls and done.get('done_reason') == 'length' else 0
            cut_plan = bool(cut) and any(_names(each) == WRITE_PROJECT_PLAN for each in reply.calls)
            if cut:
                reply.calls = []
                if again == CUT:
                    failure = _('The model’s reply was cut off at its length limit while it wrote a tool call, even '
                                'when told so.')
            if cutting is not None and again == CUT_REASONED:
                failure = reasoning_cut_off(stretch.output, cutting)
            mark = (None if failure else CUT if cut else CUT_REASONED if cutting is not None else REASONED if reasoned
                    else EMPTY if nudge else None)
            reply.end(FAILED if failure else COMPLETE, error=failure, metrics=metrics or None,
                      doneReason=done.get('done_reason'), cost=ev.cost(cost) if cost is not None else None,
                      cutCalls=cut or None, **{AGAIN: mark, CALLS_AS_TEXT: True if cutting else None, CUT_PLAN: True if cut_plan else None,
                                               stuck_loops.WARNED: warn}, **found_on_end(done),
                      **cited_on_end(context, reply, done, request.citable))
            # Each search the host made is a call of the run's, written after the fact and counted.
            write_searches(app, context, reply, done)
        if failure:
            return context.fail(failure, 'length' if cut or cutting is not None else 'empty',
                                usage=stretch.spent.usage(), metadata=stretch.spent.metadata())
        if mark is not None:
            return None
        stretch.looks = request.looks
        if owners.of(context) is None:  # by an answer that ends the run too: what it was told of its tasks refuses no later message of the session
            context.tasks_given(request.looks)
        # In the block form, the reply's search/replace blocks are its edits, applied before its calls in one round.
        found = blocks.parse(reply.text) if stretch.form == blocks.BLOCK else []
        if quiet:
            # Nothing to add: the run goes on as after its answer, which stays the last that said something.
            return _Answer(_said_last(context), reply.message.id)
        if not reply.calls and not found:
            return _Answer(reply.text, reply.message.id)
        made = app.executor.run_calls(context, stretch.tools, reply.calls, parent=reply.message.id,
                                      caller=stretch.caller,
                                      answerer=questions.answerer(app, stretch.target, stretch.wire, cancel,
                                                                  (_over_http(stretch.connection), stretch.details)),
                                      blocks=[(block.number, block.call(), block.words()) for block in found],
                                      documents=lambda: self.writes_document(context, stretch.tools),
                                      looks=lambda _round: request.looks)
        return self._after(context, made, stretch.spent, lambda _context: reply.text)

    def _after(self, context, made, spent, said):
        """What follows the executor's round `made` (`chat_run.round_end`): the stretch ends to ask, the run ends
        (an approval nobody answered, a limit nobody raised) with `said(context)` as its answer, or None: the model
        is asked again. A kind built on the loop may end it otherwise (`_round_ended`)."""
        asked, ending = round_end(context, made, spent, spent_by)
        if asked is not None:
            return asked
        ending = self._round_ended(context, made, ending, spent)
        if ending is None or isinstance(ending, Fail):
            return ending
        return self._completing(context, said(context), spent, **ending)

    def _round_ended(self, context, made, ending, spent):
        """What a round that asks nothing more comes to: `ending`, the figures the run completes with, None for the
        model to be asked again, or a failure (`Fail`). The loop's own: `ending` as `round_end` gave it."""
        return ending

    def _limited(self, context, limit, spent):
        """The run's end at a limit of its requests (turns, the budget) nobody raised: it completes with its last
        reply that said something. At the time limit (`limits.max_minutes`) it fails in words instead: a run out of
        time has no answer it stood behind (WP-263). A kind built on the loop may end it otherwise."""
        if limit.get('key') == MAX_MINUTES:
            minutes = int(limit.get('value') or 0)
            return context.fail(ngettext('This run reached its time limit of {0} minute.',
                                         'This run reached its time limit of {0} minutes.', minutes).format(minutes),
                                LIMIT_CODE, usage=spent.usage(), metadata=spent.metadata(limit=limit))
        return self._completing(context, _said_last(context, owner=owners.of(context)), spent, limit=limit,
                                note=_('Limit reached'))

    def _completing(self, context, text, spent, **figures):
        """The run completes with `text` as its answer and `figures` (a limit, stuck, its context full, a question
        unanswered): every ending that completes a run without an answer of its own comes here. A kind built on the
        loop may do something first, end the stretch to ask, or fail the run instead (a recipe's check)."""
        with context.keeping():
            return close(context, text, spent, **figures)

    def _models(self, context, planner) -> Optional[dict]:
        """The two models the plan's question names where they differ (WP-289): `planner`, the model that planned,
        and the orchestrator's, which does the work once the plan is approved; None where they are the same or the
        orchestrator has none the run may use."""
        orchestrator = self._orchestrator(context)
        if not isinstance(orchestrator, dict) or _same_model(orchestrator, planner):
            return None
        return {'planner': {'hostId': planner['hostId'], 'model': planner['model']},
                'orchestrator': {'hostId': orchestrator['hostId'], 'model': orchestrator['model']}}

    def _answered(self, context, answer, stretch):
        """The run's end on a reply that called nothing (`answer`, an `_Answer`): it completes with its text as its
        answer. A kind built on the loop may check the answer first, end the stretch to ask, or give the model another
        turn (None).

        The run's first agent answering while the run plans first, with a plan to approve (`agent.plan_first.asks_on`,
        WP-285 and WP-331): the stretch ends on the plan's question (`agent.plan_first.question`), for the version of the
        plan document `_plan_version` gives, or for the answer itself, in the place of the one `_replaces` gives; with nobody to ask, the run ends with the answer and says so. With no plan
        to approve it ends with the answer, and says that nothing was changed."""
        if owners.of(context) is None and self.planning(context):
            history = context.history()
            plan, events = plan_first.plan_of(history), [event for _s, event in history]
            written = plan_first.wrote(events)
            if not plan_first.asks_on(plan, written, answer.text):
                return self._completing(context, answer.text, stretch.spent, note=plan_first.still_planning_words())
            replaces = self._replaces(context, events, written, answer.text, stretch.looks)
            version = self._plan_version(context, events, written, answer.text) if replaces is None else None
            if not can_ask(context):
                return self._completing(context, answer.text, stretch.spent,
                                        note=plan_first.unapproved_words(plan_first.NOBODY),
                                        **{plan_first.NOT_APPROVED: plan_first.NOBODY, plan_first.REPLACES: replaces})
            return plan_first.question(context, plan, answer.text, answer.message_id,
                                       self._models(context, stretch.target), version, replaces)
        with context.keeping():
            return close(context, answer.text, stretch.spent)

    @staticmethod
    def _stays(events, written: bool, answer: str) -> bool:
        """Whether the plan's question is about the session's plan document as it is, and not about the answer: the agent
        wrote it in this planning (`written`), or the plan was sent back and the agent changed only its steps, saying
        so in an answer that is no plan."""
        return written or plan_first.by_the_agent(events) and not plan_first.reads_as_plan(answer)

    @staticmethod
    def _plan_version(context, events, written: bool, answer: str) -> Optional[int]:
        """The version of the session's plan document the plan's question asks about (WP-331): the newest, where that stays (`_stays`); else the answer, kept as the next version.
        None where there is neither."""
        newest = context.plan_document() if AgentKind._stays(events, written, answer) or not answer.strip() else None
        return newest['version'] if newest is not None else plan_document.keep_answer(context, answer)

    @staticmethod
    def _replaces(context, events, written: bool, answer: str, looks: PlanLooks) -> Optional[int]:
        """The version of it the answer would take the place of though the agent was not given all of that, by `looks` (WP-477): the answer is then kept only as it is approved. None for none."""
        newest = None if AgentKind._stays(events, written, answer) or not answer.strip() else context.plan_document()
        if newest is None or newest['text'] == plans.cleaned(answer) or own_plan.has(looks, own_plan.SESSION, newest['version'], newest['text']):
            return None
        return newest['version']


__all__ = ['AgentKind', 'CALLS_AS_TEXT', 'CALLS_AS_TEXT_NOTE', 'CONTEXT', 'CONTEXT_FULL', 'CUT_OFF', 'CUT_PLAN', 'CUT_PLAN_NOTE',
           'CUT_REASONED', 'CUT_REASONING', 'KIND', 'NEAR_FULL', 'NUDGE', 'RULES', 'TURN', 'abandoned', 'fullness', 'reasoning_cut_off',
           'replies', 'request_message', 'request_record', 'send_params', 'sent_thinking', 'snapshot', 'state',
           'summarised', 'system_prompt', 'told', 'too_large', 'turn_of', 'turns']
