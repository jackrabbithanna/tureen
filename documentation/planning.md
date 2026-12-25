# Planning

An agent's run can keep a plan: a short list of the steps of its task, each marked as it goes. You see the plan in the timeline and on the tab's **Plan** page, a later run of the same session carries it on, and the agent may give a sub-agent a plan of its own. With **Plan first** on, a run reads and plans before it changes anything, and goes on only once you approve the plan. While it works, the agent may also ask you a question with options to pick from.

What follows is about the Agents section, described in [Agent runs](agents.md). A recipe's run keeps no plan and asks no question, and a chat has neither.

## The plan

The orchestrator keeps its plan with **Keep a Plan** (`update_plan`). Each call gives the whole list, every step with its text and its status, pending, in progress or completed, and an explanation if the model likes. A plan has at most 50 steps of 500 characters each, and an explanation of at most 1,000. A plan that does not fit is refused, in words the model reads, and the plan stays as it was.

The agent is told to keep one for work of several steps, to mark the steps as it goes and to skip it for a task of one or two. It writes a new plan when the task is new, in place of the old one, and a call with no steps clears the plan.

- **In the timeline** the plan is one row, **Plan**, after your message: how many steps are done, such as **2 of 5 done**, the explanation, and a line for each step with its mark, said to a screen reader as **Done**, **In progress** or **Pending**. The row is drawn again in place as the plan changes. A cleared plan has no row.
- **Never asked about, and not counted.** No setting makes it ask, it does not count toward **Maximum tool calls**, and it runs while a limit is asked about. A **Never Allow** rule and the switch still refuse it. The same plan written again and again is a loop for [Stuck runs](agents.md#stuck-runs), like any call.
- **The switch** is **Plan tool** (**The agent can keep a list of steps and marks them as it works.**), at the head of the tab's **Plan** page. It is on in a new session, and a [saved agent](agents.md#saved-agents) holds it with its tools. A sub-agent has the plan whenever the run has it. A recipe's run never has it, and a recipe cannot name it.
- **Kept through a summary.** When earlier work is [summarised](agents.md#summarising), the agent's newest plan is kept word for word after the summary.

The plan is the session's, not one run's: see [A plan across a session's runs](#a-plan-across-a-sessions-runs).

## The plan document

The orchestrator may also write a plan as a document in Markdown, with **Write a Plan** (`write_plan`): the goal, what it found, the approach and why, what will change, how it will be checked and what is still open. It is told to write one when you ask for a plan, or before large work that needs one, and none for a small task. The steps of **Keep a Plan** are for tracking the work as it goes.

- **One for each session, every version kept.** The orchestrator gives the whole document, or changes one passage of it, and each time a new version is kept, numbered from 1. A document has at most 64 KiB. The newest 50 versions are kept, and the version you approved whatever its age, and all of them are removed with the session.
- **In the timeline** it is one line, with the version's number and the document's title, such as **Plan written, version 2: Tidy the notes**. The text is on the tab's **Plan** page and in the session's [export](chats.md#export). It is kept in Tureen, not as a file in the working folder.
- **A turn made again.** A version written in a turn that was replaced since is kept, but is no longer the session's document: that is the newest version of the turns that stand.
- **Given to later runs.** Each later run of the session is told the document as it begins, approved or not and with steps or without: whole where it fits what the model reads of one result (see [Limits](agents.md#limits)), else by a handle it can read it with. Where the steps are all completed, it is told in one line that the document is there. A summary keeps the document in the same way.
- **Cleared by the orchestrator** when your task is not part of it, as each later run is told to do: the session then has no document until another is written, the timeline says **Plan document cleared**, and the versions before are kept. Where a version of it was approved and **Plan first** is on, the next run plans first again.
- **The switch** is **Plan tool**, for both tools. A sub-agent never writes the document. Like the steps, it is never asked about and not counted toward **Maximum tool calls**, and a **Never Allow** rule on **Write a Plan** refuses it.

## The Plan page

The **Plan** page is the last of the tab's pages, after **Instructions**. A recipe's tab has none. From the top it holds:

1. **The switches:** **Plan tool**, and under it **Plan first** (see [Plan first](#plan-first)).
2. **The approval,** where Plan first is on and this session's plan was approved: **This session’s plan was approved.**, with **Plan Again** (see [Plan Again](#plan-again)).
3. **A line where there is nothing to show:** **No plan yet. The agent writes one for work of several steps.**, or, with the switch off, **The plan is switched off for this session.** A plan that stands is still shown under that line.
4. **The session's plan:** the newest version of [the plan document](#the-plan-document), where there is one, with which version was approved over it (see [The plan's text](#the-plans-text)), and then the steps, drawn as the timeline's row draws them, with **From an earlier run.** over them where the session's newest run did not write them. Under the count, a dim line where the newest run ended with steps left, such as **Ended with 2 of 5 steps done.**, gone again while a run is under way. Under the plan, **Copy Plan**.
5. **Each sub-agent's plan** of the session's newest run, under its name and its state, **Working**, **Waiting for an answer**, **Waiting**, **Ended**, **Failed** or **Stopped**, in the order they were started. A sub-agent with no plan is not listed.

While steps are left, the page's title says how many are done, such as **Plan 2/5**. Nothing on the page is edited but the switches: to change the plan, tell the orchestrator, with **Send Message** while it works or in the next task.

**Copy Plan** puts the plan on the clipboard, the document as it is shown and then the steps, in Markdown, one list item a step with its mark, and says **Copied**. It does not copy the explanation of the steps.

## A plan across a session's runs

A session's plan is its orchestrator's newest plan, in whichever run of the session it was written. Clicking **Run** again in the same tab carries it on:

- **A later run is told the plan once, as it begins,** where the plan has steps not completed: the plan as it last stood, word for word, and how many steps are left, in a note sent with your message. Where the session has [a plan document](#the-plan-document), it follows, or is told alone where there are no steps. The note stays the same for the whole run, so a host that caches reads it from the cache.
- **Not told** are the steps of a plan whose every step is completed, one that was cleared, or any plan where the run does not have **Keep a Plan**, such as with **Plan tool** switched off. A plan with every step completed is still shown on the page until another is written.
- **Until the later run writes its own,** the page shows the earlier plan under **From an earlier run.** Each later run is told the plan as it then stands, also where an earlier run was told the same.
- **A summary keeps the newest plan** of the part it summarises, whichever run wrote it.

A sub-agent's plan is its run's: a sub-agent does not outlive the run that started it. A [saved agent](agents.md#saved-agents) holds no plan, so a new session begins with none.

## Plan first

**Plan first** (`approval.plan_first`, **The agent plans before it changes anything, and you approve the plan.**) makes a session's runs begin by planning. While a run plans it reads what it needs and changes nothing; when the orchestrator answers with its plan, the run asks you to approve it, and only then goes on to do the work.

It is off unless you switch it on:

- **for this session,** under **Plan tool** on the tab's **Plan** page;
- **as a default,** in Preferences, on the **Tools** page under **When to Ask**, or with the key `approval.plan_first` in [the settings file](settings-file.md);
- **in a [saved agent](agents.md#saved-agents),** which holds it among its settings;
- **for one run,** with [`tureen run --plan-first`](command-line.md#run).

An imported agent, or the request a command sends, may switch it on and never off, as their settings may only tighten. A recipe's run keeps no plan, so it never plans first.

**It needs the plan.** A run plans first only where its orchestrator has **Keep a Plan**: with **Plan tool** switched off, or a **Never Allow** rule on **Keep a Plan**, Plan first does nothing.

**Decided as a run begins.** Whether a run plans is decided once, before its first request, and holds for the whole run. **Plan Again** pressed while a run is under way changes the next run, not that one.

### While the run plans

The orchestrator is told, in its instructions while it plans: to read what it needs, files, searches, the web and commands; to change nothing; to write the plan as a document with **Write a Plan**, saying the goal, what it found, the approach and why, what will change, how it will be checked, the risks and what is still open; to track the steps with **Keep a Plan** where that helps; and then to answer that the plan is ready. With a **Never Allow** rule on **Write a Plan**, it is told to write the steps and answer with the plan. Where the run has **Ask a Question**, it is also told to ask only what reading cannot answer. A sub-agent started while the run plans is told to read and change nothing.

Every agent of the run, the orchestrator and each sub-agent, is held the same way:

| While the run plans | What happens |
| --- | --- |
| Reading files, searching, and the web: `read`, `ls`, `find`, `grep`, **Fetch Web Page**, **Search Collection**, the host's web search | Runs, asked about or not as the settings say |
| A git operation that only reads, such as `status`, `diff` or `log` | Runs, as the settings say |
| **Keep a Plan**, **Write a Plan** and **Ask a Question** | Run: they change nothing |
| A model on a free host, such as **Generate Text** or a sub-agent started there | Runs, as the settings say |
| A call that *changes files or data*, or *uses a paid host, which may cost money*: `write`, `edit`, a git operation that changes the repository, **Generate Text**, **Decide** or **Generate Image** on a paid host, a sub-agent started or sent more to do on a paid host | Refused |
| git's `fetch` and `push`, which change the repository's or the remote's references | Refused |
| An outside server's tool that its server does not mark read-only | Refused; one marked read-only runs as its server's trust level says |
| A single plain command that only reads, such as `ls`, `cat` or `wc` | Runs, as it always does |
| Any other command, where commands are [contained](os-agent.md#contained) | Runs in the sandbox with every folder of the run held read-only, asked about or not as **Running commands** and the folder's network say |
| Any other command, where no sandbox can be started ([Ask by Rule](os-agent.md#ask-by-rule)) | Asked about every time, offered **Allow Once** and **No**; refused with nobody to ask |
| A command given input to keep open (`stdin`) | Refused: no command is kept running past its call |

**A refusal, not a question.** A refused call is not asked about: no rule, no `--yes`, no folder's trust level and no earlier answer lets it through. The model reads that the plan is not approved yet, so nothing is changed and no paid call is made, and that it should write the steps and answer with the plan. A model may try a refused call again, a small one more often; each try is refused the same way. A **Never Allow** rule and a switched-off tool still refuse first.

**The orchestrator's own requests are not refused.** The model planning, the orchestrator's or the [planner's](#a-model-for-planning), is asked as in any run, on a paid host too.

**A command does not keep running.** A command that reaches its time limit while the run plans is ended there, as in a run without the `command` tool (see [Commands that keep running](os-agent.md#commands-that-keep-running)).

### Tests while the run plans

A test command, such as `make check`, `npm test` or `pytest`, is a command like any other. Where commands are contained, it runs in the sandbox and reads the project, but cannot change any folder of the run. Its result ends by telling the model that the folders were read-only because the plan is not yet approved. So:

- **A test that only reads runs as it would after the approval,** and what it finds can go into the plan.
- **A test that writes into the project's folders cannot,** such as one that builds first, keeps a cache or a coverage file there, or updates a snapshot. It fails where it cannot write, as it would in a folder you granted **Read Only**. Read such a failure as the folder's, not the code's.
- **A test that writes under `/tmp` runs:** a command in the sandbox has an empty `/tmp` of its own.

Where no sandbox can be started, the test is asked about every time. Allowed, it runs on your computer as any command does there, and can change your files: nothing holds the folders read-only outside the sandbox.

### Approving the plan

When the orchestrator answers while the run plans, the run asks, once every sub-agent has ended, **Approve the plan?** where there is a plan to approve: the orchestrator wrote [the plan document](#the-plan-document), its steps are not all completed, or its answer reads as a plan, with at least 600 characters, a heading or a list. Where it wrote no document, its answer is kept as the document's next version, and the timeline says so: **Plan kept from the answer, version 1: Tidy the notes**. The question is on a card of its own in the timeline, or in the [Activity window](agents.md#the-activity-window) for a command's run started with `--ask-window`. The card names the version it asks about, as in **Approve the plan, version 2?**, and shows the document and the steps under it, where there are any; where a model bound to the role `planner` planned and another model does the work, it says so, **Planned by …. … does the work.** It has a field, **What to change**, and three answers:

| Answer | What happens |
| --- | --- |
| **Approve** | The refusals end, the model is told the plan was approved and to go on with it, and the same run goes on to do the work, each call asked about or not as the settings, rules and trust levels say. The session's plan is approved, in the version the card showed |
| **Send Back With Words** | The words in **What to change** are your message to the run, and it plans on. Sent back with no words, the model is told to ask what to change, or to revise the plan |
| **Stop** | The run is stopped |

A run that answers while it plans with none of these, such as a short question back to you, ends with its answer and no card, and says **Plan first is on and no plan is approved yet: nothing was changed.** The session still plans first, and its next run plans again.

An answer from a window or a terminal that still shows an older version is refused, in words that name both versions, and the question stands for the newest.

The question waits for **Approval wait (seconds)** (`approval.wait_seconds`), as every question of a run does. On a terminal, `tureen run` asks it in its own way: see [On the command line](#on-the-command-line).

### When the plan is not approved

Where the plan cannot be approved, the run ends, completed, with the orchestrator's answer, the plan, as its answer, and says why, under its last reply in the timeline and on the command line. `tureen run` then ends with status 3.

| Why | What the run says |
| --- | --- |
| Nobody could be asked: no window and no terminal, or the question was closed at once with nobody there to be told of it | **The plan was not approved: nobody could be asked.** |
| Nobody answered within **Approval wait (seconds)** | **The plan was not approved in time.** |
| The asker gave up without an answer: the end of input on a terminal, or three answers it did not understand | **The plan was not answered, so it was not approved.** |

The session's plan was not approved, so its next run plans first again.

### The plan's text

The version of [the plan document](#the-plan-document) you approve is the plan's text. It is kept with the session's approval:

- **On the Plan page,** over the steps, under **Approved: version 2** and **Approved on …** with the date and time. The orchestrator may change the document after the approval, and nothing is asked: the page then shows the newest version under **Changed since you approved it (version 2 approved)**, and **Show the Approved Version** puts the approved one in its place, **Show the Newest Version** the newest again.
- **Named to later runs,** which are given the newest version of the document (see [The plan document](#the-plan-document)): the note says whether you approved it, or which version you approved in its place.
- **In place of the one before** when a plan is approved again, after **Plan Again** or with `--plan-first`.

The approval stays in the session's record while later runs change the steps or the document, or clear it. Once the document is cleared, the page shows neither its text nor the approval.

### Plan Again

**The approval is the session's.** Once its plan is approved, the run goes on, and the session's later runs do not plan first: the plan may be changed, or a new one written, with nothing asked. The approval is kept in the session's record; the setting is left as it was, so Plan first stays on, and a session does not come to differ from its saved agent by an approval. No setting, settings file, recipe or imported agent can mark a session approved.

Where Plan first is on and this session's plan was approved, the **Plan** page says **This session’s plan was approved.**, with **Plan Again**. Pressed, the line goes, and the session's next run begins by planning. `tureen run --plan-first` in such a session plans again too.

## A model for planning

The role `planner` names a model that plans in place of the orchestrator's. While a run plans first, the orchestrator's requests go to the model bound to `planner`; from the approval on, the orchestrator's own model goes on, with the same history. So one model can plan and another do the work.

- **Unbound,** as it is to begin with, the orchestrator's model plans, and nothing changes. A run that does not plan first never asks the planner's model.
- **Bound** like any role: in Preferences, on the **Tools** page under **Roles**; for a session, on the tab's **Models** page; in a saved agent, among its roles; and in the settings file. Its row in both places says what the change costs: **Used while a run plans first. At the approval the orchestrator’s model takes over, and the prompt cache and the planner’s reasoning are not carried over.**
- **Held as the orchestrator's model is:** it must be one of the allowed models, and its replies count in the run's cost and toward **Cost budget**. It is not asked about as a paid model, as the orchestrator's own model never is.
- **The orchestrator's model must be there too.** It is checked as the run starts, though the planner's plans: it must be a model the run may use at that point.
- **A sub-agent started while the run plans,** with no model named, runs on the planner's model, and keeps it after the approval.

**What the change of model costs,** at the approval:

- **The prompt cache.** On a host that caches (see [Prompt caching](hosts-and-providers.md#prompt-caching)), the first request to the orchestrator's model reads nothing from the cache: the host works through the whole run so far again, and writes it to the cache for the next request. The planning instructions also leave the system prompt at the approval, so even with one model the first request after it reads the run's messages so far again; the tools and the instructions before them still come from the cache.
- **The planner's reasoning.** Reasoning a model carries between its turns (see [Reasoning carried between turns](hosts-and-providers.md#reasoning-carried-between-turns)) goes back only to the model that made it, so the orchestrator's model goes on from the planner's replies, not from its reasoning. The thinking a reply shows is likewise sent only to the model that wrote it.
- **The context.** A history that fits the planner's context and not the orchestrator's is [summarised](agents.md#summarising) before the next request, as any history that does not fit.

**Where it is said.** The card that asks to approve names both models where they differ, and so does the terminal. The timeline has a note, **Model Changed**, where the orchestrator's model takes over: **The plan was approved. … goes on from here.** `tureen run` and `tureen history show` print the same words. Each reply in the timeline, in `history show` and in an export is shown under the model that wrote it. `tureen run`'s line of tokens and cost names no model: it is the run's, both models together.

## Questions with options

When a choice is yours to make and reading cannot answer it, the orchestrator may ask you with **Ask a Question** (`ask_user`): one to four questions, each with two to four options of a few words and a line on what follows from each, one of them perhaps marked as the one it recommends. The run stops on the question and waits for your answer, which the model reads as the call's result. Whether to ask is the model's to judge: some models ask where others choose for themselves.

- **In the window** the question is a card, **Question**: each question with its options to pick one from, **Recommended** beside the one recommended, and a field, **Or write your own answer**, for words of your own, which are sent in place of an option (**Your words are sent in place of an option.**). **Send** is off until every question has an answer; **Stop Run** stops the run. Once answered, the card says each answer.
- **On a terminal** `tureen run` asks one question at a time, its options numbered and the recommended one marked: a number picks an option, any other line is your own answer, and Enter alone takes the one recommended, or the first where none is. The end of input leaves the questions unanswered. The terminal offers no Stop at this question.
- **With nobody to ask,** no answer within **Approval wait (seconds)**, or the question closed without an answer, the model is told so, told to take the option it recommended for each question, or the first where it recommended none, and to say in its answer that it did. With no terminal and without `--ask-window`, `tureen run` asks nobody.
- **Never asked about, and not counted** toward **Maximum tool calls**. It runs while the run [plans first](#while-the-run-plans): it changes nothing.

**Who has it.** The orchestrator alone, in an agent's run. A sub-agent never has it: it says what it needs in its answer, and the orchestrator may ask you. A recipe's run, a chat and a program that uses [Tureen's MCP server](mcp-server.md) never have it, and `tureen tools call ask_user` ends in words.

**The switch** is **Ask a Question** (**The agent may ask you a question with options to pick from, when a choice is yours to make.**), at the head of the tab's **Asking** page. It is on in a new session, and a saved agent holds it with its tools. A session or a saved agent that kept its own list of tools from before Tureen had it does not gain it: switch it on there.

## Sub-agents' plans

A [sub-agent](agents.md#sub-agents) keeps a plan of its own, with **Keep a Plan**, whenever the run has the plan on. Its plan is shown inside its group in the timeline, after its task, and on the **Plan** page under its name.

- **A plan given as it starts.** **Start a Sub-agent** (`spawn_agent`) may give a sub-agent, with its task, a first plan: `plan`, the texts of its steps in order, every one pending, held to the same bounds as **Keep a Plan**. The sub-agent reads it with its task, and it is shown at once. From then on the plan is the sub-agent's: it marks it and changes it as its work needs. The orchestrator is told to give one where a sub-agent's work has several steps. A plan that does not fit, one given with a recipe, and one in a run with the plan switched off are each the call's error, and no sub-agent is started.
- **The session's document.** The orchestrator may also hand a sub-agent [the plan document](#the-plan-document) as it stands (`plan_document`), which the sub-agent reads with its task and cannot change. With a recipe, with the plan switched off, or where there is no document, that is the call's error, and no sub-agent is started.
- **What the orchestrator reads of it.** **List Sub-agents** (`list_agents`) and **Wait for Sub-agents** (`wait_agent`) give, for each sub-agent with a plan, how many steps are done of how many and the step in progress. Where a sub-agent ends with steps not completed, the orchestrator is given its whole plan: in what **Wait for Sub-agents** gives, or in the note that tells it of the ending. One that finished its plan gives none.
- **Nobody approves a sub-agent's plan,** and a sub-agent has no planner of its own: see [Not built yet](#not-built-yet).

## A run that ends with steps left

Nothing asks a run to go on when its plan has steps not completed: the run ends as it would, and says so. The same sentence, such as **Ended with 2 of 5 steps done.**, is said in four places:

- **In the timeline,** in the note under the last reply of a run that completed, after any other note there; for a run stopped or failed, on its closing row, after how it ended.
- **On the Plan page,** under the plan's count, while the newest run ended so.
- **In `tureen run`'s last lines,** on standard error, after why the run ended; nothing with `--json`.
- **In `tureen history show`,** as the run's last line.

It counts the plan the run wrote, or the session's plan it was given and did not rewrite. Nothing is said of a plan that was finished or cleared. The session's next run is told the steps left, as [A plan across a session's runs](#a-plan-across-a-sessions-runs) says.

## On the command line

- **`tureen run`** prints the plan under **Plan:** as it changes, a step a line with its mark, `[x]` done, `[>]` in progress and `[ ]` pending; a sub-agent's under its name.
- **`tureen run --plan-first`** switches Plan first on for the run, and plans again in a session already approved. The terminal asks **Approve the plan?** with the document and the steps: `y` approves it, `e` sends it back, with a line of words read next (**What to change:**), and `n` stops the run. Enter alone is asked again, so that a stray key neither approves nor stops; the end of input, or three answers not understood, leave it unanswered. With no terminal and without `--ask-window`, the run plans, ends with the plan as its answer and status 3, and says: **--plan-first needs someone to approve the plan: run it on a terminal, or give --ask-window with Tureen open to approve it in the window.**
- **`tureen history show`** prints each agent's plan as it last stood, why a plan was not approved, the note where the orchestrator's model took over, and where a run ended with steps left.
- **`tureen history plan`** prints an agent's session's plan as the Plan page shows it: how many steps are done, **From an earlier run.** where it applies, the explanation, a line a step, the approved text under **Approved on …**, and each sub-agent's plan of the newest run. With `--json`, the plan as Tureen's background service gives it.

The options and statuses of each are in [Command line](command-line.md#run) and its [history](command-line.md#history) section.

## Not built yet

- A form for a program that uses [Tureen's MCP server](mcp-server.md): such a program cannot start an agent's run, so it is never asked to approve a plan or answer a question with options.
- Editing the plan, on the card or on the Plan page: tell the orchestrator what to change.
- Approving a sub-agent's plan.
- A planner for a sub-agent: a sub-agent runs on the model its start names, or, started while the run plans with no model named, on the planner's.
- Adding, renaming or removing a role in the window.
- A file of the plan in the working folder.
- A question with options in a recipe's run.
