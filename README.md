<div align="center">

# Tureen

<img src="./data/icons/hicolor/scalable/apps/io.github.jackrabbithanna.Tureen.svg" width="128" height="128"></img>

**Native GNOME AI Agent and client for local and cloud AI**

[Ollama](https://ollama.com), [LM Studio](https://lmstudio.ai), [Ubuntu Inference Manager](https://github.com/canonical/inference), [OpenAI](https://openai.com), [Anthropic](documentation/hosts-and-providers.md#anthropic), [Google Gemini](documentation/hosts-and-providers.md#google-gemini), [OpenRouter](https://openrouter.ai), the [Vercel AI Gateway](https://vercel.com/ai-gateway), and more.<br>
Chat, compare models, generate images, create local RAG collections, and full featured agentic development environment.

*Formerly known as Gnollama.*
</div>

## Description

**Tureen** is a native GNOME AI Agent and client for local and cloud AI models. It brings many model providers together in one responsive Linux desktop app: chat with any of them, compare their answers side by side, let two models talk to each other, generate images, and ground answers in local RAG collections built from your own documents. Agents can work on a project with Tureen's tools, other MCP servers' tools, and the folders you grant them. All of it can also be used from a terminal, and other programs can use Tureen's tools over MCP.

Whether you are developing, experimenting, or chatting with local models, Tureen makes it easy to run prompts across multiple local or remote hosts simultaneously.

## Features

<img src="./screenshots/tureen-screenshot.png" alt="Tureen chat with code highlighting"/>

### Hosts and providers

Connect to any mix of local and cloud hosts, and pick a different one in every tab.

- Local servers: Ollama, LM Studio, Ubuntu Inference Manager, and other OpenAI-compatible servers
- [Sign in with ChatGPT](documentation/hosts-and-providers.md#chatgpt) in **Manage Hosts** to use an eligible plan for chats, coding agents and prompt recipes. Read the [privacy notice](documentation/hosts-and-providers.md#chatgpt-privacy-notice) before connecting. The OpenAI host still uses an API key and separate billing.
- Cloud services: Ollama Cloud, OpenAI, Anthropic, Google Gemini, OpenRouter, and the Vercel AI Gateway
- Prompt caching wherever a host takes it, and a model's reasoning carried between turns on ChatGPT, OpenAI, Anthropic, and Google Gemini
- [What Anthropic and Google say they keep](documentation/hosts-and-providers.md#what-each-company-keeps-and-sees) of what you send, from their own pages
- API keys kept in the desktop keyring, never in the database or exports
- Each model's capabilities (vision, tools, thinking) checked before sending
- Pull, inspect, unload, and delete models on Ollama servers; load and unload them on LM Studio

[Read more →](documentation/hosts-and-providers.md)

### Chats and responses

- Multi-turn chats, and single responses for prompt testing
- Image attachments for vision models, including pasting from the clipboard
- PDF attachments for any chat model: as the file to one that reads PDFs, on ChatGPT, OpenAI, Anthropic, Google Gemini, OpenRouter and the Vercel AI Gateway, and as its text to any other
- Web search by the host on OpenAI, Anthropic and Google Gemini, with the sources as links
- Markdown, syntax-highlighted code, and typeset TeX math
- Separate thinking display, generation statistics, and logprobs
- Stop any response and keep the partial answer
- Automatic history with drafts, pinning, full-text search, and Markdown/JSON export

[Read more →](documentation/chats.md)

### Compare models

Send one prompt to 2–4 models at once, on any hosts, and read their answers side by side.

[Read more →](documentation/comparisons.md)

### Model-to-model conversations

Let two models talk to each other for up to 100 rounds, each with its own system prompt and settings, with pause, resume, and retry.

[Read more →](documentation/model-conversations.md)

### Decisions

Ask decision models yes/no, choice, score, and box questions about text, JSON, or images, and see each answer with its probabilities.

[Read more →](documentation/decisions.md)

### Image generation

Generate images from a prompt on OpenAI, OpenRouter, the Vercel AI Gateway, and Google Gemini, with reference images and model settings.

[Read more →](documentation/images.md)

### Knowledge and RAG

- Import text, PDFs, web pages, and images into a local library
- Organize documents into collections and embed them with any host that offers embedding models
- Ground chat answers in your collections, and see exactly which passages were used
- Cosine, Euclidean, or Manhattan similarity, with exact local search through sqlite-vec

[Read more →](documentation/knowledge.md)

### Structured output and tool calling

- Ask for JSON or JSON Schema output and validate it locally
- Test tool calling with your own function definitions and mock results; nothing is ever executed

[Structured output →](documentation/structured-output.md) · [Tool calling →](documentation/tool-calling.md)

### Projects

Keep the sessions, folders, knowledge collections, notes, plans and approval rules of one piece of work together. A project's plan is a document with tasks, which you and its agents write and several agents can work on, each on a task of its own. A project's page says what waits for you, what works, how far each plan is and what the work has cost, and a new session begins with the project's folders, agent, models and instructions. A project grants nothing by itself: folders and approvals are asked about as anywhere.

[Read more →](documentation/projects.md)

### Agents

Give a model a task, and it works on it in turns, calling tools and reading their results until it answers:

- It works with Tureen's own tools: it asks other models for text, decisions and images, searches your knowledge collections and reads their documents, fetches web pages, keeps a page in a collection once you say yes, and uses the tools of outside MCP servers you choose
- Given a working folder, it also works on your files, in folders you grant it: it reads, searches, writes and edits files, runs commands, and uses git
- Save what a tab is set to, its model, instructions, tools and limits, as a named agent, choose it again in a new tab, and move it to another computer as a file
- Every call is checked by your approval settings and rules, and the ones that must be asked about wait for you on a card in the timeline
- Short notes the agent keeps for later sessions, each saved only once you say yes, and yours to read, correct and delete
- Limits on turns, tool calls, cost, and run time, with spending shown as the run works
- Skills, folders of instructions in the Agent Skills form, which the agent reads when a task calls for them: the ones you switch on, wherever other programs keep them, or add from a file or GitHub
- A plan the agent keeps and updates as it goes, which it can write first, reading and changing nothing, for you to approve
- Message the agent while it works, pause and continue, and get a desktop notification when it needs you, has something to tell you, or ends
- The task and its folders are under the run and fold away to one line, and a side pane holds the plan, what the run changed, the notes, the tools and the session's settings

[Agent runs →](documentation/agents.md) · [Planning →](documentation/planning.md) · [Diagrams →](documentation/diagrams.md) · [Skills →](documentation/skills.md) · [Files, commands and git →](documentation/os-agent.md)

### Sub-agents

An agent can start other agents of the same run to work on parts of the task at the same time. Each has its own task, model, and tools, which can be the agent's or fewer, and can be a saved recipe. Its work is grouped in the timeline under the call that started it. Up to eight work at once, and sub-agents in one folder take turns to change files.

[Read more →](documentation/agents.md#sub-agents)

### Files, commands and git

- Folders are granted one by one, each with a trust level you can change: **Read Only**, **Ask Before Writing**, or **Write Without Asking**
- Commands run in a sandbox where one can be started, and only the agent's folders can be changed there; the network is off unless you switch it on for a folder
- Long-running commands are handed back to the agent, which can wait for them, read their output, send them input, or stop them
- A project's `AGENTS.md` is read into the run if you allow it
- What a run changed is shown in one view, file by file, and every change by the file tools can be put back

[Read more →](documentation/os-agent.md)

### Recipes

Save a finished run, or a task with variables, as a recipe and run it again with other values. Run it from a form in the window or from the command line. A sub-agent can also run it. Recipes can be imported and exported as JSON files.

[Read more →](documentation/recipes.md)

### Command line

`tureen` with a command does from a terminal or a script what the window does: `chat`, `decide`, `image`, `run` an agent's task (in a folder with `--folder`, from a saved agent with `--agent`), run a `recipe`, `search` a collection, and list `models`, `hosts`, `tools`, `history`, `settings`, and `rules`. The commands share the window's hosts, settings, and history through Tureen's background service. Approvals are asked on the terminal, `--json` gives output for scripts, and exit statuses are documented. Shell completion and a man page are included.

[Read more →](documentation/command-line.md)

### MCP clients: using outside MCP servers

Add other MCP servers, over stdio or HTTP, and their tools are offered to Tureen's runs beside its own, with the same approval cards, limits, and record. What a server offers to read can be attached to a chat or opened by an agent, and its prompts chosen as you write, once you switch that on for it.

- Test a server and accept its tools one by one; a changed tool must be accepted again
- A trust level for each server and each tool decides when Tureen asks
- Choose which servers' tools each session may use
- Import and export servers in the `mcpServers` form other apps use; secrets are kept in the keyring and never exported
- A stdio server can run in a sandbox, with its network switch
- A server's questions are answered in Tureen's window, and each server has a log

[Read more →](documentation/mcp-client.md)

### Tureen as an MCP server

Editors, coding assistants, and other agents can use Tureen's tools over the Model Context Protocol: list your models, ask one for text, a decision, or an image, search a collection you share and read its documents, view an image, or fetch a web page. They use your hosts and keys, under rules you set for outside clients alone.

- `tureen mcp` over standard input and output, or HTTP on `127.0.0.1` with a token, which is off until you switch it on
- Choose which tools, which models and which collections outside clients may use
- Calls to paid hosts and to web pages are asked about in Tureen's window
- Let a client start a saved agent of yours, in folders you choose; none can until you allow it
- Nothing a client does changes your files or runs a command unless you allow an agent that can

[Read more →](documentation/mcp-server.md)

### On the GNOME desktop

Find your chats from the Activities overview and open images and documents in Tureen with **Open With** in Files. **Quick Ask** is a small window for one question, which a key can open.

[Read more →](documentation/desktop.md)

### The settings file

Export your settings, rules, allowed models, roles, hosts, MCP servers, and granted folders to one JSON file, and import it on another computer. The file never holds a key or any other secret. An import never removes anything: a few settings apply at once, and everything else waits for you to confirm it, change by change.

[Read more →](documentation/settings-file.md)

### A native GNOME app

Built with GTK4 and Libadwaita: adaptive layouts for narrow windows, separate sections for Projects, Chats, Decisions, Images, Agents, and Knowledge, keyboard shortcuts, and 14 interface languages.

See the [full documentation](documentation/README.md) for every feature in detail.

## Build

Tureen can be built and run with [GNOME Builder](https://wiki.gnome.org/Apps/Builder).

1. Open GNOME Builder
2. Click the **Clone Repository** button
3. Enter `https://github.com/jackrabbithanna/tureen.git` in the field **Repository URL**
4. Click the **Clone Project** button
5. Click the **Run** button to start building application

### Flatpak

To build Tureen from a checkout and install it as a Flatpak, add Flathub, then install flatpak-builder and the GNOME 51 SDK and runtime:

```bash
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub org.flatpak.Builder org.gnome.Sdk//51 org.gnome.Platform//51
```

From the root of the checkout, build and install it for your user, then run it:

```bash
flatpak run org.flatpak.Builder --user --install --force-clean --disable-rofiles-fuse \
  ~/.cache/tureen-flatpak-build io.github.jackrabbithanna.Tureen.json
flatpak run io.github.jackrabbithanna.Tureen
```

- `~/.cache/tureen-flatpak-build` is a scratch directory where the application is assembled; any path outside the checkout will do. Downloads and built modules are cached in `.flatpak-builder/` in the checkout, so later builds are faster.
- `--disable-rofiles-fuse` avoids the error "Failure spawning rofiles-fuse", which flatpak-builder often gives when it runs as a Flatpak itself. A `flatpak-builder` installed from your distribution can be used in its place.
- The installed application is also in your application menu. Remove it with `flatpak uninstall --user io.github.jackrabbithanna.Tureen`.
- GNOME Builder runs the application under the same ID and with the same data. Only one instance runs at a time: while Builder's is open, starting the installed one brings Builder's window forward instead. Run `flatpak ps` to see which is running. The installed one uses `org.gnome.Platform`, and Builder's uses `org.gnome.Sdk`.
- Runs from GNOME Builder cannot show images in formats GTK does not read itself, such as the WebP that some image models return: the sandboxed image loader cannot start there. Such an image can still be saved. The installed application shows it.

### Native build and development

To build with Meson outside Flatpak, run the tests, or learn how Tureen is put together, see [Development](documentation/development.md).

## Languages

The interface follows your desktop language. Arabic, German, Greek, Spanish,
French, Hindi, Italian, Japanese, Korean, Portuguese, Swahili, Turkish, Ukrainian,
and Simplified Chinese have complete application catalogs.
See the [translation review and maintenance guide](po/README.md) for coverage,
language selection, review findings, and translation checks.
 
## How Tureen is made

Tureen is designed and directed by its author. Most of its code, tests, translations and documentation are written by AI coding agents, mainly Claude Code, working from written plans. Changes are reviewed and run through automated tests before a release. Not every translation has been read by a native speaker, and corrections are welcome.

## Contribute

The [GNOME Code of Conduct](https://conduct.gnome.org/) is applicable to this project


## License

Tureen is released under the terms of the [GNU General Public License V3](https://www.gnu.org/licenses/gpl-3.0.html).

No warranty provided. No guarantee it does anything at all. Use at your own risk.
