# Agent runs

The **Agents** section gives a model a task to work on with Tureen's own tools, and with the tools of [outside MCP servers](mcp-client.md) you choose. The model, called the *orchestrator*, works in turns: it calls tools, reads their results and carries on until it answers, is stopped or reaches a limit. Each call is checked by the same approval settings and rules as a chat's tool calls, and the ones that must be asked about wait for your answer.

A finished run can be saved as a [recipe](recipes.md) and run again with other values. The same runs can be started from a terminal or a script with [`tureen run`](command-line.md#run).

A **New Agent** session also works on your files, in folders you grant it: it reads, writes and edits files, runs commands and uses git. It is described on its own page, [Files, commands and git](os-agent.md).

## Tools

An agent's run can use Tureen's own tools:

| Tool | Name | What it does |
| --- | --- | --- |
| **List Models** | `list_models` | Lists the models the run may use, of one kind, or the knowledge collections |
| **Generate Text** | `generate_text` | Asks another model for text, optionally as JSON that fits a schema |
| **Decide** | `decide` | Asks a decision model questions about a text or an image |
| **Generate Image** | `generate_image` | Makes images with an image model |
| **View Image** | `view_image` | Shows the orchestrator an image |
| **Search Collection** | `search_collection` | Finds passages in a [knowledge collection](knowledge.md) |
| **Fetch Web Page** | `fetch_url` | Reads a web page |
| **Web search by the host** | `web_search` | Lets the model's host search the web as the model answers, on Anthropic and Google Gemini hosts |

It can also use the tools of outside MCP servers you added in Preferences, chosen for each session: see [Outside MCP servers](mcp-client.md). Their calls are asked about by each server's trust level. A New Agent run also has the tools that list, search, read, write and edit files, run commands and use git, in the folders you grant it: see [Files, commands and git](os-agent.md). What a tool makes, such as a text or an image, is kept under a handle like `text#1` or `image#2`, which later calls can use.

An agent's run also has tools of its own, which work on the run itself rather than on anything outside it: **Keep a Plan** (`update_plan`), with which the orchestrator keeps a list of its steps (see [The plan](#the-plan)), and five tools that start other agents of the run and work with them (see [Sub-agents](#sub-agents)). They are switches of their own in the session's **Tools**, and are never offered in a chat, to a recipe's run, or to a program that uses [Tureen's MCP server](mcp-server.md).

### Web search by the host

**Web search by the host** is not run by Tureen: the orchestrator's host runs each search as the model answers, where the host is an Anthropic or Google Gemini one and the model can search. It is off in a new session; switch it on under **Tools**. A [recipe](recipes.md) may name it, `web_search`, like any tool, and it is used only where the session has it on.

- **Asked once for the run,** before the first request that offers it, as **Network access** says, since no one search can be stopped to ask: **Allow … to search the web as the model answers, in this run? The host charges for each search beside the tokens.**
- **Counted.** Each search the host made is written to the run after the reply, as a call with its query and what it found, and counts against **Maximum tool calls**. One request may make at most five searches, or as many as **Maximum tool calls** where it is lower; once the count is spent the search is not offered again, and a reply that made more searches than were left has them all counted.
- **Not counted:** a reply stopped, or one that failed before its end, has its searches neither counted nor written to the run, though the host may still charge for them; a request tried again may search again.
- **Never** for an outside client of [Tureen's MCP server](mcp-server.md), nor from `tureen chat --tool`.
- The host charges for each search beside the tokens: see [What each company keeps and sees](hosts-and-providers.md#what-each-company-keeps-and-sees) for each company's price and where the words of a search go.

## Starting a run

**New Conductor** (Ctrl+Shift+C, or the main menu) opens an Agents tab. *Conductor* is one of the two kinds of agent session. **New Agent**, in the main menu or the **+** button in the section's sidebar or tab bar, opens the other, whose runs work in a folder: see [Files, commands and git](os-agent.md#a-new-agent-run). With no tab open, the section offers both, each with a line saying what it is.

1. Describe the task in the entry at the bottom: **Describe the task for the orchestrator.**
2. Choose the **Orchestrator**'s host and model. It must be a model that can call tools, unless every tool is switched off.
3. Open **Tools** to switch tools off or on for this session. All of Tureen's tools are on in a new session but **Web search by the host**, and no outside server's tool is: each server's tools are in a group of their own (see [Choosing tools in a session](mcp-client.md#choosing-tools-in-a-session)). Below them, **Plan** is on, and **Sub-agents** is on in a New Agent session and off in a Conductor session.
4. Click **Run**, or press Enter in the task.

The tab is split in two by a handle you can drag: the run above and the task with its settings below, each with half of the height to begin with. The settings between the task and **Run** scroll, so the task and **Run** stay in view.

The run's turns appear above the task as they happen. Each turn is a heading, **Turn 1**, **Turn 2** and so on, with the orchestrator's text and a card for each tool call: its title, the role, host and model it used, its arguments (collapsed), and its result drawn as the tool's own result, such as a decision's answers, an image, a list of passages or text. A turn that showed nothing says under its heading what happened instead: the reply held only reasoning and the model was asked again, the reply was empty and the model was nudged, the reply was cut off as the model reasoned and the model was told, or the request failed.

A call to **Generate Text**, **Decide** or **Generate Image** has a button to open what it asked in a tab of its own: **Open as Chat**, **Open as Decision** or **Open as Image**. The new tab holds a draft with the prompt (or the text and questions) and the model; nothing is sent.

**Thinking** appears below the orchestrator for a model whose thinking can be switched off. It is off unless you switch it on.

Clicking **Run** again in the same tab, once a run has ended, adds another run to the same session. The model is sent the earlier tasks, with their calls and results, as a chat's earlier turns are sent.

The orchestrator is told a fixed set of rules about tools and handles, the roles and the models it may name, and then the text of the setting `agent.system_prompt`. That setting is not shown in Preferences. `tureen run --system` and a prompt recipe's system prompt replace it for one run.

## While it works

The status under the timeline says **Working…**, **Waiting for an answer**, **Paused**, **Complete**, **Failed** or **Stopped**.

- **Tell the orchestrator something** sends a message to the working run (**Send Message**). It is read at the next point between turns, after the current round of tool calls, and the model sees it as your message. It goes to the orchestrator, never to a [sub-agent](#sub-agents).
- **Pause** stops the run at the end of its current turn (**Pausing after this turn…**). **Continue** carries it on from where it was, also after Tureen or its background service restarts. A pause does not expire.
- **Stop** ends the run. What was already said is kept.

Closing the tab stops a working run. A run that waits for an answer keeps waiting, and the question can be answered when the session is opened again.

On an Anthropic host, a request the model declines ends the run at once, failed, with **The model declined to answer.** or the same words with the host's category, unless the host let another model answer (see [A request the model declines](chats.md#a-request-the-model-declines)). It is not asked again.

## Approvals

A call the approval settings or rules do not allow by themselves waits for you on a large card in the timeline, **Approval needed**. The card shows the tool, the question (for example **Allow Fetch Web Page to reach example.com?**), the class of the call in words (such as *reaches the network* or *uses a paid host, which may cost money*), the address, model and host where the call has them, the arguments as JSON, which cannot be edited, and the time it must be answered by (**Answer by …**). A New Agent's cards for a file's change, a command and a git operation show no arguments: they show the file and its diff, or the command whole with its folder, its time limit and where it would run (see [Files, commands and git](os-agent.md#the-tools)).

| Button | What it does |
| --- | --- |
| **Allow Once** | Runs this call |
| **Allow for This Run** | Runs this call and every call like it for the rest of the run, without asking again |
| **Always Allow** | Runs it and keeps a rule, so calls of this tool are not asked about again |
| **Always Allow This Site** | In place of Always Allow for a call that reaches an address: keeps a rule for that site |
| **No** | Refuses this call. The model reads the refusal and carries on |
| **Never Allow** | Refuses it and keeps a rule that refuses such calls from now on |
| **Stop Run** | Ends the run |

A call to an address on this computer or your local network is asked about every time: its card says so and offers only **Allow Once** and **No**. Rules made with **Always Allow** and **Never Allow** are listed and removed in Preferences, on the **Tools** page under **Rules**.

When several calls of one turn wait, each card keeps your choice (**Chosen: …**) until every question of the turn has an answer, and then they are sent together. If another window, or the command that started the run, answered first, the card shows that answer.

A question waits for the setting **Approval wait (seconds)** (`approval.wait_seconds`, 300 unless changed, on the **Tools** page of Preferences). Not answered by then, it is closed as **Not answered**, the call is not run, and the run ends: **Stopped: a question about a tool call was not answered.**

### Which model a role uses

Tools that ask another model take a *role*: `writer` (chat models), `judge` (decision models), `illustrator` (image models), `researcher` (embedding models) and `orchestrator` (the model that runs an agent). Roles are bound to a host and model in Preferences, on the **Tools** page under **Roles**, and a session can bind its own (see [Session settings](#session-settings)).

When a call needs a role that has no model, the run asks on a **Model needed** card: choose a host and model from the models the run may use, then whether the choice holds **For this run** or **For this session**, and click **Use**, or **Stop Run**. The orchestrator's own model is never asked for this way: the tab names it.

## Limits

| Setting | Default | What it limits |
| --- | --- | --- |
| **Maximum turns** (`limits.max_turns`) | 12 | Requests to the orchestrator in one run. A retry after a failed request, the re-ask after a reply of reasoning alone, the nudge after an empty reply and the note after a reply cut off as the model reasoned each count as a turn |
| **Maximum tool calls** (`limits.max_tool_calls`) | 20 | Tool calls in one run |
| **Cost budget** (`limits.cost_budget`) | None | What a run may spend on paid hosts, in US dollars, of the replies whose cost is known |
| **Run time limit** (`limits.max_minutes`) | None | Minutes a run may work. Time spent waiting for an answer does not count |
| **Tool calls at once** (`limits.parallel_tool_calls`) | 2 | Approved calls of one turn that run at the same time |
| **Agents at once** (`limits.agents_at_once`) | 3 | [Sub-agents](#sub-agents) of one run that work at the same time, from 1 to 8 |
| **Maximum reply length (tokens)** (`agent.max_output_tokens`) | Automatic | Each reply of the orchestrator. Empty is automatic, 0 leaves it to the host, a number is a fixed cap |

They are on the **Tools** page of Preferences under **Limits**. A [recipe](recipes.md) may lower them for its own runs.

**Maximum reply length** has three meanings:

- **Empty, Automatic** (the default, which the row shows as **Automatic**): worked out for each model, as the least of the most the model writes in a reply (where its details say: OpenRouter, the Vercel AI Gateway, the OpenAI platform, Anthropic and Google Gemini give it), a quarter of the context it is loaded with, and 32,768 tokens. Where neither the model's most nor its context is known, the cap is 8192. On Ollama, where the context is learned after the run's first request, the cap is worked out again then.
- **0:** no cap is sent, and the host decides. An empty field does not do this: it is automatic. An Anthropic host refuses a request with no cap, so there 0 sends the model's own most, or 8192 where that is not known.
- **A number:** a fixed cap, brought down to the most the model writes where that is lower, so that the host does not refuse the request. It is not brought down to fit the context: a request that does not fit with it is not sent.

A host or model that takes no cap is sent none, whatever the setting. The cap counts in the context's size, so a larger one leaves less room for the run's history.

At the turn or call limit, or when the budget is spent, the run asks on a **Limit reached** card, for example **This run has reached its limit of turns: 12. Allow 12 more?** **Allow More** grants as many again, or for the budget as much again; **Finish Here** ends the run, completed, with the last reply that said something as its answer. Not answered in time, the run ends at the limit the same way.

### Run time limit

**Run time limit** is empty, no limit, unless you set it. It counts the time the run worked, every agent of it together, from the run's own record: from the start of each stretch of work to its end, the one under way counted to now. The time between, while the run waits for your answer or is paused, is not counted; a run that waits for its [sub-agents](#sub-agents) is working. It counts this run alone, not the session's other runs.

- **Met between turns.** It is checked before any agent's next request. Nothing is cut in the middle: a request or a command under way ends by its own limit, so a run can pass the time limit by as long as that takes.
- **Asked about once,** as the run's: **This run has reached its time limit of 30 minutes. Allow 30 more?** **Allow More** gives as many minutes of further work as the setting, counted from where the run stands.
- **Unlike the other limits, it fails the run:** **Finish Here**, a question not answered in time, and a run with nobody to ask end it failed, **This run reached its time limit of 30 minutes.**, and stop every sub-agent. A run out of time has no answer it stood behind. `tureen run` then ends with status 4.

`tureen run --max-minutes N` lowers it for one run (see [Command line](command-line.md#run)), and a [recipe](recipes.md#what-a-recipe-may-change) may lower it for its runs.

A reply cut off at its length limit while the model was writing a tool call has no call run, and the model is told so; cut off a second time, the run fails.

After a reply that is only reasoning, cut off at its length limit before the model answered or called a tool, the model is told the same way, and asked to reason briefly, then answer or call a tool. A second such reply in a row fails the run, and the turn and the run say why, for example **The model’s reply was cut off at its length limit of 8192 tokens while it was still reasoning, even when told so. Raise Maximum reply length, or turn thinking off for this model.** The number is the cap that was sent; where none was sent, the words say the host cut it off. Where the reasoning held tool calls written as text, the words add that Tureen does not run them: nothing written in a model's reasoning is ever run. `tureen run` prints the same words and ends with status 1.

## Cost and context

The status shows what the run has spent, **Spent so far: $…**, with the budget when one is set. A reply's cost is what the host reports, or its tokens at the prices the model's details list. OpenRouter and the Vercel AI Gateway give one; elsewhere the cost is not known, which the status says, and an unknown cost never stops a run.

**Cost budget does not count a host that gives no cost and lists no prices.** Anthropic and Google Gemini hosts are such hosts: they report no cost with a reply, and their model lists give no prices, so a run on them is never stopped by the budget, whatever it spends. Nor does the budget count a host's web searches, on which Tureen puts no price.

On a host that caches (see [Prompt caching](hosts-and-providers.md#prompt-caching)), each request of a run after the first reads from the cache what the one before it sent, and each reply's figures say how much: **Cached: … tokens**, and **Written to cache: … tokens**. The run's tools, system prompt and earlier messages are sent the same way in each request, so that they can be read from the cache.

Before each request the run estimates its size from its characters and compares it with the model's context:

| Host | The context compared with |
| --- | --- |
| Ollama | The size the model is loaded with |
| LM Studio | The loaded instance's, else the model's maximum |
| OpenRouter, Vercel AI Gateway, OpenAI, Anthropic, Google Gemini | The model's declared maximum |
| Inference Manager, other OpenAI-compatible servers | None: nothing is checked |

A PDF, which a [recipe](recipes.md)'s file can send, counts by its pages (see [Attaching a PDF](chats.md#attaching-a-pdf)).

The first request that reaches 80% of the context says so under its turn: **This request fills about 85% of the model's context: …**. A request that would not fit is not sent.

### Summarising

When the next request would not fit, or a host refuses one as too long, the older part of the run is summarised by the orchestrator's own model, and the request is built again from the summary. The run's own task and the most recent work are kept word for word: about half of what the context has left once the room kept for the reply, the system prompt and the tools are set aside. A tool call is never parted from its result. The summary is kept short: no longer than the run's reply length, and never more than an eighth of the context.

The summary shows as a step, **Summarising earlier work**, with a note of how much it shortened (**Earlier work was summarised to fit the model's context: about … tokens became about ….**) and **Show the summary**. Nothing is removed: the timeline, the log and an export keep everything the run did. A summary is not a turn, and its cost counts toward the budget.

A run is summarised once for a request. When the request still does not fit, or there was nothing older to summarise, the run ends, completed, with its last reply that said something as its answer and words saying why.

## Stuck runs

A run that repeats itself is stopped, completed, with its last reply as its answer. The timeline says which rule stopped it:

- **Stopped: the same tool call gave the same result four times running.**
- **Stopped: the same tool call failed the same way four times running.** The model is warned once, at the third.
- **Stopped: three replies in a row called no tool and gave no answer.**
- **Stopped: two tool calls took turns six times, with the same results.**

A message you send to the run starts the count again.

## Sub-agents

A *sub-agent* is another agent of the same run, which the orchestrator starts itself, to work on a part of the task while it goes on with the rest. It has a task of its own, its own turns, and the orchestrator's tools or fewer. Its work is kept in the run, under the call that started it, and the run has one entry in the history.

| Tool | Name | What it does |
| --- | --- | --- |
| **Start a Sub-agent** | `spawn_agent` | Starts a sub-agent on a task, or on a [recipe](recipes.md#a-recipe-as-a-sub-agent), and answers at once with its id and name: one the call gives, or `agent-1`, `agent-2` and on |
| **Wait for Sub-agents** | `wait_agent` | Waits until one of the sub-agents it names, or any, has ended, at most 60 seconds unless the call asks for up to 600, and gives each one's state and turns, and the answer of one that ended |
| **Send to a Sub-agent** | `send_input` | Gives a sub-agent more to do. A working one takes it at its next step, or at once where the call asks to interrupt it; one that has ended starts again on its own work so far |
| **Close a Sub-agent** | `close_agent` | Stops a sub-agent and ends it for good: nothing more is sent to it |
| **List Sub-agents** | `list_agents` | Lists the run's sub-agents with each one's state and turns |

- **What it begins with.** A sub-agent sees nothing of the run but its task. Its model is the orchestrator's, unless the call names a role or a model the run may use; its tools are the orchestrator's that are switched on, or fewer that the call names. It works in the same folders, under the same approval settings, rules, folder trust levels and sandbox.
- **On a paid host,** starting a sub-agent, or sending one more to do, is asked about as a call to a paid host is, by **Paid hosts**, also where its model is the orchestrator's own.
- **Its answer** is its last reply that said something. It is kept under a handle, such as `text#3`, and given to the orchestrator, cut to fit where it is long; the handle passes it on whole to another call.
- **What it cannot do.** A sub-agent cannot start sub-agents of its own: it is never offered these tools. You cannot write to it: what you send the run goes to the orchestrator.

### Switching them on

The five tools are one switch, **Sub-agents** (**The agent may start other agents and give them work.**), in the session's **Tools**, below **Plan**. It is on in a New Agent session and off in a Conductor session, where you may switch it on. A session made before follows the same default, unless you chose its tools yourself. `tureen run --folder` without `--tools` has them, as a New Agent session does. While the switch is on, the recipes the session's sub-agents may run are listed under it (see [A recipe as a sub-agent](recipes.md#a-recipe-as-a-sub-agent)).

**Agents at once** (`limits.agents_at_once`, 3), on the **Tools** page of Preferences under **Limits**, is how many sub-agents of a run may work at the same time, from 1 to 8. One more is refused, in words that tell the orchestrator to wait for one to end.

### In the timeline

Each sub-agent is a group under the call that started it, headed by its name, with its recipe's beside it, its state and its turns. Its state is **Working**, **Waiting for an answer**, **Waiting**, **Ended**, **Failed** or **Stopped**. While it works, its group has **Stop**, which stops that sub-agent alone: the orchestrator is told and goes on. Its task, and what the orchestrator sends it later, are small notes headed **Sent to …:**, and its ending is noted **… ended and the agent was told.** The run's line says how many sub-agents there are and how many work, such as **3 sub-agents, 1 working**. The [Activity window](#the-activity-window) lists the sub-agents of a command's newest run the same way, with **Stop**.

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

The agents of a New Agent run share its folders: their changes of files and their commands wait their turn as one agent's do, and a `write` over a file another agent changed is refused. See [Agents in one folder](os-agent.md#agents-in-one-folder).

## The plan

The orchestrator may keep a plan: a short list of the steps of its task, each pending, in progress or done. It writes the whole list with **Keep a Plan** (`update_plan`) each time it changes, with an explanation if it likes: at most 50 steps of 500 characters each, and an explanation of 1,000. A plan that does not fit is refused, in words the model reads.

- **Shown** in the timeline as one row, **Plan**, after your message, with how many steps are done (**2 of 5 done**), the explanation, and a line for each step with its mark (**Done**, **In progress** or **Pending** to a screen reader), drawn again in place as the plan changes. A [sub-agent](#sub-agents) keeps a plan of its own, shown inside its group after its task. `tureen run` prints the plan as it changes, and `tureen history show` and an export give each agent's plan as it last stood (see [Command line](command-line.md#run)).
- **Never asked about, and not counted.** No setting makes it ask, it does not count toward **Maximum tool calls**, and it runs while a limit is asked about. A **Never Allow** rule and the switch still refuse it. The same plan written again and again is a loop for [Stuck runs](#stuck-runs) like any call.
- **The switch** is **Plan** (**The agent keeps a list of steps and marks them as it works.**), in the session's **Tools**, above **Sub-agents**: on in a new session of either kind. A sub-agent has it whenever the run has it. A recipe's run never has it.
- **Kept through a summary.** When earlier work is [summarised](#summarising), the agent's newest plan is kept word for word after the summary.

## Session settings

Below **Tools**, three expanders set what this session's runs may do. Before the first run they are kept with the draft and sent with it.

- **Roles**: a host and model for each role, for this session only. **Default** keeps the binding from Preferences, which the row names.
- **Models**: **Only These Models** limits the session to the hosts and models you add with **Add Model** (**Every model of** a host, or one model). The list can only narrow the models Tureen allows; by default every model of every host is allowed.
- **Asking**: when to ask for this session's calls, by class: **Paid hosts**, **Reading**, **Writing files**, **Running commands** and **Network access**, each **Allow Without Asking**, **Ask Once per Run** or **Ask Every Time**. A session may set these looser or stricter than Preferences. In a New Agent run, a change to a file in a granted folder is asked about by the folder's trust level instead of **Writing files** (see [Granting a folder](os-agent.md#granting-a-folder)).

Refusals, **Never Allow** rules, the allowed models and the limits always hold.

## History

The Agents sidebar lists the section's sessions under **Saved Agent Runs**, with the search, pinning, renaming and deleting the other sections have, and exports them as Markdown or JSON. A run started with `tureen run --save` is listed there too. While recipes exist, the sidebar also has a **Recipes** section; see [Recipes](recipes.md).

## Notifications

Tureen tells the desktop when something needs you or has finished. Three switches under **Notifications** on the **General** page of Preferences control them:

| Switch | Default | When |
| --- | --- | --- |
| **A run waits for an answer** (`notify.approval`) | On | A question whose tab is not the one shown, or whose window is not focused, or asked with no window open. Switched off, a question nobody can see is closed unanswered at once |
| **A run finished** (`notify.run_finished`) | On | An agent's run that worked ten seconds or more and ended while the window was not focused, and any run that ended after the window was closed |
| **A reply finished** (`notify.reply_finished`) | Off | The same for a chat, decision or image reply |

A question's notification, **A Run Waits for an Answer**, goes away once the question is answered or closed. Every notification has one action, **Open**, which shows the session in Tureen. Nothing is approved from a notification: the question is answered on its card.

While a window is open, the window sends the notifications. With no window open, Tureen's background service sends them, and keeps running while a question waits, until it expires. With no notification service on the desktop and no window open, a question nobody can see is closed unanswered at once.

In the Flatpak on GNOME 50, a reply that finished with nobody attached and a run waiting for an answer each gave a notification with the window closed, and clicking each opened Tureen at that session.

### With the window closed

Quitting with runs working asks first: **Quit** leaves them working in Tureen's background service after the window closes, and **Stop and Quit** stops them; closing a tab stops its working run, as above. A run working when the background service is ended, as at a logout or a shutdown, is closed as interrupted, and says so. In the Flatpak, `flatpak kill` ends it with no chance to close its runs: a run it cut off shows as failed, interrupted, at the next start. An install of another build over a running Flatpak left the run going: the two builds had one version number, and only a later version takes the background service over. When a window of a later version opens, it does, and a run working then is closed as interrupted by the update; a command of a later version asks it to make way only when nothing is using it ([Another version running](command-line.md#another-version-running)). In the Flatpak, GNOME's Background Apps list did not show Tureen while its background service worked with the window closed (GNOME 50 with xdg-desktop-portal 1.21.1).

## Who may answer

A run's question is answered by Tureen's window, or by the command that started the run. Another command, or another program connected to Tureen, is refused, and the question stays open. After the background service restarts, only the window may answer. Stopping, steering and pausing are not limited this way.

## The Activity window

**Activity**, in the main menu, opens a window listing what commands did, apart from the history: each session's title, what ran (**Chat**, **Decision**, **Image**, **Agent Run** or a tool's title), **From a command**, when it started, how its newest run ended or that it waits, and what it cost. The newest is first; **Show more** loads older ones. The list follows runs as they move.

A row opens its session read-only, with the newest run's [sub-agents](#sub-agents) listed above its timeline, each with **Stop** while it works. **Keep in History** moves it into its section's history (not for a single tool call), and **Delete** removes it. A command's run that waits for the window, started with [`--ask-window`](command-line.md#approval), shows its question here on the same large card, and an answer here goes back to the command.

The sessions of programs that use Tureen's tools over MCP are listed here too, **From an MCP client**, and a call of theirs that waits for an answer shows its question on the same card: see [MCP server](mcp-server.md#approval).

The foot says how long the activity is kept, from the setting **Keep activity for (days)** (see [The activity](command-line.md#the-activity)).

## Session links and desktop actions

A link `tureen://session/ID` opens that session in Tureen, starting it if it is not running; a command's session opens in the Activity window. A link only shows a session: it never sends, runs, answers or changes anything. A notification's **Open** works the same way.

Right-clicking Tureen's icon offers **New Chat**, **New Decision**, **New Image**, **New Conductor**, **New Agent** and **Quick Ask** (see [Quick ask](desktop.md#quick-ask)). Both are described with the command line, in [Session links and desktop actions](command-line.md#session-links-and-desktop-actions).

## Not built yet

- A limit for one sub-agent: a budget, a time limit or tool calls of its own.
- Sub-agents of a sub-agent.
- Writing to a sub-agent yourself: what you send a run goes to the orchestrator.
- A sub-agent kept as a session of its own, and one given a copy of the orchestrator's work so far.
- A plan you approve before the work begins.
- Editing a call's arguments on its approval card.
- An Approve button on a notification.
- An editor in the window for the orchestrator's instructions (`agent.system_prompt`).
- A context check for hosts that report no context size (Inference Manager and other OpenAI-compatible servers).
