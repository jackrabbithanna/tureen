# Files, commands and git

An agent's run given a working folder works in folders of your computer that you grant it. Besides Tureen's own tools (see [Agent runs](agents.md)), it lists, searches, reads, writes and edits files there, runs commands in its working folder, and works with the folder's git repository through a tool of Tureen's. These are the *OS tools*, which **Tools** in an Agents tab's side pane groups under **Files and Commands**. Only an agent's run with a working folder and [a recipe that works in a folder](recipes.md#a-recipe-that-works-in-a-folder) have them: a run with no working folder, a chat, any other recipe and a program that uses [Tureen's MCP server](mcp-server.md) never see them. Such a program can have them used only by starting [an agent you allowed it](mcp-server.md#starting-an-agent), in the folders you chose for that agent.

Where a sandbox can be started, every command runs inside one, and only the agent's folders can be changed. Where it cannot, each command is asked about first. Tureen says which holds for your computer in Preferences, on the **Folders** page, at the head of **Commands**.

## An example

A folder `~/notes` holds a file `ideas.md` and a folder `drafts`. In Preferences, on the **Folders** page, **Add Folder…** chooses it and **Grant Folder** grants it. Its **Trust Level** is **Write Without Asking**; for this example, choose **Ask Before Writing** in the folder’s settings. From a terminal, where your home folder is `/home/you`, a call you type lists it:

```sh example
tureen tools call ls --folder ~/notes --args '{"path": "."}'
```

```text output
/home/you/notes: 2 entries:
drafts/
ideas.md
```

and another reads the file:

```sh example
tureen tools call read --folder ~/notes --args '{"path": "ideas.md"}'
```

```text output
/home/you/notes/ideas.md (26 bytes) — all 2 lines:

Grow basil.
Fix the gate.
```

Neither is asked about: a call you type is not (see [A call you type](#a-call-you-type)). The same folder given to a model's run:

```sh
tureen run --host lab --model small-model --folder ~/notes "Add a heading to ideas.md."
```

makes the run work in `~/notes`, with the file tools. The first change it makes there is asked about on the terminal, once in the run, as **Ask Before Writing** says.

## Granting a folder

The agent works only in folders you grant it. A folder is given to it in three places:

- **In Preferences, on the Folders page:** **Add Folder…** under **Granted Folders** chooses a folder and asks **Grant This Folder?**; the question names the trust level it is granted at, and **Grant Folder** grants it. Choosing a granted folder opens its settings: **Trust Level**, **Network**, **Let Commands Read Secret Files**, **Project Instructions** (see [The project's instructions file](#the-projects-instructions-file)), **Variables**, **Bound Back for Tools**, **Repositories** and **Remove Folder**.
- **In an Agents tab, under the task:** **Working Folder** offers the granted folders, and **Choose Folder…** another, which is asked about the same way. **Further Folders** adds more folders to the run (**Add Folder…**). A folder inside a granted one is used under that grant, with no new grant: it is shown as **{path} (in {grant}, {trust})**. Under the working folder, and beside each further one, the tab shows the folder's trust level and **Folder Settings…**, which opens that folder's settings in Preferences, while a run is at work too. A folder inside a granted one has the settings of that grant. A level changed there is shown on the tab at once.
- **From a command:** `tureen run --folder PATH` asks on the terminal about a folder no grant holds, for that run alone; it is not added to the list. No command grants a folder for good (see [Command line](command-line.md#run)).

| Trust level | What the agent may do there |
| --- | --- |
| **Read Only** | The agent may read files here but never change them. |
| **Ask Before Writing** | The agent asks once in each run before it first changes files here. |
| **Write Without Asking** | The agent changes files here without asking. Asked first, as it is set. |

**The level a folder is granted at** follows **Writing files** (`approval.write`) on the **Tools** page of Preferences, or under **Asking** in the tab's side pane where that session has its own: **Write Without Asking** with **Allow Without Asking**, which is the default, and **Ask Before Writing** with either of the others. The question says which: **It is granted at the trust level “Write Without Asking”.** Your home folder, and a folder that holds it, are always granted at **Ask Before Writing**. A folder granted before keeps its level, whatever you change later: change it in the folder’s settings. Whether the agent asks before it changes a file in a granted folder is decided by that folder's own level, not by **Writing files**.

In every folder the file tools list, search and read without asking, a file that may hold secrets apart, unless you changed **Reading** on the **Tools** page. Anything outside the run's folders they ask about every time. One answer in an **Ask Before Writing** folder covers the run's later changes there, a commit through the git tool among them, whichever of **Allow Once** and **Allow for This Run** gave it. The card, and the question on a terminal, say so: **Allowing this change, once or for this run, also lets this run’s later changes of files in this folder go through without asking, a commit among them, but not one that also reaches the network, such as a pull.**

**Refused as a grant:** the whole file system (`/`), and a folder that is, or lies inside, Tureen's own data or settings. **Your home folder**, or a folder that holds it, is asked about a second time, **Grant Your Whole Home Folder?**: the agent could then reach every file of yours. A folder that holds Tureen's own folders, such as `~/.local/share`, may be granted. Tureen's own data and settings inside it are not part of the grant, and its settings say so: **The agent’s file tools ask every time before reading Tureen’s own data and settings inside it, and never change them. Commands in the sandbox do not see them, and while the folder is not read only, the sandbox runs no command in it.** The file tools do not search them either, and a model's read of a file there is asked about every time, as one outside the folders is.

**Remove Folder** ends the agent's work there; the folder's files stay as they are. A run working in it goes on, and what it then does there is asked about every time.

### A run that reviews a task

A run that [reviews a task](projects.md#reviewing-a-task) of a project's plan changes no file. For it, and for its sub-agents, each of its folders is **Read Only**, whatever its trust level:

- **Files:** writing and editing one is refused, and the agent is told that it is because the run reviews. A command in the sandbox finds the folders read-only. Where commands run outside the sandbox, one that is not on the list of plain reading commands asks every time, and can change your files if you allow it.
- **May Change Files,** over the tab's message and off to begin with, lifts that for a session: its files and commands then go by the trust levels you gave. Only you can switch it, never the agent. A run that is at work or waits goes on as it began, and the next run follows the change.
- **The git tool** never changes the repository in a review, and never fetches, pulls or pushes, with **May Change Files** on too. Reading the repository works.
- **What this does not hold:** the tools of [outside MCP servers](mcp-client.md) and the web go by their own settings, as in any run. A path outside the run's folders is asked about, as in any run.

## A run in a folder

An Agents tab's run works in a folder once a working folder is chosen under its task; with none, it has none of the file tools. **Run** is off while one of them is on and no working folder is chosen, and the line under the task says why and how to go on (see [Starting a run](agents.md#starting-a-run)). A recipe's tab, for a recipe that works in a folder, says **No folder is granted to the agent yet, so this recipe, which works in a folder, cannot run.** or **Choose a working folder: this recipe works in one of the granted folders.** The rest of the tab, the timeline, the approvals, the limits and the history are an agent's run's (see [Agent runs](agents.md)). **Save Task as Recipe…** saves the task as a recipe that works in a folder, to be run again in a folder chosen each time (see [Recipes](recipes.md#a-recipe-that-works-in-a-folder)).

The model is told the folders, how to read before it edits, that its commands have no terminal and no network unless the folder turns it on, and that git goes through the git tool. When the working folder's repository has changes that are not committed, the run's first turn says so once: **The repository in … has uncommitted changes.**

**Edits.** A model edits a file with the `edit` tool, or with search/replace blocks in its text. Which form a model gets is **Edit Format** at the head of its details in **Manage Models**: **Edit tool** or **Search/replace blocks**. A block is checked, asked about and kept as an `edit` call is. After several failed edits in a run, the timeline suggests the other form once.

**A model's context size.** Beside **Edit Format**, a chat model's details in **Manage Models** have **Context Size (tokens)**, empty unless you give one. Give it where the server does not say what context a model has, as a plain OpenAI-compatible server, Inference Manager or llama.cpp may not: enter the size the server loads the model with, and a run is warned, compacted and given results by it, and a chat's estimate warns by it. Without it, such a model is assumed to have 128,000 tokens, which **Assumed Context Size (tokens)** in Preferences changes (see [Limits](agents.md#limits)). The line under the row says what the host reports. A model with [fallback models](hosts-and-providers.md#fallback-models) is held to the smallest context among it and them. Where a server refuses a request as too long, the notice in the timeline leads to this row with **Set Context Size…**, and fills in the number the server named, where it named one, for you to apply.

- **On Ollama** the size is sent with each request to the model, never more than the model takes, so Ollama loads it at that size. A chat's own **Context size** option wins over it.
- **On LM Studio** it is not sent with a request, but **Load** and **Reload**, under **In Memory** on the same page, load the model with it (see [Loading models on LM Studio](hosts-and-providers.md#loading-models-on-lm-studio)). A model that LM Studio loads by itself, as a request comes, gets LM Studio's own size. As on any other host, the size never raises what the host reports.
- **On any other host** it is not sent and does not load the model at that size. It never raises what the host reports: a size over that changes nothing, and a lower one is what Tureen goes by.

`tureen settings model` prints and sets the same (see [Command line](command-line.md#settings-and-rules)).

## The project's instructions file

A project may hold instructions for agents in a file `AGENTS.md` at the top of its folder. A run whose working folder has one asks, before its first request, whether to read it into the run: **… has a file AGENTS.md, instructions its project wrote for agents. Read it into this run?**, with **Read It** and **Do Not Read It**.

- **Asked once.** The answer is kept on the folder's grant, as **Project Instructions** on its settings in Preferences: **Ask**, **Read** or **Do Not Read**. At **Read**, later runs read the file unasked; at **Do Not Read**, never; change it there. Where the working folder lies inside a granted folder, the answer is kept for the granted folder and every folder in it, and the question says so: a yes there reads the file of a run in any of them, unasked. A folder granted for one run alone keeps nothing. No rule is written for the answer.
- **What is read.** That name at the top of the working folder, and nothing else: no other name, and no file deeper in the folder. It is read as the `read` tool would read it unasked: a regular file inside the working folder. A link that leads out of the folder, a folder of that name, a name that may hold secrets (Tureen's list, or your **Files that hold secrets**) and an empty file are not read, and nothing is asked. At most 32 KiB is read, the default of **Project instructions at most (KiB)** in [Limits](agents.md#limits), cut at a character, and the model is told the file is longer.
- **Read once, as the run starts.** The text is kept in the run, and every request of the run sends that text, a later one's, one after a restart and a sub-agent's alike, never the file again. A change the agent makes to `AGENTS.md` during the run is not read into it.
- **Where it goes.** After Tureen's own rules and the folder's, and before [Your Instructions](agents.md#your-instructions) and the agent's own, under words that tell the model it is the project's own text and changes nothing of what the run may do.
- **Shown.** The head of the run says that it was read, with its size, **Read the project’s instructions, AGENTS.md (…).**, never its text; so do `tureen run` and `tureen history show`. It counts in the context's size.
- **From a terminal,** `tureen run --folder` asks on the terminal, **y** to read it and **n** not (see [Command line](command-line.md#approval)). With nobody to ask, the file is not read.
- A [recipe that works in a folder](recipes.md#a-recipe-that-works-in-a-folder) asks and reads the same; a run with no working folder never looks.

**A project's instructions are another's words.** Whoever wrote the file wrote text your model reads beside your task. It changes nothing of what the run may do: no tool, folder, trust level, limit or answer follows from it, and what is asked about or refused stays as it was, so a file that tells the model to use a tool you switched off meets the same refusal. But a file can still talk the model into something the rules allow: changes in a folder at **Write Without Asking**, or a command that runs unasked in the sandbox. In a folder you did not write, such as a repository you cloned, read its `AGENTS.md` before you answer **Read It**.

## The tools

| Tool | Title | What it does | When it asks |
| --- | --- | --- | --- |
| `ls` | **List Folder** | Lists a folder | Inside the folders, as **Reading** says (not, unless you change it); outside them, every time |
| `find` | **Find Files** | Finds files by name under a folder | The same |
| `grep` | **Search Files** | Searches file contents by a regular expression | The same |
| `read` | **Read File** | Gives a file, or a range of its lines; a PDF's text, a range of its pages at a time; an image is kept as a handle the model looks at with **View Image** | The same; and a file that may hold secrets, every time |
| `write` | **Write File** | Creates or replaces a file | By the folder's trust level; outside the folders, every time |
| `edit` | **Edit File** | Replaces one exact piece of a file's text | The same |
| `export_diagram` | **Export Diagram** | Draws a Mermaid diagram into an SVG or PNG file, new or replaced | The same |
| `shell` | **Run Command** | Runs a command line in the working folder | See [Commands](#commands) |
| `git` | **Git** | Works on the working folder's repository | See [The git tool](#the-git-tool) |

- **One more, beside `shell`:** `command` (**Running Commands**) waits for, reads, sends input to or stops a command that was still running when its `shell` call returned. It is offered wherever `shell` is, and is on in a new session: see [Commands that keep running](#commands-that-keep-running).

- **What a question says.** A read that names a path says where its content goes: **What it holds will be sent to {model} on {host}.** A write or an edit shows the file, its counts of lines added and removed, and the diff, and warns when a write shrinks a file sharply or an edit only deletes. An exported diagram shows the file and the diagram's Mermaid text. A command shows the command whole, its folder, its time limit and where it would run.
- **Limits.** How much `read`, `ls`, `find` and `grep` give a call follows the model's context: see [What a tool gives a model](#what-a-tool-gives-a-model). `read` says where to go on. A longer list is kept whole under a handle such as `text#1`, which **Read Stored Result** (`read_result`) pages. `read` reads files alone: a call of it with a handle is refused, in words that name `read_result`. `write` and `edit` change no file over 16 MiB.
- **Diagrams.** `write` and `edit` say in their result which new or changed Mermaid diagrams of a Markdown file are faulty, with the line and what is wrong; the file is written all the same. `export_diagram` writes nothing for a faulty diagram, and says what to mend. See [Diagrams in a project's files](diagrams.md#diagrams-in-a-projects-files).
- **A PDF** is read as its text, by `pages`, such as `"3"` or `"1-5"`, in place of the lines of other files. A call says how many pages the file has, which it gives and which of them have no text, and the pages to go on with. It gives whole pages while they fit what `read` gives a call; one page longer than that is cut, and `read` cannot give the rest of it.
  - **Its bounds:** at most 100 pages and 30 seconds a call. A PDF over 50 MiB is only described, and one with a password is refused.
  - **What is lost:** tables, columns and figures may be lost or out of order, and the model is shown no picture of a page. A scan is not read: the call says that the pages have "no text that can be read" and that "it may be a scan".
  - **Searching:** `find` finds a PDF by its name, but `grep` does not search inside one.
- **Never changed:** a `.git` folder, which only the git tool changes, and Tureen's own folders. A path in the folders that is, or goes through, a link leading out of them is refused for a change, in words that say where it leads. The searches follow no link, and do not enter `.git` or Tureen's own folders.
- **Files that may hold secrets**, such as `.env`, `.netrc`, `*.pem`, `*.key`, SSH keys and the files of `.ssh` and `.gnupg`: a `read`, `write` or `edit` of one asks every time, and its content is not shown on the card; `find` and `grep` list its name and skip its content. **Files that hold secrets** (`agent.guarded_files`) on the **Folders** page adds patterns of your own, such as `*.secret` or `private/*`, to Tureen's list; clearing it removes only yours.

### What a tool gives a model

What one call gives the model follows the context the calling model is loaded with, by the figure an agent's [Limits](agents.md#limits) give for one result: `read` and **Fetch Web Page** (`fetch_url`), whose purpose is reading, give up to twice the figure, the default of **Reading tools’ result (times a tool result)**; `ls`, `find`, `grep`, a command's output and `git` up to the figure. Each count of lines or entries goes with its bytes. With **Tool result share of the context (%)** and **Maximum tool result (tokens)** empty, and that factor at its default:

| The model's context | `read` | `ls`, `find` | `grep` | A command, `git` | `fetch_url` |
| --- | --- | --- | --- | --- | --- |
| 8,192 tokens | 8 KiB or 125 lines | 4 KiB or 125 entries | 4 KiB or 25 lines | 4 KiB or 50 lines | 8 KiB |
| 32,768 tokens | 32 KiB or 500 lines | 16 KiB or 500 entries | 16 KiB or 100 lines | 16 KiB or 200 lines | 32 KiB |
| 131,072 tokens | 128 KiB or 2,000 lines | 64 KiB or 2,000 entries | 64 KiB or 400 lines | 64 KiB or 800 lines | 128 KiB |
| 262,144 tokens and more | 256 KiB or 4,000 lines | 128 KiB or 4,000 entries | 128 KiB or 800 lines | 128 KiB or 1,600 lines | 256 KiB |
| Not known | 32 KiB or 500 lines | 32 KiB or 1,000 entries | 32 KiB or 200 lines | 16 KiB or 200 lines | 50,000 characters |

- **`fetch_url`** never gives more than 200,000 characters. A call that asks for a number of characters, `max_chars`, gets at most that many, and, where the context is known, no more than twice as many bytes as a call that asks for none, four times the figure by default, which its note says where that cuts it first.
- **Where the context is not known,** as on Ollama before the model is loaded, and for a call with no model, one typed with `tureen tools call` or an outside client's of [Tureen's MCP server](mcp-server.md), each tool gives what it gave before: the last row. For a call with no model, the two settings change nothing; in a run, **Maximum tool result (tokens)** set under 4,096 brings each tool down by its figure, never above the last row.
- **A small model reads a long file in more calls.** A file of 2,000 lines and 80 KB takes 16 calls of `read` on a model of 8,192 tokens, 4 on one of 32,768 and 1 on one of 131,072. **Maximum tool calls** is the same for each, so a small model spends more of it reading.

## Commands

A command runs in the run's working folder, one at a time in a folder, with no terminal and nothing on its standard input, unless the model asks to keep its input open (see [Commands that keep running](#commands-that-keep-running)). Where it runs is said on its card and in its result: in a sandbox with no network, in a sandbox with the network on, or on this computer, not contained.

- **Its environment** is a short fixed list (`PATH` as Tureen's background service has it, `HOME`, `USER`, `LOGNAME`, `LANG=C.UTF-8`, `TERM=dumb`, `PAGER=cat`, `NO_COLOR=1`, `GIT_EDITOR=true`, `PYTHONDONTWRITEBYTECODE=1`, so that Python leaves no `__pycache__` behind), then the folder's **Variables**. A variable that changes which program a command runs, such as `LD_PRELOAD`, is refused. A value marked **Secret** is kept in the keyring, and replaced by `[hidden]` wherever a command prints it.
- **Its time limit** is **Time for a command (seconds)** (`agent.command_seconds`, 120), unless the model asks for longer, up to **Longest time for a command (seconds)** (`agent.command_seconds_max`, 3600). At the limit it is sent a terminate signal, and two seconds later a kill signal; its result says it was stopped. In a run that has the tool `command` on, it is handed back still running instead: see [Commands that keep running](#commands-that-keep-running).
- **Its output:** standard output and error in one stream, as it came. The model gets the exit code and the end of the output, as much as [What a tool gives a model](#what-a-tool-gives-a-model) says for its context; the whole, up to 8 MiB, is kept under a handle. While it runs, the timeline shows **Output so far**, and `tureen run --trace` prints it.

Commands are in one of three modes, decided once as Tureen's background service starts and again when **Contain commands** changes. The **Folders** page shows the mode at the head of **Commands** with why: **Contained**, **Ask by Rule** or **No Shell**.

### Contained

**Contained:** each command runs in a sandbox made with bubblewrap (`/usr/bin/bwrap`). A contained command with the network off runs without being asked. One that does ask is asked about [once in a run](#asked-once-in-a-run). In it:

- **Only the run's folders can be changed,** and those of them that are **Read Only** cannot. The rest of the system is seen read-only.
- **Your home folder is empty,** apart from folders bound back for a project's tools (below). **Hide the home folder from commands** (`agent.hide_home`), switched off, shows it whole, read-only, but Tureen's own folders: the keys and passwords kept there can then be read and, with the network on, sent out. It is asked about before it is switched off.
- **Tureen's own data, settings and logs are hidden,** wherever they are. So are `/tmp` and `/run` (a command has an empty one of its own), `/var/snap`, every socket in the folders, and the session bus.
- **Every `.git` folder is read-only,** at any depth. A `git` command that would change a repository is refused with words that name the git tool; reading ones, such as `git status`, `git diff` and `git log`, run.
- **A file that also has a name outside the folders** (a hard link) is read-only, so the outside file cannot be changed through it.
- **Files that may hold secrets are covered:** a command cannot open them (**Permission denied**), remove, rename or replace them. Their count is said on the card and in the result: **3 files in its folders that may hold secrets are hidden from it.** **Let Commands Read Secret Files**, on a folder's settings, shows them to commands there, asked first.
- **Everything a command started ends with it,** the sandbox with it. Tureen looks once more, a second after it ended, and names any program still running in its result.

**What is not closed.** The sandbox shows the rest of the system read-only: `/etc`, `/media`, `/mnt` and other users' home folders as their permissions allow. Not covered as files that may hold secrets: one made after the command started, one in a folder bound back, `.git/config`, a hard link whose other name is outside the folders, a folder whose own name matches a pattern, and the home folder's files when it is shown. Tureen's own patterns leave out `.env.example`, `.env.sample`, `.env.template` and `cacert.pem` (a virtual environment's certificates), whatever their case: commands and the file tools treat them as any file, and the git tool's `add`, `diff` and `show` do not leave them out. A pattern of your own, a file under `.ssh`, and a pattern of several parts still cover them.

**Refused for commands, in words:** a folder that holds more files linked outside it than about 100 read-only places cover; one too large to check (200,000 entries, or 10 seconds); one that holds more than 2,000 files that may hold secrets; a folder that is or holds `/tmp`, `/run` or another place the sandbox hides; and a folder that is not **Read Only** and holds Tureen's own folders, such as a writable grant of your home folder or of `~/.config`. The file tools still work in each.

**Bound Back for Tools.** A project's tools often live in your home folder: `~/.rustup`, `~/.cargo/bin`, `~/.nvm/versions`, `~/.pyenv`, `~/go/pkg/mod` and `~/.deno/bin`. Tureen suggests one where the folder's files call for it; **Bind Back** shows it, read-only, to every command in that folder. Nothing is bound back until you confirm it, and only while the home folder is hidden.

### Asked once in a run

In the window, **Running commands** (`approval.execute`) is **Ask Once per Run** unless you change it. The first command of a run that would ask, asks. Your yes then covers the run’s later commands, in the sandbox or not and with the network or not, its sub-agents’ among them, and the card says so: **If you allow it, this run’s later commands run without asking too, in the sandbox or not and with the network or not.** Choose **Ask Every Time** to be asked about each, as a command from a terminal and an outside program’s are.

Still asked about each time, whatever you answered: a command that names a path outside the run’s folders or a file that may hold secrets, a command in a **Read Only** folder that would run outside the sandbox, a command outside the sandbox while the agent [plans first](planning.md). A yes to one of these does not cover commands of another kind after it. A command that names a file of a [skill](skills.md#scripts) is covered only by a yes to one that ran in the same place, in the sandbox or not, with the same network.

### The network

**Network**, on a folder's settings, is off unless you turn it on, asked first. With it on, a command in that folder asks before it runs, as a command does in [Ask by Rule](#ask-by-rule), and a command allowed can download and send out whatever it can read.

Where this computer's kernel can narrow it (Landlock), **Ports commands may connect to** (`agent.network_ports`, `22, 53, 80, 443` unless changed, at most 64) are the only TCP ports such a command may connect to, on any computer, this one included. Empty, it may connect to any port. What holds is said on the switch and on every card, for example: **With the network on, a command in this folder can connect to any computer, this one included, on TCP ports 22, 53, 80, 443 only, and cannot reach this computer’s abstract sockets; a local service on one of those ports is reachable, and so is anything over UDP.**

- **Needs Landlock ABI 4** to hold the ports, and ABI 6 to keep commands from this computer's abstract sockets. Below ABI 4, or with no Python of the system to put the rules on with, nothing narrows what commands reach, and the words say so: services on this computer and on the local network, a model server among them, can be reached.
- **Never narrowed:** UDP, and a service on this computer or the local network on a listed port.

### Ask by Rule

**Ask by Rule:** commands run on this computer, not contained. Such a command can do whatever you can, can read every file you can, files that may hold secrets among them, and, if it is stopped, programs it started may keep running. So a command asks before it runs, but:

- a single plain command that only reads, such as `ls`, `cat` or `wc`, whose every operand lies in the run's folders, runs unasked;
- a command line every piece of which a **Command Rule** allows runs unasked. **Always Allow** on a command's card keeps such a rule for the words the card shows (**A rule would cover every command that starts with:**); none is offered for a shell, an interpreter, or a program that deletes, moves, signals or downloads. In a session of a project, a rule can be [for that project alone](projects.md#approval-rules-of-a-project), in the folders its card names;
- a command that names a path outside the run's folders, in `.git` or Tureen's own folders, or a file that may hold secrets, asks every time, offered **Allow Once** and **No**;
- in a **Read Only** folder, a command not on the list of plain reading commands asks every time.

An installation is in **Ask by Rule** for one of these reasons, each said on the **Folders** page in these words. Each but the first goes on: **Until then, each command asks before it runs, by your rules.** Every one ends: **Such a command can read every file you can, files that may hold secrets among them.**

| Why | What the page says |
| --- | --- |
| **Contain commands** (`agent.contain`) switched off | Commands are not contained, because containing them is switched off. Each command asks before it runs, by your rules. |
| No bubblewrap | Commands cannot be contained because bubblewrap is not installed at /usr/bin/bwrap. Install the bubblewrap package to run them in a sandbox. |
| User namespaces off | Commands cannot be contained because this system has user namespaces turned off (user.max_user_namespaces or kernel.unprivileged_userns_clone is 0). |
| AppArmor | Commands cannot be contained because AppArmor does not allow /usr/bin/bwrap to create user namespaces. Install the AppArmor profile for this path to run commands in a sandbox. |
| Anything else | Commands cannot be contained because the sandbox did not start. Tureen’s log has bubblewrap’s own message. |

**Contain commands** is on unless you switch it off, which is asked first. A short list of commands is refused whatever else holds, a typed call's included. That list guards against accidents, not against a program that means harm: the sandbox is the boundary, and in **Ask by Rule** your answer is.

## Commands that keep running

In a run that has the tool `command` on, as a run with a working folder has unless you switch it off, a command still running at its time limit is not ended. Its `shell` call returns with a handle of the run's own, `c1`, `c2` and on, never given twice in a run, its output so far, and words that say it runs on, how to wait for it and when it is ended. Its step in the timeline says **Still running when the call returned.** The folder's turn passes to the next command at once, and the folder's repositories are looked at then, and again when the command ends.

The model works with it through `command` (**Running Commands**), by its handle:

| Action | What it does | Asked about |
| --- | --- | --- |
| `wait` | Waits until the command ends, or for the seconds the call gives | Never |
| `read` | Gives what it wrote since the last look | Never |
| `send` | Writes text to its standard input, at most 64 KiB a call, or closes its input | Every time, unless the command runs contained with the network off |
| `stop` | Ends it | Never |

`wait`, `read` and `stop` count toward **Maximum tool calls** and meet the limits as any call does, but a wait that came back with nothing ended is not counted.

- **Its input.** A command's standard input is empty unless its `shell` call keeps it open (`stdin`), which only a run that has `command` may ask for. It is a pipe, not a terminal. A `send` the command does not read within 5 seconds is given up, saying how much went.
- **Input is asked about every time,** offered **Allow Once** and **No**, never covered by a rule or an earlier answer, with no rule offered: what the program does with its input is no command line the rules can judge. The card shows the input and says, of a command that is not contained: **The input goes to this command, which is already running on this computer, not contained: the program that reads it may do with it whatever a command could, so this is asked about every time.** Only where the command runs contained with the network off is input decided as a contained command is, and sent unasked: it can do no more there than the command could. On the terminal of `tureen run`, it is **y** or **n**.
- **Its ending** is given once, to the call that finds it, with its exit code and output as a command's result is, the whole kept under a handle; then its handle is gone.
- **How many, and how long.** At most 4 of a run run on at once, the default of **Commands left running in a run** in [Limits](agents.md#limits): a further one still running at its limit is ended there, as before, and its result names those that run. Each lives at most **Longest time for a command (seconds)** (`agent.command_seconds_max`, 3600) from its start, and is then ended.
- **Whose.** A command belongs to the agent that started it: another agent of the run cannot use its handle.
- **When it is ended.** When its agent ends, a [sub-agent](agents.md#sub-agents) that ends, fails, is stopped or closed; when its run ends, however it ends; and when Tureen's background service closes in order, which waits up to 10 seconds for them. A run that waits for your answer keeps its commands, and so does a sub-agent that waits with it. After the background service starts again, none is left, and a handle used then says so.
- **Not contained,** ending a command ends its one process: programs it started may keep running, as [Ask by Rule](#ask-by-rule) says. If Tureen's background service is killed rather than closed, a command kept running that is not contained, and any program it started, go on until they end by themselves; a contained one ends with the service. In the Flatpak, a command run on this computer through [host access](#host-access) ends when the service's connection goes, and one in the Flatpak's own sandbox runs on until it ends by itself.
- **Where it is not kept:** a command you type with `tureen tools call`, a recipe's check, the git tool, and a run with `command` off end a command at its limit, as before.

## The git tool

The git tool works on the repository at the top of the working folder, on this computer and outside the sandbox, with Tureen's own options. The model never writes a git command line: it names an operation, and Tureen builds the arguments.

| Operations | What they do | When they ask |
| --- | --- | --- |
| `status`, `diff`, `log`, `show` | Read the repository | As a read: not inside the folders |
| `add`, `commit`, `branch` (make one, or list them), `switch`, `restore`, `stash` (`push`, `list`, `pop`, `apply`) | Change it | As a write to the folder, by its trust level. A `restore` of the working tree asks every time: it discards changes that **Revert** cannot put back |
| `fetch` | Fetches a remote's branches | As a call that reaches the network |
| `pull` | A fetch, then a fast-forward of the current branch | As a write that also reaches the network |
| `push` | Sends the current branch to the same name on the remote | Every time: no rule, earlier answer or `--yes` covers it |

- **Which repositories:** only those the folder held when it was granted or last looked at, listed under **Repositories** on its settings. A repository that appears later, a nested one or a folder granted for one run alone is refused. **Look Again** takes the folder's repositories, and their remotes, as they are now. After each command, Tureen looks at the folder's repositories; what a command changed there that git does not make itself (a new submodule, a `.git` moved or linked elsewhere, a rebase left pending) is said in the command's result, and the git tool waits until you look again: **The git tool waits for this folder to be looked at again.**
- **Pinned and off:** your global and system git configuration (`~/.gitconfig`) is not read, hooks do not run, nothing is signed, no pager or editor starts, and submodules are not entered. A commit is made by the repository's own `user.name` and `user.email`; with none, it is refused. A repository whose own configuration names a program (an include, a filter, a diff or merge driver, a hook) is refused, naming the key. Where a `.gitattributes` names a `filter=`, such as git-lfs's, the changing operations are refused, since the filter is set in the configuration Tureen does not read.
- **Never continued:** a rebase, merge, cherry-pick, revert or bisect left pending. The changing operations are refused until you finish it yourself.
- **Files that may hold secrets** are left out of `add`, `diff` and `show` unless named, and one named asks every time.
- **Which git:** the first `git` on the `PATH` of Tureen's background service, version 2.36 or later, and none in a folder a command may change.

### Fetch, pull and push

- **Which remotes:** one the repository names, by its name, `origin` unless the branch says another. Only remotes recorded with the folder: a remote added or changed since is refused until **Look Again**, which lists the remotes and asks first.
- **Over SSH, the SSH agent's socket and nothing else.** Tureen passes `SSH_AUTH_SOCK` and runs `ssh` with no configuration file, so host aliases in `~/.ssh/config` do not work; your `~/.ssh/known_hosts` is read, and a host not in it is refused. No key file is read. With no SSH agent, a remote over SSH is refused before git starts.
- **Over HTTPS, fetch and pull only,** with no credentials: no `~/.netrc`, credential helper or proxy, and an address that holds a user name is refused. A push over HTTPS, plain HTTP, `git://` and other schemes are refused.
- **A remote that is a folder** must lie in the run's folders and be a repository its folder recorded; a push goes only to a bare repository in a folder that is not **Read Only**.
- **Push** sends the current branch alone. Its card names the remote's address, the branch and how many commits; what runs is checked against what you answered, and a difference refuses it. A forced push, a push of tags and a mirror are refused.
- **Pull** is fast-forward only: branches that have diverged are refused, and the fetch stands.

## A call you type

`tureen tools call` reaches the OS tools by their names, `ls`, `read`, `shell`, `git` and the rest, though `tureen tools list` does not list them:

```sh
tureen tools call shell --folder ~/notes --args '{"command": "wc -l ideas.md"}'
```

- **`--folder PATH`** is the folder the call works in: where a command runs, and what a relative path is taken against. It must be one a granted folder holds; any other is refused, with nothing asked. A typed `shell` needs it.
- **Typing the call is the approval.** It is not asked about, whatever its class: a write in an **Ask Before Writing** folder, a command with the network on, a path outside the folders, a push. `--yes` changes nothing here.
- **What it does not skip:** every refusal. A **Read Only** folder is not changed, `.git` and Tureen's own folders are not changed, a link leading out is not written through, the list of refused commands and a **Never Allow** rule hold, and a command still runs in the sandbox where commands are contained: typing lifts the question, not the sandbox.

A model's calls in `tureen run --folder` are asked about on the terminal, as in the window (see [Approval](command-line.md#approval)); `--yes write` lets its writes in an **Ask Before Writing** folder run, and `--yes execute` is refused.

## Agents in one folder

The [sub-agents](agents.md#sub-agents) of a run with a working folder share its folders, and their calls are put in order as one agent's calls are: a change of a file whose path meets another's, a command, and a git operation that changes the repository each wait their turn, whichever agent made them. A call still waiting its turn when the run stops to ask something does not run, and its agent is told to make it again.

- **A `write` over a file another agent changed** since this agent last read or changed it is refused, as any file that changed is: see [A file that changed since it was read](#a-file-that-changed-since-it-was-read).
- **What the agents are told:** the orchestrator, to divide the work so that no two agents write the same files; a sub-agent, that other agents may change files while it works, and not to undo a change it did not make.
- **Revert** and **Revert All** (see [Revert](#revert)) put back a sub-agent's changes with the orchestrator's: they are all the run's.

Agents of different sessions may work in one folder too, and nothing holds them back. While another session has a run there that is not finished, one that is queued, works, waits for you or is paused, the tab says so under the task: see [The lower part](agents.md#the-lower-part).

## A file that changed since it was read

In every run, with sub-agents or without, `write` and `export_diagram` replace a file only while it holds what the agent last saw in it. Tureen keeps a hash of the whole file with each `read`, `edit`, `write` and `export_diagram`, also where the agent read only a part, and compares it just before the file is replaced.

- **Refused:** a file that changed, a file that was deleted, and a file made where the agent had found none. Nothing is written, and the agent is told to read the file again; then it can write. A `read` and a `write` sent together do not count as reading first: the agent had not seen what the `read` gave.
- **Whoever changed it:** another agent of the run, an agent in another session, your editor, a formatter, a checkout, or a command of the agent's own, which costs it one more `read`. The agent is told that another session changed the file, where Tureen knows it, and never that session's title.
- **In the run,** the step says for you which it was, and that nothing was written: another agent of the run; another session, by its title as it is now, with **Show**, which opens it; a file that was deleted, or made there since; or a change that Tureen does not know the maker of. A session deleted since is **another session**.
- **Only content counts.** A file that was changed and changed back is written.
- **In a session's later runs,** what its agent saw in the earlier ones still counts. A sub-agent goes by what it saw itself.
- **An `edit`** needs nothing more: it matches its text against the file as it is now, and where that fails, its words say to read the file again. An `edit` of a file that changed since the agent read it still edits; the agent's next `write` of that file is then refused until it reads it again.
- **A file larger than 16 MiB** has no hash kept, and `write` does not replace it.
- **Not caught:** a file the agent never looked at, which is replaced as before; a link that was pointed at another file after the agent read it, since that other file is one it never looked at; and a program outside Tureen that writes in the instant between the comparison and the replacement.

## What a run changed

Under each run that changed files, once it has ended, the timeline has a line of how many files and lines, such as **3 files changed, 12 lines added, 4 removed, 1 more by commands or git**, with **Show Changes**. A run that changed nothing has none. While a run works, or waits for an answer, **Changes**, a button in the strip at the tab's right edge, shows what it has changed so far in the pane beside the run (see [The files it changed](agents.md#the-files-it-changed)); in the Activity window, **Show Changes** is at the foot of the session's page once a file has changed.

**Show Changes** opens the **Changes** window beside the main one, one for each session:

- **This Run** shows one run's changes, any run of the session that changed something, chosen by its first words and when it started. **The Whole Session** shows those of all its runs.
- **The files,** each with its path from the working folder, **Made** or **Changed**, its lines added and removed, the agents that changed it where there are more than one, and **Changed since** or **Removed since** where it no longer holds what was written last.
- **The file chosen** is one diff, from what the file held before its first change to what the last one wrote, however many edits lay between. **Previous Change** (Alt+Up) and **Next Change** (Alt+Down) go from one changed place to the next. Where no diff is shown, it says why: the file is not text, is larger than 1 MiB, took more than 2 seconds to compare, may hold secrets, or what it held is no longer kept. A file that may hold secrets shows its name and how many lines, and no line of it.
- **Changed by a command, by git or by something else** lists, by name alone, the other files that changed while the run worked, and under one that another session changed too, that session, with **Show** (see [What commands changed](#what-commands-changed)).
- **Revert…** puts back the file chosen, and **Revert All…** every change of the run or of the session shown.

The window follows a run at work, and what is put back in another window or from a terminal.

`tureen history changes` lists the same from a terminal: see [history](command-line.md#history).

**What is kept for it.** Tureen keeps in its database what a file held before each change by `write`, `edit` or `export_diagram`, and what was written, until you delete the session. So a run that rewrites large files makes the database larger.

### What commands changed

Tureen does not see what a command does to a file. So it asks git which files of the working folder's repository differ, once before the run's first request, and again each time the run stops to ask you something and as it ends. It names those that came to differ meanwhile. Where the file tools of an agent in another session changed one of them meanwhile, **Also changed by** and that session's title stand under it, with **Show**, which opens the session: a command of this run may have changed the file as well. Of any other, one your own editor changed among them, a line under the list says that Tureen cannot tell who changed it.

- **Only a git repository with its top at the working folder** is followed. In any other folder, one deeper inside a repository among them, a run that ran commands says **Commands ran in this run. What they changed is not followed.**
- **What is not named:** a file git ignores, one a command changed and then added or committed, one it put back as it was, and one it deleted that git did not track.
- **A large repository** may not be read: where git takes more than 5 seconds, or more than 20,000 files differ, the window says that what commands or git changed is not known. At most 2,000 files a run are named, and then how many more there are.

## Revert

What `write`, `edit` and `export_diagram` changed can be put back, from the window and from a terminal. Each file step in the timeline has **Revert**, and **Revert All…**, in a tab's **More Actions** and at the foot of a session's page in the Activity window, puts back every change of the newest run of the session, its sub-agents' among them, the last first. The [Changes window](#what-a-run-changed) puts back one file, any run or the whole session. Each asks first, and a revert is off while a run of the session is working or waiting for an answer.

- Reverting one change also puts back the run's later changes of that file.
- **A file changed since** by something else, a later run of the session among it, is not put back without asking: **Files Changed Since** names it, and **Revert Anyway** puts it back, losing what changed since.
- A file the run made is removed, if it still holds what was written.

**What Revert does not put back:** what commands or git changed, and folders that were made, which stay. In a git repository the files that commands or git changed are [named](#what-commands-changed), and nothing of what they held is kept.

**From a terminal,** `tureen revert` puts back a run's changes, once asked: see [revert](command-line.md#revert). A command an agent runs is refused it.

## Outside MCP servers in a sandbox

An outside MCP server started over stdio can run in a sandbox of its own: **Run in a Sandbox**, on the server's settings, off unless you switch it on. See [Outside MCP servers](mcp-client.md#what-a-stdio-server-can-do).

## In the Flatpak

The Flatpak cannot start its own bubblewrap, so its agent works in one of three kinds of folder, and its commands run in the Flatpak's sandbox or, with host access, in this computer's. Which folders of skills it sees is in [Skills](skills.md#in-the-flatpak).

### Nothing granted: the workspace

With nothing granted, the agent works in a **workspace**, one folder inside Tureen's own data (`~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/workspaces/default`), offered in the picker as **Workspace**, at the level **Writing files** gives a new folder (see [Granting a folder](#granting-a-folder)). It is the one place of Tureen's own an agent may have; the rest of Tureen's data is not part of it.

- **Commands** run in the Flatpak's own sandbox, with the Flatpak runtime's tools alone: a shell, the usual text tools and Python, but no git and no compiler. There is no git tool. With [host access](#host-access), they run in this computer's sandbox instead.
- **The network** in the Flatpak's sandbox is whole or not at all: turned on, a command can reach everything this computer can, the services running on it included.
- **Files that may hold secrets cannot be hidden** from commands in the Flatpak's sandbox: a command there reads them without asking, and the page, each card and the model's rules say so.
- **From a terminal**, `flatpak run io.github.jackrabbithanna.Tureen run --folder ~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/workspaces/default "…"` works there too, and so does `recipe run --folder` with that path. Where the window has not granted the workspace, it is made if it is not there yet, and the terminal asks whether to grant it for that run alone. Beside the workspace, `--folder` takes a folder granted in the window through the [file dialog](#a-folder-from-the-file-dialog), by its real path, with no permission, and a folder Tureen has a [`--filesystem` permission](#a-folder-by-filesystem-permission) for; commands run in the workspace and in a folder with that permission.
- **Workspace Files**, under an Agents tab's task while the workspace is its working folder, lists the workspace's files; **Export…** copies them to a folder you choose, never into Tureen's own folders, and replaces nothing unless you answer **Replace**. **Revert** works there.

### A folder from the file dialog

A folder chosen with **Add Folder…** in the Flatpak comes through the file dialog. Tureen shows and sends its real path, where the document portal gives it (version 5 or later); where it does not, the folder is shown as Tureen sees it, and the words say its real place is not known. The file tools work there; there is no shell, and an Agents tab with it as the working folder says what would give one:

> To run commands here, give Tureen a filesystem permission for it by typing this in a terminal, then start Tureen again: flatpak override --user --filesystem=FOLDER io.github.jackrabbithanna.Tureen. Or work in the workspace.

The tab gives the folder's real path where `FOLDER` stands here. Tureen never runs that command; typing it is your choice.

### A folder by filesystem permission

```sh
flatpak override --user --filesystem=FOLDER io.github.jackrabbithanna.Tureen
```

gives the Flatpak, and so Tureen, the folder `FOLDER` at its real path, once Tureen is started again. A folder Tureen sees through such a permission, granted by that path or given to `tureen run --folder`, runs commands in the Flatpak's sandbox as the workspace does, with the same tools and the same limits. With `--filesystem=FOLDER:ro`, the permission is read-only, and neither commands nor the file tools change the folder, whatever its trust level.

To take it back:

```sh
flatpak override --user --nofilesystem=FOLDER io.github.jackrabbithanna.Tureen
```

### Host access

```sh
flatpak override --user --talk-name=org.freedesktop.Flatpak io.github.jackrabbithanna.Tureen
```

lets the Flatpak start programs on this computer. Tureen then runs each command in this computer's own bubblewrap, with this computer's own programs, as a native install does, and the git tool uses this computer's `/usr/bin/git`, 2.36 or later, for local work alone: **fetch, pull and push are not offered in the Flatpak.** The home folder is always hidden from commands, and **Contain commands** changes nothing. A folder from the file dialog runs commands at its real place where this computer's document portal is version 5 or later and that place is known; the Agents tab says when it cannot.

**What host access gives Tureen itself.** The Flatpak no longer confines Tureen: Tureen may then run any program on this computer, outside any sandbox, with your rights. Tureen starts every command through bubblewrap, by one function of its own code, but only that code holds it to that, not the Flatpak; if Tureen had a fault, or a model found a way past it, nothing else would stop it. With host access, Tureen is in effect a native app packaged as a Flatpak. A filesystem permission for one folder is the narrower trust: Tureen gets that folder and nothing more, and the poorer tools.

Tureen checks host access as its background service starts: if a check of this computer fails, commands run in the Flatpak's sandbox, and the page says why.

To take it back:

```sh
flatpak override --user --no-talk-name=org.freedesktop.Flatpak io.github.jackrabbithanna.Tureen
```

`flatpak override --user --show io.github.jackrabbithanna.Tureen` shows what you have given the Flatpak, and `flatpak override --user --reset io.github.jackrabbithanna.Tureen` takes back every permission you gave it, not only these.

## Settings

On the **Folders** page of Preferences, under **Commands** and **Files**:

| Setting | Default | What it does |
| --- | --- | --- |
| **Contain commands** (`agent.contain`) | On | Runs the agent's commands in a sandbox. Off, each command asks by your rules. Changes nothing in the Flatpak |
| **Hide the home folder from commands** (`agent.hide_home`) | On | Shows contained commands an empty home folder |
| **Ports commands may connect to** (`agent.network_ports`) | 22, 53, 80, 443 | The TCP ports a contained command may connect to in a folder with the network on |
| **Time for a command (seconds)** (`agent.command_seconds`) | 120 | How long a command may take, unless the agent asks for longer |
| **Longest time for a command (seconds)** (`agent.command_seconds_max`) | 3600 | The most time the agent may ask for |
| **Files that hold secrets** (`agent.guarded_files`) | Empty | Your patterns, added to Tureen's own |

**Command Rules** lists the rules kept with **Always Allow** and **Never Allow** on a command's card, and what **Add Never…** refuses, those for everywhere first, then [each project's](projects.md#approval-rules-of-a-project) under its name. A folder's own settings are listed under [Granting a folder](#granting-a-folder).

## Not built yet

- A terminal you type into, and a pseudo-terminal for a command: a command's input is a pipe.
- Another name for the project's instructions file, and one deeper in a folder.
- Fetch, pull and push in the Flatpak, and stdio MCP servers there.
- Landlock where commands are not contained, and commands over SSH.
- Keeping your "no" to a folder Tureen suggests binding back: a suggestion stays listed until confirmed.
- Editing a call's arguments on its approval card.
