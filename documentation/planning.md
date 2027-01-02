# Planning

An agent can write a plan before it works: a document you read, comment on and approve, and beside it, where that helps, a list of steps it marks as it goes. The document has a window of its own, every version of it is kept, and a later run of the session goes on from it. With **Plan first** on, a run reads and plans before it changes anything, and goes on only once you approve the plan. While it works, the agent may also ask you a question with options to pick from.

What follows is about the Agents section, described in [Agent runs](agents.md). A recipe's run keeps no plan and asks no question, and a chat has neither.

## A session's plan and a project's

Tureen keeps two kinds of plan. This page is about the first, the one an agent keeps for its own session.

| | A session's plan | A [project's plan](projects.md#the-projects-plans) |
| --- | --- | --- |
| **Whose it is** | One session's, in a project or in none | The project's: several of its sessions can work on it, at once too |
| **What it has** | A document and a list of steps | A document and tasks, each with its section of the document, its result and the session that works on it |
| **Who writes it** | The session's agent. You comment on it | You, and the project's agents |
| **Who approves it** | You, with [Plan first](#plan-first): the agent waits for that, and then begins the work | You, with **Approve Document Version**, whenever you like: no agent waits for it |
| **What an agent is sent** | The document and the steps that are left, [once](#a-plan-across-a-sessions-runs) | [What its run is for](projects.md#what-the-agent-is-given-of-it): the plan as a whole, or one task with its section |
| **Where you read it** | In the session's tab and its plan window | On the project's page and in a window of its own |
| **When the session is deleted** | It goes too | It stays |

- **A session's plan** is enough for work that one agent does from beginning to end.
- **A project's plan** is for work that takes several sessions, that you want to write or change yourself, or that is to be there when the session is gone.
- **You need not choose beforehand.** [**Make Project Plan**](projects.md#making-a-sessions-plan-the-projects) copies a session's plan to its project.
- **Both can be there.** An agent that does a task of the project's plan may keep the small steps of its own work in the session's.

### Three approvals

There are three ways to say yes around a plan, and none stands in for another:

| What you press | What you say by it | What follows |
| --- | --- | --- |
| **Approve**, where a run [plans first](#approving-the-plan) | This session's agent may begin its work | The agent waited for it, and goes on |
| **Approve Document Version**, in [the window of a project's plan](projects.md#the-window-of-a-project-plan) | This version of the document is right | It is written down, and agents are told of it as their next run begins. None waited for it, and none may do more because of it |
| **Allow Once** or **Allow for This Run**, on a card about a project's plan | This agent may change what the whole project goes by | The change is kept, and no version is approved by it |

**How often the last one asks** is the setting **Project plans**. It is at **Ask Once per Run** to begin with: one yes to a change of a plan covers what the run changes in that plan later, its document and its tasks, and neither another plan nor a diagram. Marking a task never asks. **To see each change before it is kept,** choose **Ask Every Time**, for one session under **Asking** in the tab's side pane, or for all in Preferences, on the **Tools** page under **When to Ask**. What one yes covers is told in full under [Approvals](agents.md#approvals).

## The plan

A session's plan has two parts, each written by the orchestrator with a tool of its own, and either may be there without the other:

- **[The plan document](#the-plan-document)** is the plan itself, in prose, for you to read.
- **[The steps](#the-steps)** are a checklist, for tracking the work as it goes.

What holds for both:

- **The switch** is **Plan tool** (**The agent can keep a list of steps and marks them as it works.**), under **Plan** in the tab's side pane: one switch for the two tools, and for **Draw a Diagram** (`draw_diagram`), which keeps [named diagrams](diagrams.md#named-diagrams). It is on in a new session, and a [saved agent](agents.md#saved-agents) holds it with its tools. A recipe's run never has the plan, and a recipe cannot name it.
- **Never asked about, and not counted.** No setting makes these tools ask, they do not count toward **Maximum tool calls**, and they run while a limit is asked about. A **Never Allow** rule on one of them, and the switch, still refuse it. The same plan written again and again is a loop for [Stuck runs](agents.md#stuck-runs), like any call.
- **You do not edit the plan.** You say what to change: with [comments](#comments) on the document, with **Send Message** while the agent works, or in the next task.

### The plan document

The orchestrator writes the document in Markdown with **Write a Plan** (`write_plan`): the goal, what it found, the approach and why, what will change, how it will be checked and what is still open. It is told to write one when you ask for a plan, or before large work that needs one, and none for a small task. With [Plan first](#plan-first) on, it is told to write one for every task it plans.

- **One for each session, every version kept.** The orchestrator gives the whole document, or changes one passage of it, and each time a new version is kept, numbered from 1. It cannot replace or clear a document it has not read whole, such as a long one of which it was given the beginning, unless it says that it begins a new plan: it is told to read it first. How many, and how long one may be, is under [What is kept](#what-is-kept).
- **Diagrams** in the document, written as Mermaid text, are drawn. When a version is kept, the orchestrator is told which of its new or changed diagrams are faulty, with the line and what is wrong, so that it can mend them in the next version: see [Diagrams in a plan](diagrams.md#diagrams-in-a-plan).
- **Named diagrams.** The document can also show a diagram the agent keeps under a name, with a block whose language is `diagram` and whose one line is the name. In a session of a [project](projects.md) that can be a diagram of the project too, where the session has none of the name. It is drawn at its newest version, and in the version of the plan you approved, as it was when you approved it: see [A named diagram in a plan](diagrams.md#a-named-diagram-in-a-plan).
- **In the timeline** it is one line, with the version's number and the document's title, such as **Plan written, version 2: Tidy the notes**, and **Open**, which opens [the plan window](#the-plan-window) at that version. Where a new plan took the place of one that the orchestrator had not read whole, a second line says so: **A new plan took the place of version 1, which the agent had not read whole.** You can [restore that version](#versions).
- **A turn made again.** A version written in a turn that was replaced since is kept, but is no longer the session's document: that is the newest version of the turns that stand.
- **Cleared by the orchestrator** where you ask it to: the session then has no document until another is written, the timeline says **Plan document cleared**, with a second line where the orchestrator had not read that document whole, and the versions before are kept: the **Plan** panel says so, and [opens them](#the-plan-panel). By default, a later run is told not to clear it otherwise, and what to do with a new task instead: see [A plan across a session's runs](#a-plan-across-a-sessions-runs).
- **Cleared by you,** with **Clear Plan…** in the **Plan** panel, when an old plan is in the way. It asks first. Later runs of the session are then given no document until another is written, as after the orchestrator's own clearing; the steps stay, and so does every version, which **Open Plan** in the panel and **Open** on the timeline's line of a version still show. The timeline has no line for your clearing: the panel says when you cleared it, and the plan window's list of versions has it, as **cleared**. The button is there while the session has a document and none of its runs is at work or waits for an answer: stop the run, or answer it, first.
- **Brought back,** after a clearing or in place of a later version, with **Restore This Version** in [the plan window](#versions).

### The steps

The orchestrator keeps its steps with **Keep a Plan** (`update_plan`). A call gives the whole list, every step with its text and its status, pending, in progress or completed, and an explanation if the model likes; or it marks steps of the list there is by their numbers. A plan has at most 50 steps of 500 characters each, and an explanation of at most 1,000. One that does not fit is refused, in words the model reads, and the steps stay as they were.

The agent is told to keep them for work of several steps, to mark them as it goes and to skip them for a task of one or two. It writes new steps when the task is new, in place of the old ones, and a call with no steps clears them.

**In the timeline** they are one row, **Plan**, after your message: how many steps are done, such as **2 of 5 done**, the explanation, and a line for each step with its mark, said to a screen reader as **Done**, **In progress** or **Pending**. The row is drawn again in place as the steps change. A cleared list has no row.

## The Plan panel

The session's plan is under **Plan**, the first button of an Agents tab's [side pane](agents.md#the-side-pane), beside the run it belongs to. While steps are left, the number under the button says how many are done, such as **2/5**.

In a tab of a [project](projects.md) the panel begins with the plan of that project the session works on: **Works On**, and with a plan chosen **Is Sent** (see [The plan a session works on](projects.md#the-plan-a-session-works-on)). What follows is [the session's own plan](#a-sessions-plan-and-a-projects), which is another thing.

From the top, and under those in a project, the panel holds:

1. **An error,** where a change of **Plan first**, or **Plan Again**, was refused, with why. For **Plan first**, a line under the tab's task says it too, and **Show Plan** at its end opens the panel.
2. **The approval,** where Plan first is on and this session's plan was approved: **This session’s plan was approved.**, with **Plan Again** (see [Plan Again](#plan-again)).
3. **A line where there is nothing to show:** **No plan yet. The agent writes one for work of several steps.**, or, with the switch off, **The plan is switched off for this session.** A plan that stands is still shown under that line.
4. **The steps,** drawn as the timeline's row draws them, with **From an earlier run.** over them where the session's newest run did not write them. Under the count, a dim line where the newest run ended with steps left, such as **Ended with 2 of 5 steps done.**, gone again while a run is under way.
5. **The buttons:** **Copy Plan** puts the document as it is shown and then the steps on the clipboard, in Markdown, one list item a step with its mark, and says **Copied**; it does not copy the explanation of the steps. **Open Plan**, where there is a document, opens [the plan window](#the-plan-window); where the document was cleared, it opens it at the newest version that has a text. **Make Project Plan**, in a session of a project and where there is a document or steps, copies the plan to the project, also while a run is under way (see [Making a session's plan the project's](projects.md#making-a-sessions-plan-the-projects)). **Clear Plan…**, where there is a document and no run is under way, clears it (see [The plan document](#the-plan-document)).
6. **The document:** its newest version, with which version was approved directly over it (see [After the approval](#after-the-approval)). Where the document was cleared, a line in its place says who cleared it, when, and how many versions with a text are kept, such as **You cleared the plan document on 2026-12-28 18:40. 2 earlier versions are kept.**
7. **Diagrams,** the session's [named diagrams](diagrams.md#named-diagrams), each with its newest version and **Open**. The list is there while the session has one, whether or not there is a plan.
8. **Each sub-agent's steps,** of the session's newest run, under its name and its state, **Working**, **Waiting for an answer**, **Waiting**, **Ended**, **Failed** or **Stopped**, in the order they were started. A sub-agent with none is not listed.
9. **The switches:** **Plan tool** and under it **Plan first** (see [Plan first](#plan-first)), then, in a session of a [project](projects.md), **Project Plans**, with which the agent can read and change the plans kept with the project and draw its diagrams, then **Ask a Question** (see [Questions with options](#questions-with-options)). Before a first plan they stand right under the line that says there is none.

You approve a plan, or send it back, on [the card in the timeline](#approving-the-plan) or in [the plan window](#answering-from-the-window), and comment on it in that window.

**The pane opens by itself** at this panel when a session's first plan is written, its document or its steps, in the tab you have in view. It does not where the pane is open already, at whichever panel, where you have closed it in that tab before, where it would lie over the run, or for a plan that was there when you opened the session.

## The plan window

The plan window shows the document at full size, beside the main window, so that you can read it next to the run's timeline. Open it with **Open Plan** in the **Plan** panel or on the card that asks for the plan's approval, with **Compare** on [a card that asks about an answer](#approving-the-plan), or with **Open** on the timeline's line of a version. A tab has one: opened again, the same window comes forward, at the version you opened. It closes with its tab. A session shown in the [Activity window](agents.md#the-activity-window) has a plan window too, which takes no comments. A plan of a project has a window of this kind that belongs to no session: see [The window of a project plan](projects.md#the-window-of-a-project-plan).

- **Beside the document** is a column: **Contents**, the document's headings, each of which brings its part into view; **Steps**, the session's checklist; and your [comments](#comments). In a narrow window the column folds away, and **Toggle Sidebar** shows it.
- **Copy** puts the version shown on the clipboard, in Markdown. **Save as Markdown…** asks where to save it, and writes it exactly as it was written, but for a diagram that the plan shows by its name, which is written in it as Mermaid text. Where the version has a diagram that can be drawn, the button is a menu: **As Written** does that, and **With SVG Images** and **With PNG Images** ask for a folder and write the document there, with each diagram as a picture in a file beside it.
- **Make Project Plan,** in a session of a [project](projects.md), copies the plan to the project, as in the [**Plan** panel](#the-plan-panel): its newest version, whichever is shown. The window of a session in the Activity window does not have it.
- **A version written while you read** moves nothing: a banner says **Version 3 has been written.**, and **Show It** goes to it.
- **A long document** is shown from its beginning at once, and the rest follows in a few seconds. The last headings under **Contents**, your comments, **Previous Change** and **Next Change** are there once all of it is.

### Versions

**Version** lists every version kept, each with what it is, such as **Version 3 (newest, approved)**: **newest**, **approved**, **from the answer** (Tureen kept it from the agent's answer, see [Approving the plan](#approving-the-plan)), **from a replaced turn**, or **cleared**, which shows **The plan was cleared here.** in place of a text. **The answer** stands above them while a question waits about an answer that is [no version yet](#approving-the-plan). It can be compared, copied and saved as a version can, but takes no comments. Approved, it is the newest version, and the window stays where you were; answered otherwise it is gone, and the window shows the newest version.

**Compare with** names another version. The document is then drawn block by block, a block being a heading, a paragraph, a whole list, a table or a block of code, and each that differs is marked in words, **Added**, **Removed** or **Changed**, with a bar at its side. **Before**, under a changed block, unfolds what it was. A diagram is a block too: one that was changed is shown as it is now, and **Before** has the picture of what it was. A line counts them, such as **Compared with version 1: 2 added, 1 changed**, or says **No differences**, and **Previous Change** and **Next Change** go from one to the next. **None** ends the comparing.

**Restore This Version** makes an older version the session's document again. It is there at a version that has a text and is not the document as it stands, also after a clearing. It asks nothing, since nothing is lost: the text is written as a new version, which the window then shows, and the others are kept as [any are](#what-is-kept). The **Plan** panel shows it, and the session's next run is given it. While a run of the session is at work or waits for an answer the button is off, and its tooltip says so. A version from a replaced turn can be restored too, unless every version kept is from one.

### Answering from the window

While the run waits for the plan's approval, a bar at the bottom asks **Approve the plan, version 2?** with the card's three answers: **Stop**, **Send Back With Words…**, which opens a field for the words with **Send Back**, and **Approve**. They do what the card's do (see [Approving the plan](#approving-the-plan)), and are offered at the version the question asks about: at another, the bar says **The question is about version 2.**, with **Show It**. Where the question is about an answer, it asks **Approve the plan?** at **The answer**, and elsewhere says **The question is about the answer.**

### Comments

You can comment on the document, and the agent revises it.

- **On words of it:** select them and choose **Comment**, the button, Ctrl+Alt+M, or the menu of the selection. The words are taken from one part of the document at a time: a stretch of text, one block of code or one cell of a table. A comment keeps at most 600 characters of them, the heading they stand under and the version.
- **On a diagram:** press **Comment** under it. The comment quotes the diagram's source, or the name of a [named diagram](diagrams.md#named-diagrams).
- **On all of it:** **Comment on the Whole Plan**, in the column.

The comments collect under **Comments (2)** in the column, each with **Edit** and **Remove**. One whose words the version shown no longer has stays, and says **Not in version 3.** They are kept with the session's unsent text until you send them, so closing the window, the tab or Tureen loses none. A [project plan](projects.md#comments-on-a-project-plan) takes comments in the same way; they are kept with the plan and go to an agent you choose.

One button sends them all as one message of yours, and says where they go:

| The button | When | What happens |
| --- | --- | --- |
| **Send Back With Comments** | The run waits for the plan's approval | The plan is sent back with them, and the agent plans on. Only at the version the question asks about: where that is [the answer](#versions), which is no version yet, the comments wait, and you send it back with words |
| **Send Comments** | A run is at work | They go to it as **Send Message** does |
| **Put Comments in the Next Message** | No run is under way | They are put into the tab's task, after what is there, and nothing is sent until you choose **Run** |

While a run is starting, stopping or waiting for another answer, the button is off: **They can be sent once the run goes on or has ended.** Comments sent leave the list once the run has taken them. The agent reads each comment under the words it quotes and their heading, and, where it has the plan on, is asked to revise the document to answer them.

## Plan first

**Plan first** (`approval.plan_first`, **The agent plans before it changes anything, and you approve the plan.**) makes a session's runs begin by planning. While a run plans it reads what it needs and changes nothing; when the orchestrator has its plan ready, the run asks you to approve it, and only then goes on to do the work.

It is off unless you switch it on:

- **for this session,** under **Plan tool**, under **Plan** in the tab's side pane;
- **as a default,** in Preferences, on the **Tools** page under **When to Ask**, or with the key `approval.plan_first` in [the settings file](settings-file.md);
- **in a [saved agent](agents.md#saved-agents),** which holds it among its settings;
- **for one run,** with [`tureen run --plan-first`](command-line.md#run).

An imported agent, or the request a command sends, may switch it on and never off, as their settings may only tighten. A recipe's run keeps no plan, so it never plans first.

**It needs the steps' tool.** A run plans first only where its orchestrator has **Keep a Plan**: with **Plan tool** switched off, or a **Never Allow** rule on **Keep a Plan**, Plan first does nothing.

**Decided as a run begins.** Whether a run plans is decided once, before its first request, and holds for the whole run. **Plan Again** pressed while a run is under way changes the next run, not that one.

### While the run plans

By default, the orchestrator is told, in its instructions while it plans: to read what it needs, files, searches, the web and commands; to change nothing; to write the plan as a document with **Write a Plan**, saying the goal, what it found, the approach and why, what will change, how it will be checked, the risks and what is still open; to track the steps with **Keep a Plan** where that helps; and then to answer that the plan is ready. With a **Never Allow** rule on **Write a Plan**, it is told to write the steps and answer with the plan. You can change these words with the setting `agent.planning_instructions` (see [Four more instructions](agents.md#four-more-instructions)); yours are then sent with such a rule too, and what a planning run may do stays the same. Where the run has **Ask a Question**, it is also told to ask only what reading cannot answer. A sub-agent started while the run plans is told to read and change nothing.

Every agent of the run, the orchestrator and each sub-agent, is held the same way:

| While the run plans | What happens |
| --- | --- |
| Reading files, searching, and the web: `read`, `ls`, `find`, `grep`, **Fetch Web Page**, **Search Collection**, the host's web search | Runs, asked about or not as the settings say |
| A git operation that only reads, such as `status`, `diff` or `log` | Runs, as the settings say |
| **Keep a Plan**, **Write a Plan**, **Draw a Diagram** and **Ask a Question** | Run: they change nothing |
| **Write Project Plan**, **Update Project Tasks** and **Draw Project Diagram**, in a session of a [project](projects.md) | Run, asked about as **Project plans** says |
| A model on a free host, such as **Generate Text** or a sub-agent started there | Runs, as the settings say |
| A call that *changes files or data*, or *uses a paid host, which may cost money*: `write`, `edit`, a git operation that changes the repository, **Generate Text**, **Decide** or **Generate Image** on a paid host, a sub-agent started or sent more to do on a paid host | Refused |
| git's `fetch` and `push`, which change the repository's or the remote's references | Refused |
| An outside server's tool that its server does not mark read-only | Refused; one marked read-only runs as its server's trust level says |
| A single plain command that only reads, such as `ls`, `cat` or `wc` | Runs, as it always does |
| Any other command, where commands are [contained](os-agent.md#contained) | Runs in the sandbox with every folder of the run held read-only, asked about or not as **Running commands** and the folder's network say |
| Any other command, where no sandbox can be started ([Ask by Rule](os-agent.md#ask-by-rule)) | Asked about every time, offered **Allow Once** and **No**; refused with nobody to ask |
| A command given input to keep open (`stdin`) | Refused: no command is kept running past its call |

**A refusal, not a question.** A refused call is not asked about: no rule, no `--yes`, no folder's trust level and no earlier answer lets it through. The model reads that the plan is not approved yet, so nothing is changed and no paid call is made, and what to do instead. The orchestrator reads that it should write the plan with `write_plan`, answer that the plan is ready, and not say that anything was changed; a sub-agent, or an orchestrator that a **Never Allow** rule keeps from `write_plan`, reads that it should write the steps and answer with the plan. A model may try a refused call again, a small one more often; each try is refused the same way. A **Never Allow** rule and a switched-off tool still refuse first.

**The orchestrator's own requests are not refused.** The model planning, the orchestrator's or the [planner's](#a-model-for-planning), is asked as in any run, on a paid host too.

**A command does not keep running.** A command that reaches its time limit while the run plans is ended there, as in a run without the `command` tool (see [Commands that keep running](os-agent.md#commands-that-keep-running)).

### Tests while the run plans

A test command, such as `make check`, `npm test` or `pytest`, is a command like any other. Where commands are contained, it runs in the sandbox and reads the project, but cannot change any folder of the run. Its result ends by telling the model that the folders were read-only because the plan is not yet approved. So:

- **A test that only reads runs as it would after the approval,** and what it finds can go into the plan.
- **A test that writes into the project's folders cannot,** such as one that builds first, keeps a cache or a coverage file there, or updates a snapshot. It fails where it cannot write, as it would in a folder you granted **Read Only**. Read such a failure as the folder's, not the code's.
- **A test that writes under `/tmp` runs:** a command in the sandbox has an empty `/tmp` of its own.

Where no sandbox can be started, the test is asked about every time. Allowed, it runs on your computer as any command does there, and can change your files: nothing holds the folders read-only outside the sandbox.

### Approving the plan

When the orchestrator answers while the run plans, and every sub-agent has ended, the run asks you to approve the plan where there is one:

- the orchestrator wrote [the plan document](#the-plan-document) while it planned; no steps are needed;
- or its steps are not all completed;
- or its answer reads as a plan: it has at least 600 characters, a heading or a list.

Where it wrote no document, its answer is kept as the document's next version, and the timeline says so: **Plan kept from the answer, version 1: Tidy the notes**. Where the session has a document that the orchestrator has not read whole, the answer takes its place only once you approve it: until then, and whatever else you answer, the document stays. The card says so, **This takes the place of version 3, of which the agent saw a part.**, shows the whole answer, and has **Compare**, which opens the answer in [the plan window](#the-plan-window) beside that version, with what is added and removed.

**A short answer that is no plan,** such as a question back to you, brings no card: the run ends with that answer and says **Plan first is on and no plan is approved yet: nothing was changed.** The session still plans first, and its next run plans again.

The question is on a card of its own in the timeline, or in the [Activity window](agents.md#the-activity-window) for a command's run started with `--ask-window`. The card names the version it asks about, as in **Approve the plan, version 2?**, or says **Approve the plan?** where there are steps and no document, or where it asks about an answer that is no version yet. It shows the document, with **Open Plan** to read it in [its window](#the-plan-window), and the steps under it, where there are any; where a model bound to the role `planner` planned and another model does the work, it says so, **Planned by …. … does the work.** It has a field, **What to change**, and three answers:

| Answer | What happens |
| --- | --- |
| **Approve** | The refusals end, the model is told the plan was approved and to go on with it, and the same run goes on to do the work, each call asked about or not as the settings, rules and trust levels say. The session's plan is approved, in the version the card showed |
| **Send Back With Words** | The words in **What to change** are your message to the run, and it plans on. Sent back with no words, the model is told to ask what to change, or to revise the plan |
| **Stop** | The run is stopped |

You can also answer in [the plan window](#answering-from-the-window), and send the plan back with [comments](#comments) there.

An answer from a window or a terminal that still shows an older version is refused, in words that name both versions, and the question stands for the newest.

The question waits for **Approval wait (seconds)** (`approval.wait_seconds`), as every question of a run does. On a terminal, `tureen run` asks it in its own way: see [On the command line](#on-the-command-line).

### When the plan is not approved

Where the plan cannot be approved, the run ends, completed, with the orchestrator's last answer, and says why, under its last reply in the timeline and on the command line. The plan is in the document, which stays the session's, or, where the session has an older document that the orchestrator had not read whole, in the answer alone. `tureen run` prints the document before the answer, but not such an older one, and ends with status 3.

| Why | What the run says |
| --- | --- |
| Nobody could be asked: no window and no terminal, or the question was closed at once with nobody there to be told of it | **The plan was not approved: nobody could be asked.** |
| Nobody answered within **Approval wait (seconds)** | **The plan was not approved in time.** |
| The asker gave up without an answer: the end of input on a terminal, or three answers it did not understand | **The plan was not answered, so it was not approved.** |

The session's plan was not approved, so its next run plans first again.

### After the approval

The approval is kept with the session, with its date and the version you approved.

- **The agent may revise the document,** and nothing is asked. The **Plan** panel then shows the newest version under **Changed since you approved it (version 2 approved)**, and **Show the Approved Version** puts the approved one in its place, **Show the Newest Version** the newest again. To see what changed, [compare the two](#versions) in the plan window.
- **Unchanged,** the document stands under **Approved: version 2**. Over the approved text the panel says when: **Approved on …**, with the date and time.
- **Later runs are told of it:** the note that gives them the document says whether you approved that version, or which one in its place.
- **Approved again,** after **Plan Again** or with **Plan first** on after a clearing, the new approval takes the place of the one before.
- **Once the document is cleared,** its approval no longer stands: the panel shows neither, and with **Plan first** on the next run plans first again. Once you [restore a version](#versions), the approval stands again, for the version you gave it to: the restored one has a number of its own, so the panel says **Changed since you approved it**, even where the text is the one you approved.

### Plan Again

**The approval is the session's,** and says nothing of a project's plan (see [Three approvals](#three-approvals)). Once its plan is approved, the run goes on, and the session's later runs do not plan first: the plan may be changed, or a new one written, with nothing asked. The setting is left as it was, so Plan first stays on, and a session does not come to differ from its saved agent by an approval. No setting, settings file, recipe or imported agent can mark a session approved.

Where Plan first is on and this session's plan was approved, the **Plan** panel says **This session’s plan was approved.**, with **Plan Again**. Pressed, the line goes, and the session's next run begins by planning.

## A plan across a session's runs

The plan is the session's, not one run's: **Run** again in the same tab carries it on. A run whose orchestrator has the plan on is given it once, as it begins, in a note sent with your message:

- **The steps,** where some are not completed: as they last stood, word for word, and how many are left.
- **The document,** its newest version, approved or not and with steps or without. Its text is sent once: where it still stands in the conversation, as the orchestrator wrote it or was given it, one line says so. It is given in full where it does not, as after **Restore This Version**, and once more after six changed passages.
- **A long document,** of more than the model reads of one result (see [Limits](agents.md#limits)), is given by its beginning and a list of its sections, each of which the orchestrator can read by its heading. That is sent once too.
- **One line,** with the document's title and its handle, where the steps are all completed, since the work it planned is then done. A document written in a run after the one that completed them is given as any other.
- **What to do with the document,** by your task. The words are the default of the setting `agent.later_task_instructions`, which you can change (see [Four more instructions](agents.md#four-more-instructions)). By default it is told to clear the document only where you ask for that, and:
  - **Part of the plan:** carry on with it.
  - **An addition to what the plan describes:** do the work, keeping steps where it has three or more, and once it is done add a short section on it to the document. The **Plan** panel then shows a new version, under **Changed since you approved it** where you had approved one.
  - **A change to what the plan decided, or large work of another kind:** write a new plan document. The versions before are kept.

A model may leave some of this undone. Ask for it in your next message, such as to add the work to the plan.

**Where not all of it is given.** A document may be longer than the model reads of one result, or its context may have no room for the whole. A line in the timeline then says so: **The plan is too long to be given to this model whole. The agent was given a part of it.** Where the context has no room for even a part, or none for the steps, the line says that the agent was given none of them. The orchestrator is told the same, and how to read what it was not given, and it replaces none of that before it has read it. `tureen run` prints the line too.

The note stays the same for the whole run, so a host that caches reads it from the cache. Steps that are all completed, or were cleared, are not given, but are still shown in the panel until others are written. Until the later run writes its own, the panel shows the earlier steps under **From an earlier run.**

**A compact keeps the plan.** When earlier work is [compacted](agents.md#compact), the newest steps are kept word for word after the summary, and so is the newest document, whichever run wrote them, where the compact takes its text out of the conversation. One that is too long is kept as a later run is given it, and the line of the compact says what had no room. A document cleared since, by the orchestrator or by you, is no longer sent with the summary.

A sub-agent's steps are its run's: a sub-agent does not outlive the run that started it. A [saved agent](agents.md#saved-agents) holds no plan, so a new session begins with none.

## Sub-agents' plans

A [sub-agent](agents.md#sub-agents) keeps steps of its own, with **Keep a Plan**, whenever the run has the plan on. They are shown inside its group in the timeline, after its task, and in the **Plan** panel under its name. It never writes the document: a change it wants, it says in its answer. It can draw [named diagrams](diagrams.md#named-diagrams), which are the session's.

- **The session's document.** The orchestrator may hand a sub-agent [the plan document](#the-plan-document) as **Start a Sub-agent** (`spawn_agent`) starts it (`plan_document`). The sub-agent reads it with its task, as it stood then, and cannot change it. With a heading (`plan_section`) it is handed that section and the list of the others, in place of the whole.
- **Steps given as it starts.** The same call may give it its first steps: `plan`, their texts in order, every one pending, held to the same bounds as **Keep a Plan**. From then on they are the sub-agent's: it marks them and changes them as its work needs. The orchestrator is told to give them where a sub-agent's work has several steps.
- **What is refused.** Steps that do not fit, a document where the session has none, a section the document does not have, and either of them with a recipe or in a run with the plan switched off are the call's error, and no sub-agent is started.
- **What the orchestrator reads of it.** **List Sub-agents** (`list_agents`) and **Wait for Sub-agents** (`wait_agent`) give, for each sub-agent with steps, how many are done of how many and the one in progress. Where a sub-agent ends with steps not completed, the orchestrator is given them all: in what **Wait for Sub-agents** gives, or in the note that tells it of the ending. One that finished its steps gives none.
- **Nobody approves a sub-agent's plan,** and a sub-agent has no planner of its own: see [Not built yet](#not-built-yet).

## A model for planning

The role `planner` names a model that plans in place of the orchestrator's. While a run plans first, the orchestrator's requests go to the model bound to `planner`; from the approval on, the orchestrator's own model goes on, with the same history. So one model can plan and another do the work.

- **Unbound,** as it is to begin with, the orchestrator's model plans, and nothing changes. A run that does not plan first never asks the planner's model.
- **Bound** like any role: in Preferences, on the **Tools** page under **Roles**; for a session, under **Models** in the tab's side pane; in a saved agent, among its roles; and in the settings file. Its row in both places says what the change costs: **Used while a run plans first. At the approval the orchestrator’s model takes over, and the prompt cache and the planner’s reasoning are not carried over.**
- **Held as the orchestrator's model is:** it must be one of the allowed models, and its replies count in the run's cost and toward **Cost budget**. It is not asked about as a paid model, as the orchestrator's own model never is.
- **The orchestrator's model must be there too.** It is checked as the run starts, though the planner's plans: it must be a model the run may use at that point.
- **A sub-agent started while the run plans,** with no model named, runs on the planner's model, and keeps it after the approval.

**What the change of model costs,** at the approval:

- **The prompt cache.** On a host that caches (see [Prompt caching](hosts-and-providers.md#prompt-caching)), the first request to the orchestrator's model reads nothing from the cache: the host works through the whole run so far again, and writes it to the cache for the next request. The planning instructions also leave the system prompt at the approval, so even with one model the first request after it reads the run's messages so far again; the tools and the instructions before them still come from the cache.
- **The planner's reasoning.** Reasoning a model carries between its turns (see [Reasoning carried between turns](hosts-and-providers.md#reasoning-carried-between-turns)) goes back only to the model that made it, so the orchestrator's model goes on from the planner's replies, not from its reasoning. The thinking a reply shows is likewise sent only to the model that wrote it.
- **The context.** A history that fits the planner's context and not the orchestrator's is [compacted](agents.md#compact) before the next request, as any history that does not fit.

**Where it is said.** The card that asks to approve names both models where they differ, and so does the terminal. The timeline has a note, **Model Changed**, where the orchestrator's model takes over: **The plan was approved. … goes on from here.** `tureen run` and `tureen history show` print the same words. Each reply in the timeline, in `history show` and in an export is shown under the model that wrote it. `tureen run`'s line of tokens and cost names no model: it is the run's, both models together.

## Questions with options

When a choice is yours to make and reading cannot answer it, the orchestrator may ask you with **Ask a Question** (`ask_user`): one to four questions, each with two to four options of a few words and a line on what follows from each, one of them perhaps marked as the one it recommends. The run stops on the question and waits for your answer, which the model reads as the call's result. Whether to ask is the model's to judge: some models ask where others choose for themselves.

- **In the window** the question is a card, **Question**: each question with its options to pick one from, **Recommended** beside the one recommended, and a field, **Or write your own answer**, for words of your own, which are sent in place of an option (**Your words are sent in place of an option.**). **Send** is off until every question has an answer; **Stop Run** stops the run. Once answered, the card says each answer.
- **On a terminal** `tureen run` asks one question at a time, its options numbered and the recommended one marked: a number picks an option, any other line is your own answer, and Enter alone takes the one recommended, or the first where none is. The end of input leaves the questions unanswered. The terminal offers no Stop at this question.
- **With nobody to ask,** no answer within **Approval wait (seconds)**, or the question closed without an answer, the model is told so, told to take the option it recommended for each question, or the first where it recommended none, and to say in its answer that it did. With no terminal and without `--ask-window`, `tureen run` asks nobody.
- **Never asked about, and not counted** toward **Maximum tool calls**. It runs while the run [plans first](#while-the-run-plans): it changes nothing.

**Who has it.** The orchestrator alone, in an agent's run. A sub-agent never has it: it says what it needs in its answer, and the orchestrator may ask you. A recipe's run, a chat and a program that uses [Tureen's MCP server](mcp-server.md) never have it, and `tureen tools call ask_user` ends in words. An agent such a program started has it as in your own runs, and asks you.

**The switch** is **Ask a Question** (**The agent may ask you a question with options to pick from, when a choice is yours to make.**), under **Plan** in the tab's side pane, after **Plan tool** and **Plan first**. It is on in a new session, and a saved agent holds it with its tools. A session or a saved agent that kept its own list of tools from before Tureen had it does not gain it: switch it on there.

## A run that ends with steps left

Nothing asks a run to go on when its plan has steps not completed: the run ends as it would, and says so. The same sentence, such as **Ended with 2 of 5 steps done.**, is said in four places:

- **In the timeline,** in the note under the last reply of a run that completed, after any other note there; for a run stopped or failed, on its closing row, after how it ended.
- **In the Plan panel,** under the plan's count, while the newest run ended so.
- **In `tureen run`'s last lines,** on standard error, after why the run ended; nothing with `--json`.
- **In `tureen history show`,** as the run's last line.

It counts the plan the run wrote, or the session's plan it was given and did not rewrite. Nothing is said of a plan that was finished or cleared. The session's next run is told the steps left, as [A plan across a session's runs](#a-plan-across-a-sessions-runs) says.

## On the command line

- **`tureen run`** says a version of the document as it is written, **Plan written, version 1: Tidy the notes**, with the timeline's second line where there is one, and prints the steps under **Plan:** as they change, a step a line with its mark, `[x]` done, `[>]` in progress and `[ ]` pending; a sub-agent's under its name. A named diagram is one line, **Diagram drawn, version 1: How a report is made**.
- **`tureen run --plan-first`** switches Plan first on for the run. The terminal asks **Approve the plan?** with the document and the steps, or, for an answer that would take the place of a document the orchestrator had not read whole, with the answer and that version's number: `y` approves it, `e` sends it back, with a line of words read next (**What to change:**), and `n` stops the run. Enter alone is asked again, so that a stray key neither approves nor stops; the end of input, or three answers not understood, leave it unanswered.
- **With no terminal** and without `--ask-window`, such a run plans and ends with status 3. It prints the document on standard output, under **Plan document, version 1**, and then its answer, and says: **--plan-first needs someone to approve the plan: run it on a terminal, or give --ask-window with Tureen open to approve it in the window.** A run whose plan was not answered, or not in time, prints the same.
- **`tureen history plan`** prints the plan of an agent's session: the document, under its version and when it was approved, then the steps, then each sub-agent's of the newest run. `--versions` lists the versions kept, and `--version 2` prints that one in the document's place.
- **`tureen history show`** prints each agent's steps as they last stood, why a plan was not approved, the note where the orchestrator's model took over, and where a run ended with steps left.

The options and statuses of each are in [Command line](command-line.md#run) and its [history](command-line.md#history) section.

## What is kept

- **A document has at most 256 KiB.** A longer one is refused, in words the model reads; an answer kept as the document is cut there.
- **The newest 50 versions are kept,** those of replaced turns and clearings counted among them, and the version you approved whatever its age. A number is never used again.
- **In Tureen, not in the working folder.** No file of the plan is made. To have one, use **Save as Markdown…** in the plan window.
- **Removed with the session.**
- **In an export.** A session's [export](chats.md#export) holds the document's newest version, and none where it was cleared.

## Not built yet

- A form for a program that uses [Tureen's MCP server](mcp-server.md): where it starts [an agent you allowed](mcp-server.md#starting-an-agent), a plan to approve and a question with options are asked in Tureen's window, never of the program.
- Editing a session's plan yourself: comment on it, tell the orchestrator what to change, or [make it the project's](projects.md#making-a-sessions-plan-the-projects), which you can write.
- Approving a sub-agent's plan.
- A planner for a sub-agent: a sub-agent runs on the model its start names, or, started while the run plans with no model named, on the planner's.
- Adding, renaming or removing a role in the window.
- A file of the plan in the working folder, kept as the plan changes. **Save as Markdown…** writes one once.
- A question with options in a recipe's run.
