# Outside MCP servers

Tureen can use the tools of MCP servers that other people wrote: a server that searches the web, reads an issue tracker or works with your notes. Tureen is then the *client*, and the server's tools are offered to Tureen's own runs beside Tureen's own tools, with the same approval cards, limits and record. What a server offers to read, and the prompts it offers, can be used too, once you switch that on for it (see [Resources and prompts](#resources-and-prompts)). (For the other direction, programs that use Tureen's tools, see [MCP server](mcp-server.md).)

A server is reached in one of two ways:

- **A program on this computer (stdio):** Tureen starts the program and talks to it over its standard input and output, in a sandbox if you choose (see [In a sandbox](#in-a-sandbox)). Not in the Flatpak (see [In the Flatpak](#in-the-flatpak)).
- **An address (HTTP):** Tureen sends requests to the server's address, over Streamable HTTP, with the headers you give it, such as a token, or signed in to as you (see [Signing in to a server](#signing-in-to-a-server)).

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
| **Sign-in client** | For a server over HTTP: a **Client ID** and a **Client Secret**, which most servers do not need (see [An id of your own](#an-id-of-your-own)) |
| **When to Ask** | The server's trust level: see [When Tureen asks](#when-tureen-asks) |
| **Required** | A run that uses this server fails when it does not start (see [Starting a server for a run](#starting-a-server-for-a-run)) |
| **Let an Agent's Model Answer Its Questions** | Off unless you switch it on: see [A server's questions](#a-servers-questions) |
| **Resources and Prompts** | Off unless you switch it on: see [Resources and prompts](#resources-and-prompts) |
| **Time to Start**, **Time for a Call** | In seconds, for this server alone; empty for the defaults (see [Time limits](#time-limits)) |

An environment value or a header can be marked **Secret**: see [Secrets](#secrets). An environment value that changes which program runs or how it loads, such as `LD_PRELOAD`, `PYTHONPATH` or `NODE_OPTIONS`, is refused when the server is saved. `PATH` is allowed.

The form then has one of two buttons: **Test** for a program on this computer, and **Connect** for an address.

**Test** starts the program as the form has it, without saving it, lists the tools it offers, and ends it. It runs as a task with **Cancel**. When it fails, it says why: the command was not found (with the `PATH` that was searched), the server ended before it finished starting, and so on. A test proves that the program starts and lists its tools, not that each tool works.

**Test uses the sandbox the form shows** (see [In a sandbox](#in-a-sandbox)), for a new server too. A test made in another sandbox than the one the server is saved with accepts nothing: **The sandbox was changed after the test. Test again to accept the tools.**

**Connect** takes you from the address to the accepted tools without leaving the page, and one row says where it stands:

1. **Connecting…** Tureen looks at the name first, then tries the server. When that fails, the row says why: the address did not answer, the token was refused, and so on.
2. **… asks you to sign in**, for a server that does. Tureen saves the server and says which site your browser will open; **Open Browser** opens it (see [Signing in to a server](#signing-in-to-a-server)). Once you are signed in, Tureen reads the server's tools by itself.
3. **Tools found**, with their number and the list. **Accept Tools** accepts them, saves the server and closes the page.

If you give the sign-in up, or it fails, the row says so. The server stays saved, signed out, and what you typed stays: press **Connect** again, or **Remove Server**. If you leave the page while your browser is open, the sign-in goes on, and the server's row in the list then says **Tools to look at:** with their number.

**Which of the tools found a chat can use** is said above their list, after **Test** and **Connect** alike, unless the server marks every one read-only: **The server marks 31 of 66 tools read-only for chats.** It is what the server says of its tools, before you accept any (see [Choosing tools in a session](#choosing-tools-in-a-session)). Where the server says nothing of some, the line adds: **Once accepted, tools it says nothing of can be reviewed for chats under Tools, in this server’s settings.** (see [Trusting a tool for chats](#trusting-a-tool-for-chats)).

**Save** keeps the server. **Saving after a test, or after Connect found tools, accepts those tools** (see [New and changed tools](#new-and-changed-tools)). Otherwise no tool is accepted yet, and the server's row says so:

- **A program:** **No tool is accepted yet: test the server, then save it, to accept its tools.**
- **An address:** **No tool is accepted yet: connect to the server to accept its tools.** Saving a new one leaves its page open, so that you can connect at once: **Saved. Connect to sign in, if it asks, and to choose its tools.**

Each server's row on the page says how it is: **Off**, **Not started**, **Starting…**, **Connected**, **Asks you to sign in** or **Failed:** with why; and **Tools to look at:** with a count when some wait for you. Its switch turns the server off or on; its log button shows its log (see [The log](#the-log)). The row opens the server's settings, with its tools listed below them, and **Remove Server**, which removes its rules, its tools and its secret values with it.

### Changing a server

A server's name, trust level, folder, environment, headers, time limits and switches can be changed at any time. **Changing its command, arguments or address makes it another program.** Before such a change is saved, Tureen asks, **Remove Its Rules and Tools?**: the rules made for it, the tools accepted of it and each tool's own switch and trust level are removed when it is saved, and its tools must be found and accepted again. If you are signed in to the server, the question says that the sign-in is forgotten too. **Connect** asks the same before it saves another address.

A server that is switched off, removed, or changed in how it is reached (a secret value included) is ended at once, and a call waiting on it fails, saying so.

### Importing and exporting

**Import Servers** reads a file in the forms other programs write: the `mcpServers` of Claude Desktop and Claude Code, the `servers` of VS Code's `mcp.json` or settings, and goose's `extensions` (its YAML). It shows what the file holds before anything is kept:

- **Each server arrives off, with no tool accepted.** Open it, then test or connect to it, to accept its tools.
- **A name that is taken**, or that Tureen cannot use, is offered another, which you can change.
- **A value that looks like a secret** (a header named `Authorization`, or an environment value whose name ends in `KEY`, `TOKEN` or `SECRET`) is offered as secret: **Looks like a secret: kept in the keyring and never shown again. Off, it is kept as plain text.**
- **A variable the other program fills in**, such as VS Code's `${input:…}` or Claude Code's `${VAR}`, is not filled: an environment value or a header that holds one is left out, and one in a command, an argument, a folder or an address is kept as written. Each is said.
- **A server of type `sse`** is kept as one reached over HTTP, since Tureen speaks Streamable HTTP only, and said.
- **An entry that cannot be read** is said by its name, and the others still arrive.

**Export Servers** writes the list in Claude Desktop's `mcpServers` form, a server over HTTP with `"type": "http"` as Claude Code writes it. **Secret values are never exported:** each is written as `<secret: not exported>`, which Import leaves out. The trust level, **Required**, the time limits, the switch for a model's answers, **Tell This Server the Agent’s Folders**, **Resources and Prompts**, and **Run in a Sandbox** with its folders and its **Network** switch are not in the file, which is another program's form; a server imported from one is not in a sandbox, has its network on, is told no folder, and is asked for no resources or prompts. [The settings file](settings-file.md) carries all of them, as Tureen's own form: a server it adds arrives off with no tool accepted, and a change it makes to a server here switches that server off.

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

## Signing in to a server

Some servers over HTTP, many hosted ones among them, ask you to sign in, in your browser, instead of taking a token in a header (MCP's authorization, which is OAuth). Tureen learns that a server does when it first connects to it: the server's row on the **MCP Servers** page then says **Asks you to sign in**.

**Connect signs you in as you add the server** (see [Adding a server](#adding-a-server)). For later, a saved server's page has a row below its headers that says how your sign-in is:

| The row says | What it means | Its button |
| --- | --- | --- |
| **Sign-in** | The server has not asked you to sign in. You may sign in all the same | **Sign In…** |
| **Signed out** | The server asks you to sign in | **Sign In…** |
| **Signing in…** | A sign-in is under way in your browser | **Give Up** |
| **Signed in** | You are signed in, at the site named | **Sign Out** |
| **Sign in again** | Your sign-in has ended, the server now signs in at another site, or it asks for more rights than you gave | **Sign In…** |

**Only you start a sign-in,** with **Connect** or **Sign In…**. No run, command, test of a server or opening of the page starts one, and no command signs in or out.

### What a sign-in does

**Connect** and **Sign In…** sign you in the same way:

1. **Tureen finds where to sign in,** by asking the server and the sign-in site it names. This takes up to 30 seconds, and **Cancel** ends it. Nothing in what is sent names you.
2. **It says which site your browser will open,** and, where that site signs in for another, which one. After **Connect**, it also says that the server was saved. **Cancel** gives the sign-in up.
3. **Open Browser** opens it, and you sign in there as that site asks. Tureen sees nothing of what you type. Where the browser cannot be opened, Tureen shows the address with **Copy Address**, to open yourself. It is for you alone.
4. **Your browser comes back to Tureen,** at an address on this computer, with a page that says whether it worked. The server is then signed in to, and its next call uses it. Tureen reads the server's tools once, unless the server is switched off, so that new ones wait for you to accept them.

One sign-in is made at a time. It waits 10 minutes for you to finish in the browser, whether or not Tureen's window stays open, and is then given up. While one is under way for another server, **Connect** says which server it is for, and can be pressed again once it has ended. Where one fails, the row says why.

**The way back is one of three ports of this computer:** 21837, 21838 or 21839, the first that is free, on `127.0.0.1`, open only while a sign-in waits. When other programs hold all three, no sign-in can begin, and Tureen says so: close one of those programs and try again.

### What is sent, and what is kept

- **The sign-in site** learns that Tureen asks, by the address of Tureen's public description of itself, by registering Tureen there, or by the id you gave; which server the sign-in is for; and what you tell the site yourself.
- **The server** is sent a token the site made for it. The token goes to that server's address and to no other; another address for the server ends the sign-in.
- **The tokens are kept in your desktop keyring and nowhere else.** With no keyring, or with it locked, there is no sign-in, and Tureen says so before your browser opens. They are in no log, exported file or answer to a command, and no model reads them.
- **A token that ends is renewed** without asking you, where the site allows it. Where it does not, the row says **Sign in again**.

### Signing out

**Sign Out** forgets the tokens on this computer and asks the sign-in site to take them back. The row then says which happened:

- **Signed out. … confirmed that it took the sign-in back.** Nothing of the sign-in counts any more.
- **Signed out here. … did not confirm that it took the sign-in back: it may still count there until it ends.** The site has no way to take a sign-in back, or did not answer. This computer has forgotten it all the same. To end it at once, look in your account at that site for the programs you allowed.

### An id of your own

A few sign-in sites take only programs they know, and a sign-in to such a server fails, saying to enter a client id. To give it one:

1. Register a program at that site, in its settings for developers, under any name. Give it these three addresses to come back to: `http://127.0.0.1:21837/callback`, `http://127.0.0.1:21838/callback` and `http://127.0.0.1:21839/callback`.
2. Under the server's **Sign-in client**, enter the **Client ID** the site gave you, and the **Client Secret** if it gave one. The secret is kept in the keyring and never shown again. Left empty, the one kept stays, unless the id is changed.
3. **Connect** again, which saves the id and goes on with the sign-in.

### A server signed out, in a run

A run that chose the tools of a server you are not signed in to meets it as a server that did not start (see [Starting a server for a run](#starting-a-server-for-a-run)): the run goes on without its tools, or fails where the server is **Required**. A server that Tureen already knows to speak MCP's newer form is asked nothing as it starts: there, the run's first call of its tool fails instead, and the run goes on. Either way the words say what to do: **The server example asks you to sign in. Sign in to it in Preferences, under MCP Servers.** The run's model is told that the server asks you to sign in, and can tell you; it cannot sign in.

### A server with a token of its own

A server that you give an `Authorization` header is never signed in to: that header is sent as it is, and the page says **A server given an Authorization header is not signed in to.** Where the server asks for a sign-in all the same, **Connect** says so and opens no browser. To sign in instead, remove the header and connect.

## New and changed tools

**A tool you have not looked at stays off.** A server's tools are offered to runs only once you have accepted them, and only as they were when you accepted them:

- **Accept Tools**, after **Connect**, accepts every tool that was found. So does **saving a server after a test**.
- **A new tool**, one the server lists that you never accepted, is listed under the server marked **New: not yet accepted.**, and off.
- **A changed tool**, whose description, input schema or read-only and other hints differ from what you accepted, is marked **Changed since it was accepted.**, and off. A changed description is shown beside the one you accepted, under **Accepted** and **Now**.
- **Turning a tool's switch on accepts it** as it is now. **Accept All**, with the count of tools that wait, accepts every marked tool and leaves each switch as it was: a tool you switched off stays off.

Tureen sees a change when it reads the server's tool list again: each time it starts the server, when the server says its list changed, and, for a server of the newer protocol form, once the time the server gave for its list has passed. A tool that changed is no longer offered, and a call of it, even one a run was about to make, is refused: "… is no longer the one the user accepted". It comes back once you accept it. If you had trusted it for chats, that is over with its first change, and stays over even if the old tool comes back: [trust it again](#trusting-a-tool-for-chats) once you have looked at it.

Each tool also has a switch and a trust level of its own. A tool Tureen cannot use, for example one whose input schema it cannot read, is listed with why it was left out, and the server's other tools still work.

## When Tureen asks

An outside tool's call is checked as any tool's call is, with one difference: **the server's trust level decides whether to ask**, in place of the **When to Ask** settings of the **Tools** page, which are not read for outside tools.

| When to Ask | What is asked about |
| --- | --- |
| **Ask Every Time** (the default) | Every call |
| **Ask for Writes** | A call of a tool the server does not mark read-only |
| **Allow Without Asking** | Nothing |

A tool can have a level of its own, which wins over its server's; **The Server's Level** is the default. A **Never Allow** rule, a tool switched off, the models allowed and the limits on a run come before the trust level, as for any tool, and **Always Allow** rules and **Allow for This Run** come after it.

**The level decides about asking alone.** **Allow Without Asking** does not make a tool available in chats: that goes by the server's read-only mark, or by [your own trust](#trusting-a-tool-for-chats) where the server gives none.

**Read-only.** A tool the server marks read-only (MCP's `readOnlyHint`) counts as a call that reaches the network; any other tool, one with no marks included, counts as one that changes things: in an agent's run, and where its level is set, it is a tool that writes, so **Ask for Writes** asks about it. That is the server's own claim, read from the definition you accepted: a server that changes it changes the tool, which then waits for you again. In a chat alone, a tool you trust as read-only counts as one that reaches the network too: **Ask Every Time** still asks about it, and **Ask for Writes** does not.

**The card.** A call that is asked about waits on the same card as Tureen's own tools' calls (see [Approvals](agents.md#approvals)), worded as the server's, and says what the call is for: **Allow fetch of the outside server example for www.pbs.org? This tool comes from outside Tureen.** What it names comes from the call's own arguments, never from what the server says of its tool: the site of the one argument that is a web address, where the tool declares that argument, nothing else in the call reads as an address and the tool requires no other text; or else the one text the tool requires, in quotation marks, on one line and cut where it is long; or else nothing, and the question is **Allow echo of the outside server example to run?** Hidden characters in a text, and quotation marks that could end it early, are shown as their codes, and an address that holds one is not named. Where Tureen cannot be sure that what it would name holds none of the server's [secrets](#secrets), it names nothing: a server run as a program with a secret environment value is always asked about without it. It is there to read, and changes nothing about what your answer covers. The card offers **Allow Once**, **Allow for This Run**, **Always Allow**, **No** and **Never Allow**. **Always Allow** and **Never Allow** keep a rule for that server's tool, listed in Preferences on the **Tools** page under **Rules**, with the server's name; `tureen rules list` lists it too. **When to Ask…** on the card opens the server's page at its tools, where each tool's level is set; it answers nothing.

**Several calls at once.** When a model calls one outside tool several times in one reply, the calls are asked about together: **Allow 4 calls of fetch of the outside server example?** The card has a line for each call with what it is for, its arguments and a **No** of its own, which refuses that call alone; press it again to take it back. **Allow These 4** runs the calls you did not refuse, once. **Allow for This Run** and **Always Allow** run them too, and cover the later calls of the tool that they cover on the card of one call, whatever those are for: **Always Allow** keeps one rule. **No to All** refuses them all. In a chat each call keeps its own row and its **No**, and the last row has the buttons for all of them. Calls of another tool, or of another sub-agent, are a question of their own. On a terminal the calls are numbered under one question (see [Approval](command-line.md#approval)).

**What comes back.** A tool's text becomes a handle such as `text#1`, an image one such as `image#1`, and a structured value the call's structured result, as Tureen's own tools' results do. Many servers send one result twice, as text and as a structured value: where both say the same, the model is given it once. Where the call put a stored text in by its handle, the model is told after the result which text that was and how long, so that it sees a wrong handle (see [Approvals](agents.md#approvals)). Audio and links to resources are not fetched: the model is told, in a line, what the server gave, and for a link, where the server's **Resources and Prompts** is on and the agent has **Read Resource**, how to open it. An error the tool gives is the call's error, in the server's words. A tool's description and result are the server's text, not Tureen's: a result may hold words aimed at the model, and it cannot change what a run may do.

## Choosing tools in a session

**No outside tool is chosen to begin with,** in any kind of session: a server with eighty tools would cost context in every request.

- **Agents:** **Tools** in the tab's side pane lists Tureen's tools, then each server's under a heading of its own, sorted by name. A heading has a switch for all its tools and says how many are chosen, **2 of 9 chosen**. Each server's tools are folded under its heading at first: click the heading, or press Enter or Space on it, to open them, a switch for each tool, and again to fold them. Folding switches no tool. A server you opened stays open while its tab is open. **Search tools** shows only the tools whose title holds the words typed, in folded servers too.
- **Chats:** the composer's **Tools** page groups them the same way. A chat runs only tools that read or reach the network, so a tool its server says may change things is listed and cannot be turned on: **Only in an agent run: its server does not mark it read-only.** Where the server says nothing of a tool, you can [trust it for chats](#trusting-a-tool-for-chats) yourself: until then its row says **Only in an agent run until you trust it for chats: its server does not mark it read-only.**, and **Trusted by you for chats** once you do. **Review Tools…**, the first row under such a server, opens its page in Preferences at its tools; the chat and what you typed stay as they are. What a server's folded row says goes by which tools a chat can use:
  - **Every tool:** how many are chosen, as in an agent's panel, and a switch for all of them.
  - **Some:** **3 of 31 chosen for chat · 35 more in Agents**. The switch turns on the 31 a chat can use.
  - **None:** **The server hasn’t marked these tools read-only. Review them for chats or use them in Agents.**, or, where the server says of each that it may change things, **You can use them in Agents.** in its place. There is no switch; the row still opens to show the tools.
- **Commands:** `tureen run --tools` and `tureen chat --tool` name outside tools by their `server__tool` names; `tureen run --tools all` names every tool `tureen tools list` gives, outside ones included. Without `--tools`, `tureen run` has Tureen's own tools only. `tureen tools list` lists the tools you accepted and left on.
- **Recipes:** a recipe's `tools` may name outside tools. One that names an outside tool that is off, not accepted or gone says which, and why.

**Tools left off.** An agent is told how many tools of each server are switched off in its session, never which, so that it can say when a task needs one: **The server example has 7 more tools that are switched off. If the task needs one, say so: the user can switch it on in the Tools panel.** It is told apart how many wait in Preferences, to be accepted or switched on. A chat is told the same after its system prompt, of the tools a chat may use, where its model calls tools. The numbers are those of the run's beginning; a tool switched on counts from the next run. A server with every tool on is not mentioned. In an agent's session, **What Is Sent** shows these words (see [What is sent](agents.md#what-is-sent)). A run started by [a program outside Tureen](mcp-server.md) is told nothing about your servers.

The record says where a call went: in the timeline, the Activity window and `tureen history show`, an outside tool's call says **From outside Tureen: the server example, its tool echo**.

**Many tools.** A run sends the model at most 40 outside tools' definitions (the setting `mcp_client.max_tools`, not shown in Preferences). With more chosen, the tool list says so: **Tools of outside servers chosen: 52. With more than 40, the model is not sent them all: it searches among them for the ones it needs.** Such a run is sent none of their definitions, and two more tools of Tureen's. With `find_tools` (**Find Tools**) the model gives words, or a tool's name, and gets back the best matches among the tools chosen, at most five at a time, each with its description and parameters, matched by their names and the words of their descriptions, with no model and no network. With `call_tool` (**Call Tool**) it calls a tool it found, by its name. Such a call is the outside tool's own: the same questions, answers, rules and limits hold, and the timeline, a recipe saved from the run and `tureen history show` show the tool that was called. A definition too long for the model to be given whole is kept under a handle, for it to read a page at a time with **Read Stored Result**. In a chat, the model finds and calls only the tools a chat may use. At or under the limit, nothing changes.

The list of tools a run sends stays the same from its first request to its last, whatever the model finds. The list stands before the conversation, and many hosts read what they were sent before from a cache, faster and at a lower price: a tool added to the list would make them read the whole conversation anew. What the model found stays in the conversation, so it need not search for it again, in a later turn of the chat either.

### Trusting a tool for chats

Some servers say nothing of whether their tools change anything, so a chat can use none of them. If you know that such a tool only reads, you can say so yourself, one tool at a time:

1. **Open the server's tools.** In a chat, press **Review Tools…** under the server on the composer's **Tools** page; or open the server on the **MCP Servers** page of Preferences, and go to **Tools**.
2. **Turn on Trust as Read-Only in Chats** below the tool. It is off to begin with, and is there for a tool you accepted. Tureen asks first, naming the tool and its server, with the description you accepted and whether a call will ask: **Only trust ddg’s search if you know it won’t change anything. Tureen can’t enforce this. The tool can send data over the network.** Press **Trust for Chats**, or **Cancel**.
3. **Choose the tool in the chat,** on its **Tools** page, or name it with `tureen chat --tool`. Trusting a tool turns it on nowhere. With one of three trusted, the server's row in a chat says **0 of 1 chosen for chat · 2 more in Agents**.
4. **To take the trust back,** turn the switch off. Nothing is asked. It holds at once, also for a call that waits for your answer, which is refused. A call already sent to the server cannot be called back. You can do so while the tool or its server is off.

Whether a tool can be trusted goes by what its server says of it:

| The server says | In chats | On the tool's row |
| --- | --- | --- |
| That it is read-only | It can be chosen | **Marked read-only by the server** |
| Nothing of it | It can be chosen once you trust it | **Trusted by you for chats**, once you do |
| That it is not read-only, that it destroys something, or a hint that is not a yes or a no | Never | **Not available in chats: the server says that it may change things, or says it in a way Tureen can’t read.** |

- **No switch for a whole server.** **Accept All** trusts none of its tools either.
- **Everything else still holds:** a **Never Allow** rule, the limits, the tool's own switch, and **When to Ask**: at **Ask Every Time** a chat's call of it asks, at **Ask for Writes** it does not.
- **A question about it in a chat** can be allowed once or for the run; a lasting answer is given by its **When to Ask** level.
- **Chats alone.** In an agent's run, a recipe and a call you type, the tool stays one that may change things.
- **It lasts until the tool changes.** It is for the tool as you accepted it, and is gone with its first change, with the server, and with a change of the server's command, arguments or address. Accept the changed tool, then trust it again. No export has it.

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

**Server Settings…** on the step of a start that failed opens the server's page in Preferences, or the list of servers where it was removed.

**What the model is told.** An agent and a chat are told that a server was left out, with how many of its tools the run now lacks, so that the answer can say so: that it did not start, did not start in time, asks you to sign in, or was stopped by you as it started. The reason in full, which may name folders and hold the server's own words, stays on the step and is not sent.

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

## Resources and prompts

Beside its tools, a server may offer things to read, its *resources*, such as files, records or pages, and *prompts*, texts it made to be chosen. Tureen asks a server for neither until you switch on **Resources and Prompts** in its settings. The switch is off to begin with, for every server, of either kind, and says: **Let agents open what this server offers to read, and offer its prompts where you write a message. What a resource or a prompt says is the server’s, not yours.** You need not accept any of the server's tools for it.

### What an agent can open

With the switch on for a server, an agent has one more tool, **Read Resource** (`read_resource`), whether or not it has any of the server's tools. With it the agent lists what the server offers, or opens one address: one the server listed, one that a pattern the server listed makes with its blanks filled in, or one that a tool of the server linked in its result. An address the server did not give is not opened.

It asks you by the server's trust level, as a read-only tool of that server would: at **Ask Every Time**, about each list and each reading; at **Ask for Writes** and **Allow Without Asking**, about neither. **Always Allow** holds for that server alone, and is listed among the rules as **Read Resource**. A chat's model does not have the tool, nor does a program that uses [Tureen's MCP server](mcp-server.md).

At most 2,000 resources and 200 patterns of a server are listed, and a resource of more than 16 MiB cannot be read. A user name and password in an address are never shown, to you or to the model.

### Attaching one to a message

While a server has the switch on, the message field has a second button, **Attach from a Server**. In a chat it attaches a copy of what you choose: see [Attaching from a server](chats.md#attaching-from-a-server). In an agent's tab it writes the resource's name and address into the task instead, and the agent opens it with **Read Resource**.

### Saving one to a collection

**Save to Collection…**, in the same dialog of a chat and on a text from a server in a chat, keeps a copy in your knowledge library, with where it came from: see [Saved from an MCP server](knowledge.md#saved-from-an-mcp-server). An agent can keep what it opened too, with **Add to Collection**, once you say yes.

### Prompts

Begin a message with `/`, in a chat or in an agent's tab, and the server's prompts are offered as you type, each as `server:prompt`; in an agent's tab they stand after your skills. Up and Down move, Enter or Tab takes one, Escape closes the list. At most eight prompts are shown at once, so type more of the name to find one.

- **A prompt with blanks** opens a small form for them, the required ones marked, with suggestions where the server gives any. **Insert** goes on.
- **Its text is put in the message** in place of the `/` and the name you typed, for you to read and change; the rest of the message stays. Nothing is sent until you send it.
- **An image, a text or a PDF that comes with it** is attached in a chat. In an agent's tab, and where it cannot be attached, it is left out, and Tureen says what was.
- **A name typed and sent is not a prompt.** Only one chosen from the list is asked for.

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

**Run in a Sandbox**, on the settings of a server started over stdio, runs it in a sandbox made with bubblewrap, as an [agent's commands](os-agent.md#contained) are. It is off unless you switch it on, and turning it on asks nothing: Tureen [tries the server in it](#trying-the-sandbox) at once. In the sandbox:

- **Your home folder and Tureen's data are hidden from the server,** and so are `/tmp`, `/run` and `/var/snap`. The rest of the system is seen read-only.
- **It can change only its working folder** and the folders you add under **Folders in the Sandbox** (**Add Folder…**), each **Read Only** or **Read and Write**, at most 16. With no working folder, it starts in the sandbox's own empty `/tmp`. The whole file system, your home folder, Tureen's own folders, `/tmp`, `/run`, `/proc`, `/dev`, `/sys` and `/var/snap` themselves, and a `.git` folder cannot be added; a folder in your home folder whose name begins with a dot, such as `~/.npm`, can. Tureen suggests folders the server's command needs, such as where `npx` keeps its packages, each with **Add**; nothing is added until you add it.
- **Network**, shown under the sandbox's switch while it is on, is on to begin with, and turning it either way asks nothing. **On: the server can reach the network, and services on this computer.** No port list and no other rule of an agent's run narrows it. **Off: the server cannot reach the network, nor services on this computer.**
- Files that may hold secrets are not covered, and `.git` is not made read-only.

**It never runs outside the sandbox by itself.** Where the sandbox cannot start on this computer, the server is not started, and says why: **The server example is set to run in a sandbox, so it was not started.** A command that lies in a folder the sandbox hides, such as `~/.local/bin`, is not started either: the words name the folders to add, read-only. A server that starts in the sandbox and then fails names the folders its program needs, where Tureen knows of any, or says: **It was started in a sandbox, which hides your home folder and Tureen’s data from it: its log may say what it could not reach. Add that folder to the server’s sandbox, or run it without the sandbox.** **Run Without Sandbox**, beside it, switches the sandbox off, asked first: **Outside the sandbox the server can read and change every file you can, Tureen’s data among them.**

Servers run in their sandbox wherever it can start, whatever **Contain commands** on the **Folders** page says. Changing **Run in a Sandbox**, its folders or its **Network** ends a running server. While the sandbox is on, Tureen then tries the server as changed, and ends it again; the server itself starts at its next call. Its accepted tools stay accepted, since the program is the same.

#### Trying the sandbox

When you switch **Run in a Sandbox** on for a saved server, or change its folders or its **Network** while it is on, Tureen starts the server in the sandbox, as it is saved, and ends it. A row says how that went:

- **Starting it in the sandbox…** Another change, or leaving the page, cancels it.
- **It started in the sandbox.** This proves the start, not every tool: **A tool may still need a folder that is not shown.**
- **It did not start in the sandbox.** The row says why. Where Tureen knows which folders are missing, **Add and Try Again** lists them, adds them, each **Read Only**, and tries again. Nothing is added unless you choose it, and the sandbox stays on.

A new server is tried by **Test** alone, which offers **Add and Try Again** too.

#### Which folders a program needs

- **In a Python virtual environment,** the environment's folder, the one with `pyvenv.cfg` in it.
- **Its Python,** where that lies in your home folder, as one from `uv` or `pyenv` does: the folder of that one version, or the folder that holds the versions where the environment names one through a link beside them.
- **Installed with `pipx`, `uv tool` or `npm`:** the folder of the command, and the folder of its environment or its package.
- **Any other program:** the folder it lies in.

Your home folder itself, `~/.local` and `~/.local/share` are never suggested. A program that lies right in one of them cannot run in a sandbox there: move it to a folder of its own, and give its full path.

## In the Flatpak

**The Flatpak reaches servers over HTTP only.** A server started over stdio would run outside the sandbox, so:

- The form does not offer **A Program on This Computer (stdio)**, and the page says why: **In the Flatpak, Tureen reaches MCP servers over HTTP only: a server started over stdio would run outside the sandbox.**
- A stdio server that arrives by import is kept, off: **Off: the Flatpak does not start servers over stdio.** Its switch cannot be turned on.
- A call of such a server's tool fails with the same words.

**Servers over HTTP work as in a native install,** hosted ones you [sign in to](#signing-in-to-a-server) among them: your browser is opened through the desktop's portal.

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
- **Over HTTP:** no proxy is used, and a redirect is not followed. A server that answers 401 or 403 is said to have refused its token; one that asks to sign in is [signed in to](#signing-in-to-a-server) by you.
- **Tureen's own MCP server does not pass these tools on:** a program that uses Tureen's tools over MCP never sees an outside server's tools.

## Not built yet

- Servers over stdio in the Flatpak.
- A server's requests to run a model (sampling) or to open a web address. Tureen never tells a server that its list of folders (roots) has changed, and a server in a sandbox is told the run's folders as any server is, though its sandbox may not show them to it.
- A way to tell that a server's tools cost money: no outside call counts as a paid one.
- Being told by a server that one of its resources changed: what you attached or saved is a copy, and is not renewed.
- Changing `mcp_client.max_tools` in Preferences.
- A proxy for servers over HTTP.
