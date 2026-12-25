# Data and upgrades

## Where Tureen keeps your data

Tureen keeps conversations, drafts, decision and image sessions, host records, and the knowledge library in one SQLite database:

- Flatpak: `~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/tureen.db`
- Native install: `~/.local/share/tureen/tureen.db`

API keys are not in the database; they are in the desktop keyring, as are the other secrets and tokens you save (see [API keys](hosts-and-providers.md#api-keys)). Knowledge imports keep extracted text, not copies of the original files.

Beside the database, the folder `skills` is Tureen's library of [skills](skills.md#what-is-kept-where), a folder for each one you add, and `skill-imports` holds those that wait for your review; it is emptied as Tureen's background service starts. What you said of each skill is in the database.

Desktop search reads this database read-only and never writes to it (see [Desktop search](desktop.md#desktop-search)).

A command an agent's run starts in a sandbox does not see this folder; a command that is not contained ([Ask by Rule](os-agent.md#ask-by-rule)) can read every file you can, this folder among them, and asks before it runs, by your rules. The agent's file tools neither change nor search it; a model's read of a file in it is asked about every time, as a read outside the agent's folders is. In the Flatpak, the one exception is the agent's workspace, `workspaces/default` inside it (see [In the Flatpak](os-agent.md#in-the-flatpak)).

Tureen does not read data from Gnollama, its former name. Gnollama's database and saved keys are left where they were.

## Moving to another computer

[The settings file](settings-file.md) carries your settings, rules, allowed models, roles, hosts, outside MCP servers and granted folders to another computer, without any key or other secret: export it in Preferences, on the **General** page, or with `tureen settings export`, and import it there. Sessions, the knowledge library and keys are not in it. A [recipe](recipes.md#import-and-export) moves in a file of its own, and so does a [saved agent](agents.md#export-and-import).

## Database upgrades

The current release uses database schema version 47.

**Upgrading from 0.21.0 or earlier.** This version keeps sessions in a new way, and sessions from earlier versions are not carried over: chats, comparisons, model conversations, decisions, images, and unsent drafts. Hosts, the knowledge library (documents, embeddings, and collections), and API keys are kept. On the first start after the upgrade, Tureen says so once and names the backup file, which still holds the earlier sessions. Tureen keeps that file until you remove it. Older versions of Tureen cannot open the upgraded database.

**What a model's context changes with this version.** A host that does not say what context a model has, as many OpenAI-compatible servers do not, is now assumed to give it 128,000 tokens. An agent's run there is summarised by that size, its replies may be longer, and the tool results it reads are larger. A chat now warns at 80% of the context its host reports, or of the one assumed. For a model with less, give it its **Context Size (tokens)** in **Manage Models** (see [Limits](agents.md#limits)).

**Limits you never set are higher with this version.** Such a limit takes its new default, so a run may go on longer, and spend more, before it asks or ends:

- **Maximum turns:** 50, was 12.
- **Maximum tool calls:** 100, was 20. For outside programs it is still 50.
- **Tool calls at once:** 4, was 2.
- **Rounds of tool calls in a chat:** 20, was 8.

A value you set stays, and so does one a saved agent or a recipe names. To have a run ask sooner, set a **Cost budget** or a **Run time limit**, or the old numbers, under **Run Limits** on the **Tools** page of Preferences (see [Limits](agents.md#limits)).

Upgrades run automatically on startup, with progress and a recoverable error screen. If you close Tureen during an upgrade, it waits for the database operation to finish.

- **Backups.** Before upgrading an existing database, Tureen saves a consistent, timestamped backup beside it, named like `tureen.db.pre-v47-<timestamp>.bak`, and reports its location. Keep that file until you have verified the upgrade; then it can be archived or removed.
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
| 17 | Adds the new session tables beside the old ones |
| 18 | Adds the settings tables |
| 19 | Removes the sessions of earlier versions and their tables, keeping hosts, the knowledge library, and settings; the backup keeps the old sessions |
| 20 | Makes the approval rules again, for a site and for a tool that uses no model |
| 21 | Adds the orchestrator role |
| 22 | Adds recipes |
| 23 | Adds outside MCP servers and each one's tool list |
| 24 | Keeps the name each outside tool is registered under |
| 25 | Keeps the definition you accepted of each outside tool |
| 26 | Keeps what an agent's file tools changed, with the run, so that it can be reverted |
| 27 | Keeps the repositories each granted folder held, for the git tool |
| 28 | Adds a granted folder's switch that lets commands read files that may hold secrets |
| 29 | Adds the sandbox switch and folders of an outside MCP server started over stdio |
| 30 | Keeps the path a granted folder is opened at where it differs from its real one (a folder from the Flatpak's file dialog) |
| 31 | Adds quick ask's sessions, which no list shows (see [Quick ask](desktop.md#quick-ask)), by making the sessions table again with every session kept |
| 32 | Adds the network switch of an outside MCP server's sandbox, on for every server kept before |
| 33 | Adds the switch for telling an outside MCP server the folders of an agent's run, off for every server kept before |
| 34 | Adds each host's switch for letting another model answer a request its model declines, on for every host kept before |
| 35 | Adds the page count of each PDF attached to a chat, kept with its file; empty for every file kept before |
| 36 | Adds each granted folder's choice of whether an agent's run in it reads its AGENTS.md file, Ask for every folder kept before |
| 37 | Marks each agent session and unsent agent draft that named neither its tools nor its kind, so that it keeps the tools it had, Tureen's own and the plan, now that there is one kind of agent |
| 38 | Adds saved agents, each kept under a name no other agent has |
| 39 | Adds each session's approval of its plan, for Plan first (see [Plan first](planning.md#plan-first)); no session kept before is approved |
| 40 | Adds the planner role, bound to no model (see [A model for planning](planning.md#a-model-for-planning)) |
| 41 | Adds what you said of each skill outside a project: whether it is on, and whether its scripts may run. The table starts empty: the upgrade switches nothing on |
| 42 | Adds each granted folder's choice of whether an agent's run in it is offered the skills of its project, Ask for every folder kept before |
| 43 | Adds what each granted folder keeps of skills by name, Off or Always Loaded, for an agent's runs in it; nothing for every folder kept before |
| 44 | Adds what each skill Tureen installed was as it was installed, so that a change made since can be told; nothing for every skill kept before |
| 45 | Adds what the last check for an update of each skill found; nothing for every skill kept before, as none was checked |
| 46 | Adds the versions of each session's plan document (see [The plan document](planning.md#the-plan-document)); none for every session kept before |
| 47 | Keeps the text of each plan approved before as version 1 of its session's plan document, which the approval then names; no other session changes |

Versions 15 and 16 don't change existing chats or documents. In a benchmark with 50,000 vectors, the one-time version 7 migration and backup took about 68 seconds.
