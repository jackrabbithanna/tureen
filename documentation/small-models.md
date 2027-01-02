# Small models on your own computer

A model small enough for your own computer can work as an agent in a folder, if it is given few tools, short instructions and a task in one part. This page says what a small context leaves room for, how to set the context on each kind of server, what the built-in **Small Model** agent holds, and what such a model does badly whatever is set.

The figures in tokens on this page were measured on one model on 2026-12-25: `google/gemma-4-e2b` (4.6 billion parameters, 4 bits each) on LM Studio, in about 50 short runs in one small folder. Another model counts the same words differently and fails in other places, so read them as a guide.

## What a small context means for an agent

Every request of an agent's run carries Tureen's instructions, the definition of each tool that is on, and the list of skills, before a word of your task or of a file. In a run with a working folder, the server counted:

| Part of the first request | Tokens |
| --- | --- |
| The instructions, with no tool and no skills (about 130 of them the lines on roles and models, which a run with no tool that asks a model is no longer sent) | 748 |
| Skills: the list of their names, and the three tools that read them | + 470 |
| The 21 tools a new tab has on | + 4,784 |
| **The agent a new tab starts with, whole** | **6,075** |

A quarter of the context is kept for the reply as well. So with a context of 8,192 tokens, the first request of the agent a new tab starts with is not sent: it does not fit. It fits from 16,384.

A [plan](planning.md#a-plan-across-a-sessions-runs) that does not fit is not lost: the agent is told how long it is and how to read it, or that it cannot, a line in the timeline tells you, and the plan stays as it was.

Tools cost more than room. With all 21 on, the same model called them worse whatever its context was: of four runs that asked a question in two parts about the folder, none was answered rightly, at 16,384 and at 32,768 tokens.

## Setting the context, by server

The size that counts is the one the server loads the model with, not the most the model could take. A larger one needs more memory.

### Ollama

**For an agent:** in **Manage Models**, open the model's details and give **Context Size (tokens)**. Every request of an agent's run to the model is then sent with that size, as Ollama's `num_ctx`, and Ollama loads the model with it. With none given, Tureen goes by the size the model is loaded with, which it learns after the run's first request.

**For a chat:** the chat's own settings have **Context size (tokens)**, which goes before the model's.

### LM Studio

In **Manage Models**, open the model's details, give **Context Size (tokens)**, and press **Load**, or **Reload** where it is loaded with another size (see [Loading models on LM Studio](hosts-and-providers.md#loading-models-on-lm-studio)). You can also load it in LM Studio itself, with the size you want. A model that is not loaded is shown in Tureen at the most it could have, and a loaded one at the size it has. So load the model first, and then start the run: a run that makes LM Studio load the model begins by a size the model does not have. On the computer the figures here come from, LM Studio loaded the model with 8,192 tokens when it was not told another size, where the model could have had 131,072.

### Another server on your computer

A plain OpenAI-compatible server, such as llama.cpp's, may not say what context a model has. Give the model its **Context Size (tokens)** in **Manage Models**: the size you started the server with. Without it, Tureen assumes **Assumed Context Size (tokens)**: 128,000 unless you change it, and 8,192 with the **Small Model** agent. Tureen only reckons with this size; it does not set the server's.

## A PDF on a small model

In a chat, a model on your own computer is sent a [PDF you attach](chats.md#sent-as-its-text) as its text, again with every later turn. The text fills the context as any text does, so a long PDF may not fit: at the 800 tokens a page the composer counts before it has read the text, ten pages are about 8,000 tokens. The chat's [Context Estimate](chats.md#context-estimate) warns when the context is nearly full, but holds nothing back. A server may then refuse the request as too long, and Ollama cuts one that is too long without a word. An agent need not take a PDF whole: **Read File** gives its text a few pages at a time (see [The tools](os-agent.md#the-tools)).

## The Small Model agent

**Small Model** is built in, and the second in the drop-down at the start of an agent tab's row, after **Agent**. Choosing it copies its settings into the tab, and leaves the model, the folders and the task as they are. **It needs a working folder:** its tools are all for files. From a terminal:

```sh
tureen run --agent "Small Model" --folder ~/notes "Which file says when the meeting is?"
```

It holds these tools:

| Tool | Why |
| --- | --- |
| **List Folder** (`ls`) | To see what the folder holds |
| **Read File** (`read`) | To read before it answers |
| **Search Files** (`grep`) | To find where a word is without reading every file |
| **Edit File** (`edit`) | To change part of a file |
| **Write File** (`write`) | To make a file, or write a small one again whole |

**Find Files** (`find`) is left out, because the model reached for it where it meant **Search Files**, and so are commands, which were not measured, sub-agents, the plan, questions to you, and every tool of Tureen's own.

And these settings, which become the session's own, under **Limits** and **Asking** in the tab's side pane:

| Setting | Value | Why |
| --- | --- | --- |
| **Maximum turns** (`limits.max_turns`) | 20 | For short tasks: agents have no limit of turns unless you set one, and a run that goes nowhere would go on for longer |
| **Maximum tool calls** (`limits.max_tool_calls`) | 40 | The same |
| **Tool calls at once** (`limits.parallel_tool_calls`) | 1 | One step at a time, as its instructions say |
| **Plan first** (`approval.plan_first`) | Off | A plan is more text and one more tool |
| **Project instructions at most (KiB)** (`agent.instructions_kib`) | 4 | The usual 32 could fill a context of 8,192 tokens alone |
| **Assumed Context Size (tokens)** (`agent.assumed_context`) | 8,192 | A small server that says nothing is likelier to have this than 128,000 |

Besides these:

- **Thinking** is on, where the model has it, where any other new agent leaves it at **Model default**. It made the largest difference of all: the question in two parts was answered rightly in 5 runs of 5 with it, and in 2 of 4 without, for about a thousand more tokens of reply and three to four times the seconds.
- **Skills** are off: they cost 470 tokens and three more tools.
- **Memory** is off: its three tools are about 340 tokens, and the [notes](agents.md#memory) sent with every request up to 4 KiB, about 1,000 more.
- **[Your Instructions](agents.md#your-instructions)** are sent to it as to every agent, in every request: 500 bytes of them about 180 tokens with the line that introduces them, and the most they can be, 8 KiB, about 2,100, a quarter of a context of 8,192. Keep them short if you use small models.
- **Its instructions** are six lines, in place of the usual ones, under **Instructions** in the tab's side pane.

Its first request began at about 1,600 tokens.

### Keeping a copy and changing it

**Small Model** itself cannot be changed, renamed or deleted. Choose it, change what you like in the tab, and keep the tab with **Save as Agent…** in **More Actions**, under another name (see [Saved agents](agents.md#saved-agents)). `tureen agents show "Small Model"` prints what it holds, and `tureen agents export "Small Model"` writes it to a file, which can be imported once the name in it is changed.

Add one thing at a time, and see whether the model still does what it did before:

- **Find Files** is 201 tokens more in every request.
- **Skills**, switched on, are about 470 tokens, and more with more skills.
- **Commands** (`shell`) were not measured.
- **A tool that asks another model**, such as **Generate Text**, also brings back the lines of the instructions on roles and models, about 130 tokens, which a run with no such tool is not sent.

An agent of yours that was already named Small Model stays, is listed under the saved ones, and is the one `--agent "Small Model"` finds. A new one cannot be given the name.

## Settings by size

| The model's context | Kept for the reply | **Read File** gives at most | What to use |
| --- | --- | --- | --- |
| About 8,000 (8,192) | 2,048 | 8 KiB | **Small Model** as it is. Do not ask for one line of a file longer than the context: in 3 runs of 3 the answer was wrong or missing |
| About 16,000 (16,384) | 4,096 | 16 KiB | **Small Model** as it is. Long files work: at this size and the next, the line was found in 4 runs of 4 |
| About 32,000 (32,768) | 8,192 | 32 KiB | **Small Model**, with tools added one at a time. The agent a new tab starts with fits, but the model calls better with few tools |

The reply's share is **Automatic reply share of the context (%)**, 25 unless changed (see [Limits](agents.md#limits)).

## What each tool costs

What each definition added to a request, measured as said at the top of this page. A tool's cost is paid in every request of a run while it is on.

| Tool | Tokens | Tool | Tokens | Tool | Tokens |
| --- | --- | --- | --- | --- | --- |
| `spawn_agent` | 703 | `update_plan` | 239 | `search_collection` | 156 |
| `decide` | 411 | `grep` | 228 | `wait_agent` | 149 |
| `generate_text` | 348 | `find` | 201 | `write` | 135 |
| `generate_image` | 321 | `edit` | 194 | `ls` | 131 |
| `ask_user` | 273 | `read` | 187 | `view_image` | 92 |
| `list_models` | 258 | `fetch_url` | 184 | `close_agent` | 84 |
| `read_result` | 248 | `send_input` | 177 | `list_agents` | 43 |

The five tools of sub-agents are switched together, and cost 1,156 tokens together. The plan's switch turns on `write_plan` (see [The plan document](planning.md#the-plan-document)) and `draw_diagram` too, which came after these measurements and are not in them. `spawn_agent` has grown by 500 characters since it was measured, about 125 tokens, and `read` by about 200 characters, for the pages of a PDF, about 50 tokens; `search_collection` by about 120 characters, about 30 tokens; `update_plan` by about 370, about 90 tokens; and `read_result` by about 170, about 45 tokens.

Tools that came after these measurements are not in the table. What follows is reckoned from the length of each definition, at four bytes a token, as Tureen reckons a request before it is sent; a model's own count may differ.

| Tool | Bytes | Tokens, about |
| --- | --- | --- |
| **Read Document** (`read_document`) | 1,427 | 357 |
| **Create Collection** (`create_collection`) | 650 | 163 |
| **Add to Collection** (`add_to_collection`) | 1,002 | 251 |
| **Send Notification** (`notify`) | 629 | 158 |
| **Save Note** (`remember`) | 728 | 182 |
| **Find Notes** (`recall`) | 341 | 86 |
| **Forget Note** (`forget`) | 285 | 72 |
| **Create a Skill** (`create_skill`) | 1,720 | 430 |
| **Export Diagram** (`export_diagram`), in a working folder | 997 | 250 |
| **Read Resource** (`read_resource`), only while a server has **Resources and Prompts** on | 1,030 | 258 |
| **Read Project Plans** (`project_plans`), only in a session of a project | 1,146 | 287 |
| **Write Project Plan** (`write_project_plan`), only in a session of a project | 1,394 | 349 |
| **Update Project Tasks** (`update_project_tasks`), only in a session of a project | 1,430 | 358 |
| **Draw Project Diagram** (`draw_project_diagram`), only in a session of a project | 1,376 | 344 |

The agent a new tab starts with has all but the last five, and they made its first request in a working folder about 2,000 tokens longer, `search_collection`'s growth included. What you or your agents wrote comes on top: the [notes](agents.md#memory) a run is sent, about 1,000 tokens at most and about 190 for six short ones, and [Your Instructions](agents.md#your-instructions), about 2,100 at most. Reckoned the same way, all its tools take about 9,800 tokens in a working folder and 6,840 with none, and the instructions it starts with about 1,400 and 1,000, Tureen's own three skills named among them. **Small Model** has none of the tools in this list. The four of a project's plans and diagrams have one switch, **Project Plans**. In a session of a project, **Save Note** can keep a note for the project too, which makes it 778 bytes, about 195 tokens.

## What a small model does badly, whatever is set

- **It reads a line or ten where it needs the file.** It gives **Read File** a limit of its own.
- **It stops too early,** saying that it would need to read a file in place of reading it.
- **It guesses,** and says "likely".
- **It summarises its own work badly.** When a run is [compacted](agents.md#compact), Tureen keeps your task apart, so the run goes on, but do not trust what else the summary says of the earlier part.

What helps:

- **Thinking** on, where the model has it: **Model default** may be no thinking.
- **A task in one part.** Ask two questions in two messages.
- **Naming the file,** where you know it.
- **Checking the answer,** and the changes, before you rely on them.
