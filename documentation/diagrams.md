# Diagrams

Tureen draws the diagrams a model writes. A model describes a diagram in [Mermaid](https://mermaid.js.org), a text form for flowcharts, sequence diagrams and many other kinds, and you see the picture in its place: in a chat, in an agent's run, and in the plan an agent writes for you to approve.

Diagrams are drawn on your computer, by Mermaid 13, which comes with Tureen. No browser is used, and drawing one fetches nothing from the web and sends nothing anywhere.

## Where a diagram is drawn

A diagram is a *fenced block* of Markdown whose language is `mermaid`:

````markdown
```mermaid
flowchart TD
  start[Open the page] --> known{Signed in?}
  known -->|Yes| home[Home]
  known -->|No| form[Sign in]
  form --> known
```
````

Tureen draws such a block wherever it shows a model's Markdown:

- in a reply: in [chats](chats.md), comparisons, model-to-model conversations, single responses and [quick ask](desktop.md#quick-ask);
- in the timeline of an [agent's run](agents.md);
- in a [plan document](planning.md#the-plan-document): in the **Plan** panel, in the plan window, and on the card that asks for the plan's approval;
- in **Preview Markdown**, under a block of Markdown in a reply.

An agent can also keep a diagram under a name and revise it: see [Named diagrams](#named-diagrams). And Tureen can draw [an agent or a run](#a-diagram-of-an-agent-or-a-run) by itself.

You need not write Mermaid yourself: ask the model for a diagram, or say what the diagram should show. While the block is still being written you see its source. Once it is whole, the picture takes its place.

### The kinds of diagram

| Kind | What it shows |
| --- | --- |
| Flowchart | Steps and decisions, or parts and what goes between them |
| Sequence | Who sends what to whom, in order of time |
| Class | Types with their fields, methods and relations |
| State | The states of one thing, and what moves it on |
| ER | Tables or records, and how many of each belong together |
| AgentFlow | Agents, their tools, and how work passes between them |

These six are what the built-in skill [`tureen-diagrams`](skills.md#the-built-in-skills) teaches an agent, with a page of rules and an example for each. Every other kind Mermaid 13 has is drawn too, such as a Gantt chart, a pie chart or a mind map. A model knows some kinds better than others, and AgentFlow is new: other programs and web sites may not draw it yet.

### The buttons under a diagram

- **Show Source** puts the Mermaid text in the picture's place, and pressed again brings the picture back.
- **Copy Source** puts the Mermaid text on the clipboard.
- **Save As…** saves the diagram to a file: see [Saving a diagram](#saving-a-diagram).
- **Open** shows it at full size: see [The diagram window](#the-diagram-window).
- **Comment** is there in the plan window alone: see [Diagrams in a plan](#diagrams-in-a-plan).

A picture wider than its place is drawn smaller, so that all of it is seen. A screen reader is told the diagram's kind and title, and its text form where it has one.

### Light and dark

A diagram is drawn in Tureen's own colours, for the light or the dark style, and is drawn again when the style changes. Themes, fonts and other settings that the diagram's text asks for are ignored, so every diagram suits the window. A colour the text gives to one box or line, with Mermaid's `style` or `classDef`, is content and is drawn; it stays the same in light and dark.

## A faulty diagram

A model sometimes writes Mermaid that cannot be drawn. You then see the source, and under it what is wrong:

- **For a mistake in the text,** the line, Mermaid's own words, and for some common mistakes a hint from Tureen, such as **Line 3: Expected a node id, got `end`**. These words are in English.
- **For anything else,** one sentence: **Tureen cannot draw this type of diagram.**, **This diagram is too large to draw.**, **This diagram took too long to draw.**, **This diagram could not be drawn.**, or, where a part of the system that draws is missing, **Diagrams cannot be drawn on this installation.**

In a plan, and in a Markdown file an agent writes, the model is told of the fault and can mend it by itself. In a reply it is not told: copy what is said under the block into your next message, and ask for the diagram again.

## The diagram window

**Open** shows the diagram in a window of its own. It opens with the whole diagram in view, and stays open while you go on in the main window. The diagram is seen there and not edited.

| To do this | With the mouse or a touchpad | With the keyboard |
| --- | --- | --- |
| Zoom in and out | **Zoom In** and **Zoom Out**, Ctrl and the wheel, or a pinch | `+` and `-` |
| See all of it | **Fit** | `0` |
| See it at its own size | **100%** | `1` |
| Move | Drag it, or use the wheel or the scroll bars | The arrow keys, Page Up and Page Down; with Shift, the two pages go sideways |
| Go to an end | The scroll bars | Home and End; with Shift, to the left and right ends |
| Save it | **Save As…** | Ctrl+S |
| See its source and its text form | **Source and Text** | F9 |
| Close the window | Its close button | Escape or Ctrl+W |

The picture is sharp at every zoom, up to eight times its size.

**Source and Text** opens a pane beside the diagram with the Mermaid text and the diagram's *text form*, the same diagram drawn in characters, each with **Copy**. The text form can be pasted where a picture cannot go, such as an e-mail or a comment in code. Where a kind has none, the pane says **This diagram has no text form.**

The window's title is the one the diagram gives itself with `accTitle`, or else the title of a [named diagram](#named-diagrams), the agent's name or the session's title. A line `title`, which some kinds draw over the picture, is part of the drawing and not the window's title.

## Saving a diagram

**Save As…**, under the diagram and in its window, offers three kinds of file:

| Choice | What it is |
| --- | --- |
| **SVG Image** | A picture that stays sharp at any size, with its own background. Its words are text, in the font Adwaita Sans, or another where that font is not installed |
| **PNG Image** | A picture of pixels, at twice the diagram's size |
| **Mermaid Text** | The source, ending in `.mmd`, which Mermaid's own tools and [`tureen diagram`](#the-command) read |

A picture is saved in the light colours, whichever style the window has. A very large diagram's PNG is made smaller: no side is longer than 16,384 pixels, and it has at most 32 million pixels in all.

## Diagrams in a plan

An agent that writes a [plan document](planning.md#the-plan-document) can put diagrams in it, and develop them as the plan develops.

- **The agent is told what is faulty.** Each time it writes a version of the plan, the diagrams that are new or changed are checked, 20 at most. The result names each one that is faulty, with its line, what is wrong and often what to write instead. The version is kept all the same, and the agent can mend the passage in the next one.
- **Comparing.** Two versions compared show a diagram that was changed as **Changed**, with the picture it was under **Before**: see [Versions](planning.md#versions).
- **To comment on a diagram,** press **Comment** under it in the plan window. The comment quotes the diagram's source, so the agent knows which one you mean: see [Comments](planning.md#comments).
- **To save the plan with its pictures,** choose **Save as Markdown…** in the plan window, then **With SVG Images** or **With PNG Images**. You choose a folder. Tureen writes the document there, with each diagram that can be drawn, 20 at most, as a picture in a file beside it. The others stay Mermaid text, and nothing that is in the folder already is replaced. **As Written** saves the document alone, with its Mermaid text.

## Named diagrams

Most diagrams are drawn once, as a `mermaid` block in a reply or a plan. A diagram that changes as the work goes on can have a name instead, such as `report-calls`. The agent then revises that one diagram, each version is kept, and you can compare any two.

The agent decides which of the two fits. You can also ask for one in your own words, such as "Keep a diagram of how a report is made, and revise it as the design changes."

- **Which agents can draw one.** Any whose **Plan tool** is on, a switch under **Plan** in the tab's side pane. It turns on the tool **Draw a Diagram** (`draw_diagram`) with the plan's own. **Small Model** starts with the switch off. A chat and a recipe's run do not have the tool.
- **Sub-agents.** A [sub-agent](agents.md#sub-agents) can draw one too, for the whole session, unless it runs a recipe.
- **No question is asked.** Drawing one changes no file, so it needs no approval, and an agent can do it while it [plans first](planning.md#plan-first).
- **A faulty one is kept too.** The agent is told what is wrong and can mend it in the next version. Until then the diagram window says what is wrong in the picture's place.

A named diagram belongs to its session, and is deleted with it.

### Diagrams of a project

In a session of a [project](projects.md), an agent can also draw named diagrams that belong to the project, for the plans kept with it: they stay when the session is deleted, and go with the project. The tool is **Draw Project Diagram** (`draw_project_diagram`), under the switch **Project Plans**, and the run's own agent alone has it: no sub-agent, no chat and no recipe, and no run that [reviews a task](projects.md#reviewing-a-task).

- **It asks,** as a change of a plan does: see **Project plans** under [Approvals](agents.md#approvals). The card names the diagram, shows what changes in its source, and names the plans that show it, with the version one was approved with.
- **Nothing is overwritten unseen.** An agent that replaces a diagram whole, or removes it, is refused where it has not read the newest version whole, and so is one that was not told that you or another agent removed it.
- **One run makes at most 50,** those it removed counted.
- **In the timeline,** a line says **Project diagram drawn, version 2: How a report is made**, with **Open**.
- **On the project's page,** the part **Diagrams** lists them (see [The project's page](projects.md#the-projects-page)): each with its title, its name, its newest version and how many plans show it, and **Open**.
- **To remove one,** choose **Remove…** in the menu beside it there. The question names the plans that show it, and which of them you approved with it. A plan then says in its place that it is not there, and a version you approved goes on showing it as it was.
- **A session's plan brings its own.** When you [make it the project's](projects.md#making-a-sessions-plan-the-projects), the diagrams it shows are copied with it.
- **One name can be in both places.** A session's plan shows the session's diagram of that name, and the project's where the session has none.

### Where you see them

- **In the Plan panel,** under the plan, the list **Diagrams** has them all, the one drawn last first. Each has its title, its name and the number of its newest version, such as **report-calls · version 2**, and the sub-agent that drew that version, if one did. **Open** shows it.
- **In the timeline,** a line says **Diagram drawn, version 2: How a report is made**, with **Open**. A diagram drawn several times in one run has one line there, for its newest version in that run. A session in the [Activity window](agents.md#the-activity-window) has these lines too.
- **In a plan,** where the plan names it: see [A named diagram in a plan](#a-named-diagram-in-a-plan).

### Its versions

**Open** shows a named diagram in [the diagram window](#the-diagram-window), which then has two drop-downs more:

- **Version** lists every version kept, each with what it is, such as **Version 3 (newest)**: **newest**, **approved** (your approved plan shows it), **removed**, or **from a replaced turn**.
- **Compare with** puts another version beside the one shown: at its left, or above it in a narrow window. Both have the same zoom, and moving one moves the other. In the pane of **Source and Text**, **Changes in the Source** has the lines that differ, or **No differences**. **None** ends the comparing.

If the agent draws a new version while you look, the picture stays as it is. A banner says **Version 3 has been written.**, and **Show It** goes to it.

**Save As…** saves the version chosen under **Version**, not the one it is compared with.

A [diagram of a project](#diagrams-of-a-project) has one such window, wherever you open it: from the project's page, from a plan or from the timeline. It belongs to no session, so it stays when the tab or the plan's window is closed, and closes when the project is deleted. No version there is marked as approved: the plan says which one it was approved with.

### A named diagram in a plan

A [plan document](planning.md#the-plan-document) can show a named diagram. The agent writes a block whose language is `diagram` and whose one line is the name:

````markdown
```diagram
report-calls
```
````

In the **Plan** panel and in [the plan window](planning.md#the-plan-window) you see the picture in its place, and so you do in [the window of a project plan](projects.md#the-window-of-a-project-plan). **Open** under it shows the diagram with its versions.

- **The newest version is shown,** also after the plan was written, so the plan need not be changed when the diagram is.
- **In a plan of a project,** you see the project's diagrams alone, never a session's.
- **In an approved plan,** you see each diagram as it was when you approved the plan. Where there is a newer one, a line under it says so: **As approved: version 2. Version 3 is newer.** In a plan of a project, the line also says how to approve the plan with the newer one.
- **To comment on one,** press **Comment** under it in the plan window. The comment names the diagram and does not quote its source, so it still fits once the diagram is drawn again.
- **When you save the plan,** the file has the diagram itself, as Mermaid text or as a picture, so the file needs nothing from Tureen: see [Diagrams in a plan](#diagrams-in-a-plan).
- **If neither the session nor its project has a diagram of that name,** the block stays as text, with **This session has no diagram named report-calls.** under it, or **This project has no diagram named report-calls.** in a plan of the project. The agent is told when it writes such a name.

### Removing one

There is no button to remove a named diagram: ask the agent. The timeline then says **Diagram removed: How a report is made**, and the diagram leaves the list in the **Plan** panel. An approved plan that shows it still does.

Its versions are kept. To see them, press **Open** on its line in an earlier run. A diagram drawn and removed in one run has no such line. If the agent draws a diagram under the same name again, the numbers go on from there.

### In a later run

A later run of the session is told the name, the title and the version of each diagram, but not its source. The agent reads the source when it wants to revise one. A new session begins with none.

### How many are kept

- **Versions:** the newest 50 of each diagram, removals counted among them. The oldest goes when the 51st is written, but never the one your approved plan shows.
- **Diagrams:** at most 50 in a session. A removed one does not count.
- **Source:** at most 50,000 characters and 64 KiB. A longer one is refused, and nothing is kept of it.
- **Names and titles:** a name has lower-case letters, digits and hyphens, begins with a letter and is at most 64 characters long. A title is cut at 120.
- **Of a project:** the same figures hold, with 50 diagrams in a project. A version that any approved plan of it shows stays.

## Diagrams in a project's files

An agent with a [working folder](os-agent.md) can put diagrams into a project's documentation in two ways:

- **As Mermaid text in a Markdown file,** which many web sites that show Markdown draw themselves. When **Write File** or **Edit File** changes a file whose name ends in `.md` or `.markdown`, the result names each new or changed diagram that is faulty, as for a plan.
- **As a picture,** with **Export Diagram** (`export_diagram`), which draws Mermaid text into an SVG or PNG file. It follows the same permissions as writing any file, and a faulty diagram writes nothing.

Either way the change is kept: it is listed in the [Changes window](os-agent.md#what-a-run-changed), and [Revert](os-agent.md#revert) puts it back.

Ask for what you want in your own words, such as "Add a diagram of the sign-in steps to docs/login.md."

## A diagram of an agent or a run

Tureen can draw one of your agents, or a run that has ended. It writes the diagram by itself: no model is asked, it costs nothing, and nothing is kept unless you save it.

| To draw | Choose |
| --- | --- |
| A saved agent | **Show as Diagram** in the agent's menu, in the Agents sidebar |
| The agent chosen in a tab, also **Agent** and **Small Model** | **Show Agent as Diagram** in the tab's **More Actions** |
| The newest run of a session, once it has ended | **Show as Diagram** in the tab's **More Actions**, or at the foot of the session's page in the [Activity window](agents.md#the-activity-window) |

Either opens in [the diagram window](#the-diagram-window), where you can zoom in and save it. It is an AgentFlow diagram.

### An agent

The agent is drawn as it is saved, without what you changed in the tab since. It is a box that holds:

- its model, or **The model bound to the role orchestrator** where it names none;
- its tools, by their titles. **Keep a Plan** stands for all three tools of that switch.

Beside the box is each MCP server the agent has tools of, with a dotted line from each of them. A line goes from **Start a Sub-agent** to each recipe its sub-agents may run. Its instructions, skills and limits are not shown.

### A run

Each agent of the run is a box, and a sub-agent's box is inside that of the agent that started it. A box holds:

- the tools the agent used, by the names a model calls them by, each with how often, such as `read ×12`;
- how many calls failed, such as **shell ×3, 1 failed**, with a line to **Failed calls**. A call that was refused or stopped is counted, but not as failed;
- how the agent ended, such as **completed** or **cancelled**.

In the first agent's box, **Task** only marks where the run begins.

A run with more than 12 sub-agents is drawn in a shorter form. Sub-agents of one agent are drawn as one, with their number, such as `links ×8`, where they have the same name but for a number at its end, used the same tools and ended the same way.

A very large agent or run is not drawn whole. At most 60 tools are shown, 12 for a sub-agent, and at most 24 sub-agents. A box then says how many are left out, such as **4 more tools** or **6 more sub-agents**. A name longer than 60 characters is cut.

### Before you share one

These diagrams are made to be shared. They hold names, numbers and how each agent ended. They never hold your task, an agent's instructions, a file's path, what a tool was given or what it gave back. Look at two things first:

- **The names.** You named your agents, recipes and servers, and the model named the sub-agents. Such a name can say something about the work.
- **The file's name.** For a run, **Save As…** offers the session's title, which is usually the beginning of your first task. The picture itself does not show it.

## The command

`tureen diagram` draws a file with Mermaid text, or standard input, and prints the diagram in characters:

```sh
tureen diagram login.mmd
```

```text
    ┌───────────────┐
    │ Open the page │
    └───────┬───────┘
            │
            │
            │
            ▼
      ┌─────◇──────┐
      ◇ Signed in? ◇
      └────┬◇─┬────┘
           │  │ ▲
           │  │ │
   ┌───────┘  │ └───┐
   │          └───┐ │
   │              │ └┐
  Yes             No │
   │              │ ┌┘
   ▼              ▼ │
┌──────┐      ┌─────┴───┐
│ Home │      │ Sign in │
└──────┘      └─────────┘
```

`-o` writes a picture in place of that, and `--check` only says whether the diagram can be drawn. The [command line's page](command-line.md#diagram) has every option.

## A program that uses Tureen's MCP server

An editor or an assistant connected to [Tureen's MCP server](mcp-server.md) has the tool `render_diagram`. It draws Mermaid text and gives back a PNG picture with the diagram's kind, its size and its text form, or says what is wrong and on which line. It writes no file and asks no model. Its switch is with the others on the **MCP Clients** page of Preferences, and is on to start with.

Tureen's own chats and agents do not have this tool: they write a diagram where you see it drawn.

## Limits

- **Size.** A diagram's text has at most 50,000 characters, and its drawing at most 4 MiB. A larger one is said to be too large.
- **A drawing takes at most 10 seconds.** Most take well under one.
- **Memory.** A process apart from Tureen's window draws the diagrams, one at a time. It is ended if it takes more than 512 MiB, and by itself after 60 seconds with nothing to draw.
- **What is kept.** Tureen holds the last 64 diagrams drawn, or fewer large ones, and the pictures you saw last, in memory only. No picture is stored: a session keeps the Mermaid text, and the picture is drawn again when you open it.
- **What it costs.** Drawing costs nothing. A diagram's text is part of the reply, the plan or the call that draws a named one, and is paid for as any text is.

## What Tureen does not do

- **Edit a diagram in its window.** Ask the model to change it, or comment on it in a plan.
- **Show a named diagram everywhere.** The card that asks you to approve a plan shows the `diagram` block as text: press **Open Plan** there to see the picture. In a reply such a block is text too.
- **Export a named diagram with its session.** A session's [export](chats.md#export), `tureen history plan`, **Copy Plan** and **Copy** in the plan window give the block as it was written, with the name alone. Save the plan, or the diagram, to have it in a file.
- **Remove the diagrams with the plan.** **Clear Plan…** leaves them.
- **Mark a named diagram as changed in a plan.** Two versions of a plan that show the same name count as the same there, even if the diagram was drawn again in between. Compare the versions of the diagram in its own window.
- **Change a title alone.** The agent gives a new title only together with the whole source.
- **Draw an earlier run.** Only the newest run of a session can be shown as a diagram.
- **Follow links.** A link inside a diagram leaves its words and does nothing, and a picture the text names by an address is not shown.
- **Mark today in a Gantt chart.** A chart is drawn the same on every day, so it has no line for today.
