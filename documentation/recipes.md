# Recipes

A recipe is an [agent run](agents.md) saved to be run again with other values. Recipes are kept in Tureen's database, listed in the **Agents** section, moved between computers as JSON files, and run from the window or with [`tureen recipe`](command-line.md#recipe).

## The two forms

- **Steps**: fixed tool calls, replayed in order with no model. Each step is one call with its arguments, which may hold the recipe's variables and the results of earlier steps.
- **Prompt**: a task with variables, which the orchestrator works on as an agent's run does, under the recipe's tools and limits.

A recipe has one form or the other, never both. A run of either is checked by the same approval settings, rules, limits and allowed models as any agent's run: a step's call is asked about as a model's call is, not as a call you typed.

A prompt recipe that names one of the tools for files and commands is [a recipe that works in a folder](#a-recipe-that-works-in-a-folder): it works on files in a folder you choose when you run it, and may have [a check](#the-check), a command that must pass before its run completes.

## Variables

A variable is a value given each time the recipe runs, written `{{name}}` where it is used: in a step's arguments, or in the prompt and the system prompt.

| Type | Value | Default |
| --- | --- | --- |
| `text` | Any text, an empty one too | Optional |
| `number` | A number | Optional |
| `yes_no` | Yes or no | Optional |
| `choice` | One of its choices, which the recipe lists | Optional, one of the choices |
| `file` | A file sent with the run | Never, so that a recipe never reads a file its author chose |

A variable with no default must be given a value. In a step, an argument whose whole value is one placeholder takes the variable's value with its type: `{"count": "{{count}}"}` sends a number. Inside other text, the value is put in as text. A file variable is sent as the file itself in a step, and is named by its file's name in a prompt; a prompt's file that is a PDF goes to the model as a document, so its model must read documents (see [Attaching a PDF](chats.md#attaching-a-pdf)). On an Anthropic host the run's replies then say which pages they cite (see [Citations](chats.md#citations)), unless the recipe asks for structured output.

A step can also use what an earlier step made, by its handle: `{{text#1}}` in text puts in the first text this run's steps stored, and `{"ref": "image#1"}` as a value passes the first image. To send such braces as they are, write `{{=text#1}}`, which the step sends as `{{text#1}}`. A recipe's handles count only what its own steps stored, whatever the session held before.

## Making a recipe in the window

### Save Run as Recipe

In an Agents tab, **Save Run as Recipe…** saves the newest run's calls as a steps recipe. It is offered for a run that has ended with at least one call that succeeded: each such call, in order, becomes a step with its arguments as they were written.

The dialog asks for a **Name** and a **Description**, and lists the steps. Each step opens to show its arguments; a switch beside an argument (**Make … a variable**) turns its whole value into a variable, with a **Variable name** and a **Label**. The variable's type is the value's, and its default is the value it had. Text, a number, yes or no, and a file passed by its handle can be variables; an object, a list, and text that names a handle cannot.

A run cannot be saved as steps, and the dialog says why, when:

- a step uses a handle that no saved step made (a call that failed, an earlier run's result, a file sent with the run, or a [skill](skills.md)'s file), unless the argument that names it is made a variable;
- an argument holds `{{word}}` as the model wrote it, which a recipe would read as a variable, unless that argument is made a variable;
- the run's calls were themselves filled in from a recipe's steps;
- the run worked in a folder: **Save Run as Recipe…** is off there, and says why: **A run that worked in a folder is not saved as steps: a recipe’s fixed steps write no file and run no command. Save Task as Recipe saves its task instead.**

Braces the run sent unchanged, such as `{{text#1}}` in a text about handles, are saved as `{{=text#1}}`, so that the recipe sends the same. A tool the agent found among many and called through **Call Tool** is saved as a step of that tool, and the searches are not saved (see [Choosing tools in a session](mcp-client.md#choosing-tools-in-a-session)).

A `role` argument of a Tureen tool is saved as a role the recipe uses, with no model bound. Choice variables cannot be made in this dialog: edit the exported JSON to make one.

### Save Task as Recipe

**Save Task as Recipe…** saves the task written in the tab as a prompt recipe, with the tools switched on, the session's own settings and allowed models, and its roles with no model bound. Edit the **Prompt** and the **System prompt** in the dialog, and write `{{name}}` wherever a value is to be given when the recipe runs: each one becomes a variable, given a **Label**, a **Type** (Text, Number, Yes/No or File) and a **Default**. **Asking and limits** sets the recipe's **Maximum turns**, **Maximum tool calls**, **Cost budget**, **Run time limit** and when to ask for each class of call.

**Save Task as Recipe…** saves the tools switched on, but not **Web search by the host** while the tab's tools are as a new tab has them. So with one of **Files and Commands** on, as in a tab that **New Agent** opened, it saves [a recipe that works in a folder](#a-recipe-that-works-in-a-folder), with the file and command tools among its tools. Switch **Files and Commands** off under **Tools** in the tab's side pane first for a recipe that works in no folder. The working folder is never saved: a recipe that works in a folder is given its folder each time it runs. It saves no check: see [The check](#the-check).

Before anything is kept, the recipe is checked, and what the checks find is shown by field. A name another recipe has, whatever its case, is one of the findings.

## Running a recipe

While recipes exist, the Agents sidebar has a **Recipes** section listing them by name, with their form and description. Click a recipe, or choose **Run** from its menu, to open it in an Agents tab of its own:

- **Variables**: a row for each, by its type: an entry for text and numbers, a switch for yes or no, a list for a choice, and **Choose File…** for a file (at most 64 MiB). A text or number left empty takes the recipe's default, or the run is refused naming the variable.
- **Roles**: each role the recipe uses. One the recipe binds says **Bound by the recipe**. For the others, choose a model here, or keep the binding from Preferences, which the row names. A model chosen here is kept as the session's own.
- **Tools**: the tools the recipe needs. A tool it needs that is switched off in the session is said, and **Run** waits; nothing switches it on for you. An [outside MCP server's tool](mcp-client.md) that is off, not accepted or gone is said with which of these it is.
- **Tightens** and **Changes**: what the recipe sets that differs from your settings (see [What a recipe may change](#what-a-recipe-may-change)).

Then click **Run**. The run is drawn as an agent's run: a steps recipe's steps are headed **Step 1: …**, **Step 2: …** with the tool's title, and a prompt's turns as **Turn 1**, **Turn 2**. A steps recipe takes no message while it runs; **Pause** stops it between steps.

A prompt recipe needs a model for the role `orchestrator`, from the recipe, from this form, or from Preferences: until it has one, the form says so and **Run** waits. A recipe changed by another window or a command since its form was shown is shown again as it is now, and not run.

A recipe's run has thinking off. Its tools are the session's, or where the session chose none, those a new tab has, narrowed to the recipe's own list when it has one; only a recipe that works in a folder has the file and command tools among them. Its roles and allowed models apply to every call it makes. A recipe's run never has the [plan](planning.md#the-plan) or the tools of [sub-agents](agents.md#sub-agents): a recipe cannot name them.

## A recipe that works in a folder

A recipe works in a folder where its `tools` name one of the tools for files and commands, `ls`, `find`, `grep`, `read`, `write`, `edit`, `export_diagram`, `shell`, `command` or `git`, or where a file from an earlier version has the `preset` `agent`. It is run as an agent's run with a [working folder](os-agent.md#a-run-in-a-folder) is: its model works in a folder of yours with the tools that list, search, read, write and edit files, run commands and use git, under the same approval, sandbox, folder trust levels and **Folders** settings as any run in a folder. It is a prompt recipe: steps that name one of those tools are refused, since fixed steps write no file and run no command. A recipe that names none of them, or no tools at all, works in no folder: its run is given none, and has Tureen's other tools.

- **No field of the file names a folder.** The folder is chosen each time the recipe runs, so a file cannot grant itself one, and a path means nothing on another computer. A field such as `folder` or `path` is refused as one a recipe does not have.
- **In the window,** the recipe's tab has **Working Folder** and **Further Folders** under its form, and **Run** waits until a working folder is chosen: **Choose a working folder: this recipe works in one of the granted folders.** The folder is sent with the run and kept nowhere.
- **From a command,** `tureen recipe run NAME --folder PATH`, with `--allow-folder` for further folders, as `tureen run --folder` takes them: a folder no grant holds is asked about on the terminal for that run only (see [recipe](command-line.md#recipe)).
- **Its tools** are those a run with a working folder has on this installation, narrowed by the recipe's `tools`. The window names them by their titles, such as **Run Command**.
- **Its model is told** Tureen's rules, the roles and models it may use and the folder's own rules, then the recipe's `system` in place of the agent's instructions.
- **It only tightens.** As for any recipe, its settings may make asking more frequent and limits lower, and nothing else: it cannot switch off **Contain commands** or **Hide the home folder from commands**, and nothing in it sets a folder's trust level. In an **Ask Before Writing** folder, its first change is asked about as any run's there.

**What it changes** is shown wherever a file's effect is shown, before it is imported, in its form, when it is saved, and by `tureen recipe show`, `import` and `run --explain`: under **Changes**, **Works in a folder you choose, with the agent’s file and command tools**, then its check, if it has one.

A recipe saved from a tab with the file tools on names every tool that tab had on, `git` among them, and a recipe does not run where one of its tools is not offered here, such as the Flatpak without host access, which has no git tool. Remove such a tool from the file's `tools` to run it there.

## The check

A recipe that works in a folder may have a check: a command Tureen runs in the working folder once the model has answered, which must end with exit status 0 for the run to complete. A check that runs the project's tests holds the model to work that passes them.

```json
"check": {"command": "python3 -m unittest discover -s tests", "tries": 2}
```

- **`command`** is one line, at most 500 characters. It is never filled: a placeholder or a handle in it is refused, so that no value given when the recipe runs becomes part of a command line.
- **`tries`**, from 1 to 3 and 1 without it, is how many times a failing check is given back to the model to fix the work. The command runs at most once more than that.
- **Refused before it is kept,** with nothing run: a command on Tureen's list of blocked commands, a `git` command that would change a repository, a check in a recipe that works in no folder, and a check where the recipe's `tools` leave out `shell`, which runs it. A kept recipe is checked again each time it runs.

**How it runs.** Once the model has answered, and the answer fits `result` where there is one, Tureen runs the command as a call of the `shell` tool, in the working folder. It is decided as a model's command is: the same approval, command rules, sandbox, log and limits. Its card, and its question on a terminal, are marked **The recipe’s check**, with **The recipe’s check: Tureen runs it in the working folder once the model has answered, and the run completes only when it passes.**, and its step is headed **The recipe’s check, run 1**. `--yes` never answers a command.

- **Exit status 0:** the run completes.
- **Any other:** the model is told that the check failed, with the command, its exit status and the end of its output, and to fix the work; when it answers again, the check runs again. After `tries` such turns, one more failure fails the run: **The recipe’s check failed: … ended with exit status …**, with the command's output.
- **Not run:** a check refused, declined on its card, not answered, out of time, or that could not start fails the run at once, **The recipe’s check did not run, so the run failed: …**. It is never taken as passed, and never given back to the model.

**A run with a check completes only when its last check passed.** An ending that would complete the run without an answer of the model's, such as a limit reached with **Finish Here** or with nobody there, a run stuck repeating its calls or a full context, runs the check once first: passed, the run completes as that ending would; otherwise it fails, and the model is not asked to fix the work. With the cost budget spent, no further call may run, the check included, and the run fails: **The run reached the limit … before its recipe’s check could run, so the run failed.** A stopped run runs nothing.

**What it changes** is said under **Changes**, after the folder's line: **When the run ends, runs this command in the folder: …**, and with `tries` over 1, **If it fails, the model is told and may fix the work, up to 2 times, before the run fails.**

**The window has no editor for a check.** **Save Task as Recipe…** saves none. To add one, export the recipe, add `check` to the file, give it another `name` or delete the kept one, and import it: the import dialog shows the command before anything is kept.

## A recipe as a sub-agent

A [sub-agent](agents.md#sub-agents) can run a saved recipe in place of a task: the orchestrator names the recipe and gives its variables, and the recipe runs as another agent of the run, with its own prompt, instructions, tools and model.

- **Which recipes.** Those the session chooses. Under **Sub-agents** in the tab's side pane, while **Sub-agents** is on, **Recipes sub-agents may run** lists the saved recipes, each with a switch. Only a prompt recipe can run as a sub-agent. A recipe that works in a folder runs only in a run with a working folder, in the run's folders; one that works in no folder runs in any run, given no folder. One that cannot run under the session is listed greyed out with why: **A list of steps cannot run as a sub-agent.**, **It works in a folder, and runs only where a working folder is chosen.**, **It needs the tool …, which is not on.**, **It no longer passes its checks.** or **No model is bound to its role orchestrator.** The orchestrator is told the recipes chosen, with their descriptions and variables; one deleted since is left out.
- **It only narrows what the run may do.** Its tools are the recipe's own, each one the session must have on, or where the recipe names none, the session's, but the file and command tools for a recipe that works in no folder. Its model is the one bound to its role `orchestrator`, one the run may use, and its roles and allowed models narrow the run's. Its settings tighten the run's, **Maximum turns** among them; **Maximum tool calls**, **Cost budget** and **Run time limit** stay the run's, counted over every agent, whatever the recipe says. It cannot start sub-agents of its own, and has no plan.
- **Its variables** are the orchestrator's to give, and are checked as when you run the recipe. A file variable is a handle of the session, such as `text#1`, or, for a recipe that works in a folder, a path, decided as a `read` of it would be: a path outside the run's folders, or a file that may hold secrets, is asked about.
- **What the orchestrator gets** is its answer, as from any sub-agent. Where the recipe has a `result`, the answer is read as JSON and checked against it, and an answer that does not fit fails the sub-agent. Its [check](#the-check) runs as it does for the recipe run alone, and a check that still fails after its tries fails it too. A sub-agent that fails is told to the orchestrator, and the run goes on.
- **In the timeline,** its group is headed by its own name and the recipe's.

## Import and export

The menu of a recipe in the sidebar has **Rename…**, **Export…** and **Delete…**. **Export…** saves the recipe's document as a `.json` file, offered under the recipe's name. **Import Recipe…**, in the **Import…** menu at the top of the Agents sidebar, reads such a file. Recipes are not in [the settings file](settings-file.md): each moves in a file of its own, as a [saved agent](agents.md#export-and-import) does.

Import shows what the file holds before anything is kept: its name, form, description, prompt or steps, variables, tools and roles, and what it would tighten and change; then **Import** keeps it. A file that is not text in UTF-8, is not JSON, is not a JSON object, or is larger than 1024 KiB is refused in words. A file that fails the checks shows each finding by its field, and cannot be imported.

The checks refuse:

- a format other than 1, or a format later than this version of Tureen reads;
- a field a recipe does not have, at the top or inside a variable or a step;
- a name that is empty, longer than 100 characters, more than one line, begins or ends with a space, or is not in Unicode's composed form (NFC);
- a variable whose name is not letters, digits and `_` (beginning with a letter or `_`, at most 64), that is named twice, that has no known type, a default that does not fit its type, a default for a file, or a choice with no list of choices;
- a variable used and not declared, or declared and never used;
- a placeholder inside a handle's braces, in a `{"ref": …}`, or in an object's key;
- steps and a prompt together, or neither; empty steps; a system prompt with steps;
- a step's tool that does not exist or is not among the recipe's `tools`; a step's arguments that do not fit its tool (checked at load when they hold no placeholder or handle, and at run time otherwise); a handle no earlier step can have made;
- a speed: a recipe runs at standard [speed](agents.md#speed), and may not ask for Fast, which costs about twice as much;
- a setting looser than the settings below it, an allowed model the settings do not allow, a role that does not exist or is bound to a model the recipe may not use, and a host that does not exist;
- a `result` that is not a JSON Schema, and a `whenUnattended` other than `refuse` or `fail`;
- a `preset` other than `conductor` or `agent`; steps in a recipe that works in a folder;
- a `check` as [The check](#the-check) says;
- a hidden character anywhere in the recipe: direction marks and overrides, zero-width characters, controls other than tab and line break, and the like. An emoji's joiner is allowed between emoji, except in a name, a label or a choice;
- what JSON cannot hold, nesting deeper than 32 levels, and the limits in [Sizes](#sizes).

At most 50 findings are shown, then one more saying there are more.

A recipe is checked for the kind of run that loads it: the window's checks compare it with the settings an agent run from the window has, and a command's with the settings commands have. A recipe that passes in the window can be refused by `tureen recipe run` when commands have stricter settings. A kept recipe is checked again each time it runs.

## What a recipe may change

A recipe is a layer of settings over the session's: it may only make a run stricter. It never loosens a setting, never widens the models a run may use, and never adds a tool to those its run has: its `tools` only narrows them.

- **`settings`** may hold the settings a session may set: every limit of the table in [Limits](agents.md#limits) but **Model for Compact**, which only you set, as you do the [four more instructions](agents.md#four-more-instructions) an agent is sent, **Rounds of tool calls in a chat**, **Autocompact in chats**, and when to ask for **Paid hosts**, **Reading**, **Writing files**, **Running commands**, **Network access** and **Web search by the host**. A limit may only be lowered and asking may only be made more frequent (Allow Without Asking, then Ask Once per Run, then Ask Every Time). A recipe may not say that a limit is none: `null` for **Maximum turns**, **Maximum tool calls** or **Rounds of tool calls in a chat** is refused where your setting is a number, as a higher number is: **limits.max_turns can only be made stricter here.** Where your setting is empty, **Unlimited**, any number lowers it: so it is for **Maximum turns** and **Maximum tool calls** in the window until you set them, and a recipe that names 200 turns runs there, but not from a terminal, whose limit is 50. **Tool calls at once**, **Agents at once** and every limit under **Reply Limits**, **Tool Result Limits**, **Skill and Instruction Limits** and **Compact Limits** have no direction: the recipe's value replaces yours. For **Maximum reply length**, a recipe's empty value (`null`) is automatic, worked out for each model, and shows as **Automatic** under **Changes**; 0 sends no cap; a number is a fixed cap (see [Limits](agents.md#limits)).
- **`allowedModels`** may only narrow the models the run may use.
- **`tools`** may only narrow the tools the session has switched on. The host's web search is on by default for an agent, but not for a recipe: a recipe that names no tools does not gain it. It may name it, `web_search`, like any tool: it is used only where the session has it on and the model's host can search (see [Web search by the host](agents.md#web-search-by-the-host)).

The form and the import dialog list under **Tightens** each setting the recipe makes stricter, with the value it replaces (**5, was 50**), the models it narrows to, and the tools when they leave out one the session has; under **Changes**, each setting it only replaces with another value, and, for a recipe that works in a folder, that it works in a folder you choose, and its check. A setting the recipe gives the same value it would replace is under neither.

## The answer and `result`

A steps recipe's answer is the text its last step gave. A prompt's is the model's last reply that said something.

`result` is a JSON Schema the answer must fit. The answer is read as JSON and checked when the run ends with an answer of its own; one that does not fit fails the run, with the answer kept. A run that ended at a limit, stuck, with its context full or with a question unanswered is not checked, and says so. Because the answer is read as JSON, a plain reply never fits: a `result` of `{"type": "string"}` refuses an answer like `Paris`, which fits only when it is written as a JSON string, `"Paris"`. Use `result` for answers that are JSON objects, arrays or numbers.

## With nobody to ask: `whenUnattended`

In the window a call that must be asked about waits for an answer. A recipe run from a command with no terminal, and without `--ask-window`, has nobody to ask, and neither has a question that is closed at once because no window is open and no notification could be sent. `whenUnattended` says what follows then:

- **`refuse`** (the default): the call is refused. A prompt's model reads the refusal and goes on; a steps recipe ends failed at that step. A limit nobody can raise ends the run, completed, at the limit.
- **`fail`**: the run fails at once, at a call or at a limit.

A [check](#the-check) that would be asked about with nobody there fails the run, with either value: a check is never refused and then passed over.

[Running on a schedule](command-line.md#running-on-a-schedule) shows how this and `--yes` work together for cron and systemd timers.

## The file: format 1

A recipe's file is one JSON object:

| Field | Needed | What |
| --- | --- | --- |
| `format` | Yes | `1` |
| `name` | Yes | One line, at most 100 characters; unique among your recipes, whatever its case |
| `description` | No | Text |
| `preset` | No | Not written any more; read where a file from an earlier version holds it: `conductor`, or `agent`, which makes it a recipe that works in a folder |
| `variables` | No | A list of `{name, type, label?, default?, choices?}`; `choices` for a `choice` only |
| `roles` | No | An object of role names, each `{"hostId": …, "model": …}` or `null` for no model |
| `settings` | No | An object of setting keys and values (see [What a recipe may change](#what-a-recipe-may-change)) |
| `allowedModels` | No | A list of `{"hostId": …, "model": …}`; `model` `null` for any model on the host, both `null` for any host |
| `tools` | No | A list of tool names, as [`tureen tools list`](command-line.md#tools) gives them |
| `skills` | No | With a `prompt` only: a list of the names of [skills](skills.md#how-a-run-uses-a-skill) the run is offered, those that are on here; none where it is left out |
| `steps` | One of these | A list of `{"tool": NAME, "args": {…}}` |
| `prompt`, `system` | One of these | The task, and an optional system prompt that takes the place of the orchestrator's instructions |
| `result` | No | A JSON Schema the answer must fit |
| `check` | No | For a recipe that works in a folder: `{"command": …, "tries": …}`, see [The check](#the-check) |
| `whenUnattended` | No | `refuse` (the default) or `fail` |

Host ids are your Tureen's own, so a recipe that binds a role or names allowed models may need them changed before it can be imported on another computer. A [saved agent](agents.md#export-and-import) has the same limit.

A steps recipe:

```json
{
  "format": 1,
  "name": "Short summary",
  "description": "Summarises a text, then gives it a title.",
  "variables": [
    {"name": "source", "type": "text", "label": "Text to summarise"},
    {"name": "lines", "type": "number", "label": "Lines", "default": 3}
  ],
  "roles": {"writer": null},
  "settings": {"limits.max_tool_calls": 5},
  "steps": [
    {"tool": "generate_text", "args": {"role": "writer", "prompt": "Summarise this in {{lines}} lines:\n\n{{source}}"}},
    {"tool": "generate_text", "args": {"role": "writer", "prompt": "Give this summary a title of five words or fewer:\n\n{{text#1}}"}}
  ]
}
```

A prompt recipe:

```json
{
  "format": 1,
  "name": "Picture check",
  "variables": [
    {"name": "subject", "type": "text", "label": "Subject"},
    {"name": "style", "type": "choice", "label": "Style", "choices": ["photo", "drawing"], "default": "photo"}
  ],
  "tools": ["list_models", "generate_image", "decide"],
  "settings": {"limits.max_turns": 6, "limits.cost_budget": 0.5},
  "prompt": "Make one {{style}} of {{subject}}, then ask a decision model whether it shows {{subject}}. Answer with a JSON object with the image's handle as \"image\" and the answer as \"shows\".",
  "system": "Work in as few turns as you can.",
  "result": {"type": "object", "required": ["image", "shows"]},
  "whenUnattended": "fail"
}
```

A recipe that works in a folder, with a check:

```json agent
{
  "format": 1,
  "name": "Make the tests pass",
  "description": "Fixes the code in the folder until its tests pass.",
  "variables": [
    {"name": "module", "type": "text", "label": "Module"}
  ],
  "tools": ["ls", "find", "grep", "read", "edit", "write", "shell"],
  "settings": {"limits.max_turns": 10},
  "prompt": "The tests of {{module}} fail. Read them and the code, then change the code so that they pass. Do not change the tests.",
  "check": {"command": "python3 -m unittest discover -s tests", "tries": 2}
}
```

Run with `tureen recipe run "Make the tests pass" --var module=parser --folder ~/projects/site`, or from its tab with a working folder chosen, it works in that folder, and completes only once `python3 -m unittest discover -s tests` passes there.

## Sizes

| What | Most |
| --- | --- |
| A recipe, as JSON | 256 KiB |
| Steps | 100 |
| Variables | 50 |
| Choices of one variable | 100 |
| Tools, allowed models, roles | 100 each |
| Skills | 64 |
| A name, a label, a choice | 100 characters |
| A check's command | 500 characters, one line |
| A check's tries | 3 |
| Nesting | 32 levels |
| The values given for one run, as JSON | 64 KiB |
| A file given for a file variable | 64 MiB |

## Not built yet

- **Run again** from the history: a recipe's run reopened from the sidebar is a plain Agents tab. Run the recipe from the **Recipes** section instead.
- Running a recipe yourself inside an agent session that is already open: a recipe runs in a tab of its own, or as a [sub-agent](#a-recipe-as-a-sub-agent) the orchestrator starts.
- Choosing a host and model for a recipe's run: a prompt recipe always uses the model bound to `orchestrator`, and `tureen recipe run` takes no `--host` or `--model`.
- An editor for a recipe's steps beyond naming variables, or for its check: export the JSON, edit it and import it again.
- A recipe of fixed steps with the tools for files and commands, a form with some steps fixed and a prompt for the rest, recipes that call other recipes, branches and loops, and a date variable.
- A recipe of fixed steps as a sub-agent, and a recipe whose run starts sub-agents.
- Searching the **Recipes** section from the sidebar's search.
- Running from cron or a systemd timer while logged out, or with lingering, has not been tried; see [Running on a schedule](command-line.md#running-on-a-schedule).
