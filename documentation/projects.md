# Projects

A *project* keeps together what belongs to one piece of work: its sessions, its folders, what a new session begins with, its collections, its notes and its approval rules. **Projects** is the first section in the header. Tureen makes no project by itself, and with none everything works without them.

## What a project is

| A project has | What it does |
| --- | --- |
| **A name and a description** | The name is one no other project has, whatever its case. The description is for you: no model is sent it (see [Privacy](#privacy)) |
| **Folders** | A main folder and further ones, or none. A new agent begins with them |
| **Defaults** | The agent, and the models for chats, decisions and images, that a new session begins with |
| **Instructions** | What every new chat and agent of the project is told |
| **Collections** | Collections of the [knowledge library](knowledge.md), offered first in its chats and named to its agents. A collection can be in several projects |
| **Notes** | What its agents keep for later sessions of the project |
| **Approval rules** | What its runs may do without asking, or may never do |
| **Plans** | What is to be done in the project: each a document, tasks, or both, which you and its agents write and agents work by (see [The project's plans](#the-projects-plans)) |
| **Diagrams** | Named diagrams its agents draw for its plans (see [Diagrams of a project](diagrams.md#diagrams-of-a-project)). An agent [asks once per run](agents.md#approvals) before it draws new ones, and once for each that was there before |
| **Sessions** | Chats, comparisons, model conversations, decisions, images, and agents' and recipes' sessions. A session is in one project or in none |

A [quick ask](desktop.md#quick-ask) and what a [program outside Tureen](mcp-server.md) does are in no project.

What a project is not:

- **It grants nothing.** A folder of a project is asked about like any other, and is used only once you [grant it](os-agent.md#granting-a-folder). What an agent may do without asking comes from your settings, the folder's trust level and the rules you made.
- **It is no wall between projects.** An agent of one project can search every collection, read any folder you chose for it, and read whatever else its tools may reach, what belongs to other projects among it. To keep two clients' work apart, a project is not enough.

A folder's own `AGENTS.md` and skills, which other pages call the project's, belong to that folder and not to a project here: see [The project's instructions file](os-agent.md#the-projects-instructions-file) and [A project's skills](skills.md#a-projects-skills).

## Making and changing a project

**New Project**, the **+** over the list, asks for a name, and, if you like, a **Description**, a **Main Folder** and **Further Folders**. A name is one line of at most 100 characters, a description has at most 2,000 characters, and a project at most 32 further folders. A folder you choose that is not granted yet can be granted there, or left as it is. **Edit…** on the project's page opens the same dialog.

**From Folders You Used…**, on the empty page and in the menu over the list, makes projects of the folders your agents already work in. It lists the working folders of the agents' sessions that are in no project, the 200 used last, each with how many sessions it has and a name you can change. Nothing is ticked to begin with. **Make Projects** makes a project of each folder you tick and moves those sessions into it. A session that is in a project stays where it is.

The list has the project used last first, and says how many of its sessions wait for you, or else how many work. **Search projects** finds one by its name.

### Archiving

**Archive**, in the page's menu, puts a finished project under **Archived**. You can archive one at any time, also while a run works in it: the run goes on.

- No new session is started in it, no session is moved into it, and it has no group in the sidebars.
- Its sessions stay, and you can go on with them. They are on its page, and a search finds them.
- It keeps its notes and its approval rules, and its sessions still go by them.

**Unarchive** makes it active again.

### Deleting

**Delete…** says what goes and what stays, with how many of each, before anything is deleted:

- **Deleted with it:** its notes, its approval rules, its plans and its diagrams, for good, and its description, defaults and instructions. None of them comes to hold everywhere.
- **Kept:** its sessions and drafts, which are then in no project; its collections, which stay in the library; and everything in its folders. A session keeps the settings and the instructions it took from the project. A draft not sent yet loses the project's instructions, which its tab says when you open it, and keeps the rest; a chat's **System prompt** that you changed is yours and stays.

A project made later under the same name begins with nothing of the old one.

**A project that cannot be deleted yet.** While a run that began in the project is not finished, one that is queued, works, waits for you or is paused, the project is not deleted, wherever that run's session is now. **Project Not Deleted** lists those runs, each with **Open**, and offers **Archive Instead**.

## The project's page

The page of the project you choose says where the work stands. At the top are its name, **New**, **Edit…** and a menu, then the description and the folders. **New** starts a chat, a decision, an image or an agent in the project. A folder that is **Not granted** has **Grant…** beside it, and one that is gone says **Not there any more**.

Under them are these parts, in this order. A part with nothing to show is left out, but for **Plans**, which is there in every project that is not archived.

| Part | What it shows |
| --- | --- |
| **Repository** | The branch the main folder is on, and how many files are not committed |
| **Defaults** | The agent and the models a new session begins with, each with **Clear**, and the instructions, with **Edit…** |
| **Needs attention** | The sessions that wait for you, then those whose run failed and is not read yet |
| **In progress** | The sessions that work, are queued or are paused |
| **Plans** | The project's plans, how far each is and who works on it, and the plans its sessions have of their own, with **New Plan…** |
| **Diagrams** | The project's [named diagrams](diagrams.md#diagrams-of-a-project), each with its newest version, how many plans show it, **Open**, and **Remove…** in its menu |
| **Recent Sessions** | The other sessions, the pinned ones first and then the newest, ten at a time |
| **Knowledge** | The project's collections, each with **Use in Chat** and **Remove**, which takes it out of the project and not out of the library. **Add Collection…** is here and in the menu |
| **Approval Rules** | How many rules the project has, how many of them allow and how many refuse, and **Add Never…** |
| **Spending** | What the project's runs cost |

The page follows by itself as sessions, runs, plans, diagrams, folders and collections change. The repository does not.

- **Repository** is there when the main folder is a git repository. Open the row for the names of the files that are not committed, at most 50. Tureen looks as you open the page, when the main folder changes and after you grant a folder on the page, not on its own while you stay. **Refresh** looks again. It looks with the agents' git tool, so it refuses what that tool refuses, such as a folder that is not granted, and says why. If you leave the page while it looks, it stops looking.

A session that a command made is among the sessions: see [From a terminal](#from-a-terminal).

### Plans on the page

**Plans** lists the project's plans that are not finished, the one changed last first. Under its name each says:

- **Where its document stands:** **v5 Approved** where you approved the newest version, **v5 Draft · v4 Approved** where there is a newer one than the approved, **v2 Draft** where none is approved, and nothing where it has no document.
- **How many tasks are done,** such as **4 of 12 done**.
- **Who works on it now,** such as **2 agents working** and **1 waiting for you**.

**Open** shows the plan in [its window](#the-window-of-a-project-plan). Open the row itself for what is going on: a bar for how far the plan is, and at most five tasks that are not done. Those an agent has come first, then those that were begun and that no agent has now, then the next ones. Each says how it stands, in the words the plan's window has, and its session, with **Show**. Where the agents at work do not all use the newest version, it says which one this agent uses. An agent at work with none of these tasks, such as one that reviews one that is done, has a line of its own. **and 3 more** opens the window, where you change the tasks.

**Start Agent…**, beside each of these tasks that is free, opens a new agent's tab on it: see [Starting an agent from a plan](#starting-an-agent-from-a-plan).

The first time you come to a project's page in a window, the first plan with an agent at work is open. After that no plan opens by itself: what you open and fold stays so until you close the window.

- **New Plan…** asks for a name and opens the plan's window, empty. An archived project takes no new plan.
- **Finished** opens to the plans you marked as finished, each with **Open**.
- **In Sessions** opens to the plans that agents wrote for one session and that have a step left. It looks at the project's 20 agent sessions last active, and says how many steps of each plan are done. Click one to open the session at its plan.

### Making a session's plan the project's

**Make Project Plan** copies a session's own plan to the project, so that other sessions can work on it. It is beside each plan under **In Sessions**, and, in an agent's tab of a project, in the [**Plan** panel](planning.md#the-plan-panel) and in [the plan window](planning.md#the-plan-window). It asks for a name, and says what is copied: the newest version of the plan document, the steps, as tasks with their status, and the session's named diagrams that the document shows. All of it is copied, or nothing. Then the new plan's window opens.

- **Where the project has a diagram of the same name,** you are asked what the plan is to show: **Use the Project’s**, or **Another Name**, by which the session's diagram is copied and the plan's text then calls it.
- **From its next run on, the session works on the project's plan.** Where **Project Plans** is on, that run is told once that the plan began as the session's own. A run that is at work as you copy goes on as it began.
- **The session's own plan stays as it is.** Neither follows the other's later changes.

### What Spending counts

**Spending** says what the project's runs cost in the last 30 days and in all, in US dollars, as their hosts reported it. Each run counts for the project it began in, also after its session is moved to another project. What an agent's sub-agents and tools cost counts in its run. A run counts once it has ended.

- **A cost that is not known** is said beside the sum, never counted as nothing. That is every chat, comparison and model conversation, whose cost Tureen does not keep, every run on a host that reports no cost, one on your own computer among them, and a run that was stopped, failed or was cut off before its host said what it cost.
- **A run that asked no model** cost nothing: one that was refused or stopped before its host was asked.
- **A run on a ChatGPT plan** has no price, and is counted on a line of its own.
- **A session you delete** takes its cost with it, and so does one removed from the [activity](command-line.md#the-activity).

## Sessions in a project

### The project's button in a tab

Every tab says which project it is in, on a button with the project's name, or a symbol alone where it is in none (**No project**). Its menu has **Move to Project…** and, in a project, **Open Project**, which shows the project's page, **New Session in Project** and **Remove from Project**.

### In the sidebars

In the sidebars of Chats, Decisions, Images and Agents, each project has a group of its own under **Drafts** and **Pinned**, headed by its name. The categories below them then hold the sessions that are in no project.

- **Which projects:** the five used last in that section, pinned sessions aside, the one used last first, and every other one with a session there that waits for you. The others are under **Projects** in the header, and so is an archived project, which has no group.
- **Its heading** folds the group when you click it, or press Enter on it, and opens it again. Tureen keeps what you folded, for each section by itself, also when you close it. Folded, the heading says how many of its sessions wait for you; open, it does so while one of them is not among the rows under it.
- **+** on the heading starts a new session of that section in the project; in Chats, a new chat.
- **Show more** lists up to 50 of its sessions, and 50 more each time, until all are there; **Show less** then returns to five.
- **A pinned session** stays in **Pinned**, with its project's name under its title.
- **A search** finds the sessions of every project, whether its group is shown, folded or neither: see [Search](chats.md#search).

### Moving a session

**Move to Project…** is in the menu of a session's row, in the menu a right click on a draft opens, and in the tab's button. It offers the active projects, **No Project** and **New Project…**. A single response is kept in no project.

Most moves are made at once, with **Undo** for a moment. There is no **Undo** for a move out of an archived project, which takes nothing back. Where a move changes what the session's next runs use, Tureen asks first, and says each of these only where it is true:

| What the question says | When |
| --- | --- |
| **This session keeps its folders, model, tools and instructions.** | An agent's session |
| **Its next runs use the collections of …**, or **no longer use** them | An agent's session that may search collections, where the project has some |
| **Its next runs are sent the notes of …**, or **are no longer sent** them | An agent's session with **Memory** on, where the project has some |
| **Its next runs go by the approval rules of …**, or **no longer go by** them | A chat or an agent's session, where the project has some |
| **Its next runs are told of the plans of …**, or **are no longer told of** them | An agent's session with **Project Plans** on, where the project has plans that are not finished |
| **The plan … is no longer sent.** What was said and read of it stays in the conversation, and a new session leaves that behind | An agent's session that works on a plan of the project it leaves and was given it in a run, with **Project Plans** on. While a run is at work it says **From its next run on** |
| **It works on the project plan … now, and will work on none.** | The same with **Project Plans** off, and where no run was given the plan yet |
| **The run under way goes on with what it began with.** | While a run of the session is not finished |

A decision or an image moves with no question, since none of this reaches it.

**What a session keeps** from the project it began in is what it copied: its folders, its agent and model, and the instructions. A move changes none of them, and neither does a later change of the project. **What follows the project** a session is in is asked for as each run begins: the notes, and the names of the collections and of the plans. The approval rules are asked for at each call, for the project the run began in.

## What a project gives a new session

A session made in a project, with **New** on its page, **New Session in Project** or the **+** of its group in the sidebar, begins with what the project gives. It copies it: a later change of the project reaches new sessions alone.

| New session | What it takes |
| --- | --- |
| **Agent** | The folders, the agent with its settings, and the instructions. Its runs are also sent the project's notes and the names of its collections and of its unfinished plans |
| **Chat** | The model for chats, and the instructions as its **System prompt**, yours to change from there |
| **Decision**, **Image** | The model for decisions, or for images |
| **Comparison**, **model conversation** | Nothing |
| **Recipe** | Nothing as it begins. Its runs are told the names of the collections, where they may search them |

For an agent:

- **The folders:** the main one is the working folder, the others are further folders. One that is not granted is chosen all the same, **Run** stays off, and the line under the task says so, with **Grant…**, which asks you as **Choose Folder…** does. One that is not there any more is said to be gone.
- **No folder in the project:** **Files and Commands** is off, so that **Run** works at once. If you choose a folder later, the switches stay as they are, and the line under the task says where to switch them on.
- **The agent** is a built-in or a [saved one](agents.md#saved-agents), with the settings that were different when it was kept: the model, the tools, the skills, the limits and the rest.

**Whose setting wins.** What you choose in the tab comes before the project's default, and the project's default before your own settings in Preferences. There is one exception:

**A project's agent never has a new session ask you less than your own settings do.** Of what it says about asking first, **Plan first** and when each kind of tool asks, a stricter value is taken and a looser one is left out, and so is another model for **Compact** than your own. A line in the tab names what was left out. The saved agent itself is not changed, and chosen by hand in a tab it gives all its settings, as anywhere.

A step of a run opened in a tab of its own takes what the step gives it, not the project's defaults.

### Setting the defaults

Set up a tab in the project as you want it and choose **Save as Project Defaults**: under **More Actions** in an agent or a chat, and in the menu of the project's button in a decision or an image. Where the project has one already, Tureen names it and asks first.

- **An agent's tab** keeps the agent with its settings, not the folders, the task or the instructions of the project, and nothing about what is asked first. Where **Files and Commands** is off only because the project has no folder, the file tools are kept as switched on.
- **A chat, a decision or an image** keeps the tab's model for its kind.

The project's page lists what is kept under **Defaults**, with **Clear** for each.

### A tab moved in or out before it has begun

A tab moved into a project before its first message or run takes what a new one would, if you changed no setting in it. If you did, Tureen asks **Use the settings of “…”?** and names what would be replaced: **Keep My Settings** or **Use the Project’s**. What you wrote and attached stays either way, and so does the move. **Use the Project’s** leaves the tools' switches as they are where the project names none.

A tab that leaves a project before its first run gives back that project's instructions, which the message at the bottom says; **Undo** puts them back. A chat does so where you did not change them. The other settings stay. A closed draft moved from its row in the sidebar gives back the instructions of the project it leaves in the same way, with the same message and **Undo**, and takes nothing from the project it is moved to, also when you open it later. A draft from an earlier version that still has the instructions of a project it is not in loses them when you open it, and its tab says so. A session that has had a run keeps its settings and its copy of the project's instructions.

### A default that is gone or leads elsewhere

- **The agent was deleted:** the tab has the built-in one, with what the project keeps beside it where that still fits.
- **The model or its host is not there any more:** the tab has the model any new one would. The model of a role that is not there is left out, and the role has the one set in Preferences.
- **The host has another type or address** than when the default was saved: a line says what it was and what it is. A host that was only renamed is nothing new.

A line names what is gone and what is used, until you choose a model yourself or send the first message. A tab you moved into the project with an agent or a model of your own choice keeps it, and the line says so. Tureen asks the hosts for up to 4 seconds whether they have an agent's models, while **Run** waits; a host that has not answered by then is taken to have them. A host you are to be [asked about first](#asked-before-anything-is-sent) is asked nothing: the tab has the project's model as it was kept, says that its host is not what it was, and asks you at **Send** or **Run**.

### Asked before anything is sent

Where the model to be used is not on your computer or network and the project's was, or its host is marked as paid and was not, Tureen asks **Use This Model?** as you press **Send** or **Run**. So it does where the project's model was far or paid already, and its host now has another address or type. A host that was only renamed is not asked about. It names the model, its host and its address, what it stands in place of, and what changed. For an agent one question names all of them: its own model, the model of each role, which its tools and sub-agents may use, and the one **Model for Compact** names, which may write its summary.

- **Cancel** sends nothing. What you wrote and attached stays as it is.
- **Yes** sends it. This session does not ask again for that model on that host, unless the host gets another type or address, or is marked as paid later.
- **Use This from Now On** is Yes, and also makes it the project's default, so that its new sessions are not asked about it. A model of the project that the question did not name stays as it was kept, and is asked about when it is used. If the host changes again while the question is open, the default is not changed, and Tureen says so.

**When Tureen looks again.** At every message, in a session with a project or without: a later one is compared with the host as it was when the last one was sent, and so are **Compact** and **Count Exactly**, which send the session's words too. The question then says that it is not what it was when the last message was sent. For an agent, also as each stretch of its run begins, such as when its turn in the queue comes, and as a tool or a sub-agent uses a model of its own. If a host has changed by then, it is sent nothing, and the run or the call fails and says so. Where a run waits for your answer, Tureen looks as you give it, also where you refuse a tool, but not where the answer ends the run with nothing sent: if a host has changed, **Use This Model?** comes first, and with **Cancel** the run waits on as it did (see [Approvals](agents.md#approvals)). A host changed in the middle of a stretch is noticed when the next one begins: until then the agent goes on at the address it began with. A message of any kind that waits its turn, a comparison's and a model conversation's among them, is not sent to a host that changed meanwhile either, also after Tureen was restarted: the session says so, and its next message asks.

**What is not asked about:**

- A model you chose in the tab yourself, as its host was when you chose it, also where that is not near or is paid. If the host has moved away or was marked as paid since, as it may while a draft waits, Tureen asks. This holds for each model of a comparison and of a model conversation too.
- A model an agent names itself in a call, and a tab opened from an agent's step with **Open as Chat**, **Open as Decision** or **Open as Image**.
- A project's default in a comparison, a model conversation or a recipe, which take no model from a project. They are compared with your own choice and with their last message.
- [Quick ask](desktop.md#quick-ask), which keeps no session to compare with.

What **Paid hosts** in Preferences asks comes after this question and is not changed by it.

## Instructions, notes and collections

An agent's request begins with what it is told, in a fixed order. What comes from the project stands after [Your instructions](agents.md#your-instructions) and before the skills and the agent's own instructions:

1. **The project's instructions,** at most 8 KiB, written with **Edit…** under **Defaults** on its page. The agent and its sub-agents are sent them. The tab shows them under **Project Instructions** in the **Instructions** panel, to read.
2. **The notes:** those of the working folder, then the project's under its name, then those of each further folder, then those for everywhere, 4 KiB in all. So a folder with many notes may leave no room for the project's.
3. **The names of the project's collections,** where **Search Collection** is on. They take at most 1 KiB: of more, the agent is told how many there are, and **List Models**, where it is on, lists them all, the project's first.
4. **The names of the project's plans** that are not finished, where **Project Plans** is on: of each its number, its name, and whether you approved a version of its document. They take at most 1 KiB: of more, the agent is told how many there are, and can list them all. They are those of the moment the run began. A sub-agent is told them too, where it has **Read Project Plans**. With **Project Plans** off in the [Plan panel](planning.md#the-plan-panel), none are sent.

An agent whose session works on a plan is given that too: see [What the agent is given of it](#what-the-agent-is-given-of-it).

[**What Is Sent**](agents.md#what-is-sent), at the end of the **Instructions** panel, shows each of these parts with its words and its size, and the plan after them, as the last request had them and as the next one would.

**Keeping a note for the project.** In a session of a project, an agent can save a note for it with **Save Note** (`remember`), which asks you every time, and find all of them with **Find Notes** (`recall`). With no working folder, a new note is for the project unless the agent says otherwise. You read and change them under **Memory** in the side pane or in Preferences. A project takes 200 notes, and an archived one no new note from you. The rest is under [Memory](agents.md#memory).

**Collections in a chat.** In a chat or a comparison of a project that has collections, **Choose sources…** lists them under **Project Collections**, and the rest of the library under **Other Collections**. The project switches none of them on: **Use Knowledge** is off until you switch it on, and any collection can be chosen. The lists follow when the chat is moved or the project's collections change, and what you chose stays chosen. **Use in Chat**, on a collection's row on the project's page, starts a new chat of the project that answers from that collection alone.

## The project's plans

A plan of a project says what is to be done in it: in a document, as tasks, or both. You write it and so do the project's agents, several of them can work on it at once, and it stays when a session is deleted. How that differs from the plan an agent keeps for its own session, and when to use which, is under [A session's plan and a project's](planning.md#a-sessions-plan-and-a-projects). [Planning something large](#planning-something-large) goes through one way to work with it.

### What an agent can do with the plans

The switch is **Project Plans**, under **Plan** in the side pane of a tab in the project. It is on in a new agent's tab. It is off with **Small Model**, and in a saved agent or a session that keeps a list of its tools from before Tureen had it.

| Who | What they can do |
| --- | --- |
| **An agent of the project** | Read every plan, finished ones too. Make a plan, and change the document of one. Add, reword, order and take out tasks. Take a task that is free, mark it and give its result. Draw the project's [diagrams](diagrams.md#diagrams-of-a-project) |
| **One that does a task** | The same. It is told to do that task and to take no other |
| **One that [reviews a task](#reviewing-a-task)** | Read, and add tasks for what it finds. It marks none and changes no document |
| **A sub-agent** | Read |
| **A chat** | Read, where you switch on **Read Project Plans** under [**Tools**](chats.md#the-composer) |
| **A recipe's run, and an agent a program outside Tureen starts** | Nothing |

- **You are asked** before an agent changes a plan, by the setting **Project plans**: see [Three approvals](planning.md#three-approvals).
- **It is yours alone** to rename, finish, reopen or delete a plan, to approve a version, to mark a section **For Every Agent**, and to choose what a session works on.
- **Two agents can change one document.** Where each changes a section or a passage of its own, both changes stay. An agent that would replace a text it has not read as it is now is refused, and is told to read it first.

### The plan a session works on

An agent's tab in a project has two choices at the top of its [**Plan** panel](planning.md#the-plan-panel). You alone make them, an agent cannot. They can be changed between runs, not while a run is sent, at work or waits for you. Before the first run they are kept with the draft.

- **Open**, over the two, shows the plan in [its window](#the-window-of-a-project-plan), also while a run is at work.
- **Works On** is the plan: one of those of the project that are not finished, **None**, or **New Plan…**, which asks for a name and makes an empty one. Under it stands how many of its tasks are done. Where the session is there to do one task, or to [review it](#reviewing-a-task), that is named with its words, here and [over the message](#starting-an-agent-from-a-plan), and **Take Off** leaves the session at work on the plan as a whole. A task that is done meanwhile is said to be, and the next run then works on the plan. Where the task was taken out of the plan, the panel says that no run would begin until you take it off.
- **Is Sent** is how much of it:

  | | What is sent |
  | --- | --- |
  | **Automatic** | What the run is for decides: see [below](#what-the-agent-is-given-of-it) |
  | **Whole** | The whole document wherever there is room for it, also for one task. Where there is not, the panel says so, and the run is sent what **Automatic** would send |
  | **Sections** | Never the whole document: how it begins, the list of its sections, and those the work needs |

Beside **Is Sent** stands about how many tokens the next run would be sent of the plan, by the model chosen and the conversation as it is, for an empty message. Under it the panel says where there is little room and the plan is given in short, or where there is none and no run would begin, each time with what takes the room; where the conversation is compacted first to make room for it, and the tokens are then those of the plan after that; which sections that hold for every agent are given, and which are only named, for the agent to read itself. No host is asked for this, so for a model whose context is not known yet, the panel says that, and that the plan is given in short. With **Project Plans** off it says that this agent is not told of the plan; the choice stays.

A plan that is deleted is no longer worked on, and a tab moved to another project works on none of it. Moved back, it works on none until you choose the plan again under **Works On**.

### What the agent is given of it

Where **Project Plans** is on, the agent is given the plan as each run begins, right after your message. With **Automatic**, how much depends on what the run is for, and on the room in the model's context:

- **On the plan as a whole:** the document where it is short, else how it begins and the list of its sections; the sections that hold for every agent; the next tasks that are free; and what other sessions are at work on.
- **To do one task, or to review one:** the task, its section, the sections that hold for every agent, the list of the others, and for a review the task's result.
- **Where there is little room,** the agent is told the least it needs, and how to read the rest. A section that holds for every agent and has no room is named, as one to read before it begins. Where a long conversation takes the room, it is compacted first with [Autocompact](agents.md#compact) on, and also with it off where there would be no room at all.
- **Where there is no room even for that,** no request is sent: the run ends, or after a compact goes no further, and says how many tokens the instructions, the tools, the conversation, your message and the reply take. Fewer tools or a model with a larger context helps, and so does the agent **Small Model**, once you switch **Project Plans** on in its tab.

**It is the plan as it was when the run began,** and it stays in the conversation.

- **A run at work** is told of one kind of change: where you, or another session, reword a task it does or reviews, give it another section, mark it, take it out of the plan or bring it back, or change its section. The agent is told so once, with its next request, before it goes on. Every other change it finds with **Read Project Plans**.
- **A later run on the same plan** is given only what is new: how the tasks stand, and the sections it has not been given or that changed since. Where the earlier ones take too much room, as with a smaller model, or were taken out by a [compact](agents.md#compact), it is given the plan anew, as it is then.
- **Once the session works on another plan,** or on none, or is moved to another project, what its runs were given of the plan before is sent no more. What was said of it, and what the agent read of it by itself, stays in the conversation.

A sub-agent is not given the plan. It can read it, or its agent tells it what it needs.

### The window of a project plan

A plan of a project opens in a window of its own, beside the main window and with no session open. Press **Open** beside it on [the project's page](#plans-on-the-page), **Open** over **Works On** in the **Plan** panel, **Open** on the timeline's line of an agent's change of the plan, or a link to it in another plan. Each plan has one window. It stays when you close the tab you opened it from, and closes when the plan or its project is deleted.

It shows the document as [the plan window](planning.md#the-plan-window) of a session does, with the same **Contents**, **Version**, **Compare with**, **Restore This Version**, **Copy** and **Save as Markdown…**. A version can be restored at any time, also while a run works on the plan and when the plan is finished. It takes your [comments](#comments-on-a-project-plan) too. A plan with no document shows its [tasks](#the-tasks-in-the-plans-window) in place of it, with **Write a Document** and **Start Agent…** above them.

- **At the top** always stands which version is shown, which one is the newest and which is approved, and how many agents work on the plan and wait for you.
- **Who wrote it** stands under that: an agent, with its session and **Show**; you; or a session's plan that became this one. Of an agent's version that was not shown to you on a card first, it says **This version was not shown to you before it was kept.** That happens where an earlier yes of yours covered it, or where **Project plans** is at **Allow Without Asking**.
- **Approve Document Version** says that the version shown is right, and lets no agent do anything (see [Three approvals](planning.md#three-approvals)). The line beside it says which version is the newest. A plan has one approved version: approving another takes its place.
- **Take Approval Back** stands beside the approved version, with what changed in the tasks since, such as **Since then: 2 tasks added, 1 reworded.** **See** names those tasks, each as it is now, since a task keeps no older words. Marking a task or giving it a result is no such change.
- **Diagrams** are approved with the version, each as you see it. Where an agent drew one again just before you pressed the button, nothing is approved: the window shows the new one and says so. To approve the same version with a diagram drawn later, take the approval back first.

**Links.** A link to a heading of the document goes there. One to another plan of the project opens its window, at the heading if the link names one. Where that plan was deleted, the words stay and say **(deleted plan)**. A link to a file stays words: Tureen opens no file because a document says so. In the column, **Linked Plans** lists the plans that the newest version leads to, and those that link here.

**Writing it yourself.** **Edit**, over the document, opens the version shown as Markdown text, also in a finished plan. Where that is not the newest version, the editor says so. Tab leaves the text, and Ctrl+Z takes a change back.

- **Save**, or Ctrl+S, writes the next version, by you. An agent at work on the plan learns of it [as of any other change](#what-the-agent-is-given-of-it). Where the text is the same as the newest version, nothing is written. A plan may have 256 KiB: as your text gets near that, the editor says how long it is, and a longer one cannot be saved until you shorten it.
- **Preview** shows the text drawn, with its diagrams, at the heading you were at. Over it stands which diagrams cannot be drawn or have a name that no diagram of the project has. Press one to go to it in the text.
- **Link to a Plan…**, or Ctrl+K, puts in a link. Choose one of the project's plans and, if you want, one of its headings. The words you selected become the link; with none selected, it has the plan's name.
- **Somebody else writes a version meanwhile:** the editor says which and by whom. **Compare** shows your text beside it. **Save All the Same** then stands in place of **Save**, and Ctrl+S does not press it. Both versions are kept.
- **What you have not saved is kept** with the plan as you write, also when you close the window or quit Tureen. Under the document stands that it is there, with **Edit** to go on and **Discard…**. Under **Version** it is **Your text, not saved**, so you can look at another version, restore one or approve one, and come back to it. Only a text of more than 512 KiB is not kept, and closing the window then asks first.
- **The same text in two windows:** where another window wrote on it since, nothing is overwritten, and what you write here is not kept until you choose. **Keep This Text** deletes the other one. **Use the Other Text** puts it in place of yours, which Ctrl+Z brings back.
- **Quitting Tureen asks nothing** about a text that is not kept. One of more than 512 KiB is lost then, and so is one for which you have not chosen between the two windows.
- **Cancel**, or Escape, closes the editor. If you changed something, it asks whether to **Keep for Later** or **Discard**.

After you save or restore a version, the window names the tasks whose section the document no longer has, each with **Open**.

**For Every Agent** is in the menu at a heading under **Contents**. It marks the section, and every agent that works on the plan is sent it, also one that does a single task. Mark what holds for all work, such as shared rules. Choose it again to take the mark back. Under the contents stands about how many tokens the marked sections take together; one inside another counts once. Where that is more than a quarter of what an agent is told of a plan at once, by the model the project begins with, the window says that some are only named to the agent as required reading. A marked section that the newest version no longer has is listed there too, with **Remove**. The menu is offered while the newest version is shown.

**Sessions**, in the column, lists who works on the plan: each session's title, its state, what it is there for, such as **does task 5** or **reviews task 5**, and **Show**. Those with no run at work are under a line that opens. Where the agents at work do not all use the newest version, each says which it uses, such as **Using v4**.

**Start Agent…**, over the document, opens a new agent's tab on the plan: see [Starting an agent from a plan](#starting-an-agent-from-a-plan).

**The menu** at the top has:

- **Rename…**.
- **Mark as Finished**, or **Reopen**. Agents take no more tasks of a finished plan, add none and write no version of it. Where runs work on it, a question names them first. Those at work may still mark the tasks they hold. Of those in the queue, the ones that are to do a task do not begin; any other begins, but takes no task, adds none and writes no version.
- **Delete…**, which deletes the document with every version, the tasks and their results, for good. The project's diagrams stay. It asks first, names the plans that link to this one, and says where a text you have not saved, or comments no agent has read, go with it. A plan that a run works on is not deleted: the window names the sessions, with **Show**, and offers **Mark as Finished** in its place.

### The tasks in the plan's window

**Tasks** stand in the column beside the document, and take the whole window in a plan that has no document. Over them is how many are done. You can change them at any time, also while an agent works, and in a finished plan; nothing is asked first.

- **Tick** a task to mark it done, and again to open it. Only an agent's run puts a task in progress.
- **Add Task…** puts a new one last, and its field stays open for the next one. Ctrl+Enter saves, Escape gives the text up.
- **Alt+Up** and **Alt+Down** move the task whose row has the focus, as **Move Up** and **Move Down** in the opened task do.
- **Open a task** for the rest: **Reword…**; its **Section**, one of the headings of the newest version, with **Go To**; its **Result**, which you can write or change; **Take Out**. Tasks taken out are under **Taken Out**, each with **Bring Back**.
- **Start Agent…** in an opened task that is free or interrupted opens a new agent's tab to do it. **Start a Review Agent…**, in one that an agent holds or that is done, opens one that [looks at what was done](#reviewing-a-task).

Beside a task stands its state, the session and, where it matters, the version the agent uses:

| | |
| --- | --- |
| **Queued** | The run that holds it has not begun |
| **Working** | The run that holds it is at work |
| **Waiting for you** | The run that holds it asks you something |
| **Paused** | You paused the run that holds it |
| **Interrupted** | An agent began it, and no run holds it now. Beside that stands whether its run failed, was stopped, or ended without marking it. The next run of its session on this plan has it again, unless another agent took it |
| **Done** | It is marked done |

A task with none of these is still to do, and free.

- **You change a task that an agent works on:** you mark it or open it again, reword it, give it another section, take it out or bring it back. The agent is told with its next request, and the window says so, with **Stop Agent** while that run holds the task. What the agent does at that moment goes on.
- **Its run waited in the queue:** where you reworded the task or gave it another section meanwhile, the run shows you both texts before any model is asked: **Go On with the New Words**, or **Stop**. Where the task was marked done or taken out, the run ends and says so.
- **Its run waits for your yes to a call that changes something:** if you changed the task meanwhile, your yes brings up **Run It All the Same?** first, with what became of the task. **Do Not Run** tells the agent so, with the task as it is now.
- **Somebody else changed it first,** another window or an agent: your change is not made. The window says what is there now and who did it. A text you wrote stays in its field, and the button **Save All the Same** puts it in place of the other. Ctrl+Enter does not.
- **Done by version 5** in an opened task is the version of the document it was done by. Where its section has changed since, the task says so, and **Compare** shows the section then and now. It also says where the agent was given only a part of the section, or none of it.
- **Closing the window** while a field holds a text that is not saved asks first, with **Close Without Saving**. Nothing is asked when you quit Tureen, or when the plan is deleted elsewhere.

### Comments on a project plan

You comment on the document as in [a session's plan window](planning.md#comments): on words you select or on a diagram, with **Comment**, or with **Comment on the Whole Plan**. Any version takes comments. While you [write the document yourself](#the-window-of-a-project-plan) you can add none; those there are stay listed, and can be changed, removed and sent.

Comments are kept with the plan until an agent has read them or you remove them, also when you close the window or quit Tureen. No agent is told of them before you send them. A plan may have 200 of them, each of at most 4,000 characters.

**Send Comments** sends all of them as one message to one agent at work on the plan. What stands there says to whom:

| At work on the plan | What you see |
| --- | --- |
| One agent that takes a message | The button, and under it the agent's session and what it does, such as **reviews task 5** |
| Several | A list of them over the button, **Choose a Session**. None is chosen for you, and the button is off until you choose. If the agent you chose takes no message any more, you choose again |
| Only agents that wait, are paused or are in the queue | The button, off: **They can be sent once the run goes on.** |
| None | **Start an Agent With These**, which opens a new agent's tab with them as its message. In a finished plan or an archived project no button: **No agent is at work on this plan. They are kept with it.** |

The agent gets the message between two of its turns, with the plan's name and number, the version and each comment under the words it is on. If it can change the plan, it is asked to answer in the document, and else to answer in its session.

Until the agent has read them, the comments stay in the list, each **On its way to** the session, and cannot be changed, removed or sent again. Comments you write meanwhile you can send on their own. Once the agent has read them they leave the list, and **Sent to** the session stands there with **Show**, until your next comment.

**Start an Agent With These** sends nothing yet. The comments stay with the plan until you press **Run** in that tab and its run is made, also over a restart; then those go that the message still has as they were written out in it. One that you took out of the message, or changed in it, stays with the plan. Of one that you changed in the plan meanwhile, the message has the old words, and the changed one stays with the plan. **Discard Draft** in that tab, or closing it, loses none.

- **If the run ends before it reads them,** because you stop it for example, they are there again as they were, and the window says that the session **ended before it read them.** You can change them and send them to another agent. This holds after a restart of Tureen too.
- **If the run pauses, or stops to ask you something, before it was given them,** they are there again as if you had not sent them. You can change them, and send them once the run goes on.
- **If you stop a new agent's run while it is still in the queue,** or quit Tureen then, no agent has read the comments its message was made of. They are there again, and stand in the message in that session too.
- **If they could not be sent,** because the run ended or waits by then, they all stay, and the window says why. The same where one of them was changed or removed in another window since: none is sent, and you look at them again.
- **If the connection to Tureen's background service is lost** as you add a comment, its words stay in the form. If it is lost as you send them, **Send Comments** is off until Tureen knows whether they are on their way. Neither is then added or sent twice.
- **Closing the window** with a comment in the form that you have not added asks first. Quitting Tureen does not ask.

### Starting an agent from a plan

**Start Agent…** opens a new agent's tab of the project, with its [defaults](#what-a-project-gives-a-new-session), on the plan or on one task of it. The message is written out, and you change it as you like. Nothing is sent and no task is held before you press **Run**. Pressed again, it shows the tab it opened, as long as you changed nothing there. An archived project offers none of this, and a finished plan only a review.

| Where | For |
| --- | --- |
| At the top of the plan's window, or beside **Write a Document** | The plan |
| In an opened task in that window | That task, where it is free or interrupted |
| Beside a task on [the project's page](#plans-on-the-page) | That task, where it is free |

The message for a task has its words and the name of its section. The section's text is not in it: the agent is [given that](#what-the-agent-is-given-of-it) as the run begins.

**Over the message** stands what the next run is for, such as **Task 5 of “Release 1.0”**, with the task's words, in a new tab and in a session's. **Open** shows the task in the plan's window. **Take Off** leaves the tab at work on the plan as a whole. Of an interrupted task it says which session had it last, with **Show**. Where **Project Plans** is off in the tab, it says that the agent is not told of the plan.

**One run at a time holds a task.** You can open two tabs for the same one, and the first **Run** has it. Where a run cannot be made, your message stays, and over it stands why:

| | |
| --- | --- |
| Another agent is at work on it | In which session, with **Show**. The line goes once the task is free again |
| It is marked done | By whom. **Review It Instead** makes the tab a review, and leaves the message as it is |
| It was changed since the message was written, or since the session's last run | Its words, or its section, as they were and as they are now, also where the tab was closed meanwhile. No run goes by words you were not shown: read them, change the message if it has the old ones, and press **Run** |
| It was taken out, or the plan is finished | That it was, or is. Take the task off to go on with the plan, or choose another plan |

No run begins by itself once the reason is gone: you press **Run** again.

Where the plan was deleted or the task taken off in another window just before you pressed **Run**, nothing is sent either. The tab says so, and what it works on now.

### Reviewing a task

**Start a Review Agent…** opens a tab whose agent looks at what was done for a task, by its section and its result, and says what is missing. It can add tasks for that, which asks as any change of the plan does. Several can review one task, also while another agent does it. A review holds no task.

- **It changes no file,** whatever the agent you chose and the trust level of the folders. Over the message stands **Can read the project’s folders. Changes no file.** Where commands cannot run in a sandbox it says **Changes no file, unless you allow a command that does.**, since each that may do so asks you.
- **May Change Files**, beside that and off in each new review, lets it change files as its tools and your rules allow. You can switch it before a run and between two, and no agent can. The git tool commits nothing in a review even then. A command you allow outside the sandbox can.
- **Outside servers** that the agent may use are named there, since none of this holds them: a tool of theirs can change something all the same. Switch them off under **Tools** in the side pane if you do not want that.
- **Take Off** ends the review. The tab then works on the plan as any other agent does and may change files and commit, and says so once. It says so too where the review ends otherwise: you choose another plan or none, the tab moves to another project, or the plan is deleted.

What holds for files, commands and git in such a run is under [A run that reviews a task](os-agent.md#a-run-that-reviews-a-task).

### Planning something large

Work that is too much for one session can be kept in one plan and done by several agents, a piece each. This is one way to go about it, not the only one. The example is a club that moves its website to a new design. For something small, the plan an agent keeps [for its own session](planning.md#a-sessions-plan-and-a-projects) is enough, or none.

1. **Have the plan written.** Ask an agent of the project, such as “Plan how we move the website to the new design. Write it as a plan of this project.” Or write it yourself: **New Plan…**, then **Write a Document**. Or let an agent plan in its own session, and then choose **Make Project Plan**.
2. **Give each piece of work a section,** under a heading of its own, which says what is to be done and how you will see that it is right. The club's document has the sections “Pages”, “Photos” and “Old addresses”.
3. **Mark what holds for all of it.** Its section “Rules” says that every page can be read without its pictures. With [**For Every Agent**](#the-window-of-a-project-plan) each agent is sent that, whatever it does. Keep such a section short.
4. **Make a task for each section,** and choose the section in the opened task: “Write the pages anew” with “Pages”, “Make the photos smaller” with “Photos”. A long section may have several tasks.
5. **Read the document, and approve the version** you agree with. No agent waits for that, but you see later what changed since.
6. **Start an agent for each task,** with [**Start Agent…**](#starting-an-agent-from-a-plan). It is given the task, its section and the rules, and not the whole document, which it can read by itself. Two can work at once where they change different files: see [Two agents in one folder](#how-runs-behave).
7. **What came of it stands in the task.** The agent marks it done with a result, such as “14 pages are written. The one on the summer fair has no text yet.” The document stays the plan. Agents that do other tasks are not sent that result: what they must know belongs in the document.
8. **Have another agent look at it,** with [**Start a Review Agent…**](#reviewing-a-task), if you can with another model.
9. **Make a plan of its own of what is really other work.** The club's newsletter is the plan “Newsletter”, and the document leads to it by **Link to a Plan…**.
10. **Mark as Finished,** once all is done. The plan stays, to be read.

### What is kept of a plan

- **The newest 50 versions** of the document, and the one you approved whatever its age, each of at most 256 KiB.
- **At most 100 tasks** beside those taken out, each of at most 500 characters with a result of at most 2,000.
- **At most 50 plans** in a project that are not finished, and [50 diagrams](diagrams.md#how-many-are-kept).

A session you delete takes none of it along. The document and the tasks go with the plan, the diagrams with [the project](#deleting).

## Approval rules of a project

In a session of a project, a [card](agents.md#approvals) that offers **Always Allow** or **Never Allow** offers each **in This Project** too, and names the project. Such an answer keeps a rule for that project alone:

- **A Never wins over an Always,** whichever is for the project and whichever for everywhere. A **Never Allow** for everywhere refuses what a project allows, and a **Never Allow in This Project** refuses, in that project, what is allowed everywhere.
- **It holds in no other project,** and in no session without one. The same rule can stand for two projects and for everywhere, each on its own.
- **For a command,** **Always Allow in This Project** holds only where the command works in one of the folders the card names, all of them listed, and only while that is a folder of the project. The card does not offer it in a project with no folder, nor where the run works outside the project's folders. A line that goes to another folder first, such as `cd ../other && make check`, is asked about again. The rule goes by the folder the command starts in: it does not stop a command from naming a path in another folder the run may use.
- **It is for your own work alone.** Neither what the project allows nor what it refuses reaches a [program outside Tureen](mcp-server.md) or an agent one starts. What must bind those too needs a **Never Allow** for everywhere.
- **A run goes by the project it began in,** and so do its sub-agents, also when you move the session meanwhile. A question answered after that keeps its rule for the project the card names.

### Refusing something without a card

What is allowed everywhere is not asked about, so no card offers to refuse it in one project. Click **Add Never…** on the project's page under **Approval Rules**, or beside the project's name in Preferences. Then choose a rule that allows something everywhere, or write the first words of a command, such as `npm test` (at most 16 words of 200 characters each), and click **Add**. The project refuses it from the next call, in any folder. If the project allowed the same thing, that rule becomes the Never. Nothing changes for other projects or for everywhere.

- **What a Never for a command reaches:** what the agent runs as a command, through a wrapper or a shell's `-c` too.
- **What it does not:** a tool of Tureen's own. With `git push` written there, git run as a command is refused, but what the **Git** tool does is not a command, and asks as its own settings say. The dialog says so where Tureen has a tool of that name. To refuse the whole tool in the project, answer a card of the Git tool that offers **Never Allow in This Project**, such as a commit's.

An archived project takes no new rule here. Nothing in Preferences or on the project's page adds a rule that allows: only an answer on a card does, or a settings file you import, and that for everywhere alone.

### Where the rules are listed

In Preferences, after the rules for everywhere, each project that has rules of its own has a group under its name, an archived one too: every kind on the **Tools** page under **Rules**, those for commands also on the **Folders** page. A rule that allows a command says each folder it **Holds in**, and names each folder it was given for that is **No longer a folder of the project**. One that holds in none of them says **Holds nowhere: none of its folders is a folder of the project now.** The button at a rule's end removes it. A rule taken back counts from the next call, also in a run that is at work. The line under **Approval Rules** on the project's page leads to them.

### When the project's folders change

What a change does to the commands a project allows:

| Change | What becomes of them |
| --- | --- |
| A folder is taken out of the project | They are asked about there again |
| The last folder is taken out | They hold nowhere. The rules are kept |
| A folder is added | They do not hold there yet. The next such command there asks, and **Always Allow in This Project** adds the project's folders to the rule |
| A folder is put back | They hold there again |
| A session is moved to the project | They hold where its working folder is one the rule names, as for any session |

When you edit a project's folders, the dialog says under them, before you save, how many commands stop, or hold again, in which folder. A **Never Allow in This Project** holds through all of these, in any folder.

## How runs behave

**Four runs work at once,** of all projects and all sections together, those of commands and of outside programs among them. The next is queued, and begins in the order it was sent. Its tab says how many begin before it, such as **Queued: 2 runs begin before this one.** A run that waits for your answer or is paused does not count among the four.

**What waits and what works** is said in three places: by the [button beside the menu](chats.md#what-waits-and-what-works), for every project from every section, with what is queued counted among what works; by a [symbol at the end of a session's row](chats.md#history-and-the-sidebar); and on the project's page, under **Needs attention** and **In progress**.

**Two agents in one folder.** Sessions may work in the same folder, in one project or in two, and Tureen holds neither back. What it does:

- **The tab says so,** under the task, while another session has an unfinished run in the same folder, in one inside it or in one that holds it, with **Show**.
- **An old version is not written over a new one.** A file that changed since the agent read it is not replaced: the agent is told to read it again. See [A file that changed since it was read](os-agent.md#a-file-that-changed-since-it-was-read), which also says what is not caught.
- **Commands take turns** where they run in the same working folder: the second waits until the first has ended, and is not run if that takes longer than its own time limit.

What it does not do: it gives neither agent a copy of the folder of its own, and it does not see that two changes, each fine by itself, do not fit together. For that, give them different files, or run them one after the other.

**A session moved while its run works.** The run goes on as part of the project it began in, to its end: with its notes, the names of its collections and plans, its approval rules and its cost. The session's next run is the new project's. Until the run has ended, the first project cannot be [deleted](#deleting).

## From a terminal

`tureen chat`, `decide`, `image`, `run` and `recipe run` make their session in a project with `--project NAME`, and `tureen projects list` gives the names. `tureen projects plans` lists a project's plans, and `tureen projects plan` prints one. What each command takes from the project, and what is refused, is under [Projects](command-line.md#projects) on the page of the command line. A command cannot be asked **Use This Model?**, so where a window would ask, it is refused, and `tureen chat --continue` goes on once you name the model. Projects are made, changed and deleted in the window alone.

What becomes of such a session:

| | A command's session in a project |
| --- | --- |
| On the project's page | Yes, marked **From a command** and with the day it is removed on |
| In the sidebars | No, until it is saved |
| In [what waits and what works](chats.md#what-waits-and-what-works), in the header | While it waits for the window (`--ask-window`), not while it works |
| In the project's spending | Yes, while it is kept |
| **Keep activity for (days)** | Removes it, and its cost |
| `--save` | Keeps it in the history: in the project's group in the sidebar, with no day |

- **The day** after **Removed on** follows from when the session was last used and **Keep activity for (days)** in Preferences.
- **Opened from the page,** the session is shown in the **Activity** window. Once it is shown there, one that failed no longer needs attention.
- **One of `decide` or `image`, saved,** is kept, and is on the project's page, marked **From a command** and with no day. It is in no sidebar, as one saved without a project is not.

Where you choose that a command keeps nothing:

| | `chat`, `decide`, `image` | `run`, `recipe run` |
| --- | --- | --- |
| `--no-log` | Nothing is kept once it has ended | Refused, with or without `--project` |
| **Record commands** off, no `--save` | Nothing is kept once it has ended | Nothing is kept once it has ended |

What is not kept is on no project's page and in no spending once it has ended, and what a run's model was sent goes with it. While it works, it is on the page.

## Privacy

What a session sends goes to the host of its model, a hosted company's among them. Of a project, that is:

**Sent with every request**

- **An agent's, and its sub-agents':** the instructions the session took; the project's notes as far as they fit, with the project's name over them; the names of its collections, where the agent may search them; the names of its unfinished plans, where the agent has **Project Plans** on; and the paths of the run's folders, where it works in any.
- **An agent's whose session works on a plan:** also what it was [given of that plan](#what-the-agent-is-given-of-it), which stays in the conversation. That is the document or parts of it, tasks, for a review the task's result, which tasks other sessions are at work on, and how many tasks of each other plan are done. A sub-agent is not sent it.
- **A recipe's:** the names of the collections and the paths, as for an agent.
- **A chat's:** its system prompt, which began as the project's instructions.
- **A decision's or an image's, a comparison's or a model conversation's:** nothing of the project.

**Not sent, but a tool can find it out**

- **The project's other notes,** by **Find Notes**. A run finds the notes of no other project.
- **All of its plans,** the finished ones and older versions among them, by **Read Project Plans**: the documents, the tasks with their results, the titles of the sessions that have one, and the names and titles of the project's diagrams. An agent and its sub-agents have that tool where **Project Plans** is on, and a chat where you switch it on. An agent can read a diagram's source too. What is read stays in the conversation, and goes with each request after that.
- **What its collections hold,** and what every other collection holds, by a search. **List Models** names the collections and marks the project's.
- **What Tureen's own commands print,** where an agent may run commands that are [not contained](os-agent.md#ask-by-rule); in the sandbox a command does not reach Tureen. `tureen projects list` prints the name, the main folder, the number of sessions and the ID of every project, and with `--json` its further folders. `tureen rules list` prints the approval rules, with the names of the projects that have some and the folders they hold in. `tureen history list` prints the titles of the sessions, and `tureen history show` a whole session, of any project, but without what the tools for plans were asked and gave in it, where the command may not read that project's plans. `tureen projects plans` and `tureen projects plan` give a command the plans of the project its run began in, where the agent is given them too, and no other project's: [what that keeps back, and what it does not](command-line.md#a-command-started-by-tureens-agent). A program that asks Tureen's background service directly is given a project's defaults too, its instructions among them. The rest is under [A command started by Tureen's agent](command-line.md#a-command-started-by-tureens-agent).

**Never sent, and printed by no command**

- **A project's description.** No request holds it and none of these commands prints it. A command an agent started is not given it by Tureen's background service either.
- **A [comment](#comments-on-a-project-plan) you have not sent, and a text for a plan's document you have not saved.** No tool gives them to an agent, and no agent is told that they are there.

All of this is kept in Tureen's [database](data-and-upgrades.md#where-tureen-keeps-your-data), and a command that is not contained can read the files you can.

**When you move a session to another project,** the plan it worked on is sent no more, and its tools find no plan of the project it left. What was said and read of that plan stays in its conversation, which goes on being sent. Start a new session to leave that behind.

A program outside Tureen that uses Tureen's tools is told of no project, and an agent it starts is sent none of a project's instructions, notes, or names of collections and plans.

## After an upgrade

A store from before there were projects has none after the upgrade, and **nothing is put into a project unasked**: every session, draft and collection is in no project, every note is for its folder or for everywhere, and every approval rule holds everywhere, as before. To begin, make a project and move sessions into it, or use **From Folders You Used…**.

What each version of the database added:

- **57:** the projects, and which project a session, a run, a draft and a collection is in.
- **58:** when each session was last looked at, for what is not read yet.
- **59:** notes for a project.
- **60:** approval rules for a project.
- **61:** what each run cost, for **Spending**. The runs there were are worked out once.
- **62:** the instructions each agent's run sent, for **What Is Sent**.
- **63:** what each run cost, worked out again for the runs whose cost was said to be wholly known, since a reply with no figures had been counted as costing nothing. **Spending** may say that a cost is not known where it said $0.00.
- **64:** nothing of projects: which tools of outside servers you trust in chats.
- **65:** plans of a project, each with the versions of its document, and which of them a session works on.
- **66:** the tasks of a plan, each with its result.
- **67:** what a session on a plan is there for: the plan, one task, or the review of one.
- **68:** whether a run began to work on the task it was there to do.
- **69:** whether a review may change files, which none may to begin with.
- **70:** how much of its plan each run was sent, as **Is Sent** said.
- **71:** diagrams of a project.
- **72:** room for a text of a plan's document that you have not saved.
- **73:** room for your comments on a plan that no agent has read.

No plan is made by the upgrade, and a session's own plan stays the session's.

[Data and upgrades](data-and-upgrades.md#schema-history) has them in full, with where the backup is. A [settings file](settings-file.md) carries no project and none of its rules or notes to another computer.

## Not built yet

- A plan made from a Markdown file, and plans kept as files in a folder. **Save as Markdown…** writes one file once.
- What chats, comparisons and model conversations cost, in **Spending**.
- Writing a plan, its tasks or a diagram of the project from a terminal, and starting an agent on a plan there. A terminal only reads plans.
