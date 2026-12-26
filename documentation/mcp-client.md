# Outside MCP servers

Tureen can use the tools of MCP servers that other people wrote: a server that searches the web, reads an issue tracker or works with your notes. Tureen is then the *client*, and the server's tools are offered to Tureen's own runs beside Tureen's own tools, with the same approval cards, limits and record. (For the other direction, programs that use Tureen's tools, see [MCP server](mcp-server.md).)

A server is reached in one of two ways:

- **A program on this computer (stdio):** Tureen starts the program and talks to it over its standard input and output, in a sandbox if you choose (see [In a sandbox](#in-a-sandbox)). Not in the Flatpak (see [In the Flatpak](#in-the-flatpak)).
- **An address (HTTP):** Tureen sends requests to the server's address, over Streamable HTTP, with the headers you give it, such as a token.

Each tool of a server is named `server__tool`: the server's name, two underscores, then the tool's own name. A tool `search` of a server named `web` is `web__search`.

Servers are added and changed on the **MCP Servers** page of Preferences, in Tureen's window only. No command and no MCP client can add, change or remove one.

## Adding a server

On the **MCP Servers** page, **Add Server** opens a form:

| Field | What it is |
| --- | --- |
| **Name** | Letters and digits, with single hyphens or underscores between them, up to 32 characters. It begins the name of each of the server's tools. `tureen` cannot be used, nor another server's name in any case |
| **Started As** | **A Program on This Computer (stdio)** or **An Address (HTTP)** |
| **Command** | The program to start, found on the `PATH` (see [What a stdio server gets](#what-a-stdio-server-gets)) or given as a full path. It is started directly, never through a shell |
| **Arguments, separated by spaces** | The program's arguments. Quote an argument that holds spaces, as in a shell |
| **Working Folder** | The folder it starts in, as a full path; empty for the one Tureen's background service runs in |
| **Environment** | Values given to the program (**Add Environment Value**) |
| **Address** | An `http://` or `https://` address. An address on this computer or your local network is allowed |
| **Headers** | Headers sent with every request (**Add Header**), such as `Authorization` |
| **When to Ask** | The server's trust level: see [When Tureen asks](#when-tureen-asks) |
| **Required** | A run that uses this server fails when it does not start (see [Starting a server for a run](#starting-a-server-for-a-run)) |
| **Let an Agent's Model Answer Its Questions** | Off unless you switch it on: see [A server's questions](#a-servers-questions) |
| **Time to Start**, **Time for a Call** | In seconds, for this server alone; empty for the defaults (see [Time limits](#time-limits)) |

An environment value or a header can be marked **Secret**: see [Secrets](#secrets). An environment value that changes which program runs or how it loads, such as `LD_PRELOAD`, `PYTHONPATH` or `NODE_OPTIONS`, is refused when the server is saved. `PATH` is allowed.

**Test** starts the server as the form has it, without saving it, lists the tools it offers, and ends it. It runs as a task with **Cancel**. When it fails, it says why: the command was not found (with the `PATH` that was searched), the server ended before it finished starting, the address did not answer, the token was refused, and so on.

**Save** keeps the server. **Saving after a test accepts the tools the test found** (see [New and changed tools](#new-and-changed-tools)). A server saved without a test has no tool accepted yet, and its row says so: **No tool is accepted yet: test the server, then save it, to accept its tools.** Test it and save it again to accept them.

Each server's row on the page says how it is: **Off**, **Not started**, **Starting…**, **Connected** or **Failed:** with why; and **Tools to look at:** with a count when some wait for you. Its switch turns the server off or on; its log button shows its log (see [The log](#the-log)). The row opens the server's settings, with its tools listed below them, and **Remove Server**, which removes its rules, its tools and its secret values with it.

### Changing a server

A server's name, trust level, folder, environment, headers, time limits and switches can be changed at any time. **Changing its command, arguments or address makes it another program.** Before such a change is saved, Tureen asks, **Remove Its Rules and Tools?**: the rules made for it, the tools accepted of it and each tool's own switch and trust level are removed when it is saved, and its tools must be tested and accepted again.

A server that is switched off, removed, or changed in how it is reached (a secret value included) is ended at once, and a call waiting on it fails, saying so.

### Importing and exporting

**Import Servers** reads a file in the forms other programs write: the `mcpServers` of Claude Desktop and Claude Code, the `servers` of VS Code's `mcp.json` or settings, and goose's `extensions` (its YAML). It shows what the file holds before anything is kept:

- **Each server arrives off, with no tool accepted.** Test it, then save it, to accept its tools.
- **A name that is taken**, or that Tureen cannot use, is offered another, which you can change.
- **A value that looks like a secret** (a header named `Authorization`, or an environment value whose name ends in `KEY`, `TOKEN` or `SECRET`) is offered as secret: **Looks like a secret: kept in the keyring and never shown again. Off, it is kept as plain text.**
- **A variable the other program fills in**, such as VS Code's `${input:…}` or Claude Code's `${VAR}`, is not filled: an environment value or a header that holds one is left out, and one in a command, an argument, a folder or an address is kept as written. Each is said.
- **A server of type `sse`** is kept as one reached over HTTP, since Tureen speaks Streamable HTTP only, and said.
- **An entry that cannot be read** is said by its name, and the others still arrive.

**Export Servers** writes the list in Claude Desktop's `mcpServers` form, a server over HTTP with `"type": "http"` as Claude Code writes it. **Secret values are never exported:** each is written as `<secret: not exported>`, which Import leaves out. The trust level, **Required**, the time limits, the switch for a model's answers, **Tell This Server the Agent’s Folders**, and **Run in a Sandbox** with its folders and its **Network** switch are not in the file, which is another program's form; a server imported from one is not in a sandbox, has its network on, and is told no folder. [The settings file](settings-file.md) carries all of them, as Tureen's own form: a server it adds arrives off with no tool accepted, and a change it makes to a server here switches that server off.

### An example

A server named `example` is a program, `example-server`, that offers one tool, `echo`, which gives back the text it is sent. On the page, it is **Name** `example`, **Started As** **A Program on This Computer (stdio)** and **Command** `example-server`. In a file that **Import Servers** reads:

```json example
{"mcpServers": {"example": {"command": "example-server"}}}
```

**Test** finds its one tool, `echo`: **Tools found: 1. Saving the server accepts them.** **Save** keeps the server, at **Ask Every Time**, and accepts `echo`, which is now the tool `example__echo`. From a terminal:

```sh
tureen tools call example__echo --args '{"text": "Hello"}'
```

prints the tool's text and the handle it was stored under:

```text output
Hello
(stored as text#1)
```

The server does not mark `echo` read-only, and is at **Ask Every Time**, yet the call is not asked about: a call you type is not (see [A call you type](#a-call-you-type)). A model's call of it in an agent run is.

A server over HTTP that takes a token, imported from this file:

```json web
{"mcpServers": {"example-web": {"type": "http", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer YOUR-TOKEN"}}}}
```

arrives off, its `Authorization` header offered as secret. Kept as secret, it is exported as:

```json exported
{
  "mcpServers": {
    "example-web": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "<secret: not exported>"
      }
    }
  }
}
```

## New and changed tools

**A tool you have not looked at stays off.** A server's tools are offered to runs only once you have accepted them, and only as they were when you accepted them:

- **Saving a server after a test** accepts every tool the test found.
- **A new tool**, one the server lists that you never accepted, is listed under the server marked **New: not yet accepted.**, and off.
- **A changed tool**, whose description, input schema or read-only and other hints differ from what you accepted, is marked **Changed since it was accepted.**, and off. A changed description is shown beside the one you accepted, under **Accepted** and **Now**.
- **Turning a tool's switch on accepts it** as it is now. **Accept All**, with the count of tools that wait, accepts every marked tool and leaves each switch as it was: a tool you switched off stays off.

Tureen sees a change when it reads the server's tool list again: each time it starts the server, when the server says its list changed, and, for a server of the newer protocol form, once the time the server gave for its list has passed. A tool that changed is no longer offered, and a call of it, even one a run was about to make, is refused: "… is no longer the one the user accepted". It comes back once you accept it.

Each tool also has a switch and a trust level of its own. A tool Tureen cannot use, for example one whose input schema it cannot read, is listed with why it was left out, and the server's other tools still work.

## When Tureen asks

An outside tool's call is checked as any tool's call is, with one difference: **the server's trust level decides whether to ask**, in place of the **When to Ask** settings of the **Tools** page, which are not read for outside tools.

| When to Ask | What is asked about |
| --- | --- |
| **Ask Every Time** (the default) | Every call |
| **Ask for Writes** | A call of a tool the server does not mark read-only |
| **Allow Without Asking** | Nothing |

A tool can have a level of its own, which wins over its server's; **The Server's Level** is the default. A **Never Allow** rule, a tool switched off, the models allowed and the limits on a run come before the trust level, as for any tool, and **Always Allow** rules and **Allow for This Run** come after it.

**Read-only.** A tool the server marks read-only (MCP's `readOnlyHint`) counts as a call that reaches the network; any other tool, one with no marks included, counts as one that changes things. That is the server's own claim, read from the definition you accepted: a server that changes it changes the tool, which then waits for you again.

**The card.** A call that is asked about waits on the same card as Tureen's own tools' calls (see [Approvals](agents.md#approvals)), worded as the server's: **Allow echo of the outside server example to run? This tool comes from outside Tureen.** It offers **Allow Once**, **Allow for This Run**, **Always Allow**, **No** and **Never Allow**. **Always Allow** and **Never Allow** keep a rule for that server's tool, listed in Preferences on the **Tools** page under **Rules**, with the server's name; `tureen rules list` lists it too.

**What comes back.** A tool's text becomes a handle such as `text#1`, an image one such as `image#1`, and a structured value the call's structured result, as Tureen's own tools' results do. Audio and links to resources are not fetched: the model is told, in a line, what the server gave. An error the tool gives is the call's error, in the server's words. A tool's description and result are the server's text, not Tureen's: a result may hold words aimed at the model, and it cannot change what a run may do.

## Choosing tools in a session

**No outside tool is chosen to begin with,** in any kind of session: a server with eighty tools would cost context in every request.

- **Agents:** the tab's **Tools** page lists Tureen's tools, then each server's under a heading of its own, sorted by name. A heading has a switch for all its tools and says how many are chosen, **2 of 9 chosen**, over a switch for each tool; nothing opens or closes. **Search tools** shows only the tools whose title holds the words typed.
- **Chats:** the **Tools** list under **Options** groups them the same way. A chat runs only tools that read or reach the network, so a tool its server does not mark read-only is listed and cannot be turned on: **Only in an agent run: its server does not mark it read-only.**
- **Commands:** `tureen run --tools` and `tureen chat --tool` name outside tools by their `server__tool` names; `tureen run --tools all` names every tool `tureen tools list` gives, outside ones included. Without `--tools`, `tureen run` has Tureen's own tools only. `tureen tools list` lists the tools you accepted and left on.
- **Recipes:** a recipe's `tools` may name outside tools. One that names an outside tool that is off, not accepted or gone says which, and why.

The record says where a call went: in the timeline, the Activity window and `tureen history show`, an outside tool's call says **From outside Tureen: the server example, its tool echo**.

**Many tools.** A run sends the model at most 40 outside tools' definitions (the setting `mcp_client.max_tools`, not shown in Preferences). With more chosen, the tool list says so: **Tools of outside servers chosen: 52. With more than 40, the model is not sent them all: it searches among them for the ones it needs.** Such a run starts with none of their definitions and one more tool of Tureen's, `find_tools` (**Find Tools**): the model gives it words, and it gives back the best matches among the tools chosen, at most five at a time, matched by words in their names and descriptions, with no model and no network. A tool found is offered for the rest of the run. In a chat it finds only tools their servers mark read-only, and each new turn starts again with `find_tools`. At or under the limit, nothing changes.

## Starting a server for a run

A server is started when something first needs it, and kept running between calls:

- **A run** starts the servers of the outside tools it has chosen before its first request, once its other checks have passed. Each start is a step of the run, **Starting the MCP server example**, with **It may take up to 60 seconds.** and **Cancel**.
- **A call** of a server that is not running starts it first, under the same time limit.
- **Test** starts a server of its own, and ends it.

A server is closed after 10 minutes with no call (`mcp_client.idle_seconds`), and every server is ended when Tureen's background service stops. One running server is shared by the window and commands. A server that crashes fails the calls waiting on it, and is started again at the next call that needs it.

**A start that fails** is said in the run. What follows depends on **Required**:

- **A required server** that does not start fails the run before the model is asked anything: **The MCP server example is required, and it did not start: …**
- **A server that is not required** has its tools left out of the run, and the run goes on without them: **The MCP server example did not start, so its tools are left out of this run: …**
- **A start that ran out of time** asks first, where somebody can answer: **Try Again With 120 Seconds**, twice the time, for that start alone (at most an hour), or, for a server that is not required, **Go On Without Its Tools**.

## A call you type

`tureen tools call server__tool` calls an outside tool as it calls one of Tureen's own:

```sh
tureen tools list
tureen tools call example__echo --args '{"text": "Hello"}'
```

**Typing the call is the approval.** It is not asked about, whatever the server's or the tool's trust level and whether or not the server marks the tool read-only. A script can therefore run any outside tool you have accepted and left on, with no question. What still stands in its way: a server or tool switched off, a tool not accepted or changed since, a **Never Allow** rule and the limits. A tool that is off, not accepted or gone is not in `tureen tools list`, and a call of it says there is no such tool.

A model's calls in a command (`tureen run`, `tureen chat --tool`) are asked about by the trust level as in the window, on the terminal (see [Approval](command-line.md#approval)); `--yes network` and `--yes write` let those classes run unasked for that run.

## A server's questions

While one of its tools runs, a server may ask a question: a short form to fill in, such as a choice or a name (MCP's *elicitation*). Tureen answers form questions, in both forms of the protocol. The question belongs to the call that is running, and it is always shown as the server's question, never as Tureen's.

**In the window,** it waits on a card in the run's timeline (in an agent's tab, a chat, or the Activity window for a command's run), **Question from the MCP server example**: Tureen's words, **The MCP server example asks a question during the call of its tool echo.**, then **The server's words**, shown as text from outside, and the form: a field for each thing asked, required ones marked, defaults filled in. A field that is not required is sent only when you set it (**Leave empty**). The answers:

| Button | What it does |
| --- | --- |
| **Send** | Sends the form, once what is filled in fits what the server asked for |
| **Decline** | Says no to the question |
| **Cancel** | Dismisses it |
| **Stop Run** | Ends the run |

A question waits as an approval does, up to **Approval wait (seconds)**, and with the same notification when it is not in view. Not answered in time, it is declined; a run stopped or deleted cancels it. The time a question waits does not count against the call's time limit.

**On a terminal,** a command asks it there: the server's words, then **a** (fill in the form and send it), **d** (decline) or **c** (cancel); Enter alone declines. With **a**, each field is asked for in turn, with its kind and its choices; Enter alone leaves out a field that is not required, and the form is checked against what the server asked for before it is sent.

**With nobody to ask,** the question is declined at once and the record says why: a command with no terminal (and without `--ask-window`), and a prompt recipe's run with nobody there.

**The agent's model may answer** only where all of these hold: the server's **Let an Agent's Model Answer Its Questions** is on (it is off unless you switch it on); the run is an agent run from the window; and nobody is there, that is, no Tureen window is open and no notification can be sent. The question then goes to the run's model as text from outside, with the form. Its answer is checked against the form and sent, or declined if it does not fit; the model may also decline. The timeline and `tureen history show` say **Answered by the model:** and what it sent. With the switch off, the question is declined. With somebody there, the card is shown and the model is not asked.

A question whose form Tureen cannot show (a field that is not text, a number, yes or no, or a choice from a list) is declined, saying why. A request to open a web address or to run a model (sampling) is refused. A question asked when no call of Tureen's is running is declined.

A request to list folders (roots) is refused too, unless the server's switch **Tell This Server the Agent’s Folders** is on. It is off to begin with, for every server, of either kind, and says: **While a call of an agent’s run with a working folder waits, the server may ask for the folders that run works in, and is told their real paths. A server reached over HTTP is told them too, and may be on another computer. A change takes effect when the server is next connected.** With it on, a server that asks while one of its calls waits is told the folders of that call's run, when the run, an agent's or a recipe's, has a working folder: the working folder first, then the run's other folders, a folder granted for that run alone among them, each by its real path and named by its last part; a folder inside one already told is left out. A call from a chat, from a run with no working folder, or typed by hand is told no folder, and so is a request that belongs to no call, or that comes while several of the server's calls wait with nothing saying whose it is. The server's log says how many folders it was told, never which. Changing the switch ends the server's open connection, so the next call connects as the switch then says. Tureen never tells a server that the folders changed.

## The log

What a stdio server writes on its standard error goes to a log of its own, with Tureen's notes on its starts and endings and on lines that were not the protocol's. A server over HTTP has one too, with Tureen's notes. Tureen never acts on what is in it, and never shows it to a model.

- **On the page,** each server's log button opens **Log of example**: the end of the log, at most 64 KiB. **Only the end of the log is shown.** when there is more.
- **The file** is `mcp-logs/<server id>.log` in Tureen's data folder (`~/.local/share/tureen/` in a native install; see [Data and upgrades](data-and-upgrades.md)). It grows to 1 MiB, is then moved to `<server id>.log.1`, replacing the one before, and begun again.

The background service's own log, `daemon.log` in the same folder, names each connection and each ending.

## Secrets

A value marked **Secret**, an environment value or a header, is kept in your desktop keyring and nowhere else: not in the database, an answer, an error, a log or an exported file. Once saved it is never shown again, only **Kept in the keyring**; enter a new value to replace it. It is removed from the keyring with its server.

- **With the keyring locked, or no keyring,** a server that has a secret does not start, and says why. Servers without secrets work.
- **A kept secret is sent only to the program or address it was saved for.** To **Test** a changed command or address, enter the value again.

## What a stdio server can do

**A server started over stdio runs as you, with no containment,** unless you switch on **Run in a Sandbox** for it (below). It can read and change your files, reach the network and start other programs, as any program you run can. Add only servers you trust as you would any program you install.

### What a stdio server gets

- **Its environment** is a few of Tureen's own values, `HOME`, `PATH`, `SHELL`, `TERM`, `USER` and `LOGNAME`, then the values you gave it. Nothing else of Tureen's environment reaches it, so it never sees your hosts' keys.
- **Its `PATH`** is the one Tureen's background service has, unless you give it one. A command not found says which `PATH` was searched; give the full path of the command, or a `PATH` of the server's own.
- **Its ending:** Tureen closes its input, waits five seconds, then sends that one process a terminate signal, and five seconds later a kill signal. Programs the server itself started (the `node` that `npx` starts, for example) are not signalled: one that is left behind ends by itself, and the server's log says it was left. In a sandbox, ending the sandbox ends the server and every program it started.

### In a sandbox

**Run in a Sandbox**, on the settings of a server started over stdio, runs it in a sandbox made with bubblewrap, as an [agent's commands](os-agent.md#contained) are. It is off unless you switch it on, and turning it on asks nothing. In the sandbox:

- **Your home folder and Tureen's data are hidden from the server,** and so are `/tmp`, `/run` and `/var/snap`. The rest of the system is seen read-only.
- **It can change only its working folder** and the folders you add under **Folders in the Sandbox** (**Add Folder…**), each **Read Only** or **Read and Write**, at most 16. With no working folder, it starts in the sandbox's own empty `/tmp`. The whole file system, your home folder, Tureen's own folders, a hidden or system folder and a `.git` folder cannot be added. Tureen suggests folders the server's command needs, such as where `npx` keeps its packages, each with **Add**; nothing is added until you add it.
- **Network**, shown under the sandbox's switch while it is on, is on to begin with, and turning it either way asks nothing. **On: the server can reach the network, and services on this computer.** No port list and no other rule of an agent's run narrows it. **Off: the server cannot reach the network, nor services on this computer.**
- Files that may hold secrets are not covered, and `.git` is not made read-only.

**It never runs outside the sandbox by itself.** Where the sandbox cannot start on this computer, the server is not started, and says why: **The server example is set to run in a sandbox, so it was not started.** A command that lies in a folder the sandbox hides, such as `~/.local/bin`, is not started either: the words name the folder to add, read-only. A server that starts in the sandbox and then fails says: **It was started in a sandbox, which hides your home folder and Tureen’s data from it: its log may say what it could not reach. Add that folder to the server’s sandbox, or run it without the sandbox.** **Run Without Sandbox**, beside it, switches the sandbox off, asked first: **Outside the sandbox the server can read and change every file you can, Tureen’s data among them.**

Servers run in their sandbox wherever it can start, whatever **Contain commands** on the **Folders** page says. Changing **Run in a Sandbox**, its folders or its **Network** ends a running server, and it starts again as changed at its next call; its accepted tools stay accepted, since the program is the same.

## In the Flatpak

**The Flatpak reaches servers over HTTP only.** A server started over stdio would run outside the sandbox, so:

- The form does not offer **A Program on This Computer (stdio)**, and the page says why: **In the Flatpak, Tureen reaches MCP servers over HTTP only: a server started over stdio would run outside the sandbox.**
- A stdio server that arrives by import is kept, off: **Off: the Flatpak does not start servers over stdio.** Its switch cannot be turned on.
- A call of such a server's tool fails with the same words.

Most stdio servers are started with `npx`, `uvx` or `docker`, which the sandbox does not have in any case. A native install has both kinds.

## Time limits

On the **MCP Servers** page, under **Time Limits**, for every server that has no time of its own:

| Setting | Default |
| --- | --- |
| **Time for an MCP server to start (seconds)** (`mcp_client.start_seconds`) | 60 |
| **Time for an outside tool call (seconds)** (`mcp_client.call_seconds`) | 300 |
| **Close an idle MCP server after (seconds)** (`mcp_client.idle_seconds`) | 600 |

## How Tureen speaks to servers

- **Both forms of the protocol:** the one of revision 2026-07-28, tried first, and the older one that opens with `initialize` (revisions 2024-11-05 to 2025-11-25). The form a server answered is remembered for 30 days, so it is not tried again at each start, and forgotten when its command, arguments or address change.
- **Over HTTP:** no proxy is used, and a redirect is not followed. A server that answers 401 or 403 is said to have refused its token; one that asks to sign in with OAuth is said to ask you to sign in.
- **Tureen's own MCP server does not pass these tools on:** a program that uses Tureen's tools over MCP never sees an outside server's tools.

## Not built yet

- Signing in to a server with OAuth from Tureen's window: until then, a server reached over HTTP must take a token in a header.
- Servers over stdio in the Flatpak.
- A server's resources and prompts, and its requests to run a model (sampling) or to open a web address. Tureen never tells a server that its list of folders (roots) has changed, and a server in a sandbox is told the run's folders as any server is, though its sandbox may not show them to it.
- A way to tell that a server's tools cost money: no outside call counts as a paid one.
- Changing `mcp_client.max_tools` in Preferences.
- A proxy for servers over HTTP.
