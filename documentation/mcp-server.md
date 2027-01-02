# MCP server

Programs that speak the Model Context Protocol (MCP), such as an editor, a coding assistant or another agent, can use Tureen's tools: list your models, ask one of them for text, a decision or an image, look at an image, fetch a web page or draw a diagram. Such a program can also list the collections of your [knowledge library](knowledge.md) that you share, search them, and read their documents whole; and it can start a saved agent of yours, once you allow that agent. The program is the *client*; Tureen is the *server*. The client's calls go through Tureen's hosts and keys, under rules you set for outside clients alone on the **MCP Clients** page of Preferences.

A client reaches Tureen in one of two ways:

- **Over standard input and output:** the client starts `tureen mcp`, which starts Tureen's background service if it is not running. This is the usual way, and works with Tureen's window closed.
- **Over HTTP:** the client sends requests to `http://127.0.0.1:<port>/mcp` with a token. It is off until you switch it on, and works only while Tureen is in use.

Nothing an outside client asks for can go beyond what you set: until you add a model on the **MCP Clients** page, no model can be used; until you share a collection there, a client can list, search and read none, nor learn that you have any; and until you allow an agent there, it can start none, nor learn that you have any.

## What a client can do

### The tools

These ten are what a client gets as Tureen starts. Three more are offered once you allow an agent: see [Starting an agent](#starting-an-agent).

| Tool | What it does | Asked about, as Tureen starts |
| --- | --- | --- |
| `list_models` | Lists the models outside clients may use, of one kind (chat, decision or image), or the collections you share | Never |
| `search_collection` | Searches a collection of the [knowledge library](knowledge.md) for passages, one you share under **Collections** on the **MCP Clients** page | Never |
| `read_document` | Reads a document of a collection you share, a page at a time, or lists a collection's documents | Never |
| `view_image` | Gives back an image made earlier in the same session | Never |
| `read_result` | Reads a page of a result stored earlier in the same session, or one part or section of it | Never |
| `generate_text` | Asks a model for text, with images and a JSON Schema if wanted | On a paid host, every time |
| `decide` | Asks a decision model questions about a text or an image | On a paid host, every time |
| `generate_image` | Asks an image model for images | On a paid host, every time |
| `fetch_url` | Fetches a web page and reads its text | Every time, for each site; an address on this computer or your local network every time, whatever you answered before |
| `render_diagram` | Draws a [Mermaid diagram](diagrams.md) and gives it back as a PNG picture, with its kind, its size and its text form; or says what is wrong with it and on which line | Never |

Each tool has a switch on the **MCP Clients** page, all on to start with. A tool switched off is not listed, and a call to it is refused as a call to a tool that does not exist. `generate_text`, `decide` and `generate_image` can only use a model you have allowed for outside clients (see [What outside clients may use](#what-outside-clients-may-use)).

A call's result is text the client's model can read, with a JSON object beside it where the tool gives one. `search_collection` and `read_document` declare the shape of theirs (`outputSchema` in `tools/list`), in which `_tureen` carries Tureen's note, the result's words, and the handle of what was stored. A tool that fails, a call that is refused and a limit that is reached are results too, marked as errors, with words that say why: the client's model reads them like any other result. Only a call to a tool that does not exist, and a malformed request, are protocol errors.

**What a result keeps.** A tool's text, decision or image is stored in the session as a *handle*, such as `text#1` or `image#2`, and a later call of the same session can use it: `{"ref": "image#2"}` passes an image on, and `{{text#1}}` puts a text into a prompt. `{{=text#1}}` sends the braces themselves, as `{{text#1}}`. A handle means nothing in another session.

**Images** come inline in the result up to 1 MiB. A larger one comes as a link, `tureen:artifact/<id>`, which the client reads with `resources/read`. Tureen gives no file path. The picture of `render_diagram` is always inline: it is at most 1,600 pixels on its longer side, and is drawn smaller where it would be over 1 MiB.

### Collections and documents as resources

Some clients show *resources*: things a server offers to read, each under an address, which a person or the client's model opens. To such a client the [collections you share](#sharing-a-collection) are resources too:

- **`tureen:collection/<id>`** is a collection. `resources/list` lists each one you share, and reading it gives its documents' titles and addresses, 500 at most at a time.
- **`tureen:document/<id>`** is a document: its text, or its image and caption. A long document comes in parts of up to 100,000 characters, and each part that is not the last gives the address of the next, which ends in `?offset=` and a number.

Each read is a call of `read_document` in the **Activity** window, is asked about where reading is set to ask, and counts toward **Maximum tool calls**. Switching `read_document` off takes the collections and documents away as resources too.

The answers of `search_collection` and `read_document` link to the documents they name, unless the client speaks a revision of the protocol from before 2025-06-18, which has no such links. Of the clients whose pages were read on 2026-12-26, the models of Claude Code and Gemini CLI can open a resource themselves, and in VS Code and Cursor a person attaches one.

### What is not offered

- **Prompts, logging, completions and resource subscriptions** are not served. The only resources are the collections you share with their documents, and the links to a session's own images and files.
- **None of the ten tools changes your files or runs a command.** The tools that read and change files, run commands and use git (see [Files, commands and git](os-agent.md)) are never listed to an outside client, and a call of one is refused as a call to a tool that does not exist. They are an agent's, in a working folder you granted it, with its sandbox and its questions in Tureen's window. **So nothing a client does through Tureen changes a file or runs a command until you allow an agent that has those tools.** From then on a client can have that agent do it, in the folders you chose for it: see [Starting an agent](#starting-an-agent).
- **Nothing a client does adds to your Knowledge Library.** **Create Collection** and **Add to Collection** are your own agents' alone: they are not listed to a client, and an agent a client started does not have them either.
- **Nothing a client does sends you a message of its own.** **Send Notification** (`notify`) is your own agents' alone in the same way. A question a client's agent asks is told as any question is.
- **Nothing a client does reads or keeps a note.** The [notes your agents keep](agents.md#memory) are your own agents' alone: `remember`, `recall` and `forget` are not listed to a client, and an agent a client started is sent no note and does not have them either.
- **Nothing a client does writes a skill.** **Create a Skill** (`create_skill`) is your own agents' alone: it is not listed to a client, and an agent a client started does not have it either (see [A skill the agent writes](skills.md#a-skill-the-agent-writes)).
- **Tureen does not pass on the tools of other MCP servers** it uses (see [Outside MCP servers](mcp-client.md)). An agent you allow that has such tools uses them in its own runs; the client never calls them itself.
- **An output schema** for the tools other than `search_collection` and `read_document`. The tools that only look things up are marked read-only.

## Setting up a client

Most clients are configured with a JSON file that lists their servers, in the common shape below. The examples use that shape; where your client's file differs, give it the same command and arguments, or the same address and header. See your client's own documentation for where its file is.

### Over standard input and output

In a native install:

```json
{"mcpServers": {"tureen": {"command": "tureen", "args": ["mcp"]}}}
```

From the Flatpak, the command is `flatpak` and the arguments are those of `flatpak run`:

```json
{"mcpServers": {"tureen": {"command": "flatpak", "args": ["run", "io.github.jackrabbithanna.Tureen", "mcp"]}}}
```

`tureen mcp` passes each line the client writes to Tureen's background service and each line the service answers back to the client. It needs no token and no setting. When no service is running, it starts one, as a [command](command-line.md) does, and the service stays up for as long as the client keeps `tureen mcp` running. The window may be open or closed.

- **Standard output** carries the protocol's lines only. What `tureen mcp` itself says goes to standard error, which most clients keep in a log.
- **Both forms of the protocol are served:** the one that opens with `initialize` (revisions 2024-11-05 to 2025-11-25) and the one of revision 2026-07-28, which sends its version with every request and may begin with `server/discover`. A client that tries the newer form first and falls back is answered at once either way.
- **The first answer** comes in well under a second when the service is already running, and in about a second when `tureen mcp` has to start it, which is inside the time clients wait.
- **It takes no arguments.** `tureen mcp` with any argument ends at once with status 2.

| Exit status | When |
| --- | --- |
| 0 | The client closed standard input |
| 1 | The client closed standard output |
| 2 | An argument was given |
| 5 | The background service could not be reached or started (the reason is on standard error), or it was lost |

Once standard input is closed, `tureen mcp` ends at once, and an answer still on its way is lost. To try it by hand, keep the input open until the answers have come:

```sh
{ printf '%s\n' \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"by-hand","version":"1"}}}' \
    '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
    '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  sleep 2; } | tureen mcp
```

The Flatpak's service keeps its data under `~/.var/app/io.github.jackrabbithanna.Tureen/`, apart from a native install's, so a client set up with one does not see the other's hosts, models or sessions.

### Over HTTP

The **HTTP** group at the end of the **MCP Clients** page sets it up:

1. Switch on **MCP over HTTP**. The first time, Tureen makes a token and keeps it in your keyring.
2. **Port for MCP over HTTP** is 7750 unless you change it, from 1024 to 65535.
3. **Status** says whether the listener is open, and if not, why.
4. **Client Configuration** shows the two lines a client needs, `http://127.0.0.1:<port>/mcp` and `Authorization: Bearer <token>`, with a button that copies both. **Token** shows the token itself when you press **Show Token**, and copies it.

In the common shape, with the token in place of `YOUR-TOKEN`:

```json
{"mcpServers": {"tureen": {"url": "http://127.0.0.1:7750/mcp", "headers": {"Authorization": "Bearer YOUR-TOKEN"}}}}
```

Some clients also want a type, such as `"type": "http"`; see your client's documentation.

- **Use `127.0.0.1`, not `localhost`.** The listener is on IPv4 only, and `localhost` may be looked up as the IPv6 address first.
- **The listener is open only while Tureen is in use:** while the window is open, a command is running, or a client has `tureen mcp` running. When the last of these has gone, it closes, and the background service exits soon after. A client that must reach Tureen at any time should use standard input and output instead, which starts Tureen itself.
- **While it is closed, the port is free, and any program on this computer could listen there** and be sent the token by a client that does not know Tureen is gone. Use an HTTP client only while Tureen is in use and **Status** says it is open. If a client may have sent the token while Tureen was not running, make a new one.
- **Make a New Token** replaces the token at once: every client using the old one is refused from its next request until it is given the new one.
- **The token** is kept in the keyring and nowhere else: not in a file, a command line, the environment or a log. Only Tureen's window can show it or make a new one; a command and an MCP client cannot. With the keyring locked, or no keyring, HTTP stays off and **Status** says why; it is looked at again the next time a client attaches or leaves, a setting of HTTP changes, or the page asks for the token. Standard input and output work without a keyring.
- **Only this computer** can reach it: the listener is on the loopback address, refuses a request that names any other host, and refuses a request a web page sends from another site. It sends no header that would let a web page read its answers.
- **Port in use:** if another program holds the port, **Status** says so; choose another.

Over HTTP, each request of the older form belongs to the protocol session that `initialize` began (its `Mcp-Session-Id`); a request of the newer form belongs to its client's name, as over standard input and output (see [Sessions](#sessions)).

### Claude Code

Claude Code adds a server with `claude mcp add`. `--scope user` makes Tureen available in every folder; leave it out to add it to the current project only.

In a native install:

```sh
claude mcp add --scope user tureen -- tureen mcp
```

From the Flatpak:

```sh
claude mcp add --scope user tureen -- flatpak run io.github.jackrabbithanna.Tureen mcp
```

Over HTTP, with the token from **Client Configuration** in place of `YOUR-TOKEN`:

```sh
claude mcp add --scope user --transport http tureen http://127.0.0.1:7750/mcp --header "Authorization: Bearer YOUR-TOKEN"
```

This puts the token on a command line, so it is in your shell's history and in Claude Code's own configuration file. Standard input and output needs no token, and is the simpler choice for Claude Code.

In a new Claude Code session, `/mcp` shows whether `tureen` is connected and lists its ten tools, named `mcp__tureen__fetch_url` and so on, and three more once you allow an agent. Claude Code asks you, as it does for any tool, whether its model may call one. Tureen's own question about one of the ten comes after that: Claude Code can ask its user, so Tureen's question appears in Claude Code too, and not on Tureen's card (see [A client that can ask its own user](#a-client-that-can-ask-its-own-user)). What an agent asks is always asked in Tureen's window. `claude mcp remove --scope user tureen` takes Tureen out again.

Tried with Claude Code 2.1.337 over standard input and output, natively, with the eight tools: it uses the newer form of the protocol (revision 2026-07-28).

**To let Claude Code start an agent of yours:**

1. In an Agents tab, set the agent up and save it (see [Saved agents](agents.md#saved-agents)). Give it a description: Claude Code's model reads it to choose.
2. Grant the folder it is to work in, on the **Folders** page of Preferences (see [Granting a folder](os-agent.md#granting-a-folder)).
3. On the **MCP Clients** page, under **Models**, add the model the agent uses, if it is not on the list: an agent a client starts uses only models on that list, and its row says so where its own model is not.
4. On the same page, under **Agents**, press **Allow an Agent…**, choose the agent and its working folder, read the sentence that says what a client can then have it do, and press **Allow**.
5. Start a new Claude Code session, so that it asks for the list of tools again, and ask for what you want in your own words, such as "Have Tureen's Reviewer agent look at the last commit, and wait for its answer." Its model calls `mcp__tureen__run_agent`, then `mcp__tureen__wait_agent_run` until the run has ended.
6. Keep Tureen's window open while it works, or its notifications on: the agent asks you there, and with neither, whatever it would ask about is refused.

## What outside clients may use

A [ChatGPT plan](hosts-and-providers.md#chatgpt) is excluded from both `tureen mcp` and MCP over HTTP, including via a wildcard, role, tool, sub-agent or saved agent. An approval cannot give a client access. In the other direction, Tureen's own interactive agent can call configured MCP servers under its ordinary rules. Tool results may be sent to OpenAI.

The **MCP Clients** page of Preferences holds what every outside client gets. All clients get the same, but for an agent's run, which only the client that started it can wait for or stop. These settings are changed in Tureen's window only: no command and no client can change them.

- **Tools:** a switch for each tool. A client that keeps the list it was given (the newer form lets it for up to a minute) sees a change within a minute.
- **Models:** the models outside clients may use, empty to start with: "Nothing is allowed yet: an outside client may use no model until one is added here." Check a host to allow all its models, or pick one and press **Add Model**. With a paid model allowed, the page says that a client's user may approve its use, which may cost money. A call that names a model not on the list, or a role bound to one, is refused with words that say where to allow it. The list holds for an agent a client starts too: it uses the models that both this list and the agent's own allow.
- **Collections:** a switch for each collection of the [knowledge library](knowledge.md), all off to start with. A client lists, searches and reads only those switched on. See [Sharing a collection](#sharing-a-collection).
- **Agents:** the saved agents a client may start, none to begin with. Each is listed with one sentence of what a client can have it do, its tools for files and commands named, or with why it cannot be started now. **Allow an Agent…** adds one with the folders it works in, **Edit…** changes its folders, and **Remove** takes it away. See [Starting an agent](#starting-an-agent).
- **When to Ask:** for each class of call (paid hosts, reading, writing files, running commands, network access), **Allow Without Asking**, **Ask Once per Run** or **Ask Every Time**, for outside clients alone. As Tureen starts, a paid host, a command and the network are asked about every time, writing files once in each run, and reading is not, whatever the window’s own defaults are. **Network access** also decides whether a model’s host may search the web in an agent’s run a client starts.
- **Limits:** **Maximum tool calls** (50) and **Cost budget** (none), counted for each client's session across its calls, and for each run of an agent apart. A call past a limit is refused, and an agent's run that reaches one ends. **Maximum tool calls** may be empty, **Unlimited**: a client's calls are then never refused for their number, and where no budget is set for them the row warns: **No cost budget is set. With no limit here, nothing stops an outside program’s calls. A cost budget counts nothing on a host that gives no price.** The run time limit is not checked for an outside client's own calls; an agent's run works for 30 minutes at most, or less where the limit or the agent says less. A limit emptied under **Run Limits** on the **Tools** page is for every profile, outside clients included, unless this page has a number of its own. 0 allows no call. A session's calls run one at a time, in the order they came.
- **Rules:** the answers Tureen keeps for outside clients (**Always Allow** and **Never Allow**, below). Remove one to be asked again. These rules apply to outside clients only, and to the agents they start. The rules for the window and commands do not apply to a client's own calls; to an agent a client starts, your **Never Allow** rules for everywhere apply too, and your **Always Allow** rules do not. The rules of a [project](projects.md#approval-rules-of-a-project), its **Never Allow in This Project** too, reach no call and no run a client starts.
- **HTTP:** above.

### Sharing a collection

**Collections**, on the **MCP Clients** page, has a switch for each collection of your library, with how many of its documents are ready, such as **2/3 documents ready**. None is on to begin with, and a new collection is not shared until you switch it on. For a collection you share, a client can:

- **List it** and its documents (`list_models` with the kind collections, then `read_document` with the collection).
- **Search it** (`search_collection`). Each passage found names its document and the place in it where the passage stands, so the client can open the document there.
- **Read its documents whole** (`read_document`), as much at a time as fits one result, to the end; a PDF by its pages too, and an image document as its image and its caption.

**What it reads goes to that client's own model.** The page says so: **An MCP client can search a collection you share here and read its documents whole. It may send what it reads to the company whose model it uses.** Share only what you would send to that company yourself.

**A collection that is not shared is answered as one that does not exist,** by its name, its id, a document's title or a document's id. A document in two collections is read by the one you share, and the other is not named. The same holds for an agent a client starts, which may so find less than when you start it.

**To take a collection back,** switch it off. The next call finds neither the collection nor its documents, and a client partway through a long document gets no more of it. What a session was already given stays with that session, and what the client kept for itself is out of Tureen's reach.

**Where a document came from** is told with its text: the address of the web page it was fetched from, or the server's name and the address there for one [saved from an MCP server](knowledge.md#saved-from-an-mcp-server). For one an agent of yours [added](knowledge.md#added-by-an-agent), the client is told that an agent saved it and from what address, but never the agent's name nor a file's path: only that it came from a file.

## Approval

A call that the **When to Ask** settings and the rules do not allow is asked about. A model not allowed, a tool switched off, a **Never Allow** rule and a limit reached are refused before any question.

Who is asked about one of a client's own calls depends on the client. What an agent asks that a client started is asked in Tureen's window alone (see [Who is asked](#who-is-asked)).

### A client that can ask its own user

A client that says it can show a form to its user (the protocol's *elicitation*) is asked through the client. Its user sees a message from Tureen: "Tureen asks whether this call to its tool … may run, this once.", with the tool, what kind of call it is, the address for a fetch, the model and host, whether the host is paid, and the call's arguments. Accepting lets that one call run; declining refuses it. A dismissed question, an answer that does not fit, and no answer in time refuse it as unanswered. Tureen's card is not shown, and no notification is sent.

- **A yes covers one call.** It makes no rule and is not remembered for the session: the next such call is asked again.
- **A no is a no.** The call is refused; it is not passed on to Tureen's card.
- **The limits and the models stay yours.** The client's user cannot allow a model you did not, switch a tool on, or go past a limit: a limit reached is refused, not asked.

A client may let its own model answer these questions, or answer them by itself. The models you allow and the limits you set are then what bound it. Allow a paid model to outside clients only if you accept that a client's user, or its model, may spend on it up to the cost budget.

### Tureen's card

A client that cannot ask its user gets Tureen's card. The call waits, and:

- The **Activity** window lists the client's session at the top, named "MCP: " and the client's name, **From an MCP client**, and shows the question on the large card.
- When the question is not in view, a notification, **A Run Waits for an Answer**, says so. Its **Open** opens the Activity window on the card. Nothing is approved from the notification.
- The card offers five answers: **Allow Once**, **Allow for This Session** (the session's later calls of the same tool, on the same host, model and site), **Always Allow** (**Always Allow This Site** for a fetch), **No** and **Never Allow**. **Always Allow** and **Never Allow** make a rule for outside clients only, listed under **Rules** on the **MCP Clients** page. A call to an address on this computer or your local network offers **Allow Once** and **No** only.
- A limit reached with a card to ask on is asked about there, and you may let the session go on.
- Only Tureen's window answers. Another MCP client, a command or another program cannot.

With no Tureen window open and no notification that can be sent (no notification service, or **A run waits for an answer** switched off under **Notifications** on the **General** page), nobody could see the question, so the call is refused at once: "The call to … needs approval, and nobody is there to approve it." The window counts as open whenever it is running, in view or not.

### How long a call waits

A question waits up to **Approval wait (seconds)**, under **When to Ask** on the **Tools** page: 300 seconds (five minutes) unless changed. It is one value for the window, commands and outside clients alike. A call not answered in time is refused as unanswered.

Many clients give up on a call well before five minutes. A client that gives up cancels the call: the question goes, from the card and the notification, and the client's next call goes ahead. A client that asked for progress is told "Waiting for approval in Tureen" (or "Waiting for approval by the client's user") as the question is asked and every 15 seconds while it waits, so a client that counts its time from the last progress keeps waiting.

While a call waits, the later calls of the same session wait behind it. Other clients' calls do not.

## Starting an agent

A client can start a [saved agent](agents.md#saved-agents) of yours that you allowed under **Agents** on the **MCP Clients** page. With none allowed, the three tools below are neither listed nor called, and everything above is all a client can do.

**What a client can do:** start that agent, with a task in its own words, in the folders you chose for it, with the agent's own instructions, tools, recipes and skills, and its own models as far as **Models** on the same page allows them. It then gets the agent's answer, how the run ended, what it spent, and the names of the files it changed. If the agent can change files, run commands or use git, a client can have it do so there.

**What a client cannot do:**

- have the agent add to your Knowledge Library: it does not have the tools for it in such a run, even where they are among its own;
- have the agent send you a desktop notification: it does not have `notify` in such a run either;
- have the agent read, save or forget a note: it is sent none of [its notes](agents.md#memory), and has none of the tools for them in such a run;
- have the agent write a skill for your library: it does not have `create_skill` in such a run, even where it is among its own tools;
- choose or change the agent's folders, tools, models, skills or settings, or load a skill by beginning the task with `/`: the task is text;
- raise a limit, or have a run go on past one;
- answer a question the agent asks;
- start an agent you did not allow, or learn that there is one: it is told the same as for a name that does not exist;
- have more than one run under way at a time; and all clients together have two at most;
- have a run work past 30 minutes, or without a limit of tool calls: an agent that would have none is not started;
- wait for or stop another client's run.

### The three tools

| Tool | What it takes | What it gives |
| --- | --- | --- |
| `run_agent` | `agent`, the name of one its description lists, and `task`, up to 32,000 characters | The run's `runId`, and the answer if the run ends within 60 seconds; else what the agent is doing |
| `wait_agent_run` | `runId`; `seconds` to wait, 60 unless given and 600 at most, 0 to ask only; `offset`, where in the answer to begin | The answer once the run has ended, how it ended and why, what it spent and the files it changed; else what the agent is doing |
| `stop_agent_run` | `runId` | How the run ended. What it changed stays as it is |

- **An answer longer than 8,000 characters comes in parts:** the result says `more` and gives the `offset` to call `wait_agent_run` with for the next.
- **Files are named from the agent's folder,** never by where they lie on your computer. One outside its folders, which you let it write when asked, is named by its name alone. Changes made by a command are not listed.
- **An ended run can be asked about for an hour,** unless Tureen's background service stops first.
- **The words of a refusal or a failure reach the client as Tureen says them,** and can name the folder's path.

### Who is asked

**You are, in Tureen's window, as for a run of your own.** The card says whose run it is, such as "example-client started Reviewer, which asks:", and the notification is titled the same way. The client is never asked, a client that can ask its own user included. A plan to approve and a question with options are asked there too.

- **With Tureen's window closed and no notification that can be sent,** a call that would ask is refused, and the agent goes on without it.
- **What asks** is what **When to Ask** on the **MCP Clients** page and the folder's trust level say, not what the agent's own settings say where they ask less.
- **In a folder at Write Without Asking, the agent changes files without asking you, whatever a client told it to do.** A folder you grant is at that level unless you choose another. Set its **Trust Level** to **Ask Before Writing** to be asked once in each run, or to **Read Only** for an agent that only reads.
- **A command that runs contained with the network off runs without asking in any folder,** as it does for your own runs (see [Commands](os-agent.md#commands)). It cannot reach the network or change anything outside the agent's folders. To have no command run, allow an agent without the tools for commands.
- **Your answers apart:** a **Never Allow** for everywhere that you answered for your own runs binds an agent a client starts too; an **Always Allow** of yours gives it nothing. The rules of a [project](projects.md#approval-rules-of-a-project), its **Never Allow in This Project** too, reach no run a client starts. **Always Allow** answered on the card of such a run is a rule for outside clients: it holds for their later calls and runs.

### How long a run lasts

- **30 minutes of work at most,** or less if your limits or the agent's say less. Time spent waiting for your answer is not counted: a run that waits for you waits as long as any question does (see [How long a call waits](#how-long-a-call-waits)).
- **Each run has its own limits and its own cost budget, and a client may start one run after another.** Nothing caps what a client spends in a day but your removing the agent. The limits are those of the **MCP Clients** page, or the agent's own where they are tighter.
- **Over standard input and output,** a run stops when the client's connection ends. A `run_agent` call the client gives up on before its answer stops its run too.
- **Over HTTP,** where a client can go without a sign, a run is stopped once 120 seconds pass with no call waiting for it: a client calls `wait_agent_run` again within that time. A run that waits for your answer is stopped so too.

**Tasks.** In the newer form of the protocol, a client may say it takes *tasks* (the extension `io.modelcontextprotocol/tasks`). `run_agent` then answers at once with a task, which the client asks after with `tasks/get` and stops with `tasks/cancel`. A task's run goes on when the client goes, over HTTP as well: none of the last two rules holds for it. It ends by itself, at its limits, when it is cancelled, or when you stop it in the Activity window or remove the agent.

### When you change or remove an agent

- **Remove** an agent, and a client that asks for it is refused from its next call. A run of it under way is stopped at once, a task's too, and its result says so. A stop that fails is tried again within a minute.
- **An agent that has more than when you allowed it waits for you.** If it gains a tool, a skill, a recipe or sub-agents, an allowed model more, or another model to run it or one of its roles, clients cannot start it until you press **Allow Again**; its row says what is new. Another model to run it counts even where the agent may use every model. Any other change, such as its name, its instructions, a limit, or a tool or a model taken away, leaves it allowed, and a client's next run is of the agent as it then is. An agent that names no tools has the default ones, so it gains a tool when a new version of Tureen adds one to them: an agent you allowed before the host's [web search](agents.md#web-search-by-the-host) was on by default waits for **Allow Again** once.
- **A run under way goes on as it began** when you change the agent or edit its folders here.
- **Switching HTTP off, or making a new token, is no stop.** A run started over HTTP then stops only because its client can no longer wait for it: at once, or once the 120 seconds have passed. A task's run goes on to its limits. The **Activity** window can stop any of them.
- **A folder you no longer grant** stops being the agent's at once, in a run under way too, and clients cannot start the agent until it is granted again. If you grant it later, or a wider folder that holds it, the agent can be started again, at the trust level that folder then has: look at this page's rows when you grant a folder.
- **An agent with no model of its own** runs on the one your role `orchestrator` names. If you change that role's model, the agent does not count as changed.
- **A recipe or a skill is read by its name at each run.** One rewritten under the same name, by you or by a program running as you, is what the next run uses, and the agent does not count as changed.
- **A client sees a change when it asks for the list of tools again.** Tureen sends no notice of it. In the newer form a client is told to keep the list for a minute at most; in the older form, most clients ask once, as they connect. Whatever list a client holds, each `run_agent` is judged by what you allow at that moment.

### An example

A client that has opened its connection (see [An example exchange](#an-example-exchange)) starts the agent Reviewer, and waits for its answer:

```json agent_client
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"run_agent","arguments":{"agent":"Reviewer","task":"Review the last commit in this repository. Write your findings to REVIEW.md and answer with the most serious one."}}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"wait_agent_run","arguments":{"runId":"0d6c2f0e-6f0b-4a53-9d0c-5d1f6a7be210","seconds":300}}}
```

The run has not ended after 60 seconds, so the first answer gives its `runId`, and the client sends the second call with it. That one is answered as the run ends. The id and the figures are examples:

```json agent_server
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"The run 0d6c2f0e-6f0b-4a53-9d0c-5d1f6a7be210 of Reviewer has not ended: it is working, calling shell. Call wait_agent_run with this runId to wait for its answer."}],"structuredContent":{"runId":"0d6c2f0e-6f0b-4a53-9d0c-5d1f6a7be210","state":"working","doing":"calling shell","next":"Call wait_agent_run with this runId to wait for its answer."},"isError":false}}
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"The new test never runs: its name does not begin with test_."},{"type":"text","text":"The run 0d6c2f0e-6f0b-4a53-9d0c-5d1f6a7be210 of Reviewer: completed.\nSpent: 11250 tokens in, 640 out.\nFiles changed: REVIEW.md."}],"structuredContent":{"runId":"0d6c2f0e-6f0b-4a53-9d0c-5d1f6a7be210","state":"completed","answer":"The new test never runs: its name does not begin with test_.","spent":{"inputTokens":11250,"outputTokens":640},"changed":["REVIEW.md"]},"isError":false}}
```

## Sessions

Each client's calls are kept in a Tureen session, titled "MCP: " and the name the client gives (or "MCP: an unnamed client"). The limits, the budget, the handles and **Allow for This Session** are that session's.

- **The older form** (it opens with `initialize`): one session for each connection. Each time the client starts `tureen mcp`, or each HTTP protocol session, makes a new one.
- **The newer form** (revision 2026-07-28): one session for each client name, for as long as Tureen's background service runs. Two connections with the same name share it; after the service restarts, the name gets a new one.

A session's calls run one at a time, in the order they came, and are answered each as it ends. A call the client cancels is stopped, and so are the calls under way when the client closes `tureen mcp`. A session deleted from the Activity window takes no more calls: the client's next call starts a new session with the same title.

**Each run of an agent is a session of its own,** titled with the client's name and the agent's, such as "MCP: example-client: Reviewer". The client's own calls go on beside it, and the agent sees none of them, nor their handles.

## The Activity window and the command line

What outside clients did is kept with what commands did, apart from the history:

- **Activity**, in the main menu, lists each client's session: "MCP: " and its name, how many calls, how they ended, **From an MCP client**, when it was made and what it cost. Each run of an agent a client started is listed as a session of its own, an **Agent Run**, with its whole timeline; one that was refused as it began, for a model not allowed say, is listed too, as refused. A row opens the session read-only. **Delete** removes it; an outside client's session cannot be kept in the history. A call the client asks its own user about shows "waiting for the client's user", and its card has nothing to answer: only the client can.
- `tureen history list --activity` lists commands' and MCP clients' sessions, newest first. `tureen history show ID` shows one, call by call, and says it was made by an MCP client. `tureen history export` does not export a tool session; `tureen history show ID --json` gives it whole.
- `tureen settings list --profile mcp` shows the values outside clients get, and `tureen rules list` lists their rules among the others, each marked **For MCP clients only**.
- The activity is kept for **Keep activity for (days)** (30), under **Command Line** on the **General** page, one value for commands and MCP clients.
- The background service's log, `daemon.log` in the data folder (see [Data and upgrades](data-and-upgrades.md)), names each client once, with its version and the protocol's revision.

## Who is trusted

Tureen treats the programs running under your login as you. Any of them can start `tureen mcp` without a token, as it could open your files, and gets what you set up for outside clients. Tureen does not try to tell those programs apart from you, or from its own window: a program that connects to Tureen's background service and says it is Tureen's window is believed. What keeps an outside client within bounds is what you set on the **MCP Clients** page: the tools, the models (none until you add one), the agents (none until you allow one), the limits, the budget and when to ask.

- **A `tureen mcp` started by Tureen's own agent,** or by a program the agent started, may list the tools and is refused every call, so Tureen's agent cannot call Tureen through the back door.
- **Over HTTP, the token is what lets a request in.** Tureen does not look at which program sent it, so any program that has the token can use it, a program Tureen's agent started included. That holds for `run_agent` too: such a program that has the token can start an agent you allowed to outside clients. Keep the token from programs you do not want to use Tureen, and make a new one if it may have got out.
- **In the newer form a client is known by the name it gives,** over HTTP and over `tureen mcp` alike, and the two share it. A program that gives another's name gets that client's session, and can wait for its agent's run, read the answer and stop it. Over HTTP it needs the token for that.

## An example exchange

A client that opens with `initialize` sends these lines, one JSON message a line, through `tureen mcp`: the opening, the notification that follows it, a request for the list of tools, and a call of `list_models`:

```json client
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"example-client","version":"1.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_models","arguments":{}}}
```

Tureen answers each request, and not the notification. The version is your Tureen's. The list of tools is shortened here: each tool also has its description and the schema of its arguments. With no model allowed yet, `list_models` says so, and says where to allow one. A result's words are also in its structured part, under `_tureen`, for a client that gives its model only that part:

```json server
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-11-25","capabilities":{"tools":{"listChanged":false},"resources":{}},"serverInfo":{"name":"tureen","title":"Tureen","version":"0.21.0"}}}
{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"search_collection","title":"Search Collection","annotations":{"readOnlyHint":true}},{"name":"list_models","title":"List Models","annotations":{"readOnlyHint":true}},{"name":"view_image","title":"View Image","annotations":{"readOnlyHint":true}},{"name":"read_result","title":"Read Stored Result","annotations":{"readOnlyHint":true}},{"name":"generate_text","title":"Generate Text"},{"name":"decide","title":"Decide"},{"name":"generate_image","title":"Generate Image"},{"name":"read_document","title":"Read Document","annotations":{"readOnlyHint":true}},{"name":"fetch_url","title":"Fetch Web Page"},{"name":"render_diagram","title":"Render Diagram","annotations":{"readOnlyHint":true}}]}}
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"No models are allowed for this run. The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page.\n{\"kind\":\"chat\",\"count\":0,\"listed\":0,\"hosts\":[]}"}],"isError":false,"structuredContent":{"kind":"chat","count":0,"listed":0,"hosts":[],"_tureen":{"note":"No models are allowed for this run. The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page."}}}}
```

## Not built yet

- Prompts for recipes.
- A switch, a list of models or a list of agents for each client: every outside client gets the same.
- An output schema for the tools other than `search_collection` and `read_document`.
- A token kept anywhere but the keyring, for HTTP without one.
- Showing, in the Activity window or `tureen history show`, that a call was approved by the client's user rather than in Tureen. It is recorded, not yet shown.
