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
- in a [plan document](planning.md#the-plan-document): on the **Plan** page, in the plan window, and on the card that asks for the plan's approval;
- in **Preview Markdown**, under a block of Markdown in a reply.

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

The window's title is the one the diagram gives itself with `accTitle`. A line `title`, which some kinds draw over the picture, is part of the drawing and not the window's title.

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

## Diagrams in a project's files

An agent with a [working folder](os-agent.md) can put diagrams into a project's documentation in two ways:

- **As Mermaid text in a Markdown file,** which many web sites that show Markdown draw themselves. When **Write File** or **Edit File** changes a file whose name ends in `.md` or `.markdown`, the result names each new or changed diagram that is faulty, as for a plan.
- **As a picture,** with **Export Diagram** (`export_diagram`), which draws Mermaid text into an SVG or PNG file. It follows the same permissions as writing any file, and a faulty diagram writes nothing.

Either way the change is kept: it is listed in the [Changes window](os-agent.md#what-a-run-changed), and [Revert](os-agent.md#revert) puts it back.

Ask for what you want in your own words, such as "Add a diagram of the sign-in steps to docs/login.md."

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
- **What it costs.** Drawing costs nothing. A diagram's text is part of the reply or the plan, and is paid for as any text is.

## What Tureen does not do

- **Edit a diagram in its window.** Ask the model to change it, or comment on it in a plan.
- **Follow links.** A link inside a diagram leaves its words and does nothing, and a picture the text names by an address is not shown.
- **Mark today in a Gantt chart.** A chart is drawn the same on every day, so it has no line for today.
