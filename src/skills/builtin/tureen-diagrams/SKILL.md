---
name: tureen-diagrams
description: How to draw diagrams in a plan or a reply with Mermaid - flowcharts, sequence, class, state and ER diagrams, and AgentFlow for agents and their tools. Load it before writing a diagram, or when one is said to be faulty.
license: GPL-3.0-or-later
---

# Drawing diagrams

Tureen draws a fenced block whose language is "mermaid" as a picture, in the plan document you write with `write_plan` and in your replies. The person sees the picture and can turn it to its source.

## When to draw one

Draw a diagram where parts call one another, steps branch or states change. Leave it out where a sentence or a short list says the same. Let each answer one question: past about twenty boxes, make two.

## Choose the type

Read the page of the type before you write it: it has an example to copy from, and rules that hold for that type alone.

| To show | Type | Page |
| --- | --- | --- |
| Steps and decisions, or parts and what goes between them | Flowchart | `references/flowchart.md` |
| Who sends what to whom, in order of time | Sequence | `references/sequence.md` |
| Types with their fields, methods and relations | Class | `references/class.md` |
| The states of one thing and what moves it on | State | `references/state.md` |
| Tables or records and how many of each belong together | ER | `references/er.md` |
| Agents, their tools and how work passes between them | AgentFlow | `references/agentflow.md` |

Every other type of Mermaid is drawn too, such as a Gantt chart or a mind map.

## Write it

- The first line of the block names the type. A sentence before the block says what it shows.
- **Ids and labels are two things.** An id is short, of letters and digits, and is never shown where there is a label. One of Mermaid's own words, such as "end", "class" or "style", cannot be an id: use another, such as "styleAgent", and give the name as the label.
- Set no colours, themes or fonts: Tureen's own suit the light and the dark window.

## In the project's files

- **In a Markdown file,** put the same fenced block. `write` and `edit` name each new or changed diagram that is faulty in their result, as `write_plan` does.
- **As a picture,** where a page cannot draw Mermaid, call `export_diagram` with the text in `export_diagram.source` and a file ending in .svg or .png in `export_diagram.path`. The result gives the line of Markdown that shows it.
- **Choose SVG for an AgentFlow diagram:** a site with an older Mermaid may not draw that type from its text.

## Under a name

A diagram that you will change again, or that several places show, is worth a name: `draw_diagram` keeps every version of it, and the person compares them. One that is drawn once belongs in its block.

- **Draw it:** give `draw_diagram.name`, `draw_diagram.source` and, the first time, `draw_diagram.title`. The whole source again is the next version; an empty one removes the diagram.
- **Change a passage:** give `draw_diagram.name`, `draw_diagram.old_text` and `draw_diagram.new_text`.
- **Read it:** give `draw_diagram.name` alone.
- **Show it in the plan:** put a fenced block whose language is "diagram" and whose one line is the name. The plan shows the newest version, and once it is approved the one it was approved with. In a reply such a block is not drawn.

## Mend it

The result of `write_plan` names each new or changed diagram that is faulty, with the line in the diagram, what is wrong and often what to write instead. The plan is kept all the same, and the person sees the source in place of the picture.

1. Go to that line of the diagram: the cause stands there or just before it.
2. Replace the passage that holds it with `write_plan.old_text` and `write_plan.new_text`. Do not send the whole document again.
3. Read the result: with no fault named, the diagram is drawn.

Nobody tells you of a fault in a reply, so look over the page's rules before you send one.
