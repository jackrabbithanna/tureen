"""The executor: the one way a tool call is run. Every kind that runs tools hands it a model reply's calls.

A kind codes against two entries, each giving a `Round`:

    round = executor.run_calls(context, tools, calls, parent)   # a model reply's calls
    if round.ask:
        return round.ask                                         # the stretch ends to ask; the run waits
    ...
    round = executor.resume(context, tools)                     # at the start of a later stretch
    # None when nothing of the executor's waited; else the round of the earlier reply, finished or asking again

A kind that knows the model whose calls these are passes it to both as `caller=` (`types.Caller`), for a tool that
must know who looks (`view_image`), and for what it may read of a result: the round's figure is worked out once from
the caller's context and the run's `agent.result_share` and `agent.max_result_tokens` (`agent.context.result_tokens`,
WP-278) and handed to every call (`ToolContext.result_bytes`); a run with no caller (a `tool` run, an outside client
of Tureen's MCP server) reads neither setting, and has the fixed figure (`types.RESULT_BYTES`), but where the
client reads the library as a resource (its request's `resource`: `types.RESOURCE_BYTES`). Whether the caller's
context is known goes with the figure (`ToolContext.context_known`), for the file tools' caps (`types.reading_bytes`,
WP-279). Each interrupt the round asks with keeps its figure and that (`RESULT_KEY`, `CONTEXT_KEY`), and `resume`
measures the calls it takes up by them, whatever caller it is given: a later stretch needs no host to know the model's context. A kind makes at most one `run_calls` that asks in a stretch: the stretch ends with that round's `ask`. `resume`
takes up every round the last stretch's interrupts name, as one `Round`; called again in the same stretch it runs
nothing twice, as the calls it settled have their results in the log by then. Calls a kind leaves to the user (the
chat's playground, `Pending`) are never written through `write_calls` or `run_calls`: the executor would take them
for its own.

A round is complete when `round.ask` is None: `round.settled` then holds a `Settled` for every call of the reply, in
the order of the calls, those settled in earlier stretches read back from the log, so a kind can answer its model
after a wait and after a restart alike. When `round.limit` is set, the run reached a limit and nobody raised it: the
kind finishes the run there, naming the limit (`ev.tureen_metadata(limit=round.limit)` in its figures).

How a reply's calls are settled, each step read from the run's log and from nothing kept between stretches:

1. `write_calls` writes each call into the log as the model made it (TOOL_CALL_START, _ARGS, _END), malformed calls
   included, as the chat writes a call it leaves to the user: under a new id of the log's own, unique in the session,
   with the model's call as it came (its own id among it) under Tureen's key as `call`, and the reply's mark as
   `round`. Models give ids such as `call_0` again in every turn; a context is built from the model's call kept there.
   A call made through `call_tool` (`tools.finding`, WP-454) is in the log as the model wrote it, and is from here on
   the outside tool's own call: `Written` holds that tool's name and arguments (`called`), and what the model wrote apart
   (`through`), so that everything below is as in a call by its name, in this stretch and in one that reads it back.
2. `settle` checks each call's name and arguments, gets its risk, gathers the facts and runs the policy check on each
   in order before any tool starts. A verdict of `Ask` makes the call wait for an approval interrupt, with the
   options the policy named and the facts of the call (`tool`, `alwaysAsk`, `site`, `hostId`, `model`, and
   `namedModel` with a note where the call named its model otherwise, WP-276) kept beside its `risk`; a verdict of
   `Limit` makes the call that reached it and every call after it wait, under one `tureen:limit` interrupt that
   names them (`calls`) and the limit (`limit`). Every interrupt of the executor's carries its mark
   (`asker: executor`), by which it knows its own again. A call asked about holds its place in the
   count of calls (see `_settle`). With nobody to ask, the policy refuses where it would ask, and a limit is settled
   at once: each call waiting on it gets a refusal saying so, and `round.limit` is set. So it is when
   `limits.max_tool_calls` is 0, which allows no tool call: nothing is asked.
3. The calls that need no answer run (up to `limits.parallel_tool_calls` at once, each on a thread of its own with its
   own cancel, which a stop of the run sets off) and a call starts only once an earlier call of the reply that it
   meets has ended, so the two run in their order (`_waits_for`): where one of the two changes files (class write) and
   their paths meet, the same path or a folder of one holding a path of the other (every path a call names: each of
   `grep`'s, a read-only git call's working folder, `Risk.names`), as an edit of a file and a `grep`, `ls` or `find`
   of its folder; and where one of the two runs a command or is a git call that does more than read, and the other is
   an OS call too, a file tool's, a command or a git call, whatever their paths. Two reads, and a call that is no OS
   call (a web fetch, an MCP tool, Tureen's own tools), run beside any other. The same rule holds between the rounds
   of the agents of one run (step 10, WP-260; see below). A call that waits for an answer is not
   waited for: it runs in a later stretch, after the calls of the reply that did not wait. Then
   TOOL_CALL_RESULT is written for each in the order of the calls, skipping the ones that wait. So the log holds a
   reply's results in call order, except that an asked call's result comes in a later stretch. The interrupts are
   made then, once the tools have run, so a question's `expiresAt` counts from when it is put: one for each call
   asked about, and the limit's last.
4. `resume`, in the next stretch, reads the answers (`context.asked()` and `context.resume`) and takes up only the
   calls its own interrupts named: an approval interrupt with the kept facts names its call by `toolCallId`, the
   limit's names its calls in `calls`. Calls a stretch left to the user (`Pending`) and interrupts a kind made itself
   are never the executor's. The answers that do not allow are applied first, in call order, whatever else is true
   of the round (a limit reached included): a no (`reject_once`, `reject_always`) refuses its call, with the
   person's message when one was given; an abandoned interrupt (expired, or walked away) refuses it as unanswered,
   and `round.unanswered` is set, but for the permit of a model's host's search (below). Then the calls in call
   order: an allowing answer has its call checked again, since rules and lists are read live: a refusal now stands; an
   `Allow` runs it; an `Ask` runs it only if the call is still the call that was asked about (the same
   class, always-ask mark, site, host and model, worked out again from its logged arguments), and asks again if not. A
   `Limit` now (the cost budget passed while the call waited) makes the call wait on the limit, and its answer is lost: once the limit is raised, the call is settled as a new
   reply's call is, and asked again where the policy asks; it never runs on an answer that would not otherwise
   cover it. "Always" writes its rule (on the storage writer, before the call runs), "never" its `deny` rule, each
   only for a call still the one asked about; an "always" never replaces a deny, a "never" does replace an allow; a
   rule that cannot be written is logged and the answer still stands for this call. With several answers in one
   stretch, a "never" is written before any allowing answer's call is checked again, so a "never" on one call refuses
   every other call of the stretch its rule matches, though that call was allowed: with two calls of the same tool
   and model, "never" on either refuses both, and in one stretch a "never" wins over an "always" on a rule's row
   whatever their order. A raised limit lets the waiting calls be settled as a new reply's are (they may ask in
   turn); a finish, or no answer, refuses each with the limit named. An answer to an approval and a finish of the
   limit may come together: each call takes its own.

The answers already given in the run, and the limits raised, are read from the log at every check: every interrupt
outcome's interrupts with their kept facts, joined with the resume entries of the stretch that followed. An allowing
answer stays an answer of the run whether its call ran or not (so it satisfies `once_per_run` for a later call). A
call asked about is checked again without the answers of the stretch now open, whose answers were given to the facts
on the cards.

What a result is in the log: its `content` is the text the model reads (the tool's summary, then its structured
result as compact JSON, but where the summary already is that value, `ToolResult.once`; or the words of a refusal or an
error). Its `metadata`, under Tureen's key, says how the
call ended (`ending`, one of `events.ENDINGS`; `code` for a refusal or a fault) and carries what the tool gave
beside it: `allowedBy`, `answer` (the option a person chose), `risk`, `site`, `alwaysAsk` (on a refused call that
is asked about every time), `putIn` (what was put into its text for handles, see "Artifacts and handles"), `artifact` (the handle of what the tool stored, `text#1`) with `artifactUrl` (its
`tureen:artifact/<id>`), `artifactUrls` (the URL of every artifact the tool stored, in order), `structured`, small `content` parts with no bytes, `host`, `model`, `namedModel` (the name the call gave its model where the model asked is another, `Risk.named`), `cost`, `usage` (the tokens a model the tool asked used), `facts` (what a tool keeps for the record alone, on any ending: `shell`'s exit code), `elapsedSeconds`, `limit`. What the
tools of a stretch spent is not the stretch's until the kind says so: `spent_by` adds it up for the kind's close.

Artifacts and handles. A tool stores what it made with `ToolContext.store_artifact`, which writes the bytes and the
artifact's row, taken by the run, at once (before the result names it, so the tool has its handle to give back), and
gives the handle, numbered for its kind in the session by the artifact store as the row is inserted on the one
storage writer: unique when a reply's tools store at once, and kept across a restart. What a tool stores is whole; the
log's copy of a result is not (see above), so a kind that needs a result's bytes or a large structured value after a
wait reads them from the artifact. Nothing is stored for a tool that stores nothing itself. Handles in a call's
arguments (`tools.handles`) are replaced each time the call is checked, from its arguments as the log keeps them (so a
kept form, `{{=text#1}}`, loses one `=` for the tool however often the call is checked): text first, then the schema,
then the values; the risk and the policy see the arguments as the tool will get them, the log and the approval keep
them as the model wrote them, and a handle that no longer fits when an answer arrives ends the call `invalid` then. A handle names an artifact of the run's session alone; in a `tool` run and a recipe's run of
fixed steps (its record marked `namesAttachments`), `attachment#k` names the k-th artifact the run's message names
instead (`attachments_named`). A call
whose writer filled its arguments already (a recipe's step: `write_calls(filled=True)`, kept as `filled` on its start)
has no `{{handle}}` in its text replaced, so that a filled text that holds one is not read again; its values are.

What was put in is said (step 24, WP-451), never the text itself, which the artifact holds: `putIn`, a list of `{handle,
path, characters, count, artifactUrl}`, one for each distinct handle with its path (`path` only where there is one), in the
order first written, `characters` those that went in each time and `count` how often it stands in the arguments; the first
`PUT_IN_MOST`, and how many more there are in `putInMore`, a path cut at `PUT_IN_PATH` characters, so that it stays well within
`LOG_BYTES`. It is worked out at each check (`_check`) and stands in the facts of the call's approval and in the metadata of
its result, whatever its ending, but for `invalid`: such a call got nothing. A call with no handle in its text has no such
member, as a call of an older log has none; a kept form and a `{"ref"}` are none of it. A call that waits on its server's
question keeps it in that interrupt too, as it is not checked again. The policy does not look at it. The model reads it for a
call an outside server answered alone (`ToolResult.arrived`), a line for each after the result's words (`_said_put_in`), whose
room is taken from what the tool may give before it runs (`_start`), so that the lines are not cut and take no result past its
bound.

A recipe's run resolves the roles and the allowed models of its calls with its recipe's layer, which the daemon keeps
in its record (`recipeLayer`, `recipe_layer`), as it resolved its settings when it started.

Risk, then confirm. A tool's `risk` reaches no network: every call gets it, before the policy. A tool's `confirm`
(`Tool.confirm`) may reach the network (`fetch_url` resolves its host name there), so it runs only for a call the
policy has just allowed, on a first check or on a person's allowing answer: never for a call refused, asked about
for the first time, over a limit, rejected or unanswered. In `_settle`, every call is checked in order first; then the
confirms of the calls allowed run together, the wait ending at a stop (`_confirm`); then each such call is checked
again on its confirmed risk and that verdict stands (`_decide`): `Allow` runs it with the confirmed risk as
`ToolContext.risk`; `Ask` asks, with the confirmed facts and `confirmed` among them (a name that turned out local is
asked as always-ask); `Refuse` refuses it. A call a person answered is allowed on its confirmed risk when the answer
covers it (`_covered`: what the card showed, and no always-ask mark the card did not show). A call whose tool
confirmed it counts toward `limits.max_tool_calls` whatever came of it (`confirmed` in its result's metadata), so the
lookups a run makes are bounded by the limit.

A model's host's own tool (`tools.host_search`, WP-254), which the host runs as the model answers. Its calls are never
run: a call of it from a model, a client or a command ends invalid (`HOSTED`). The run asks once whether the host may
run it (`permit`): one call of it Tureen writes, checked and asked about as any call of its class, never counted. A
permit nobody answered is refused as unanswered and leaves the round answered: the run goes on without the search. A
chat's turn may go by what a person answered in an earlier one (`permit`'s `earlier`): where the policy would ask, the
permit is written answered the same way with nothing asked, its result naming that turn's run (`goneBy`); what the policy
allows or refuses without asking stands before it.
Each search the host made is written after the reply as a call with its result (`host_calls`), marked `hosted`,
and counts toward `limits.max_tool_calls` as a call allowed does; `calls_left` says what is left for the next request.

Progress. A running tool may say how far its call has come (`ToolContext.progress`, an outside MCP server's progress
notices): an `ACTIVITY_SNAPSHOT` of the type `progress`, one activity for the call, thinned to one a second; one that
carries the latest of what the tool is given (`output`, from a tool that shows it alone, `Tool.live_output`: a command's
output, `tools.runner`, or the reply `generate_text` is reading) to one each half second, a reply's to a command's own
pace after its first seconds (`runner.ACTIVITY_FAST_SECONDS`, `runner.ACTIVITY_SLOW_SECONDS`).

A role with no model. A tool that asks a model by role raises `RoleUnbound` from its risk when the role has no binding
the run may use. A run that asks roles (`asks_roles`: somebody can answer, and it is no command's, whose terminal
answers only an approval's options) then asks which model the role is to use: one `tureen:question` for each role in
a round, marked as the executor's (`question: role`), naming the role, its kind, the tool and every call of the round
waiting on it (`calls`), whose answer is a host id, a model and `remember` (`ROLE_SCHEMA`). The answer is checked as
it arrives: a host there is not, a model the run may not use, or one of another kind than the role's where the host's
list of that kind is held already refuses the calls in words the model reads (code `model`), and is not asked again;
no answer (expired, walked away) refuses them as unanswered, as an approval's does. A choice holds for the rest of the
run, read from the log at every check (the question with its resume entry, as an answer is), nearest of all the
bindings and checked live like them; one for the session is also written into the session's settings (`roles`) as
the answer is taken up. With nobody to ask, the call ends `error` with the tool's words, as before.

Who is asked. A run has somebody to ask by its profile (`APPROVERS`), or, for a command, by its request's
`askWindow` (a window may answer) or `canAnswer` while the command that started it is still there (`answerable`); or,
for an outside client that cannot ask its own user (`ANSWERED_BY_WINDOW`, the `mcp` profile), while a person at a
window can be asked now: a window attached, or a notification the daemon can send (`RunContext.window_reachable`),
found as the calls are checked (`can_ask`). With nobody, the policy refuses where it would ask. An outside client that
asks its own user (`asks_client`: the run's `askClient`, WP-137) is somebody always: its question offers a yes for this
call and a no (`CLIENT_OPTIONS`), never a rule nor an answer for the session, and a limit it reaches is refused at
once, not raised, as with nobody to ask. An agent's run that an outside client started (`client_agent`, WP-359) asks
Tureen's window everything, never the client, and has its limits raised by nobody (`raises_nothing`). A client's own
call asks no
role's model (the models an outside client may use are set in Preferences), and its answer "for this run" is named
and kept for its session (`SESSION_ANSWERS`): read from the session's other runs too, it covers the session's later
calls. The call a user typed (`typed`: the
daemon's mark on a command's `tool` run, and the first call of the run that is the record's own tool and arguments)
and the classes of the request's `yes` are handed to the policy at both checks, the first and the one after
`confirm`; the policy puts the always-ask mark before either, so a typed call whose name turns out local is asked
about (or refused with nobody to ask). A typed call a person answered says `allowedBy: answer`: the answer let it run.

An OS tool's call (step 7, WP-172) says in its risk the path it names (`Risk.where`) or the command it runs
(`Risk.command`, contained or not, with the network or not). Its question keeps those facts beside the others (`_work`:
`path`, `folder`, `trust`, `outside`, `protected`, `command`, `contained`, `network`, `askEvery` where the tool set
`Risk.ask_every`, and for a command the `prefix` "always" would remember), and a later stretch compares them as it
compares a site (`_compared`). A command is checked with its tool's rules and, for the words of each of its pieces,
the `command` rules `matching` finds (`policy.Call.command_rules`), and the deny ones for each command it runs seen
through its wrappers (`commands.unwrapped`, `policy.Call.command_denies`); "always" and "never" on its question write
a `command` rule for the prefix shown. Every question keeps the tool's `source` (`ToolSet.source`), by which an
answer covers later calls; an answer kept before that takes the source its tool has now, and covers nothing when its
tool is gone. A read's question (WP-173) names the model whose call it is and its host (`caller`), where what is read
goes; one asked every time inside the folders (`Risk.ask_every`) says the name matches a secret pattern. A write's
question (WP-174) carries what its tool previews of the change (`Tool.preview`): its facts under `change` (the diff and
its warnings) and its warnings' words after the message, each sentence put after the message also kept in `notes`
(step 7, WP-182) with its kind (`types.WHERE`, `WARNING`, `SENT`, `INFO`), so a card can show each on a line of its
own, styled by its kind. `edit` calls whose old_text did not match are counted by the
path each named, an edit of it that was made starting the count again: at `policy.EDIT_TRIES` in a row, the run's next
request is held by a `tureen:limit` question (`request_limit`, the limit `edit_failures` with its `path`), raised as
the others are, for that path. A write of a secret file is asked about every time as a read of one is, in words that
name the model whose change it is; none of the file's lines are in its question.

A search/replace block of an agent's reply (WP-181, `agent.blocks`) is a call of `edit` Tureen makes for the model:
`run_calls(blocks=…)` writes each before the reply's own calls, in the same round, marked `block` with its number and
with no model's call kept, and settles it as any call of `edit` (the same checks, question, kept content, order and
count of failures), its exact rung matching whole lines (`ToolContext.whole_lines`); a block that is no edit ends
`invalid` with the words of why (code `block`) and never runs.

An outside MCP server's tool (`Tool.server_id`) is checked with its own rules, `mcp_tool` ones matched by its
server and its name there (`_own_name`), and its trust level read now (`Tool.trust`), which the policy puts in the
place of `approval.*`; its question names the tool and its server in their own words, says it comes from outside
Tureen, and keeps both in its facts (`serverId`, `server`, `serverTool`), by which "always" and "never" write an
`mcp_tool` rule.

A server's question (WP-159). An outside tool's run may give back a `questions.Question` in place of a result: its
server asked something while the call ran, and the call waits on the answer. It is settled where it came (`_asked`),
on the thread that settles the round: declined at once where its schema is not the restricted form, for the `mcp`
profile, and for a command with nobody to ask (its terminal gone, no `askWindow`); in an agent run with nobody there
(no window, no notification: `RunContext.window_reachable`), answered by the run's model where the kind gives one
(`answerer`, the agent's) and the server's switch is on, else declined. Each of these is recorded as a subagent of
the run named for the server and marked `elicitation` (`questions.fields`), finishing with the answer
(`answeredBy`) or failing with why it was declined; the call then goes on (`Question.follow`) in the same stretch.
Otherwise the call waits like an approval: a `tureen:elicitation` interrupt names it (`_elicitation`, the
engine-protocol's "A server's question"), the question is held (`questions.hold`) and the stretch ends. In the next
stretch `resume` takes the answer up: `accept` with its content, `decline` and `cancel` as they are; walking away is
`cancel`, an expiry and a question closed unattended `decline`. The call is not checked again: it was allowed and has
run; it goes on with the answer, its result written against its own id. The question waits for as long as the run
does; a run cancelled, deleted or ended otherwise lets go of its questions (`released`, which its kind calls: each
answered `cancel`, its call stopped). After a restart nothing is held: the call ends `error`, saying so (`LOST`); a
question this process let go of against a leak (`questions.SAFETY_SECONDS`) ends it saying that instead (`LET_GO`).

A call's own question (step 12, WP-290). A tool may give back `types.Asking` from `run` in place of a result (the
agent's `ask_user`): its call asks the person, and waits on one `tureen:question` of the executor's (`question: call`)
that names it by `toolCallId`, with the tool's words, the answer's schema and its facts (`_call_question`), put as the
approvals are once the round's tools have run. Nothing is held: the next stretch takes it up from the log (`resume`),
and the call is checked again and run again with the answer (`ToolContext.reply`: the interrupt and its resume entry),
so an engine started again meanwhile loses nothing. With nobody to ask (`can_ask`) no question is put: the call is run
again at once, its reply naming none.

An approval's boxes (step 13, WP-312). A tool's preview may give boxes (`Preview.boxes`): the approval's metadata
carries them (`boxes`, each `{id, label, detail}`), its schema takes `ticked`, the ids of those the person ticked, and
the tool is told them (`ToolContext.ticked`). An answer that names another is none. An approval without boxes has
neither member.

The agents of one run (step 10, WP-259, `agent.owner`). A sub-agent's calls are decided as the run's first agent's
are, by the same policy, and asked about whenever the run has somebody to ask; with nobody, refused as the first
agent's are. Its question carries its id (`subagentRunId`, as its context writes every interrupt) and, among the facts,
`agent` (`{id, name}`), and its message names it; a server's question in its call that is put to nobody is recorded as
a subagent of the sub-agent's (`parentSubagentRunId`). The answers and the limits raised are the run's, read from the
whole log, so an answer "for this run" covers every agent's later calls. A limit of the run (`_limit`) is the run's
question, never an agent's: it carries no agent's id, and the agents' contexts make one of each that more than one
reaches (`agent.subagents`). Maximum turns is each agent's (`request_limit`): a sub-agent's is the setting afresh,
never raised and never asked about. Calls being settled side by side by several agents are counted together: what
the agents hold (`agent.owner.Held`) is read, with the log, under their one lock as the calls are checked, and a call
allowed is held from then until its result is written, so that no two agents pass Maximum tool calls together. The
cost budget is not held so: it is checked against the log before each request and as the calls are checked, so the
requests in flight in other agents at that moment may pass it, each by at most what one request costs. A round sure to
end the stretch with a question says so before its tools run (`agent.owner.will_ask`), so that every other agent comes
to its next safe point at once. At a run's end that a sub-agent waiting on such a question never reaches, its calls are
refused (`close_waiting`).

A time limit for a run (step 10, WP-263). `limits.max_minutes` bounds the time a run works, every agent's together:
the sum over its stretches of the time from each one's first event to its last, read from the log's own times
(`run_events.at`), the stretch open now counted to the present (`Executor.clock`), so the time between stretches, as
the run waits for the person's answer or is paused, is not counted (`_worked`). It is the run's own, never its
session's other runs'. It is met before any agent's next request (`request_limit`, after the turn limit, beside the
budget, `policy.time_limit`) and asked about once as the run's as the budget is; a raise allows the setting's minutes
of further work from where the run stands, what it worked past the limit included (`over`), read back from the log
(`raised_minutes`, which may be a fraction). With nobody to ask, the run fails in words
(`agent.loop`). A waiting parent is woken when it is due (`time_due`, `agent.subagents`). Nothing is cut in the middle:
a request or a command in flight ends by its own limit, and the time is met at the next safe point.

Agents in one folder (step 10, WP-260). The agents of a run settle rounds side by side, and `_waits_for`'s rule holds
between them as within one reply: under their one lock (`agent.owner.Held`), the OS calls started and not ended
(`flight`) and those waiting their turn (`queue`), in the order they came. A round's OS call starts once no other
round's call in flight, and none that came before it and waits its turn, makes it wait (`_turn`); its round looks
again as such a call ends (`_leave`). A call waits only for calls that are started or came first, and leaves its place
as its tool ends, whether its result is written then or later, so no two rounds wait on each other. A stop of the run,
of one agent or of the round frees the wait, and what that round left waiting its turn holds nobody back. When the
stretch ends to wait (an agent asks, or a pause: `Held.ending`), a call waiting its turn does not run: it ends
`cancelled` with the code `not_run` and words that say so, for its model to make it again; it is not counted
toward Maximum tool calls (`_fold`). A run of one agent takes no
lock for this.

What an agent saw of a file (step 23, WP-440). In every run a tool may ask what the agent whose call it is last saw of a
file (`ToolContext.seen`, `_seen`), by what the results of its `read`, `edit`, `write` and `export_diagram` keep
(`types.SAW`): each agent by its own calls, and the run's first by those of the session's earlier runs too. A `read` counts
only for a later reply, whose model was given its result: of the reply under way, told in the log by its mark (`round`),
only what the changes before the call left counts. `write` refuses to replace a file that holds something else since (`tools.os_write`). It is read from the log, so a restart changes nothing.

What an agent saw of its project's plans (step 25, WP-466) goes by the request instead: the agent's loop says what that held (`looks`), and every call of
the reply that answered it is handed the same (`ToolContext.plan_looks`), as it is checked, after an answer and a restart too, and as it runs.

Words a model reads are English and not translated; the questions and options shown to a person are.

Decided, and not to change here: every call of a reply is checked before any tool starts, so a rule changed while
a reply's calls run bites from the next reply; the spend handed to the check is what tools' results reported and
what the run's own model's replies cost, where the kind that knows it wrote it on a reply's end (`cost`, the agent's
loop); `risk()` runs on the kind's thread with no cancel, so a
tool keeps it quick and off the network.
"""
import contextlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from functools import cache, partial
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Optional

from gi.repository import Gio

from ..agent import context as contexts
from ..agent import owner as owners
from ..agent import presets
from ..artifact_ids import URL_PREFIX, artifact_url, parse_artifact_url
from ..called import CALL, NAME as CALLED, called as called_as, fault as form_fault, gone as gone_words
from ..cli.output import MARK, clean
from ..engine import events as ev
from .. import project_words
from ..rule_words import covers_diagram_words, covers_plan_words
from ..asked_together import question_words
from ..model_summary import amount as _amount
from ..settings_registry import MAX_RESULT, MCP_TOOLS, RESULT_SHARE
from . import commands, handles, paths, policy, questions, running
from .registry import OS, ToolSet
from .subject import subject_of
from .types import (ARTIFACT_KINDS, DIAGRAM, EXECUTE, INFO, MADE, NAMED, NETWORK, NEVER_OUTSIDE, PAID, PLAN_CHANGES, PLAN_GIVEN, READ, READ_FILE, READ_RESOURCE, READ_RESULT, RESOURCE_BYTES, RESOURCE_RULE, RISKS,
                    SENT, WRITE, Asking,
                    Caller, Look, Preview, Risk, RoleUnbound, Tool, ToolContext, ToolError, ToolResult, as_risk, beginning,
                    begins_in, dotted, how_to_read, only_waited, result_bytes, saw_in, uncounted)
from .types import notes as note_list

log = logging.getLogger(__name__)

# Whether a profile has somebody to approve a call by default: a window for `tab` and `agent`; not always for an
# outside MCP client (`mcp`, `ANSWERED_BY_WINDOW`). A command (`cli`) has somebody when its run says so (`answerable`).
APPROVERS = {'tab': True, 'agent': True, 'cli': False, 'mcp': False}
# The profiles whose limits of tool calls and cost are their session's, counted across its runs: an outside MCP
# client's session is its connection, each call a run in it (`mcp.server`).
SESSION_LIMITS = ('mcp',)
# The profiles whose run may say it has somebody to answer: a command's, which sends `canAnswer` from a terminal, or
# `askWindow` (`--ask-window`).
ANSWERED_BY_REQUEST = ('cli',)
# The profiles a window alone answers, which have somebody to ask while a person at a window can be asked now (WP-136):
# an outside MCP client's, which cannot ask its own user.
ANSWERED_BY_WINDOW = ('mcp',)
# The profiles whose answer "for this run" is their session's: each call of an outside MCP client is a run of its own
# in the client's session, so the answer covers the session's later calls (offered as "for this session").
SESSION_ANSWERS = ('mcp',)
# The profiles whose run may be asked of its outside client's own user (WP-137): an MCP client that can be asked by a
# form, whose run says so (`askClient`, sent by the daemon's MCP server alone). Such a run has somebody to ask whatever
# the window, is offered these answers alone (a yes covers the one call and makes no rule), and is asked no limit.
ANSWERED_BY_CLIENT = ('mcp',)
CLIENT_OPTIONS = (policy.ALLOW_ONCE, policy.REJECT_ONCE)
# The member of a question's facts that keeps the project an answer in this project is for: its `id`, its `name`, and for a
# command that may be allowed there the `folders` it had (WP-439).
IN_PROJECT = 'inProject'


def _own_name(tool: Tool) -> str:
    """An outside MCP server's tool's name on its server (`tools.mcp.OutsideTool.real_name`): its rules name it so,
    beside its server, as a server renamed or a registered name given again cannot move them to another tool."""
    return getattr(tool, 'real_name', None) or tool.name


def _server_name(tool: Tool) -> str:
    """An outside tool's server's name, as the server list keeps it."""
    return clean(str(getattr(tool, 'server_name', None) or tool.server_id))


def outside_of(tools: Optional[ToolSet], name: str) -> Optional[dict]:
    """What the record keeps of a call of `name` when it names an outside server's tool of `tools`: `{serverId,
    server, tool}`, the tool by its own name on its server; else None."""
    tool = tools.get(tools.repaired(name)) if tools is not None else None
    if tool is None or tool.server_id is None:
        return None
    return {'serverId': tool.server_id, 'server': _server_name(tool), 'tool': clean(_own_name(tool))}


def outside_off(tool_context: ToolContext, name: str) -> bool:
    """Whether a run of an outside client (the `mcp` profile) calls a tool the user switched off for outside
    clients (`mcp_server.tools`, as the run started with it): the policy refuses it as switched off, whatever path
    started the run, as the MCP server neither lists nor takes it. `read_resource`, the tools
    that keep something in the library and the one that writes a skill are never theirs (`NEVER_OUTSIDE`)."""
    if tool_context.profile != 'mcp':
        return False
    if name in NEVER_OUTSIDE:
        return True
    off = (tool_context.settings or {}).get(MCP_TOOLS)
    return isinstance(off, list) and name in off


def asks_client(profile: str, request: dict) -> bool:
    """Whether a run asks its outside client's own user (`ANSWERED_BY_CLIENT`, its request's `askClient`)."""
    return profile in ANSWERED_BY_CLIENT and request.get('askClient') is True


def client_agent(profile: str, request: dict) -> bool:
    """Whether a run is an agent's that an outside MCP client started (`run_agent`, `mcp.agent_runs`), or a sub-agent's
    of one, whose record is its parent's: told from the client's own calls, runs of kind `tool` with the same profile, by
    the record's kind alone."""
    return profile == 'mcp' and request.get('kind') == 'agent'


def raises_nothing(profile: str, request: dict) -> bool:
    """Whether a run that reaches a limit ends there though somebody could be asked to raise it: one that asks its outside
    client's own user, as a raise is the user of Tureen's alone (WP-137), and an agent's that an outside client started,
    whose limits nobody raises (WP-359)."""
    return asks_client(profile, request) or client_agent(profile, request)


def answerable(profile: str, request: dict, here: bool = True, window: bool = False) -> bool:
    """Whether a run has somebody to approve a call: its profile's default (`APPROVERS`); for a command, its
    request (which the engine takes from a command alone): `askWindow`, a window may answer; `canAnswer`, its
    terminal does, while the command that started the run is `here` (`RunContext.starter_here`: its connection is
    open, and the engine has not restarted since); for a profile a window alone answers (`ANSWERED_BY_WINDOW`),
    whether a person at a `window` can be asked now (`RunContext.window_reachable`), or always when its outside
    client asks its own user (`asks_client`)."""
    if APPROVERS.get(profile, False):
        return True
    if profile in ANSWERED_BY_WINDOW:
        return window or asks_client(profile, request)
    if profile not in ANSWERED_BY_REQUEST:
        return False
    return request.get('askWindow') is True or (request.get('canAnswer') is True and here)


def can_ask(context) -> bool:
    """Whether a run has somebody to ask now (`answerable`), as the engine knows it: whether the command that started
    it is here, and, for a profile a window alone answers, whether a person at a window can be asked (a window
    attached, or a notification the daemon can send; asked only for such a profile, and not when its outside client
    asks its own user). A sub-agent of the run (`agent.owner`) has the run's."""
    window = (context.window_reachable() if context.profile in ANSWERED_BY_WINDOW
              and not asks_client(context.profile, context.request) else False)
    return answerable(context.profile, context.request, context.starter_here(), window)


def asks_roles(profile: str, request: dict) -> bool:
    """Whether a run asks which model a role with none is to use (`tureen:question`): it has somebody to answer
    (`answerable`) and is no command's, as a terminal answers only the options of an approval, nor an outside
    client's own call, whose models are allowed in Preferences alone; with nobody, the call ends with the error the
    model reads. An agent's run an outside client started asks Tureen's window, as it does every question: whether a
    window can be asked now is the caller's to find (`can_ask`)."""
    return client_agent(profile, request) or (answerable(profile, request) and profile not in ANSWERED_BY_REQUEST
                                               and profile not in ANSWERED_BY_WINDOW)


def works_in_folders(context) -> bool:
    """Whether a run's tools work in its folders (`ToolContext.works_in_folders`): an agent's run, or a recipe's, whose
    record names a working folder (`presets.works_in_folders`); never a chat's or a typed call's, whatever folders its
    request names. The kinds by their names (`agent.request.KIND`, `RECIPE`), as `'tool'` is here, so that Quick Ask
    loads no more of the agent."""
    return context.kind in ('agent', 'recipe') and presets.works_in_folders(context.request)


def typed(context, written: 'Written', starts: Iterable['Written']) -> bool:
    """Whether a call is the one the user typed: the run's record carries the daemon's mark (`records.with_settings`,
    only on a `tool` run an unmarked command started), and the call is the first in the run's log (`starts`, the
    calls in the order written) that is the record's own, its tool and arguments; a later like call is not. Read
    from the record and the log as kept, so a later stretch and a restart find it the same."""
    request = context.request
    if not (request.get('typed') is True and context.kind == 'tool' and context.profile == 'cli'):
        return False
    first = next((one for one in starts if one.name == request.get('name')
                  and _parsed(one.arguments) == request.get('arguments', {})), None)
    return first is not None and first.call_id == written.call_id


PARALLEL = 'limits.parallel_tool_calls'
# The git tool's name (`tools.git.Git.name`) in the source `os`: a call of it that does more than read keeps its
# place among a reply's OS calls (`_in_order`).
GIT = 'git'
# Content parts, the structured result and a result's facts are kept in a result's metadata when each comes to no more
# than this, as JSON: the log's own bound, whatever the model (WP-278). The text the model reads carries the structured
# result after the summary while it comes to no more than `types.result_bytes` (as UTF-8), the calling model's own
# figure; past it, the summary and where the whole is, stored by the executor where the tool stored nothing
# (`_too_large`, `_keep_whole`).
LOG_BYTES = 16 * 1024
# What was put into a call's text for handles, as the log keeps it (`putIn`): so many entries at most, how many more there
# are in a member beside it, and so many characters of a path.
PUT_IN, PUT_IN_MORE = 'putIn', 'putInMore'
PUT_IN_MOST = 20
PUT_IN_PATH = 100
# The most of an address a question's sentence says; its card shows the whole.
ADDRESS_SHOWN = 300
# How long the calls still running are waited for once they are told to stop (the run stopped, or a write was
# refused); a tool that takes no notice by then is given up on and its thread left to end by itself.
STOP_WAIT_SECONDS = 3.0
# The answers to a limit: allow as many again as the limit (calls, or money), or finish the run here.
LIMIT_RAISE = 'limit_raise'
LIMIT_FINISH = 'limit_finish'
LIMIT_KINDS = {LIMIT_RAISE: ev.ALLOW_ONCE, LIMIT_FINISH: ev.REJECT_ONCE}
# The `code` of a result that is not the policy's own refusal.
OVER_LIMIT = 'limit'  # the run reached a limit and it was not raised
REJECTED = 'rejected'  # a person answered no
TASK_CHANGED = 'taskChanged'  # they said Do Not Run, a task of the project's plan the run works on having changed (`engine.plan_work`)
# On a question whose answer may let a call change something, for a run that keeps a task: not told to a program an agent started, as all under that key.
MAY_CHANGE = {ev.PLAN_TASK: {'changes': True}}
PLAN_GONE = 'planGone'  # the plan the question was about is not the one the call would change now (WP-466)
PLAN_GONE_WORDS = ('Nothing was changed: the project plan this call was about when the user was asked is not there under that number '
                   'or name any more. Another plan has it now, which nobody was asked about.')
# The member of a question's facts that says which plan of the project the call changes (`_work`); and the one that says which of its diagrams, a member of its own, so
# that what is asked of a plan's question is never found in a diagram's (WP-468).
CHANGES_PLAN, CHANGES_DIAGRAM = 'changesPlan', 'changesDiagram'
# Why the results a call gives a project's tasks are left out where nobody could be asked about them.
NOBODY_FOR_RESULTS = 'a result needs approval here, and nobody is there to approve it.'
UNANSWERED = 'unanswered'  # nobody answered: the question expired, or was walked away from
NO_RISK = 'risk'  # the tool could not say the call's risk
MALFORMED = 'malformed'  # the call is not a call: no name, or arguments that are not an object
UNKNOWN = 'unknown'  # no tool of that name in the set
ARGUMENTS = 'arguments'  # the arguments do not fit the tool's schema
RAISED = 'raised'  # the tool raised
NOT_A_RESULT = 'not_a_result'  # the tool returned something that is not a ToolResult
BLOCK = 'block'  # a search/replace block of the model's text that is no edit (WP-181, `agent.blocks`)
HOSTED = 'hosted'  # a call of a tool a model's host runs (`tools.host_search`), which is never run
# The media types what a tool stores as text, and as structured data, is kept under.
# A call's progress in the run's log (`ToolContext.progress`): the activity's type, how often at most, and the most
# of a message kept; how often at most one that carries the latest of a command's output or of a model's reply, and the
# most of it kept (its end, in bytes of UTF-8), taken from a tool that shows it alone (`Tool.live_output`).
PROGRESS = 'progress'
PROGRESS_SECONDS = 1.0
PROGRESS_WORDS = 200
OUTPUT_SECONDS = 0.5
OUTPUT_BYTES = 1024
TEXT_MEDIA = 'text/plain'
JSON_MEDIA = 'application/json'
# What a call waits for.
_APPROVAL, _LIMIT, _ROLE, _ELICIT, _ASKS = 'approval', 'limit', 'role', 'elicitation', 'asks'
# A server's question (WP-159): how one declined at once is recorded (its subagent's code), and the code of a call whose
# question was lost to a restart.
UNFIT, NOBODY, OFF, MISFIT, NO_MODEL = 'unfit', 'nobody', 'off', 'misfit', 'model'
LOST, LET_GO = 'lost', 'let_go'
# The question a role with no model asks (`tureen:question`, its `question`), and how long a choice is kept: for the run
# (read from its log), or for the session too (written into its settings' `roles`).
ROLE_QUESTION = 'role'
REMEMBER_RUN, REMEMBER_SESSION = 'run', 'session'
# The question a call asks the person itself (`tureen:question`, its `question`; `types.Asking`, WP-290).
CALL_QUESTION = 'call'
ROLE_SCHEMA = {'type': 'object', 'required': ['hostId', 'model', 'remember'], 'additionalProperties': False,
               'properties': {'hostId': {'type': 'string', 'minLength': 1}, 'model': {'type': 'string', 'minLength': 1},
                              'remember': {'enum': [REMEMBER_RUN, REMEMBER_SESSION]}}}
# The mark the executor's own interrupts carry under Tureen's key (`asker`), by which it knows them again.
ASKER = 'executor'
# On each interrupt the executor asks with, under Tureen's key: the bytes its round's results are measured by, which
# the stretch that takes the calls up reads back (`resume`), so that it needs no host for the model's context (WP-278);
# and, written only where true, that the figure follows a context the model is known to be loaded with (`CONTEXT_KEY`,
# `ToolContext.context_known`, WP-279): an interrupt without it is taken as a context not known.
RESULT_KEY = 'resultBytes'
CONTEXT_KEY = 'contextKnown'
# And how many tokens of a project's plan the calling model can rewrite whole (`ToolContext.rewrites`), written only where that is known (WP-466).
REWRITES_KEY = 'rewriteTokens'
# What a sub-agent's question names it by under Tureen's key: `{id, name}` (WP-259).
AGENT = 'agent'
# How long an agent waits on another's permit of the host's search being taken up (`permit`), in seconds.
PERMIT_WAIT = 30.0
_PERMIT_NONE, _PERMIT_OPEN, _PERMIT_ANSWERED = 'none', 'open', 'answered'
# The code of a call a sub-agent waited on that the run ended before it was taken up (`close_waiting`).
RUN_ENDED = 'run_ended'
# The risk a call whose role has no model is checked with before its model is chosen (`_facts`).
_UNBOUND = Risk(READ)
# A call waiting its turn behind another agent's (WP-260): how often it looks for the stretch's end, and how it ends
# there, unrun (its code, and the words its model reads).
TURN_SECONDS = 0.25
NOT_RUN = 'not_run'
NOT_RUN_WORDS = ('This call did not run: it was waiting its turn behind a call of another agent of this run on the '
                 'same files when the run stopped to wait (for the user, or a pause). Nothing was done by it; make the '
                 'call again if it is still needed.')


@dataclass
class Written:
    """A call as the log holds it: its id in the log, its name ('' when the model gave none), its arguments as text,
    the model's own id for it (None when it gave none), which a provider is answered with, and the mark of the reply
    it came in (`round_id`). `filled`: its arguments were filled already by whoever wrote it (a recipe's player,
    `write_calls(filled=True)`), handles in text among them, so no `{{handle}}` in its text is read again. `block`: the
    number of the search/replace block of the reply's text it was made for (WP-181), None for a call the model made.
    `check`: the call is a recipe's check (WP-231, `write_calls(check=True)`), which its question says. `permit`: the call
    Tureen makes to ask once for a run whether a model's host may run its tool (`permit`, WP-254). `owner`: the agent
    of the run whose call it is, as its start says (`agent.owner`; None for the run's first). `through`: the arguments
    of `call_tool` as the model wrote them, where the call was made through it; `name` and `arguments` are then those of
    the tool it calls (`called.called`), or its own where it names none it can."""
    call_id: str
    name: str
    arguments: str
    model_id: Optional[str] = None
    round_id: Optional[str] = None
    filled: bool = False
    block: Optional[int] = None
    check: bool = False
    permit: bool = False
    owner: Optional[str] = None
    through: Optional[str] = None

    @classmethod
    def of(cls, call_id: str, name: str, text: str, *more) -> 'Written':
        """The call written under `name` with the arguments `text`, read as what it calls; `more`, its other fields."""
        meant, arguments = called_as(name, text)
        made = cls(call_id, meant, arguments, *more)
        made.through = text if name == CALL else None
        return made


@dataclass
class Settled:
    """How one call ended. `content` is what the model reads; `metadata` is what the result's metadata holds under
    Tureen's key; `result` is the tool's own, when it ran in this stretch and returned one; `message_id` the
    result's id in the log. `call_id` is the call's id in the log; `model_id` the model's own id for it, None when it
    gave none. `permit`: the call was the permit of a tool a model's host runs (`Written.permit`)."""
    call_id: str
    name: str
    ending: str
    content: str
    metadata: dict = field(default_factory=dict)
    result: Optional[ToolResult] = None
    message_id: str = ''
    model_id: Optional[str] = None
    permit: bool = False

    @property
    def code(self) -> Optional[str]:
        return self.metadata.get('code')


@dataclass
class Round:
    """What became of one model reply's calls so far. `settled`: a `Settled` for each call that has its result, in
    the order of the calls. `waiting`: the calls (`Written`) that wait for an answer. `ask`: None, or the outcome the
    kind returns from `run` to end the stretch and wait (`context.ask(...)`). `limit`: None, or the limit the run
    reached and nobody raised (`{'key', 'value'}`), at which the kind finishes the run. `unanswered`: an approval
    of the round was left unanswered (it expired, or the person walked away), which a kind may take as nobody being
    there; never for a permit (`Executor.permit`), without which the run goes on."""
    settled: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    ask: Any = None
    limit: Optional[dict] = None
    unanswered: bool = False


@dataclass
class _Asked:
    """An answer to an approval interrupt of the executor's: the option chosen (None for no answer, or one not
    offered), the person's message, the options offered and the facts kept in the interrupt, and the boxes ticked."""
    option: Optional[str]
    message: Optional[str]
    facts: dict
    ticked: tuple = ()
    withheld: bool = False  # it allowed the call, which was not to run once a task had changed (`_task_news`)


@dataclass
class _Call:
    """One call while it is settled."""
    written: Written
    tool: Any = None
    arguments: Optional[dict] = None
    risk: Optional[Risk] = None
    off: bool = False  # its tool is in the run's set and switched off (`ToolSet.is_off`): the policy refuses it
    allowed_by: Optional[str] = None
    settled: Optional[Settled] = None
    logged: bool = False  # its result is in the log already
    asked: Optional[_Asked] = None  # the answer it was given, when it waited on an approval
    answer: Optional[str] = None  # the option that let it run
    waits: Optional[str] = None  # _APPROVAL, _LIMIT, _ROLE, _ELICIT or _ASKS: it waits for an answer
    role: Optional[tuple] = None  # (name, kind) of the role with no model it waits on (_ROLE)
    unanswered: bool = False  # a question about it was left unanswered
    verdict: Any = None  # the policy's Ask, which its approval is worded from once the round's tools have run
    pending: Any = None  # (verdict, count, answers) of a call the policy allowed, until its tool has confirmed it
    confirmed: bool = False  # its tool's `confirm` ran for it (in this stretch, or before it was asked about)
    confirming: Any = None  # what the tool's `confirm` gave: a Risk, or the exception it raised
    cancel: Any = None
    thread: Optional[threading.Thread] = None
    outcome: Any = None  # what the tool's thread gave: (result or exception, seconds)
    stored: list = field(default_factory=list)  # the URL of each artifact its tool stored, in order
    question: Any = None  # the server's question it waits on (`questions.Question`), or follows once answered
    asking: Optional[Asking] = None  # the question its tool asks the person (_ASKS)
    reply: Optional[dict] = None  # the answer to that question, which the tool is run again with (`ToolContext.reply`)
    began: Optional[float] = None  # when its tool first ran, for how long it took
    source: Optional[str] = None  # the source its tool was registered under (`ToolSet.source`)
    own: Optional[ToolContext] = None  # the context its tool ran with: what the note on its result goes by
    earlier: Optional[tuple] = None  # a permit's: (the option a person chose in an earlier turn, that turn's run)
    gone_by: Optional[str] = None  # that run, once the call went by its answer in place of asking
    put_in: dict = field(default_factory=dict)  # what was put into its text for handles (`_put_in`); {} for nothing
    # why the results it gives a project's tasks are left out (`ToolContext.without_results`), where the rest goes on
    without: Optional[str] = None
    said_put_in: str = ''  # the same as the model reads it after an outside server's result (`_said_put_in`)


@dataclass
class _Log:
    """What the run's log says, read in one pass: each model's call (`Written`, by id) and each result (by call id);
    the answers given in the run, and those given to the stretch open now (`latest`); the limits raised; how many of
    the model's calls the policy let run, and what results and replies cost in all (None when none said); and the
    first and last time of each stretch (`stretches`, by its id, in the scale of `run_events.at`), for the time
    worked."""
    starts: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)
    answers: list = field(default_factory=list)
    latest: list = field(default_factory=list)
    raised_calls: float = 0
    raised_budget: float = 0
    raised_turns: float = 0
    raised_minutes: float = 0
    raised_edits: dict = field(default_factory=dict)  # a path: the failed edits of it allowed beyond the limit
    roles: dict = field(default_factory=dict)  # a role's name: the (host id, model) chosen for it in the run, the last
    made: int = 0
    spent: Optional[float] = None
    stretches: dict = field(default_factory=dict)  # a stretch's id: [its first event's time, its last's]
    plan_begun: bool = False  # the run began by planning (`agent.plan_first.begun`, WP-285)
    plan_approved: bool = False  # the run's plan was approved in it (`agent.plan_first`, WP-285)
    skills: Optional[dict] = None  # the list of skills the run was given (`agent.skill_list.kept`, WP-298)
    planning: bool = False  # the run plans first and its plan is not approved (`_planning`), set as a round settles
    documents: bool = False  # and the agent whose round it is may write the plan document (WP-322a), set with it
    plans: bool = False  # and it has the tools that change a plan of its project (WP-466), set with it


def _text(arguments: Any) -> str:
    """A call's arguments as the log keeps them. None or '' (a tool with no parameters, as some servers send it) is
    the empty object."""
    if arguments is None or arguments == '':
        return '{}'
    if isinstance(arguments, str):
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return ''


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return text


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def _measured(item: dict, figure: int, known: bool = False, rewrites: Optional[int] = None) -> dict:
    """An interrupt with the bytes its round's results were measured by kept under Tureen's key (`RESULT_KEY`),
    whether the context they follow is known (`CONTEXT_KEY`), written only where it is, and how much of a plan the model can rewrite (`REWRITES_KEY`), where that is."""
    metadata = dict(item.get('metadata') or {})
    metadata[ev.TUREEN] = {**(metadata.get(ev.TUREEN) or {}), RESULT_KEY: figure,
                           **({CONTEXT_KEY: True} if known else {}), **({REWRITES_KEY: rewrites} if rewrites is not None else {})}
    return {**item, 'metadata': metadata}


def _known(caller: Optional[Caller]) -> bool:
    """Whether the calling model's context is known: a whole number of tokens above 0 (`Caller.context`)."""
    return caller is not None and type(caller.context) is int and caller.context > 0


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _example(value: Any) -> Optional[str]:
    """A path into a structured value to give as an example: its first member's name, or `[0]` for a list; None for
    neither, or a name a path cannot hold."""
    if isinstance(value, list) and value:
        return '[0]'
    if isinstance(value, dict) and value:
        first = next(iter(value))
        return first if handles.PATH.fullmatch('.' + first) else None
    return None


def _put_in(found: Iterable[handles.Put]) -> dict:
    """What was put into a call's text (`handles.put_in`) as the log keeps it: `PUT_IN`, and `PUT_IN_MORE` where there are
    more than are kept; {} for nothing."""
    entries = [{'handle': put.handle, **({'path': _cut_path(put.path)} if put.path else {}), 'characters': put.characters,
                'count': put.count, 'artifactUrl': artifact_url(put.artifact_id)} for put in found]
    more = len(entries) - PUT_IN_MOST
    return {} if not entries else {PUT_IN: entries[:PUT_IN_MOST], **({PUT_IN_MORE: more} if more > 0 else {})}


def _cut_path(path: str) -> str:
    return path if len(path) <= PUT_IN_PATH else path[:PUT_IN_PATH - 1] + '…'


def _kept_put_in(facts: dict) -> dict:
    """What an interrupt's facts keep of what was put in (`_put_in`)."""
    return {key: facts[key] for key in (PUT_IN, PUT_IN_MORE) if key in facts}


def _said_put_in(put_in: dict, most: int) -> str:
    """What a model reads of what was put into its call to an outside server (`_put_in`): a line for each handle, whole and
    in order, within a quarter of the `most` bytes it reads of a result, then how many more there are; '' for nothing."""
    entries = put_in.get(PUT_IN) or []
    more = put_in.get(PUT_IN_MORE, 0)
    lines: list = []
    for entry in entries:
        name = entry['handle'] + entry.get('path', '')
        characters, count = entry['characters'], entry['count']
        line = (f'{name} ({characters:,} character{"" if characters == 1 else "s"}) was put in for {{{{{name}}}}}'
                f'{f", {count} times" if count > 1 else ""}.')
        if len('\n'.join([*lines, line]).encode('utf-8', 'replace')) > most // 4:
            break
        lines.append(line)
    more += len(entries) - len(lines)
    if more:
        lines.append(f'{more}{" more" if lines else ""} text{" was" if more == 1 else "s were"} put in for handles.')
    return '\n'.join(lines)


def _too_large(summary: str, size: int, artifact: Optional[str], ctx: Optional[ToolContext], value: Any,
               text: str) -> str:
    """What a model reads of a result whose structured part, `text` as compact JSON of `value`, is too long to give
    after the summary (`types.result_bytes`): the summary, and where the whole is: under the result's handle, read as
    the run can (`types.how_to_read`), with a path into it taken from the value. Where it could not be kept
    (`_keep_whole`), the beginning of its JSON that fits."""
    if not artifact:
        room = max(result_bytes(ctx) - len(summary.encode('utf-8')) - 200, 0)
        note = (f'The structured result ({size} bytes as JSON) could not be kept, and is too long to give whole: its '
                f'beginning follows.\n{_start_of(text, room)}')
        return f'{summary}\n{note}' if summary else note
    note = f'The structured result ({size} bytes as JSON) is too large to give here. It is stored whole as {artifact}'
    example = _example(value)
    if ctx is not None and ctx.reads_results:
        note += f'. {how_to_read(artifact, ctx)}' + (f' {how_to_read(artifact, ctx, path=example)}' if example else '')
    else:  # `{{handle}}` alone, whole or by a path
        note += (f': write {{{{{artifact}}}}} in a later call to put it into text'
                 + (f', or a path such as {{{{{dotted(artifact, example)}}}}} for one part of it' if example else '')
                 + '.')
    return f'{summary}\n{note}' if summary else note


def _start_of(text: str, most: int) -> str:
    """The start of `text`, at most `most` bytes of it as UTF-8, whole characters."""
    return text.encode('utf-8', 'replace')[:most].decode('utf-8', 'ignore')


def _keep_whole(outcome: Any, ctx: ToolContext, cancel: Any = None) -> None:
    """Store, as the next `text#n` of the session, the structured part of a tool's result that is too long for a model
    to read (`types.result_bytes`) where the tool stored nothing, and make it the result's artifact, on the tool's
    thread as it ends, so that its URL is among those the call stored. Where it cannot be kept, the result keeps none
    and its note says so (`_too_large`). Nothing is stored for a result that will be refused as ill-typed
    (`_ill_typed`), nor for a call stopped or given up on (`cancel`, which `_give_up` cancels too): its result is
    not read, and a handle it took would leave a gap in the session's numbers."""
    if not isinstance(outcome, ToolResult) or outcome.error is not None or outcome.artifact is not None \
            or outcome.structured is None or ctx.store_artifact is None:
        return
    if (cancel is not None and cancel.is_cancelled()) or _ill_typed(outcome) is not None:
        return
    try:
        size = len(_compact(outcome.structured).encode('utf-8'))
    except (TypeError, ValueError, RecursionError):
        return  # not JSON: `_from_tool` says so
    if size <= result_bytes(ctx):
        return
    try:
        outcome.artifact = ctx.store_artifact('text', structured=outcome.structured)
    except Exception:
        log.warning('The structured result of the call %s could not be kept', ctx.call_id, exc_info=True)


def _has_bytes(value: Any) -> bool:
    """Whether a content part carries bytes: `data`, `blob`, or a `data:` URL anywhere inside it."""
    if isinstance(value, dict):
        return 'data' in value or 'blob' in value or any(_has_bytes(inner) for inner in value.values())
    if isinstance(value, list):
        return any(_has_bytes(inner) for inner in value)
    return isinstance(value, str) and value[:5].lower() == 'data:'


def _small_parts(parts: Any) -> Optional[list]:
    """The content parts a result's metadata keeps: those with no bytes (an image is an artifact), when small."""
    if not isinstance(parts, list):
        return None
    kept = [part for part in parts if isinstance(part, dict) and not _has_bytes(part)]
    try:
        text = _compact(kept)
    except (TypeError, ValueError, RecursionError):
        return None
    return kept if kept and len(text.encode('utf-8')) <= LOG_BYTES else None


def _permit_result(rows: Iterable[dict], name: str) -> Optional[dict]:
    """Tureen's metadata of the result of a run's permit for the host's tool `name` (`Executor.permit`), from its log;
    None where no permit has a result."""
    found = None
    for row in rows:
        event = row['event']
        if row['type'] == ev.TOOL_CALL_START and _ours(event).get('permit') is True and event['toolCallName'] == name:
            found = event['toolCallId']
        elif found is not None and row['type'] == ev.TOOL_CALL_RESULT and event['toolCallId'] == found:
            return _ours(event)
    return None


def _number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and value >= 0)


def _ill_typed(result: ToolResult) -> Optional[str]:
    """What is wrong with a result whose fields the event's schema or the store's JSON would refuse; None when
    nothing is."""
    if not isinstance(result.summary, str):
        return 'summary'
    if result.error is not None and not isinstance(result.error, str):
        return 'error'
    for key in ('artifact', 'code'):
        if getattr(result, key) is not None and not isinstance(getattr(result, key), str):
            return key
    for key in ('host', 'model'):
        if not isinstance(getattr(result, key), str):
            return key
    content = result.content
    if not isinstance(content, list) or not all(isinstance(part, dict) for part in content):
        return 'content'
    if any(part.get('type') == 'text' and not isinstance(part.get('text'), str) for part in content):
        return 'content'
    if result.structured is not None and not isinstance(result.structured, dict):
        return 'structured'
    try:
        _compact([content, result.structured])
    except (TypeError, ValueError, RecursionError):
        return 'content' if result.structured is None else 'structured'
    if result.facts is not None:
        try:
            if not isinstance(result.facts, dict) or len(_compact(result.facts).encode('utf-8')) > LOG_BYTES:
                return 'facts'
        except (TypeError, ValueError, RecursionError):
            return 'facts'
    if result.cost is not None and not _number(result.cost):
        return 'cost'
    if result.usage is not None:
        # One entry of `usage`, as `events.token_usage` makes it: naming its provider and model.
        usage = result.usage
        if not isinstance(usage, dict) or not all(isinstance(usage.get(key), str) and usage[key]
                                                  for key in ('provider', 'model')):
            return 'usage'
        try:
            ev.validate(usage, 'TokenUsage')
        except Exception:
            return 'usage'
    if not _number(result.elapsed_seconds):
        return 'elapsed_seconds'
    return None


def _model_call(call: Any) -> Optional[dict]:
    """The model's call as the start event keeps it under Tureen's key (`call`), as the chat keeps a call: when it
    is an object JSON can hold."""
    if not isinstance(call, dict):
        return None
    try:
        return json.loads(_compact(call))
    except (TypeError, ValueError, RecursionError):
        return None


def _chosen(entry: Optional[dict], offered: Iterable[str]) -> tuple:
    """The (option, message) of a resume entry: (None, None) for no entry, one abandoned, or an option not offered."""
    if entry is None or entry.get('status') != ev.RESOLVED or not isinstance(entry.get('payload'), dict):
        return None, None
    payload = entry['payload']
    option = payload.get('optionId')
    message = payload.get('message')
    if option not in offered:
        return None, None
    return option, message if isinstance(message, str) and message.strip() else None


def _unread(written: Written, tools: ToolSet) -> Optional[tuple]:
    """Why a call made through `call_tool` is no call of an outside tool of the run: (the words its model reads, the
    code), or None where it is one. The run need not be offered `call_tool`, which goes by how many outside tools are on
    as each stretch starts: a call that names an outside tool of the set is that tool's all the same, and only one that names
    none is then an unknown tool's. Its own arguments that are no object are a malformed call, as any tool's."""
    outer = _parsed(written.through or '')
    if not isinstance(outer, dict):
        return tools.check_call({'function': {'name': CALL, 'arguments': outer}}).error, MALFORMED
    given = outer.get(CALLED)
    name = given.strip() if isinstance(given, str) else ''
    found: Any = tools.get(tools.repaired(name)) if name else None
    if found is None or found.server_id is None or written.name == CALL:
        server = tools.server_without(name) if found is None else None
        if server is not None:
            return gone_words(name, server), UNKNOWN
        if CALL not in tools:
            return tools.check_call({'function': {'name': CALL, 'arguments': outer}}).error, UNKNOWN
        if name:
            caller: Any = tools.get(CALL)
            return caller.refused(name, found is not None), UNKNOWN if found is None else ARGUMENTS
    words = form_fault(outer)
    return None if words is None else (words, ARGUMENTS)


def _as_written(tools: ToolSet, name: str) -> bool:
    """Whether no handle in the arguments of a call of `name` is replaced (`Tool.as_written`)."""
    return getattr(tools.get(name), 'as_written', False) is True


def _ticked(entry: Optional[dict], item: dict) -> Optional[tuple]:
    """The ids of the boxes a resume entry says are ticked, of those the interrupt has (`boxes`); None where it names
    another."""
    payload = entry.get('payload') if entry is not None else None
    given = payload.get('ticked') if isinstance(payload, dict) else None
    if given is None:
        return ()
    asked = [box.get('id') for box in _ours(item).get('boxes') or () if isinstance(box, dict)]
    return tuple(given) if isinstance(given, list) and all(each in asked for each in given) else None


def _offered(item: dict) -> list:
    return [option.get('optionId') for option in _ours(item).get('options') or () if isinstance(option, dict)]


def _task_news(entries: Iterable[dict]) -> Optional[str]:
    """What the agent is told of the tasks that changed, where the person said that no call that waited and changes something is to run (`engine.plan_work.withheld`);
    None where nothing of the kind was said. It is on every answer of the stretch, so that each agent of the run has it."""
    found = next((given for given in map(ev.plan_task, entries) if isinstance(given, dict)), None)
    return found['words'] if found is not None and isinstance(found.get('words'), str) else None


def changes(risk: Risk) -> bool:
    """Whether a call changes something, or may, so that it is not to run by a yes from before the task it is for changed: a write (a file, a note, a tool of an outside server that
    does not say it only reads), a paid call, a command, and what its risk says besides (`Risk.changes`). Not one the run is let go on with unasked (`Risk.unasked`)."""
    return risk.changes or risk.risk_class in (WRITE, PAID, EXECUTE) and not risk.unasked


def _approval_of(item: dict) -> bool:
    """Whether an interrupt is one of the executor's approvals: it carries the executor's mark, names its call and
    keeps the call's facts."""
    ours = _ours(item)
    return (item.get('reason') == ev.APPROVAL and ours.get('asker') == ASKER and bool(item.get('toolCallId'))
            and isinstance(ours.get('tool'), str))


def _limit_of(item: dict) -> bool:
    """Whether an interrupt is the executor's limit: it carries the executor's mark and names the limit and the
    calls waiting on it."""
    ours = _ours(item)
    return (item.get('reason') == ev.LIMIT and ours.get('asker') == ASKER and isinstance(ours.get('calls'), list)
            and isinstance(ours.get('limit'), dict))


def _question_of(item: dict) -> bool:
    """Whether an interrupt is the executor's question of which model a role is to use: it carries the executor's
    mark, names its call and the role."""
    ours = _ours(item)
    return (item.get('reason') == ev.QUESTION and ours.get('asker') == ASKER and ours.get('question') == ROLE_QUESTION
            and bool(item.get('toolCallId')) and isinstance(ours.get('role'), str))


def _call_question_of(item: dict) -> bool:
    """Whether an interrupt is the question a call's tool asked the person itself (`types.Asking`, `_call_question`):
    it carries the executor's mark and names its call."""
    ours = _ours(item)
    return (item.get('reason') == ev.QUESTION and ours.get('asker') == ASKER and ours.get('question') == CALL_QUESTION
            and bool(item.get('toolCallId')))


def _elicitation_of(item: dict) -> bool:
    """Whether an interrupt is a server's question put by the executor (`_elicitation`): it names its call."""
    return (item.get('reason') == ev.ELICITATION and bool(item.get('toolCallId'))
            and isinstance(_ours(item).get(questions.KEY), dict))


def _action_of(item: dict, entry: Optional[dict]) -> tuple:
    """The answer to a server's question as the server is sent it: (action, content). Accept with its content;
    decline and cancel as they are; walking away is cancel; an expiry, and a question closed unattended, decline."""
    if entry is not None and entry.get('status') == ev.RESOLVED and isinstance(entry.get('payload'), dict):
        # The engine checked the payload against the interrupt's schema: `accept` with its content, the others with
        # none (`questions.response_schema`).
        payload = entry['payload']
        action = payload.get('action')
        if action == questions.ACCEPT and isinstance(payload.get('content'), dict):
            return action, payload['content']
        if action in (questions.DECLINE, questions.CANCEL):
            return action, None
    if entry is None or _ours(entry).get('unattended') or _past(item.get('expiresAt')):
        return questions.DECLINE, None
    return questions.CANCEL, None


def _past(expires: Any) -> bool:
    """Whether an interrupt's `expiresAt` has passed: its question expired, rather than being walked away from."""
    if not isinstance(expires, str):
        return False
    try:
        return datetime.fromisoformat(expires.replace('Z', '+00:00')).timestamp() <= time.time() + 1.0
    except ValueError:
        return False


def released(task_id: str) -> int:
    """Let go of every server's question run `task_id` holds (see the module), and end every command it keeps running
    (`tools.running.release`, WP-266: asked, never waited for): for its kind to call once the run is cancelled, deleted
    or ended (`RunKind.released`). How many questions there were."""
    running.release(task_id)
    return questions.release(task_id)


def _picked(entry: Optional[dict]) -> Optional[tuple]:
    """The (host id, model, remember) a resume entry chose for a role; None for no entry, one abandoned, or one
    that is not such a choice."""
    if entry is None or entry.get('status') != ev.RESOLVED or not isinstance(entry.get('payload'), dict):
        return None
    payload = entry['payload']
    host_id, model, remember = payload.get('hostId'), payload.get('model'), payload.get('remember')
    if not (isinstance(host_id, str) and host_id and isinstance(model, str) and model
            and remember in (REMEMBER_RUN, REMEMBER_SESSION)):
        return None
    return host_id, model, remember


def _touched(call: '_Call') -> Optional[str]:
    """The path a file tool's call names, as checked; None for any other call."""
    risk = call.risk
    return risk.where.path if risk is not None and risk.where is not None and risk.command is None else None


def _paths_of(call: '_Call') -> tuple:
    """Every path a file tool's call names, as checked (`Risk.where` with `Risk.names`: each of `grep`'s paths, a
    read-only git call's working folder); none for a command or any other call."""
    risk = call.risk
    if risk is None or risk.command is not None:
        return ()
    return tuple(dict.fromkeys(([risk.where.path] if risk.where is not None else []) + list(risk.names)))


def _in_order(call: '_Call') -> bool:
    """Whether the call keeps its place among the reply's OS calls: a command, or a git call that does more than
    read (a read-only one is a read of its working folder, by `_paths_of`)."""
    risk = call.risk
    return risk is not None and (risk.command is not None
                                 or call.source == OS and call.written.name == GIT and risk.risk_class != READ)


def _meets(one: tuple, other: tuple) -> bool:
    """Whether two calls' paths meet: the same path, or a folder of one that holds a path of the other."""
    return any(paths.within(path, folder) or paths.within(folder, path) for path in one for folder in other)


def _waits_for(call: '_Call', ahead: list) -> bool:
    """Whether `call` must wait for one of `ahead`, the calls before it in the round that have not ended: one of the
    two changes files and their paths meet (`_meets`), or one of the two keeps its place (`_in_order`) and the other
    is an OS call too, a file tool's, a command or a git call. Two reads run at once, and a call that is no OS call
    beside any other, but one of a tool whose calls keep their order (`Tool.in_turn`), which waits for that tool's."""
    named = _paths_of(call)
    for other in ahead:
        if getattr(call.tool, 'in_turn', False) and other.tool is call.tool:
            return True
        theirs = _paths_of(other)
        if WRITE in (_class(call), _class(other)) and _meets(named, theirs):
            return True
        if (_in_order(call) or _in_order(other)) and (named or _in_order(call)) and (theirs or _in_order(other)):
            return True
    return False


def _os_call(call: '_Call') -> bool:
    """Whether a call is one `_waits_for` may order: a file tool's, a command or a git call."""
    return bool(_paths_of(call)) or _in_order(call)


def _turn(holding: owners.Held, token: object, call: '_Call', wake: threading.Condition) -> bool:
    """Whether `call`, of the round `token`, may start beside the other agents' rounds (WP-260): none of their OS calls
    in flight and none that came before it and waits its turn makes it wait (`_waits_for`). When it may, it is in flight
    from now; else it waits its turn, kept in the order it came, its round woken (`wake`) as the others' calls end."""
    with holding.lock:
        queued = next((index for index, (round_, one, _wake) in enumerate(holding.queue) if one is call), None)
        ahead = [one for round_, one, _wake in holding.queue[:queued] if round_ is not token]
        if _waits_for(call, [*(one for round_, one in holding.flight if round_ is not token), *ahead]):
            if queued is None:
                holding.queue.append((token, call, wake))
            return False
        if queued is not None:
            del holding.queue[queued]
        holding.flight.append((token, call))
        return True


def _leave(holding: owners.Held, call: Optional['_Call'] = None, token: object = None, wake: bool = True) -> None:
    """`call` is neither in flight nor waiting its turn any more; or, with `token`, the round has ended: none of its
    calls waits its turn, and none is in flight but one whose tool still runs (given up on, it leaves as it ends), so
    that a call put in flight and never started holds nobody back. Every round waiting its turn is woken to look again;
    called with no round's condition held, or else with `wake` False (each looks again within `TURN_SECONDS`), so that
    no two rounds' conditions are ever taken nested."""
    with holding.lock:
        if call is not None:
            holding.flight[:] = [(round_, one) for round_, one in holding.flight if one is not call]
        if token is not None:
            holding.flight[:] = [(round_, one) for round_, one in holding.flight if round_ is not token
                                 or (one.thread is not None and one.thread.is_alive())]
        holding.queue[:] = [entry for entry in holding.queue
                            if entry[1] is not call and (token is None or entry[0] is not token)]
        wakes = list(dict.fromkeys(entry[2] for entry in holding.queue)) if wake else []
    for condition in wakes:
        with condition:
            condition.notify_all()


def _waiting_turn(holding: Optional[owners.Held], token: object) -> list:
    """The calls of the round `token` waiting their turn behind another agent's."""
    if holding is None:
        return []
    with holding.lock:
        return [one for round_, one, _wake in holding.queue if round_ is token]


def _block_path(call: '_Call', tool_context: ToolContext) -> Optional[str]:
    """The file a block's call names: as checked, or for one never checked (no edit) its path resolved against the
    run's folders, as given where it cannot be."""
    path = _touched(call)
    if path is not None:
        return path
    arguments = _parsed(call.written.arguments)
    given = arguments.get('path') if isinstance(arguments, dict) else None
    if not isinstance(given, str) or not given:
        return None
    try:
        return tool_context.folders.resolve(given) if tool_context.folders is not None else given
    except (paths.PathError, ValueError, OSError):
        return given


def _failed_before(call: '_Call', calls: list, tool_context: ToolContext) -> Optional[int]:
    """The number of a block of the round before `call`, a block's call too, that names the same file and did not
    end `ok`: then `call` is not applied, the file perhaps not being as it expects (WP-181). None otherwise."""
    if call.written.block is None:
        return None
    path = _block_path(call, tool_context)
    for other in calls:
        if other is call:
            return None
        if (other.written.block is not None and other.settled is not None and other.settled.ending != ev.ENDED_OK
                and path is not None and _block_path(other, tool_context) == path):
            return other.written.block
    return None


def _after_failed(number: int) -> str:
    return (f'This block was not applied: block {number} before it names the same file and was not applied, so the '
            'file may not be as this block expects. Nothing was changed by it; read the file, then send what is still '
            'needed again.')


def _class(call: '_Call') -> Optional[str]:
    return call.risk.risk_class if call.risk is not None else None


def _answer_of(option: str, facts: dict) -> policy.Answer:
    return policy.Answer(option, facts.get('tool', ''), facts.get('risk', ''), facts.get('hostId'), facts.get('model'),
                         facts.get('site'), facts.get('source'), facts.get('path'), facts.get('folder'),
                         facts.get('command'), facts.get('contained'), facts.get('network'),
                         bool(facts.get('reaches')), _reads_kept(facts)[0], _keeps_kept(facts)[0],
                         facts.get('covers') is True, _covered_kept(facts))


def _work(risk: Risk) -> dict:
    """What an OS tool's call keeps in its question beside its class (step 7, WP-172), as the card shows it and a
    later stretch compares it: the path it names, or for a command the folder it runs in (`path`), the granted folder
    that holds that (`folder`, None outside) with its trust level, whether it is `outside` the run's folders and why it
    is `protected`; the `command` with whether it is `contained` and has the `network`, and the skill and the script it
    names (`Risk.script`)."""
    facts: dict = {}
    where = risk.where
    if where is not None:
        facts.update({'path': where.path, 'folder': where.grant.path if where.grant is not None else None,
                      'trust': where.trust, 'outside': not where.inside, 'protected': where.protected})
    if risk.command is not None:
        facts.update({'command': risk.command, 'contained': risk.contained, 'network': risk.network})
    if risk.ask_every:
        facts['askEvery'] = True
    if risk.reaches:
        facts['reaches'] = True
    if risk.script is not None:  # a script of a loaded skill (WP-301): its question, its card and its result say so
        facts.update(risk.script.facts())
    if risk.reads is not None:  # the server `read_resource` asks, and the address as it is shown (WP-366)
        facts['reads'] = {'serverId': risk.reads.server_id, 'server': clean(risk.reads.server),
                          **({'address': risk.reads.address} if risk.reads.address is not None else {})}
    if risk.plan is not None and risk.plan.diagram is not None:  # the diagram of the project it draws, or that this run makes it, and the hash (WP-468)
        facts[CHANGES_DIAGRAM] = {'project': risk.plan.project, 'diagram': risk.plan.diagram, 'name': risk.plan.name, 'asks': risk.plan.asks}
    elif risk.plan is not None:  # the plan of the project it changes, and a hash of what it would do (WP-466)
        facts[CHANGES_PLAN] = {'project': risk.plan.project, 'plan': risk.plan.plan, 'name': risk.plan.name,
                               'asks': risk.plan.asks, 'parts': risk.plan.parts}
    if risk.keeps is not None:  # where it keeps something for later, and the file it takes in (WP-370)
        facts['keeps'] = {'into': risk.keeps.into, 'name': clean(risk.keeps.name),
                          **({'path': risk.keeps.path} if risk.keeps.path is not None else {})}
    return facts


def _reads_kept(facts: dict) -> tuple:
    """The id of the server and the address a question's facts keep of a call of `read_resource`; None for each of any
    other's."""
    found = facts.get('reads')
    return (found.get('serverId'), found.get('address')) if isinstance(found, dict) else (None, None)


def _keeps_kept(facts: dict) -> tuple:
    """Where a call keeps something for later and the file it takes in, as a question's facts have them (`Risk.keeps`); None
    for each of any other's."""
    found = facts.get('keeps')
    return (found.get('into'), found.get('path')) if isinstance(found, dict) else (None, None)


def _plan_kept(facts: dict) -> tuple:
    """The project, the plan and the hash of what the call would do, as a question's facts have them (`Risk.plan`); None for each of
    any other's."""
    found = facts.get(CHANGES_PLAN)
    return (found.get('project'), found.get('plan'), found.get('asks')) if isinstance(found, dict) else (None, None, None)


def _diagram_kept(facts: dict) -> tuple:
    """The same of a diagram of the project: the project, the diagram as `PlanChange.diagram` has it, and the hash."""
    found = facts.get(CHANGES_DIAGRAM)
    return (found.get('project'), found.get('diagram'), found.get('asks')) if isinstance(found, dict) else (None, None, None)


def _covered_kept(facts: dict) -> Optional[tuple]:
    """What a yes to a question is for, as its facts have it (`PlanChange.covered`); None for a call that changes neither a plan nor a diagram of the project."""
    if CHANGES_DIAGRAM in facts:
        return (DIAGRAM, *_diagram_kept(facts)[:2])
    return _plan_kept(facts)[:2] if CHANGES_PLAN in facts else None


def _asked_of_parts(facts: dict) -> bool:
    """Whether the call a question was about marked a task and gave its result, and nothing else (`PlanChange.parts`), so that a no lets the mark go on."""
    found = facts.get(CHANGES_PLAN)
    return isinstance(found, dict) and found.get('parts') is True


def _plan_gone(facts: dict, risk: Optional[Risk]) -> bool:
    """Whether a call that was asked about for one plan would now change another: that one was deleted, and its name is another's."""
    asked = _plan_kept(facts)[1]
    return asked is not None and risk is not None and risk.plan is not None and risk.plan.plan != asked


def _unkept(asked: _Asked) -> str:
    """Why the results of a call whose question was answered no, or not at all, are left out."""
    if asked.option is None:
        return 'nobody answered the request to keep it.'
    return 'the user did not allow it.' + (f' They said: {asked.message}' if asked.message else '')


def _gives_plan(settled: 'Settled') -> bool:
    """Whether a call was refused with what it changes of a plan as that is now (`tools.project_plan_changes`)."""
    return PLAN_GIVEN in (settled.metadata.get('facts') or {})


def _made_plan(answer: policy.Answer, result: Any) -> policy.Answer:
    """An answer to a call that was to make a plan, with the plan it made as the call's result says it (`types.PLAN_GIVEN`): its id is
    in no question, since the plan was not there yet."""
    given = (_ours(result).get('facts') or {}).get(PLAN_GIVEN) if isinstance(result, dict) else None
    made = given.get('plan') if isinstance(given, dict) and _ours(result).get('ending') == ev.ENDED_OK else None
    return replace(answer, plan=(answer.plan[0], made)) if answer.plan is not None and isinstance(made, str) else answer


def _compared(risk: Risk) -> tuple:
    """What a call's risk is compared by with the facts its question kept (`_same`, `_kept`), beside its class,
    always-ask mark, site, host and model: its path and folder, its command and how it runs, the outside server and address
    it reads, where it keeps something for later, with the file it takes in, and the plan or the diagram it changes, with what it would do."""
    where = risk.where
    ran = risk.command is not None
    plan, diagram = (risk.plan, None) if risk.plan is not None and risk.plan.diagram is None else (None, risk.plan)
    return (where.path if where is not None else None,
            where.grant.path if where is not None and where.grant is not None else None,
            risk.command, risk.contained if ran else None, risk.network if ran else None, risk.ask_every,
            risk.reaches, *((risk.reads.server_id, risk.reads.address) if risk.reads is not None else (None, None)),
            *((risk.keeps.into, risk.keeps.path) if risk.keeps is not None else (None, None)),
            *((plan.project, plan.plan, plan.asks) if plan is not None else (None, None, None)),
            *((diagram.project, diagram.diagram, diagram.asks) if diagram is not None else (None, None, None)))


def _kept_work(facts: dict) -> tuple:
    return (facts.get('path'), facts.get('folder'), facts.get('command'), facts.get('contained'),
            facts.get('network'), bool(facts.get('askEvery')), bool(facts.get('reaches')), *_reads_kept(facts),
            *_keeps_kept(facts), *_plan_kept(facts), *_diagram_kept(facts))


def _named_by(context, message: str, facts: dict) -> str:
    """A question's message for a person as the agent of `context` asks it: as it is for the run's first agent; a
    sub-agent's named, and `AGENT` (`{id, name}`) put among `facts` (WP-259)."""
    owner = owners.of(context)
    if owner is None:
        return message
    name = owners.name_of(context) or owner
    facts[AGENT] = {'id': owner, 'name': name}
    return _('Sub-agent {0}: {1}').format(clean(name), message)


def _money(value: float) -> str:
    """An amount in US dollars, as the app shows a cost (with the dollar sign in the words around it)."""
    return _amount(Decimal(str(value)))


def _option_name(option: str, profile: str) -> str:
    """An option's name on the card: "for this run" is "for this session" for a profile whose answers are its
    session's (`SESSION_ANSWERS`)."""
    if option == policy.ALLOW_RUN and profile in SESSION_ANSWERS:
        return _('Allow for This Session')
    return {policy.ALLOW_ONCE: _('Allow Once'), policy.ALLOW_RUN: _('Allow for This Run'),
            policy.ALLOW_ALWAYS: _('Always Allow'), policy.ALLOW_SITE: _('Always Allow This Site'),
            policy.ALLOW_PROJECT: _('Always Allow in This Project'),
            policy.ALLOW_SITE_PROJECT: _('Always Allow This Site in This Project'),
            policy.REJECT_ONCE: _('No'), policy.REJECT_ALWAYS: _('Never Allow'),
            policy.REJECT_PROJECT: _('Never Allow in This Project')}[option]


def _storer(context, kept: Optional[list] = None):
    """`ToolContext.store_artifact` for a call of the run `context`: what a tool made, kept as an artifact the run has
    taken, its handle given back (`types.ToolContext`); the URL of each added to `kept`, when given, in order."""
    def store_artifact(kind: str, *, text: Optional[str] = None, data: Optional[bytes] = None,
                       media_type: Optional[str] = None, structured: Any = None) -> str:
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f'Not a kind of artifact: {kind!r}')
        if sum(value is not None for value in (text, data, structured)) != 1:
            raise ValueError('An artifact is stored from one of text, data or structured')
        if text is not None:
            if not isinstance(text, str):
                raise ValueError('text is a string')
            body, media = text.encode('utf-8'), TEXT_MEDIA
        elif data is not None:
            if not isinstance(data, (bytes, bytearray)) or not isinstance(media_type, str) or not media_type.strip():
                raise ValueError('data is bytes, stored with its media type')
            body, media = bytes(data), media_type.strip()
        else:
            try:
                body, media = _compact(structured).encode('utf-8'), JSON_MEDIA
            except (TypeError, ValueError, RecursionError) as exc:
                raise ValueError(f'structured is not JSON: {exc}') from None
        if kind == 'image' and not media.lower().startswith('image/'):
            raise ValueError(f'An image is stored with an image media type, not {media}')
        row = context.store_artifact(body, media, kind)
        if kept is not None:
            kept.append(artifact_url(row['id']))
        return row['name']
    return store_artifact


_SURROGATE = re.compile('[\ud800-\udfff]')


def _end_of(text: str, most: int) -> str:
    """The end of `text`, at most `most` bytes of it as UTF-8, whole characters."""
    return text.encode('utf-8', 'replace')[-most:].decode('utf-8', 'ignore')


def _unasked(tools: ToolSet, name: str) -> bool:
    """Whether `name` is a tool of the set that changes nothing but the run's own record (`Tool.unasked`, the agent's
    plan, WP-265): never stopped at a limit nor counted toward Maximum tool calls."""
    return bool(getattr(tools.get(tools.repaired(name)), 'unasked', False))


def _progress(context, call_id: str, output: bool = False) -> Callable[[dict], None]:
    """`ToolContext.progress` for one call: an `ACTIVITY_SNAPSHOT` of the type `progress` in the run's log, one
    activity for the call, its content the call's id, `progress`, and `total` and `message` where given (the
    message the server's words, cleaned as outside text and cut); at most one each `PROGRESS_SECONDS`, and none once
    the run has stopped. For a tool that shows it (`output`, its `Tool.live_output`) alone, a notice's `output`, the
    latest of a command's output (`tools.runner`) or of a model's reply, cleaned and its end kept, in place of the one
    before, at most one each `OUTPUT_SECONDS`. `thinking` is on every notice of a model's reply, true while it has only
    reasoned, and then `seconds`, the whole seconds since the call began, is beside it. A reply's text comes at the pace
    the runner tells a command's output: slower once the call has gone on for `runner.ACTIVITY_FAST_SECONDS`, but for its
    first; its end, marked `last`, waits for no pace; one with nothing new is left out. Any other tool's `output`
    and `thinking` are left out."""
    began = time.monotonic()
    last, told = [0.0], [0]  # when the last notice was, and the `progress` it gave: 0 before a reply's first text
    lock = threading.Lock()

    def progress(params: dict) -> None:
        if not isinstance(params, dict) or not _number(params.get('progress')):
            return
        shown = output and isinstance(params.get('output'), str)
        every = OUTPUT_SECONDS if shown else PROGRESS_SECONDS
        with lock:
            now = time.monotonic()
            if shown and told[0] and isinstance(params.get('thinking'), bool):
                from . import runner  # late: quick ask loads this module, and runs no command
                if told[0] == params['progress']:
                    return
                if now - began >= runner.ACTIVITY_FAST_SECONDS:
                    every = runner.ACTIVITY_SLOW_SECONDS
            if not (shown and params.get('last') is True) and now - last[0] < every:
                return
            last[0], told[0] = now, params['progress']
            content: dict = {'toolCallId': call_id, 'progress': params['progress']}
            if _number(params.get('total')):
                content['total'] = params['total']
            if isinstance(params.get('message'), str):
                content['message'] = _SURROGATE.sub(MARK, clean(params['message'][:PROGRESS_WORDS]))
            if output and isinstance(params.get('thinking'), bool):
                content['thinking'] = params['thinking']
                if params['thinking']:
                    content['seconds'] = int(now - began)
            if shown:
                # Its end alone is cleaned, which makes no text shorter than half: a long reply is told at every piece.
                content['output'] = _end_of(_SURROGATE.sub(MARK, clean(params['output'][-2 * OUTPUT_BYTES:])),
                                            OUTPUT_BYTES)
            try:
                context.emit(ev.activity_snapshot(f'{call_id}-progress', PROGRESS, content))
            except Exception:  # the run stopped, or the log refused it: the call goes on without it
                log.debug('The progress of the call %s was not kept', call_id, exc_info=True)
    return progress


def _named(context, handle: str) -> Optional[dict]:
    """The row of the session's artifact `handle`; None for none, or when it cannot be had."""
    try:
        return context.artifact_named(handle)
    except Exception:
        log.warning('The artifact %s could not be looked up', handle, exc_info=True)
        return None


# The kind of handle that names what the person attached to the message that started the run: `attachment#k`, the
# k-th `tureen:artifact/` part of that message, in its order, from 1. No tool stores an artifact of this kind (it is
# not in `ARTIFACT_KINDS`), so no stored artifact has such a name.
ATTACHMENT = 'attachment'


def _working_first(folders: Iterable[str], where) -> list:
    """A project's `folders`, those that hold the folder a command works in (`where`, a `Risk`'s) first, the innermost of them
    before the rest, and the others as they were."""
    def far(folder: str) -> int:
        return -len(folder) if where is not None and paths.within(where.path, folder) else 0
    return sorted(folders, key=far)


def attachments_named(context) -> bool:
    """Whether `attachment#k` names the run's message's attachments: in a `tool` run, whose one call is the one the
    person (or the program) that started the run wrote (`tureen decide --image`), and in a run whose record the daemon
    marked `namesAttachments` (a recipe's run of fixed steps, whose calls its author wrote and whose file variables
    name what was sent with it: `agent.player`). In any other run a call is a model's, and the handle is unknown
    there, as any handle the session does not hold: whether a model may pass on what the person attached is not
    decided (step 3, WP-86)."""
    return context.kind == 'tool' or context.request.get('namesAttachments') is True


def _agent_of(context, session: Optional[dict]) -> Optional[str]:
    """The name of the agent whose calls `context` settles (`ToolContext.agent`): a sub-agent's own, else the saved agent's
    the session was laid out from (`session`, its settings); None for an agent with no name."""
    kept = session.get('agent') if isinstance(session, dict) else None
    name = owners.name_of(context) or (kept.get('name') if isinstance(kept, dict) else None)
    return clean(name) if isinstance(name, str) and name else None


def recipe_layer(context) -> Optional[dict]:
    """The recipe layer a run resolves the roles and allowed models of its calls with: its record's `recipeLayer`,
    which the daemon writes for a recipe's run (`settings_store`'s `recipe`); None for any other."""
    layer = context.request.get('recipeLayer')
    return layer if isinstance(layer, dict) else None


def _attachment(context, handle: str) -> Optional[handles.Artifact]:
    """The artifact `handle` (`attachment#k`) names in the run's message, read whole; None when there is none: k
    out of range, or one the run may not read."""
    number = int(handle.split('#', 1)[1])
    urls = [part['url'] for part in (context.message or {}).get('parts', [])
            if isinstance(part, dict) and isinstance(part.get('url'), str) and part['url'].startswith(URL_PREFIX)]
    if not 1 <= number <= len(urls):
        return None
    try:
        artifact_id = parse_artifact_url(urls[number - 1])
        data, media_type = context.read_artifact(artifact_id)
    except Exception:
        log.warning('The attachment %s could not be read', handle, exc_info=True)
        return None
    return handles.Artifact(handle, artifact_id, media_type, len(data), lambda: data)


def lookup(context) -> handles.Lookup:
    """The lookup handles are replaced with: the run's session's artifacts, each looked up once, bytes read when
    wanted (`RunContext.read_artifact`, which reads only what the session holds); where `attachments_named`,
    `attachment#k` too."""
    found: dict = {}

    def reader(artifact_id: str) -> Callable[[], bytes]:
        return lambda: context.read_artifact(artifact_id)[0]

    def find(handle: str) -> Optional[handles.Artifact]:
        if handle not in found:
            if handle.split('#', 1)[0] == ATTACHMENT:
                found[handle] = _attachment(context, handle) if attachments_named(context) else None
                return found[handle]
            row = _named(context, handle)
            found[handle] = None if row is None else handles.Artifact(handle, row['id'], row['media_type'],
                                                                      row['size'], reader(row['id']))
        return found[handle]
    return find


def spent_by(settled: Iterable[Settled]) -> tuple:
    """What the tools of calls settled in this stretch spent: (their token usages added up, or None; their cost in
    US dollars added up, or None), for the kind to add to the figures its stretch closes with. `settled` is a
    `Round` or its `Settled` calls. A call settled in an earlier stretch (read back from the log, with no `result`)
    is left out: that stretch's close counted it already."""
    calls = settled.settled if isinstance(settled, Round) else list(settled)
    usages, costs = [], []
    for call in calls:
        if call.result is None:
            continue
        if call.result.usage is not None:
            usages.append(call.result.usage)
        if call.result.cost is not None:
            costs.append(call.result.cost)
    return (ev.add_usage(usages) if usages else None), (sum(costs) if costs else None)


class Executor:
    """Made once from the application's parts: `settings` (a `SettingsDatabase`), `rules` (a `RuleDatabase`),
    `runs` (the `RunDatabase`, for the session's settings and the run's log as stored), the app's `services`,
    handed to each tool, `hosts` (a `HostDatabase`, for a host's name on a question), `connection` (a host
    record's connection, for the host's lists of models as the catalog holds them), `folders` (an
    `AgentFolderDatabase`, for the folders a run may reach) and `skills` (a `SkillDatabase`, for what the person said of
    the skills of a run's list) and `projects` (a `ProjectDatabase`, for the project a run began in, whose approval rules it
    goes by: `rules_project`) and `plan_work` (a `PlanWorkDatabase`, for what a run on a project's plan is for: `review`). Without one,
    None, every run counts as no review and is held to nothing for it: for an executor with no runs of plans alone, as a test makes; the
    app's one construction passes it (`app_context`). Holds no run's state. `clock` gives the present in the
    scale of the log's own times (`run_events.at`), for the time a run has worked; a test hands it another."""

    def __init__(self, settings, rules, runs, services=None, hosts=None, connection=None, folders=None,
                 skills=None, projects=None, plan_work=None):
        self.settings, self.rules, self.runs, self.services, self.hosts = settings, rules, runs, services, hosts
        self.connection, self.folders, self.skills, self.projects, self.plan_work = connection, folders, skills, projects, plan_work
        self.clock: Callable[[], float] = time.time

    def rules_project(self, context) -> Optional[dict]:
        """The project whose approval rules a run goes by (`ProjectDatabase.working_run`): the one it began in, wherever its
        session is by now, for its sub-agents too; None for none, and for every run an outside MCP client is behind, whatever
        its record says. Read at each call, so that a folder taken out of the project counts at once."""
        return None if context.profile == 'mcp' else self.projects.working_run(context.task_id, begins_in(context))

    def rules_for(self, context, project: Optional[dict]) -> Callable[..., list]:
        """`RuleDatabase.matching` for the calls of a run, `project` being what `rules_project` gave: the one way the rules are
        asked for a run. What the user answered "never" to in their own work binds their agent when an outside client starts
        it too (`own_denies`)."""
        return partial(self.rules.matching, context.profile, own_denies=client_agent(context.profile, context.request),
                       project_id=None if project is None else project['id'])

    def run_calls(self, context, tools: ToolSet, calls: Iterable[Any], parent: Optional[str] = None,
                  caller: Optional[Caller] = None, answerer: Optional[Callable] = None,
                  blocks: Iterable[tuple] = (), documents: Optional[Callable[[], bool]] = None,
                  looks: Optional[Callable[[Optional[str]], Any]] = None) -> Round:
        """Write the calls of one model reply and settle them: the `Round`. `calls` are in the wire shape,
        `{'id'?, 'function': {'name', 'arguments'}}`; `parent` is the reply's message id; `caller` the model that made
        them, which each tool is handed (`ToolContext.caller`), when the kind knows it; `answerer(question)` the run's
        model answering a server's question with nobody there (the agent's: see the module); `documents()` whether the
        agent that made them may write the plan document, asked only while the run plans first, for the words of a
        refusal (`policy.Call.documents`); `looks(round)` what the agent had seen of its project's plans in the request the
        reply of that mark (`Written.round_id`) answered (`ToolContext.plan_looks`), asked once and only where a tool asks. Raises `Stopped` when the run is stopped meanwhile: the engine then gives
        each call left open its result.

        `blocks` are the search/replace blocks of the reply's text (WP-181), each (its number, its call of `edit` in
        the wire shape with no id, the words of why it is no edit or None): written before the model's calls in the
        same round, marked `block` and with no model's call kept, and settled as any call of `edit`, matched by whole
        lines (`ToolContext.whole_lines`); one with words ends `invalid` with them (code `block`) and never runs."""
        blocks = list(blocks)
        written = self.write_calls(context, calls, parent, tools=tools,
                                   blocks=[(number, call) for number, call, _words in blocks])
        unfit = {number: words for number, _call, words in blocks if words is not None}
        made = [_Call(one) for one in written]
        for call in made:
            if call.written.block in unfit:
                call.settled = self._ended(call, ev.ENDED_INVALID, unfit[call.written.block], code=BLOCK)
        return self._settle(context, tools, made, self._read(context), caller=caller, answerer=answerer,
                            documents=documents, looks=looks)

    # Writing the calls.

    def write_calls(self, context, calls: Iterable[Any], parent: Optional[str] = None, filled: bool = False,
                    tools: Optional[ToolSet] = None, blocks: Iterable[tuple] = (), check: bool = False,
                    closing: Optional[dict] = None, permit: bool = False) -> list:
        """Write each call into the run's log, in order; the `Written` calls. Each gets a new id of the log's own,
        whatever id the model gave, and keeps the model's call under Tureen's key as `call` (the chat's way) and the
        reply's mark as `round`. A call with no name is written with the name ''. With `filled`, calls whose arguments
        their writer filled already, handles in text among them (a recipe's steps): marked so (`filled`), no
        `{{handle}}` in their text is read again when they are checked; a `{"ref": handle}` still is. A call of an
        outside server's tool of `tools` (the run's set) keeps, as `outside`, its server's id and name and the
        tool's own name, so that the record says where it came from whatever becomes of the server later. `blocks`,
        (number, call) of the calls Tureen makes for the reply's search/replace blocks (`run_calls`), are written first,
        each marked `block` with its number and with no model's call. With `check`, the call is a recipe's check
        (WP-231, `agent.player`), which Tureen makes after the model's answer: marked `check` and with no model's call
        kept; it is checked, asked about and run as any call of its tool, and only its question and its card say what
        it is. `closing`, for a check run as a run would otherwise complete (at a limit, stuck), is what the run
        completes with should it pass, kept on the call for the stretch that takes its answer up. With `permit`, the
        call is the one Tureen makes to ask whether a model's host may run its tool in the run (`permit`): marked so,
        with no model's call kept, and never counted toward `limits.max_tool_calls`."""
        written = []
        round_id = str(uuid.uuid4())
        for number, call in [*blocks, *((None, call) for call in calls)]:
            function = call.get('function') if isinstance(call, dict) else None
            name = function.get('name') if isinstance(function, dict) else None
            name = name if isinstance(name, str) else ''
            text = _text(function.get('arguments') if isinstance(function, dict) else None)
            given = call.get('id') if isinstance(call, dict) and number is None else None
            model_id = given if isinstance(given, str) and given else None
            model_call = _model_call(call) if number is None and not check and not permit else None
            call_id = context.tool_call(name, text, parent=parent,
                                        metadata=ev.tureen_metadata(call=model_call, round=round_id, block=number,
                                                                    filled=True if filled else None,
                                                                    check=True if check else None,
                                                                    closing=closing if check else None,
                                                                    permit=True if permit else None,
                                                                    outside=outside_of(tools, called_as(name, text)[0])))
            written.append(Written.of(call_id, name, text, model_id, round_id, filled, number, check, permit))
        return written

    def open_calls(self, context) -> list:
        """The model's calls in the run's log that are closed (their TOOL_CALL_END is stored) and have no result yet,
        in order, as `Written`, the model's own id read back from the start's `call`. Calls the engine made itself
        are not among them; calls a stretch left to the user (`Pending`, the chat's playground) are, and so are
        calls waiting for an answer: `resume` takes up only those its own interrupts name."""
        found = self._read(context)
        ended = set()
        for row in self._rows(context):
            if row['type'] == ev.TOOL_CALL_END:
                ended.add(row['event']['toolCallId'])
        return [call for call_id, call in found.starts.items() if call_id in ended and call_id not in found.results]

    # Settling them.

    def settle(self, context, tools: ToolSet, written: Iterable[Written], caller: Optional[Caller] = None,
               answerer: Optional[Callable] = None) -> Round:
        """Check, decide, run and answer calls already in the log, as one reply's: the `Round`."""
        return self._settle(context, tools, [_Call(one) for one in written], self._read(context), caller=caller,
                            answerer=answerer)

    # A model's host's own tool (`tools.host_search`, WP-254).

    def permit(self, context, tools: ToolSet, name: str, caller: Optional[Caller] = None,
               earlier: Optional[tuple] = None) -> Round:
        """Ask, once for the run, whether the model's host may run its tool `name` (one of `tools`, on): one call of it
        Tureen makes, with no parent and no arguments (`write_calls(permit=True)`), checked, asked about and settled
        as any call of its class, never counted. Its result in the log says the answer (`permitted`). Where another
        agent of the run asks it already (its permit written, with no result), nothing is written and nothing asked
        (an empty `Round`) once its result is written or the stretch ends: looked at and written under the lock of the
        run's agents (`agent.owner.Held`), so two agents never ask it at once, and one does not go on without the
        answer another agent's question was given. The call is settled once the lock is let go: its tool runs on a
        thread that takes the lock as it ends (`_leave`), which the round waits for (`_run`). `earlier`, (the option a
        person chose, the id of the run it was chosen in), of the chat's turn before, stands in for the question where
        the policy would ask one."""
        holding = owners.held(context)
        with holding.lock if holding is not None else contextlib.nullcontext():
            state = self._permit_of(context, name) if holding is not None else _PERMIT_NONE
            if holding is not None and state != _PERMIT_NONE:
                # Another agent's: answered, taken up by it in this stretch (its answer given) or being asked.
                # One still open is waited for until its result is written or the stretch ends; one answered
                # already (its result written since this agent looked) is waited for by nobody. Nothing written
                # either way. The log is read again only once a result was written (`Held.results`, told under
                # the lock).
                until = time.monotonic() + PERMIT_WAIT
                seen = holding.results
                while state == _PERMIT_OPEN and not holding.ending():
                    left = until - time.monotonic()
                    if left <= 0:
                        break
                    holding.lock.wait(min(left, 1.0))
                    if holding.results != seen:
                        seen = holding.results
                        state = self._permit_of(context, name)
                return Round()
            written = self.write_calls(context, [{'function': {'name': name, 'arguments': {}}}], tools=tools,
                                       permit=True)
        calls = [_Call(one, earlier=earlier) for one in written]
        return self._settle(context, tools, calls, self._read(context), caller=caller)

    def _permit_of(self, context, name: str) -> str:
        """The state of the run's permit for the host's tool `name`, read in one pass of the log: none written
        (`_PERMIT_NONE`), written with no result yet (`_PERMIT_OPEN`: being asked), or answered (`_PERMIT_ANSWERED`)."""
        state, found = _PERMIT_NONE, None
        for row in self._rows(context):
            if row['type'] == ev.TOOL_CALL_START and _ours(row['event']).get('permit') is True \
                    and row['event']['toolCallName'] == name:
                state, found = _PERMIT_OPEN, row['event']['toolCallId']
            elif found is not None and row['type'] == ev.TOOL_CALL_RESULT and row['event']['toolCallId'] == found:
                return _PERMIT_ANSWERED
        return state

    def permitted(self, context, name: str) -> Optional[bool]:
        """Whether the run's permit for the host's tool `name` let it run (`permit`): True where its result ended
        `ok`, False where it ended otherwise, None where no permit has a result yet (none asked, or one waiting)."""
        found = _permit_result(self._rows(context), name)
        return None if found is None else found.get('ending') == ev.ENDED_OK

    def permit_answer(self, run_id: str, name: str) -> Optional[str]:
        """The option a person chose about the permit of the host's tool `name` in the run `run_id`, or that it went by
        (`goneBy`); None where it has none, was let or refused without asking, or was left unanswered, and for an answer
        for its project alone, whose rule says it for as long as the chat is there."""
        option = (_permit_result(self.runs.read_events(run_id), name) or {}).get('answer')
        return option if option in policy.OPTION_KINDS and option not in policy.IN_PROJECT.values() else None

    def call_limit(self, context) -> Optional[int]:
        """The run's Maximum tool calls setting (`limits.max_tool_calls`), as set, nothing raised; None where the run
        has no such limit."""
        most = policy.limit_of(dict(context.settings), context.profile, policy.MAX_TOOL_CALLS)
        return None if most is None else int(most)

    def calls_left(self, context) -> Optional[int]:
        """How many calls the run may still make under `limits.max_tool_calls`, with what was raised in it (none below
        zero); None where the run has no such limit."""
        most = self.call_limit(context)
        if most is None:
            return None
        found = self._read(context)
        return max(0, int(most + found.raised_calls) - found.made)

    def host_calls(self, context, name: str, searches: Iterable[dict], parent: Optional[str] = None) -> int:
        """Write each search a model's host made as it answered (`tools.host_search`) as a call of its tool `name`
        with its result, after the fact, in order, under the reply `parent`: the query its arguments, what it found
        its result, marked as text from outside, ending `error` where the search failed; one whose host does not say
        what it found (`host_search.unsaid`) ends `ok` and says so, its results None. Each is marked `hosted`, on
        its start and its result, and counts toward `limits.max_tool_calls` as a call allowed does. How many were
        written."""
        from . import host_search
        made = 0
        for search in searches:
            text = json.dumps(host_search.arguments(search), ensure_ascii=False)
            call_id = context.tool_call(name, text, parent=parent, metadata=ev.tureen_metadata(hosted=True))
            failed = host_search.failure(search)
            found = host_search.results(search)
            context.tool_result(call_id, failed if failed is not None else host_search.words(search),
                                metadata=ev.tureen_metadata(
                                    ending=ev.ENDED_ERROR if failed is not None else ev.ENDED_OK, hosted=True,
                                    risk=NETWORK, code=HOSTED if failed is not None else None,
                                    structured={'query': host_search.arguments(search)['query'],
                                                'results': None if host_search.unsaid(search) else found}))
            made += 1
        return made

    def request_limit(self, context, turns: int) -> Optional[Round]:
        """Before a run's next request of its model, `turns` made: None while it may make one more, under
        `limits.max_turns` (`policy.turn_limit`) and, with what the run spent so far, its replies' and its tools',
        under `limits.cost_budget` (`policy.budget_limit`), with the time it has worked (`worked`) under
        `limits.max_minutes` (`policy.time_limit`), each with what was raised in the run, and with fewer than
        `policy.EDIT_TRIES` failed edits of any one path beyond what was raised for it (`policy.edit_limit`). Else the
        limit's question, which `resume` takes up as it does a limit of calls (a `Round` with `ask`), or, with nobody to
        ask, the limit itself, at which the kind finishes the run (a `Round` with `limit`), or fails it for the time
        (`agent.loop`). The turns are the agent's of `context` (`agent.owner`): a sub-agent's limit is the setting,
        none of what was raised for the run's first agent, and is never asked about. The budget and the time are the
        run's, whichever agent meets them."""
        settings, found = dict(context.settings), self._read(context)
        own = owners.of(context) is None
        turned = policy.turn_limit(settings, context.profile, turns, found.raised_turns if own else 0)
        reached = (turned or policy.budget_limit(settings, context.profile, found.spent, found.raised_budget)
                   or policy.time_limit(settings, context.profile, self._worked(context, found), found.raised_minutes)
                   or policy.edit_limit(self._edit_failures(context, found), found.raised_edits))
        if reached is None:
            return None
        if (turned is not None and not own) or not can_ask(context) or raises_nothing(context.profile,
                                                                                        context.request):
            limit = {'key': reached.key, 'value': reached.value}
            return Round(limit=dict(limit, path=reached.path) if reached.path is not None else limit)
        return Round(ask=context.ask([self._limit(context, reached, [])]))

    def worked(self, context) -> float:
        """The seconds the run has worked, read from its log (`_worked`)."""
        return self._worked(context, self._read(context))

    def time_due(self, context) -> Optional[float]:
        """The moment, by `clock`, at which the run reaches `limits.max_minutes` with what was raised, worked out from
        the log once (the time worked as it is read, and the present): what a wait for the run's agents waits for at
        most (`agent.subagents`). None with no limit, the default, read before the log is."""
        settings = dict(context.settings)
        if policy.setting_of(settings, context.profile, policy.MAX_MINUTES) is None:
            return None
        found = self._read(context)
        now = self.clock()
        left = policy.time_left(settings, context.profile, self._worked(context, found, now),
                                found.raised_minutes)
        return None if left is None else now + left

    def _worked(self, context, found: _Log, now: Optional[float] = None) -> float:
        """The seconds the run has worked: over its stretches, each from its first event to its last, and the
        stretch open now (`context.stretch_id`) to the present (`clock`). The time between stretches, as the run
        waited for an answer or was paused, is not counted. The run's own, every agent's: never its session's other
        runs'."""
        now = self.clock() if now is None else now
        total = 0.0
        for stretch, (first, last) in found.stretches.items():
            end = max(last, now) if stretch == context.stretch_id else last
            total += max(0.0, end - first)
        return total

    def _edit_failures(self, context, found: _Log) -> dict:
        """How many `edit` calls of the run in a row did not match (`policy.EDIT_NO_MATCH`), by the path each named,
        resolved against the run's folders as they are now (as given where it cannot be): an edit of the path that
        was made starts its count again; other failures neither count nor start it again."""
        counts: dict = {}
        folders = None
        for call_id, written in found.starts.items():
            result = found.results.get(call_id)
            if written.name != policy.EDIT_TOOL or result is None:
                continue
            ours = _ours(result)
            missed = ours.get('ending') == ev.ENDED_ERROR and ours.get('code') == policy.EDIT_NO_MATCH
            if not missed and ours.get('ending') != ev.ENDED_OK:
                continue
            arguments = _parsed(written.arguments)
            path = arguments.get('path') if isinstance(arguments, dict) else None
            if not isinstance(path, str):
                continue
            folders = folders or self.run_folders(context)
            try:
                path = folders.resolve(path)
            except (paths.PathError, ValueError, OSError):
                pass
            if missed:
                counts[path] = counts.get(path, 0) + 1
            else:
                counts.pop(path, None)
        return counts

    def role(self, context, name: str) -> Optional[tuple]:
        """The (host id, model) the role `name` is bound to for the run, as a call naming it is resolved
        (`_role`), a model chosen for it in the run first: for a kind that asks the model a role names itself."""
        return self._role(context, self._session(context), name, self._read(context))

    def roles(self, context, names: Iterable[str]) -> dict:
        """`role` for each of `names`, the log and the session read once: a name's (host id, model), or None."""
        session, found = self._session(context), self._read(context)
        return {name: self._role(context, session, name, found) for name in names}

    def allowed(self, context) -> list:
        """The models the run may use, as (host id or None, model or None) entries: the profile's list narrowed by
        the session's and the request's (`settings_store.allowed`), the list `_allowed` checks a call against."""
        layer = context.request.get('allowedModels')
        return self.settings.allowed(context.profile, session=self._session(context), recipe=recipe_layer(context),
                                     request={'allowedModels': layer} if layer is not None else None)

    def allows(self, context, host_id: str, model: str) -> bool:
        """Whether the run may use `model` on `host_id`, by the same lists as its calls (`allowed`)."""
        return self._allowed(context, self._session(context), host_id, model)

    def binding(self, context, name: str) -> Optional[tuple]:
        """The (host id, model) the role `name` is bound to by the same layers as `role`, whether or not the run may
        use that model; None for no binding."""
        chosen = self._read(context).roles.get(name)
        if chosen is not None and self._unfit(context, self._session(context), name, *chosen) is None:
            return chosen
        layer = {key: context.request[key] for key in ('roles', 'allowedModels') if context.request.get(key) is not None}
        found = self.settings.role_binding(name, self._session(context), recipe=recipe_layer(context),
                                           request=layer or None).value
        return (found['hostId'], found['model']) if found else None

    def resume(self, context, tools: ToolSet, caller: Optional[Caller] = None,
               answerer: Optional[Callable] = None, owner: Optional[str] = None,
               documents: Optional[Callable[[], bool]] = None,
               looks: Optional[Callable[[Optional[str]], Any]] = None) -> Optional[Round]:
        """At the start of a stretch: take up the calls of the agent `owner` (`agent.owner`; None, the run's first)
        the stretch before left waiting on the executor's own interrupts, with the answers given, and finish their
        reply's round (or ask again); another agent's calls are left for it. `documents` and `looks` are
        `run_calls`'. None when the stretch before asked nothing of the executor's."""
        entries = {entry.get('interruptId'): entry for entry in context.resume}
        approvals: dict = {}
        questions_: dict = {}
        elicited: dict = {}
        replies: dict = {}  # a call id: the answer to the question its tool asked (`ToolContext.reply`)
        limit_items: list = []
        kept: Optional[int] = None  # the bytes the round's results were measured by when it asked (`RESULT_KEY`)
        known = False  # and whether they follow a context known (`CONTEXT_KEY`)
        rewrites: Optional[int] = None  # and how much of a plan the model that asked can rewrite (`REWRITES_KEY`)
        for item in context.asked():
            figure = _ours(item).get(RESULT_KEY)
            if kept is None and type(figure) is int and figure > 0 and owners.mine(item, owner):
                kept, known = figure, _ours(item).get(CONTEXT_KEY) is True
                tokens = _ours(item).get(REWRITES_KEY)
                rewrites = tokens if type(tokens) is int and tokens >= 0 else None
            if _elicitation_of(item):
                elicited[item['toolCallId']] = (item, entries.get(item['id']))
            elif _call_question_of(item):
                replies[item['toolCallId']] = {'asked': item, 'entry': entries.get(item['id'])}
            elif _approval_of(item):
                offered = _offered(item)
                option, message = _chosen(entries.get(item['id']), offered)
                ticked = _ticked(entries.get(item['id']), item)
                approvals[item['toolCallId']] = _Asked(option if ticked is not None else None, message, _ours(item),
                                                       ticked or (), (ev.plan_task(entries.get(item['id']) or {}) or {}).get('refused') is True)
            elif _question_of(item):
                taken = (_ours(item), _picked(entries.get(item['id'])))
                for call_id in [item['toolCallId'], *(_ours(item).get('calls') or ())]:
                    if isinstance(call_id, str):
                        questions_[call_id] = taken
            elif _limit_of(item):
                limit_items.append(item)
        if not approvals and not questions_ and not limit_items and not elicited and not replies:
            return None
        found = self._read(context)
        session = self._session(context) if questions_ else None
        # The calls waiting on a limit; a stretch may end on more than one where agents of the run reached the tool
        # calls and the budget at once (WP-259). A call on a limit nobody raised is refused with it.
        on_limit: list = []
        finished: dict = {}  # a call id: the limit nobody raised that it waited on
        finishing = None  # the first limit nobody raised: its key and value
        for item in limit_items:
            limit = _ours(item)['limit']
            calls_on = [call_id for call_id in _ours(item)['calls'] if isinstance(call_id, str)]
            on_limit += calls_on
            option, _message = _chosen(entries.get(item['id']), _offered(item))
            if option != LIMIT_RAISE:
                finishing = finishing or {'key': limit.get('key'), 'value': limit.get('value')}
                finished.update({call_id: limit.get('key') for call_id in calls_on})
        waiting = [call_id for call_id, written in found.starts.items() if owners.mine(written, owner)
                   and (call_id in approvals or call_id in on_limit or call_id in questions_ or call_id in elicited
                        or call_id in replies)]
        marks = {found.starts[call_id].round_id for call_id in waiting} - {None}
        members = [call_id for call_id, written in found.starts.items() if owners.mine(written, owner)
                   and (call_id in waiting or (marks and written.round_id in marks))]
        calls = []
        for call_id in members:
            call = _Call(found.starts[call_id])
            if call_id in found.results:
                call.settled, call.logged = self._read_back(call.written, found.results[call_id]), True
            elif call_id in elicited:
                self._answered(context, call, *elicited[call_id])
            elif call_id in replies:
                call.reply = replies[call_id]  # checked again, and run again with the answer
            else:
                call.asked = approvals.get(call_id)
                if call_id in questions_:
                    self._chose(context, call, session, *questions_[call_id])
                if call.settled is None and call_id in finished:
                    call.settled = self._over(call, finished[call_id])
            calls.append(call)
        return self._settle(context, tools, calls, found, finishing, caller, answerer, kept, known, documents,
                            _task_news(context.resume), looks, rewrites)

    def close_waiting(self, context, owner: Optional[str]) -> int:
        """At a run's end that the agent `owner` (a sub-agent, `agent.owner`) was not started again to reach: each of
        its calls the executor's interrupts of the stretch before named, with no result yet, refused in its place,
        with the limit where it waited on a limit nobody raised, else saying the run ended first. `context` writes as
        that agent. How many."""
        entries = {entry.get('interruptId'): entry for entry in context.resume}
        named: set = set()
        limited: dict = {}  # a call waiting on a limit nobody raised: the limit's key
        for item in context.asked():
            ours = _ours(item)
            if ours.get('asker') not in (ASKER, questions.ASKER):
                continue
            named.update(call_id for call_id in [item.get('toolCallId'), *(ours.get('calls') or ())]
                         if isinstance(call_id, str))
            if _limit_of(item) and _chosen(entries.get(item['id']), _offered(item))[0] != LIMIT_RAISE:
                limited.update({call_id: ours['limit'].get('key') for call_id in ours.get('calls') or ()})
        found = self._read(context)
        made = 0
        for call_id, written in found.starts.items():
            if call_id not in named or call_id in found.results or not owners.mine(written, owner):
                continue
            call = _Call(written)
            call.settled = self._over(call, limited[call_id]) if call_id in limited else self._ended(
                call, ev.ENDED_REFUSED, f'The run ended before {written.name} could be run, so it was not run.',
                code=RUN_ENDED)
            self._answer(context, call)
            made += 1
        return made

    def _settle(self, context, tools: ToolSet, calls: list, found: _Log, finishing: Optional[dict] = None,
                caller: Optional[Caller] = None, answerer: Optional[Callable] = None,
                kept: Optional[int] = None, known: bool = False,
                documents: Optional[Callable[[], bool]] = None, news: Optional[str] = None,
                looks: Optional[Callable[[Optional[str]], Any]] = None, rewrites: Optional[int] = None) -> Round:
        """Decide each call not yet settled, in order, before any tool starts; then run the allowed ones, write each
        result in order, and ask. `finishing` is a limit already answered "finish": a call that reaches a limit now
        is refused with it. The round's results are measured by `kept`, the figure the round asked with, where
        `resume` read one, with whether it followed a context known (`known`); else by the caller's (`_result_bytes`),
        known where the caller's context is; each interrupt asked keeps the figure (`RESULT_KEY`, `CONTEXT_KEY`). So it is with how much of a plan the
        model can rewrite: `rewrites` where `resume` read the round's (`REWRITES_KEY`), else the caller's (`Caller.rewrites`).

        `looks` is `run_calls`', asked with the round's mark.

        `news` is what `_task_news` found, for the round that waited alone: a call made after the answer is asked for with it known.

        How the calls are counted toward `limits.max_tool_calls`, from the log alone: the calls whose result says
        what allowed them, and every call asked about whose approval is open (one the stretch before asked, which
        `resume` hands in with its answer). A call asked about holds its place: it is counted when it is asked, for
        the calls after it in the reply, and checked again with the count of those and of every call that holds a
        place, itself left out, so the calls of its own reply that ran while it waited never put it over. A call
        gives its place up when its answer refuses it, or when it is checked again and refused or limited.

        With other agents of the run settling at the same time (`agent.owner.Held`), the checks are made under their
        one lock, counting the calls the log holds as it is read again there and every call another agent holds; each
        call this one lets run, or asks about, is held from then until its result is written."""
        made, spent = found.made, found.spent
        session = self._session(context)
        found.planning = self._planning(context, found)
        found.documents = found.planning and documents is not None and documents()
        found.plans = found.planning and all(name in tools and not tools.is_off(name) for name in PLAN_CHANGES)
        tool_context = ToolContext(plan_access=getattr(context, 'plan_access', None), led=getattr(context, 'led', None),
                                   profile=context.profile, kind=context.kind, session_id=context.context_id,
                                   run_id=context.task_id,
                                   settings=dict(context.settings), services=self.services,
                                   store_artifact=_storer(context), read_artifact=context.read_artifact,
                                   is_allowed=lambda host_id, model: self._allowed(context, session, host_id, model),
                                   caller=caller, resolve_role=lambda name: self._role(context, session, name, found),
                                   folders=self.run_folders(context), works_in_folders=works_in_folders(context),
                                   commands=None if found.planning else self._commands(context, tools),
                                   planning=found.planning,
                                   result_bytes=kept if kept is not None else self._result_bytes(context, caller),
                                   context_known=known if kept is not None else _known(caller),
                                   rewrites=rewrites if kept is not None or caller is None else caller.rewrites,
                                   rewrites_own=None if caller is None else caller.rewrites_own,
                                   # The one call of a `tool` run was typed: no model reads what is wrong with a diagram.
                                   check_diagram=getattr(context, 'check_diagram', None) if context.kind != 'tool' else None,
                                   draw_diagram=getattr(context, 'draw_diagram', None),
                                   skill_scripts=self._skill_scripts(context, found), agent=_agent_of(context, session),
                                   project_collections=project_words.collection_ids(context.request))
        tool_context = replace(tool_context, skill_places=lambda outside=False: self.skill_places(
            None if outside else tool_context.folders))
        if looks is not None:
            mark = next((call.written.round_id for call in calls), None)
            tool_context = replace(tool_context, plan_looks=cache(lambda: looks(mark)))
        # Whether the run reads a stored result with `read_result`, for every note that names one (`how_to_read`).
        tool_context = replace(tool_context, reads_results=READ_RESULT in tools and not tools.is_off(READ_RESULT)
                               and not outside_off(tool_context, READ_RESULT),
                               reads_resources=READ_RESOURCE in tools and not tools.is_off(READ_RESOURCE)
                               and not outside_off(tool_context, READ_RESOURCE),
                               given_plans=presets.given_plans(tools.names(), context.request, context.profile))
        found_handle = lookup(context)
        # The checks of one round share what their tools made ready before the lock (`Tool.before_check`): a host
        # asked once for the reply's calls that name a model of it.
        tool_context = replace(tool_context, shared={})
        self._before_checks(context, calls, tools, tool_context, found_handle)
        somebody = can_ask(context)
        # A call already asked about was answered by whoever could (a window, after its command went): the answer
        # stands as it would have, and only a new question needs somebody here now.
        was_asked = answerable(context.profile, context.request, window=True)
        ask_role = somebody and asks_roles(context.profile, context.request)
        no_raise = raises_nothing(context.profile, context.request)
        # A client's own call reaches no other MCP server's tool and no OS tool; an agent's run that it started has those
        # of the agent the person allowed.
        only_ours = context.profile == 'mcp' and not client_agent(context.profile, context.request)
        # An answer kept before answers named their tool's source (step 7) takes the source its tool has now.
        found.answers[:] = [answer if answer.source is not None else replace(answer, source=tools.source(answer.tool))
                            for answer in found.answers]
        earlier = found.answers[:len(found.answers) - len(found.latest)]
        used: list = []
        reached: Optional[policy.Limit] = None
        limit = finishing
        held = [call for call in calls if call.settled is None and call.asked is not None]
        # A call that goes on after its server's question was answered holds its place, and is not checked again.
        made += len(held) + sum(1 for call in calls if call.settled is None and call.question is not None)
        # The answers that do not allow, first and in call order: such an answer stands whatever else is true of
        # the round, a limit reached included, and a "never" writes its deny rule before any call is checked again.
        for call in held:
            call.confirmed = bool(call.asked.facts.get('confirmed'))
            if call.asked.withheld and news is not None:
                self._check(call, tools, tool_context, found_handle, only_ours)
                call.settled = self._not_run(call, news)
                made -= not call.confirmed
            elif call.asked.option not in policy.ALLOWING:
                if call.asked.option is not None or CHANGES_PLAN in call.asked.facts:
                    self._check(call, tools, tool_context, found_handle, only_ours)
                if (call.settled is None and _asked_of_parts(call.asked.facts) and call.risk is not None and call.risk.plan is not None
                        and call.risk.plan.parts):
                    call.without = _unkept(call.asked)  # the marks of its tasks may go on without their results (WP-466)
                    continue
                if call.settled is not None and _asked_of_parts(call.asked.facts) and _gives_plan(call.settled):
                    call.settled.metadata.update({} if call.asked.option is None else {'answer': call.asked.option})
                    made -= not call.confirmed  # the mark would not go on either: its agent reads why, with the task as it is now
                    continue
                call.settled = self._unallowed(context, call, call.asked)
                made -= not call.confirmed
        # Checks next, one call at a time and in order, before any tool starts: where other agents of the run settle
        # calls too, under their one lock, with what the log and they hold now, and each call let run or asked about
        # held for them to count until its result is written.
        holding = owners.held(context)
        with holding.lock if holding is not None else contextlib.nullcontext():
            if holding is not None:
                now = self._read(context)
                made += now.made - found.made + sum(1 for call_id in holding.calls if call_id not in now.results)
                spent = now.spent
            for call in calls:
                if call.settled is not None or call.question is not None:
                    continue
                asked = call.asked
                # A tool that changes nothing but the run's own record (`Tool.unasked`, the agent's plan) runs past a
                # limit reached, and is not counted.
                if reached is not None and not _unasked(tools, call.written.name):
                    made -= asked is not None
                    if limit is not None:
                        call.settled = self._over(call, reached.key)
                    else:
                        call.waits = _LIMIT
                    continue
                self._check(call, tools, tool_context, found_handle, only_ours, ask_role)
                if asked is not None and call.settled is None and _plan_gone(asked.facts, call.risk):
                    call.settled = self._ended(call, ev.ENDED_ERROR, PLAN_GONE_WORDS, code=PLAN_GONE)
                if news is not None and call.settled is None and not _unasked(tools, call.written.name) and (call.risk is None or changes(call.risk)):
                    call.waits = call.role = None
                    call.settled = self._not_run(call, news)
                if call.settled is not None:
                    made -= asked is not None and not call.confirmed
                    continue
                answers = found.answers if asked is None else earlier
                counted = made - 1 if asked is not None else made
                verdict = policy.check(self._facts(context, call, session, counted, spent, answers, found,
                                                   somebody if asked is None else was_asked))
                if call.waits == _ROLE:
                    # A role with no model: what refuses the call whatever model is chosen (switched off, a deny rule
                    # of its tool), and a limit reached, come first, as for an approval; else the question.
                    if not isinstance(verdict, (policy.Refuse, policy.Limit)):
                        made -= asked is not None and not call.confirmed
                        continue
                    call.waits = call.role = None
                if isinstance(verdict, policy.Allow):
                    # Allowed on the risk its tool gave without the network: its tool confirms it, then it is decided.
                    call.pending = (verdict, counted, answers)
                    made += asked is None and not getattr(call.tool, 'unasked', False)
                elif isinstance(verdict, policy.Refuse):
                    made -= asked is not None and not call.confirmed
                    used.extend(verdict.rule_ids)
                    call.settled = self._ended(call, ev.ENDED_REFUSED, verdict.reason, code=verdict.code)
                elif isinstance(verdict, policy.Limit):
                    # The answer, if any, is lost: once the limit is raised, the call is settled as a new one is.
                    made -= asked is not None
                    reached = verdict
                    none_allowed = verdict.key == policy.MAX_TOOL_CALLS and not verdict.value and not verdict.raised
                    if limit is None and (not somebody or none_allowed or no_raise):
                        limit = {'key': verdict.key, 'value': verdict.value}
                    if limit is not None:
                        call.settled = self._over(call, verdict.key)
                    else:
                        call.waits = _LIMIT
                elif asked is None and call.earlier is not None:
                    # A permit that would be asked about goes by what a person answered in the chat's turn before.
                    call.answer, call.gone_by = call.earlier
                    if call.answer in policy.ALLOWING:
                        call.pending = (policy.Allow(policy.BY_ANSWER), counted, answers)
                    else:
                        call.settled = self._ended(
                            call, ev.ENDED_REFUSED, f'The user did not allow {call.written.name} earlier in this chat, '
                                                    'so it was not run.', code=REJECTED)
                elif asked is not None and self._shown(call, asked.facts):
                    call.pending = (verdict, counted, answers)
                else:
                    made += asked is None
                    call.waits, call.verdict = _APPROVAL, verdict
            if holding is not None:
                holding.calls.update(call.written.call_id for call in calls
                                     if call.settled is None and not call.written.permit
                                     and not _unasked(tools, call.written.name)
                                     and (call.pending is not None or call.waits == _APPROVAL
                                          or call.question is not None))
        # The calls allowed so far are confirmed by their tools (which may reach the network), and decided again.
        confirming = [call for call in calls if call.pending is not None]
        self._confirm(context, confirming, tool_context)
        for call in confirming:
            self._decide(context, call, session, spent, found, somebody, used)
        if used:
            ids = list(dict.fromkeys(used))
            try:
                context.store(lambda: self.rules.mark_used(ids))
            except Exception:
                # Only when a rule was last used is lost; the calls are settled all the same.
                log.warning('The rules %s could not be marked used', ids, exc_info=True)
        if any(call.waits is not None for call in calls):
            owners.will_ask(context)  # the stretch ends to ask: the run's other agents need not wait for these tools
        self._run(context, calls, tool_context, answerer)
        # The questions are made once the tools have run, so the time to answer runs from when they are put.
        waiting = [call for call in calls if call.waits is not None]
        # One question for each role, the first call waiting on it asking for every call of the round that does.
        on_role: dict = {}
        for call in waiting:
            if call.waits == _ROLE:
                on_role.setdefault(call.role, []).append(call)
        keeps = getattr(context, 'keeps_tasks', None)

        def may_change(on: list) -> bool:
            """Whether an answer to a question about these calls may let one change something, for a run that keeps a task of a project's plan (`engine.plan_work`)."""
            return keeps is not None and bool(on) and keeps() and any(
                self._may_change(call, tools, tool_context, found_handle, only_ours) for call in on)
        interrupts = [self._approval(context, call, call.verdict, caller, tool_context, may_change([call])) if call.waits == _APPROVAL
                      else self._elicitation(context, call) if call.waits == _ELICIT
                      else self._call_question(context, call) if call.waits == _ASKS
                      else self._role_question(context, call, on_role[call.role], may_change(on_role[call.role])) for call in waiting
                      if call.waits in (_APPROVAL, _ELICIT, _ASKS)
                      or (call.waits == _ROLE and on_role[call.role][0] is call)]
        if reached is not None and limit is None:
            on_it = [call for call in waiting if call.waits == _LIMIT]
            interrupts.append(self._limit(context, reached, on_it, may_change(on_it)))
        if tool_context.result_bytes is not None:
            interrupts = [_measured(item, tool_context.result_bytes, tool_context.context_known, tool_context.rewrites)
                          for item in interrupts]
        return Round([call.settled for call in calls if call.settled is not None],
                     [call.written for call in waiting], context.ask(interrupts) if interrupts else None, limit,
                     any(call.unanswered or (call.asked is not None and call.asked.option is None) for call in calls
                         if not call.written.permit))

    def _not_run(self, call: _Call, news: str) -> Settled:
        """A call the person did not let run since a task changed, as the agent reads it: that it was not made, why, and the task as it is now."""
        kept: dict = {'code': TASK_CHANGED, ev.PLAN_TASK: True}
        return self._ended(call, ev.ENDED_REFUSED, f'The call to {call.written.name} was not made: {news}', **kept)

    def _may_change(self, call: _Call, tools: ToolSet, tool_context: ToolContext, lookup: handles.Lookup, only_ours: bool) -> bool:
        """Whether a call that waits may change something once it runs (`changes`): by its risk, looked for here where a limit was reached before it was checked; one whose risk is
        not to be had, its role having no model yet, may."""
        if _unasked(tools, call.written.name):
            return False
        if call.risk is None and call.waits == _LIMIT:
            looked = _Call(call.written)
            self._check(looked, tools, tool_context, lookup, only_ours, True)
            return looked.settled is None and (looked.risk is None or changes(looked.risk))
        return call.risk is None or changes(call.risk)

    def _before_checks(self, context, calls: list, tools: ToolSet, tool_context: ToolContext,
                       lookup: handles.Lookup) -> None:
        """What each call of the round to be checked needs from the network made ready by its tool
        (`Tool.before_check`), one call at a time and in order, before the lock the run's agents share is taken, so
        that no agent waits on another's host: with the arguments as the tool will get them (`_arguments`), the
        round's context (whose `shared` the calls of one reply share) with the call's id, and a cancel the run's stop
        sets off. What a tool raises is logged and set aside; a call whose arguments cannot be had is left to `_check`.
        The run's stop ends the round here (`context.check`)."""
        cancel = None
        for call in calls:
            if call.settled is not None or call.question is not None:
                continue
            found = self._arguments(call, tools, lookup)
            if found is None or type(found[0]).before_check is Tool.before_check:
                continue
            if cancel is None:
                cancel = Gio.Cancellable()
                context.on_cancel(cancel)  # a stop of the run ends a wait at once
            tool, resolved = found
            try:
                tool.before_check(resolved, replace(tool_context, call_id=call.written.call_id), cancel)
            except Exception:
                log.warning('What the call %s needs before its check could not be made ready', call.written.call_id,
                            exc_info=True)
        if cancel is not None:
            context.check()

    @staticmethod
    def _arguments(call: _Call, tools: ToolSet, lookup: handles.Lookup) -> Optional[tuple]:
        """(tool, arguments as it will get them) of a call, worked out as `_check` does and changing nothing; None
        where either cannot be had (`_check` says why)."""
        written = call.written
        arguments = _parsed(written.arguments)
        name = tools.repaired(written.name)
        if written.through is not None and _unread(written, tools) is not None:
            return None
        try:
            if name in tools and isinstance(arguments, dict) and not written.filled and not _as_written(tools, name):
                arguments = handles.resolve_text(arguments, lookup)
            checked = tools.check_call({'function': {'name': name, 'arguments': arguments}})
            if checked.tool is None or checked.arguments is None or checked.error is not None:
                return None
            if checked.tool.by_host and not written.permit:
                return None
            return checked.tool, handles.resolve_refs(checked.arguments, lookup)
        except Exception:
            return None

    def _check(self, call: _Call, tools: ToolSet, tool_context: ToolContext, lookup: handles.Lookup,
               only_ours: bool, ask_role: bool = False):
        """The call's tool, arguments and risk; or its ending, settled, when they cannot be had.

        The handles in the arguments are replaced here, each time the call is checked (so again when an answer
        arrives, from the arguments as the log keeps them, as the model wrote them): `{{handle}}` in text first, so
        that the schema is checked against the text the tool will get; then each `{"ref": handle}`, which the schema
        describes as written, once the schema has passed it. What was put into the text is kept with the call
        (`_Call.put_in`). The risk is worked out from the arguments as the tool
        will get them. A handle that cannot be put in ends the call `invalid`, with the code `arguments`. A risk that
        cannot be had ends it `error` with the code `risk`: in the tool's own words when it raised `ToolError`, else
        saying it could not say what the call may do. A role with no model the run may use (`RoleUnbound`) is asked
        about when `ask_role` (the call waits on `_ROLE`), and ends the call so otherwise. A call to a tool the set has switched off,
        or an outside client's to one switched off for them (`outside_off`) or, where the call is the client's own
        (`only_ours`), to another MCP server's tool or an OS tool (which Tureen's MCP server never offers), is checked as any and marked so (`off`), and the policy refuses it
        (`policy.SWITCHED_OFF`); a name the set does not hold is an unknown tool, but for an outside tool's
        `server.tool`, read as the set's tool of that server and own name (`ToolSet.repaired`). A call its writer filled (`Written.filled`) has no handle in its text
        replaced: what was put in is not read again. The tool is given the call's id (`ToolContext.call_id`), by which
        a tool that asks a model remembers what its check of a model's name asked of a host (WP-276). A call made
        through `call_tool` is checked as the tool it calls, whose schema its model reads with what does not fit it where
        `find_tools` would give it that tool; one that cannot be read so ends `invalid` first (`_unread`)."""
        written = call.written
        arguments = _parsed(written.arguments)
        put_in: list = []
        call.put_in = {}
        if written.through is not None:
            unread = _unread(written, tools)
            if unread is not None:
                call.settled = self._ended(call, ev.ENDED_INVALID, unread[0], code=unread[1])
                return
        name = tools.repaired(written.name)  # an outside tool's `server.tool`, as a model may write it
        if name in tools and isinstance(arguments, dict) and not written.filled and not _as_written(tools, name):
            try:
                arguments, put_in = handles.put_in(arguments, lookup)
            except handles.HandleError as exc:
                call.settled = self._ended(call, ev.ENDED_INVALID, str(exc), code=ARGUMENTS)
                return
        checked = tools.check_call({'function': {'name': name, 'arguments': arguments}})
        if checked.tool is None or checked.arguments is None or checked.error is not None:
            if checked.tool is not None:
                code = ARGUMENTS
            elif written.name.strip() and name not in tools and isinstance(_parsed(written.arguments), dict):
                code = UNKNOWN
            else:
                code = MALFORMED
            words = checked.error or 'The tool call is malformed.'
            caller: Any = tools.get(CALL)
            if written.through is not None and checked.tool is not None and caller is not None:
                words = caller.schema(checked.tool, words, tool_context)
            call.settled = self._ended(call, ev.ENDED_INVALID, words, code=code)
            return
        try:
            resolved = handles.resolve_refs(checked.arguments, lookup)
        except handles.HandleError as exc:
            call.settled = self._ended(call, ev.ENDED_INVALID, str(exc), code=ARGUMENTS)
            return
        if checked.tool.by_host and not written.permit:
            # A model's host runs it as it answers (`tools.host_search`): a call of it, from a model, a client or a
            # command, is never run.
            from .host_search import called
            call.settled = self._ended(call, ev.ENDED_INVALID, called(), code=HOSTED)
            return
        call.tool, call.arguments, call.source = checked.tool, resolved, tools.source(name)
        call.put_in = _put_in(put_in)
        call.off = (tools.is_off(name) or outside_off(tool_context, name)
                    or only_ours and (checked.tool.server_id is not None or call.source == OS))
        try:
            call.risk = as_risk(checked.tool.risk(resolved, replace(tool_context, call_id=written.call_id)))
        except RoleUnbound as exc:
            if ask_role:
                call.waits, call.role = _ROLE, (exc.role, exc.kind)
            else:
                call.settled = self._ended(call, ev.ENDED_ERROR, str(exc), code=NO_RISK)
        except ToolError as exc:
            # The call cannot be made as it stands (a role with no binding): the tool's own words, for the model.
            kept: dict = {'facts': exc.facts} if exc.facts and len(_compact(exc.facts).encode('utf-8')) <= LOG_BYTES else {}
            call.settled = self._ended(call, ev.ENDED_ERROR, str(exc), code=NO_RISK, **kept)
        except Exception as exc:
            call.settled = self._ended(call, ev.ENDED_ERROR, f'The tool {written.name} could not say what this '
                                                             f'call may do: {exc}', code=NO_RISK)

    def _confirm(self, context, calls: list, tool_context: ToolContext):
        """Have each call's tool confirm its risk (`Tool.confirm`), the calls of the round at once, each on a thread of
        its own, sharing one `ToolContext.shared`; a tool that keeps the default is not asked. The wait ends at the
        run's stop, which then ends the stretch (`context.check`); a confirm still running is left to end by itself,
        as its tool bounds it. A confirm that raised ends its call `error`, with the code `risk`."""
        needing = [call for call in calls if type(call.tool).confirm is not Tool.confirm]
        if not needing:
            return
        own = replace(tool_context, shared={})
        done = threading.Condition()

        def work(call: _Call):
            try:
                outcome: Any = as_risk(call.tool.confirm(call.arguments, replace(own, risk=call.risk), call.risk))
            except BaseException as exc:
                outcome = exc
            with done:
                call.confirming = outcome
                done.notify_all()

        def woken():
            with done:
                done.notify_all()
        context.on_cancel(woken)
        for call in needing:
            call.confirmed = True
            threading.Thread(target=work, args=(call,), name=f'TureenConfirm {call.written.name}', daemon=True).start()
        with done:
            while not context.stopping and any(call.confirming is None for call in needing):
                done.wait()
        context.check()
        for call in needing:
            outcome = call.confirming
            if isinstance(outcome, Risk):
                call.risk = outcome
                continue
            call.pending = None
            if isinstance(outcome, ToolError):
                call.settled = self._ended(call, ev.ENDED_ERROR, str(outcome), code=NO_RISK)
            else:
                log.warning('The tool %s could not confirm its call', call.written.name, exc_info=outcome)
                call.settled = self._ended(call, ev.ENDED_ERROR, f'The tool {call.written.name} could not say what '
                                                                 f'this call may do: {outcome}', code=NO_RISK)

    def _decide(self, context, call: _Call, session: Optional[dict], spent: Optional[float], found: _Log,
                somebody: bool, used: list):
        """Settle a call the policy allowed on its first risk, once its tool has confirmed it: checked again on the
        confirmed risk, whose verdict stands (a tool that keeps the default `confirm` keeps the first verdict). An
        `Ask` on a call a person answered lets it run when the answer covers the confirmed risk (`_covered`), and
        asks again when it does not, as a call whose name turned out local. The call keeps its place in the count
        whatever the verdict: its tool may have reached the network for it."""
        if call.settled is not None:  # its confirm failed
            return
        verdict, counted, answers = call.pending
        call.pending = None
        asked = call.asked
        if call.confirmed:
            verdict = policy.check(self._facts(context, call, session, counted, spent, answers, found,
                                               somebody if asked is None else answerable(context.profile,
                                                                                        context.request,
                                                                                        window=True)))
        if isinstance(verdict, policy.Allow):
            call.allowed_by = verdict.by
            if verdict.without_results and call.without is None:
                call.without = NOBODY_FOR_RESULTS
            if asked is not None and asked.option not in policy.ALLOWING:
                call.answer = asked.option  # the person's no, which the marks went past (`PlanChange.parts`)
            elif asked is not None:
                call.answer = asked.option
                self._remember(context, call, asked)
                if verdict.by == policy.BY_TYPED:
                    call.allowed_by = policy.BY_ANSWER  # a person answered this call: the answer let it run
            used.extend(verdict.rule_ids)
        elif isinstance(verdict, policy.Ask):
            if asked is not None and self._covered(call, asked.facts):
                self._remember(context, call, asked)
                call.allowed_by, call.answer = policy.BY_ANSWER, asked.option
            else:
                call.waits, call.verdict = _APPROVAL, verdict
        elif isinstance(verdict, policy.Refuse):
            used.extend(verdict.rule_ids)
            call.settled = self._ended(call, ev.ENDED_REFUSED, verdict.reason, code=verdict.code)
        else:
            call.settled = self._over(call, verdict.key)

    def _facts(self, context, call: _Call, session: Optional[dict], made: int, spent: Optional[float],
               answers: list, found: _Log, can_ask: bool):
        """The policy's facts of a call. One whose role has no model has no risk yet: it is checked as a read on no
        host, which only its fixed refusals, its tool's deny rules and the limits can settle (`_settle`)."""
        risk = call.risk if call.risk is not None else _UNBOUND
        assert call.tool is not None and call.arguments is not None
        allowed = None
        if risk.host_id is not None and risk.model is not None:
            allowed = self._allowed(context, session, risk.host_id, risk.model)
        server_id = call.tool.server_id
        project = self.rules_project(context)
        matching = self.rules_for(context, project)
        if server_id is not None:  # an outside tool: its own rules, by its server and own name, and its trust level
            rules = matching(tool=_own_name(call.tool), server_id=server_id)
            trust = call.tool.trust()
            if _own_name(call.tool) == RESOURCE_RULE:  # a tool that took the name: an "always" about resources is not its
                rules = [rule for rule in rules if rule['effect'] == 'deny']
        elif risk.reads is not None:  # what a server offers to read: by that server, as a tool of its own is
            rules = matching(tool=RESOURCE_RULE, server_id=risk.reads.server_id)
            trust = risk.reads.trust
        else:
            rules = matching(tool=call.tool.name, host_id=risk.host_id, model=risk.model, site=risk.site)
            trust = None
        pieces: tuple = ()
        denies: tuple = ()
        if risk.command is not None:  # a command: the rules for the words of each of its pieces, as well as made out,
            line = commands.parse(risk.command)  # and the deny rules for each command it runs through its wrappers
            # Where it works, for what a project allows: nowhere sure for a line that changes its folder as it goes.
            folder = risk.where.path if risk.where is not None and not commands.moves(line) else None
            pieces = tuple(tuple(matching(command=list(words), folder=folder)) for words in line.guessed)
            denies = tuple(rule for words in commands.unwrapped(line)
                           for rule in matching(command=list(words))
                           if rule['effect'] == 'deny')
        return policy.Call(call.tool, risk, call.arguments, context.kind, context.profile, context.settings,
                           host_id=risk.host_id, model=risk.model, model_allowed=allowed, rules=rules,
                           answers=tuple(answers), tool_calls=made, spent=spent, raised_calls=int(found.raised_calls),
                           raised_budget=found.raised_budget, can_ask=can_ask, switched_off=call.off, trust=trust,
                           typed=typed(context, call.written, found.starts.values()),
                           yes=frozenset(context.request.get('yes') or ()), source=call.source,
                           command_rules=pieces, command_denies=denies, planning=found.planning,
                           documents=found.documents, project=project, plans=found.plans, declined=call.without is not None)

    def _allowed(self, context, session: Optional[dict], host_id: str, model: str) -> bool:
        """Whether the run may use `model` on `host_id`: allowed by the profile's list, the session's and the
        request's, each that is given."""
        layer = context.request.get('allowedModels')
        return self.settings.is_allowed(context.profile, host_id, model, session=session, recipe=recipe_layer(context),
                                        request={'allowedModels': layer} if layer is not None else None)

    def _role(self, context, session: Optional[dict], name: str, found: Optional[_Log] = None) -> Optional[tuple]:
        """The (host id, model) the role `name` is bound to for the run: the model last chosen for it in the run
        (`found.roles`, a question's answer) while the run may still use it, else by the request's, the session's and
        the table's bindings, the nearest first; None for none, or for one the run may not use."""
        chosen = found.roles.get(name) if found is not None else None
        if chosen is not None and self._unfit(context, session, name, *chosen) is None:
            return chosen
        layer = {key: context.request[key] for key in ('roles', 'allowedModels') if context.request.get(key) is not None}
        binding = self.settings.resolve_role(name, context.profile, session=session, recipe=recipe_layer(context),
                                             request=layer or None).value
        return (binding['hostId'], binding['model']) if binding else None

    @staticmethod
    def _same(call: _Call, facts: dict) -> bool:
        """Whether the call is still the call that was asked about: its risk worked out again has the class, mark,
        site, host and model the interrupt kept, and the path, folder and command (`_compared`)."""
        risk = call.risk
        assert risk is not None
        return ((risk.risk_class, risk.always_ask, risk.site, risk.host_id, risk.model, *_compared(risk))
                == (facts.get('risk'), bool(facts.get('alwaysAsk')), facts.get('site'), facts.get('hostId'),
                    facts.get('model'), *_kept_work(facts)))

    @staticmethod
    def _kept(risk: Risk, facts: dict) -> bool:
        return ((risk.risk_class, risk.site, risk.host_id, risk.model, *_compared(risk))
                == (facts.get('risk'), facts.get('site'), facts.get('hostId'), facts.get('model'),
                    *_kept_work(facts)))

    def _shown(self, call: _Call, facts: dict) -> bool:
        """Whether a call answered is, by the risk its tool gives without the network, the call that was asked about:
        `_same`; or, for a question asked on a confirmed risk (`confirmed` in its facts), the same class, site, host
        and model, its always-ask mark being the confirm's to give again."""
        assert call.risk is not None
        return self._kept(call.risk, facts) if facts.get('confirmed') else self._same(call, facts)

    def _covered(self, call: _Call, facts: dict) -> bool:
        """Whether a person's allowing answer covers the call as now confirmed: the same class, site, host and model,
        and no always-ask mark unless the question had it. A call shown as local and allowed runs though its name
        no longer is; a call shown by name that turns out local is asked again, as always-ask."""
        risk = call.risk
        assert risk is not None
        return self._kept(risk, facts) and (bool(facts.get('alwaysAsk')) or not risk.always_ask)

    # Asking.

    def _approval(self, context, call: _Call, verdict: policy.Ask, caller: Optional[Caller] = None,
                  tool_context: Optional[ToolContext] = None, may_change: bool = False) -> dict:
        """The approval interrupt for a call the policy asks about, with the facts a later stretch takes it up by. A
        file tool's read names where what it reads goes: the model whose call it is (`caller`) and its host. What its
        tool previews of it (`Tool.preview`, a file tool's change) joins the facts, and its words the message."""
        title = call.tool.title or call.tool.name
        server_id = call.tool.server_id
        risk = verdict.risk
        where = risk.where if risk is not None else None
        subject: Optional[dict] = None  # what an outside tool's call is for (`subject.subject_of`), as the question names it
        notes: list = []  # sentences after the question, each a line of its own on the card (`notes`: {kind, text})
        if server_id is not None:
            subject = subject_of(call.arguments, call.tool.input_schema,
                                 getattr(call.tool, 'holds_secret', None) or (lambda _text: True))
            message = question_words(title, _server_name(call.tool), {'subject': subject})
        elif risk is not None and risk.reads is not None:
            server, address = clean(risk.reads.server), risk.reads.address
            if address is None:
                message = _('Allow {0} to list what the outside server {1} offers to read?').format(title, server)
            else:
                message = _('Allow {0} to open {1} from the outside server {2}?').format(
                    title, address if len(address) <= ADDRESS_SHOWN else address[:ADDRESS_SHOWN - 1] + '…', server)
        elif risk is not None and risk.command is not None:
            message = _('Allow {0} to run the command {1}?').format(title, clean(risk.command))
        elif where is not None and verdict.risk_class in (READ, WRITE):
            if verdict.risk_class == WRITE and risk is not None and risk.ask_every and risk.ask_words:
                words = _('Allow {0} to change {1}?') + ' ' + risk.ask_words.replace('{', '{{').replace('}', '}}')
            elif verdict.risk_class == WRITE and risk is not None and risk.ask_every and where.inside:
                words = _('Allow {0} to change {1}? Its name matches a pattern of files that hold secrets.')
            elif verdict.risk_class == WRITE:
                words = (_('Allow {0} to change {1}?') if where.inside
                         else _('Allow {0} to change {1}? It is outside the folders this run may use.'))
            elif risk is not None and risk.ask_every and where.inside:  # a read of a secret file (`tools.os`)
                words = _('Allow {0} to read {1}? Its name matches a pattern of files that hold secrets.')
            else:
                words = (_('Allow {0} to read {1}?') if where.inside
                         else _('Allow {0} to read {1}? It is outside the folders this run may use.'))
            message = words.format(title, clean(where.path))
            if verdict.risk_class == READ and caller is not None:
                message += ' ' + _('What it holds will be sent to {0} on {1}.').format(
                    clean(caller.model), clean(self._host_name(caller.host_id)))
            # Not of a write asked about for its own reason alone (`ask_words`), but of git's `restore` as before.
            elif risk is not None and risk.ask_every and caller is not None and (risk.ask_words is None
                                                                                 or call.tool.name == GIT):
                notes.append({'kind': SENT, 'text': _('The change comes from {0} on {1}; what the file holds is not '
                                                      'sent to it.').format(
                    clean(caller.model), clean(self._host_name(caller.host_id)))})
        elif call.tool.by_host and caller is not None:
            # A chat's answer holds for the turns after it too (`permit`).
            if caller.plan_search:
                from .host_search import plan_notice
                words = (_('Allow {0} to search the web in this chat?') if context.kind == 'chat'
                         else _('Allow {0} to search the web in this run?')) + ' ' + plan_notice()
            else:
                words = (_('Allow {0} to search the web as the model answers, in this chat? The host charges for each '
                           'search beside the tokens.') if context.kind == 'chat'
                         else _('Allow {0} to search the web as the model answers, in this run? The host charges for each '
                                'search beside the tokens.'))
            message = words.format(clean(self._host_name(caller.host_id)))
        elif verdict.site and verdict.always_ask:
            message = _('Allow {0} to reach {1}? This address is on this computer or your local network.').format(
                title, verdict.site)
        elif verdict.site:
            message = _('Allow {0} to reach {1}?').format(title, verdict.site)
        elif verdict.host_id is not None:
            message = _('Allow {0} to use {1} on {2}?').format(title, verdict.model, self._host_name(verdict.host_id))
            if risk is not None and risk.named is not None:  # the model the name the call gave found (WP-276)
                model, host = verdict.model or '', self._host_name(verdict.host_id)
                if risk.named.casefold() == model.casefold():
                    said = _('The call named the model “{0}”, which {2} lists as {1}.')
                else:
                    said = _('The call named the model “{0}”. {1} is the only model of {2} this run may use with that '
                             'in its name.')
                notes.append({'kind': NAMED, 'text': said.format(clean(risk.named), clean(model), clean(host))})
        else:
            message = _('Allow {0} to run?').format(title)
        offered = verdict.options
        if asks_client(context.profile, context.request):
            offered = tuple(option for option in offered if option in CLIENT_OPTIONS)
        options = [ev.permission_option(option, _option_name(option, context.profile),
                                        policy.OPTION_KINDS[option])
                   for option in offered]
        facts = {'asker': ASKER, 'tool': call.tool.name, 'alwaysAsk': verdict.always_ask, 'site': verdict.site,
                 'hostId': verdict.host_id, 'model': verdict.model, 'source': call.source}
        if risk is not None and risk.named is not None:
            facts['namedModel'] = clean(risk.named)
        if risk is not None:  # an OS tool's: where it works, what it runs, and the prefix "always" would remember
            facts.update(_work(risk))
            if risk.command is not None:
                facts['prefix'] = list(verdict.prefix) if verdict.prefix else None
        if server_id is not None:  # the server and the tool in the server's own words, cleaned
            facts.update({'serverId': server_id, 'server': _server_name(call.tool), 'serverTool': _own_name(call.tool)})
            # What the question names, compared with nothing; and the reply, by which the calls of one are answered together
            # (`asked_together`).
            facts.update({**({'subject': subject} if subject is not None else {}),
                          **({'round': call.written.round_id} if call.written.round_id else {})})
        if may_change:
            facts.update(MAY_CHANGE)  # an Allow is looked at for the run's tasks (`engine.plan_work.lets`)
        if call.confirmed:
            facts['confirmed'] = True  # asked on the risk its tool confirmed
        if call.written.check:
            facts['check'] = True  # a recipe's check (WP-231): its card says so, and nothing else changes
        preview = self._preview(context, call, tool_context) if tool_context is not None else None
        boxes: list = []
        if preview is not None:
            facts.update(preview.facts)
            notes += note_list(preview.words)
            message = preview.message or message
            boxes = [dict(box) for box in preview.boxes]
        if verdict.project is not None and any(option in offered for option in policy.IN_PROJECT.values()):
            # The project an answer in this project is for, and for a command the folders its allowance is given for
            # (`_remember`): as they are now, wherever the session is when it is answered, the one the command works in first.
            facts[IN_PROJECT] = {'id': verdict.project['id'], 'name': clean(verdict.project['name']), **(
                {'folders': _working_first(verdict.project['folders'], risk.where)}
                if risk is not None and risk.command is not None and policy.ALLOW_PROJECT in offered else {})}
        if verdict.covers and risk is not None and risk.plan is not None:  # a change of a project's plan or diagram, asked once per run
            facts['covers'] = True
            notes.append({'kind': INFO, 'text': covers_plan_words(risk.plan.name) if risk.plan.diagram is None else
                          covers_diagram_words(None if risk.plan.diagram == MADE else risk.plan.name)})
        elif verdict.covers:  # a command under Ask Once per Run: what the one yes covers (`policy`, "Answers")
            facts['covers'] = True
            notes.append({'kind': INFO, 'text': _('If you allow it, this run’s later commands run without asking too, '
                                                  'in the sandbox or not and with the network or not.')})
        if boxes:
            facts['boxes'] = boxes
        facts.update(call.put_in)
        if notes:
            facts['notes'] = notes
            message = ' '.join([message, *(each['text'] for each in notes)])
        message = _named_by(context, message, facts)
        return context.interrupt(ev.APPROVAL, message, call.written.call_id, ev.approval_schema(options, boxes), options,
                                 verdict.risk_class, metadata=facts)

    @staticmethod
    def _preview(context, call: _Call, tool_context: ToolContext) -> Optional[Preview]:
        """What the call's tool previews of it for its question (`Tool.preview`); None for nothing, or when it
        fails, which is logged."""
        if type(call.tool).preview is Tool.preview or call.risk is None:
            return None
        try:
            found = call.tool.preview(call.arguments, replace(tool_context, risk=call.risk,
                                                              store_artifact=_storer(context),
                                                              whole_lines=call.written.block is not None), call.risk)
        except Exception:
            log.warning('The tool %s could not preview its call', call.written.name, exc_info=True)
            return None
        return found if isinstance(found, Preview) else None

    def _elicitation(self, context, call: _Call) -> dict:
        """The `tureen:elicitation` interrupt of a call whose server asks a question (engine-protocol, "A server's
        question"), the question held for the next stretch. Beside the protocol's members its metadata keeps what let
        the call run (`allowedBy`, `answer`) and what was put into its text (`putIn`), which its result says once it goes on."""
        question = call.question
        assert question is not None
        questions.hold(context.task_id, call.written.call_id, question)
        message = _('The MCP server {0} asks a question during the call of its tool {1}.').format(
            question.server, question.tool)
        facts: dict = {'asker': questions.ASKER, questions.KEY: questions.fields(question)}
        if call.allowed_by is not None:
            facts['allowedBy'] = call.allowed_by
        if call.answer is not None:
            facts['answer'] = call.answer
        facts.update(call.put_in)
        message = _named_by(context, message, facts)
        return context.interrupt(ev.ELICITATION, message, call.written.call_id,
                                 questions.response_schema(question.schema), None,
                                 call.risk.risk_class if call.risk is not None else None, metadata=facts)

    def _call_question(self, context, call: _Call) -> dict:
        """The `tureen:question` a call's tool asks the person itself (`types.Asking`, WP-290): its words, the answer's
        schema and the tool's facts, marked as the executor's (`question: call`) with the tool's name, naming the call
        by `toolCallId`, by which the next stretch takes it up from the log alone (`resume`)."""
        asking = call.asking
        assert asking is not None
        facts = {**asking.facts, 'asker': ASKER, 'question': CALL_QUESTION, 'tool': call.written.name}
        message = _named_by(context, asking.message, facts)
        return context.interrupt(ev.QUESTION, message, call.written.call_id, asking.schema, None, None,
                                 metadata=facts)

    def _asked(self, context, call: _Call, question: 'questions.Question', answerer: Optional[Callable]) -> bool:
        """A server's question that came as the call ran (see the module): answered now, and recorded, and then
        True (the call goes on); or False, for the call to wait on its interrupt."""
        why: Optional[tuple] = None
        if question.schema is None:
            why = (f'The question was declined: {question.unfit}.', UNFIT)
        elif client_agent(context.profile, context.request):
            if can_ask(context):  # Tureen's window answers it, as every question of such a run
                return False
            why = ('The question was declined: nobody was there to answer it.', NOBODY)
        elif context.profile in ANSWERED_BY_WINDOW:
            why = ('The question was declined: a call of an outside MCP client is never asked another server\'s '
                   'question.', NOBODY)
        elif context.profile in ANSWERED_BY_REQUEST:
            if can_ask(context):
                return False
            why = ('The question was declined: the command that started the run has no terminal to ask on.', NOBODY)
        elif context.profile == 'agent' and not context.window_reachable():
            if answerer is not None and question.model_answers:
                self._by_model(context, call, question, answerer)
                return True
            why = (('The question was declined: nobody was there to answer it, and the server\'s answers by a '
                    'model are off.', OFF) if answerer is not None else
                   ('The question was declined: nobody was there to answer it.', NOBODY))
        if why is None:
            return False
        subagent = self._question_record(context, call, question)
        question.answer(questions.DECLINE)
        subagent.fail(*why)
        return True

    def _question_record(self, context, call: _Call, question: 'questions.Question'):
        """The record of a question that is not put to a person: a subagent of the run named for its server, under
        the sub-agent whose call it is where it is one's (`parentSubagentRunId`)."""
        return context.subagent(question.server, metadata=ev.tureen_metadata(**{questions.KEY: questions.fields(
            question)}), parent_tool_call_id=call.written.call_id, parent_subagent_run_id=owners.of(context))

    def _by_model(self, context, call: _Call, question: 'questions.Question', answerer: Callable):
        """The run's model answers the question (decision 8): its answer, checked against the requested schema, is
        sent and recorded as the model's; one that does not fit, a refusal, or a failure to ask is declined, saying
        why."""
        subagent = self._question_record(context, call, question)
        try:
            given = answerer(question)
        except Exception as error:  # noqa: BLE001 -- said as the decline's reason
            log.warning('The model could not answer the question of the MCP server %s', question.server, exc_info=True)
            question.answer(questions.DECLINE)
            subagent.fail(f'The question was declined: the model could not be asked ({error}).', NO_MODEL)
            return
        action = given.get('action') if isinstance(given, dict) else None
        if action == questions.ACCEPT:
            assert question.schema is not None
            wrong = questions.misfit(given.get('content'), question.schema)
            if wrong is None:
                question.answer(questions.ACCEPT, given['content'])
                subagent.finish(result={'action': questions.ACCEPT, 'content': given['content']},
                                metadata=ev.tureen_metadata(answeredBy=questions.BY_MODEL))
                return
            question.answer(questions.DECLINE)
            subagent.fail(f'The question was declined: the model\'s answer does not fit the form ({wrong}).', MISFIT)
            return
        question.answer(questions.DECLINE)
        subagent.finish(result={'action': questions.DECLINE}, metadata=ev.tureen_metadata(answeredBy=questions.BY_MODEL))

    def _answered(self, context, call: _Call, item: dict, entry: Optional[dict]):
        """Take up the answer to a call's question (see the module): the call goes on with it, its question held
        since; or, with none held (the daemon restarted meanwhile), the call ends saying so."""
        facts = _ours(item)
        call.allowed_by, call.answer = facts.get('allowedBy'), facts.get('answer')
        call.put_in = _kept_put_in(facts)
        if facts.get('risk') in RISKS:
            call.risk = Risk(facts['risk'])
        question = questions.take(context.task_id, call.written.call_id)
        action, content = _action_of(item, entry)
        if question is None:
            why = questions.forgotten(context.task_id, call.written.call_id)
            if why is not None:
                call.settled = self._ended(call, ev.ENDED_ERROR, f'The call of {call.written.name} ended: {why}.',
                                           code=LET_GO)
            else:
                call.settled = self._ended(call, ev.ENDED_ERROR, f'The call of {call.written.name} was ended while '
                                           'its server\'s question waited (Tureen\'s daemon stopped), so the answer '
                                           'could not be given.', code=LOST)
            return
        question.answer(action, content)
        call.question = question

    def _role_question(self, context, call: _Call, waiting: list, may_change: bool = False) -> dict:
        """The `tureen:question` for a call whose role has no model the run may use: which host and model the role
        is to use, and whether for the run or for the session too (`ROLE_SCHEMA`). Its facts name the role, its kind,
        the tool and every call of the round waiting on the role (`calls`, the asking call first), by which a later
        stretch takes it up and a window offers the allowed models of the kind."""
        assert call.role is not None and call.tool is not None
        role, kind = call.role
        message = _('The role {0} has no model. Choose one for {1}.').format(role, call.tool.title or call.tool.name)
        facts = {'asker': ASKER, 'question': ROLE_QUESTION, 'role': role, 'roleKind': kind, 'tool': call.tool.name,
                 'calls': [one.written.call_id for one in waiting], **(MAY_CHANGE if may_change else {})}
        message = _named_by(context, message, facts)
        return context.interrupt(ev.QUESTION, message, call.written.call_id, ROLE_SCHEMA, None, None, metadata=facts)

    def _chose(self, context, call: _Call, session: Optional[dict], facts: dict, picked: Optional[tuple]):
        """Take up the answer to a call's role question as it arrives: none (expired, walked away) refuses the call
        as unanswered; a model the run may not use, or one of another kind, is refused in words the model reads, not
        asked again; else the call is left to be checked again, the choice read from the log (`_read`), and one for
        the session written into its settings' `roles` (logged if it cannot be: the run has it all the same)."""
        name, role = call.written.name, facts.get('role', '')
        if picked is None:
            call.unanswered = True
            call.settled = self._ended(call, ev.ENDED_REFUSED, f'Nobody chose a model for the role {role}, so {name} '
                                                               'was not run.', code=UNANSWERED)
            return
        host_id, model, remember = picked
        unfit = self._unfit(context, session, role, host_id, model)
        if unfit is not None:
            # Marked, so that the log does not read the answer as the run's choice for the role (`_read`).
            call.settled = self._ended(call, ev.ENDED_REFUSED, f'{unfit} So {name} was not run.', code=policy.MODEL,
                                       unfitRole=role)
            return
        context.keeps([{'hostId': host_id, 'model': model}])
        if remember == REMEMBER_SESSION:
            def change(settings):
                settings['roles'] = dict(settings.get('roles') or {}, **{role: {'hostId': host_id, 'model': model}})
                return settings
            try:
                context.change_session(change)
            except Exception:
                log.warning('The model chosen for the role %s could not be kept for the session %s', role,
                            context.context_id, exc_info=True)

    def _unfit(self, context, session: Optional[dict], role: str, host_id: str, model: str) -> Optional[str]:
        """Why the run may not use `model` on `host_id` for `role`, in words a model reads; None when it may: the host
        exists, the run may use the model, and it is of the role's kind as far as the host's list of that kind is
        held already (nothing is asked of a host)."""
        host = self.hosts.get_host(host_id) if self.hosts is not None else None
        if host is None:
            return f'The host chosen for the role {role} does not exist.'
        if not self._allowed(context, session, host_id, model):
            return f'{model} on {host.get("name") or host_id}, chosen for the role {role}, is not among the models ' \
                   'this run may use.'
        row = self.settings.role(role)
        kind = row['kind'] if row else None
        listed = self._held(host, kind)
        if listed is not None and model not in listed:
            return f'{model} on {host.get("name") or host_id} is not a {kind} model, so the role {role} cannot use it.'
        return None

    def _held(self, host: dict, kind: Optional[str]) -> Optional[list]:
        """The host's list of models of `kind` as the catalog holds it now, or None (`ModelCatalog.cached_kind`)."""
        services = self.services
        if self.connection is None or getattr(services, 'catalog', None) is None:
            return None
        try:
            return services.catalog.cached_kind(self.connection(host), kind)
        except Exception:
            return None

    def _limit(self, context, reached: policy.Limit, waiting: list, may_change: bool = False) -> dict:
        """The `tureen:limit` interrupt: raise the limit, or finish here. A raise of the calls or the turns allows
        as many again as the setting; of the budget, as much again as the budget beyond what the run has spent over it
        (`over`), so the waiting calls have the whole budget again to spend; of the minutes, the setting's minutes beyond
        what the run worked past the limit (`over`), so it has the setting's minutes of further work again. The question says the limit as it now
        stands (the setting with what was granted beyond it in the run) and what a raise adds. It is the run's, whichever
        agent reached it: written as the run's own, with no agent's id (`agent.owner.run_of`)."""
        if reached.key == policy.MAX_TOOL_CALLS:
            amount: float = int(reached.value)
            message = _('This run has reached its limit of tool calls: {0}. Allow {1} more?').format(
                int(reached.value + reached.raised), amount)
        elif reached.key == policy.MAX_TURNS:
            amount = int(reached.value)
            message = _('This run has reached its limit of turns: {0}. Allow {1} more?').format(
                int(reached.value + reached.raised), amount)
        elif reached.key == policy.EDIT_FAILURES:
            amount = int(reached.value)
            message = _('Edits of {0} have failed {1} times in this run. Allow {2} more tries?').format(
                clean(reached.path or ''), int(reached.value + reached.raised + reached.over), amount)
        elif reached.key == policy.MAX_MINUTES:
            amount = reached.value + reached.over  # the setting's minutes of further work from where the run stands
            now = math.floor(reached.value + reached.raised)
            message = ngettext('This run has reached its time limit of {0} minute. Allow {1} more?',
                               'This run has reached its time limit of {0} minutes. Allow {1} more?', now).format(
                now, int(reached.value))
        else:
            amount = reached.value + reached.over
            message = _('This run has spent its budget of ${0}. Allow ${1} more?').format(
                _money(reached.value), _money(amount))
        options = [ev.permission_option(LIMIT_RAISE, _('Allow More'), LIMIT_KINDS[LIMIT_RAISE]),
                   ev.permission_option(LIMIT_FINISH, _('Finish Here'), LIMIT_KINDS[LIMIT_FINISH])]
        limit = {'key': reached.key, 'value': reached.value, 'raised': reached.raised, 'over': reached.over,
                 'raise': amount}
        if reached.path is not None:
            limit['path'] = reached.path
        return owners.run_of(context).interrupt(ev.LIMIT, message, None, ev.approval_schema(options), options,
                                                metadata={'asker': ASKER, 'limit': limit,
                                                          'calls': [call.written.call_id for call in waiting],
                                                          **(MAY_CHANGE if may_change else {})})

    def _host_name(self, host_id: str) -> str:
        try:
            host = self.hosts.get_host(host_id) if self.hosts is not None else None
        except Exception:
            host = None
        return host['name'] if host and host.get('name') else host_id

    def _remember(self, context, call: _Call, asked: _Asked):
        """Write the rule an answer of "always" or "never" makes: a `site` rule for "always allow this site" and for
        "never" on a call that reaches a site, else a `tool` rule with the call's host and model, as the card showed
        them; for an outside MCP server's tool, an `mcp_tool` rule naming its server and its own name there, when it
        is still that server's tool the card named; for a command, a `command` rule for the prefix its question
        showed (`prefix`), and none for a path or a command offered none. Only for a call that is still the call the
        card showed (`_same`): a rule is never written for facts nobody was asked about. A "never" replaces an allow rule of the same key; an "always" never replaces a deny
        (`RuleDatabase.add(keep_deny=True)`, on the writer, which leaves the deny and logs). A rule that cannot be
        written is logged; the answer still holds for this call.

        An answer in this project (WP-439) writes the same rule for the project its question kept (`IN_PROJECT`), never for
        everywhere and never for where the session is by now, and an allowance for a command with the folders the
        question named. Where that is not the project the run began in, or it is gone, none is written. Nor is an allowance
        answered in a chat for a tool the person trusts for chats alone (`policy.lasting_allow`): the call runs this once."""
        option, facts, of = asked.option, asked.facts, {}
        if option in policy.IN_PROJECT.values():
            kept, now = facts.get(IN_PROJECT), self.rules_project(context)
            if not isinstance(kept, dict) or now is None or kept.get('id') != now['id']:
                log.info('No rule is written for %s in run %s: the project it was asked in is gone', call.written.name,
                         context.task_id)
                return
            of = {'project_id': now['id']}
            if option == policy.ALLOW_PROJECT and kept.get('folders') is not None:
                of['folders'] = kept['folders']
            option = next(plain for plain, there in policy.IN_PROJECT.items() if there == option)
        if option not in (policy.ALLOW_ALWAYS, policy.ALLOW_SITE, policy.REJECT_ALWAYS):
            return
        if call.risk is None or not self._same(call, facts):
            log.info('No rule is written for %s in run %s: the call is not the call that was asked about',
                     call.written.name, context.task_id)
            return
        effect = 'deny' if option == policy.REJECT_ALWAYS else 'allow'
        tool = facts.get('tool') or call.written.name
        assert call.tool is not None
        server_id = call.tool.server_id
        if effect == 'allow' and not policy.lasting_allow(context.kind, call.tool):
            log.info('No rule is written for %s in run %s: the tool is trusted for chats alone', call.written.name,
                     context.task_id)
            return
        if server_id is not None or facts.get('serverId') is not None:
            if (server_id, _own_name(call.tool)) != (facts.get('serverId'), facts.get('serverTool')):
                log.info('No rule is written for %s in run %s: the tool is not the outside tool that was asked about',
                         call.written.name, context.task_id)
                return
            named: dict = {'kind': 'mcp_tool', 'tool': _own_name(call.tool), 'server_id': server_id}
        elif call.risk.reads is not None:  # what a server offers to read: any of it, of that server alone
            named = {'kind': 'mcp_tool', 'tool': RESOURCE_RULE, 'server_id': call.risk.reads.server_id}
        elif call.risk.command is not None or call.risk.where is not None:
            # A command's rule is for the prefix its question showed, the line's own; a path has no rule.
            shown = facts.get('prefix')
            found = commands.prefix(commands.parse(call.risk.command)) if call.risk.command is not None else None
            if not shown or found is None or list(found) != shown:
                log.info('No rule is written for %s in run %s: its question offered no prefix', call.written.name,
                         context.task_id)
                return
            named = {'kind': 'command', 'prefix': list(found)}
        elif option == policy.ALLOW_SITE or (option == policy.REJECT_ALWAYS and facts.get('site')):
            named = {'kind': 'site', 'tool': tool, 'site': facts.get('site')}
        else:
            named = {'kind': 'tool', 'tool': tool, 'host_id': facts.get('hostId'), 'model': facts.get('model')}
        profile = 'mcp' if context.profile == 'mcp' else ''
        try:
            context.store(lambda: self.rules.add(effect=effect, profile=profile, added_by='approval',
                                                 added_ref=context.task_id, added_profile=context.profile,
                                                 keep_deny=True, **named, **of))
        except Exception:
            log.warning('The rule answered for %s in run %s could not be written', tool, context.task_id,
                        exc_info=True)

    def _unallowed(self, context, call: _Call, asked: _Asked) -> Settled:
        """A call a person answered no to, or that nobody answered, as the refusal the model reads."""
        name = call.written.name
        if asked.option is None:
            call.put_in = _kept_put_in(asked.facts)  # not checked again: what its question said
            return self._ended(call, ev.ENDED_REFUSED, f'Nobody answered the request to run {name}, so it was not '
                                                       'run.', code=UNANSWERED)
        self._remember(context, call, asked)
        words = (getattr(call.tool, 'declined', None)
                 or f'The user did not allow the call to {name}, so it was not run.')
        if asked.message:
            words = f'{words} They said: {asked.message}'
        return self._ended(call, ev.ENDED_REFUSED, words, code=REJECTED, answer=asked.option)

    def _over(self, call: _Call, key: Optional[str]) -> Settled:
        """A call refused because the run reached a limit nobody raised."""
        what = 'its cost budget' if key == policy.COST_BUDGET else 'its limit of tool calls'
        return self._ended(call, ev.ENDED_REFUSED, f'The run has reached {what}, so {call.written.name} was not run.',
                           code=OVER_LIMIT, limit=key)

    def _ended(self, call: _Call, ending: str, words: str, result: Optional[ToolResult] = None, **fields) -> Settled:
        ours: dict = {'ending': ending, **fields, **call.put_in}
        if call.confirmed and call.allowed_by is None:
            ours['confirmed'] = True  # its tool may have reached the network for it: it counts as made
        if call.allowed_by is not None:
            ours['allowedBy'] = call.allowed_by
        if call.answer is not None:
            ours['answer'] = call.answer
        if call.gone_by is not None:
            ours['goneBy'] = call.gone_by
        if call.risk is not None:
            ours['risk'] = call.risk.risk_class
            if call.risk.site is not None:
                ours['site'] = call.risk.site
            if (call.risk.always_ask or call.risk.keeps is not None or call.risk.plan is not None) and ending == ev.ENDED_REFUSED:
                ours['alwaysAsk'] = True  # asked every time: no `--yes` and no rule would have let it run
        return Settled(call.written.call_id, call.written.name, ending, words, ours, result,
                       model_id=call.written.model_id, permit=call.written.permit)

    # Running the allowed ones, and answering every call in order.

    def _run(self, context, calls: list, tool_context: ToolContext, answerer: Optional[Callable] = None):
        waiting = [call for call in calls if call.settled is None and call.waits is None]
        at_once = context.settings.get(PARALLEL)
        at_once = at_once if isinstance(at_once, int) and not isinstance(at_once, bool) and at_once >= 1 else \
            policy.DEFAULTS[PARALLEL].default
        done = threading.Condition()
        running: list = []
        answered = 0
        # Where the run has several agents, their rounds' OS calls are ordered between them as within this one (WP-260).
        holding = owners.held(context)
        token = object()

        def woken():
            with done:
                done.notify_all()
        context.on_cancel(woken)  # a stop wakes the wait below, though no tool has ended
        try:
            while True:
                asking: list = []
                own: list = []
                with done:
                    for call in [call for call in running if call.outcome is not None]:
                        running.remove(call)
                        if call.thread is not None:
                            call.thread.join()
                        if isinstance(call.outcome[0], questions.Question):
                            asking.append(call)  # settled below, off the lock: a model may be asked
                        elif isinstance(call.outcome[0], Asking) and call.reply is None:
                            own.append(call)
                        else:
                            call.settled = self._from_tool(context, call)
                for call in own:
                    # The call's tool asks the person (WP-290): the call waits on its question; with nobody to ask,
                    # it is run again at once with a reply that says so.
                    call.asking, call.outcome = call.outcome[0], None
                    if can_ask(context):
                        call.waits = _ASKS
                        owners.will_ask(context)
                    else:
                        call.reply = {'asked': None, 'entry': None}
                        with done:
                            self._start(context, call, calls, tool_context, done, holding, token)
                            running.append(call)
                for call in asking:
                    question = call.question = call.outcome[0]
                    call.outcome = None
                    if self._asked(context, call, question, answerer):
                        with done:
                            self._start(context, call, calls, tool_context, done, holding, token)  # goes on, answered
                            running.append(call)
                    else:
                        call.waits = _ELICIT
                        owners.will_ask(context)
                if holding is not None and not context.stopping and holding.ending():
                    # The stretch ends to wait (an agent asks, or a pause): a call waiting its turn behind another
                    # agent's does not run, and its result says so, for its model to make it again.
                    for call in _waiting_turn(holding, token):
                        _leave(holding, call)
                        waiting.remove(call)
                        call.settled = self._ended(call, ev.ENDED_CANCELLED, NOT_RUN_WORDS, code=NOT_RUN)
                # Each result as soon as those before it have theirs: the log keeps the order of the calls. A call
                # that waits for an answer gets its result in a later stretch; one already in the log is passed.
                while answered < len(calls) and (calls[answered].settled is not None or calls[answered].waits):
                    if calls[answered].settled is not None and not calls[answered].logged:
                        self._answer(context, calls[answered])
                    answered += 1
                if answered == len(calls):
                    return
                context.check()
                with done:
                    while waiting and len(running) < at_once:
                        context.check()  # no tool starts once the run is stopped
                        # A call waits for an earlier call of the round that has not ended when one of the two
                        # changes files where the other works, or one of the two is a command or a git call that does
                        # more than read and the other an OS call: they run one after another, in their order. So it
                        # waits for another agent's call in flight, or one that came first and waits its turn.
                        call = next((one for index, one in enumerate(waiting)
                                     if not _waits_for(one, [*running, *waiting[:index]])
                                     and (holding is None or not _os_call(one) or _turn(holding, token, one, done))),
                                    None)
                        if call is None:
                            break
                        waiting.remove(call)
                        failed = _failed_before(call, calls, tool_context)
                        if failed is not None:
                            if holding is not None:
                                _leave(holding, call, wake=False)
                            call.settled = self._ended(call, ev.ENDED_ERROR, _after_failed(failed), code=BLOCK)
                            continue
                        self._start(context, call, calls, tool_context, done, holding, token)
                        running.append(call)
                    turn = bool(_waiting_turn(holding, token))
                    if (turn or running) and all(call.outcome is None for call in running) and not context.stopping:
                        # Waiting its turn, it looks again as another agent's call ends, and now and then for the
                        # stretch's end (`Held.ending`).
                        done.wait(TURN_SECONDS if turn else None)
        except BaseException:
            for call in calls:
                if call.question is not None:
                    call.question.answer(questions.CANCEL)  # the run stopped: no call goes on waiting for an answer
            raise
        finally:
            self._give_up(running, done)
            if holding is not None:
                _leave(holding, token=token)  # what it left waiting or in flight with no tool holds nobody back

    @staticmethod
    def _give_up(running: list, done: threading.Condition):
        """After a stop or a refused write: tell every call still running to stop, wait for them no longer than
        `STOP_WAIT_SECONDS`, and leave a tool that takes no notice to end by itself."""
        if not running:
            return
        for call in running:
            call.cancel.cancel()
        with done:
            done.wait_for(lambda: all(call.outcome is not None for call in running), STOP_WAIT_SECONDS)
            for call in running:
                if call.outcome is None:
                    log.warning('The tool %s took no notice of its stop; its thread %s is left to end by itself',
                                call.written.name, call.thread.name if call.thread is not None else None)
                elif call.thread is not None:
                    call.thread.join()

    def _start(self, context, call: _Call, calls: list, tool_context: ToolContext, done: threading.Condition,
               holding: Optional[owners.Held] = None, token: object = None):
        """Run the tool of `call`, one of the reply's `calls`, on a thread of its own; or, for a call whose server's
        question was answered, follow the call on (`Question.follow`). Its tool may ask what this agent last saw of a file
        (`_seen`). Where the run has several agents (`holding`), the call leaves the agents' calls in flight as its tool
        ends (`_turn`)."""
        if call.cancel is None:
            call.cancel = Gio.Cancellable()
            context.on_cancel(call.cancel)  # a stop of the run cancels it at once
        # The call's own context: the risk the policy checked, whose host and model the tool must use.
        own = replace(tool_context, risk=call.risk, store_artifact=_storer(context, call.stored),
                      progress=_progress(context, call.written.call_id, getattr(call.tool, 'live_output', False)),
                      call_id=call.written.call_id, whole_lines=call.written.block is not None,
                      answered=dict(call.asked.facts) if call.asked is not None and call.asked.option is not None
                      and call.asked.option in policy.ALLOWING else None,
                      without_results=call.without,
                      ticked=call.asked.ticked if call.asked is not None else (), reply=call.reply,
                      seen=self._seen(context, call, calls),
                      commands=None if call.written.check else tool_context.commands)  # a check is never kept
        following = call.question
        if call.put_in and (following is not None or getattr(call.tool, 'server_id', None) is not None):
            # Room for the lines that say what was put in, after the words of a server's result (`_said_put_in`).
            most = result_bytes(tool_context)
            call.said_put_in = _said_put_in(call.put_in, most)
            own = replace(own, result_bytes=most - len(call.said_put_in.encode('utf-8', 'replace')) - 1)
        call.own = own

        def work():
            began = call.began = call.began or time.monotonic()
            try:
                if following is not None:
                    outcome: Any = following.follow(call.cancel)
                else:
                    outcome = call.tool.run(call.arguments, own, call.cancel)
                _keep_whole(outcome, own, call.cancel)
            except BaseException as exc:
                log.warning('The tool %s raised', call.written.name, exc_info=True)
                outcome = exc
            with done:
                call.outcome = (outcome, time.monotonic() - began)
                done.notify_all()
            if holding is not None:
                _leave(holding, call)  # also for a tool given up on, once it ends by itself
        thread = threading.Thread(target=work, name=f'TureenTool {call.written.name}', daemon=True)
        try:
            thread.start()
        except Exception as exc:  # no thread to be had: the call failed, and nothing is left to join
            log.warning('The tool %s could not be started', call.written.name, exc_info=True)
            call.outcome = (exc, 0.0)
            if holding is not None:
                _leave(holding, call, wake=False)  # under this round's condition
            return
        call.thread = thread

    def _seen(self, context, call: _Call, calls: list) -> Callable[[str], Optional[Look]]:
        """What the agent of `context` last saw of a file, looked up when the tool of `call` asks (`ToolContext.seen`;
        WP-260, WP-440): for a resolved path, what the newest of its calls that keeps a look at it (`types.SAW`) found, in
        the run's log of its earlier replies, or among the calls of this reply (`calls`) that came before this one and have
        ended, but for a `read`: the model wrote this call before it was given that one's result. The reply is told by its
        mark in the log (`round`), since results of it may be there already. For the run's first agent, where the run has
        none, the newest in the session's earlier runs, whose results its model still has before it. None where it never
        looked."""
        owner = owners.of(context)

        def seen(path: str) -> Optional[Look]:
            starts: dict = {}  # this agent's calls: when each was written
            under_way: set = set()  # those of the reply under way
            holds: Optional[str] = None
            at = 0.0

            def look(call_id: str, ours: Any) -> None:
                nonlocal holds, at
                found = saw_in(ours)
                if found is not None and found[0] == path:
                    holds, at = found[1], starts[call_id]
            for row in self._rows(context):
                event = row['event']
                if row['type'] == ev.TOOL_CALL_START and owners.mine(event, owner):
                    starts[event['toolCallId']] = row['at']
                    if _ours(event).get('round') == call.written.round_id:
                        under_way.add(event['toolCallId'])
                elif (row['type'] == ev.TOOL_CALL_RESULT and event['toolCallId'] in starts
                      and event['toolCallId'] not in under_way):
                    look(event['toolCallId'], _ours(event))
            for one in calls:
                if one is call:
                    break
                if one.settled is not None and one.written.call_id in starts and one.written.name != READ_FILE:
                    look(one.written.call_id, one.settled.metadata)
            if holds is None and owner is None:
                before = self.runs.look_before(context.context_id, context.task_id, path)
                if before is not None:
                    holds, at = before
            return None if holds is None else Look(holds, at, frozenset(starts))
        return seen

    def _from_tool(self, context, call: _Call) -> Settled:
        """What a tool's run gave, as the call's ending. The artifact a result names must be one of the session's:
        its handle and its URL go in the result's metadata."""
        outcome, seconds = call.outcome
        name = call.written.name
        if call.question is not None and call.began is not None:
            seconds = time.monotonic() - call.began  # the call's whole time, its questions' waits within one stretch
        if isinstance(outcome, BaseException):
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} failed: {str(outcome) or type(outcome).__name__}',
                               code=RAISED, elapsedSeconds=seconds)
        if not isinstance(outcome, ToolResult):
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} did not return a result.', code=NOT_A_RESULT,
                               elapsedSeconds=seconds)
        wrong = _ill_typed(outcome)
        if wrong is not None:
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} returned a result whose {wrong} is not '
                                                     'what a result holds.', code=NOT_A_RESULT, elapsedSeconds=seconds)
        if not outcome.elapsed_seconds:
            outcome.elapsed_seconds = seconds
        figures: dict = {'elapsedSeconds': outcome.elapsed_seconds}
        if outcome.artifact is not None:
            row = _named(context, outcome.artifact)
            if row is None:
                return self._ended(call, ev.ENDED_ERROR, f'The tool {name} returned a result whose artifact '
                                                         f'{outcome.artifact} is no artifact of this session.',
                                   code=NOT_A_RESULT, elapsedSeconds=seconds)
            figures['artifactUrl'] = artifact_url(row['id'])
        if call.stored:
            figures['artifactUrls'] = list(call.stored)
        for key, value in (('artifact', outcome.artifact), ('host', outcome.host), ('model', outcome.model)):
            if value:
                figures[key] = value
        if outcome.model and call.risk is not None and call.risk.named is not None:
            figures['namedModel'] = clean(call.risk.named)  # the name the call gave its model, the model asked another
        if outcome.cost is not None:
            figures['cost'] = ev.cost(outcome.cost)
        if outcome.usage is not None:
            figures['usage'] = outcome.usage
        if outcome.facts is not None:
            figures['facts'] = outcome.facts
        parts = _small_parts(outcome.content)
        if parts is not None and outcome.summary:
            # A part whose text the summary already holds is not kept twice.
            parts = [part for part in parts if not (part.get('type') == 'text' and isinstance(part.get('text'), str)
                                                    and part['text'] in outcome.summary)] or None
        if parts is not None:
            figures['content'] = parts
        if outcome.error is not None:
            ending = ev.ENDED_CANCELLED if call.cancel.is_cancelled() else ev.ENDED_ERROR
            if outcome.code is not None:
                figures['code'] = outcome.code
            words = str(outcome.error)
            if outcome.arrived and call.said_put_in:
                most = result_bytes(call.own)
                if len(words.encode('utf-8', 'replace')) > most:
                    words = _start_of(words, most - 3) + '…'
                words = f'{words}\n{call.said_put_in}'
            return self._ended(call, ending, words, outcome, **figures)
        words = outcome.summary or ''
        if outcome.structured is not None:
            structured = _compact(outcome.structured)
            size = len(structured.encode('utf-8'))
            if size <= LOG_BYTES:
                figures['structured'] = outcome.structured
            # The structured value is given after the summary unless it alone passes what a model reads; past it, the
            # summary and where the whole is, unless the tool's summary says so itself (`ToolResult.told`). A summary that
            # already is the value (`ToolResult.once`) stands alone.
            if outcome.once:
                pass
            elif size <= result_bytes(call.own):
                words = f'{words}\n{structured}' if words else structured
            elif not (outcome.told and outcome.artifact):
                words = _too_large(words, size, outcome.artifact, call.own, outcome.structured, structured)
        elif not words:
            words = ''.join(part.get('text', '') for part in parts or () if part.get('type') == 'text')
        if outcome.arrived and call.said_put_in:
            words = f'{words}\n{call.said_put_in}' if words else call.said_put_in
        ending = ev.ENDED_CANCELLED if call.cancel.is_cancelled() else ev.ENDED_OK
        return self._ended(call, ending, words, outcome, **figures)

    def _answer(self, context, call: _Call):
        settled = call.settled
        assert settled is not None
        settled.message_id = context.tool_result(settled.call_id, settled.content,
                                                 metadata=ev.tureen_metadata(**settled.metadata))
        call.logged = True
        holding = owners.held(context)
        if holding is not None:
            with holding.lock:
                holding.calls.discard(settled.call_id)
                holding.results += 1
                holding.lock.notify_all()  # an agent waiting on a permit (`permit`)

    # What the run's log says.

    def _rows(self, context) -> list:
        """The run's stored events, which its stretch's context keeps as they are read (`RunContext.log_rows`), so that
        each is read from the store once; from the store itself for a context that keeps none."""
        kept = getattr(context, 'log_rows', None)
        return kept() if kept is not None else self.runs.read_events(context.task_id)

    def _read(self, context) -> _Log:
        """The run's log, read in one pass (`_Log`). A call counts toward `limits.max_tool_calls` when its result
        says what allowed it (`allowedBy`), and a search a model's host made (`hosted`) always; calls the engine made
        itself (`origin: engine`), a permit (`permit`), a wait that came back with nothing it waited for (its facts
        marked `waiting`, `tools.types.only_waited`, WP-257), the agent's plan and its questions (their facts marked
        `plan` or `asked`, `tools.types.uncounted`, WP-265, WP-290), a call that never ran as it waited its turn (`NOT_RUN`,
        WP-260), refused ones, unfit ones and ones not yet settled do not. An answer is an executor's approval interrupt with the resume entry the next
        stretch was given for it, resolved with an option it offered; a raise, its limit interrupt answered so.

        A run of a profile whose limits are its session's (`SESSION_LIMITS`) also counts what the session's other
        runs made and spent, and what was raised in them: the calls, the cost and the raises of the tool calls and
        the budget, never the turns nor the time worked, which are each run's own, nor the answers. A run of a profile whose answers are its
        session's (`SESSION_ANSWERS`) also takes the answers "for this run" given in the session's other runs, before
        its own, as answers given earlier."""
        found = self._fold(self._rows(context))
        if context.profile in SESSION_LIMITS or context.profile in SESSION_ANSWERS:
            runs, _before = self.runs.read_session(context.context_id)
            kept: list = []
            for run in runs:
                if run['id'] == context.task_id:
                    continue
                other = self._fold(run['events'])
                if context.profile in SESSION_ANSWERS:
                    kept += [answer for answer in other.answers if answer.option_id == policy.ALLOW_RUN]
                if context.profile not in SESSION_LIMITS:
                    continue
                found.made += other.made
                found.raised_calls += other.raised_calls
                found.raised_budget += other.raised_budget
                if other.spent is not None:
                    found.spent = (found.spent or 0) + other.spent
            found.answers[:0] = kept
        return found

    @staticmethod
    def _fold(rows) -> _Log:
        """One run's log rows, read in one pass (`_read`). Its counts are the run's, over every agent of it whatever
        its owner (`agent.owner`): the calls made (a wait marked `waiting` is none), the cost, the answers, the limits raised, the failed edits; each
        call keeps its owner (`Written.owner`), for what is one agent's (`resume`)."""
        found = _Log()
        costs = []
        making: dict = {}  # the answers to a call that was to make a plan, by the call: their places among `answers`
        asked: Optional[list] = None
        for row in rows:
            kind, event = row['type'], row['event']
            at, stretch = row.get('at'), row.get('stretch_id')
            if _number(at) and stretch is not None:
                times = found.stretches.setdefault(stretch, [at, at])
                times[0], times[1] = min(times[0], at), max(times[1], at)
            if kind == ev.TOOL_CALL_START and _ours(event).get('origin') != ev.ENGINE:
                ours = _ours(event)
                kept = ours.get('call')
                given = kept.get('id') if isinstance(kept, dict) else None
                mark = ours.get('round')
                block = ours.get('block')
                found.starts[event['toolCallId']] = Written.of(event['toolCallId'], event['toolCallName'],
                                                            row['content'] or '',
                                                            given if isinstance(given, str) and given else None,
                                                            mark if isinstance(mark, str) else None,
                                                            ours.get('filled') is True,
                                                            block if type(block) is int else None,
                                                            ours.get('check') is True,
                                                            ours.get('permit') is True, owners.whose(event))
            elif kind == ev.TOOL_CALL_RESULT:
                ours = _ours(event)
                found.results[event['toolCallId']] = event
                if isinstance(ours.get('unfitRole'), str):
                    found.roles.pop(ours['unfitRole'], None)  # the answer was refused: it is no choice
                started = found.starts.get(event['toolCallId'])
                # A permit is never counted (`permit`), nor a wait that came back with nothing it waited for
                # (`only_waited`, WP-257), nor the agent's plan or its question (`uncounted`, WP-265, WP-290), nor a
                # call that never ran as it waited its turn (`NOT_RUN`, WP-260); a search a model's host made always
                # is (`host_calls`).
                if started is not None and not started.permit and not only_waited(ours) and not uncounted(ours) and \
                        ours.get('code') != NOT_RUN and \
                        (ours.get('allowedBy') or ours.get('confirmed') or ours.get('hosted') is True):
                    found.made += 1
                cost = ours.get('cost')
                if isinstance(cost, dict) and _number(cost.get('amount')):
                    costs.append(cost['amount'])
            elif kind == ev.TEXT_MESSAGE_END or (kind == ev.CUSTOM and event.get('name') == ev.SUMMARY):
                # What a reply of the run's own model cost, where its kind knows it (the agent's loop), and what a
                # summary of its earlier work cost, on its record.
                cost = (_ours(event) if kind == ev.TEXT_MESSAGE_END else event.get('value') or {}).get('cost')
                if isinstance(cost, dict) and _number(cost.get('amount')):
                    costs.append(cost['amount'])
            elif kind == ev.CUSTOM and event.get('name') in (ev.PLAN_ANSWERED, ev.PLANNING_BEGUN):
                # Asked for here and not at the top: Quick Ask loads this module at its start, and nothing of a plan.
                from ..agent import plan_first
                if plan_first.approved_in((event,)):
                    found.plan_approved = True
                elif plan_first.begun(event):
                    found.plan_begun = True
            elif kind == ev.CUSTOM and event.get('name') == ev.SKILLS:
                from ..agent import skill_list  # as `plan_first`
                found.skills = found.skills or skill_list.kept((event,))
            elif kind == ev.RUN_FINISHED:
                outcome = event.get('outcome') or {}
                asked = outcome.get('interrupts') if outcome.get('type') == 'interrupt' else None
            elif kind == ev.RUN_ERROR:
                asked = None
            elif kind == ev.RUN_STARTED:
                entries = {entry.get('interruptId'): entry for entry in event['input'].get('resume') or ()}
                found.latest = []
                for item in asked or ():
                    if _question_of(item):
                        picked = _picked(entries.get(item.get('id')))
                        if picked is not None:
                            found.roles[_ours(item)['role']] = picked[:2]
                        continue
                    option, _message = _chosen(entries.get(item.get('id')), _offered(item))
                    if option is None:
                        continue
                    if _approval_of(item):
                        found.latest.append(_answer_of(option, _ours(item)))
                        if CHANGES_PLAN in _ours(item) and _plan_kept(_ours(item))[1] is None:
                            making[item['toolCallId']] = len(found.answers) + len(found.latest) - 1
                    elif _limit_of(item) and option == LIMIT_RAISE:
                        limit = _ours(item)['limit']
                        amount = limit.get('raise')
                        if _number(amount):
                            if limit.get('key') == policy.MAX_TOOL_CALLS:
                                found.raised_calls += amount
                            elif limit.get('key') == policy.MAX_TURNS:
                                found.raised_turns += amount
                            elif limit.get('key') == policy.MAX_MINUTES:
                                found.raised_minutes += amount
                            elif limit.get('key') == policy.EDIT_FAILURES:
                                path = limit.get('path')
                                if isinstance(path, str):
                                    found.raised_edits[path] = found.raised_edits.get(path, 0) + amount
                            else:
                                found.raised_budget += amount
                found.answers.extend(found.latest)
                asked = None
        found.spent = sum(costs) if costs else None
        for call_id, place in making.items():  # a yes to a call that made a plan is for the plan it made (WP-466)
            found.answers[place] = _made_plan(found.answers[place], found.results.get(call_id))
        return found

    @staticmethod
    def _read_back(written: Written, event: dict) -> Settled:
        """A call settled in an earlier stretch, as its result in the log says."""
        ours = _ours(event)
        content = event.get('content')
        return Settled(written.call_id, written.name, ours.get('ending', ''),
                       content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), dict(ours),
                       message_id=event.get('messageId', ''), model_id=written.model_id, permit=written.permit)

    @staticmethod
    def _result_bytes(context, caller: Optional[Caller]) -> Optional[int]:
        """The most the calling model reads of one result of this round, in bytes: from its context and the run's two
        settings (`agent.context.result_tokens`); for a run with no caller None, which has the fixed figure, but a
        resource's for an outside client's read of one (the request's `resource`, which Tureen's MCP server alone writes)."""
        if caller is None:
            return RESOURCE_BYTES if context.request.get('resource') is True else None
        settings = context.settings or {}
        tokens = contexts.result_tokens(settings.get(RESULT_SHARE), settings.get(MAX_RESULT), caller.context)
        return contexts.RESULT_BYTES_PER_TOKEN * tokens

    def _session(self, context) -> Optional[dict]:
        begins = beginning(context)
        if begins:
            return begins['settings']
        row = self.runs.get_session(context.context_id)
        return row['settings'] if row else None

    @staticmethod
    def _planning(context, found: _Log) -> bool:
        """Whether the run plans first and its plan is not approved yet (`agent.plan_first.planning`), from its log
        (`found`) alone, for every agent of it alike: a fact of each of its calls."""
        return found.plan_begun and not found.plan_approved

    def _commands(self, context, tools: ToolSet) -> Optional[running.Commands]:
        """The run's commands kept running as the agent of `context` reaches them (`ToolContext.commands`, WP-266):
        where its tools have the OS tool `command` on; else None, and a command is ended at its time limit."""
        if presets.COMMAND not in tools.names() or tools.source(presets.COMMAND) != OS:
            return None
        return running.commands(context.task_id, owners.of(context), lambda: self._last_handle(context),
                                running.most_running(context.settings))

    def _skill_scripts(self, context, found: _Log) -> Optional[Callable]:
        """What the paths a command of the agent of `context` names are of the run's skills
        (`ToolContext.skill_scripts`, WP-301): None in a run whose log has no list of them."""
        if found.skills is None:
            return None
        from ..agent import skill_scripts
        return skill_scripts.offered(found.skills, context, self.skills, self.project(context))

    def project(self, context):
        """The project whose skills the run of `context` may read (`project_of`)."""
        return self.project_of(context.request)

    def project_of(self, record: dict):
        """The project whose skills a run of `record` may read (`agent.project_skills.Project`, WP-302), those of a place
        skills are kept in outside a project never among them."""
        from ..agent import project_skills
        return project_skills.Project(record, self.folders, lambda: self.skill_places(None))

    def skill_places(self, folders: Optional[paths.Folders]) -> tuple:
        """The folders skills are kept in, as given and as each ends (`ToolContext.skill_places`), so that one that is a
        link is known by its real path too: the home folder's, the administrator's, the further ones of the setting as it
        is now, and those of each granted folder of the run (`paths.SKILLS` at its top; none with no `folders`). Tureen's library is its own
        folder, whose write is refused before anything is asked."""
        from ..skills import offered
        kept = dict.fromkeys(offered.outside(self.settings, self.skills))
        for path in (os.path.join(grant.path, *parts) for grant in (folders.granted if folders is not None else ())
                     for parts in paths.SKILLS):
            if os.path.isabs(path):
                kept[path] = None
                try:
                    kept[paths.resolve(path)] = None
                except ValueError:  # no path a file system can have
                    pass
        return tuple(kept)

    def _last_handle(self, context) -> int:
        """The highest number of a kept command's handle the run's results name (`running.FACT` in their facts), 0
        for none: where a new daemon goes on numbering them."""
        most = 0
        for row in self._rows(context):
            if row['type'] != ev.TOOL_CALL_RESULT:
                continue
            facts = _ours(row['event']).get('facts')
            found = running.number(facts.get(running.FACT)) if isinstance(facts, dict) else None
            if found is not None:
                most = max(most, found)
        return most

    def review(self, context) -> Any:
        """The review of a task of a project's plan that the run is for (`project_store.Work`), as it was stored (`PlanWorkDatabase.review`), for its sub-agents too; for a
        preview's the one it would be for (`types.beginning`). None for a run that is for none, and for every
        run where the executor was made without `plan_work`, which has no runs of plans; the app's one construction passes it."""
        if getattr(context, 'begins', None) is not None:
            return beginning(context).get('review')
        return self.plan_work.review(context.task_id) if self.plan_work is not None else None

    def run_folders(self, context) -> paths.Folders:
        """The run's folders (`paths.folders_of_run`), by its record, the granted folders as they are now and what the run is for: what
        holds its calls, and what its agent is told of them (`agent.loop.folder_rules`)."""
        return paths.folders_of_run(context.request, self.folders, self.review(context))


__all__ = ['ANSWERED_BY_CLIENT', 'ANSWERED_BY_REQUEST', 'ANSWERED_BY_WINDOW', 'APPROVERS', 'CLIENT_OPTIONS', 'Executor',
           'LIMIT_FINISH', 'LIMIT_RAISE', 'REMEMBER_RUN', 'REMEMBER_SESSION', 'ROLE_QUESTION', 'ROLE_SCHEMA', 'Round',
           'SESSION_ANSWERS', 'Settled', 'Written', 'answerable', 'asks_client', 'asks_roles', 'attachments_named',
           'can_ask', 'lookup', 'recipe_layer', 'spent_by', 'typed', 'works_in_folders']
