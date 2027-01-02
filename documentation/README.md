# Tureen documentation

User documentation for Tureen, one page per area of the app.

## Getting started

- [Hosts and providers](hosts-and-providers.md): connect Ollama, LM Studio, OpenAI-compatible servers, Ollama Cloud, OpenAI, OpenRouter, the Vercel AI Gateway, Anthropic, and Google Gemini; what each supports; prompt caching; reasoning carried between turns; what each company keeps and sees; API keys; managing models

## Using Tureen

- [Chats and responses](chats.md): the composer and its pages, writing prompts, image attachments, PDFs sent as the file or as its text, drafts, Run Again and Edit, earlier versions of a turn, Chat Settings, reading responses, a declined request, the host's web search, history, search, and export
- [Projects](projects.md): keeping the sessions, folders, collections, notes, plans and approval rules of one piece of work together: a project's page, what a new session of it begins with, moving a session, plans with tasks that several agents work on, starting an agent on a task or to review one, planning something large, rules for one project alone, how several runs behave, `--project` for commands, what is sent to a model and what is not, and what an upgrade does
- [Comparisons](comparisons.md): one prompt, 2–4 models side by side
- [Model-to-model conversations](model-conversations.md): two models talking to each other
- [Decisions](decisions.md): yes/no, choice, score, and box questions for decision models
- [Image generation](images.md): generating images from a prompt
- [Knowledge and RAG](knowledge.md): document collections, embeddings, and sources for chat answers
- [Structured output](structured-output.md): JSON and JSON Schema responses
- [Tool calling playground](tool-calling.md): testing tool use with mock results, what a chat's model reads of a tool's result, and the tools an agent's run keeps to itself
- [Agent runs](agents.md): the Agents section: a model working on a task with Tureen's tools and the host's web search, the tab and its side pane, the instructions, yours for every agent, the notes agents keep between sessions, sub-agents, the plan an agent keeps, approvals, a model the agent names, limits, what a model reads of a tool's result and the run time limit, cost and context, session settings, [saved agents](agents.md#saved-agents) and their files, notifications, and the Activity window
- [Small models on your own computer](small-models.md): what a small context leaves room for, setting the context on Ollama, LM Studio and another server, a PDF on a small model, the built-in Small Model agent, settings by size, what each tool costs, and what a small model does badly whatever is set
- [Planning](planning.md): the plan document an agent writes and the steps it marks, how a session's plan and a project's differ, the three approvals told apart, the Plan panel, the plan window with its versions and your comments, Plan first and approving a plan, a plan carried across a session's runs, what runs while a run plans, tests among it, a model for planning, questions with options, sub-agents' plans, a run that ends with steps left, and the command line
- [Diagrams](diagrams.md): the Mermaid diagrams a model writes, drawn on your computer: where they are drawn, a faulty one, the diagram window, saving one, diagrams in a plan and in a project's files, named diagrams with their versions, a diagram of an agent or a run, `tureen diagram`, and what is kept
- [Skills](skills.md): folders of instructions an agent reads when a task calls for them: where they are found, choosing them, their scripts, the Skill Manager, adding one from a zip, a folder, GitHub or SkillsMP, the check and what it does not see, updates, and a skill the agent writes
- [Files, commands and git](os-agent.md): an agent's run in a working folder: granting folders and their trust levels, a project's AGENTS.md, the file tools, a PDF's text among what they read, and what each gives a model, commands and their sandbox, the network switch, "ask by rule", commands that keep running, the git tool, agents in one folder, a call you type, what a run changed and how to put it back, and the Flatpak's workspace, granted folders and host access
- [Recipes](recipes.md): saving a run or a task to run again with other values, variables, a recipe that works in a folder and its check, a recipe as a sub-agent, import and export, what a recipe may tighten, and the file's format
- [On the GNOME desktop](desktop.md): finding sessions in the Activities overview and its two switches, opening images and documents with Files' Open With, quick ask and its model, Continue in Tureen, and binding a key to it
- [Command line](command-line.md): `tureen` commands from a terminal or a script, a saved agent's run and `tureen agents`, approval, JSON output, exit statuses, the activity, session links and desktop actions, the Flatpak alias, and shell completion
- [MCP server](mcp-server.md): letting editors, assistants and other agents use Tureen's tools over the Model Context Protocol: `tureen mcp` and HTTP, what outside clients may use, letting one start an agent of yours, approval, sessions, and who is trusted
- [Outside MCP servers](mcp-client.md): using the tools of other MCP servers in Tureen's runs: adding a server over stdio or HTTP, testing or connecting to it and accepting its tools, signing in, import and export, trust levels, choosing tools in a session, trusting a tool for chats, a call you type, a server's questions, telling a server the agent's folders, the log, secrets, a stdio server in a sandbox and its network switch, and the Flatpak's limit

## Reference

- [Data and upgrades](data-and-upgrades.md): where data is stored and how database upgrades work
- [The settings file](settings-file.md): carrying your settings, rules, allowed models, roles, hosts, servers and folders to another computer: export, import, and what an import applies at once and what waits for you
- [Development](development.md): native builds, tests, architecture, and benchmarks
- [What to update as new models come out](model-updates.md): the tables and figures the source keeps by hand for particular models and APIs, how to check each without cost, and a prompt to check them all
- [Translations](../po/README.md): language coverage and translation maintenance
