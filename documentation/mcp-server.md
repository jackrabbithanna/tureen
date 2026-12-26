# MCP server

Programs that speak the Model Context Protocol (MCP), such as an editor, a coding assistant or another agent, can use Tureen's tools: list your models, ask one of them for text, a decision or an image, search a collection, look at an image or fetch a web page. The program is the *client*; Tureen is the *server*. The client's calls go through Tureen's hosts and keys, under rules you set for outside clients alone on the **MCP Clients** page of Preferences.

A client reaches Tureen in one of two ways:

- **Over standard input and output:** the client starts `tureen mcp`, which starts Tureen's background service if it is not running. This is the usual way, and works with Tureen's window closed.
- **Over HTTP:** the client sends requests to `http://127.0.0.1:<port>/mcp` with a token. It is off until you switch it on, and works only while Tureen is in use.

Nothing an outside client asks for can go beyond what you set: until you add a model on the **MCP Clients** page, a client can list things and search, but no model can be used.

## What a client can do

### The tools

| Tool | What it does | Asked about, as Tureen starts |
| --- | --- | --- |
| `list_models` | Lists the models outside clients may use, of one kind (chat, decision or image), or the collections | Never |
| `search_collection` | Searches a collection of the [knowledge library](knowledge.md) for passages | Never |
| `view_image` | Gives back an image made earlier in the same session | Never |
| `read_result` | Reads a page of a result stored earlier in the same session, or one part of it | Never |
| `generate_text` | Asks a model for text, with images and a JSON Schema if wanted | On a paid host, every time |
| `decide` | Asks a decision model questions about a text or an image | On a paid host, every time |
| `generate_image` | Asks an image model for images | On a paid host, every time |
| `fetch_url` | Fetches a web page and reads its text | Every time, for each site; an address on this computer or your local network every time, whatever you answered before |

Each tool has a switch on the **MCP Clients** page, all on to start with. A tool switched off is not listed, and a call to it is refused as a call to a tool that does not exist. `generate_text`, `decide` and `generate_image` can only use a model you have allowed for outside clients (see [What outside clients may use](#what-outside-clients-may-use)).

A call's result is text the client's model can read, with a JSON object beside it where the tool gives one. A tool that fails, a call that is refused and a limit that is reached are results too, marked as errors, with words that say why: the client's model reads them like any other result. Only a call to a tool that does not exist, and a malformed request, are protocol errors.

**What a result keeps.** A tool's text, decision or image is stored in the session as a *handle*, such as `text#1` or `image#2`, and a later call of the same session can use it: `{"ref": "image#2"}` passes an image on, and `{{text#1}}` puts a text into a prompt. A handle means nothing in another session.

**Images** come inline in the result up to 1 MiB. A larger one comes as a link, `tureen:artifact/<id>`, which the client reads with `resources/read`. Tureen gives no file path.

### What is not offered

- **Prompts, logging, completions and resource subscriptions** are not served. `resources/list` answers with an empty list: the only resources are the links to a session's own images and files.
- **None of these tools changes your files or runs a command.** The tools that read and change files, run commands and use git (see [Files, commands and git](os-agent.md)) are never listed to an outside client, and a call of one is refused as a call to a tool that does not exist. They are an agent's run's, in a working folder you granted it, with its sandbox and its questions in Tureen's window; a client that can start `tureen mcp` can read your files and run commands itself already.
- **Tureen does not pass on the tools of other MCP servers** it uses (see [Outside MCP servers](mcp-client.md)). An agent of yours is offered only where the setting `mcp_server.agents` allows it: a client then gets three more tools, `run_agent`, `wait_agent_run` and `stop_agent_run`, and the agent works with its own tools in the folders that setting names. No agent is allowed to start with.
- **Tools declare no output schema.** The tools that only look things up are marked read-only.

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

In a new Claude Code session, `/mcp` shows whether `tureen` is connected and lists its eight tools, named `mcp__tureen__fetch_url` and so on. Claude Code asks you, as it does for any tool, whether its model may call one. Tureen's own question comes after that: Claude Code can ask its user, so Tureen's question appears in Claude Code too, and not on Tureen's card (see [A client that can ask its own user](#a-client-that-can-ask-its-own-user)). `claude mcp remove --scope user tureen` takes Tureen out again.

Tried with Claude Code 2.1.337 over standard input and output, natively: it uses the newer form of the protocol (revision 2026-07-28).

## What outside clients may use

The **MCP Clients** page of Preferences holds what every outside client gets. All clients get the same. These settings are changed in Tureen's window only: no command and no client can change them.

- **Tools:** a switch for each tool. A client that keeps the list it was given (the newer form lets it for up to a minute) sees a change within a minute.
- **Models:** the models outside clients may use, empty to start with: "Nothing is allowed yet: an outside client may use no model until one is added here." Check a host to allow all its models, or pick one and press **Add Model**. With a paid model allowed, the page says that a client's user may approve its use, which may cost money. A call that names a model not on the list, or a role bound to one, is refused with words that say where to allow it.
- **When to Ask:** for each class of call (paid hosts, reading, writing files, running commands, network access), **Allow Without Asking**, **Ask Once per Run** or **Ask Every Time**, for outside clients alone. As Tureen starts, a paid host and the network are asked about every time, and reading is not.
- **Limits:** **Maximum tool calls** (50) and **Cost budget** (none), counted for each client's session across its calls. A call past a limit is refused. **Maximum tool calls** may be empty, **Unlimited**: a client's calls are then never refused for their number, and where no budget is set for them the row warns: **No cost budget is set. With no limit here, nothing stops an outside program’s calls. A cost budget counts nothing on a host that gives no price.** The run time limit is not checked for an outside client's calls. A limit emptied under **Run Limits** on the **Tools** page is for every profile, outside clients included, unless this page has a number of its own. 0 allows no call. A session's calls run one at a time, in the order they came.
- **Rules:** the answers Tureen keeps for outside clients (**Always Allow** and **Never Allow**, below). Remove one to be asked again. These rules apply to outside clients only, and the rules for the window and commands do not apply to them.
- **HTTP:** above.

## Approval

A call that the **When to Ask** settings and the rules do not allow is asked about. A model not allowed, a tool switched off, a **Never Allow** rule and a limit reached are refused before any question.

Who is asked depends on the client.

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

## Sessions

Each client's calls are kept in a Tureen session, titled "MCP: " and the name the client gives (or "MCP: an unnamed client"). The limits, the budget, the handles and **Allow for This Session** are that session's.

- **The older form** (it opens with `initialize`): one session for each connection. Each time the client starts `tureen mcp`, or each HTTP protocol session, makes a new one.
- **The newer form** (revision 2026-07-28): one session for each client name, for as long as Tureen's background service runs. Two connections with the same name share it; after the service restarts, the name gets a new one.

A session's calls run one at a time, in the order they came, and are answered each as it ends. A call the client cancels is stopped, and so are the calls under way when the client closes `tureen mcp`. A session deleted from the Activity window takes no more calls: the client's next call starts a new session with the same title.

## The Activity window and the command line

What outside clients did is kept with what commands did, apart from the history:

- **Activity**, in the main menu, lists each client's session: "MCP: " and its name, how many calls, how they ended, **From an MCP client**, when it was made and what it cost. A row opens the session read-only. **Delete** removes it; an outside client's session cannot be kept in the history. A call the client asks its own user about shows "waiting for the client's user", and its card has nothing to answer: only the client can.
- `tureen history list --activity` lists commands' and MCP clients' sessions, newest first. `tureen history show ID` shows one, call by call, and says it was made by an MCP client. `tureen history export` does not export a tool session; `tureen history show ID --json` gives it whole.
- `tureen settings list --profile mcp` shows the values outside clients get, and `tureen rules list` lists their rules among the others, each marked **For MCP clients only**.
- The activity is kept for **Keep activity for (days)** (30), under **Command Line** on the **General** page, one value for commands and MCP clients.
- The background service's log, `daemon.log` in the data folder (see [Data and upgrades](data-and-upgrades.md)), names each client once, with its version and the protocol's revision.

## Who is trusted

Tureen treats the programs running under your login as you. Any of them can start `tureen mcp` without a token, as it could open your files, and gets what you set up for outside clients. Tureen does not try to tell those programs apart from you, or from its own window: a program that connects to Tureen's background service and says it is Tureen's window is believed. What keeps an outside client within bounds is what you set on the **MCP Clients** page: the tools, the models (none until you add one), the limits, the budget and when to ask.

- **A `tureen mcp` started by Tureen's own agent,** or by a program the agent started, may list the tools and is refused every call, so Tureen's agent cannot call Tureen through the back door.
- **Over HTTP, the token is what lets a request in.** Tureen does not look at which program sent it, so any program that has the token can use it, a program Tureen's agent started included. That holds for `run_agent` too: such a program that has the token can start an agent you allowed to outside clients. Keep the token from programs you do not want to use Tureen, and make a new one if it may have got out.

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
{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"search_collection","title":"Search Collection","annotations":{"readOnlyHint":true}},{"name":"list_models","title":"List Models","annotations":{"readOnlyHint":true}},{"name":"view_image","title":"View Image","annotations":{"readOnlyHint":true}},{"name":"read_result","title":"Read Stored Result","annotations":{"readOnlyHint":true}},{"name":"generate_text","title":"Generate Text"},{"name":"decide","title":"Decide"},{"name":"generate_image","title":"Generate Image"},{"name":"fetch_url","title":"Fetch Web Page"}]}}
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"No models are allowed for this run. The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page.\n{\"kind\":\"chat\",\"count\":0,\"listed\":0,\"hosts\":[]}"}],"isError":false,"structuredContent":{"kind":"chat","count":0,"listed":0,"hosts":[],"_tureen":{"note":"No models are allowed for this run. The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page."}}}}
```

## Not built yet

- Resources for collections and their documents, and prompts for recipes.
- A page in Preferences for the agents outside clients may start.
- A switch or a list of models for each client: every outside client gets the same.
- An output schema for each tool.
- A token kept anywhere but the keyring, for HTTP without one.
- Showing, in the Activity window or `tureen history show`, that a call was approved by the client's user rather than in Tureen. It is recorded, not yet shown.
