# Agent runs

The **Agents** section gives a model a task to work on with Tureen's own tools, and with the tools of [outside MCP servers](mcp-client.md) you choose. The model, called the *orchestrator*, works in turns: it calls tools, reads their results and carries on until it answers, is stopped or reaches a limit. Each call is checked by the same approval settings and rules as a chat's tool calls, and the ones that must be asked about wait for your answer.

A finished run can be saved as a [recipe](recipes.md) and run again with other values. The same runs can be started from a terminal or a script with [`tureen run`](command-line.md#run).

There is one kind of agent. Given a working folder, its run also works on your files, in folders you grant it: it reads, writes and edits files, runs commands and uses git, as its own page, [Files, commands and git](os-agent.md), describes. Without one, it has Tureen's other tools. What a tab is set to, its model, instructions, tools and limits, can be kept under a name and chosen again: see [Saved agents](#saved-agents).

## Tools

An agent's run can use Tureen's own tools:

| Tool | Name | What it does |
| --- | --- | --- |
| **List Models** | `list_models` | Lists the models the run may use, of one kind, or the knowledge collections |
| **Generate Text** | `generate_text` | Asks another model for text, optionally as JSON that fits a schema |
| **Decide** | `decide` | Asks a decision model questions about a text or an image |
| **Generate Image** | `generate_image` | Makes images with an image model |
| **View Image** | `view_image` | Shows the orchestrator an image |
| **Read Stored Result** | `read_result` | Reads a result kept under a handle, a page at a time, or one part of it |
| **Search Collection** | `search_collection` | Finds passages in a [knowledge collection](knowledge.md) |
| **Read Document** | `read_document` | Reads a document of a knowledge collection, a page at a time, or lists a collection's documents |
| **Create Collection** | `create_collection` | Makes an empty knowledge collection |
| **Add to Collection** | `add_to_collection` | Keeps a text in a knowledge collection: the agent's own, a stored result such as a fetched page, or a text file or PDF |
| **Send Notification** | `notify` | Sends you a desktop notification in the middle of the work |
| **Save Note** | `remember` | Keeps a short note for later sessions, or gives one new words |
| **Find Notes** | `recall` | Finds the notes kept from earlier sessions, by their words |
| **Forget Note** | `forget` | Deletes a note |
| **Fetch Web Page** | `fetch_url` | Reads a web page |
| **Read Resource** | `read_resource` | Lists and opens what an outside MCP server offers to read, for the servers you switched this on for |
| **Web search by the host** | `web_search` | Lets the model's host search the web as the model answers, on ChatGPT, OpenAI, Anthropic and Google Gemini hosts |

- **List Models** takes the kind, chat unless the call names decision, image or collections; `host`, one host's models, by its name; `query`, words each of which must be in a model's name, whatever their case; and `limit`, the first so many, at most 500. Its answer is grouped by host, with how many of each host's models met the call, and each model with the roles bound to it and what it takes, for a chat model also the levels of [Thinking](#thinking) it offers, where Tureen holds what its host says of it. Where they are too many to fit what the model reads of one result (see [Limits](#limits)), it lists as many as fit where the call gives `limit`; where it gives none, each host's count and the models bound to roles instead. Either way it says how to narrow it: give `host`, or `query` with a word of the name. Collections are listed the same way, by `query` and `limit`, with no host; in a session of a [project](#in-a-project), the project's own come first and are marked.
- **Read Document** does not ask, as **Search Collection** does not, unless you set reading to ask. A passage a search found names its document and its place in it, so the agent can open the document there and read on. It reads documents that are in a collection, any of yours. A saved agent, or a session, that keeps a list of tools from before Tureen had it does not gain it by itself: switch it on there.
- **Read Resource** is offered to a run only while a server has **Resources and Prompts** on, though **Tools** in the tab's [side pane](#the-side-pane) always lists it. It asks as a read-only tool of that server would: at **Ask Every Time** about every list and every reading, at the other two trust levels about none. See [Resources and prompts](mcp-client.md#resources-and-prompts).
- **Create Collection** and **Add to Collection** ask you every time, whatever **Writing files** in Preferences or a rule says, because a text saved once is found by later searches in other sessions, long after the run. **Allow for This Run** covers more texts into the same collection; a new collection, and a file outside the run's folders or one that may hold secrets, are asked about one at a time. If preparing a text for searching fails, or you stop the run, the text is taken out again; nothing already in the library is ever replaced, renamed or removed. A saved document's page in the Knowledge Library says where the text came from, and **Open Session** opens the session it was saved in.
- **Send Notification** is for “Tell me when the tests pass, then carry on.” It does not ask, and it counts toward **Maximum tool calls**. Its title is the agent's name and the agent's own words for it, or **Message from** and the name; a tab with no saved agent goes by its session's title. **Open** shows the session, and the message stays in the session too, in the call's card. At most one is sent in 30 seconds and ten in a run, and none while you have the session in view; the agent is told which, and goes on. It learns whether the notification was sent, never whether you read it. Only the agent you started has it: no sub-agent, no chat, and no agent an outside client started. Switch it off for every agent with **An agent sends a message** (see [Notifications](#notifications)).
- **Save Note** and **Forget Note** ask you every time; **Find Notes** does not. See [Memory](#memory).
- **Read Stored Result** reads what a tool kept under a handle: a page at a time from a character, or one part of a kept JSON by a path such as `hits[3]`. A result too large for the model to read whole is kept so, and its note tells the model how to read on. An image is looked at with **View Image**. It is on in a new session, and a sub-agent has it where the orchestrator does. A session that kept its own list of tools, or a saved agent whose tools differ from a new tab's, from before Tureen had it, does not gain it by itself: it is off there until you switch it on, under **Tools** in the tab's side pane. While it is off, a note tells the model to put a kept result into a later call's text, as `{{text#1}}`.

It can also use the tools of outside MCP servers you added in Preferences, chosen for each session: see [Outside MCP servers](mcp-client.md). Their calls are asked about by each server's trust level. A run with a working folder also has the tools that list, search, read, write and edit files, run commands and use git, in the folders you grant it: see [Files, commands and git](os-agent.md). What a tool makes, such as a text or an image, is kept under a handle like `text#1` or `image#2`, which later calls can use.

An agent's run also has tools of its own, which work on the run itself rather than on anything outside it: **Keep a Plan** (`update_plan`), with which the orchestrator keeps a list of its steps (see [The plan](planning.md#the-plan)), **Write a Plan** (`write_plan`), with which it writes the plan you read and approve, as a document (see [The plan document](planning.md#the-plan-document)), **Draw a Diagram** (`draw_diagram`), with which it draws a diagram under a name and revises it, each version kept (see [Named diagrams](diagrams.md#named-diagrams)), **Ask a Question** (`ask_user`), with which the orchestrator asks you to choose (see [Questions with options](planning.md#questions-with-options)), **Create a Skill** (`create_skill`), with which the orchestrator writes a skill for Tureen's library once you have read it and said yes (see [A skill the agent writes](skills.md#a-skill-the-agent-writes)), and five tools that start other agents of the run and work with them (see [Sub-agents](#sub-agents)). They are switches of their own, the plan's, for these three tools, and the question's under **Plan** in the tab's side pane, the skill's (**Create skills**) under **Tools** there and the five under **Sub-agents**, and are never offered in a chat, to a recipe's run, or to a program that uses [Tureen's MCP server](mcp-server.md). A run that is offered skills also has the tools that load and read them, which have no switch: see [How a run uses a skill](skills.md#how-a-run-uses-a-skill).

### Web search by the host

**Web search by the host** lets the orchestrator’s host run searches as the model answers. Eligible models on ChatGPT, OpenAI, Anthropic and Google Gemini can search (on OpenAI, every chat model but `gpt-4.1-nano`). It is on in a new session, and for a [saved agent](#saved-agents) that names no tools; **Small Model** does not have it. Its switch is under **Tools** in the tab's side pane. With a host that cannot search, nothing of it is sent and nothing is asked. A [recipe](recipes.md) has it only where it names it, `web_search`, like any tool, and it is used only where the session has it on.

On a [ChatGPT plan](hosts-and-providers.md#chatgpt), search requires a recognized model on the account’s list and depends on workspace policy. OpenAI may use details from the task and tool results to form queries. Allowing plan use leaves the setting **Web search by the host** and your rules in force. Tureen keeps the queries, results and clickable citations in the timeline.

- **Not asked about,** in the window, unless you change **Web search by the host** (`approval.host_search`) on the **Tools** page of Preferences or under **Asking** in the tab's side pane. The search goes to the host that already has the conversation. With **Ask Once per Run** or **Ask Every Time**, the run asks once, before the first request that offers the search, since no one search can be stopped to ask. A **Never Allow** rule for it always holds. **Network access** is about the pages the agent fetches itself. In a run from a terminal, and in one an outside program starts, **Network access** decides about the search too, and it is asked about once in the run unless you change that.
- **Asked and not answered,** the run goes on without the search: its requests do not offer it, and it is not asked again in that run. So a run you left alone still ends with its answer.
- **Counted.** Each search the host made is written to the run after the reply, as a call with its query and what it found, and counts against **Maximum tool calls**. A page an OpenAI model opened is not a search: it is not counted, and is listed with what the search before it found. On the OpenAI API-key host, one request may make at most five searches, the default of **Host web searches in one request** (`limits.host_searches`), or as many as **Maximum tool calls** where it is lower. ChatGPT accepts no per-request limit. Every search reported in a completed reply counts, including failures and searches beyond the remaining count. Later requests omit search while that count is exhausted.
- **Not counted:** a reply stopped, or one that failed before its end, has its searches neither counted nor written to the run, though the host may still charge for them; a request tried again may search again.
- **Never** for an outside client's own calls to [Tureen's MCP server](mcp-server.md), nor from `tureen chat --tool`.
- **What it costs.** ChatGPT searches use the plan. The API-key hosts charge about $10 to $14 per 1,000 searches, beside the tokens: see [What each company keeps and sees](hosts-and-providers.md#what-each-company-keeps-and-sees) for Anthropic's and Google's prices and where the words of a search go, and [OpenAI](hosts-and-providers.md#openai) for OpenAI's.
- **On OpenAI, the search costs tokens too:** offering it adds about 4,400 tokens to every request to a model that reasons, searched or not (see [OpenAI](hosts-and-providers.md#openai)). Switch it off for a run that needs no web. And a model that calls one of Tureen's tools after a search in the same reply is likely to search again in the next request, which is charged and counted as any search is.

## An agent's tab

**New Agent** (Ctrl+Shift+A, the main menu, or the **+** button in the Agents section's sidebar or tab bar) opens an Agents tab. With no tab open, the section shows a **New Agent** button with two lines on what an agent does, and under it the [saved agents](#saved-agents), each of which opens a tab with that agent chosen.

The tab has the run above, [the lower part](#the-lower-part) under it, with the task and the folders, and at the right [the side pane](#the-side-pane), with the plan, what the run changed, and what the session's runs are given and may do. A handle you can drag parts the run from the lower part, which begins with two fifths of the height, or with the least it needs where that is more.

### The lower part

From the top it holds:

1. **The agent's row:** the project the tab is in, a button with the project's name, or a symbol alone (**No project**), whose menu has **Move to Project…** and, in a project, **Open Project**, **New Session in Project** and **Remove from Project**; the button that folds the lower part, **Toggle Bottom Panel** (see [Folding the lower part](#folding-the-lower-part)); the agent the tab took its settings from, **Agent** unless you chose **Small Model** or a [saved agent](#saved-agents); the orchestrator's **Server** and **Model**, which must be a model that can call tools, unless every tool is switched off; **Thinking**, at their right, for a model that offers a choice of it, at **Model default** unless you choose otherwise (see [Thinking](#thinking)); **Speed**, after it, for a model that has a fast one (see [Speed](#speed)); **Reply Detail**, after that, for a model that takes it (see [Reply detail](#reply-detail)); the model's prices and context; and the menu **More Actions**.
2. **The task,** **Describe the task for the orchestrator.**, with **Run** at its right. While a run is sent or works, **Stop** is in its place. While **Run** is off, a line under the task says why and how to go on. Where a change of a session's setting could not be kept, a line there says why, and **Show Models**, **Show Asking**, **Show Limits**, **Show Instructions** or, for **Plan first**, **Show Plan**, at its end, opens the side pane where the setting is. While an agent of another session has a run that is not finished, one that is queued, works, waits for you or is paused, in the same working folder, in one inside it or in one that holds it, a line there names the session, with **Show**, which opens it; where there are more, it says how many, and **Show All** lists them. It stops nothing: **Run** stays as it is, and an agent that would write over a file the other changed is told to read it again (see [A file that changed since it was read](os-agent.md#a-file-that-changed-since-it-was-read)). A recipe's tab has the line too.
3. **The folders:** **Working Folder**, **No folder chosen** to begin with, with **Choose Folder…**, a path too long for its place cut at its front and whole when you point at it; **Further Folders**, a line for each one chosen, with **Add Folder…**; for each of these that is granted, its trust level and **Folder Settings…**, which opens that folder's settings in Preferences; and, where the working folder is the Flatpak's workspace, **Workspace Files**. They fill what is left of the lower part and scroll there, while the task stays in view. See [Granting a folder](os-agent.md#granting-a-folder).

**More Actions** offers what can be done with the tab as it stands:

| Entry | What it is for |
| --- | --- |
| **Save as Agent…**, **Save Changes to “…”** | Keeping the tab's settings as a [saved agent](#saved-agents), or in the one it took them from |
| **Save as Project Defaults** | Having every new agent of the tab's project begin with this agent and these settings: see [In a project](#in-a-project). It is there only while the tab is in a project that is not archived |
| **Discard Draft** | Removing the task you wrote and what is kept of it unsent |
| **Compact…** | Shortening what the model is sent of the session: see [Compact](#compact) |
| **Save Run as Recipe…**, **Save Task as Recipe…** | Making a [recipe](recipes.md#making-a-recipe-in-the-window) |
| **Show as Diagram**, **Show Agent as Diagram** | A picture of the newest run, once it has ended, or of the agent chosen: see [A diagram of an agent or a run](diagrams.md#a-diagram-of-an-agent-or-a-run) |
| **Revert All…** | Putting back the newest run's changes of files, while it has some: see [Revert](os-agent.md#revert) |

In a [recipe](recipes.md#running-a-recipe)'s tab, the recipe's form is in the lower part in place of the agent's row and the task. The lower part begins there as high as the form needs, and leaves at least half of the height to the run.

### Folding the lower part

**Toggle Bottom Panel** folds the lower part to the agent's row, which then says, after the project, what the tab will run: the agent, the model, the last part of the working folder's path or **No folder chosen**, and how many tools are on, with **Run** or **Stop** at its end. **More Actions** and the lines under the task are out of sight with the rest. Clicked again, it opens to the height it had.

- **Run folds it** once the run is sent. Nothing opens it again but you, not even the end of the run.
- **The handle** folds it too, dragged to its lowest; a folded handle dragged up opens it.
- **Each tab keeps its own** fold and height while it is open; nothing of them is kept when it closes, and a new tab begins opened, at its first height.

In a recipe's tab, the button is in the row of **Run**, with the project before it and the menu, and the recipe's form and its folders scroll above it.

### The side pane

The side pane is at the right of the tab, as high as the tab, and shows one panel at a time. The strip of buttons at the tab's right edge says which, and stays in view with the pane closed and with the lower part folded. In a language written from right to left both are at the left.

| Button | What its panel holds | More on it |
| --- | --- | --- |
| **Plan** | The session's steps and its plan document, its named diagrams, and each sub-agent's steps; under these the switches **Plan tool**, **Plan first** and **Ask a Question**. While steps are left, the number under the button says how many are done, such as **2/5** | [The Plan panel](planning.md#the-plan-panel) |
| **Changes** | The files the newest run changed, or every run of the session, each with its diff. The number says how many files the newest run changed | [The files it changed](#the-files-it-changed) |
| **Memory** | The switch **Memory**, and the notes agents keep for the folders chosen and for the project the tab is in | [The notes in the side pane](#the-notes-in-the-side-pane) |
| **Tools** | **Search tools**; a switch for each of Tureen's tools, **Create skills** among them; **Files and Commands**, the tools that work on files, under one switch that turns them all on or off; and each outside server's tools under its name. The number says how many are on, such as **16/18** | [Tools](#tools), [Choosing tools in a session](mcp-client.md#choosing-tools-in-a-session) |
| **Skills** | **Skills**, a switch for all of them; **Search skills**, by name or description; and each skill a run would be offered, by the place it is kept in, the working folder's project first, with a choice for this session: **Off**, **Model Chooses** or **Always Loaded**. Click a skill to read it | [Choosing](skills.md#choosing) |
| **Sub-agents** | The switch **Sub-agents**; and while that is on, **Recipes sub-agents may run** | [Switching them on](#switching-them-on) |
| **Models** | **Roles** and **Allowed Models**, for this session | [Session settings](#session-settings) |
| **Asking** | When to ask for each class of call, for this session | [Session settings](#session-settings) |
| **Limits** | The limits in five groups, **Compact Limits**, **Run Limits**, **Reply Limits**, **Tool Result Limits** and **Skill and Instruction Limits**, for this session | [Limits](#limits), [Session settings](#session-settings) |
| **Instructions** | The orchestrator's instructions for this tab; under them **Planning**, **Delegating**, **A Later Task** and **Summarising**; **Your Instructions**, to read; and, in a session that took them, **Project Instructions**, to read; at the end **What Is Sent** | [The instructions](#the-instructions), [Four more instructions](#four-more-instructions), [Your instructions](#your-instructions), [In a project](#in-a-project), [What is sent](#what-is-sent) |

A recipe's tab has **Changes** alone.

- **Opening and closing it.** A button opens the pane at its panel. With the pane open, another button changes the panel, and the button of the panel shown closes the pane. **Shift+F9** closes it too, and opens it at the panel you chose last in that tab, **Plan** to begin with.
- **It opens by itself** in one case, when a session's first plan is written: see [The Plan panel](planning.md#the-plan-panel).
- **The window grows** by the pane's width as the pane opens, as far as the screen has room, and gives back as it closes what it took. It does not grow while it is maximized, tiled or in full screen, or so narrow that the sidebar at its left is folded away: the pane then takes its room from the run.
- **Its width.** Drag the handle at the pane's inner edge, or move it with the left and right arrow keys while it has the focus. The window stays as wide as it is, so what the pane gains the run gives. Where there is not room for both, the pane lies over the run.
- **What is remembered.** Whether the pane is open, and how wide it is, are the same for every Agents tab of the window, and are kept for the next start of Tureen. Which panel it shows is each tab's own, while the tab is open.

## Starting a run

Choose the orchestrator's model, describe the task, and click **Run** or press Enter in the task.

**In a new tab** every tool is on but the outside servers' tools, **Web search by the host** and **Create skills** among them, **Plan tool** and **Sub-agents** are on, and no folder is chosen. **A file tool needs a working folder:** while one of **Files and Commands** is on and no folder is chosen, **Run** is off, and the line under the task says **A file tool is on, so the run needs a working folder. Choose one under the task, or switch off Files and Commands under Tools in the side pane.**, or, with no folder granted yet, **No folder is granted to the agent yet. Grant one with Choose Folder… under the task, or switch off Files and Commands under Tools in the side pane.** **Show Tools**, at the end of that line, opens the pane there. A run with no file tool on needs no folder, and has none. A run with a working folder is described in [Files, commands and git](os-agent.md#a-run-in-a-folder).

**In a tab of a project** the tab begins with what the project gives it instead: see [In a project](#in-a-project).

**A skill by its name.** A task that begins with `/` and a skill's name loads that skill for the run. The names are offered as you type: Up and Down move, Enter or Tab takes one, Escape closes the list. A skill set to **Off** under **Skills** in the side pane can be named so too, but not while **Skills** is off. See [Skills](skills.md). The prompts of an MCP server whose **Resources and Prompts** is on stand in the same list, after the skills: see [Prompts](mcp-client.md#prompts).

The run's turns appear above the lower part as they happen. Each turn is a heading, **Turn 1**, **Turn 2** and so on, with the orchestrator's text and a card for each tool call: its title, the role, host and model it used, its arguments (collapsed), and its result drawn as the tool's own result, such as a decision's answers, an image, a list of passages or text. A turn that showed nothing says under its heading what happened instead: the reply held only reasoning and the model was asked again, the reply was empty and the model was nudged, the reply was cut off as the model reasoned and the model was told, or the request failed.

A call to **Generate Text**, **Decide** or **Generate Image** has a button to open what it asked in a tab of its own: **Open as Chat**, **Open as Decision** or **Open as Image**. The new tab holds a draft with the prompt (or the text and questions) and the model; nothing is sent. A stored result the call named by its handle, such as `{{text#1}}`, is put in as its text. One that cannot be put in is left as the agent wrote it, and the window says so. Images are not carried.

Clicking **Run** again in the same tab, once a run has ended, adds another run to the same session. The model is sent the earlier tasks, with their calls and results, as a chat's earlier turns are sent.

### In a project

A new agent made in a project, with **New** on its page, **New Session in Project** or the **+** of its group in the sidebar, begins with what the project gives:

- **Its folders:** the main one as the working folder, the others as further folders. Choosing them grants nothing. One that is not granted is chosen all the same, **Run** stays off, and the line under the task says so, with **Grant…**, which asks you as **Choose Folder…** does. One that is not there any more is said to be gone.
- **No folder in the project:** **Files and Commands** is off, so that **Run** works at once. If you choose a folder later, the switches stay as they are, and the line under the task says where to switch them on.
- **Its agent,** a built-in or a saved one, with the settings that were different when it was kept: the model, the tools, the skills, the limits and the rest.
- **Its instructions,** shown under **Project Instructions** in the **Instructions** panel, with the project's name. The agent and its sub-agents are sent them after [Your instructions](#your-instructions) and before the notes. The agent's own instructions are unchanged.
- **The names of its collections,** where **Search Collection** is on. The agent and its sub-agents are sent them after the notes, so that they know where to look first; the other collections can be searched as well. The names take at most 1 KiB: of more, the agent is told how many there are, and **List Models**, where it is on, lists them all. This follows the project: each run is told the collections of the project its session is in as the run begins, and keeps them to its end. A recipe's run in the project is told them too, where it has the tool. An agent an outside MCP client starts is told nothing of them.
- **Its notes,** where **Memory** is on: those agents or you kept for the project. They follow the project too, as [Memory](#memory) says.

What a session took is its own: a change of the project reaches new sessions alone. Where the project's agent was deleted, the tab has the built-in one, with what the project keeps beside it where that still fits; where a model or its host is not there any more, the tab has the model any new one would. A line names what is gone and what is used. A tab you moved into the project with an agent or a model of your own choice keeps it, and the line says so. The model of a role that is not there is left out, and the role has the one set in Preferences. Tureen asks the hosts for up to 4 seconds whether they have the models, while **Run** waits; a host that has not answered by then is taken to have them. A step opened in a tab of its own takes what the step gives it, not the project's defaults.

**Asked before anything is sent.** Where a model the run would use is not on your computer or network and the project's was, or its host is marked as paid and was not, Tureen asks as you press **Run**. One question names all of them: the agent's own model, and the model of each role, which its tools and sub-agents may use. **Cancel** sends nothing, **Yes** holds for this session, and **Use This from Now On** also makes them the project's defaults (see [What a project gives a new session](chats.md#what-a-project-gives-a-new-session)). Tureen looks again as each stretch of the run begins, such as when its turn in the queue comes or after your answer to a question, and as a tool or a sub-agent uses a model of its own. If a host has changed by then, it is sent nothing and the run or the call fails and says so. A host changed in the middle of a stretch is noticed when the next one begins: until then the agent goes on at the address it began with. A model an agent names itself in a call, and a tab opened from a step, are not asked about. A recipe takes no project's defaults, so it is not asked about.

**A project's agent never has a new session ask you less than your own settings do.** Of what it says about asking first, **Plan first** and when each kind of tool asks, a stricter value is taken and a looser one is left out, and so is another model for **Compact** than your own. A line in the tab names what was left out. The saved agent itself is not changed, and chosen by hand in a tab it gives all its settings, as anywhere.

**To set the agent,** set up a tab in the project as you want it and choose **Save as Project Defaults** under **More Actions**. It keeps the agent with its settings, not the folders, the task or the instructions of the project, and nothing about what is asked first. Where **Files and Commands** is off only because the project has no folder, the file tools are kept as switched on. Where the project has an agent already, Tureen names it and asks first. The project's page lists what is kept under **Defaults**, with **Clear** for each, and **Edit…** for the instructions, 8 KiB at most.

**A tab moved into a project before its first run** takes the same where you changed no setting in it. Where you did, Tureen asks **Use the settings of “…”?** and names what would be replaced: **Keep My Settings** or **Use the Project’s**. The task and what you attached stay either way, and so does the move. **Use the Project’s** leaves the tools' switches as they are where the project names none. A session that has had a run keeps its settings and its copy of the project's instructions.

**A tab that leaves its project before its first run** gives back that project's instructions, which the message at the bottom says; **Undo** puts them back. Its other settings stay. A closed draft moved from its row in the sidebar takes nothing from the project, also when you open it later.

### The instructions

The orchestrator is told a fixed set of rules about tools and handles, the roles and the models it may name, and then its instructions. Under **Instructions** in the [side pane](#the-side-pane), a field holds this tab's own, kept with the draft and in the session as the tab's other choices are. Left empty, as it is in a new tab, the line under it says **Left empty, Tureen’s default instructions for an agent are used.**: the text of the setting `agent.system_prompt`, which is not shown in Preferences. While the field is empty, **Start from the Default** by those words copies that text in, to be edited as this tab's own. `tureen run --system` and a prompt recipe's system prompt take the place of the instructions for one run.

The default also tells the agent two things of a model you name (see [A model the agent names](#a-model-the-agent-names)): to find its exact name with `list_models`, by its host and a word of the name, where it does not know it; and where a model you named cannot be used, to use the likeliest other without asking, and to say in its answer which model it used and why. And it says when to choose for a [sub-agent](#sub-agents): "a cheaper model or less thinking for a simple search, a stronger model or more thinking for hard reasoning", and neither where nothing speaks for a choice. A session that keeps no instructions of its own is sent the default as it is now. Instructions a tab, a session or a saved agent keeps as its own, those copied in with **Start from the Default** among them, keep the words they have.

### Your instructions

What you want of every agent, such as "Answer in British English." or "Never commit for me.", you write once: in Preferences, on the **Tools** page, under **Your Instructions**, and press **Apply**. It is the setting `agent.own_instructions`, empty to begin with, 8 KiB of text at most; how much is used is said under the field. A text with a character you would not see in it, such as one that changes the direction of the words round it, is refused. **Instructions** in a tab's side pane shows the text too, at its end, with **Open Preferences** to change it.

- **Where it goes:** into the rules an agent is told, after a project's `AGENTS.md` and before the agent's own instructions, in every request of the run. A run takes it once, as it begins, and keeps it in its record, so a change reaches the next run.
- **How it differs from an agent's Instructions:** those belong to one tab or one saved agent, and take the place of the default. Yours are added to all of them.
- **Who is sent it:** every agent you start, in a tab or with `tureen run`, **Small Model**, saved agents and prompt recipes among them, and their [sub-agents](#sub-agents). Nothing in the timeline says that a run was sent them. Not a chat, and not an agent that [a program outside Tureen](mcp-server.md#starting-an-agent) starts.
- **Words change no permission.** An agent may still ask for what you wrote it should not do. What stops an action is a rule, a folder's trust level or your answer (see [Approvals](#approvals)).

### Four more instructions

Four more of the texts Tureen sends are settings, each with Tureen's own words as its default:

| Setting | What it is | When it is sent |
| --- | --- | --- |
| **Planning instructions** (`agent.planning_instructions`) | What to read and what to write while a run plans | To the orchestrator, while **Plan first** is on and no plan is approved (see [While the run plans](planning.md#while-the-run-plans)) |
| **Delegating instructions** (`agent.delegating_instructions`) | When to start a [sub-agent](#sub-agents) | To an orchestrator that has **Start a Sub-agent**, between Tureen's fixed words on what the tools of sub-agents do |
| **Instructions for a later task** (`agent.later_task_instructions`) | What to do with the session's plan document | At the end of the note a later run of the session is given with the document (see [A plan across a session's runs](planning.md#a-plan-across-a-sessions-runs)) |
| **Summary instructions** (`agent.summary_instructions`) | What a summary must hold | To the model that writes the summary when an agent's session or a sub-agent's work is [compacted](#compact). A chat's summary has fixed words |

- **For every agent:** in Preferences, on the **Tools** page, under **Instructions for Agents**. Open **Planning**, **Delegating**, **A Later Task** or **Summarising**, write, and press **Apply**.
- **For one session:** in the tab's side pane, under **Instructions**, in the four sections of the same names. A text there is kept when you leave its field, and as the pane, the tab or Tureen closes. A section that has one says **This session’s own**.
- **An empty field** means there is no text of its own there. The line under it says whose is used: Tureen's, or, in a session, the one set for every agent in Preferences. **Start from the Default** by that line copies the text used into the field, to be changed. Empty a field, and in Preferences press **Apply**, to go back.

Each has one value for every agent. A session may have its own in its place, and a [saved agent](#saved-agents) may hold one, which it gives its session; a recipe or an agent imported from a file may not bring one. An empty text, or one of spaces alone, means Tureen's own. Each is 8 KiB of text at most and holds no character you would not see, as your instructions above. A run goes by the texts it began with, so a change reaches the next run; **Compact…** between two runs goes by the text as it is then. Words change no permission: while a run plans, a change is refused whatever its planning instructions say.

### What is sent

What a model is told before the conversation is joined of up to twelve parts: Tureen's own rules, the texts above, and what comes from the folder, the project, the notes and the skills. **What Is Sent**, at the end of the **Instructions** panel, shows them as they are sent, in their order. It has two views:

- **Last Request Sent** is what the session's newest run sent its model last, word for word, with the model, since when it was sent these words, and whether the run was planning. It stays as it was, whatever you change afterwards. Where the run sent others before, or the session had earlier runs, a list under that line chooses one of them by its time, up to 50 of them.
- **Preview Next Request** is what the next run would begin with, under the settings as they are now, before you press **Run**, in a new tab too. It is made again when you open the panel, when you press **Refresh**, and when a setting it shows changes. It starts no run, writes nothing and asks you nothing, and it asks no host anything unless you press **Refresh**.

Each part says where it comes from and about how many tokens it takes. Open one to read its words, which can be selected and copied, and to go to where it is changed; Tureen's own rules are changed nowhere. The tools' definitions, the conversation and what tools gave back take context too, and are not shown there.

- **What is kept, and until when.** Tureen keeps the instructions each run sent in its database, once for every time they differ from those before or go to another model: a run that plans first keeps two, one for planning and one for the work. They go when the run goes, as with its session. They hold your own instructions, your notes and the words of `AGENTS.md`, so they are shown in Tureen's window alone: no command, no agent and no [program outside Tureen](mcp-server.md) can read them, and neither an exported conversation nor an exported settings file holds them.
- **What a sub-agent is sent** is kept with the run and not shown there: the parts are the orchestrator's.
- **The model's details.** The list of skills is fitted to the size of the model's context, and is left out for a model that calls no tools. The preview goes by what Tureen has read of the model since it started, however long ago. Where it has read nothing, it says **Made without asking the host for the model’s details. Refresh asks it.**, and the list may differ from what a run sends. **Refresh** asks the host for its models and this one's details, as a run does before its first request, and sends no request to the model. A model on a ChatGPT plan is never asked about.
- **What a run asks about first.** Where a run would ask before it reads `AGENTS.md`, the preview says so and does not open the file. Where it would ask before it offers the skills of the folder's project, the **Skills** part says so, and they are not in the preview. Where it would ask before it uses the models of a [project's defaults](chats.md#a-projects-page), the question stands over the parts. Where no run would begin at all, as in an archived project, the preview says why.
- **A skill you name at the head of the task** changes none of the instructions: its words go with the conversation.
- **A run whose instructions were not kept** says so, as every run from before Tureen kept them does. A later run of the session has them.

### Memory

A *note* is a sentence or two an agent keeps for later sessions, such as "The tests are run with make check." It belongs to a folder, the granted folder that holds the run's working folder, to a project, or to every folder.

- **Saving asks you, every time.** The agent saves a note with **Save Note** (`remember`), changes one with the same tool, and deletes one with **Forget Note** (`forget`). The question shows the note's words whole, which folder or project it is for, and for a change the old words and the new. No setting and no rule lifts the question, and where nobody can answer, nothing is saved.
- **What one answer covers:** **Allow for This Run** covers more new notes for the same folder, for the same project, or for every folder, whichever was asked. A change and a deletion are asked about one at a time, whatever you answered before.
- **A note you refuse** is not kept. Only the call, with your refusal, stays in its session's record, as any refused call does. While a run [plans first](planning.md), nothing is saved until you approve the plan.
- **Who is sent the notes:** every agent you start, in a tab or with `tureen run`, saved agents among them, and their [sub-agents](#sub-agents). A run is sent the notes for its working folder, those for the project its session is in, those for each of its further folders, and those for every folder; with no folder and no project, only the last. A project's notes reach its sessions whatever folder they work in, and with none, and no session outside the project. A folder's notes reach no run that has not chosen it, or a folder in it, as its working folder or a further one. A sub-agent can find notes, never save or forget one. A chat, a [recipe](recipes.md)'s run and an agent that [a program outside Tureen](mcp-server.md#starting-an-agent) starts have none of it.
- **They go to whichever model the agent runs on,** a hosted company's among them. So do not let a note hold what such a company should not read, and never a password or a key.
- **When:** a run takes the notes once, as it begins: its working folder's first, then the project's under its name, then each further folder's in the order you chose them, under its path, then those for every folder, the newest first in each. They are 4 KiB in all, so a folder with many notes may leave no room for those after it; then how many more there are, which **Find Notes** (`recall`) searches. They are kept in the session's record, so a session shows what its runs were sent also after a note is changed or forgotten, and a change reaches the next run. The project is the one the session was in as the run began: a session moved while a run works changes nothing for that run, and its next run is sent the notes of its new project. A session goes on with its own conversation: what an agent found or saved earlier in it is still there in its later runs.
- **What an agent may change:** it saves a note for its working folder, for its session's project or for every folder, and changes or deletes those alone. Where the agent does not say which, a new note is for the working folder, or with none for the project, or with neither for every folder, and the question names it. A further folder's notes it reads, and **Find Notes** says which folder each is of; one it wants to change or delete is refused without asking you, since only you can. Where two of a run's folders lie in one granted folder, that folder's notes are sent once.
- **Words change no permission.** The agent is told that a note was true when it was written and may not be now, and that it permits nothing.
- **Limits:** 500 characters a note, on one line, and 200 notes for each folder, 200 for each project and 200 for every folder. One more is refused until one is forgotten.
- **To turn it off** for one agent, switch **Memory** off under **Memory** in the tab's side pane; a [saved agent](#saved-agents) keeps that, and **Small Model** has it off. For every agent, it is the switch **Memory** at the top of the **Memory** page of Preferences, on to begin with: the setting `agent.memory`. Off, a run is sent no note and has none of the three tools. The notes there are stay.

**The Memory page** of Preferences is yours alone: no agent, no command an agent runs and no [program outside Tureen](mcp-server.md) can use what it offers. An agent has only its three tools, for the notes of its own folders, its project and those for every folder. The page shows every note: under the path of the folder it is for, under the name of its project, or under **Everywhere**, the newest first, with who wrote it, **By you** or by which agent, and the day. The search shows the notes that hold every word you type, as `recall` finds them.

- **Open Session** opens the session a note was written in. Where that was deleted, the note stays and says **Its session was deleted**.
- **Edit…** corrects a note's words or, under **Belongs To**, moves it to another granted folder, to a project that is not archived or to **Everywhere**. The next run is sent it as it then is. A note you gave new words is **By you**.
- **Add Note** keeps one of your own. A note of yours has the same limits as an agent's.
- **Forget…** deletes a note, once you confirm. **Forget All…** deletes those of a folder, of a project or of **Everywhere**, and **Forget All Notes…**, at the end of the page, every one. Sessions whose runs already read a note keep it in their record.
- **A note changed meanwhile,** by an agent or in another window, is not overwritten: the page says how it reads now. **Forget All…** leaves what was saved or changed after you were asked.
- **A folder no longer granted** keeps its notes, and the page says so: they are sent to no agent until the folder is granted again. **Edit…** moves one elsewhere.
- **A project archived** keeps its notes, and its group says that it is archived. **A project deleted** takes its notes with it, and the question before says how many. To keep one, move it first with **Edit…**.

**In a session,** a run that was sent notes says how many at its beginning, such as **Read 3 notes**. Press it to see them as that run read them, the project's under its name and each further folder's under its path, one forgotten since among them; **Open Memory** there opens the page. A step that saved a note has **Forget…** while the note still has those words, and else says **Forgotten** or **Changed since**. The Activity window shows both too.

From a terminal, [`tureen memory list`](command-line.md#memory) prints the notes. Deleting a session, or taking a folder's grant away, deletes no note.

#### The notes in the side pane

**Memory** in the [side pane](#the-side-pane) has the switch **Memory** for this agent and, under it, the notes of the folders chosen under the tab's task and of the project the tab is in, to read and to manage as on the **Memory** page of Preferences. A note of any other folder or project is not there.

- **The groups:** the working folder's, the project's, each further folder's, then **Everywhere**. Each is headed by the path of the granted folder that holds the folder you chose, or by the project's name, with how many notes it has, and folds away when you click it; **Everywhere** is folded to begin with. Two folders in one granted folder share a group. With no folder chosen and no project, there is **Everywhere** alone. Further folders chosen with no working folder have their notes listed, but a run with no working folder is sent only its project's and those for every folder.
- **The five newest** of each group are shown, and **Show All** shows the rest.
- **Each note** has **Open Session**, **Edit…** and **Forget…**, and each group **Forget All…**, as on the **Memory** page of Preferences.
- **Add Note** begins with the working folder's granted folder under **Belongs To**, with the project where no folder is chosen, unless the project is archived, or else with **Everywhere**. An archived project takes no new note from you, and the dialog says so. **Open Memory** opens the **Memory** page of Preferences, which has the search and the notes of every folder.
- **With memory off,** for this agent or for every agent, the notes are listed all the same and can be changed. A line says that they are not sent, and which switch turns memory on.
- **While a run is under way** the folders are locked, but the notes are not. The run has the notes it began with, and a line says that a change reaches the next run.

## While it works

The status under the timeline says **Working…**, **Waiting for an answer**, **Paused**, **Complete**, **Failed** or **Stopped**.

- **Tell the orchestrator something** sends a message to the working run (**Send Message**). It is read at the next point between turns, after the current round of tool calls, and the model sees it as your message. It goes to the orchestrator, never to a [sub-agent](#sub-agents).
- **A reply another model writes** for **Generate Text** is shown in the call's card as it is written: its latest part, about a kilobyte, twice a second for the first ten seconds and then once in five. While that model only thinks, the card says **Thinking...** and for how long, and nothing of the thinking is shown. Several calls at once each show their own. The result takes its place when the call ends; a call you stop keeps the part shown last. The agent reads only the result.
- **A diagram** the agent writes in a message or in its plan is drawn as a picture: see [Diagrams](diagrams.md). One it keeps under a name has a line of its own, such as **Diagram drawn, version 2: How a report is made**, with **Open**.
- **Pause** stops the run at the end of its current turn (**Pausing after this turn…**). **Continue** carries it on from where it was, also after Tureen or its background service restarts. A pause does not expire.
- **Stop** ends the run. What was already said is kept.

Once a run has ended, **Show as Diagram**, in the tab's **More Actions**, draws its agents, the tools each used and how each ended: see [A diagram of an agent or a run](diagrams.md#a-diagram-of-an-agent-or-a-run).

Closing the tab stops a working run. A run that waits for an answer keeps waiting, and the question can be answered when the session is opened again.

On an Anthropic host, a request the model declines ends the run at once, failed, with **The model declined to answer.** or the same words with the host's category, unless the host let another model answer (see [A request the model declines](chats.md#a-request-the-model-declines)). It is not asked again.

### The files it changed

**Changes** in the [side pane](#the-side-pane) shows what the newest run changed, also while the run works.

- **This Run** shows that run's files, and **The Whole Session** those of all its runs. Where the newest run changed nothing and an earlier one did, **Show the Whole Session** leads there.
- **Each file** is listed once, with whether it was made or changed and its lines added and removed. Click it to read its diff under it, one diff of all its changes.
- **Changed by a command, by git or by something else** names, without a diff, the other files that changed while the run worked, where the working folder is a git repository.
- **Open Changes** opens the **Changes** window at what the panel shows.

**The Changes window** opens beside the main one. It has the same files with more room for the diff, the agents where more than one changed a file, and the buttons that put changes back: **Revert…** for one file and **Revert All…** for all of them, each once you confirm. Neither puts back what a command or git changed. Once a run that changed files has ended, a line under it in the timeline says how many, with **Show Changes**, which opens this window too. [What a run changed](os-agent.md#what-a-run-changed) has the whole of it.

## Approvals

**In the window few calls ask.** Until you change **When to Ask** on the **Tools** page of Preferences:

| Setting | In the window | From a terminal and for outside programs |
| --- | --- | --- |
| **Paid hosts** (`approval.paid`) | Allow Without Asking | Ask Every Time |
| **Reading** (`approval.read`) | Allow Without Asking | Allow Without Asking |
| **Writing files** (`approval.write`) | Allow Without Asking | Ask Once per Run |
| **Running commands** (`approval.execute`) | [Ask Once per Run](os-agent.md#asked-once-in-a-run) | Ask Every Time |
| **Network access** (`approval.network`) | Ask Every Time | Ask Every Time |
| **Web search by the host** (`approval.host_search`) | Allow Without Asking | As **Network access** says |

So an agent may spend money on a paid host without a question: set a **Cost budget** to bound it, where the host gives a price (see [Cost and context](#cost-and-context)). A value you set in Preferences is for every kind of run, a terminal's too. In a granted folder a change is asked about by the folder's own [trust level](os-agent.md#granting-a-folder), whatever **Writing files** says; **Folder Settings…**, by the folder under the tab's task, leads to it.

A call the approval settings or rules do not allow by themselves waits for you on a large card in the timeline, **Approval needed**. The card shows the tool, the question (for example **Allow Fetch Web Page to reach example.com?**), the class of the call in words (such as *reaches the network* or *uses a paid host, which may cost money*), the address, model and host where the call has them, the arguments as JSON, which cannot be edited, and the time it must be answered by (**Answer by …**). In a run with a working folder, the cards for a file's change, a command and a git operation show no arguments: they show the file and its diff, or the command whole with its folder, its time limit and where it would run (see [Files, commands and git](os-agent.md#the-tools)).

| Button | What it does |
| --- | --- |
| **Allow Once** | Runs this call |
| **Allow for This Run** | Runs this call and every call like it for the rest of the run, without asking again |
| **Always Allow** | Runs it and keeps a rule, so calls of this tool are not asked about again |
| **Always Allow This Site** | In place of Always Allow for a call that reaches an address: keeps a rule for that site |
| **Always Allow in This Project**, **Always Allow This Site in This Project** | In a session of a project: the same, for that project alone (see [Approvals in a project](#approvals-in-a-project)) |
| **No** | Refuses this call. The model reads the refusal and carries on |
| **Never Allow** | Refuses it and keeps a rule that refuses such calls from now on |
| **Never Allow in This Project** | In a session of a project: the same, for that project alone |
| **Stop Run** | Ends the run |

A call to an address on this computer or your local network is asked about every time: its card says so and offers only **Allow Once** and **No**. Rules made with **Always Allow** and **Never Allow**, for everywhere, are listed and removed in Preferences, on the **Tools** page under **Rules**. The rules of each project are listed there too, under its name (see [Approvals in a project](#approvals-in-a-project)).

When several calls of one turn wait, each card keeps your choice (**Chosen: …**) until every question of the turn has an answer, and then they are sent together. If another window, or the command that started the run, answered first, the card shows that answer.

A question waits for the setting **Approval wait (seconds)** (`approval.wait_seconds`, 300 unless changed, on the **Tools** page of Preferences). Not answered by then, it is closed as **Not answered**, the call is not run, and the run ends: **Stopped: a question about a tool call was not answered.** One question is an exception: whether the host may [search the web](#web-search-by-the-host). Left unanswered, the run goes on without the search.

### Approvals in a project

In a session of a [project](#in-a-project), a card that offers **Always Allow** or **Never Allow** offers each **in This Project** too, and names the project. Such an answer keeps a rule for that project alone:

- **A Never wins over an Always,** whichever is for the project and whichever for everywhere. A **Never Allow** for everywhere refuses what a project allows, and a **Never Allow in This Project** refuses, in that project, what is allowed everywhere.
- **It holds in no other project,** and in no session without one. The same rule can stand for two projects and for everywhere, each on its own.
- **For a command,** **Always Allow in This Project** holds only where the command works in one of the folders the card names, all of them listed, and only while that is a folder of the project. The card does not offer it in a project with no folder, nor where the run works outside the project's folders. A line that goes to another folder first, such as `cd ../other && make check`, is asked about again. The rule goes by the folder the command starts in: it does not stop a command from naming a path in another folder the run may use.
- **It is for your own work alone.** Neither what the project allows nor what it refuses reaches a [program outside Tureen](mcp-server.md) or an agent one starts. What must bind those too needs a **Never Allow** for everywhere.
- **A run goes by the project it began in,** and so do its sub-agents, also when you move the session meanwhile. A question answered after that keeps its rule for the project the card names.
- **Deleting the project** deletes its rules, and the question before says how many. None becomes a rule for everywhere.

**Where the rules of a project are listed.** In Preferences, after the rules for everywhere, each project that has rules of its own has a group under its name, an archived one too, since its rules hold in its sessions: every kind on the **Tools** page under **Rules**, those for commands also on the **Folders** page. A rule that allows a command says each folder it **Holds in**, and names each folder it was given for that is **No longer a folder of the project**. One that holds in none of them says **Holds nowhere: none of its folders is a folder of the project now.** The button at a rule's end removes it. A rule taken back counts from the next call, also in a run that is at work. The project's page counts its rules under **Approval Rules**, and the line there leads to them.

**Refusing something without waiting for a card.** What is allowed everywhere is not asked about, so no card offers to refuse it in one project. Click **Add Never…** on the project's page under **Approval Rules**, or beside the project's name in Preferences. Then choose a rule that allows something everywhere, or write the first words of a command, such as `npm test` (at most 16 words of 200 characters each), and click **Add**. The project refuses it from the next call, in any folder. Words of a command refuse what the agent runs as a command, through a wrapper or a shell's `-c` too, and nothing else: with `git push` written there, git run as a command is refused, but what the **Git** tool does is not a command, and asks as its own settings say. The dialog says so where Tureen has a tool of that name. A card of the Git tool that offers **Never Allow in This Project**, such as a commit's, refuses the whole tool in that project. If the project allowed the same thing, that rule becomes the Never. Nothing changes for other projects or for everywhere. An archived project takes no new rule here. Nothing in Preferences or on the project's page adds a rule that allows: only an answer on a card does, or a settings file you import, and that for everywhere alone.

What a change does to the commands a project allows:

| Change | What becomes of them |
| --- | --- |
| A folder is taken out of the project | They are asked about there again |
| The last folder is taken out | They hold nowhere. The rules are kept |
| A folder is added | They do not hold there yet. The next such command there asks, and **Always Allow in This Project** adds the project's folders to the rule |
| A folder is put back | They hold there again |
| A session is moved to the project | They hold where its working folder is one the rule names, as for any session. Moving a chat or an agent's session into or out of a project with rules asks first and says so |

When you edit a project's folders, the dialog says under them, before you save, how many commands stop, or hold again, in which folder.

A **Never Allow in This Project** holds through all of these, in any folder.

### Which model a role uses

Tools that ask another model take a *role*: `writer` (chat models), `judge` (decision models), `illustrator` (image models), `researcher` (embedding models), `orchestrator` (the model that runs an agent) and `planner` (the model that runs an agent while it plans first, see [A model for planning](planning.md#a-model-for-planning)). Roles are bound to a host and model in Preferences, on the **Tools** page under **Roles**, and a session can bind its own (see [Session settings](#session-settings)).

When a call needs a role that has no model, the run asks on a **Model needed** card: choose a host and model from the models the run may use, then whether the choice holds **For this run** or **For this session**, and click **Use**, or **Stop Run**. The orchestrator's own model is never asked for this way: the tab names it.

### A model the agent names

**Generate Text**, **Generate Image** and **Start a Sub-agent** may name a model by its host and its name. Before the call is asked about, Tureen looks for the name in the host's list of models, and asks the host for its list once more where the name is not in it, for a model added since:

- **A name the host lists** is asked as it is.
- **One near name** is taken: a name that differs by case alone, or the one model of that host the run may use whose name holds every word of the name given. The approval names the model that will be asked, and a note on the card says why: **The call named the model “…”, which … lists as ….** or **The call named the model “…”. … is the only model of … this run may use with that in its name.** The result names both, such as "luna-small on Lab Box replied (you named Luna), stored as text#1".
- **Several near names:** nothing is asked, of you or of the host. The call ends with words that list them, such as "Lab Box lists no model named Luna. Its models with that word are luna-small and luna-large. Name one.", and the agent picks one and calls again.
- **None:** the call ends with "Lab Box lists no model named Luna. list_models with host and query finds its names."
- **A model that cannot be asked,** such as one its host no longer lists or one being loaded or unloaded, is said so in the result, in English whatever language Tureen runs in, with the name the call gave where it was another.

**Decide** keeps a check of its own: a name that is not one of the host's decision models, where Tureen holds the host's list, ends the call with the names of the first 20 of them. No near name is looked for across hosts, nor for a host, a role or a collection, which have their own words.

## Limits

| Setting | Default | What it limits |
| --- | --- | --- |
| **Maximum turns** (`limits.max_turns`) | Unlimited | Requests to the orchestrator in one run. From a terminal and for outside programs the default is 50. A retry after a failed request, the re-ask after a reply of reasoning alone, the nudge after an empty reply and the note after a reply cut off as the model reasoned each count as a turn |
| **Maximum tool calls** (`limits.max_tool_calls`) | Unlimited | Tool calls in one run. The default is 100 from a terminal, and 50 for outside programs |
| **Tool calls at once** (`limits.parallel_tool_calls`) | 4 | Approved calls of one turn that run at the same time |
| **Agents at once** (`limits.agents_at_once`) | 3 | [Sub-agents](#sub-agents) of one run that work at the same time, from 1 to 8 |
| **Cost budget** (`limits.cost_budget`) | None | What a run may spend on paid hosts, in US dollars, of the replies whose cost is known |
| **Run time limit** (`limits.max_minutes`) | None | Minutes a run may work. Time spent waiting for an answer does not count |
| **Host web searches in one request** (`limits.host_searches`) | 5 | [Searches](#web-search-by-the-host) a model's host may make for one request, from 1 to 20. A chat's too. Does not apply to ChatGPT plans |
| **Commands left running in a run** (`limits.running_commands`) | 4 | Commands of one run that go on at once [past their time limit](os-agent.md#commands-that-keep-running), from 1 to 16 |
| **Maximum reply length (tokens)** (`agent.max_output_tokens`) | Automatic | Each reply of the orchestrator. Empty is automatic, 0 leaves it to the host, a number is a fixed cap |
| **Automatic reply share of the context (%)** (`agent.auto_output_share`) | 25 | What is kept for a reply of a model's context while **Maximum reply length** is automatic, from 5 to 50 |
| **Automatic reply at most (tokens)** (`agent.auto_output_most`) | 32,768 | The most a reply may hold, whatever the context, while **Maximum reply length** is automatic, from 1,024 to 1,000,000 |
| **Assumed Context Size (tokens)** (`agent.assumed_context`) | 128,000 | The context a model is taken to have where neither its host nor you say, from 1,024 to 100,000,000. Not used on Ollama. A model's own **Context Size (tokens)** in **Manage Models** takes its place |
| **Nearly full at this share of the context (%)** (`agent.near_full_share`) | 80 | The share of its context at which a request, the room kept for its reply counted in, is warned of and [Autocompact](#compact) works, from 50 to 95 |
| **Tool result share of the context (%)** (`agent.result_share`) | Automatic | What a model reads of one tool's result, as a percent of its context, from 1 to 100. Empty is automatic: 12.5, an eighth |
| **Maximum tool result (tokens)** (`agent.max_result_tokens`) | Automatic | What a model reads of one tool's result, whatever its context, at least 256. Empty is automatic: 32,768 |
| **Reading tools’ result (times a tool result)** (`agent.reading_factor`) | 2 | How many times one tool result `read`, `fetch_url` and the reading of a skill give where the context is known, from 1 to 4 |
| **Skill list share of the context (%)** (`skills.list_share`) | 2 | What the list of skills may fill of a model's context as an agent's run begins, as a percent, from 1 to 10. A longer list has its descriptions cut, then gives names alone, then only how many skills there are. Where a model's context is not known, the list may take 16,000 characters |
| **Project instructions at most (KiB)** (`agent.instructions_kib`) | 32 | How much of a project's `AGENTS.md` is read into a run, from 4 to 256 |
| **Autocompact in agents’ runs** (`agent.autocompact`) | On | Whether a run is [compacted](#compact) before a request that would nearly fill the model's context |
| **Model for Compact** (`agent.summary_model`) | The session’s own | The model that writes the summary of a [compact](#the-model-that-writes-the-summary), in chats too. The conversation is sent to its host |
| **Recent work kept word for word (%)** (`agent.summary_kept_share`) | 50 | What the most recent work may fill of the room a [compact](#compact) works with, from 10 to 80 |

They are on the **Tools** page of Preferences, for every session, and under **Limits** in the tab's side pane, for this one (see [Session settings](#session-settings)), in the same five groups: **Run Limits**, from **Maximum turns** to **Commands left running in a run**; **Reply Limits**, to **Nearly full at this share of the context (%)**; **Tool Result Limits**, to **Reading tools’ result (times a tool result)**; **Skill and Instruction Limits**, to **Project instructions at most (KiB)**; and **Compact Limits**. In Preferences they stand in this order, that of the table; on the tab **Compact Limits** comes first. Each row says its default, in its own words or, where you type the value, when you point at it. A field you type in is written when you press Enter, press the tick at its end, or leave it, and also when another panel is chosen, or the pane, the tab or the page of Preferences closes; a value the row refuses is not written. **Reset to Default** is shown on a row that holds a value of its own: in Preferences it brings the default back, and on the tab what Preferences says. **Run Limits** in Preferences also has **Rounds of tool calls in a chat** (`limits.chat_tool_rounds`), which is a chat's (see [Tool calling playground](tool-calling.md#rounds-of-tureens-tools-in-a-chat)), and **Compact Limits** has **Autocompact in chats** (`chat.autocompact`), a chat's too (see [Compact](chats.md#compact)): an agent's run never reads them, so the tab has no row for them. A [recipe](recipes.md) may lower them for its own runs, but may not bring **Model for Compact**.

**Maximum reply length** has three meanings:

- **Empty, Automatic** (the default, which the row shows as **Automatic**): worked out for each model, as the least of the most the model writes in a reply (where its details say: OpenRouter, the Vercel AI Gateway, the OpenAI platform, Anthropic and Google Gemini give it), a quarter of the context it is loaded with, and 32,768 tokens, the defaults of **Automatic reply share of the context (%)** and **Automatic reply at most (tokens)**. Where the host says neither, the assumed context gives it: 32,000 with 128,000 assumed. On Ollama, where nothing is assumed, the cap is 8192 until the context is known: it is learned after the run's first request, and the cap is worked out again then.
- **0:** no cap is sent, and the host decides. An empty field does not do this: it is automatic. An Anthropic host refuses a request with no cap, so there 0 sends the model's own most, or 8192 where that is not known.
- **A number:** a fixed cap, brought down to the most the model writes where that is lower, so that the host does not refuse the request. It is not brought down to fit the context: a request that does not fit with it is not sent.

A host or model that takes no cap is sent none, whatever the setting. The cap counts in the context's size, so a larger one leaves less room for the run's history.

**What a model reads of one tool's result** follows the context it is loaded with, as the cap does: the least of the share of that context that **Tool result share of the context (%)** gives and **Maximum tool result (tokens)**, an eighth and 32,768 tokens while both are empty. Where the model's context is not known, it is 4,096 tokens, or the maximum where that is lower; it is never under 256. A token is counted as four bytes. A result that is larger is kept under a handle, and the model is given what fits and how to read the rest with **Read Stored Result**. A sub-agent's results are measured by its own model, and a chat's tools by the same two settings (see [Tool calling playground](tool-calling.md#results-of-tureens-tools-in-a-chat)). The file tools and **Fetch Web Page** give a call by the same figure: see [What a tool gives a model](os-agent.md#what-a-tool-gives-a-model). With both settings empty:

| The model's context | What it reads of one result |
| --- | --- |
| 8,192 tokens | 1,024 tokens, 4 KiB |
| 32,768 tokens | 4,096 tokens, 16 KiB |
| 131,072 tokens | 16,384 tokens, 64 KiB |
| 262,144 tokens and more | 32,768 tokens, 128 KiB |
| 128,000 tokens, assumed | 16,000 tokens, 62.5 KiB |
| Not known | 4,096 tokens, 16 KiB |

**A context is assumed** where the host does not say what the model is loaded with or takes, as Inference Manager and some other OpenAI-compatible servers do not: 128,000 tokens, or what **Assumed Context Size (tokens)** says. The run is then warned, compacted and given results by it. It is a guess, so it never ends a run or keeps a request back by itself: a request that seems too long is compacted for, and where that cannot help it is sent, and the server decides. Give such a model its own **Context Size (tokens)** in **Manage Models**, and the run goes by that instead (see [A run in a folder](os-agent.md#a-run-in-a-folder)).

**A context is not known** on Ollama until the model is loaded, where the model's own settings name none and you gave it none. Nothing is assumed there, because Ollama cuts a request that is too long without a word. Until then the last row holds, whatever the two settings say, unless **Maximum tool result (tokens)** is lower. An OpenAI host gives no context in its list of models either, so its models take Tureen's own figures, and a model newer than them a default of 400,000 tokens (see [Hosts and providers](hosts-and-providers.md#openai)).

**A small model has little room.** On a model of about 8,000 tokens, Tureen's instructions and the definitions of the tools a new tab has on take so much of the context that the first request may not be sent: choose the built-in **Small Model** agent, which has few tools (see [Small models on your own computer](small-models.md)). Two results at the limit in one reply still fill much of what is left, so such a run is [compacted](#compact) often, whatever the limit. A result already in the run stays as it was given, also when a setting changes later.

**No limit.** In the window, **Maximum turns** and **Maximum tool calls** are empty until you set them, and the row says **Unlimited**: the run is never asked about that count. **0** tool calls is not empty: it allows none. What still ends such a run is:

- its answer;
- the rules for [stuck runs](#stuck-runs), which hold whatever the limits;
- the other limit, where it is still a number;
- a **Cost budget** or a **Run time limit**, where one is set;
- **Stop**.

Set a **Cost budget** or a **Run time limit** to have one of them end a run you leave alone. Where you empty a limit yourself and neither is set, a warning under the row, in Preferences and on the tab, says: **Neither a cost budget nor a run time limit is set. With no limit here, a run ends only by its answer, another limit, the rules for stuck runs or Stop. A cost budget counts nothing on a host that gives no price.** Such hosts are OpenAI, Anthropic and Google Gemini: set a run time limit there. A sub-agent of a run with unlimited turns still ends with its run. A recipe, and an agent imported from elsewhere, may only lower a limit, so neither can bring **Unlimited** where your setting is a number.

At a turn or call limit you set, or when the budget is spent, the run asks on a **Limit reached** card, for example, with **Maximum turns** at 50, **This run has reached its limit of turns: 50. Allow 50 more?** **Allow More** grants as many again, or for the budget as much again; **Finish Here** ends the run, completed, with the last reply that said something as its answer. Not answered in time, the run ends at the limit the same way.

### Run time limit

**Run time limit** is empty, no limit, unless you set it. It counts the time the run worked, every agent of it together, from the run's own record: from the start of each stretch of work to its end, the one under way counted to now. The time between, while the run waits for your answer or is paused, is not counted; a run that waits for its [sub-agents](#sub-agents) is working. It counts this run alone, not the session's other runs.

- **Met between turns.** It is checked before any agent's next request. Nothing is cut in the middle: a request or a command under way ends by its own limit, so a run can pass the time limit by as long as that takes.
- **Asked about once,** as the run's: **This run has reached its time limit of 30 minutes. Allow 30 more?** **Allow More** gives as many minutes of further work as the setting, counted from where the run stands.
- **Unlike the other limits, it fails the run:** **Finish Here**, a question not answered in time, and a run with nobody to ask end it failed, **This run reached its time limit of 30 minutes.**, and stop every sub-agent. A run out of time has no answer it stood behind. `tureen run` then ends with status 4.

`tureen run --max-minutes N` lowers it for one run (see [Command line](command-line.md#run)), and a [recipe](recipes.md#what-a-recipe-may-change) may lower it for its runs.

### A reply cut off at its length limit

A reply cut off at its length limit while the model was writing a tool call has no call run, and the model is told so; cut off a second time, the run fails.

After a reply that is only reasoning, cut off at its length limit before the model answered or called a tool, the model is told the same way, and asked to reason briefly, then answer or call a tool. A second such reply in a row fails the run, and the turn and the run say why, for example **The model’s reply was cut off at its length limit of 8192 tokens while it was still reasoning, even when told so. Raise Maximum reply length, or turn thinking off for this model.** The number is the cap that was sent; where none was sent, the words say the host cut it off. Where the reasoning held tool calls written as text, the words add that Tureen does not run them: nothing written in a model's reasoning is ever run. `tureen run` prints the same words and ends with status 1.

## Cost and context

On a [ChatGPT plan](hosts-and-providers.md#chatgpt), **Cost budget** cannot measure or cap usage or credits. Set a run time limit and a turn limit. The context estimate is local. Neither automatic reply caps nor a positive explicit reply cap can be sent. Leave the reply cap on **Automatic** or use zero. Reported token counts are usage figures, never a dollar balance.

Tureen asks before a run uses the plan only where **Ask before each use** is on for that host (see [When Tureen asks before using the plan](hosts-and-providers.md#when-tureen-asks-before-using-the-plan)). A command in a terminal asks every time. Where Tureen asks, your answer covers the run's follow-up turns on the same registration. A planner, sub-agent, summary or tool adding plan use can ask separately, and a run you continue after a restart asks again. Tool approvals, folder grants and limits apply either way. A working run that uses the plan ends when you close the window, unless you allowed it to go on, for the host or in the question. **Stop** and **Sign Out** override that.

The status shows what the run has spent, **Spent so far: $…**, with the budget when one is set. A reply's cost is what the host reports, or its tokens at the prices the model's details list. OpenRouter and the Vercel AI Gateway give one; elsewhere the cost is not known, which the status says, and an unknown cost never stops a run.

**Cost budget does not count a host that gives no cost and lists no prices.** OpenAI, Anthropic and Google Gemini hosts are such hosts: they report no cost with a reply, and their model lists give no prices, so a run on them is never stopped by the budget, whatever it spends. Nor does the budget count a host's web searches, on which Tureen puts no price.

On a host that caches (see [Prompt caching](hosts-and-providers.md#prompt-caching)), each request of a run after the first reads from the cache what the one before it sent, and each reply's figures say how much: **Cached: … tokens**, and **Written to cache: … tokens**. The run's tools, system prompt and earlier messages are sent the same way in each request, so that they can be read from the cache. On an **Anthropic** host, a run that waits more than five minutes loses its cache, unless the host's switch **Keep an Agent Run’s Cache for an Hour** is on: writing then costs 2 times the input's price and not 1.25 (see [A cache kept for an hour](hosts-and-providers.md#a-cache-kept-for-an-hour)).

On a ChatGPT plan, a run keeps [one connection to OpenAI open](hosts-and-providers.md#the-connection-a-run-keeps-open), and each sub-agent one of its own. While it is open, most of each reply's input after the first can be read from the cache. The session's next run from the same window, begun within 10 minutes, takes the connection, so its first reply can gain too. Expect one reply with much less read from the cache after:

- a wait of more than 15 minutes within a run, or more than 10 minutes between two runs;
- **Stop**, which closes the connection;
- a [compact](#compact) or trimmed tool results, and in a chat **Run Again** or an edited message, since the conversation sent then differs from an earlier point on;
- a change of model;
- a run from another window, or a restart of Tureen.

Before each request the run estimates its size from its characters and compares it with the model's context:

| Host | The context compared with |
| --- | --- |
| Ollama | The size the model is loaded with |
| LM Studio | The loaded instance's, else the model's maximum |
| OpenRouter, Vercel AI Gateway, OpenAI, Anthropic, Google Gemini | The model's declared maximum; on the two gateways, the smallest among the model and its [fallback models](hosts-and-providers.md#fallback-models) |
| Inference Manager, other OpenAI-compatible servers | The assumed context, 128,000 tokens unless you change it |

A PDF, which a [recipe](recipes.md)'s file can send, counts by its pages (see [Attaching a PDF](chats.md#attaching-a-pdf)).

On an **OpenAI** host the run also has a request counted by OpenAI before it is sent, where the estimate alone would decide something: a run's first request with a picture or a PDF, and any request the estimate says is nearly full or too large. The count, higher or lower, then decides whether the run is compacted, warned or stopped, and the turn says **This request fills 85% of the model's context, as the host counted it: …**. It is free and asked at most twice a turn, for a sub-agent too; one that does not come within three seconds is not mentioned, and the estimate stands.

The first request that reaches 80% of the context, the default of **Nearly full at this share of the context (%)**, says so under its turn: **This request fills about 85% of the model's context: …**. With [Autocompact](#compact) on, as it is by default, a run is compacted before such a request where there is enough to win, so the warning is seen where there is not. A request that would not fit is not sent, unless the context is only assumed and a compact cannot make it fit.

### Compact

To compact is to replace the older part of a session, in what the model is sent, by a summary the model writes. Nothing is removed: the timeline, the log and an export keep everything the runs did. A run is compacted by itself, before its context is full or when a request does not fit, and a session when you ask.

#### What is kept and what is lost

- **Kept word for word:** the most recent work, and in a run at work its task. A tool call is never parted from its result: both are kept, or both are in the summary.
- **Given again after the summary:** the [plan](planning.md#the-plan) as the agent last wrote it, and [the plan document](planning.md#the-plan-document), whole or, where it is too long for that, as a stored result the agent can read. So are the [skills](skills.md) the agent had loaded, as many as there is room for; the others are named, and the agent can load them again.
- **Lost to the model** is whatever the summary leaves out of the rest. By default, the model that writes is told to copy names, numbers and paths exactly, but it may drop one. What it is told of an agent's session is the setting `agent.summary_instructions`, which you can change (see [Four more instructions](#four-more-instructions)). Say under **What to keep (optional)** what must not be.

#### What a compact costs

A compact is one request to the host of the model that writes, at that host's price; a [rebuild](#rebuild-from-the-full-history) may take several. After any compact, and after old tool results are trimmed, the host's [cache](hosts-and-providers.md#prompt-caching) of the earlier messages starts again once: the next request is charged at the full input price where the host bills cached input lower. The requests after it are shorter.

#### When a compact is made

**By itself, before the context is full: Autocompact.** Before a request that would reach **Nearly full at this share of the context (%)**, 80% by default with the room for the reply counted in, the older part is compacted, and the request is built from the summary. What is kept word for word is a quarter of what the request holds, or less where **Recent work kept word for word (%)** is under 25. With 128,000 tokens assumed a request then comes down from about 70,000 tokens to between 30,000 and 40,000. A sub-agent's run is compacted so too, by the context of its own model.

- **To switch it off,** for every run: **Autocompact in agents’ runs** on the **Tools** page of Preferences; for one session: under **Limits** in the tab's side pane. A [recipe](recipes.md) may set it for its runs. Switched off, a run is only warned of, and compacted when a request does not fit, as below.
- **Its request** goes to the same model, or to the one **Model for Compact** names, and counts toward the run's budget.
- **It does not go round and round.** After a compact the request must first grow by at least twice what a summary may hold. One that could not be made is said in the timeline, **The run went on without the compact.**, and not tried again before as much was added. Where there is too little earlier work to win anything, nothing is asked and the warning stays.
- **Where the context is not known,** as on Ollama before a run's first request, nothing is compacted early.
- **Where the system prompt, the tools and the room for a reply reach that share alone,** no compact could help, and the timeline says so once in a run: **Autocompact does nothing here: …**. Give the model a larger context, switch off tools, or lower **Automatic reply share of the context (%)**.

**Old tool results go first.** Before a run is compacted by itself, for any of the reasons here, large results of tools in the older part, such as a page fetched or a command's long output, are sent as a short line that names the tool and where the result is kept. This asks no model and costs nothing but the host's cache. Where it makes room enough, no summary is made. The agent can read each again, whole, with **Read Stored Result**; a run with that tool switched off trims nothing. Only results Tureen stored are trimmed, of about 1,000 tokens or more, and never the most recent work, an image or a skill's text. How a command ended stays. The timeline says **Old tool results trimmed**, and still shows every result whole. A compact you ask for, one between runs and a chat's trim nothing.

**By itself, when a request does not fit.** This happens with Autocompact on or off. When the next request would not fit, or a host refuses one as too long, the older part of the run is compacted by the orchestrator's own model, or the one **Model for Compact** names, and the request is built again from the summary. The run's own task and the most recent work are kept word for word: about half, the default of **Recent work kept word for word (%)**, of what the context has left once the room kept for the reply, the system prompt and the tools are set aside. The summary is kept short: no longer than the run's reply length, and never more than an eighth of the context.

A run is compacted once for a request. When the request still does not fit, or there was nothing older to compact, the run ends, completed, with its last reply that said something as its answer and words saying why. Where the context is only assumed, the request is sent instead, and the run ends that way only if the server refuses it.

**When you ask,** with **Compact…** in the tab's menu, **More Actions**, before a long session gets slow, costly or vague. The dialog says how much the next request would hold, and what share of the model's context that is. Under **What to keep (optional)** you can write, in up to 2,000 characters, what the summary must not lose. `tureen history compact` asks for the same from a terminal (see [history](command-line.md#history)).

- **Between runs** the summary is written at once, by the session's own model or the one **Model for Compact** names. The tab says **Compacting…**, and **Stop** stops it: the session is then as it was.
- **While a run works** the compact is made before the run's next request, and the tab says **Compact waits for the next request…**. Asking again replaces the words you gave. A run that ends, is stopped or comes to wait for an answer first makes none, and the timeline says so. A sub-agent's own history is not compacted this way.
- **What is kept** word for word is a quarter of what the session holds, or less where **Recent work kept word for word (%)** is under 25: you asked for a short request, not for one that just fits.
- **Too little to win:** where the older part is too short for a summary to save anything, the dialog says **There is too little earlier work to compact.** In a run at work the timeline says so, and the run goes on.
- **Compact…** cannot be pressed in a session with no run yet, while a run waits for your answer, or while a recipe's fixed steps run, which ask no model.

#### Undo

**Undo**, under the compact's note in the timeline, takes back the newest compact made between runs. The model is then sent what it would have been sent without it, an earlier summary included where there was one, and the note says **This compact was undone: the model is sent the earlier work again.** It is there until a run of the session begins. A compact made during a run has none, and what a compact cost stays spent.

#### Rebuild from the full history

Each compact summarises the summary before it, so what one left out is gone from the next. Where a summary is in use, the dialog of **Compact…** has the choice **Rebuild from the full history**: the new summary is written from everything the session holds, and not from the earlier summary, which it replaces. It is made between runs only.

- **How many requests:** a history longer than the model that writes can take at once is put to it a part at a time, each with the summary of the parts before. The dialog says about how many that is before you press **Compact**.
- **The cost budget holds.** Before each request but the first, what the rebuild has cost is compared with the session's **Cost budget**, and past it the rebuild ends. As in a run, a cost that is not known never ends it.
- **Stopped, failed or over the budget,** it leaves the earlier summary in use. What its requests cost stays spent.
- **The next request may hold more** after a rebuild than before it, since the recent work kept word for word is worked out for the whole session again. The note says both sizes, and in how many requests the summary was rebuilt.
- **Old tool results already trimmed** are read as their short lines.

#### The model that writes the summary

The session's own model writes every summary, unless **Model for Compact** names another: a cheaper one, or one on this computer. Set it for every session under **Compact Limits** on the **Tools** page of Preferences, or for one session under **Limits** in the tab's side pane, where **The session’s own** goes back to that. It holds for every compact: the ones above, those of sub-agents, and those of [chats](chats.md#compact), which go by Preferences.

- **The conversation is sent to that model's host.** Choosing the model is your consent: nothing asks again, also where the host is paid. The dialog of **Compact…** names the model. Only you can set it: a recipe, or an [imported agent](#export-and-import), that brings it is refused. An agent you save yourself carries it.
- **A model with a smaller context** is sent no more than it holds: long messages are shortened to their beginning and end, and if that is not enough, messages in the middle are left out. The timeline then says **The older part was shortened to fit that model’s context.** The summary is never longer than the session's own model can hold.
- **Its own settings load it,** not the session's. On Ollama give it a **Context Size (tokens)** in **Manage Models** where its details name none: without a known size it is not asked.
- **Where it cannot write the summary,** the session's own model does, once, and the timeline says why: the host is gone or does not answer, the model is not there, it is not among the allowed models, its context is not known, or its request fails.
- **The cost** is the session's, at the prices of the model that wrote.

#### What you see

**In the timeline,** a compact is a step, **Compacting earlier work**, with a note, **Earlier work compacted**, of how much it shortened, and **Show the summary**. One you asked for, or Autocompact made, also says how much the next request holds and how much it held. Where another model than the session's own wrote the summary, it is named. A compact is not a turn. In a run its cost counts toward the run's budget; between runs its cost stands under its step, and only a rebuild is held to the budget. What the tab says of the last run, its state, its plan and its spending, stays that run's.

**When a host refuses a request as too long,** its turn says so in the timeline, and the notice stays there after the run has been compacted and gone on: **The server refused this request as too long for the model’s context.** Above it are the server's own words; under it, the size Tureen went by and where that came from: the host, you, or assumed because the host does not say. **Set Context Size…** opens **Manage Models** at that model, a sub-agent's or the planner's own where it was theirs, with its **Context Size (tokens)** ready to type in. Where the server named its limit in words Tureen knows, that number is filled in. Nothing is set until you apply it, and the next run then goes by it (see [A run in a folder](os-agent.md#a-run-in-a-folder)).

## Stuck runs

A run that repeats itself is stopped, completed, with its last reply as its answer. The timeline says which rule stopped it:

- **Stopped: the same tool call gave the same result four times running.**
- **Stopped: the same tool call failed the same way four times running.** The model is warned once, at the third.
- **Stopped: three replies in a row called no tool and gave no answer.**
- **Stopped: two tool calls took turns six times, with the same results.**

A message you send to the run starts the count again.

## Thinking

Where the orchestrator's model offers a choice of how much it thinks, the agent's row shows **Thinking**, the list a [chat](chats.md) has. It offers what the model takes, of these:

- **Model default**, which a new session begins with: nothing is asked of the model, and it thinks as much as it does by itself, which for many models is not nothing;
- **Off**, for a model whose thinking can be turned off;
- **On**, for a model that can be asked to think without a level;
- **Low**, **Medium**, **High** and **Max**, for a model that takes levels, those it takes.

The list is not shown for a model that offers no choice, or while Tureen does not know what the model offers. The session keeps the choice, and a [saved agent](#saved-agents) may hold it, one imported from a file too.

- **It costs time and tokens.** Thinking takes time, and tokens the host charges for. A run that thinks more may also more often meet the limit on a reply that is only reasoning: see [A reply cut off at its length limit](#a-reply-cut-off-at-its-length-limit). Choose **Off** or a lower level where the task does not need it.
- **A run keeps the level it began with,** and every request of its orchestrator asks for it. A change reaches the next run.
- **A sub-agent on the run's own model has the run's level,** and one on another model thinks as that model does by default, unless the orchestrator chooses a level for it (see [Sub-agents](#sub-agents)).
- **A [recipe](recipes.md)'s run has thinking off,** also as a sub-agent, and so have the summaries [Compact](#compact) writes.
- **A change to a model that does not offer the level** sets the choice back to **Model default**, and says so.

## Speed

Where the orchestrator's model has a fast speed, on some models of **OpenAI** and **Anthropic** hosts, the agent's row shows **Speed**: **Standard**, which a new session begins with, or **Fast**, which answers sooner at about twice the price. The session keeps the choice, and a [saved agent](#saved-agents) may hold it.

- **A cost budget counts nothing on these hosts,** which give no price (see [Cost and context](#cost-and-context)). Set a run time limit or a limit of turns.
- **A run keeps the speed it began with.** A change reaches the next run.
- **The host may answer at standard speed,** and then charges the standard price.
- **On Anthropic, each speed has a prompt cache of its own:** the first request after a change of speed writes the cache once more.
- **Sub-agents, and the summaries [Compact](#compact) writes, are at standard speed,** whatever the run's.
- **A [recipe](recipes.md) runs at standard speed** and may not ask for Fast, and neither may an agent imported from a file.
- **A change to a model without a fast speed** sets the choice back to **Standard**, and says so.

## Reply detail

Where the orchestrator's model takes it, on most models of **OpenAI** hosts, the agent's row shows **Reply Detail**: **Automatic**, which a new session begins with and which leaves it to the model, or **Low**, **Medium** or **High**, which ask the model for shorter or fuller replies. The session keeps the choice, and a [saved agent](#saved-agents) may hold it, one imported from a file too.

- **A run keeps the detail it began with.** A change reaches the next run.
- **Sub-agents have the run's,** each where its own model takes it.
- **The summaries [Compact](#compact) writes and a [recipe](recipes.md)'s run are at Automatic,** whatever the session's.
- **A change to a model that does not take it** sets the choice back to **Automatic**, and says so.

## Sub-agents

A *sub-agent* is another agent of the same run, which the orchestrator starts itself, to work on a part of the task while it goes on with the rest. It has a task of its own, its own turns, and the orchestrator's tools or fewer. Its work is kept in the run, under the call that started it, and the run has one entry in the history.

| Tool | Name | What it does |
| --- | --- | --- |
| **Start a Sub-agent** | `spawn_agent` | Starts a sub-agent on a task, or on a [recipe](recipes.md#a-recipe-as-a-sub-agent), and answers at once with its id and name: one the call gives, or `agent-1`, `agent-2` and on |
| **Wait for Sub-agents** | `wait_agent` | Waits until one of the sub-agents it names, or any, has ended, at most 60 seconds unless the call asks for up to 600, and gives each one's state and turns, and the answer of one that ended |
| **Send to a Sub-agent** | `send_input` | Gives a sub-agent more to do. A working one takes it at its next step, or at once where the call asks to interrupt it; one that has ended starts again on its own work so far |
| **Close a Sub-agent** | `close_agent` | Stops a sub-agent and ends it for good: nothing more is sent to it |
| **List Sub-agents** | `list_agents` | Lists the run's sub-agents with each one's state and turns |

- **What it begins with.** A sub-agent sees nothing of the run but its task. Its tools are the orchestrator's that are switched on, or fewer that the call names. It works in the same folders, under the same approval settings, rules, folder trust levels and sandbox. The orchestrator may give it its first steps with its task (`plan`), and the session's plan document to read (`plan_document`), which it cannot change (see [Sub-agents' plans](planning.md#sub-agents-plans)).
- **The orchestrator chooses its model,** as it starts it. The call may name a role, whose bound model the sub-agent then has, or a model, by its host and its name, among those the run may use (see [A model the agent names](#a-model-the-agent-names)). Where it names neither, the sub-agent has the orchestrator's own model.
- **It chooses how much the sub-agent thinks** too (`thinking`): `default`, `off`, `on`, `low`, `medium`, `high` or `max`, as under [Thinking](#thinking).
  - A level the sub-agent's model does not take is refused, in words that tell the orchestrator which it takes. Nothing is asked of you and nothing is started. Where Tureen cannot learn what the model takes, any level but `default` is refused.
  - Where the call names none, a sub-agent on the orchestrator's model has the run's level, and one on another model thinks as that model does by default.
  - It may be higher than the level you chose for the agent. What bounds the cost holds as ever: the cost budget, the models the run may use, and the question before a paid host is used.
  - It is set as the sub-agent starts. Sending it more to do (`send_input`) does not change it.
  - A [recipe](recipes.md#a-recipe-as-a-sub-agent)'s sub-agent has thinking off, and a call that names a level with a recipe is refused.
- **On a paid host,** starting a sub-agent, or sending one more to do, is asked about as a call to a paid host is, by **Paid hosts**, also where its model is the orchestrator's own. The question of a start names its model and its thinking.
- **Its answer** is its last reply that said something. It is kept under a handle, such as `text#3`, and given to the orchestrator, cut to fit where it is long; the handle passes it on whole to another call.
- **What it cannot do.** A sub-agent cannot start sub-agents of its own: it is never offered these tools. You cannot write to it: what you send the run goes to the orchestrator.

### Switching them on

The five tools are one switch, **Sub-agents** (**The agent may start other agents and give them work.**), under **Sub-agents** in the tab's side pane. It is on in a new session. `tureen run` without `--tools` has them, as a new session does. While the switch is on, the recipes the session's sub-agents may run are listed under it, under **Recipes sub-agents may run** (see [A recipe as a sub-agent](recipes.md#a-recipe-as-a-sub-agent)).

**A session from an earlier version** keeps the tools it had. A session of the kind that was called Conductor, or an unsent draft of one, that named no tools of its own still has what it had then: Tureen's own tools and the plan, with no file tool and no sub-agents, until you switch them on. Tureen marked such sessions and drafts as it upgraded its database to version 37 (see [Schema history](data-and-upgrades.md#schema-history)). A session that named its tools keeps them, as any does.

**Agents at once** (`limits.agents_at_once`, 3), on the **Tools** page of Preferences and under **Limits** in the tab's side pane, among the **Run Limits**, is how many sub-agents of a run may work at the same time, from 1 to 8. One more is refused, in words that tell the orchestrator to wait for one to end.

### In the timeline

Each sub-agent is a group under the call that started it, headed by its name, its recipe's where it runs one, its model and its thinking, such as **links · gpt-6-luna · Thinking: Low**, with its state and its turns. A sub-agent of a run from before Tureen kept its thinking says its model alone. Its state is **Working**, **Waiting for an answer**, **Waiting**, **Ended**, **Failed** or **Stopped**. While it works, its group has **Stop**, which stops that sub-agent alone: the orchestrator is told and goes on. Its task, and what the orchestrator sends it later, are small notes headed **Sent to …:**, and its ending is noted **… ended and the agent was told.** The run's line says how many sub-agents there are and how many work, such as **3 sub-agents, 1 working**. The [Activity window](#the-activity-window) lists the sub-agents of a command's newest run the same way, with **Stop**.

### Questions

A sub-agent's calls are decided as the orchestrator's are, and asked about the same way. Its question names it: **Sub-agent …: …**, its name and then the question, on the card, in a notification and on the terminal of `tureen run`. When any agent of the run asks, the others come to a stop at their next step, and the run waits for your answer: the one that asks says **Waiting for an answer**, the others **Waiting**. Answered, each goes on. **Allow for This Run** covers every agent's later calls; **No** refuses that call alone, and that sub-agent reads the refusal. With nobody to ask, a sub-agent's call is refused as the orchestrator's would be.

### How the run ends

The orchestrator is told when a sub-agent ends, fails or is stopped, once for each ending and before its next request, unless it learned of it by waiting or closed it itself. **The run waits for its sub-agents:** a reply of the orchestrator's with no tool call, while a sub-agent works, does not end the run. The reply is kept, the run waits for the next sub-agent to end, and the orchestrator is told and asked again. The run ends on such a reply once no sub-agent works.

**Pause** brings each sub-agent to a stop at its next step too, and **Continue** carries each on. A run that waits for an answer, or is paused, goes on with its sub-agents after Tureen's background service restarts; one that was working then is closed as interrupted, as every run is. When the run ends, is stopped, or fails, each sub-agent still working is stopped.

### Limits over the run

**Maximum tool calls**, **Cost budget** and **Run time limit** are the run's: every agent's calls, cost and time count together, and each is asked about once, as the run's. **Maximum turns** is each agent's: a sub-agent has the setting's number of turns afresh, and at that limit it ends with what it said last, never asked about. Starting a sub-agent is a tool call, and counted; a wait that came back with nothing ended is not. The budget is checked before each request, so requests already under way in other agents can pass it, each by at most what one request costs.

### Agents on one local model take turns

Tureen sends each agent's requests as they come, side by side, and holds none back. A model server on one machine, such as Ollama or LM Studio on your computer, usually answers one request at a time: the others wait their turn. **So sub-agents on one local model do not get the work done sooner than one agent would.** They take turns on the one model, and the time each waits counts toward **Run time limit**. Sub-agents save time only where they run on different hosts, or on a host that answers several requests at once.

### In one folder

The agents of a run with a working folder share its folders: their changes of files and their commands wait their turn as one agent's do, and a `write` over a file that changed since its agent read it is refused, as in any run. See [Agents in one folder](os-agent.md#agents-in-one-folder).

## The plan

The orchestrator may write its plan as a document, with **Write a Plan** (`write_plan`), which you read in a window of its own and comment on, and keep a short list of the steps of its task, with **Keep a Plan** (`update_plan`), which it marks as it goes. Both are under **Plan** in the tab's [side pane](#the-side-pane), and a later run of the session carries them on. With **Plan first** (`approval.plan_first`) on, a run reads and plans before it changes anything, and goes on once you approve the plan; the role `planner` may name a model of its own for that part. The orchestrator may also ask you a question with options to pick from, with **Ask a Question** (`ask_user`). All of it, sub-agents' plans and the command line among it, is on its own page: [Planning](planning.md).

## Session settings

**Models**, **Asking** and **Limits**, in the tab's [side pane](#the-side-pane), set what this session's runs may do. Before the first run, what they hold is kept with the draft and sent with it.

- **Roles**, on **Models**: a host and model for each role, for this session only. **Default** keeps the binding from Preferences, which the row names.
- **Allowed Models**, on **Models**: **Only These Models** (**This session may use only the models chosen here.**) limits the session to the hosts and models you add with **Add Model** (**Every model** of a host, or one model). The list can only narrow the models Tureen allows; by default every model of every host is allowed.
- **Asking**: when to ask for this session's calls, by class: **Paid hosts**, **Reading**, **Writing files**, **Running commands**, **Network access** and **Web search by the host**, each **Allow Without Asking**, **Ask Once per Run** or **Ask Every Time**. A session may set these looser or stricter than Preferences. In a run with a working folder, a change to a file in a granted folder is asked about by the folder's trust level instead of **Writing files** (see [Granting a folder](os-agent.md#granting-a-folder)).
- **Limits**: each of the [limits](#limits), for this session's runs, higher or lower than in Preferences. A row shows what the session's runs go by. One you change is the session's own, whatever Preferences says later, until **Reset to Default** on its row gives the session what Preferences says again. The warning under an **Unlimited** row goes by the session's own cost budget and time limit where it has them, and by Preferences' where it does not.

Refusals, **Never Allow** rules, those of the session's project among them, the allowed models and the limits always hold.

## Saved agents

A *saved agent* is a name, a few words of description, and what a tab is set to, kept to be chosen again in a new tab. It holds:

- the orchestrator's **Model**, or none, where the tab used the model bound to the role `orchestrator`;
- **Thinking**, where it is not **Model default**, **Speed**, where it is **Fast**, and **Reply Detail**, where it is not **Automatic**;
- the **Instructions**, where the tab has its own;
- **Memory**, where it is switched off (see [Memory](#memory));
- the tools switched on under **Tools** in the tab's side pane, and **Plan tool**, **Ask a Question** and **Sub-agents**, where they differ from a new tab's;
- the recipes sub-agents may run, by their names;
- what **Skills** in the tab's side pane says of [skills](skills.md#choosing), by their names;
- the session's **Roles** and **Allowed Models**, and its own settings, those under **Asking** and **Limits** and its [four more instructions](#four-more-instructions) among them.

**It holds no folder and no task.** The working folder and the further folders are chosen in the tab each time, and a task kept with its settings is a [recipe](recipes.md).

**A program outside Tureen can start a saved agent** only once you allow that agent on the **MCP Clients** page of Preferences, where you choose its folders: see [Starting an agent](mcp-server.md#starting-an-agent).

### Saving one

**Save as Agent…**, in a tab's **More Actions** menu, asks for a **Name** and a **Description**, and keeps the tab's settings as a new agent: **Agent saved**. A name another agent has, whatever its case, is refused, and so are **Agent** and **Small Model**, the built-in agents' names, in English or in the language Tureen runs in. An agent you had already named so keeps its name. The tab then names the new agent.

### Choosing one

The drop-down in the agent's row offers the two built-in agents first, **Agent** and **Small Model**, then each saved agent by name. **Small Model** is for a small model on your own computer: five file tools, short instructions, no skills and lower limits, as [its page](small-models.md#the-small-model-agent) says. **Choosing one copies its settings into the tab** and asks nothing: its model, Thinking, instructions and tools, the recipes its sub-agents may run, and the session's roles, allowed models and settings. The folders and the task are never touched. An agent that names no model gives the tab the model bound to the role `orchestrator`, its own binding first. Choosing **Agent** puts back a new tab's settings, and with either built-in agent the model chosen stays. What a choice could not copy is said in a line over the folders:

- **The agent’s model, …, is not here, so the model chosen stays.**, where its host does not list that model;
- **Left out, as no saved prompt recipe has its name: ….**, where a recipe it names was renamed or deleted since it was kept.

The drop-down is off while a run is sent, while the tab loads, and while the session's settings or the tools are being read.

**It is a copy.** The session keeps which agent it took its settings from, and when that agent was last changed, but a later change to the agent never reaches it by itself:

- **A mark,** • after the drop-down (**This tab’s settings differ from the saved agent’s.**), shows while the tab's settings differ from the agent's as it is now. **More Actions** then offers **Save Changes to “…”**, which keeps the tab's settings in that agent; **Save as Agent…** keeps them as another. **Agent** and **Small Model** have no mark, and cannot be changed, renamed or deleted.
- **Changed since:** a line over the folders says **“…” has changed since this tab took its settings.**, with **Use Its New Settings**, which copies the agent in again as it is now. A rename, or new words of description alone, is taken quietly, with no line.
- **Deleted:** the line says **“…” was deleted. This tab keeps the settings it took from it.**

**Its settings become the session's own,** as those under **Asking** and **Limits** are, so they may be looser than Preferences, as a session's may. An agent saved in the window holds what you set; one imported is checked against Preferences as it is imported, and not again: a setting made stricter in Preferences later does not change the agent, and choosing it gives the session the agent's value.

### In the sidebar

While there are saved agents, the Agents sidebar has an **Agents** section above **Recipes**, listing them by name with their descriptions. Clicking one opens a new tab with it chosen. Its menu (**Agent actions**) has:

- **Rename…** (**Rename Agent**), refused as a new agent's name is;
- **Duplicate**, the same settings under a free name, **… (Copy)**, then with a number;
- **Export…**, below;
- **Show as Diagram**, a picture of the agent with its model, its tools and the servers and recipes it uses: see [A diagram of an agent or a run](diagrams.md#a-diagram-of-an-agent-or-a-run). For **Agent** and **Small Model**, which are not in the list, choose the agent in a tab, then **Show Agent as Diagram** in **More Actions**;
- **Delete…**, asked first: **Permanently delete the agent “…”? Sessions made from it keep their settings.**

The tab bar's **+** becomes a split button while there are saved agents: its arrow (**Saved Agents**) lists them, each opening a new tab with it chosen. With no tab open, the section's page lists them under **New Agent** too.

### Export and import

**Export…** saves the agent's document as a `.json` file, offered under its name. **Import…**, at the top of the Agents sidebar, is a menu of **Import Recipe…** and **Import Agent…**. An agent's file is read as a recipe's is: one that is not text in UTF-8, not JSON, not a JSON object, or larger than 1024 KiB is refused in words. **Import Agent** shows what the file holds before anything is kept, its name, description, model, Thinking, Speed, Reply Detail, tools, Memory, the recipes its sub-agents may run, roles, allowed models, settings and instructions, then **Import** keeps it: **Agent imported**. A file that fails the checks shows each finding by its field, and cannot be imported. The same file is read and checked the same way by [`tureen agents import`](command-line.md#agents), and `tureen agents export` writes the same bytes the window does.

**An agent's file may only narrow and tighten.** Imported, its tools, models and roles must be ones a run may have, and its settings may only make asking more frequent and limits lower than Preferences gives an agent's run from the window and from a command, both. The checks refuse:

- a format other than 1, or a format later than this version of Tureen reads, and a field an agent does not have, a folder, a task or a kind among them;
- a name that is empty, longer than 100 characters, more than one line, begins or ends with a space, or is not in Unicode's composed form (NFC); one another agent has, whatever its case; and **Agent** or **Small Model**, in English or in the language Tureen runs in: **name: Agent is a built-in agent’s name. Choose another.**;
- a tool that does not exist here, a recipe for its sub-agents that is no saved prompt recipe here, a setting a session may not hold or one looser than Preferences, a model or an allowed model Tureen does not allow, a role that does not exist or is bound to a model the agent may not use, and a host that does not exist;
- **Speed** set to Fast, which costs about twice as much: choose it in the agent after importing it;
- a document larger than 256 KiB, and the hidden characters and nesting a [recipe](recipes.md#import-and-export) may not hold.

**Host ids are your Tureen's own,** made at random as each host is added, so an agent that names its model, binds a role or names allowed models is refused on another computer, **target: names a host that does not exist.**, unless that field is changed or removed first. A [recipe](recipes.md#the-file-format-1) has the same limit.

### Known limits

- **A session keeps the model an agent set only once a run has been made in it,** as with any model chosen in a tab. Reopened before another run, the tab shows the model of the session's newest run, and the mark.
- **A recipe the agent names that the tab cannot run is kept as chosen,** such as one that works in a folder, in a tab with none, but the session keeps only those its run could run. Reopened after such a run, the tab shows the mark.

## History

The Agents sidebar lists the section's sessions under **Saved Agent Runs**, those in a project in a group of that project, as in every section (see [History and the sidebar](chats.md#history-and-the-sidebar)), with the search, pinning, renaming and deleting the other sections have, and exports them as Markdown or JSON. A run started with `tureen run --save` is listed there too. While there are saved agents, the sidebar also has an **Agents** section (see [Saved agents](#saved-agents)), and while recipes exist, a **Recipes** section (see [Recipes](recipes.md)).

A symbol at the end of a session's row says how its newest run stands: waiting for you, paused, working, queued, or failed or finished and not read yet (see [History and the sidebar](chats.md#history-and-the-sidebar)).

**Four runs work at once,** of all sessions together. A further one is queued, and begins in the order it was sent. Until it does, the line that says what the run does reads **Queued: 2 runs begin before this one.**, or **Queued: this run begins as soon as one at work ends.** Runs that wait for an answer or are paused do not count among the four. The button beside the menu [lists what waits for you, what works and what is queued](chats.md#what-waits-and-what-works), from every section.

## Notifications

Tureen tells the desktop when something needs you or has finished. Four switches under **Notifications** on the **General** page of Preferences control them:

| Switch | Default | When |
| --- | --- | --- |
| **A run waits for an answer** (`notify.approval`) | On | A question whose tab is not the one shown, or whose window is not focused, or asked with no window open. Switched off, a question nobody can see is closed unanswered at once |
| **A run finished** (`notify.run_finished`) | On | An agent's run that worked ten seconds or more and ended while the window was not focused, and any run that ended after the window was closed |
| **A reply finished** (`notify.reply_finished`) | Off | The same for a chat, decision or image reply |
| **An agent sends a message** (`notify.agent_message`) | On | An agent tells you something in the middle of its work, with **Send Notification** (see [Tools](#tools)). Switched off, no agent has the tool |

A question's notification, **A Run Waits for an Answer**, goes away once the question is answered or closed. Every notification has one action, **Open**, which shows the session in Tureen. Nothing is approved from a notification: the question is answered on its card. A run that waits for the window is also in the list of [the button beside the menu](chats.md#what-waits-and-what-works), whether or not a notification was sent.

While a window is open, the window sends the notifications. With no window open, Tureen's background service sends them, and keeps running while a question waits, until it expires. With no notification service on the desktop and no window open, a question nobody can see is closed unanswered at once.

In the Flatpak on GNOME 50, a reply that finished with nobody attached and a run waiting for an answer each gave a notification with the window closed, and clicking each opened Tureen at that session.

### With the window closed

Quitting with runs working asks first: **Quit** leaves them working in Tureen's background service after the window closes, and **Stop and Quit** stops them; closing a tab stops its working run, as above. One that uses a ChatGPT plan ends with the window even at **Quit**, unless you [let it go on](hosts-and-providers.md#when-tureen-asks-before-using-the-plan). A run working when the background service is ended, as at a logout or a shutdown, is closed as interrupted, and says so. In the Flatpak, `flatpak kill` ends it with no chance to close its runs: a run it cut off shows as failed, interrupted, at the next start. An install alone leaves the background service and its runs going. Starting Tureen after an update, or after another build of the same version was installed, takes the background service over: a run working then is closed as interrupted, and says by which, while one waiting for an answer stays as it waits. A command of a later version, or of another build, asks it to make way only when nothing is using it ([Another version running](command-line.md#another-version-running)). In the Flatpak, GNOME's Background Apps list did not show Tureen while its background service worked with the window closed (GNOME 50 with xdg-desktop-portal 1.21.1).

## Who may answer

A run's question is answered by Tureen's window, or by the command that started the run. Another command, or another program connected to Tureen, is refused, and the question stays open. After the background service restarts, only the window may answer. Stopping, steering and pausing are not limited this way.

## The Activity window

**Activity**, in the main menu, or **Show Activity** in the list of [what waits and what works](chats.md#what-waits-and-what-works), opens a window listing what commands did, apart from the history: each session's title, what ran (**Chat**, **Decision**, **Image**, **Agent Run** or a tool's title), **From a command**, when it started, how its newest run ended or that it waits, and what it cost. The newest is first; **Show more** loads older ones. The list follows runs as they move.

A row opens its session read-only, with the newest run's [sub-agents](#sub-agents) listed above its timeline, each with **Stop** while it works. **Keep in History** moves it into its section's history (not for a single tool call), and **Delete** removes it. **Show as Diagram** draws the newest run of an agent or a recipe, once it has ended (see [A diagram of an agent or a run](diagrams.md#a-diagram-of-an-agent-or-a-run)). A command's run that waits for the window, started with [`--ask-window`](command-line.md#approval), shows its question here on the same large card, and an answer here goes back to the command.

The sessions of programs that use Tureen's tools over MCP are listed here too, **From an MCP client**, and a call of theirs that waits for an answer shows its question on the same card: see [MCP server](mcp-server.md#approval). An agent of yours that such a program started is listed as an **Agent Run** of its own, and its card says whose it is, such as "example-client started Reviewer, which asks:": see [Starting an agent](mcp-server.md#starting-an-agent).

The foot says how long the activity is kept, from the setting **Keep activity for (days)** (see [The activity](command-line.md#the-activity)).

## Session links and desktop actions

A link `tureen://session/ID` opens that session in Tureen, starting it if it is not running; a command's session opens in the Activity window. A link only shows a session: it never sends, runs, answers or changes anything. A notification's **Open** works the same way.

Right-clicking Tureen's icon offers **New Chat**, **New Decision**, **New Image**, **New Agent** and **Quick Ask** (see [Quick ask](desktop.md#quick-ask)). Both are described with the command line, in [Session links and desktop actions](command-line.md#session-links-and-desktop-actions).

## Not built yet

- A limit for one sub-agent: a budget, a time limit or tool calls of its own.
- Sub-agents of a sub-agent.
- Writing to a sub-agent yourself: what you send a run goes to the orchestrator.
- A sub-agent kept as a session of its own, and one given a copy of the orchestrator's work so far.
- Editing a call's arguments on its approval card.
- An Approve button on a notification.
- Editing the built-in agent's defaults, **Agent**'s, in the window: its instructions are the setting `agent.system_prompt`, which is not shown in Preferences.
- A recipe that names a saved agent in place of its own settings, and a saved agent as a sub-agent's kind.
- A session that follows its saved agent: a session keeps a copy, and takes a later change only with **Use Its New Settings**.
