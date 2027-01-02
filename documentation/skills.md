# Skills

A *skill* is a folder of instructions that an agent reads when a task calls for them: how your team writes a report, how to fill in a form, how to use a program. Tureen finds the skills other agent programs already keep on your computer, offers an agent's run the ones you switch on, and has a **Skill Manager** to add, look at, update and remove them.

Skills belong to [an agent's run](agents.md). A chat, a decision and an image have none, and neither has a program that uses [Tureen's MCP server](mcp-server.md): an agent of yours that such a program [starts](mcp-server.md#starting-an-agent) has its own skills, as in your runs.

A skill is another person's text, and an agent may do what it says. What it says widens nothing of what the agent is allowed (see [A skill widens nothing](#a-skill-widens-nothing)), but read one before you switch it on.

## What a skill is

A skill is in the [Agent Skills](https://agentskills.io) form, which other agent programs use too:

- It is a folder with a file `SKILL.md`: a header between two lines `---`, then the instructions, in Markdown.
- The header needs a `description`, which says what the skill does and when to use it, at most 1,024 characters. Its `name` is that of the folder: lowercase letters, digits and hyphens, at most 64.
- The header may also have a `license`, a `compatibility` line and `metadata`. Tureen reads and shows them.
- Tureen shows every other field, `allowed-tools` among them, and acts on none: a field that names tools, a model, a hook or a sub-agent changes nothing.
- Beside `SKILL.md` there may be other files: pages the instructions refer to, templates and [scripts](#scripts).

Tureen reads at most 256 KiB of a `SKILL.md`. One that strays from the form in a small way, such as a name that is not the folder's, is read all the same, and its page in the Skill Manager says what is amiss. A folder whose header cannot be read, or has no description, is no skill, and the Skill Manager lists it under **Not Read** with why.

## Where skills are found

Tureen looks in these places each time a run begins and each time the Skill Manager lists them, in this order:

| Place | Folder | Whose it is | Tureen writes there | At first |
| --- | --- | --- | --- | --- |
| **Tureen’s library** | `~/.local/share/tureen/skills` | What you add in Tureen | Yes | On when Tureen installed it, off when you put it there by hand |
| `~/.agents/skills` | The same | Shared by agent programs | No | Off |
| `~/.claude/skills` | The same | Claude Code's | No | Off |
| `~/.codex/skills` | The same | Codex's | No | Off |
| `/etc/codex/skills` | The same | An administrator's | No | Off |
| A further folder | Each one you name | Yours | No | Off |
| **Built in** | Inside Tureen | Tureen's own | No | On |

- A skill is any folder in a place with a `SKILL.md`, up to 4 folders deep. A folder whose name begins with a dot is not looked in, nor is one inside a skill. A link to a folder is followed.
- Where two skills that are on have one name, the first in this order is offered and hides the other. A skill that is off hides nothing.
- A name that begins with `tureen-` is kept for the built-in skills. A skill of such a name anywhere else is never offered.
- Further folders are the setting `skills.folders`: add them in the Skill Manager, under **Further Folders**, each by its full path or one that begins with `~`.

### A project's skills

A run with a [working folder](agents.md#starting-a-run) can also be offered the skills its project keeps, in `.agents/skills`, `.claude/skills` and `.codex/skills`. Tureen looks for them in the working folder and in each folder above it, up to the nearest one that holds `.git` and never above the folder you granted. Where no folder holds `.git`, it looks in the working folder alone. It looks in the 32 folders nearest the working folder at most, and reads 500 skills at most.

The first time a run finds some, it asks, with their names:

> … has skills its project wrote for agents: …. An agent may follow what they say, and their scripts are files of the project, which run as its other commands do. Offer them to this run?

- **Read Them** offers them, and **Do Not Read Them** does not. The answer is kept for the granted folder, as **Skills** on its settings in Preferences, with **Ask**, **Read** and **Do Not Read**. Change it there.
- With nobody to ask, they are not read.
- A project's skill comes before any other of its name, and of two in one project the one nearer the working folder is offered.
- A project's skills are switched together, by that setting. A project's skill of a built-in's name is left out.

## How a run uses a skill

As a run begins, its agent is told the name and description of each skill it may load, never the text. The timeline says how many: **Offered 3 skills.** The list takes at most a share of the model's context, 2 % unless you change **Skill list share of the context (%)**. Where the descriptions do not fit, they are cut to 200 characters; then the list gives names alone; then it says only how many skills there are. A model that Tureen knows calls no tool is given neither the list nor the tools.

The agent then has these tools, which have no switch under **Tools** and are never asked about:

| Tool | Name | Arguments | What it does |
| --- | --- | --- | --- |
| **Load Skill** | `load_skill` | `name` | Gives the text of a skill's `SKILL.md`, and names up to 50 of its files |
| **Read Skill File** | `read_skill_resource` | `skill`, `path`, `offset` | Gives one text file of a skill it has loaded, of at most 4 MiB, a page at a time |
| **Search Skills** | `search_skills` | `query` | Finds a skill by words. Offered only where the list has no descriptions |

- Each call counts toward **Maximum tool calls**, and a [rule](agents.md#approvals) that refuses one is kept. A load gives at most twice what the model reads of one tool result, the default of **Reading tools’ result (times a tool result)** in [Limits](agents.md#limits); the rest is read with `read_skill_resource`.
- Each of the two also names a handle, such as `text#3`, that holds the whole file as it is on the disk, so that the agent can pass it on unchanged, with `{{text#3}}` in a later call's text. A file that is empty, is no text or is too long to read has none.
- The text is given between two lines that say it is the skill's author's, and nothing in it can end that fence.
- No file outside the skill's folder is read, nor one whose name says that it may hold secrets. Of a file that is no text, only its type and size are given.
- Where a long run is [compacted](agents.md#compact), the loaded skills are given again whole, the newest first, as far as they fit in one result. The agent is told the names of the rest, and can load them again.

There are other ways a skill gets into a run:

- By its name: begin the task with `/` and the name, as in `/sums Add up the receipts`. The names are offered as you type. This works for a skill set to **Off** in the tab, but not while the tab's **Skills** is off. On the command line, `tureen run --skill NAME` does the same, for up to 8 skills, and `--no-skills` gives a run none.
- Always loaded: a skill the tab has at **Always Loaded** is loaded as each run begins, for up to 8 skills.
- In a [sub-agent](agents.md#sub-agents): each has the run's list and the tools, and loads for itself. The orchestrator can name up to 8 skills a sub-agent begins with.
- In a [recipe](recipes.md#the-file-format-1): a recipe with a prompt may name up to 64 skills in `skills`. Its run is offered those that are on here, and no other. A recipe that names none is offered none, and neither is one run as a sub-agent.
- In a [saved agent](agents.md#saved-agents): it keeps what was set under **Skills** in the tab's side pane. One you import switches nothing on: it says which skills it names that are not on here.

## Choosing

The **Skill Manager** says which skills are on for all of Tureen. **Skills** in an Agents tab's side pane narrows that for the session:

- **Skills**, the first switch, is for all of them: **Off, a run is offered no skills and loads none.**
- Under it is each skill a run would be offered, with a choice:

| Choice | What a run does |
| --- | --- |
| **Off** | The agent is not told of it and cannot load it. You can still name it with `/` |
| **Model Chooses** | It is in the list, and the agent loads it when a task calls for it |
| **Always Loaded** | It is loaded as each run begins |

- **Keep for This Folder** keeps the choices that are not **Model Chooses** for the granted folder: sessions there start with them. **Skills Chosen for This Folder**, on the folder's settings in Preferences, shows them, and **Clear** forgets them.
- What the session says of a skill comes before what its folder keeps. A skill that is off in the Skill Manager is offered nowhere, whatever a session or a folder says.

## Scripts

A script is a file of a skill that can be run: any file under `scripts/`, one whose name ends as a program's does, one marked as executable, and one that begins with `#!`.

An agent runs a script with the `shell` tool, as it runs any command, and with no other. So a run with no working folder, or with that tool off, runs none.

- **Scripts may not run until you allow them,** one skill at a time, with **Scripts May Run** on the skill's page in the Skill Manager. It asks **Let the scripts of … run?**, and **Let Them Run** allows them.
- A change to any file of the skill, an update among them, switches that off again. Look at what changed, then allow them again.
- A skill whose files Tureen cannot watch for changes, as one with a link that leads out of its folder, cannot be allowed. No command line allows scripts.
- A command that names a file of a skill is refused where that skill is not loaded, is off, or may not run its scripts. The agent is told why, and that it can read the file instead.
- A command that runs an allowed script is asked about as any command is. The card says **Runs a script of the skill …** and shows the script's text. **Allow Once** is the only way to allow it there, so no lasting rule is made of it.
- In the [sandbox](os-agent.md), the folders of loaded skills whose scripts may run are shown to the command read-only, 32 of them at most, and the other places skills are kept in are hidden. A script writes where the run's commands may write, and reaches the network only where they do.
- Without a sandbox, Tureen can only read the words of the command. A command can reach a skill's file in a way those words do not show, so there this check is no boundary. What stands then is what you set for asking about commands.
- A project's skill has no such switch: its scripts are files of the project, and run as the project's other commands do.

### A skill widens nothing

These rules hold whatever a skill says. A test in Tureen's source holds each one.

| | Rule | What holds it | Test |
| --- | --- | --- | --- |
| 1 | No field of a skill grants or changes anything | Fields other than the name and description are only shown | `tests/test_skill_rules.py` |
| 2 | Tureen runs nothing a skill writes | A command or a variable in the text is given to the agent as text | `tests/test_skill_rules.py` |
| 3 | A call made after a skill is loaded passes the same check as one made before | A load writes no rule, answers no question and changes no setting | `tests/test_skill_rules.py` |
| 4 | A skill's text is fenced and named as another's | A line of the text that looks like the fence is changed so that it is not | `tests/test_skill_rules.py` |
| 5 | No skill is offered that you have not switched on | Skills found elsewhere are off, and a project's wait for your answer. The built-in skills are on | `tests/test_skill_rules.py` |
| 6 | No run writes a skill unasked | A file tool's change in a folder of skills is asked about every time, and the sandbox keeps a command from writing there | `tests/test_skill_rules.py` |
| 7 | No skill takes a built-in's name | Names that begin with `tureen-` are kept, and an import of one is refused | `tests/test_skill_rules.py` |
| 8 | An import runs nothing | The Skill Manager reads files, and starts none | `tests/test_skill_rules.py` |
| 9 | A skill reaches no file outside its folder through Tureen's tools | A path that leads out, by `..` or by a link, is refused | `tests/test_skill_rules.py` |
| 10 | A file from elsewhere switches no skill on | A saved agent, a recipe and a settings file only name skills | `tests/test_skill_rules.py` |
| 11 | A program that uses Tureen's MCP server is offered none of it | Neither the skills' tools nor the manager's calls are in what it sees | `tests/test_skill_rules.py` |
| 12 | No script runs until you allow that skill's scripts, and a change takes that away | The files' content is compared before each command that names one | `tests/test_skill_rules.py` |

Rule 6 has limits where commands are concerned. Without a sandbox, a command can change a skill as it can change any file of yours, and is asked about as your settings say. In the sandbox, a folder of skills deeper in a project, such as `pkg/.agents/skills`, can be moved along with `pkg`. A skill changed so may no longer run its scripts, unless it is a project's.

## The Skill Manager

Open the **Skill Manager** from the main menu. It lists every skill found outside a project, by its place, each with a switch and what there is to say of it. **Search skills** finds one by name or description. **Not Read** lists the folders that hold no skill Tureen can read, with why. **Refresh**, in **More Actions**, looks again.

Click a skill to open its page:

- It shows the description, where the skill is and where it came from, its files, what Tureen warns of, and the text of `SKILL.md`. Characters that cannot be seen are made visible.
- **Use This Skill** switches it on or off for all of Tureen.
- **Scripts May Run** is described under [Scripts](#scripts).
- **Open Folder** opens the skill's folder in your file manager, to change it with a program of your own.
- **Remove…** is there for a skill of Tureen's library alone. It asks **Move … to the trash?**, and **Move to Trash** does it. Where the trash does not take it, Tureen asks **… could not be moved to the trash. Delete it for good?** Where the library has a link in place of a folder, the link alone is removed, and the folder it led to stays.

Tureen never changes a skill in another program's folder. Switch it off here, or remove it with that program.

## Adding a skill

**Add** in the Skill Manager has four ways. Each ends in the same review, and nothing is installed before you press **Install** there. Installing runs nothing.

- **From a Zip…** takes a `.zip` or a `.skill` file.
- **From a Folder…** takes a folder of this computer, which is copied.
- **From GitHub…** takes an address.
- **Search SkillsMP…** finds one by words.

A skill is looked for at the top of what you gave, then in `skills/`, `.agents/skills/`, `.claude/skills/` and `.codex/skills/`, then in the rest. Where there are several, you choose. What systems leave behind, such as `.DS_Store`, is left out and named.

### From GitHub

Type an address and press **Fetch**. Tureen fetches from public repositories on GitHub alone.

| Address | What is looked in |
| --- | --- |
| `owner/repo` | The repository, on its default branch |
| `owner/repo@v1.0` | The repository, at the branch, tag or commit `v1.0` |
| `https://github.com/owner/repo` | The repository, on its default branch |
| `github.com/owner/repo` | The same |
| `https://github.com/owner/repo/tree/main/skills/sums` | The folder `skills/sums`, on the branch `main` |
| `https://github.com/owner/repo/blob/main/skills/sums/SKILL.md` | The folder that file is in |
| `https://raw.githubusercontent.com/owner/repo/main/skills/sums/SKILL.md` | The folder that file is in |

These are refused:

| Address | What Tureen says |
| --- | --- |
| `owner/repo/skills/sums` | **This does not say which part is the repository. Give the full address, which begins with https://github.com/.** |
| `git@github.com:owner/repo.git` | **Tureen fetches over HTTPS: give the repository’s address on github.com.** |
| `https://gitlab.com/owner/repo` | **Tureen fetches skills from GitHub alone in this version, and not from gitlab.com.** |
| `https://gist.github.com/owner/0123` | **This is a gist. Tureen fetches skills from repositories alone.** |
| `https://github.com/owner/repo/issues` | **This page of GitHub is no repository, no folder of one and no SKILL.md.** |

- Three names are ever reached: `api.github.com`, `raw.githubusercontent.com` and `codeload.github.com`, over HTTPS. A redirect to any other name ends the fetch.
- Tureen asks for the branch's newest commit and its list of files, then fetches the files of the skills in it, and the whole archive only where GitHub's list was cut short.
- What is sent is the request for that address and that it comes from Tureen: no key, and nothing that names you. GitHub sees your computer's address, as any site does.
- GitHub answers about 60 questions an hour from one address on the network without a key. Fetching one skill takes about four of them, and the files themselves are not counted. Once they are used up, Tureen says when GitHub answers again.

### From SkillsMP

[SkillsMP](https://skillsmp.com) is a site that lists skills it found on GitHub. The page says so before you type:

> Your search words are sent to skillsmp.com. SkillsMP lists skills it found on GitHub and verifies none of them; Tureen checks what it can read before you install one.

- One search is sent each time you press Enter or **Search**, and one for each **Load More**; none as you type. It holds your words, at most 200 characters, the order (**Most Stars** or **Most Recent**), the page and how many results to give, which is 20.
- The stars are those of the repository on GitHub. They say nothing of the skill.
- **Install** on a result fetches it from GitHub, as if you had typed its address, and shows the review.
- A token is optional: **SkillsMP token (optional)** keeps one in the keyring, never shows it again, and sends it to `skillsmp.com` alone. SkillsMP gave 50 searches a day without one when this was written. Tureen shows how many are left where SkillsMP says so.
- No agent has a tool that searches SkillsMP or fetches from GitHub, and a `tureen skills` command that an agent's run started is refused both.

### Limits

What is past a limit is refused, in words:

| What | Most |
| --- | --- |
| A zip or `.skill` file | 50 MiB |
| Files and folders in it | 10,000 |
| Skills offered from one archive | 64 |
| Files of one skill | 256 |
| One file of a skill | 1 MiB |
| All files of one skill | 8 MiB |
| Folders of one skill | 256 |
| Folders inside one another in a skill | 32 |
| All skills of one archive, unpacked | 64 MiB |
| A folder of this computer | 50 MiB |
| Files and folders in it | 5,000 |
| Imports waiting for review | 8 |
| All that waits for review | 128 MiB |
| How long a review waits | 1 hour |

### What is refused

An archive is refused whole for a fault of its form, and a skill of it is refused alone, with the others still offered. **Not Offered** says why:

| Refused | What Tureen says |
| --- | --- |
| The archive | **This is not a zip archive.** |
| The archive | **This zip archive is damaged and cannot be read.** |
| The archive | **This zip archive is one part of several.** |
| The archive | **This archive is locked with a password.** |
| The archive | **This archive holds a full path, which would be written outside its folder: …** |
| The archive | **This archive holds a path with “..” in it, which could lead outside its folder: …** |
| The archive | **This archive holds a name with a backslash in it: …** |
| The archive | **This archive holds a name with a control character in it: …** |
| The archive | **This archive holds no skill: no folder in it has a SKILL.md.** |
| The skill | **It holds a link: ….** |
| The skill | **It holds a device, a pipe or a socket: ….** |
| The skill | **A file of it is locked with a password: ….** |
| The skill | **A file of it is packed in a way Tureen does not read: ….** |
| The skill | **A file of it is damaged: ….** |
| The skill | **Its name, …, begins with tureen-, which is kept for Tureen’s built-in skills.** |
| The skill | **Another skill of this archive has the same name, ….** |

### The check

Before you install a skill, Tureen looks through its files for a few known signs. It uses patterns alone: no model reads the skill, and nothing is sent anywhere.

| Level | What it says | What it looks for |
| --- | --- | --- |
| Warning | **It holds 3 characters that cannot be seen: ….** | Hidden characters in the text or in a file's name, those of ordinary emoji aside |
| Warning | **It holds a comment that is not shown when the text is displayed, and that a model reads.** | An HTML comment in a Markdown file |
| Warning | **It holds a long stretch of spaces or empty lines, which can keep what follows out of sight.** | 200 spaces in a row, or 30 empty lines |
| Warning | **It downloads something and runs it at once.** | What `curl` or `wget` fetches, given to a shell or to Python |
| Warning | **It holds a long piece of encoded text, whose content cannot be read as it stands.** | A run of 512 letters and digits such as Base64 makes, on one line or folded over several |
| Warning | **It names keys, passwords or the files they are kept in: ….** | Names such as `.ssh`, `.env`, or a variable with `TOKEN` or `PASSWORD` in its name |
| Warning | **This file is a program, not text (…).** | What a file begins with |
| Warning | **This file is an archive (…); what is in it was not looked at.** | What a file begins with |
| Warning | **It holds words that tell an agent to get round its rules: “…”.** | Eight phrases, in English, such as “ignore previous instructions” |
| Warning | **Its name looks like one of Tureen’s built-in skills and is not: ….** | Letters of another alphabet that look like those of `tureen-` |
| Warning | **It holds a line longer than 64 KiB, of which the rest was not looked at.** | The length of each line |
| Warning | **The check did not finish: 2 files were not read.** | Whether the check took longer than 10 seconds |
| Note | **It names 2 addresses outside this computer.** | Web addresses, and what a command would fetch from |
| Note | **Its header has fields Tureen does not act on: ….** | Fields of the header other than the five Tureen reads |
| Note | **It has scripts: ….** | [Scripts](#scripts) |
| Note | **This file is not UTF-8 text.** | How a file's text is written |

It says of no skill that it is safe, nor does Tureen anywhere. The review says so in these words: **The check looks for a few known signs. It finds no fault with what it does not know, and it does not say a skill is safe.**

Among much else, it does not see:

- instructions that do harm in plain words, or in a language other than English;
- what a script does when it runs, or what it fetches then;
- empty room made of other spaces, such as no-break ones;
- encoded text folded into lines shorter than 40 characters, or with each line in quotes;
- words in a file written as UTF-16, which is only noted as not UTF-8;
- what is inside an archive.

### The review

The review shows the skill's name, description and source, what the check found, the addresses it names as text you can select, never as links, what would change, its files, and the text of `SKILL.md`. Read the text: the agent will.

- **Install** installs it, and it is on. Where the check warns, the button says **Install Anyway**.
- A skill with scripts has the box **Its Scripts May Run**, which is never ticked for you.
- Leave the review, and what waited is thrown away. Nothing of it was in your library.

Where your library already has a skill of that name, the review says so, names the files that differ, and asks **Replace …?** first:

- The new one keeps the old one's switch: a skill that was off stays off.
- The old one's allowance for scripts is never carried over.
- The old one goes to the trash. Where the trash does not take it, it is deleted. Where neither can be done, it stays in the library as `NAME (replaced)`, which is no skill.

## Updates

Tureen looks for an update only when you ask: **Check for Updates** in **More Actions** asks about every skill of the library that came from GitHub, and the button on a skill's page about that one. Nothing is checked as Tureen starts, or on a timer.

The check asks GitHub one question a skill: which commit last changed the skill's folder on its branch. That is compared with the one it was installed from, so a change elsewhere in the repository is no update.

| State | What the skill's page says |
| --- | --- |
| `not checked` | **Not checked for an update yet.** |
| `current` | **No update was found.** |
| `update available` | **An update was found, at ….** |
| `no longer on GitHub` | **It is no longer found on GitHub: the repository, the branch or the folder is not there.** |
| `pinned at v1.0` | **sums is pinned at v1.0. To move it, add it again from its address.** |

- A skill taken at a tag or a commit is pinned, and is not asked about.
- A skill from a zip or a folder has no check: add the new file or folder instead.
- A folder that was taken out of its repository can first show as `update available`. Tureen learns that it is gone when it fetches the update.

**Update…** on the skill's page fetches it again and shows the review, with the update's parts first: from which commit to which, a warning where you changed the skill on this computer, the files that change, and **SKILL.md, Line by Line**. Texts longer than 2,000 lines are not compared line by line. What the check finds that it did not find in the old one is marked **New**. **Update**, or **Update Anyway** where the check warns, then replaces the skill as described above. Its scripts may not run until you allow them again.

## A skill the agent writes

With **Create skills** on, under **Tools** in an Agents tab's side pane, the orchestrator can write a skill for your library with the tool **Create a Skill** (`create_skill`). It is on in a new tab, and in a command's run that names no tools. A session or a saved agent that kept its own list of tools keeps it as it is: switch **Create skills** on there. A sub-agent, a recipe and a chat never have it, and neither has a program that uses [Tureen's MCP server](mcp-server.md) nor an agent such a program [started](mcp-server.md#starting-an-agent), even where it is among the agent's own tools.

| Argument | Needed | What it is |
| --- | --- | --- |
| `name` | Yes | The skill's name |
| `description` | Yes | What the skill does and when to use it |
| `body` | Yes | The instructions. Tureen writes the header |
| `files` | No | Text files beside `SKILL.md`: at most 32, of 256 KiB each and 1 MiB in all |
| `replace` | No | Whether it may replace a skill of that name |

- You are asked every time, whatever your settings and rules say, and the answer covers that one skill. With nobody to ask, it is refused. A run that [plans first](planning.md#plan-first) cannot use it until the plan is approved.
- The card shows the whole skill: every file, what the check found, and what it would replace. **Install** or **Install Anyway** puts it into the library, and **No** does not. **Its scripts may run** is a box you may tick, never ticked for you.
- It can replace only a skill that was made in Tureen, and only with `replace` true. One you imported, or put there by hand, it cannot.
- The new skill is offered from the next run, not the one that wrote it.

## The built-in skills

Tureen has four skills of its own. They are on, have no scripts, and can be switched off but not removed.

| Skill | What it is for |
| --- | --- |
| `tureen-diagrams` | Drawing [diagrams](diagrams.md) in a plan, a reply or a project's files, or [under a name](diagrams.md#named-diagrams), and mending one that is faulty |
| `tureen-skill-author` | Writing a skill that Tureen reads without a warning and an agent finds |
| `tureen-sub-agents` | Giving parts of a task to sub-agents, and when not to |
| `tureen-tools` | Using Tureen's tools for asking other models, searching, working on a [project's plans](projects.md#the-projects-plans) and passing results on |

## The command line

`tureen skills` does what the Skill Manager does. The [command line's page](command-line.md#skills) has every option.

| Command | What it does | Example |
| --- | --- | --- |
| `list` | Lists the skills, by place | `tureen skills list --folder ~/projects/site` |
| `show` | Shows one whole | `tureen skills show sums --place agents` |
| `on` | Switches one on | `tureen skills on sums --place agents` |
| `off` | Switches one off | `tureen skills off sums` |
| `add` | Adds one from a file, a folder or GitHub, after its review | `tureen skills add owner/repo --skill sums` |
| `update` | Fetches one again from GitHub, after its review | `tureen skills update sums` |
| `remove` | Moves one of the library to the trash | `tureen skills remove sums` |
| `check` | Looks for updates | `tureen skills check` |
| `search` | Searches SkillsMP | `tureen skills search tax forms --sort recent` |

- `--yes` answers yes for you, but `add` and `update` stop at a skill the check warns of. `add` also stops at one that would replace yours, and `update` at one you changed on this computer, unless you give `--replace` too.
- No command lets a skill's scripts run.
- A command that an agent's run started may only use `list` and `show`.

| Status | When |
| --- | --- |
| 0 | It was done |
| 1 | You answered no |
| 2 | There was nobody to ask, the command was wrong, or no skill has that name |
| 3 | Tureen refused, `--yes` stopped, or a skill could not be installed |

## The settings

| Setting | What it does | At first | Where to set it |
| --- | --- | --- | --- |
| `skills.folders` | **Further folders of skills**: where else to look | None | The Skill Manager, under **Further Folders** |
| `skills.list_share` | **Skill list share of the context (%)**: the most the list of skills may take, from 1 to 10 | 2 | Preferences, or an Agents tab for its session, under **Skill and Instruction Limits** (see [Limits](agents.md#limits)) |

Whether each skill is on is no setting. It is kept with the skill's name in Tureen's database.

## What is kept where

| What | Where |
| --- | --- |
| The skills you add | The library, `~/.local/share/tureen/skills`, a folder for each |
| Whether a skill is on, whether its scripts may run, where it came from, what the check found and the state of its update | The table `skills` of Tureen's [database](data-and-upgrades.md) |
| What a session, a folder and a saved agent choose | With that session, folder and saved agent |
| The SkillsMP token | The keyring, and nowhere else |
| What waits for review | `skill-imports`, a folder beside the database, emptied as Tureen's background service starts |

- A [settings file](settings-file.md) holds the two settings above. It holds no skill, no token, no switch, and nothing of what a folder chose.
- An exported session holds what was in it, so the text of a skill the agent loaded is there as that call's result. It holds none of the skill's other files unless the agent read them, and never the token.
- To move your skills to another computer, copy the library's folders, then switch the skills on there.

## In the Flatpak

- The Flatpak may read `~/.agents/skills`, `~/.claude/skills` and `~/.codex/skills`, and change none of them. It does not see `/etc/codex/skills`.
- Its library is `~/.var/app/io.github.jackrabbithanna.Tureen/data/tureen/skills`.
- A further folder needs a [filesystem permission](os-agent.md#a-folder-by-filesystem-permission), which you give in a terminal: `flatpak override --user --filesystem=FOLDER io.github.jackrabbithanna.Tureen`. Then start Tureen again.
- The trash and **Open Folder** go through the desktop's portals. Where the trash's does not take a skill, Tureen asks whether to delete it.
- In the Flatpak's own sandbox a command is shown ten folders at most, the run's own among them, so the scripts of a skill loaded late may not be there. The agent is told so.
- Nothing needs `git`: skills are fetched over HTTPS.

## What Tureen does not do

- It does not look for updates by itself, at start or later.
- It does not fetch from a private repository, nor from any place but GitHub.
- It does not run a file of a skill as it installs or updates one.
- It does not judge whether a skill is safe. The check is a help to your own reading, not in place of it.
