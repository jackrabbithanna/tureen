# Recipes

A recipe is an [agent run](agents.md) saved to be run again with other values. Recipes are kept in Tureen's database, listed in the **Agents** section, moved between computers as JSON files, and run from the window or with [`tureen recipe`](command-line.md#recipe).

## The two forms

- **Steps**: fixed tool calls, replayed in order with no model. Each step is one call with its arguments, which may hold the recipe's variables and the results of earlier steps.
- **Prompt**: a task with variables, which the orchestrator works on as an agent's run does, under the recipe's tools and limits.

A recipe has one form or the other, never both. A run of either is checked by the same approval settings, rules, limits and allowed models as any agent's run: a step's call is asked about as a model's call is, not as a call you typed.

## Variables

A variable is a value given each time the recipe runs, written `{{name}}` where it is used: in a step's arguments, or in the prompt and the system prompt.

| Type | Value | Default |
| --- | --- | --- |
| `text` | Any text, an empty one too | Optional |
| `number` | A number | Optional |
| `yes_no` | Yes or no | Optional |
| `choice` | One of its choices, which the recipe lists | Optional, one of the choices |
| `file` | A file sent with the run | Never, so that a recipe never reads a file its author chose |

A variable with no default must be given a value. In a step, an argument whose whole value is one placeholder takes the variable's value with its type: `{"count": "{{count}}"}` sends a number. Inside other text, the value is put in as text. A file variable is sent as the file itself in a step, and is named by its file's name in a prompt.

A step can also use what an earlier step made, by its handle: `{{text#1}}` in text puts in the first text this run's steps stored, and `{"ref": "image#1"}` as a value passes the first image. A recipe's handles count only what its own steps stored, whatever the session held before.

## Making a recipe in the window

### Save Run as Recipe

In an Agents tab, **Save Run as Recipe…** saves the newest run's calls as a steps recipe. It is offered for a run that has ended with at least one call that succeeded: each such call, in order, becomes a step with its arguments as they were written.

The dialog asks for a **Name** and a **Description**, and lists the steps. Each step opens to show its arguments; a switch beside an argument (**Make … a variable**) turns its whole value into a variable, with a **Variable name** and a **Label**. The variable's type is the value's, and its default is the value it had. Text, a number, yes or no, and a file passed by its handle can be variables; an object, a list, and text that names a handle cannot.

A run cannot be saved as steps, and the dialog says why, when:

- a step uses a handle that no saved step made (a call that failed, an earlier run's result, or a file sent with the run), unless the argument that names it is made a variable;
- an argument holds `{{word}}` as the model wrote it, which a recipe would read as a variable, unless that argument is made a variable;
- the run's calls were themselves filled in from a recipe's steps.

A `role` argument of a Tureen tool is saved as a role the recipe uses, with no model bound. Choice variables cannot be made in this dialog: edit the exported JSON to make one.

### Save Task as Recipe

**Save Task as Recipe…** saves the task written in the tab as a prompt recipe, with the tools switched on, the session's own settings and allowed models, and its roles with no model bound. Edit the **Prompt** and the **System prompt** in the dialog, and write `{{name}}` wherever a value is to be given when the recipe runs: each one becomes a variable, given a **Label**, a **Type** (Text, Number, Yes/No or File) and a **Default**. **Asking and limits** sets the recipe's **Maximum turns**, **Maximum tool calls**, **Cost budget** and when to ask for each class of call.

Before anything is kept, the recipe is checked, and what the checks find is shown by field. A name another recipe has, whatever its case, is one of the findings.

## Running a recipe

While recipes exist, the Agents sidebar has a **Recipes** section listing them by name, with their form and description. Click a recipe, or choose **Run** from its menu, to open it in an Agents tab of its own:

- **Variables**: a row for each, by its type: an entry for text and numbers, a switch for yes or no, a list for a choice, and **Choose File…** for a file (at most 64 MiB). A text or number left empty takes the recipe's default, or the run is refused naming the variable.
- **Roles**: each role the recipe uses. One the recipe binds says **Bound by the recipe**. For the others, choose a model here, or keep the binding from Preferences, which the row names. A model chosen here is kept as the session's own.
- **Tools**: the tools the recipe needs. A tool it needs that is switched off in the session is said, and **Run** waits; nothing switches it on for you. An [outside MCP server's tool](mcp-client.md) that is off, not accepted or gone is said with which of these it is.
- **Tightens** and **Changes**: what the recipe sets that differs from your settings (see [What a recipe may change](#what-a-recipe-may-change)).

Then click **Run**. The run is drawn as an agent's run: a steps recipe's steps are headed **Step 1: …**, **Step 2: …** with the tool's title, and a prompt's turns as **Turn 1**, **Turn 2**. A steps recipe takes no message while it runs; **Pause** stops it between steps.

A prompt recipe needs a model for the role `orchestrator`, from the recipe, from this form, or from Preferences: until it has one, the form says so and **Run** waits. A recipe changed by another window or a command since its form was shown is shown again as it is now, and not run.

A recipe's run has thinking off. Its tools are the session's, narrowed to the recipe's own list when it has one, and its roles and allowed models apply to every call it makes.

## Import and export

The menu of a recipe in the sidebar has **Rename…**, **Export…** and **Delete…**. **Export…** saves the recipe's document as a `.json` file, offered under the recipe's name. **Import Recipe…**, the button at the top of the Agents sidebar, reads such a file.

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
- a setting looser than the settings below it, an allowed model the settings do not allow, a role that does not exist or is bound to a model the recipe may not use, and a host that does not exist;
- a `result` that is not a JSON Schema, and a `whenUnattended` other than `refuse` or `fail`;
- a hidden character anywhere in the recipe: direction marks and overrides, zero-width characters, controls other than tab and line break, and the like. An emoji's joiner is allowed between emoji, except in a name, a label or a choice;
- what JSON cannot hold, nesting deeper than 32 levels, and the limits in [Sizes](#sizes).

At most 50 findings are shown, then one more saying there are more.

A recipe is checked for the kind of run that loads it: the window's checks compare it with the settings an agent run from the window has, and a command's with the settings commands have. A recipe that passes in the window can be refused by `tureen recipe run` when commands have stricter settings. A kept recipe is checked again each time it runs.

## What a recipe may change

A recipe is a layer of settings over the session's: it may only make a run stricter. It never loosens a setting, never widens the models a run may use, and never switches a tool on.

- **`settings`** may hold the settings a session may set: the limits **Maximum tool calls**, **Maximum turns**, **Cost budget**, **Tool calls at once**, **Rounds of tool calls in a chat**, **Maximum reply length (tokens)**, and when to ask for **Paid hosts**, **Reading**, **Writing files**, **Running commands** and **Network access**. A limit may only be lowered and asking may only be made more frequent (Allow Without Asking, then Ask Once per Run, then Ask Every Time). **Tool calls at once** and **Maximum reply length** have no direction: the recipe's value replaces yours.
- **`allowedModels`** may only narrow the models the run may use.
- **`tools`** may only narrow the tools the session has switched on.

The form and the import dialog list under **Tightens** each setting the recipe makes stricter, with the value it replaces (**5, was 12**), the models it narrows to, and the tools when they leave out one the session has; under **Changes**, each setting it only replaces with another value. A setting the recipe gives the same value it would replace is under neither.

## The answer and `result`

A steps recipe's answer is the text its last step gave. A prompt's is the model's last reply that said something.

`result` is a JSON Schema the answer must fit. The answer is read as JSON and checked when the run ends with an answer of its own; one that does not fit fails the run, with the answer kept. A run that ended at a limit, stuck, with its context full or with a question unanswered is not checked, and says so. Because the answer is read as JSON, a plain reply never fits: a `result` of `{"type": "string"}` refuses an answer like `Paris`, which fits only when it is written as a JSON string, `"Paris"`. Use `result` for answers that are JSON objects, arrays or numbers.

## With nobody to ask: `whenUnattended`

In the window a call that must be asked about waits for an answer. A recipe run from a command with no terminal, and without `--ask-window`, has nobody to ask, and neither has a question that is closed at once because no window is open and no notification could be sent. `whenUnattended` says what follows then:

- **`refuse`** (the default): the call is refused. A prompt's model reads the refusal and goes on; a steps recipe ends failed at that step. A limit nobody can raise ends the run, completed, at the limit.
- **`fail`**: the run fails at once, at a call or at a limit.

[Running on a schedule](command-line.md#running-on-a-schedule) shows how this and `--yes` work together for cron and systemd timers.

## The file: format 1

A recipe's file is one JSON object:

| Field | Needed | What |
| --- | --- | --- |
| `format` | Yes | `1` |
| `name` | Yes | One line, at most 100 characters; unique among your recipes, whatever its case |
| `description` | No | Text |
| `variables` | No | A list of `{name, type, label?, default?, choices?}`; `choices` for a `choice` only |
| `roles` | No | An object of role names, each `{"hostId": …, "model": …}` or `null` for no model |
| `settings` | No | An object of setting keys and values (see [What a recipe may change](#what-a-recipe-may-change)) |
| `allowedModels` | No | A list of `{"hostId": …, "model": …}`; `model` `null` for any model on the host, both `null` for any host |
| `tools` | No | A list of tool names, as [`tureen tools list`](command-line.md#tools) gives them |
| `steps` | One of these | A list of `{"tool": NAME, "args": {…}}` |
| `prompt`, `system` | One of these | The task, and an optional system prompt that takes the place of the orchestrator's instructions |
| `result` | No | A JSON Schema the answer must fit |
| `whenUnattended` | No | `refuse` (the default) or `fail` |

Host ids are your Tureen's own, so a recipe that binds a role or names allowed models may need them changed before it can be imported on another computer.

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

## Sizes

| What | Most |
| --- | --- |
| A recipe, as JSON | 256 KiB |
| Steps | 100 |
| Variables | 50 |
| Choices of one variable | 100 |
| Tools, allowed models, roles | 100 each |
| A name, a label, a choice | 100 characters |
| Nesting | 32 levels |
| The values given for one run, as JSON | 64 KiB |
| A file given for a file variable | 64 MiB |

## Not built yet

- **Run again** from the history: a recipe's run reopened from the sidebar is a plain Agents tab. Run the recipe from the **Recipes** section instead.
- Running a recipe inside an agent session that is already open: a recipe runs in a tab of its own.
- Choosing a host and model for a recipe's run: a prompt recipe always uses the model bound to `orchestrator`, and `tureen recipe run` takes no `--host` or `--model`.
- An editor for a recipe's steps beyond naming variables: export the JSON, edit it and import it again.
- A form with some steps fixed and a prompt for the rest, recipes that call other recipes, branches and loops, and a date variable.
- A time limit for a run.
- Searching the **Recipes** section from the sidebar's search.
- Running from cron or a systemd timer while logged out, or with lingering, has not been tried; see [Running on a schedule](command-line.md#running-on-a-schedule).
