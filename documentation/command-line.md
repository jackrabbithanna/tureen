# Command line

`tureen` followed by a command does from a terminal or a script what the window does: ask a model, make a decision or an image, give a model a task to work on with Tureen's tools, run a recipe or a saved agent, search a collection, and list hosts, models, tools, sessions, settings, rules and notes. `tureen` with no arguments opens the window, as before.

Every command is a client of Tureen's background service, the daemon the window uses too. A command opens no database and reads no keyring; it asks the daemon. When no daemon is running, the command starts one, and the daemon ends by itself once nothing has needed it for a while. The window and the commands share the daemon, the hosts, the settings and the history.

`tureen --help` lists the commands, `tureen COMMAND --help` says what a command takes, and `man tureen` has the whole reference in a native install.

The examples below use a host named **Lab Box** with the short name `lab`, a chat model `small-model`, and a collection named `handbook`. Your names will differ.

## Commands

| Command | What it does |
| --- | --- |
| `tureen chat [PROMPT]` | Asks a model one turn of a chat and prints the answer as it arrives |
| `tureen decide` | Asks a decision model questions about a text and prints one answer a line |
| `tureen diagram [FILE]` | Draws a Mermaid diagram as text, or as an SVG or PNG file |
| `tureen image PROMPT` | Makes images and writes each to a file |
| `tureen run [PROMPT]` | Gives a model a task to work on with Tureen's tools and prints its answer; with `--folder`, a task in a folder of yours; with `--agent`, a saved agent's |
| `tureen recipe list`, `show NAME`, `run NAME\|FILE`, `import FILE`, `export NAME` | Lists, shows, runs, imports and exports recipes |
| `tureen agents list`, `show NAME`, `import FILE`, `export NAME`, `delete NAME` | Lists, shows, imports, exports and deletes saved agents |
| `tureen search COLLECTION QUERY` | Prints the passages of a collection nearest a query |
| `tureen models` | Lists the models commands may use, by host |
| `tureen hosts list`, `hosts test [NAME]`, `hosts account NAME` | Lists the hosts; asks whether they answer; shows what is left on a gateway's account |
| `tureen projects list`, `plans PROJECT`, `plan PROJECT PLAN` | Lists your [projects](#projects), so that one can be named with `--project`; lists a project's plans; prints one |
| `tureen tools list`, `tools call NAME` | Lists Tureen's tools, and the outside MCP servers' tools you accepted; calls one |
| `tureen history list`, `show ID`, `plan ID`, `changes ID`, `compact ID`, `export ID` | Lists, shows, [compacts](#history) and exports sessions, and prints an agent's plan and the files its runs changed |
| `tureen revert SESSION` | Puts back the [files a run changed](#revert), once asked |
| `tureen collections list`, `create`, `add`, `build`, `delete` | Manages the knowledge library's collections |
| `tureen settings list`, `settings get KEY`, `settings export`, `settings import FILE` | Reads the settings; writes and reads [the settings file](settings-file.md) |
| `tureen settings model --model NAME` | Reads a model's own settings, and sets its context size with `--context-size` and its fallback models with `--fallback` |
| `tureen rules list` | Lists the answers to approvals Tureen remembers |
| `tureen memory list` | Lists the [notes agents keep](#memory) between sessions |
| `tureen skills list`, `show NAME`, `on NAME`, `off NAME` | Lists and shows skills, and switches them on and off |
| `tureen skills add SOURCE`, `update NAME`, `remove NAME` | Adds skills from a zip, a folder or GitHub after a review, updates one from GitHub, and removes one |
| `tureen skills check [NAME]` | Asks GitHub whether skills have an update |
| `tureen skills search WORDS` | Searches SkillsMP for skills |
| `tureen mcp` | Serves Tureen's tools to an MCP client over standard input and output: see [MCP server](mcp-server.md) |
| `tureen quick-ask` | Opens quick ask, a small window for a question, starting Tureen if it is not running; takes no arguments and prints nothing: see [Quick ask](desktop.md#quick-ask) |

Hosts, projects, settings, rules and notes are changed in the window only, but for the notification switches `settings import` sets at once and a model's context size and fallback models, which `settings model` sets, and recipes and saved agents are made and changed there. `chat`, `decide`, `image`, `run`, `recipe run`, `search`, `models`, `tools call` and `history compact` start a *run* in the daemon and follow it to its end; the others, `models --kind embedding` and [named ChatGPT listings](#chatgpt) make plain calls.

### Choosing a model

`chat`, `decide`, `image` and `run` take `--host NAME --model NAME`, or `--role NAME`:

- `--host` takes a host's name or its short name, as `tureen hosts list` shows them, and needs `--model`.
- `--model` alone is that model on the default host.
- `--role` uses the model bound to a role, such as `writer`, `judge` or `illustrator`, in place of the other two.
- With none of them, `chat` uses the setting `default_model` on the default host. When there is none, it says how to name a model and sends nothing. `decide` uses the role `judge`, `image` the role `illustrator`, and `run` the role `orchestrator`.

`tureen models` lists the models a command may use: only those allowed for commands, grouped by host, with whether the host is paid, the roles bound to each and what each takes. `--kind` chooses `chat` (without it), `decision`, `image` or `embedding`. `--host` lists one host's models, `--query` those whose name holds each of its words, and `--limit` the first of them, at most 500. Where there are too many to list at once and no `--limit` is given, it prints each host's count and the models bound to roles, and standard error says how many of how many are listed.

```sh
tureen models --kind image
tureen models --host OpenAI --query luna
```

`--kind embedding` lists the embedding models a collection can use (see [collections](#collections)). It starts no run: it asks each host whose type can embed for its list, as `hosts test` asks a host, and prints every model each gives, with its host and whether the host is paid. A host that did not answer is named on standard error. With `--json` it prints one JSON object, `{"hosts": [{"id", "name", "paid", "models": [...]}], "unavailable": [...]}`. `--trace`, `--no-stream`, `--yes`, `--ask-window`, `--save` and `--no-log`, and `--host`, `--query` and `--limit`, mean nothing here and are refused as bad arguments.

### Projects

```sh
tureen projects list
tureen run --project "Garden survey" "Sort the notes of this week."
```

`chat`, `decide`, `image`, `run` and `recipe run` take `--project NAME`: the new session is made in that [project](projects.md), with what the project gives a new session of its kind.

- **The name** is the same whatever its case, and a project's ID will do too. A name no project has is bad arguments, said with the names near it: **There is no project named Garden. tureen projects list gives the projects.** An archived project is refused (status 3): **The project Garden survey is archived. Make it active again first.** A command Tureen's agent started is refused before anything else is looked at (status 3), as it may start nothing.
- **What the session takes:**
  - `chat`: the project's model for chats, and its instructions as the system prompt.
  - `decide` and `image`: its model for decisions, or for images.
  - `run`: its default agent, its instructions, its folders, the names of its collections and unfinished plans, and its notes, as a new tab in the project does (see [What a project gives a new session](projects.md#what-a-project-gives-a-new-session)).
  - `recipe run`: no default, no folder, no instructions and no notes, as a recipe started in the window takes none. Its run has the project's [approval rules](projects.md#approval-rules-of-a-project), and the names of its collections where its tools search them.
- **What the command names itself wins:** a model over the default one, `--agent` over the default agent, `--folder` over the main folder (the further ones stay), `--system` over a chat's or the agent's instructions, and `--tools` over the default agent's tools. A run is sent the project's own instructions besides, whichever agent it has. A default never has a command ask you less than your settings for commands say; what is left out for that is said on standard error.
- **Its folders** are asked about on the terminal as [`--folder`](#run)'s is, where no granted folder holds them. A main folder that is not there any more is bad arguments, and a further one is left out; both are said.
- **A model that is gone,** or whose host now leads away from your computer and network, or is marked as paid, and was not when the default was saved, is refused (status 3). The command names the model and its host, and nothing is sent. That a host leads elsewhere now, or is paid, is found out before any host is asked anything. It never takes another model by itself: name one with `--host` and `--model`, or a role with `--role`, and it goes on. Where a role of the default agent has such a model, name another agent with `--agent`, or change the project's defaults in the window.
- **With `--continue`,** a session keeps its project, and `--project` is refused beside it. A session is moved to another project in the window. Whether its model may be used is looked at as in any session: see `--continue` under [chat](#chat).
- **A name that begins with a dash** is given with an equals sign: `--project=-x`. The shell completes no such name.

**What becomes of such a session,** where it is seen, how long it is kept, and what is left of one with `--no-log` or with **Record commands** off, is under [From a terminal](projects.md#from-a-terminal) on the page of projects.

`tureen projects list` prints each project's name, main folder, number of sessions and ID, the active ones first and then the archived, marked **(archived)**. In a pipe each is one line, parted by tabs. `--json` prints `{"projects": [{"id", "name", "archived", "folder", "folders", "sessions"}]}`. Neither prints a project's description, and a command Tureen's agent started is not given one by the background service either.

**A project's [plans](projects.md#plans-on-the-page)** can be read from a terminal:

```sh
tureen projects plans "Garden survey"
tureen projects plan "Garden survey" 3
```

- **`projects plans PROJECT`** lists the plans that are not finished: each one's number, its name, where its document stands, such as **v5 Draft · v4 Approved**, and how many of its tasks are done. `--all` has the finished ones too, marked **(finished)**. In a pipe each is one line, parted by tabs.
- **`projects plan PROJECT PLAN`** prints the newest version of the document as it is written, in Markdown, and then **Tasks**: each with its box, `[x]` done, `[>]` in progress, `[ ]` to do, its number, its words and its state, such as **Working** or **Interrupted**, and under it its result. A plan that has only one of the two prints that. A [named diagram](diagrams.md#diagrams-of-a-project) the document shows stands there as its name, without its source.
- **PROJECT** is a name, whatever its case, or an ID. An archived project is read as any.
- **PLAN** is a number, else an ID, else a name, whatever its case. So `12` is plan number 12, and a plan named `12` only where there is no such number. A plan the project does not have is bad arguments, said with the names near it.
- **`--version N`** prints that version of the document alone, without the tasks, which are of now. A version the plan does not keep is bad arguments.
- **`--json`** prints what the background service gives: for `plans`, `{"plans": [...]}`; for `plan`, the plan with its versions and tasks, and the version printed under `document`; with `--version`, `{"document": {...}}` alone. Each task names the session that has it. The list of who works on the plan, your comments and a text you have not saved are in the window, and neither command prints them.
- **Characters you would not see,** such as a zero-width space, are shown on a terminal by their code, as `⟨U+200B⟩`. A pipe gets the text as it is.

Neither changes anything: plans are written in the window and by agents. Which plans a command that an agent started may read is under [A command started by Tureen's agent](#a-command-started-by-tureens-agent).

### ChatGPT

Connect in **Manage Hosts** after reading the [privacy notice](hosts-and-providers.md#chatgpt-privacy-notice). These examples assume a ChatGPT host named `Personal`. Replace `MODEL` with a listed model name. The saved agent and prompt recipe must already use the intended host, directly or through a role.

```sh
tureen hosts test Personal
tureen models --host Personal
tureen chat --host Personal --model MODEL "Explain a merge conflict."
tureen run --host Personal --model MODEL "Suggest tests for an empty list."
tureen run --agent Reviewer "Review the example."
tureen recipe run Summary --ask-window
```

Only a named test or named model listing asks this account for its catalogue. Unqualified scans and shell completion skip plan requests. The named list respects the models allowed for commands, `--query` and `--limit`. Its `--json` result is one object with `kind`, `count`, `listed` and `hosts`, or a `RUN_ERROR`.

Check the resolved host and model. Type **y** and Enter on the foreground terminal for this run, or **n** to decline. Piped text supplies only the prompt. A command asks every time, even with **Ask before each use** off in **Manage Hosts**: that switch covers only what you start in Tureen's window, because another program could also run a command. Neither `--yes paid` nor a saved rule answers. With `--ask-window`, match the run ID in the open Tureen window and confirm there. No answer within 120 seconds means no plan request. Disconnecting the command ends its plan use. A restart requires a fresh command.

For plan runs and runs that can add a plan through a role or tool, JSON shows the main assistant messages and run boundaries with inputs omitted. Trace omits reasoning and tool payloads. A refusal can give `RUN_ERROR` with code `refused` even before the run starts. A plan limit gives `limit`. Check standard error for **Manage Hosts** or **[Manage usage](https://chatgpt.com/settings/usage)**. Keep any partial answer and decide whether to retry after review.

### chat

```sh
tureen chat "Name three uses for a paper clip."
```

The answer is printed on standard output as it arrives; `--no-stream` prints it whole at the end.

- **Standard input** is read whenever it is not a terminal. What it holds comes first, then a blank line, then the prompt:

  ```sh
  git diff | tureen chat "Write a commit message for this change."
  ```

  A script that leaves a pipe open without writing to it should give `< /dev/null`, or the command waits for its end.
- `--system TEXT` sets the system prompt.
- `--image FILE` sends a PNG, JPEG, GIF or WebP image, told by its bytes and not by its name. `--file FILE` puts a UTF-8 text file in the prompt after a line naming it. Both may be given more than once.
- `--document FILE` sends a PDF, told by its bytes, to any chat model; it may be given more than once. A model that reads PDFs is sent the file; any other is sent its text, and standard error says so: **Sending the text of report.pdf: small-model reads PDFs as text only.** (Where the host does not answer for what the model takes, the text goes without that line.) [Attaching a PDF](chats.md#attaching-a-pdf) says which models read them, what is lost in the text, and the limits.
  - A file that is not a PDF, one that cannot be read and one with a password are refused before anything is sent, and so are the hosts' limits, as in the window.
  - A PDF with no text at all, for a model that would be sent its text, is bad arguments (status 2), and nothing is sent: **report.pdf: This PDF has no text that can be read: it may be a scan. The model small-model reads PDFs as text only.**
  - With `--continue`, the session's earlier PDFs go again, as the file or as its text. One whose text cannot be sent is left out, and the command says so on standard error: **Earlier PDFs were left out: this model does not read documents.**
- `--schema FILE` asks for a reply as JSON that fits a JSON Schema. The daemon checks the schema before any host is asked. The reply is printed as it came; when it does not fit, or the chat ended with no reply to check, the command says so on standard error and ends with status 1.

  ```sh
  tureen chat --host lab --model small-model --schema shape.json "List the planets." > planets.json
  ```
- `--tool NAME` lets the model call one of Tureen's tools, as `tureen tools list` names it. It may be given more than once. The host's web search (see [Web search by the host](chats.md#web-search-by-the-host)) is not one of them, and the command line has no switch for it. Each call the model makes is asked about on the terminal (see [Approval](#approval)). A model that cannot call tools, and an unknown tool, are refused before anything is sent. So is an outside MCP server's tool that a chat may not use: one its server does not mark read-only, unless you [trust it for chats](mcp-client.md#trusting-a-tool-for-chats), which only Preferences can do.
- `--continue ID` sends a new turn in a chat session, one a command made or one the window made: `tureen history list` gives the id. The last turn's model and system prompt are used unless given; nothing else of it is carried over. A chat [compacted](chats.md#compact) in the window goes on from its summary. A session with a run still going is refused with status 1, and one that is not there, or not a chat, with status 2.
  - **Where the model's host has changed** since the session's last message, with a project or without, the turn is refused with status 3 and nothing is sent: it is no longer on your computer or network, it was marked as paid, or, where it was far or paid already, it has another address or type. This is found out before the host is asked anything, with `--tool` and `--document` too. In a session begun with a project's model it is compared with what the project's default was saved with too, until a model is chosen or named in that session.
  - **To go on, name the model** with `--host` and `--model`, or a role with `--role`. It is then used as its host is now, far or paid as that may be, and the next `--continue` that names none goes by that. A role counts as your word for whatever model it is bound to at that moment, on its host as that is then: `--role` does not ask whether the role's model or host changed. Or continue the session in the window, where you are asked. A command Tureen's agent started cannot do this: it is refused.

There is no interactive chat: the window is the place for conversations, and `--continue` gives a follow-up.

### decide

```sh
tureen decide --state "The parcel arrived torn and wet." \
    --question damaged=noul --criteria "damaged=Is the parcel damaged?" \
    --question tone=choice:calm,annoyed,angry
```

```text
damaged: 0.97
tone: annoyed
```

A question is `NAME=TYPE`. `noul` is yes or no, answered with the probability of yes; `box` is a region of an image; `choice` and `score` take their choices after a colon, parted by commas. `--criteria NAME=TEXT` says what is asked of the question `NAME`, of any type, once a question; the text is all after the first `=`. Some hosts refuse a `noul` question without it. `--image FILE` adds an image the questions are also about, up to eight.

### diagram

```sh
tureen diagram login.mmd
tureen diagram login.mmd -o login.svg
tureen diagram --check login.mmd
```

The file holds [Mermaid](diagrams.md) text, without a Markdown fence. With `-` or no file, the text is read from standard input. The diagram is printed in characters; a kind of diagram that has no such form is said on standard error. No model is asked, no run is started, and nothing is fetched from the web.

- **`-o PATH`** writes a picture instead, and prints its path: SVG or PNG, by the ending of the name, `.svg` or `.png`. The name must end in one of the two; a folder is not taken. A name that is taken gets a number, as for [every file a command writes](#files-in-and-out).
- **`--dark`** draws the picture in the dark colours. Without it, it is drawn in the light ones.
- **`--check`** draws nothing, and prints nothing where the diagram can be drawn.
- **`--json`** prints the kind, the size, the title and the text form as one JSON object, or `error` with the reason, the line, the message and the hint. The picture is not in it: ask for that with `-o`.

A faulty diagram is said on standard error in the form a compiler uses, which many editors can jump to, with a hint on the next line for some mistakes. The words are in English:

```sh
tureen diagram --check broken.mmd
```

```text
broken.mmd:4:21: Unclosed node label: the `[` has no closing `]`. Add `]` to close it.
```

| Status | When |
| --- | --- |
| 0 | The diagram can be drawn |
| 1 | It is faulty, or the picture's file could not be written |
| 2 | Bad arguments, a file that is not there or not UTF-8 text among them |
| 4 | Its text has more than 50,000 characters, or it is too large or takes too long to draw |
| 5 | Diagrams cannot be drawn on this computer, or the background service did not answer |

With `--check`, status 1 is a faulty diagram's alone, so a script can check every diagram of a project.

### image

```sh
tureen image "A lighthouse at dawn" -o pictures/
```

Each image is written to a file and its path printed, one a line. `--count N` asks for 1 to 4 images. See [Files in and out](#files-in-and-out) for where they go.

### run

```sh
tureen run --tools list_models,generate_text "Which of my models can see images? Ask one to describe itself."
```

`run` gives a model, the orchestrator, a task, as the window's **Agents** section does (see [Agent runs](agents.md)). It works in turns, calling Tureen's tools, until it answers, is stopped or reaches a limit, and the command prints its answer.

- **The prompt** is taken as `chat` takes it: the argument, standard input, or both.
- **The model** is named with `--host` and `--model`, or `--role` (see [Choosing a model](#choosing-a-model)). Without them it is the model bound to the role `orchestrator`; with none bound, the command says so and ends with status 2.
- `--tools NAMES` names the tools the model may call, parted by commas, as `tureen tools list` gives them; `all` names every tool listed, with `--folder` every tool a new tab has on too, the host's web search, the question with options, the tools of sub-agents and the one that [writes a skill](skills.md#a-skill-the-agent-writes) (`create_skill`) among them, and `none` none at all. Without it the run has what a new tab in the window has: all of Tureen's tools, the host's [web search](agents.md#web-search-by-the-host) (`web_search`), which `tureen tools list` does not name, the [plan](planning.md#the-plan), the [question with options](planning.md#questions-with-options), the tools of [sub-agents](agents.md#sub-agents) and the one that writes a skill, about which you are asked every time, with `--folder` the tools for files and commands too, and no outside server's tool. On a host that can search, the run asks once, before its first request, whether the host may search, as **Network access** says for a command: a no, or no answer, and the run goes on without it. A name no tool has is bad arguments, said before anything is sent. A call to a tool not named is refused as switched off; the model reads the refusal.
- `--system TEXT` is what to tell the model besides the rules Tureen always gives it, in place of the setting `agent.system_prompt`.
- `--folder PATH` is the run's working folder: it works there with the tools that list, search, read, write and edit files, run commands and use git (see [Files, commands and git](os-agent.md)). The path is taken against the current directory and resolved, and that is the folder shown and used. A folder a granted folder holds, itself or one above it, is used under that grant. A folder no grant holds is asked about on the terminal, for this run only: answered yes, the run may use it while it lasts, and it is not added to the granted folders; your home folder, or one that holds it, is asked about a second time. With no terminal, or answered no, the run is not started and the status is 3; a folder is granted for good in Tureen's window, under **Folders** in Preferences, and no command grants one. `--yes` grants no folder. Without `--folder`, the run has none of these tools, whatever the current directory, and a `--tools` that names one is bad arguments: **A run with tools for files and commands works in a folder, and none was chosen. Choose one of the granted folders as its working folder.**
- `--allow-folder PATH` is a further folder the run may use, taken as `--folder` is. It may be given more than once, and only with `--folder`.
- `--agent NAME` starts the run from a [saved agent](agents.md#saved-agents)'s settings, the other options laid over them, as **A saved agent's run** below says.
- `--max-turns N` lowers the most turns the model may take before it is asked whether to go on. It can only lower the setting `limits.max_turns`, which is 50 for a command unless changed, though the window has no limit; a higher value is bad arguments. Where you emptied that setting, no limit, any N of 1 or more is taken. No option raises a limit or takes it away: that is the setting's, in the window.
- `--max-minutes N` stops the run after N minutes of work, every agent's together, unless it is allowed more (see [Run time limit](agents.md#run-time-limit)). N is a whole number, 1 or more. It can only lower the setting `limits.max_minutes`, which sets no limit unless changed; a higher value is bad arguments.
- A [question with options](planning.md#questions-with-options) the agent asks is put on the terminal one question at a time, its options numbered and the one recommended marked: a number picks an option, any other line is your own answer, and Enter alone takes the one recommended; the end of input leaves it unanswered. With no terminal (and no `--ask-window`) nobody is asked, and the model takes the option it recommended and says so.
- `--plan-first` switches [Plan first](planning.md#plan-first) on for the run, and in a session whose plan was approved, it plans again. While it plans, the model bound to the role `planner` is asked where one is bound; from the approval on, the run's own model goes on. The terminal asks **Approve the plan?** with the plan document and the steps: `y` approves it, `e` sends it back with a line of words read next, `n` stops the run; Enter alone is asked again, and the end of input leaves it unanswered. With no terminal (and no `--ask-window`), the run plans and ends, the status is 3, and the command says: **--plan-first needs someone to approve the plan: run it on a terminal, or give --ask-window with Tureen open to approve it in the window.** A run that ends with its plan not approved, for that or because nobody answered, prints its [plan document](planning.md#the-plan-document) on standard output before its answer, unless the plan is that answer alone, as **Plan and approve apart** below says.
- **Thinking** is at the model's default (see [Thinking](agents.md#thinking)): the model thinks as much as it does by itself. No option of `run` sets a level; a saved agent given with `--agent` may hold one.
- `--no-skills` gives the run no skills, whatever is switched on, and whatever the agent of `--agent` says of them.
- `--skill NAME` loads a skill for this run before it begins, whatever the agent of `--agent` says of it, and keeps nothing for the next run. It may be given up to eight times. The name is one of a skill that is on, or of one of the project in `--folder`, where a granted folder holds it and its **Skills** switch reads them or asks. Any other is bad arguments, said before anything is sent: **There is no skill named … that is on. tureen skills list gives the skills.** It cannot be given with `--no-skills`. A prompt that begins with a skill's name after a slash does the same, `tureen run "/tureen-tools List the files."`: the name is taken off, and the model is given the rest. Where no skill that is on has that name, the prompt is sent as you wrote it.
- It takes the run options, but not `--no-log`: a run is always kept, so that what it did can be looked at. It is kept in the activity, or with `--save` in the history, where the window's **Agents** section lists it. `tureen history show ID` and `export ID` show it as any session.

**A saved agent's run.** `--agent NAME` starts the run from a saved agent's settings (see [Saved agents](agents.md#saved-agents)), the agent found by its name whatever its case. `--agent "Small Model"` starts it from the built-in agent for [a small model on your own computer](small-models.md#the-small-model-agent), in English or by its name in the language Tureen runs in, unless a saved agent has that name. A name no agent has is bad arguments: **There is no agent named …. tureen agents list gives the agents.** The command's own options are laid over the agent's:

```sh
tureen run --agent reviewer --folder ~/projects/site "Review the last change."
```

- **Its model** is the run's, unless `--host`, `--model` or `--role` names one; a role the agent binds is its own binding. An agent that names no model uses the role `orchestrator`, its own binding first.
- **Its instructions,** unless `--system` gives others, its Thinking, its [speed](agents.md#speed), used where the model has a fast one, and its [Reply Detail](agents.md#reply-detail), used where the model takes it. No option of `run` sets any of the three.
- **Its tools.** `--tools` only narrows them, `all` giving its own and `none` none: a name the agent does not have is bad arguments, **… is not one of the agent’s tools: with --agent, --tools can only narrow them.** Without `--folder`, the tools for files and commands it names are left out of the run, and standard error says so: **Without --folder, the agent’s tools for files and commands are left out: …** A tool it names that Tureen does not list here, one of a server since removed say, is left out too: **Left out, as there is no tool by its name here: …**
- **The recipes its sub-agents may run** are sent while the tools of sub-agents are on; one no saved prompt recipe here has the name of is left out, and said: **Left out, as no saved prompt recipe has its name: ….**
- **What it chooses of skills** is the run's, unless `--no-skills` gives it none. It switches no skill on: one it names that is not on here is left out.
- **Its roles, allowed models and settings** become the new session's own, as when it is chosen in a tab, and the session keeps what the run was sent, its tools, instructions, Thinking, speed, Reply Detail, recipes and choice of skills, but no folder, so that it shows in the window what it ran with. A run without `--agent` gives its session none of these.
- **Limits only tighten.** `--max-turns` and `--max-minutes` lower the agent's own limit where it sets one, and a higher value is bad arguments: **--max-turns can only lower the limit of turns, which is … for this agent.**

**Output.** Only the answer goes to standard output: the run's last reply that said something, printed whole once the run has completed, never as it comes, since the replies before it are the model's working. Each turn, each tool call that ended and a [compact](agents.md#compact) of earlier work are said on standard error as they come; on a terminal they share one line, rewritten in place, and a call that ended stays above it:

```text
tureen: Turn 1: Look: done
tureen: Turn 2: calling Fetch
```

In a pipe each is a line of its own (`tureen: Turn 1`, `tureen: Turn 1: Look: done`, `tureen: Compacting earlier work`). In a run with a working folder, a file's change is said with its path and its counts, a command with its exit code, or with **Still running when the call returned.** where it was [kept running](os-agent.md#commands-that-keep-running), and a git operation by its name, on the call's line; with `--trace`, a command's output as it comes too. With `--json` the run's events are printed instead, and nothing more is said on standard error but the run's id.

**Plan and approve apart.** A script with nobody to ask can have the plan alone:

```sh
tureen run --plan-first --folder ~/projects/site "Plan the move to one stylesheet." < /dev/null > plan.md
```

The file then holds a line with the version, **Plan document, version 1**, an empty line, the document as the model wrote it, another empty line, and the run's answer, often one sentence that the plan is ready. Where the model wrote no document and its answer was kept as one, it is printed once; and where that answer would have taken the place of an older document the model had not read whole, the answer alone is printed, and the document stays as it was. With `--json`, the run's last event, its `RUN_FINISHED`, has the document as `planDocument`, `{"version", "text"}`, in its `result`, but for that last case, and every other event is as it came. The status is 3 either way. `tureen history plan` prints the plan again later, or in that case the older document.

**Sub-agents, the plan and the instructions file.** Each line of a [sub-agent](agents.md#sub-agents)'s work starts with its name, its trace lines too, and its ending is said in a word, such as **Ended** or **Failed**. The [plan](planning.md#the-plan)'s steps are printed whole under **Plan:**, a step a line with its mark, `[x]` done, `[>]` in progress and `[ ]` pending, when they change, and otherwise only the steps whose mark changed; a sub-agent's under its name. A version of the plan document is one line, such as **Plan written, version 1: Tidy the notes**, and never its text, with a second where it took the place of one the agent had not read whole, and so is a [named diagram](diagrams.md#named-diagrams), such as **Diagram drawn, version 1: How a report is made**. A run whose agent was not given the whole plan says so, and whether it was given a part of it. A run that read the project's [`AGENTS.md`](os-agent.md#the-projects-instructions-file) says so, with its size and never its text. In a pipe:

```text
tureen: Read the project’s instructions, AGENTS.md (1.4 KiB).
tureen: Turn 1
tureen: Plan:
tureen: [>] Read the three notes
tureen: [ ] Write the summary
tureen: Turn 1: Keep a Plan: done
tureen: Turn 1: Start a Sub-agent: done
tureen: agent-1: Turn 1
tureen: agent-1: Turn 1: Read File: done
tureen: agent-1: Ended
```

**Approval.** Each call the model makes is decided as in the window, and asked about on the terminal where it must be (see [Approval](#approval)); `--yes CLASS` lets a class run unasked. With no terminal and without `--ask-window`, a call that would be asked about is refused at once: the model reads the refusal and goes on, and the command says on standard error which `--yes` class would have allowed it. Which model a role with none should use is never asked from a command: a call that needs one ends with the tool's words, which the model reads.

**Statuses.** 0 when the run completed. 4 when it reached a limit, was stuck repeating the same calls, or its model's context was full: its answer so far is printed all the same, and why it stopped is said on standard error. 3 when a question about a call was not answered, but for the one about the host's web search, without which the run goes on. 130 when stopped with Ctrl+C.

### recipe

A recipe is a run saved to be run again with other values: fixed steps, replayed with no model, or a prompt that a model works on with Tureen's tools, or, in a recipe that works in a folder, with the tools for files, commands and git in a folder given with the run. Each has typed variables. Recipes are made in the window (**Save Run as Recipe…** on a finished run, or **Save Task as Recipe…**), kept by Tureen, and moved between computers as JSON files. [Recipes](recipes.md) describes them, their variables, what they may tighten and the file's format.

```sh
tureen recipe list
tureen recipe show "Weekly report"
tureen recipe run "weekly report" --var topic=sales --var notes=@notes.txt
tureen recipe run ~/recipes/report.json --var topic=sales --explain
tureen recipe import report.json --dry-run
tureen recipe export "Weekly report" -o ~/recipes/
```

- `recipe list` prints each recipe's name, its form (**Steps** or **Prompt**), how many variables it has, and its description. `--json` prints the call's result.
- `recipe show NAME` prints a recipe in words: its form and description; each variable with its type, its default and its choices; the roles it uses and whether each is bound; its tools; what it does with nobody to ask; whether its answer must fit a JSON Schema; what it would tighten for a command, or what its checks find for one; and its steps, each with its tool and arguments, or its prompt and system prompt. For a recipe that works in a folder, what it changes says that it works in a folder you choose, and what its check runs. `--json` prints the recipe as Tureen keeps it, its document whole.
- `recipe import FILE` checks a recipe's file and keeps it as a new recipe, then says what it would tighten for a command. What the checks find is said, each naming the field, and nothing is kept (status 2). A name another recipe has, whatever its case, is said the same way, as is a file that is not JSON, not a JSON object, or larger than a recipe may be. `--dry-run` only checks it and says what it would tighten, keeping nothing. `--json` prints the call's result.
- `recipe export NAME` writes a recipe's document as JSON, the same bytes the window exports: to standard output, or with `-o` to a new file, or to a folder under the recipe's name (`Weekly report.json`). A file already there is never replaced: the next free number is added. Exporting a recipe and importing the file gives the same document.

A recipe's name is the same whatever its case: `weekly report` runs **Weekly report**.

**Running a recipe.** `recipe run` takes a kept recipe's name or a recipe's file. An argument that is an existing file, ends in `.json` or holds a `/` is a file; anything else is a name. `--file` or `--name` says which when it is not plain. A file's recipe is checked before anything is sent and is carried with the run; it is not kept.

Each variable is given with `--var NAME=VALUE`, once:

| Type | `--var` |
| --- | --- |
| Text | `topic=quarterly sales`: the text as given, an empty one too |
| Number | `count=3` or `ratio=2.5`, as the window reads a number |
| Yes/No | `draft=yes`, `no`, `true` or `false` |
| Choice | `tone=formal`: one of its choices, as `recipe show` lists them |
| File | `notes=@notes.txt`: the file is read and sent with the run, at most 64 MiB, as the window sends one |

A variable with a default may be left out. A name the recipe does not have, a value that does not fit its type, a variable given twice, and a variable with no default left out are bad arguments (status 2), naming the variable, and nothing is sent:

```text
tureen: variables.count: “three” is not a number.
tureen: variables.topic: this variable needs a value.
```

Before anything is sent, the recipe is checked for a command: settings a recipe may only make stricter are compared with what commands have, and what the checks find is said (status 2). A tool the recipe needs that a new **Agents** session does not have on is said the same way. A prompt is run by the model bound to the role `orchestrator`, from the recipe or from Tureen's window: with none, the command says so (status 2). `recipe run` takes no `--host` or `--model`.

**`--explain`** prints what the run would do, and runs nothing: it starts no run and asks no question.

```text
Recipe: Weekly report
Form: Steps

Steps, with the variables filled
  Step 1: Look (kit_read)
    {"key": "sales"}
  Step 2: Keep (kit_store)
    {"kind": "text", "text": "{{text#1}}"}

Tools: Look, Keep

Limits and approval, for a command
  Maximum tool calls (limits.max_tool_calls): 5, set by the recipe; was 100
  Maximum turns (limits.max_turns): 50
  …
  Network access (approval.network): Ask Every Time, but not asked for this run: --yes network
  …

It can run.
```

It shows the steps with the variables filled, a handle to an earlier step's result left as written, or the prompt and the system prompt filled; the tools; the limits and approval settings a command has, with each one the recipe changes and what it was; the roles the recipe uses and which are not bound; and whether it could run, and if not why. For a recipe that works in a folder it shows first, under **Changes**, that it works in a folder you choose and its check, then the folders given, each one no grant holds marked: **Not a granted folder: a run asks on a terminal whether to grant it for this run only, and with no terminal it is not started.** It then ends with **It can run on a terminal, once each folder no grant holds is granted there for this run.** Its status is 0 when the recipe could run and 2 when it could not. With `--json` it prints all of this as one JSON object, with `folderGranted` and `notGranted` for a recipe that works in a folder.

**Output.** As `run`: each step on standard error as it starts and each call as it ends, the answer on standard output:

```text
tureen: Step 1: Look
tureen: Step 1: Look: done
tureen: Step 2: Keep
tureen: Step 2: Keep: done
```

A steps recipe's answer is the text its last step gave; a prompt's is the model's last reply that said something. With `--json` the run's events are printed instead. `recipe run` takes the run options, but not `--no-log`: the run is kept, in the activity, or with `--save` in the history, where the window's **Agents** section lists it.

**Approval.** Each step's call is asked about as a model's call is, not as a call you typed: the recipe's author chose it. A recipe may make the approval settings stricter; `--yes CLASS` is yours, and lets that class run unasked whatever the recipe says. With no terminal and without `--ask-window`, a call that would be asked about cannot be: what happens then is the recipe's `whenUnattended`. With `refuse` (the default) the call is refused: a steps recipe ends failed at that step, and a prompt's model reads the refusal and goes on. With `fail` the run fails at once. See [With nobody to ask](recipes.md#with-nobody-to-ask-whenunattended).

**A recipe that works in a folder** (see [Recipes](recipes.md#a-recipe-that-works-in-a-folder)) is given its folder with the run, as `run --folder` is:

```sh
tureen recipe run "Make the tests pass" --var module=parser --folder ~/projects/site
```

- `--folder PATH` is its working folder, and `--allow-folder PATH` a further folder, given more than once if need be and only with `--folder`. They are taken as `run` takes them (see [run](#run)): a folder no grant holds is asked about on the terminal for this run only, and your home folder a second time; with no terminal, or answered no, the run is not started and the status is 3. `--yes` grants no folder.
- Without `--folder` it is not run, and the status is 2: **This recipe works in a folder, and none was given. Give one with --folder.** A recipe that works in no folder given `--folder` is refused with status 2 too.
- **Its check** (see [The check](recipes.md#the-check)) runs as a `shell` call of the run's, asked about on the terminal as the model's commands are, its step said on standard error as **The recipe’s check, run 1**. A check that failed past its tries, or did not run, fails the run with the code `check`: its words are said on standard error, and the model's answer is not printed. The status is 1, also when the check was not run because nobody could be asked.

**Statuses.**

| Status | When |
| --- | --- |
| 0 | The run completed |
| 1 | A step failed: its tool failed, or it could not be filled (`tureen: Step 2 (Look) failed: …`). Or the answer did not fit the recipe's result: the answer is printed all the same, and why it does not fit is said on standard error. Or the recipe's check failed, or did not run |
| 2 | Bad arguments: a variable, a recipe not found, what the checks found, a tool switched off, an unbound `orchestrator`, `--no-log`, a recipe that works in a folder with no `--folder`, one that works in no folder given one |
| 3 | A step was refused, or nobody could be asked about it; or a folder no grant holds was not granted for the run |
| 4 | It reached a limit, was stuck, or its model's context was full. When the recipe has a result, the command says that it was not checked |
| 130 | Stopped with Ctrl+C |

### agents

A saved agent is a name and the settings a new agent's run starts from: its model, Thinking, speed, Reply Detail, instructions, tools, the recipes its sub-agents may run, and its session's roles, allowed models and settings. Agents are made and changed in the window (**Save as Agent…**), kept by Tureen, moved between computers as JSON files, and given to `run` with `--agent`. [Saved agents](agents.md#saved-agents) describes them and what an imported one may hold.

```sh
tureen agents list
tureen agents show reviewer
tureen agents export reviewer -o ~/agents/
tureen agents import ~/agents/reviewer.json --dry-run
tureen agents delete reviewer
```

- `agents list` prints each agent's name and description; with none saved, **No agent is saved. tureen agents import FILE adds one.** `--json` prints the call's result.
- `agents show NAME` prints an agent in words: its name, description, model, Thinking (**Model default** where it holds none, else **Off**, **On** or its level), Speed, Reply Detail, tools, the recipes its sub-agents may run, roles, allowed models, settings and instructions. `--json` prints the agent as Tureen keeps it, its document whole.
- `agents import FILE` reads the file as the window reads one and checks it as one from elsewhere: it may only narrow and tighten what a run may have, from the window and from a command, and names no folder. What the checks find is said, a line each naming its field, then **Nothing was imported.**, with status 2. Otherwise it says **Imported ….** `--dry-run` only checks it: **… can be imported. Nothing was kept.** `--json` prints the call's result.
- `agents export NAME` writes the agent's document as JSON, the same bytes the window exports: to standard output, or with `-o` to a new file, or to a folder under the agent's name (`reviewer.json`). A file already there is never replaced: the next free number is added.
- `agents delete NAME` deletes an agent; sessions made from it keep their settings. On a terminal it asks first, **Delete the agent “…”? This cannot be undone.**, and the agent's name must be typed again, in capitals or not: anything else, or Enter alone, deletes nothing, **Nothing was deleted.**, with status 1. Without a terminal it needs `--yes-delete`, which asks nothing (status 2 without it).

A name is found whatever its case; a name no agent has is bad arguments (status 2). The built-in **Small Model** is not listed, but `agents show` and `agents export` find it by its name, where no saved agent has it. Its file can be imported once the name in it is changed. `agents delete` refuses it: **Small Model is built in, and cannot be deleted.** An agent made on another computer that names a model, a role's model or allowed models is refused there unless its hosts' ids are the same: see [Saved agents](agents.md#export-and-import).

### skills

A skill is a folder of instructions an agent reads when a task calls for them. `skills` lists, shows and switches those outside a project: Tureen's library, the folders other programs keep theirs in, each folder of the setting `skills.folders`, and the built-in ones. What a skill is, what the check looks for and the limits of an import are in [Skills](skills.md).

```sh
tureen skills list
tureen skills list --folder ~/projects/site
tureen skills show sums --place agents
tureen skills on sums --place agents
```

- `skills list` prints each skill under its place: its name, whether it is on, what else there is to say of it (of one Tureen installed, where it came from, whether it changed since, and whether it has an update or is pinned), and its description. A further folder that could not be read is said on standard error. `--place` gives one place alone. `--json` prints the call's result.
- `--folder PATH` adds the skills of the project in that folder, last, as an agent's run there would find them, with what the switch of the granted folder says: whether runs there are offered them, ask first, or do not read them. Where no granted folder holds the path, standard error says so. `--place project` lists them alone.
- `skills show NAME` prints one skill: where it is, whether it is on, its files, what Tureen warns of, and the text of its `SKILL.md`, which `--no-text` leaves out. `--place project --folder PATH` shows one of a project.
- `skills on NAME` and `skills off NAME` switch one. A name in several places is bad arguments without `--place`. A project's skills are switched together, by their folder's switch in Preferences, so a command is refused that (status 3).

#### Adding, updating and removing skills

These are for Tureen's library alone, and do what the Skill Manager does.

```sh
tureen skills add ~/Downloads/sums.zip
tureen skills add owner/repo --skill sums
tureen skills check
tureen skills update sums
tureen skills remove sums
tureen skills search tax forms --sort recent
```

- `skills add SOURCE` takes a zip or `.skill` file, a folder, or the address of a public repository on GitHub or of a folder in one: `owner/repo`, `owner/repo@v1.0`, or a page's own address. What begins with `./`, `../`, `/` or `~`, or is there under that name, is a file or a folder; `--from zip`, `folder` or `github` says which where it could be more than one. A file and a folder are read by the command, 50 MiB at most. `--skill NAME`, which may be given again, takes those skills alone; without it, every one offered.
- **The review is always printed,** on standard error, before anything is installed. Of each skill: its name, description and source; what the check found, warnings first (the check looks for a few known signs, and does not say a skill is safe); the addresses it names; what it would replace or hide; and its `SKILL.md`, each line after a `|` and every hidden character shown by its code point. `--no-text` leaves `SKILL.md` out. Then the skills not offered, with why.
- **Then it asks,** once: **Install sums? [y/N]**. Enter alone is no (status 1). With no terminal there is nobody to ask, and nothing is installed (status 2) unless `--yes` is given.
- `--yes` installs without asking, but not a skill the check warns of, nor one that would replace a skill of the library unless `--replace` is given too (status 3). To install a skill with a warning, answer on a terminal.
- **A skill's scripts may not run** after either command. The Skill Manager lets them; no command does.
- `skills check [NAME…]` asks GitHub whether the skills that came from there have anything newer, and prints how each stands: `update available`, `current`, `pinned at v1.0` for one taken at a tag or a commit, or `no longer on GitHub`. Where GitHub's questions for the hour run out, the rest are said to be not asked about. The status is 0 whatever was found.
- `skills update NAME` fetches one again and prints what would change first: from which commit to which, the files, `SKILL.md` line by line, and which findings are new. It asks as `add` does. `--yes` is enough to replace the skill, but for one you changed on this computer, which needs `--replace` too. A pinned skill, and one not from GitHub, are refused (status 3).
- `skills remove NAME` moves a skill to the trash, once you say so or with `--yes`. Where the trash does not take it, a terminal is asked whether to delete it for good; `--delete` says so beforehand. A link goes alone, and the folder it led to stays.
- `skills search WORDS` searches [SkillsMP](https://skillsmp.com). It first says that your words are sent there, and that SkillsMP verifies none of the skills it lists. Each result ends with the address `skills add` takes. `--sort` is `stars` (without it) or `recent`, and `--page` a page of the results. A token kept in the Skill Manager is used and never printed; no command takes one.

With `--json`, `add`, `update`, `remove` and `search` print the call's result, and `check` prints `{"result": {...}, "skills": [{"name", "update"}, ...]}`; the review still goes to standard error. `add` and `update` end with status 3 where any skill could not be installed, after those that were. Ctrl+C before the install leaves nothing behind.

### search

```sh
tureen search handbook "When is the maintenance window?"
```

```text
[1] Operations guide · page 4
  The maintenance window is Sunday from 02:00 to 04:00 UTC.
```

Each passage is printed under a line naming its source: its number, its document's title, its pages, and the address of a web page it came from. For a document [saved from an MCP server](knowledge.md#saved-from-an-mcp-server) or [added by an agent](knowledge.md#added-by-an-agent), a line says so, as the document's page does; with `--json`, the call's result holds it under `origins`, by the document's id. A collection is named by its name or its id. `--count` gives the most passages, from 1 to 20 (6 without it), and `--budget` the most tokens they hold together, from 256 to 64000 (8000 without it).

### hosts

`tureen hosts list` prints each host's name, its short name, its type, and whether it is the default, is paid and has a key, then its address:

```text
Name     Short name  Type    Default  Paid  Key  Address
Lab Box  lab         Ollama  Yes      No    No   http://192.168.1.20:11434
```

`tureen hosts test` asks each host except ChatGPT whether it answers. Name one host to ask only that one, including a ChatGPT host. Its status is 0 when every host tested answered, 1 when one did not, and 2 for a name that is no host's. When the keyring is locked or cannot be reached, both say so on standard error, and that hosts that need no key still work.

`tureen hosts account NAME` asks an OpenRouter or a Vercel AI Gateway host what has been spent and what is left, in US dollars, and prints the lines its editor shows:

```text
Account                              What it said
This key has spent in all            $2.50
This key has spent today (UTC)       $0.10
This key has spent this week (UTC)   $0.90
This key has spent this month (UTC)  $2.50
This key’s limit                     $10
Left of this key’s limit             $7.50
Account balance                      $24.60 of $25 bought
```

A key's limit is not the account's balance: [What is left on the account](hosts-and-providers.md#what-is-left-on-the-account) says what each figure is. Its status is 0 when the host answered, 1 when it did not, and 2 for a name that is no host's or a host of another type.

### tools

`tureen tools list` prints each tool's name, title and what it does. `tureen tools call NAME` calls one and prints its result:

```sh
tureen tools call list_models --args '{"kind": "image"}'
```

`--args` takes a JSON object, `@FILE` for a file's, or `-` for standard input's. Without it the tool is given no arguments. A tool that stores a file prints its handle; with `-o`, each file it stored is written too.

The tools of [outside MCP servers](mcp-client.md) you accepted and left on are listed and called by their `server__tool` names, such as `tureen tools call example__echo`.

The tools an agent's run keeps to itself, `update_plan`, `write_plan`, `draw_diagram`, `ask_user`, `create_skill` and the five of [sub-agents](agents.md#sub-agents), are not listed, and a call of one ends in words: they work only inside an agent's run. The tools for files and commands, `ls`, `find`, `grep`, `read`, `write`, `edit`, `export_diagram`, `shell` and `git`, are not listed by `tools list`, and are called by those names (see [A call you type](os-agent.md#a-call-you-type)):

```sh
tureen tools call shell --folder ~/projects/site --args '{"command": "make check"}'
```

- `--folder PATH` is the folder the call works in, taken against the current directory and resolved: where a command runs, and what a relative path is taken against. It must be one a granted folder holds; any other is refused, with nothing asked and status 3. A typed `shell` needs it (status 2 without it).
- `--allow-folder PATH` is a further granted folder the call may use. It may be given more than once, and only with `--folder`.

### history

```sh
tureen history list
tureen history list --activity --kind chat --limit 5
tureen history show 3f0c9a2e-…
tureen history plan 3f0c9a2e-…
tureen history changes 3f0c9a2e-…
tureen history changes 3f0c9a2e-… --session --diff
tureen history compact 3f0c9a2e-…
tureen history compact 3f0c9a2e-… --keep "The port numbers, and why the first plan was dropped"
tureen history compact 3f0c9a2e-… --rebuild --dry-run
tureen history compact 3f0c9a2e-… --rebuild
tureen history compact 3f0c9a2e-… --undo
tureen history compact 3f0c9a2e-… --json
tureen history export 3f0c9a2e-… --format markdown -o notes/
```

- `history list` prints the window's sessions, newest first: the id that `show`, `export` and `chat --continue` take, when each was started, its kind and its title. `--activity` lists what commands did instead (see [The activity](#the-activity)). `--kind` takes `chat`, `comparison`, `conversation`, `decision`, `image`, `agent` or `tool`; `--limit` 1 to 100, 20 without it. When there are older sessions, it says so on standard error.
- `history show` prints a session turn by turn: the prompt, the reasoning, each tool call and how it ended, the reply, a decision's answers, an image's files, and a tool run's call and result. The file step of a run with a working folder shows its path and counts, and a command's step its command and exit code. A recipe's run names its recipe, and each of its steps over its call. Each [sub-agent](agents.md#sub-agents) has one heading under the call that started it, **Sub-agent …: …** with its name, its recipe's, its state and its turns, then its plan as it last stood and its work; what was sent to it is under **Sent to …:**, and its ending is a note, **… ended and the agent was told.** The plan of the run's own agent is printed under **Plan:** as it last stood, and a project's instructions file read is a note too. A chat's turn that **Run Again** or **Edit** replaced (see [Run Again and Edit](chats.md#run-again-and-edit)) is printed as any other turn, with no mark, and `--json` gives every run with what it replaced but does not say which turns are current; `history export` writes the chat as the window exports it, its Markdown with the current turns only. A [compact](agents.md#compact) made between an agent's runs, or in a chat, is headed **Compact** with its number in place of **Run** or **Turn**, with how much it shortened, and one that was undone says so.
- `history plan` prints an agent's session's [plan](planning.md#the-plan) as it stands. First [the plan document](planning.md#the-plan-document), under a line with its version and when it was approved, **Plan document, version 3, approved on …**, or which other version was, **Plan document, version 3 (version 2 was approved on …)**; its text is indented, each line kept, and on a terminal a long line goes on under itself. One the agent cleared is that line alone, **Plan document, version 4, cleared**. Then **Plan:** with how many steps are done, **From an earlier run.** where the newest run did not write them, their explanation, and a line a step marked `[x]` done, `[>]` in progress or `[ ]` pending. Then each sub-agent of the newest run that has steps, under **Sub-agent …: …** with its name and state. A session with neither a document nor steps says so and ends with status 0; a session that is not an agent's ends with status 2.
  - `--version N` prints that version in the document's place, one of a turn replaced since too. A version the session does not keep ends with status 2: **This session keeps no version 9 of a plan document.**
  - `--versions` lists the versions kept instead, newest first: the number, when it was written, its size, and whether it is the **newest**, the one **approved**, **from a replaced turn**, or **cleared**, one that took the document away.
  - `--json` prints the plan as the daemon gives it, with `document`, the version printed with its text as it was written (null for none), and `versions`, those kept.
- `history changes` lists the files the file tools changed in the newest run of a session that changed something: under a line with the run's id and when it started, a line a file, **Made** or **Changed**, its lines added and removed, and its path, with **Changed since** or **Removed since** where it no longer holds what was written last. Then the totals, and the files that commands, git or something else changed, by name, with the session whose agent also changed one under it (see [What a run changed](os-agent.md#what-a-run-changed)). It puts nothing back.
  - `--run ID` lists that run's, and `--session` the whole session's: one or the other.
  - `--diff` prints each file's diff after the list, or why it is not shown. A file that may hold secrets shows its name and its counts, and no line.
  - `--json` prints the daemon's answer as it is, and does not go with `--diff`.
- `history compact` compacts a chat or an agent's session, as **Compact…** does in the window: see [Compact in a chat](chats.md#compact) and [in an agent's session](agents.md#compact) for what is kept, what is lost and what it costs. It asks nothing before it sends the request for the summary. First it prints how much the next request would hold, whether pictures and PDFs are no longer sent, and which model writes where that is not the session's own; then, once the summary is written, how much it shortened. Ctrl+C stops it, and the session is as it was.
  - `--keep WORDS` says what the summary must not lose, in at most 2,000 characters.
  - `--rebuild` writes the summary from the full history and not from the earlier one, and first says about how many requests that takes. Without an earlier summary it is refused.
  - `--dry-run` prints the figures and compacts nothing. With `--rebuild`, if the host of the model that writes the summary has changed since a run of the session was last sent for that model, it is not asked for the model's context: the command says so in place of the number of requests, and that the compact is refused here. With `--json` the answer then has `writerChanged`, `true`, and no `requests`.
  - `--undo` takes the newest compact back, while no message was sent and no run began since, and prints what the next request then holds. It goes with none of the three above.
  - With too little to compact it says so, **There is too little earlier work to compact.**, and ends with status 0. While a run of an agent's session works, that run makes the compact: the command says **A run is under way: the compact is made before its next request.** and ends with status 0 without waiting for it. A session that is neither a chat nor an agent's ends with status 2.
  - `--json` prints no figures first. Its one object is the daemon's answer, whose `state` is `started`, `waits` or `nothing` (or `ready`, with `--dry-run`), and once a summary was written its figures as `compact`, without its text.
- `history export` writes a session as Markdown (without `--format`) or JSON, as the window exports it: to standard output, or with `-o` to a new file. A tool run's session cannot be exported; `history show --json` gives it whole.

### revert

```sh
tureen revert 3f0c9a2e-…
tureen revert 3f0c9a2e-… --run 81d2… --file ~/projects/site/index.html
tureen revert 3f0c9a2e-… --yes
```

`tureen revert` puts back what the file tools changed in the newest run of a session that has changes left, as [Revert](os-agent.md#revert) does in the window. On a terminal it first says how many files are put back, which are left and why, and asks. It does not put back what commands or git changed, nor remove folders that were made.

- `--run ID` puts back that run's changes, by the id `history changes` prints; `--file PATH` one file's alone.
- `--yes` asks nothing. Without it and without a terminal, nothing is put back (status 3).
- A file that changed since the run changed it, by a later run of the session too, is named and left as it is. With `--anyway` it is put back too, losing what changed since; a terminal asks about that once more. A file the run made is never removed once it has changed.
- While a run of the session works or waits for an answer, nothing is put back (status 3).
- A command [Tureen's own agent started](#a-command-started-by-tureens-agent) is refused (status 3).

The status is 0 where everything asked was put back, and 1 where a file was left, you answered no, or there was nothing to put back.

### settings and rules

`tureen settings list` prints each setting's key, its value, where the value comes from, and what it is; `tureen settings get KEY` prints one. Both read the values commands get (the `cli` profile) unless `--profile` names `tab`, `mcp` or `agent`. A limit left empty is printed as **Unlimited**, and is `null` with `--json`.

```sh
tureen settings export -o ~/backup/
tureen settings import ~/backup/tureen-settings.json
```

`tureen settings export` writes [the settings file](settings-file.md), with no key or other secret in it: to standard output, or with `-o` to a new file, or to a folder as `tureen-settings.json`, a number added to the name where one is taken. `tureen settings import FILE` imports one: the notification switches the file changes are set at once, and printed under **Applied**; every other change waits to be confirmed in Tureen's window, and the command prints **3 changes wait for confirmation in Tureen’s window** and each change, or **The file changes nothing here.** Its status is 0 either way, and 2 for a file refused, with the reason, which names the field. `--json` prints the call's answer. See [From a terminal](settings-file.md#from-a-terminal).

`tureen settings model --model NAME` prints a model's own settings: its context size, **None given** where you gave none, its edit format, and its fallback models. `--host` names its host, the default host without it; the host is not asked, so it may be off. `--context-size N` sets the size first, a whole number of tokens from 1024 to 100000000, and `--context-size none` removes it. [A run in a folder](os-agent.md#a-run-in-a-folder) says what the size is for.

```sh
tureen settings model --host local --model small-model --context-size 32768
```

`--fallback NAME` sets a chat model of the same host that a gateway may ask in this one's place: give it once for each, up to three, in the order they are asked. The names given replace those kept, and `--fallback none` removes them all. The host's list is read for a name not kept already, so for that the host must be reachable; a name that may not be one is refused with the reason and status 2. Only OpenRouter and the Vercel AI Gateway take them: see [Fallback models](hosts-and-providers.md#fallback-models).

```sh
tureen settings model --host openrouter --model maker/large --fallback maker/small --fallback other/small
```

When `tureen chat`, `tureen run` or `tureen recipe run` ends because the host refused a request as too long for the model's context, standard error says, after the host's words, the size Tureen went by and the command that gives the model one, with the limit the host named, or the letter N where it named none:

```text
tureen: Tureen went by a context of 128000 tokens, which is assumed: the host does not say.
tureen: Set the model’s context size with: tureen settings model --host local --model small-model --context-size 8192
```

With `--json` neither is printed. The exit status is the same as without them.

`tureen rules list` prints the answers to approvals made with **Always Allow** or **Never Allow** in the window, and what was refused in a project with **Add Never…**: what each allows or refuses, whom it applies to, and when it was last used. Those for everywhere come first, marked **Everywhere**; those of a [project](projects.md#approval-rules-of-a-project) follow, marked **Project:** and its name, and one that allows a command says the folders it holds in. In a pipe each rule is one line, parted by tabs: last use, whom it applies to, everywhere or the project, the rule. With `--json`, `rules` has those for everywhere alone, and where a project has any, `projects` has each such project with its own `rules`. Rules are removed in the window, in Preferences.

### memory

```sh
tureen memory list
tureen memory list --folder ~/notes
```

`tureen memory list` prints the [notes agents keep between sessions](agents.md#memory), under the path of the folder each is for, then under the name of its project, then under **Everywhere**, the newest first, with who wrote each and when. `--folder PATH` prints one folder's, `--everywhere` those for every folder. In a pipe each note is one line: its place, its words, and who wrote it and when, parted by tabs. Notes are written, corrected and forgotten in the window, on the **Memory** page of Preferences or under **Memory** in an Agents tab's side pane. A command [Tureen's own agent started](#a-command-started-by-tureens-agent) is refused (status 3).

### collections

```sh
tureen models --kind embedding
tureen collections create handbook --host lab --model embedding-model
tureen collections add handbook guide.pdf faq.md
tureen collections build handbook
tureen collections list
tureen collections delete handbook
```

- `create` makes an empty collection whose documents the named host's embedding model prepares, and prints its id. A name another collection has is refused. `tureen models --kind embedding` lists the embedding models, each by the name `--model` takes.
- `add` adds PDF, UTF-8 text and image files, up to 50 MiB each, and prints each new document's id. A file that fails does not stop the next; the status is then 1. The daemon decides what a file is by its bytes.
- `build` prepares every document that is not ready and waits until each is, showing how many are ready on standard error. Its status is 0 when every document is ready, else 1 with each one's reason.
- `delete` removes a collection; its documents stay in the library. On a terminal it asks for the collection's name or id again, and anything else deletes nothing (status 1). Without a terminal it needs `--yes-delete` (status 2 without it).
- Ctrl+C during `create`, `add` or `build` cancels the work the command is waiting on, then says what was in fact made, added or ready.

A web page cannot be added from the command line.

## Output

The answer goes to standard output, and everything else to standard error, after `tureen:`. A pipe gets only the answer:

- A table on a terminal is in columns fitted to its width, under headings; in a pipe it is a row a line, cells parted by tabs, with no headings.
- `--trace` prints the reasoning, the tool calls and their results on standard error. Tokens and cost are printed there when it is a terminal, or with `--trace`.
- Text from a model, a host or a tool is cleaned of control characters on a terminal and always on standard error. A pipe gets the answer as it was written.

### JSON

`--json` is the one stable format; plain output is for people and may change.

- **A command that starts a run** prints the run's events, one JSON object a line, as they came, ending with `RUN_FINISHED` or `RUN_ERROR`. The run's id is said on standard error as `tureen: run ID`. A run refused before it started prints no events, with the [ChatGPT exception](#chatgpt).
- **A command that makes plain calls** (`hosts`, `tools list`, `history`, `settings`, `rules`, `memory`, `collections list` and `create`, `agents list`, `show` and `import`, `skills`, `diagram`, `models --kind embedding`) prints the call's result as one JSON object. `hosts test --json` prints `{"results": [...]}`, each host's id and name with whether it answered. In `hosts account --json` a figure the host did not give is `null`.

```sh
tureen chat --json "Say hello." | jq -c 'select(.type == "TEXT_MESSAGE_CONTENT") | .delta'
```

## Exit status

| Status | Meaning |
| --- | --- |
| 0 | Done |
| 1 | The request failed: a host, a model or a tool failed, a reply did not fit its schema, a recipe's step failed, its answer did not fit its result or its check failed, a host did not answer (`hosts test`, `hosts account`), a file was not added or a document is not ready (`collections`), a file was not put back (`revert`), a diagram is faulty or its file was not written (`diagram`), or you answered no (`skills add`, `update` and `remove`, and `revert`) |
| 2 | Bad arguments, found by the command or by the daemon before a run started; or `skills add`, `update` or `remove` had nobody to ask |
| 3 | Refused: by the policy, by an answer, because nobody could be asked, because the model may not be used, because a project's model is gone, leads elsewhere now or is paid (with `--project`), because the host of a session's model has changed since its last message (`--continue`, `history compact`), because the project is archived, or because Tureen's agent started the command; or a skill was not installed, updated, removed or switched as asked, or a search or a check was refused (`skills`) |
| 4 | A limit on the run was reached, such as the most turns of `run`; or the model of `run` or `recipe run` was stuck or its context full; or a diagram is too large or took too long (`diagram`) |
| 5 | The background service could not be reached, started or taken over, or was lost during the run; or diagrams cannot be drawn on this computer (`diagram`) |
| 130 | Stopped with Ctrl+C, or the run was stopped from elsewhere, such as the window's **Stop** |
| 128 + N | Stopped by signal N: 143 for a terminate, 129 for a hangup |

The first Ctrl+C stops the run and waits for it to end; a second ends the command at once.

## Approval

Who chose a call decides whether it is asked about.

- **The call you typed** (`tools call`, `search`, `models`, `decide`, `image`) is not asked about, whatever it does: typing it is the approval. A typed `tools call` of an outside MCP server's tool is not asked about whatever the server's trust level either (see [A call you type](mcp-client.md#a-call-you-type)), nor is one of the tools for files and commands, a `shell` command and a git push among them, though none of their refusals is lifted (see [A call you type](os-agent.md#a-call-you-type)). `--yes` changes nothing for a typed call.
- **Any other call**, a call a model chooses (`chat --tool`) or a recipe's step, is decided as in the window, by the approval settings and the **Always Allow** rules, and asked about where they do not allow it; an outside MCP server's tool, by its server's trust level or its own (see [When Tureen asks](mcp-client.md#when-tureen-asks)).
- **A call to an address on this computer or your local network** is asked about every time.
- Refusals, **Never Allow** rules, the models allowed for commands and the limits on a run always hold.

On a terminal, the question is written to the terminal and the answer read from it, not from standard input, so a prompt piped in does not answer it. It shows the tool, its class, the address, the model and host, what a handle puts in (see [Approvals](agents.md#approvals)), and the call's arguments. A change to a file shows the file, the lines it adds and removes and its diff, cut to fit the terminal with the number of lines not shown above it; a command shows itself whole, its folder, its time limit and where it would run; a git operation shows its fields. Warnings start with `!`. Answer **y** (yes, once), **a** (yes, for the rest of this run) or **n** (no), then Enter; Enter alone is no. Several calls of one outside server's tool in one reply are one question, with the calls numbered: **y** allows them once, **a** for the rest of this run, **n** refuses them all, and numbers, such as `2` or `1 3`, refuse those calls and allow the others once. A call asked about every time offers only **y** and **n**, and so does input sent to a [command kept running](os-agent.md#commands-that-keep-running) that is not contained. The limit on a run offers **c** (carry on) and **f** (finish here); at the [time limit](agents.md#run-time-limit), **f** fails the run. A run with `--folder` whose working folder has a project's [`AGENTS.md`](os-agent.md#the-projects-instructions-file) asks once, before its first request, whether to read it: **y** reads it into the run and **n** does not, and with no terminal it is not read. A question of a [sub-agent](agents.md#sub-agents)'s starts with its name. Keys typed before the question appeared are dropped, an answer from a terminal makes no rule, and Ctrl+C at the question stops the run.

`--yes CLASS` skips the question for calls of that class for this run: `paid`, `read`, `write` or `network`. It may be given more than once. `--yes write` also lets a run's changes in a folder at **Ask Before Writing** run; a **Read Only** folder still refuses them, and a git push is asked about whatever `--yes` says. `--yes execute` is refused: a call that runs a program is not let through by `--yes`. Nor does any `--yes` let through a call that keeps something in your knowledge library (`create_collection` and `add_to_collection`), which is asked about every time.

**Where a model's host has changed** while the question waited (see [When a model's host has changed](chats.md#when-a-models-host-has-changed)), an answer on the terminal is not taken, and nothing is sent. The command says what changed and ends its words with **The run still waits. Answer it in Tureen’s window to be asked.** It then waits for the window, as with `--ask-window` below; Ctrl+C stops the run. This holds for every question a run asks on the terminal, the plan's and the agent's own among them. An answer that ends the run with nothing sent, such as **Stop** on a plan, is taken as ever.

**With no terminal**, as in a script or a cron job, or when the command runs in the background, nothing can be asked. The call is refused at once, the run says so, and the command adds what would have allowed it, then ends with status 3:

```text
tureen: fetch_url at 192.168.1.20:8080 needs to be asked about, and there is no terminal here to ask on. A call to an address on this computer or your local network is asked about every time, so it needs a terminal to be asked on.
```

For other calls, the line names the `--yes` class that would allow the call, or says that an **Always Allow** rule made in the window would. A chat whose tool call was refused may still complete with status 0.

**`--ask-window`** lets a command with no terminal wait for the window instead. The question is asked all the same, and the command says on standard error what it asks and until when it waits:

```text
tureen: Allow Note to run?
tureen: Waiting for an answer in Tureen’s window until 14:05:09.
```

How long it waits is the setting `approval.wait_seconds` (five minutes unless changed). While the window is open but the question is not in view, the window shows a desktop notification, **A Run Waits for an Answer**; with no window open, the background service shows it. The notification only opens Tureen at the session: the question is answered in the window, never from the notification. It goes once the question is answered or closed. Answered in the window, the run goes on, and the command says so. Not answered in time, the call is refused as unanswered, as a call with no terminal is. With no window open, and no notification that can be sent (no notification service, or the setting `notify.approval` switched off), nobody could see the question: it is closed at once and the call refused the same way, and the command says:

```text
tureen: Nobody could be asked: no Tureen window is open, and no notification could be sent. The question was closed unanswered.
```

Apart from [ChatGPT plan permission](#chatgpt), `--ask-window` changes nothing of the question on the terminal; a window may answer it first. A run without plan use whose command has gone, its connection closed, goes on: with `--ask-window` its next question is still asked, for the window; without it, a call that would ask is refused.

**Who may answer.** A question of a run is answered only by Tureen's window or by the command that started the run. Another command, or another program on the socket, is refused, and the question stays open. After the background service restarts, only the window may answer.

**Notifications.** Four switches under **Notifications** on the **General** page of Preferences say what Tureen tells the desktop of. Each notification only opens Tureen at its session; none answers a question or starts anything.

- **A run waits for an answer** (`notify.approval`, on): a question whose tab is not in view, or whose window is not focused, or asked with no window open. Off, a question nobody can see is closed unanswered at once.
- **A run finished** (`notify.run_finished`, on): an agent's run that worked ten seconds or more and finished while the window was not focused, and a run of the window's that finished after the window was closed.
- **A reply finished** (`notify.reply_finished`, off): the same for a chat, decision or image reply.
- **An agent sends a message** (`notify.agent_message`, on): what an agent tells you in the middle of its work, with its tool `notify`. Off, no agent has the tool.

A command's own runs are never told of, except a question asked with `--ask-window` and what its agent sends with `notify`.

## Files in and out

A command reads and writes files itself: no file name is sent to the daemon.

- **In.** `--image`, `--document`, `--file`, `--schema`, `--args @FILE`, `collections add` and `skills add` read a regular file, at most 64 MiB (50 MiB for `collections add`, the library's limit, and for `skills add`, which also reads a folder). A file too large is refused in words before anything is sent.
- **Out.** `-o` names a file, or a folder (one that exists, or a path ending in `/`). Without `-o`, `image` writes to the current folder when standard output is a terminal, and otherwise asks for `-o` before anything is sent; `tools call` writes nothing and prints the file's handle; `history export` prints to standard output. A file's name is `-o`'s or the command's own, such as `tureen-image-20261202-101500.png`, never one a model or a tool gave.
- **Never overwritten.** A file or a link already at a name is never written through: the next free number is added (`name-2.png`). A file being written when the command is stopped is removed; files finished before stay.

## The activity

What commands do is kept apart from the history the window shows. The sidebar and the window's search show the window's sessions only.

- `tureen history list --activity` lists what commands did, tool runs among them, newest first.
- `--save` keeps a command's session in the history, as the window's own are kept. With `--continue`, it moves a command's session there.
- `--no-log` keeps nothing: the daemon deletes the session once the run has ended and the command has gone, however it ended. It cannot be given with `--continue` or `--save`.

Two settings, under **Command Line** on the **General** page of Preferences, change this:

- **Record commands** (`activity.record_commands`, on): when off, a command keeps nothing unless given `--save`.
- **Keep activity for (days)** (`activity.keep_days`, 30): the daemon removes the activity's sessions, and tool runs, not used for longer than this, shortly after it starts and once a day. 0 keeps them for ever. A session in the history, or with a run working or waiting, is never removed.

## A command started by Tureen's agent

A command that Tureen's own agent started may only read. `tools list`, `hosts list`, `hosts test`, `hosts account`, `history list`, `show`, `plan` and `changes`, `settings list`, `get`, `export` and `model` without `--context-size` and `--fallback`, `rules list`, `projects list`, `plans` and `plan`, `collections list`, `models --kind embedding`, `recipe list`, `show`, `export` and `run --explain`, `agents list`, `show` and `export`, `skills list` and `show`, and `diagram` work; `hosts test`, `hosts account` and `models --kind embedding` have the daemon ask the hosts. A command that starts a run (`chat`, `decide`, `image`, `run`, `recipe run`, `search`, `models` of the other kinds, `tools call`) or writes (`history export`, `revert`, `recipe import`, `agents import` and `delete`, `skills on`, `off`, `add`, `update`, `remove`, `check` and `search`, `settings import`, `settings model` with `--context-size` or `--fallback`, and the other `collections` commands) ends with status 3, as `memory list` does, which only reads: an agent finds the notes of its own folder with its own tool. The command says:

```text
tureen: This command was started by Tureen’s agent, and such a command may only read: it cannot start a run or change anything.
```

**A project's plans** (`projects plans` and `projects plan`) are the exception among what it may read. It reads those of the project its run began in, wherever the session is now, and no other's. Otherwise it ends with status 3, is told nothing of a plan, and says which of these it is:

| The command was started | It says |
| --- | --- |
| By an agent of another project | **This command was started by an agent of another project, and may read the plans of its own project alone.** |
| By an agent that is not given any plans itself: in no project, a [recipe's](recipes.md), with **Project Plans** off, as a sub-agent that was started without it, or in a project deleted since | **This command was started by an agent that is not given the plans of a project, so it may read none.** |
| By Tureen, which cannot tell for which agent: by an outside MCP server, which serves every agent, or by a program that set itself apart from the command that started it. With a Linux kernel before 6.5 this is every agent's command | **This command was started by Tureen, and it cannot be told for which agent, so it may read no plans.** |

It is also not given your comments, a text you have not saved, or the list of who works on the plan, with `--json` or by asking the background service directly. A task names the session that has it, to such a command as to you.

**The record of a run** keeps the same back. `history show` prints a session of any project, and `--json` gives it whole. Where a run in it began in a project whose plans the command may not read, by the table above, it shows of each call of the four tools for plans (**Read Project Plans**, **Write Project Plan**, **Update Project Tasks** and **Draw Project Diagram**) that it was made, with the tool's name, how it ended and its times. In the place of what the agent asked for, what it was given, what you were asked about it and what you answered beside your choice stands:

```text
This is of a project’s plan, which this command may not read.
```

This holds for runs of earlier versions of Tureen too. Your own terminal and the window show all of it.

**This is no wall.** It keeps an agent from coming upon another project's plan by accident, and no more:

- **In the sandbox** a command does not reach Tureen at all. One that is [not contained](os-agent.md#ask-by-rule) can read what you can, the files Tureen keeps its plans in among them.
- **What a service of the desktop starts for it** counts as yours, since Tureen does not see that an agent asked for it: a program started with `systemd-run --user`, for instance. It reads every project's plans, as you do.
- **Messages, answers, summaries and titles that quote a plan** are read as before, with `history list` and `history show`: nothing marks that they do. So is the plan an agent keeps for its own session.

## Without a session

A command needs a runtime folder for the daemon's socket: `XDG_RUNTIME_DIR`, or when that is not set, `/run/user/<uid>` if it is a folder of yours alone (mode 700), as a login makes it. From cron or another place with neither, the command starts nothing and ends with status 5:

```text
tureen: There is no folder for the socket of Tureen’s background service: XDG_RUNTIME_DIR is not set, and /run/user/1000 is not a folder of yours alone. Log in to this computer, or let your services run without a login (loginctl enable-linger), or set XDG_RUNTIME_DIR to a folder only you can enter.
```

The daemon reads hosts' keys from the keyring. When the keyring is locked or cannot be reached, the hosts that need a key cannot be used, and `tureen hosts list` and `hosts test` say so; hosts that need no key still work.

## Running on a schedule

Tureen has no scheduler of its own. A cron line or a systemd user timer can run `tureen recipe run`, or `tureen run`, at the times you choose. A [recipe](recipes.md) made in the window is the usual thing to schedule. The examples below are for you to adapt: Tureen installs and enables none of them.

**Cron.** A line for `crontab -e`, at half past seven on weekdays:

```text
30 7 * * 1-5  /usr/bin/tureen recipe run "Weekly report" --var topic=sales --yes network >> "$HOME/weekly-report.txt" 2>> "$HOME/weekly-report.log"
```

**A systemd user timer.** Two units, in `~/.config/systemd/user/`. The service, `tureen-weekly-report.service`:

```ini
[Unit]
Description=Run Tureen's recipe Weekly report

[Service]
Type=oneshot
ExecStart=/usr/bin/tureen recipe run "Weekly report" --var topic=sales --yes network
StandardOutput=append:%h/weekly-report.txt
```

The timer, `tureen-weekly-report.timer`:

```ini
[Unit]
Description=Run Tureen's recipe Weekly report on weekday mornings

[Timer]
OnCalendar=Mon..Fri 07:30
Persistent=true

[Install]
WantedBy=timers.target
```

Then `systemctl --user daemon-reload` and `systemctl --user enable --now tureen-weekly-report.timer`. `journalctl --user -u tureen-weekly-report` shows what the command said on standard error, and `systemctl --user status tureen-weekly-report` its exit status. Use the path `command -v tureen` gives; for the Flatpak, `flatpak run io.github.jackrabbithanna.Tureen recipe run …`.

**With nobody to ask.** A scheduled run has no terminal, so a call that would be asked about cannot be asked there:

- Without `--ask-window` it is refused at once, and the recipe's `whenUnattended` says what follows: with `refuse` (the default) the call is refused, so a steps recipe ends failed at that step (status 3) and a prompt's model reads the refusal and goes on; with `fail` the run fails at once (status 3). A limit nobody can raise ends the run at the limit (status 4), or with `fail` fails it.
- `--yes CLASS` lets the calls of a class run unasked. It is yours: it applies over approval settings the recipe made stricter. Give only the classes the recipe needs: `--explain` shows them.
- With `--ask-window` the run waits for an answer in Tureen's window, for `approval.wait_seconds` (five minutes unless changed), and a desktop notification tells of it. With no window open and no notification that can be sent, the question is closed at once and the call refused as above.
- `--explain` run by hand first shows what would run, the settings a command has, and whether it could.

**What is known and what is not.** A command needs a runtime folder for the background service's socket: `XDG_RUNTIME_DIR`, or `/run/user/<uid>` when it is yours alone, which a login makes; with neither it starts nothing and ends with status 5 (see [Without a session](#without-a-session)). A systemd user service is normally given `XDG_RUNTIME_DIR` by your user's systemd. Lingering (`loginctl enable-linger`) and a cron job's environment are unmeasured (D6 and D11 in Tureen's plans): a cron job is expected to have no session bus, so no notification and no window to ask, and whether the runtime folder and the keyring are there for it, with or without lingering, has not been tried. Neither has a user timer while you are logged out. A host whose key is in a keyring that cannot be read cannot be used; a host that needs no key, such as Ollama or LM Studio on your network, can.

## Another version running

After an update, a daemon of the earlier version may still be running. A command asks it to make way only when nothing is using it: no window or other client, no run working or waiting for an answer, no import or other job. Otherwise the command says what is in the way and ends with status 5: close the window or wait, then try again. A daemon of a later version than the command is never asked.

After another build of the same version was installed, a daemon of the build before may still be running. A command asks it to make way in the same way, only when nothing is using it. Otherwise the command goes on with the daemon that is running, and says so in one line on standard error; its output and its exit status are what they would have been. A command that Tureen's own agent started never makes a daemon go, and goes on with it too. What else an install of another build does is in [Development](development.md#installing-another-build).

## Session links and desktop actions

A link of the form `tureen://session/ID`, with a session's id as `tureen history list` gives it, opens that session in Tureen's window, starting Tureen if it is not running:

```sh
xdg-open tureen://session/3f0c9a2e-…
tureen tureen://session/3f0c9a2e-…
```

- The session opens in its section (Chats, Decisions, Images or Agents), in its tab, or in the tab already showing it.
- A link only shows a session. It never sends a message, starts or answers a run, or changes a setting, even when the session has an unsent draft.
- A link that is not exactly `tureen://session/` followed by an id, and a link to a session that does not exist, open nothing: the window says so.
- A session a command made is not in the window's history: the window says to read it with `tureen history show ID`.
- A notification's **Open** shows its session the same way.

The desktop file declares the `tureen` scheme, so the desktop sends such links to Tureen once it is installed. Right-clicking Tureen's icon in the dock or the app grid offers **New Chat**, **New Decision**, **New Image** and **New Agent**, each opening that kind of tab. They are the application's actions `new-chat`, `new-decision`, `new-image` and `new-agent`, which a keyboard shortcut set in Settings can also run:

```sh
gapplication action io.github.jackrabbithanna.Tureen new-chat
```

It also offers **Quick Ask**, which `tureen quick-ask` opens too, and the desktop hands files to `tureen` for Files' **Open With**: see [On the GNOME desktop](desktop.md).

## Flatpak

The Flatpak's command is `flatpak run io.github.jackrabbithanna.Tureen`, followed by a command. An alias makes it `tureen`:

```sh
alias tureen='flatpak run io.github.jackrabbithanna.Tureen'
```

- Standard input and standard output work as in a native install, so `--args -`, piped prompts and `history export` to standard output work.
- The Flatpak is given no access to your files, but for three folders it may read and not write, where other programs keep skills (`~/.agents/skills`, `~/.claude/skills` and `~/.codex/skills`). So a path given to `--image`, `--document`, `--file`, `--schema`, `--args @FILE`, `collections add` or `-o` is looked for inside the Flatpak's sandbox, not in your home folder. Pipe the file in, or give the Flatpak access to a folder with `flatpak override --user --filesystem=…`, which is your choice. What such a permission, or a folder chosen in the window, means for an agent's run is in [In the Flatpak](os-agent.md#in-the-flatpak).
- The Flatpak keeps its data under `~/.var/app/io.github.jackrabbithanna.Tureen/`, apart from a native install: the two do not share hosts or sessions.
- The agent's [workspace](os-agent.md#nothing-granted-the-workspace) is `~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/workspaces/default`. `run --folder` and `recipe run --folder` with that path work from a terminal: where the window has not granted it, the workspace is made if it is not there yet, and you are asked on the terminal whether to grant it for that run, as for any folder not granted. Beside the workspace, `--folder` takes a folder granted in the window through the file dialog, by its real path, with no permission, and a folder Tureen has a `--filesystem` permission for, as above. Commands run in the workspace and in a folder with that permission; in a folder from the file dialog the file tools work and no command runs, as [A folder from the file dialog](os-agent.md#a-folder-from-the-file-dialog) says.
- The man page and the shell completion are not installed by the Flatpak.

## Shell completion

A native install puts completion for bash, zsh and fish where each shell looks for it:

| Shell | File |
| --- | --- |
| bash | `share/bash-completion/completions/tureen` (needs the `bash-completion` package) |
| zsh | `share/zsh/site-functions/_tureen` |
| fish | `share/fish/vendor_completions.d/tureen.fish` |

The paths are under the install's prefix, such as `/usr` or `/usr/local`. With a prefix the shell does not look in, load the file yourself: `source` it in bash, add its folder to `fpath` before `compinit` in zsh, or copy it to `~/.config/fish/completions/` for fish.

Commands, options and fixed values complete from the script itself. The names of hosts, collections, tools, sessions, settings, recipes and saved agents come from a Tureen that is already running, and so do a recipe's variables after `recipe run NAME --var`: completion never starts the background service, so with none running those names are not offered. Model names are not completed, since listing them can make the daemon ask the host.

## Environment

- `XDG_RUNTIME_DIR`: where the daemon's socket is.
- `XDG_DATA_HOME`: where the data folder is, `~/.local/share/tureen` without it. See [Data and upgrades](data-and-upgrades.md).
- `TUREEN_DEBUG`: when set, an unexpected failure is printed with its traceback, and the warnings of the modules a command runs are printed on standard error.
