# Data and upgrades

## Where Tureen keeps your data

Tureen keeps conversations, drafts, decision and image sessions, host records, and the knowledge library in one SQLite database:

- Flatpak: `~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/tureen.db`
- Native install: `~/.local/share/tureen/tureen.db`

API keys are not in the database; they are in the desktop keyring, as are the other secrets and tokens you save (see [API keys](hosts-and-providers.md#api-keys)). Knowledge imports keep extracted text, not copies of the original files.

The [notes agents keep](agents.md#memory) are in the database too, and so is what each file held [before and after a run changed it](os-agent.md#what-a-run-changed). Deleting a session removes what its runs' changes kept, so they can no longer be shown or put back. The notes saved in it stay, until you forget them. Deleting a project deletes the notes kept for it, once you confirm; archiving it deletes none.

Beside the database, the folder `skills` is Tureen's library of [skills](skills.md#what-is-kept-where), a folder for each one you add, and `skill-imports` holds those that wait for your review; it is emptied as Tureen's background service starts. What you said of each skill is in the database.

Desktop search reads this database read-only and never writes to it (see [Desktop search](desktop.md#desktop-search)).

A command an agent's run starts in a sandbox does not see this folder; a command that is not contained ([Ask by Rule](os-agent.md#ask-by-rule)) can read every file you can, this folder among them, and asks before it runs, by your rules. The agent's file tools neither change nor search it; a model's read of a file in it is asked about every time, as a read outside the agent's folders is. In the Flatpak, the one exception is the agent's workspace, `workspaces/default` inside it (see [In the Flatpak](os-agent.md#in-the-flatpak)).

Tureen does not read data from Gnollama, its former name. Gnollama's database and saved keys are left where they were.

## Moving to another computer

[The settings file](settings-file.md) carries your settings, rules, allowed models, roles, hosts, outside MCP servers and granted folders to another computer, without any key or other secret: export it in Preferences, on the **General** page, or with `tureen settings export`, and import it there. Sessions, [projects](projects.md) with their approval rules, the notes agents keep, the knowledge library and keys are not in it. A [recipe](recipes.md#import-and-export) moves in a file of its own, and so does a [saved agent](agents.md#export-and-import).

## Database upgrades

The current release uses database schema version 73.

**Upgrading from 0.21.0 or earlier.** This version keeps sessions in a new way, and sessions from earlier versions are not carried over: chats, comparisons, model conversations, decisions, images, and unsent drafts. Hosts, the knowledge library (documents, embeddings, and collections), and API keys are kept. On the first start after the upgrade, Tureen says so once and names the backup file, which still holds the earlier sessions. Tureen keeps that file until you remove it. Older versions of Tureen cannot open the upgraded database.

**What a model's context changes with this version.** A host that does not say what context a model has, as many OpenAI-compatible servers do not, is now assumed to give it 128,000 tokens. An agent's run there is compacted by that size, its replies may be longer, and the tool results it reads are larger. A chat now warns at 80% of the context its host reports, or of the one assumed. For a model with less, give it its **Context Size (tokens)** in **Manage Models** (see [Limits](agents.md#limits)).

**Runs in the window ask less with this version.** A setting you never set takes its new default:

- **Paid hosts:** not asked about, was asked every time. Set a **Cost budget** to bound what a run spends. A host that gives no price is not counted.
- **Writing files:** not asked about, was asked once in each run. A folder you grant from now on is at **Write Without Asking**. Folders you granted before keep their level.
- **Running commands:** asked once in each run, was asked every time. One yes covers the run's later commands.
- **Web search by the host:** a setting of its own, not asked about. It went by **Network access** before, which still asks about each page the agent fetches itself.

Commands in a terminal and outside programs ask as before. To be asked as before in the window too, choose **Ask Every Time** or **Ask Once per Run** under **When to Ask** on the **Tools** page of Preferences.

**Limits you never set are higher with this version.** Such a limit takes its new default, so a run may go on longer, and spend more, before it asks or ends:

- **Maximum turns:** no limit in the window, was 12. From a terminal and for outside programs it is 50.
- **Maximum tool calls:** no limit in the window, was 20. From a terminal it is 100, and for outside programs still 50.
- **Tool calls at once:** 4, was 2.
- **Rounds of tool calls in a chat:** 20, was 8.

A value you set stays, and so does one a saved agent or a recipe names. To have a run ask sooner, set a **Cost budget** or a **Run time limit**, or the old numbers, under **Run Limits** on the **Tools** page of Preferences (see [Limits](agents.md#limits)).

Upgrades run automatically on startup, with progress and a recoverable error screen. If you close Tureen during an upgrade, it waits for the database operation to finish.

- **Backups.** Before upgrading an existing database, Tureen saves a consistent, timestamped backup beside it, named like `tureen.db.pre-v73-<timestamp>.bak`, and reports its location. Keep that file until you have verified the upgrade; then it can be archived or removed.
- **Safety.** Failed migrations roll back, and incompatible or damaged vectors are never silently discarded.
- **Versions.** Databases from newer app versions are refused. Don't open an upgraded database with an older app version.
- **Size.** SQLite reuses pages freed by a migration, so the database file may not shrink right away.

### Schema history

| Version | Change |
| --- | --- |
| 7 | Moves existing vectors to sqlite-vec without contacting any server: it copies and verifies their IDs, dimensions, and bytes before removing the old vector column |
| 8 | Adds collections and membership without copying or rebuilding vectors; existing documents appear under **Ungrouped Documents**, and existing chat selections are preserved |
| 9 | Adds web-source provenance without reindexing existing documents |
| 10 | Adds cloud host types and keyring references, without storing API keys in the database |
| 11 | Adds stable message identifiers, managed drafts, full-text search, and comparison runs, preserving message attachments and metadata |
| 14 | Adds saved decision runs without changing existing conversations |
| 15 | Adds saved image runs |
| 16 | Adds image documents to the knowledge library |
| 47 | Removes the sessions of earlier versions, which the backup keeps, and adds the tables for all that is new since 0.21.0: sessions and runs, settings and rules, allowed models and roles, outside MCP servers, granted folders, recipes, saved agents, skills, and plan documents. Hosts and the knowledge library stay as they are. Versions 17 to 46 were development builds', and are not upgraded |
| 48 | Adds a host's switch for keeping an agent run's cache for an hour, off for every host |
| 49 | Adds, for a host of a gateway's type, two switches for which providers may have its requests, and a region: off, and any, for every host |
| 50 | Adds, for an OpenRouter host, the most a million input and output tokens of a chat model may cost: none for every host |
| 51 | Adds, for an outside MCP server over HTTP, the client ID you were given for it, whether the keyring keeps its secret, and whether you are signed in to it: nothing for every server |
| 52 | Adds an outside MCP server's switch for its resources and prompts, off for every server |
| 53 | Adds where a document came from, for one saved from an MCP server: nothing for the documents there are |
| 54 | Keeps what the agent's `write` and `edit` wrote to a file beside what it held before, until the session is deleted, and, for an agent's run in a git repository, the names of the files that commands or git changed: nothing for the changes there are |
| 55 | Adds the notes agents keep between sessions (see [Memory](agents.md#memory)): none to begin with. No session's deletion takes one away |
| 56 | Adds the diagrams an agent draws under a name (see [Named diagrams](diagrams.md#named-diagrams)), with their versions, kept until the session is deleted: none to begin with |
| 57 | Adds [projects](projects.md), and the project each session, run, draft and collection is in: no project to begin with, and nothing in one |
| 58 | Adds when each session's tab was last in view, for the sidebars to say what is not read yet: every session there is counts as read, but one whose run was at work or queued at the upgrade: that run is cut off, and shows as failed until you open the session |
| 59 | Adds the project a [note agents keep](agents.md#memory) may be for: every note there is stays for its folder, or for every folder, as it was |
| 60 | Adds the project an [approval rule](projects.md#approval-rules-of-a-project) may be for, and the folders an allowance of a command was given for: every rule there is stays, for everywhere, as it was |
| 61 | Adds what each run cost, kept as the run ends, for the [Spending](projects.md#what-spending-counts) of a project's page: worked out once, by the upgrade, for the runs there are, which takes some seconds where there are many thousands |
| 62 | Adds the [instructions each agent's run sent](agents.md#what-is-sent), kept from then on: the runs there are have none, and the panel says so |
| 63 | Works out again what each run cost where nothing of it was said to be not known. A model's reply that came with no figures from its host was counted as costing nothing; it is now a [cost that is not known](projects.md#what-spending-counts). It takes some seconds where there are many thousands of runs |
| 64 | Adds, for each tool of an outside MCP server, whether you [trust it as read-only in chats](mcp-client.md#trusting-a-tool-for-chats): the upgrade trusts none |
| 65 | Adds plans that belong to a [project](projects.md), each with the versions of its document, and which of them each session, draft and run works on. There are none yet, and a session's own [plan document](planning.md) stays as it is, but may now have 256 KiB |
| 66 | Adds the tasks of a project's plan, each with its result and the session that works on it: the plans there are have none |
| 67 | Adds what each session and draft on a project's plan is for: the plan, doing one task, or reviewing one; and, for each run, the tasks it works on, in the words it began with. Those there are, are for the plan |
| 68 | Adds, for each task a run was to do, whether the run began to work on it: the runs there are count as not begun |
| 69 | Adds, for each session, draft and run that reviews a task of a project's plan, whether you let the review [change files](os-agent.md#a-run-that-reviews-a-task): off for those there are |
| 70 | Adds, for each run that works on a project's plan, how the plan's document is sent to its agent, as its session had it when the run began: Automatic for those there are |
| 71 | Adds [named diagrams](diagrams.md#named-diagrams) that belong to a project, each with its versions, kept until the project is deleted: none to begin with. Those of a session stay the session's |
| 72 | Adds room for one unsaved text for each project plan, which the plan's [editor](projects.md#the-window-of-a-project-plan) keeps as you write, until you save it, discard it or delete the plan: none to begin with |
| 73 | Adds room for the comments on a project plan that no agent has [read](projects.md#comments-on-a-project-plan) yet, which go as one reads them, or as you remove them or delete the plan: none to begin with |

Versions 15 and 16 don't change existing chats or documents. In a benchmark with 50,000 vectors, the one-time version 7 migration and backup took about 68 seconds.
