# Tool calling playground

The tool calling playground lets you test how a model uses function tools. You define the tools, the model calls them, and you supply the results by hand. The playground never executes the functions you define or connects to an MCP server, so you can safely test any tool definition. Tools that do run, Tureen's own and those of [outside MCP servers](mcp-client.md), are switched on in the list of the composer's **Tools** page instead.

Tool calling is available in Chat tabs on every host type, for models that support it.

## Trying it out

1. Open **New Chat**, select a tool-capable model, and enable **Use Manual Tools** on the composer's **Tools** page. The definition editor opens automatically when it's empty.
2. Click **Example**, then **Apply**. This loads five coding-harness tools: `list_files`, `read_file`, `search_code`, `replace_in_file`, and `run_command`.
3. Send: **Inspect calculator.py. Its add function subtracts instead of adding. Read the file, fix it with the available tools, then run python3 -m unittest -v and report the test result.**
4. Inspect each call and its argument check. Click **Enter Result…**, supply a mock result, and click **Save Result**.
   - For `read_file`, use the sample file contents below.
   - For a correct `replace_in_file` call, use `{"success":true,"replacements":1}`.
   - For `run_command`, use `{"exit_code":0,"stdout":"","stderr":"Ran 3 tests in 0.001s\n\nOK\n"}`.
5. Click **Continue** after each round. The model receives the original call and your mock result, and can answer or request another tool round. When there are several calls, save a result for each before continuing. Empty strings are valid results when explicitly saved.

Sample contents to supply for `read_file`:

```python
def add(a, b):
    return a - b
```

## Definitions

Definitions use an Ollama-style `tools` array with unique function names and self-contained object parameter schemas. Import and export definitions as JSON so you can reuse them across chats. Applied definitions and saved mock results persist per chat, including chats closed before the first prompt.

## Rounds

- Each continuation uses the currently selected host, model, definitions, thinking, and generation settings. Earlier calls keep their original arguments and validation.
- While a round is pending, supply its results or choose **Cancel Tool Round** before sending another prompt. Cancelling keeps the results you supplied and records cancellation text for unanswered calls; it does not contact the server.
- Reopening a pending round from history never starts a request automatically.
- Incomplete and malformed calls can be inspected but not continued.

## Combining with other features

Text, JSON, and JSON Schema output can all be combined with tools. Final-output validation applies to completed responses without tool calls, and server compatibility errors stay visible. Tool results accept any text and are not constrained by the output schema. Continuations with [knowledge sources](knowledge.md) reuse the same retrieval snapshot.

## What to expect

Tool-capability notices are advisory, so you can test how a server behaves. Model and server support vary: a model may answer without calling a tool, or a server may reject the `tools` parameter.

## On Anthropic and Google Gemini hosts

- **Anthropic** is sent your definitions as they are, and the model chooses whether to call. A chat begun on another host can go on here: each call's id is made to fit what the host takes as it is sent, and the history keeps the ids as they were.
- **Google Gemini** is sent your definitions as they are; one the host refuses fails the request in the host's words, which name the field. Each call must go back with the model's reasoning, which Tureen keeps for it (see [Reasoning carried between turns](hosts-and-providers.md#reasoning-carried-between-turns)); where the host refuses a request for it, the request is sent once more with the calls written as text.

## Results of Tureen's tools in a chat

What a chat's model reads of one result of a tool that runs, Tureen's own or an outside server's, follows the context the model is loaded with, as an agent's does, by the same two settings in Preferences, on the **Tools** page under **Tool Result Limits**: **Tool result share of the context (%)** and **Maximum tool result (tokens)** (see [Limits](agents.md#limits)). Where neither the host nor you say what context the model has, it follows the **Assumed Context Size (tokens)** set on the same page, under **Reply Limits**. On Ollama nothing is assumed: where the context is not known, it is 4,096 tokens, or the maximum where that is lower.

- **A result too large** to read whole is kept under a handle, such as `text#1`, and the model is given what fits and a note on how to read the rest.
- **Read Stored Result** (`read_result`) reads such a result a page at a time, or, where it has headings, one section at a time. In a chat it is off until you switch it on on the composer's **Tools** page, as each of Tureen's tools is but **Fetch Web Page**, which a new chat has on, with the host's [web search](chats.md#web-search-by-the-host). While it is off, the note tells the model to put the result into a later call's text instead.
- **Find Tools** (`find_tools`), in a chat with more outside tools than are sent at once (see [Choosing tools in a session](mcp-client.md#choosing-tools-in-a-session)), gives the tools that matched best, whatever the model, which it then calls through **Call Tool** (`call_tool`). Where a tool's whole definition does not fit what a small model reads, it gives the tool's name and as much of its description as fits, without its parameters, and the model asks again by that name alone, which gives that one tool. A definition too long even then is kept under a handle, where **Read Stored Result** is on. A call whose arguments do not fit is answered with what is wrong and the tool's parameters.

## Rounds of Tureen's tools in a chat

A chat's model may call Tureen's tools twenty times in one turn: **Rounds of tool calls in a chat** (`limits.chat_tool_rounds`), under **Run Limits** on the **Tools** page of Preferences, from 1 to 50. At the limit the turn ends, **Stopped after 20 rounds of tool calls.** Empty, the row says **Unlimited** and the rounds are not counted. **Maximum tool calls** then asks at its own count, where you set one: it is **Unlimited** unless changed. With both empty, a turn that goes on calling tools ends by its answer, by the **Cost budget** where one is set, or by **Stop**: the rules for stuck runs and the **Run time limit** are for agents' runs. While the rounds are unlimited and no budget is set, the row warns: **No cost budget is set. With no limit here, a chat’s turn ends only by its answer, Maximum tool calls or Stop. A cost budget counts nothing on a host that gives no price.**

## Tools an agent's run keeps to itself

A few tools work on the agent's run that calls them, not on anything outside it, so they are in no list a chat, `tureen tools list` or a program that uses [Tureen's MCP server](mcp-server.md) sees: **Keep a Plan** (`update_plan`), which keeps the agent's plan, **Write a Plan** (`write_plan`), which writes it as a document, **Draw a Diagram** (`draw_diagram`), which draws a [diagram under a name](diagrams.md#named-diagrams) and keeps its versions, **Ask a Question** (`ask_user`), with which it asks you to choose, **Create a Skill** (`create_skill`), with which it writes a skill for Tureen's library, and the five tools of sub-agents, from **Start a Sub-agent** (`spawn_agent`) to **List Sub-agents** (`list_agents`), which start other agents of the same run and work with them. Outside an agent's run there is no plan to keep, nobody to ask, no skill to write and no agent to start, and `tureen tools call` with one of their names ends in words. The tools that load and read [skills](skills.md#how-a-run-uses-a-skill), `load_skill`, `read_skill_resource` and `search_skills`, are offered only to a run that has skills, and are in no list at all. **Read Project Plans** (`project_plans`), which reads the plans kept with a [project](projects.md), is offered only to an agent's run and a chat's turn that began in the project, and is a switch of the tab only there. An agent's run is given three more with the same switch: **Write Project Plan** (`write_project_plan`), which makes a plan or changes its document, **Update Project Tasks** (`update_project_tasks`), which changes its tasks, and **Draw Project Diagram** (`draw_project_diagram`), which draws [diagrams that belong to the project](diagrams.md#diagrams-of-a-project). Its sub-agents have none of the three, nor has a recipe. In the same way, `command` (**Running Commands**), beside `shell` in a run with a working folder, works only on the commands its own run kept running. See [The plan](planning.md#the-plan), [Questions with options](planning.md#questions-with-options), [Sub-agents](agents.md#sub-agents) and [Commands that keep running](os-agent.md#commands-that-keep-running).
