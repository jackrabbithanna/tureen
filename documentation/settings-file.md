# The settings file

The settings file carries what you set in Tureen to another computer, or back to this one: your settings, the rules you made by answering approvals, the models each kind of client may use, the roles and their models, the hosts, the outside MCP servers and the granted folders. It is one JSON file. **It never holds a key or any other secret.**

An export writes the file. An import reads one: a few settings are applied at once, and everything else waits until you confirm it in Tureen's window, change by change. An import never removes anything.

## Export

In Preferences, on the **General** page, the **Settings File** group has **Export Settings**, with **Export…**. It asks where to save the file, offering `tureen-settings.json`, writes it there, and says under the row where it wrote, then **No key or other secret is in the file.**

From a terminal:

```sh
tureen settings export -o ~/tureen-settings.json
```

Without `-o` the file is printed on standard output. With `-o`, a file already there is never replaced: the next free number is added to the name, and a folder gets `tureen-settings.json`. Where it wrote and **No key or other secret is in the file.** are said on standard error. A command that Tureen's own agent started may export.

## What the file holds

A [ChatGPT](hosts-and-providers.md#chatgpt) host travels as an ordinary host choice. The file omits the installation identifier, account and registration data, credentials and permission to use the plan. A new imported host starts signed out. Import cannot reconnect an existing host or authorize a run.

| Member | What |
| --- | --- |
| `settings` | Each setting you set, for every profile or for one: `key`, `profile` (empty for every profile, or `tab`, `cli`, `mcp` or `agent`) and `value`. A limit you left empty has the value `null`: no limit. A setting at its default is not written. Two values hold ids: `mcp_server.agents`, the saved agents outside clients may start, each with its folders and what you allowed it, and `mcp_server.collections`, the collections shared with outside clients |
| `rules` | The rules kept with **Always Allow** and **Never Allow**, each whole: a tool, an outside server's tool, a command's first words, or a tool's calls to one site. The rules of a [project](projects.md#approval-rules-of-a-project) are left out, as the file carries no project: the export says how many |
| `allowedModels` | The models each profile may use, `tab`, `cli`, `mcp` and `agent`, each list whole |
| `roles` | Each role and the model bound to it for every session; a built-in role only when a model is bound to it |
| `hosts` | Each host: its name, short name, type, address, whether it is the default, whether it is paid, its two switches for an [Anthropic](hosts-and-providers.md#anthropic) host, its two privacy switches and its region for a [gateway](hosts-and-providers.md#which-providers-a-gateway-may-use), and its [price ceiling](hosts-and-providers.md#a-price-ceiling). A model's own settings, its context size and fallback models, are not in the file |
| `mcpServers` | Each outside MCP server, with every field its settings have: its sandbox, its folders, its **Network** switch, **Tell This Server the Agent’s Folders** and **Resources and Prompts** (`resources`) among them |
| `folders` | Each granted folder, by its real path: its trust level, its network switch, its variables, the folders bound back for its tools, and whether commands may read its secret files |

Before the members, `format` is `tureen-settings`, `version` is `1`, `exported` is when it was made, in UTC, and `tureen` is the version of Tureen that made it.

**Nothing of this computer's own.** A host is named by its name and its type, a server by its name and a folder by its path, never by an id of this computer's, but for the saved agents in `mcp_server.agents` and the collections in `mcp_server.collections`. Not in the file: any [project](projects.md), a session's own settings, a model's own settings, a server's tool list and the tools you accepted, the switches and trust levels of each of its tools, a folder's repositories, when anything was added or used, and the [notes](agents.md#memory) agents keep. Of [skills](skills.md#what-is-kept-where) it holds the settings `skills.folders` and `skills.list_share` alone: no skill, no switch of one, nothing a folder keeps of them, and no SkillsMP token. A setting, a rule, an allowed model or a role's model that names a host or a server no longer there is left out.

**Secrets.** Where a secret would be, the file holds `{"secret": true}`: a host's API key, a server's header or environment value marked **Secret**, and a folder's variable marked **Secret**. An address that held a user and a password is written without them, with `"urlCredentials": {"secret": true}` beside it. No setting is a secret.

### An example

A file from a computer with one host on the network, one host with a key, one server reached over HTTP and one granted folder (every name and address here is made up):

```json settings-file
{
  "format": "tureen-settings",
  "version": 1,
  "exported": "2026-12-12T09:30:00.000Z",
  "tureen": "0.21.0",
  "settings": [
    {"key": "notify.reply_finished", "profile": "", "value": true},
    {"key": "limits.max_turns", "profile": "cli", "value": 8},
    {"key": "default_model", "profile": "", "value": "small-model"}
  ],
  "rules": [
    {"kind": "command", "effect": "allow", "profile": "", "prefix": ["make", "check"]}
  ],
  "allowedModels": [
    {"profile": "tab", "models": [{"host": null, "model": null}]},
    {"profile": "cli", "models": [{"host": {"name": "Lab Box", "provider": "ollama"}, "model": null}]},
    {"profile": "mcp", "models": []},
    {"profile": "agent", "models": [{"host": null, "model": null}]}
  ],
  "roles": [
    {"name": "writer", "kind": "chat", "binding": {"host": {"name": "Lab Box", "provider": "ollama"}, "model": "small-model"}}
  ],
  "hosts": [
    {"name": "Lab Box", "shortName": "lab", "provider": "ollama", "url": "http://lab.example.org:11434", "isDefault": true, "paid": false},
    {"name": "Studio", "shortName": null, "provider": "lmstudio", "url": "http://studio.example.org:1234", "isDefault": false, "paid": false, "apiKey": {"secret": true}}
  ],
  "mcpServers": [
    {"name": "example-web", "transport": "http", "command": null, "arguments": [], "workingFolder": null, "environment": {}, "url": "https://mcp.example.org/mcp", "headers": {"Authorization": {"secret": true}}, "isEnabled": true, "isRequired": false, "modelAnswers": false, "trust": "ask", "startSeconds": null, "callSeconds": null, "contained": false, "containedFolders": [], "containedNetwork": true, "roots": false, "resources": false, "clientId": null, "clientSecret": null}
  ],
  "folders": [
    {"path": "/home/you/notes", "trust": "ask", "network": false, "environment": {}, "binds": [], "showSecrets": false}
  ]
}
```

Imported on another computer, `notify.reply_finished` is applied at once; everything else waits for you, and the host **Studio** arrives with no key, which you enter by editing it.

## Import

In Preferences, on the **General** page, **Import Settings** has **Import…**, which asks for the file. From a terminal:

```sh
tureen settings import ~/tureen-settings.json
```

The file is checked whole first (see [What is refused](#what-is-refused)). A file that fails changes nothing, and the window says why in **Settings File Not Imported**, naming the field.

**Applied at once:** only the four notification switches, **A run waits for an answer** (`notify.approval`), **A run finished** (`notify.run_finished`), **A reply finished** (`notify.reply_finished`) and **An agent sends a message** (`notify.agent_message`), where the file's value differs from yours. They widen nothing a model or a program may do.

**Everything else waits for confirmation:** every other setting, whichever way it goes, and every host, server, folder, rule, allowed model and role the file would add or change. Something the file names exactly as it is here is no change, and is not listed.

### The confirmation

After an import from the window, **Import Settings** opens at once, under the file's name: **Switch on each change to apply. Dismiss applies none of them.** First **Applied**, the settings already set, then each change that waits, grouped as **Hosts**, **Servers**, **Granted Folders**, **Settings**, **Rules**, **Allowed Models** and **Roles**.

- **Each change is a row:** what it does, such as **Set Maximum turns (limits.max_turns) for commands**, **Add the host Lab Box (ollama)** or **Grant the folder /home/you/notes**, and under it what changes, `label: now → becomes`, or for a setting **8, was 50**. A secret is shown as **(kept secret)**. Notes follow, such as what the file does not hold.
- **Each row's switch is off to begin with.** A change that cannot be imported here has no switch, and says why: **Cannot Be Imported:** and the reason.
- **Apply Selected**, once a switch is on, applies the changes switched on, each through the same checks as when you make it yourself, then says what came of it: **3 changes applied**, then **Not Applied**, each with why, and **Already So Here** for what had become so meanwhile. **Close** ends it.
- **Dismiss** applies none of them, and the import no longer waits.
- **Closing the dialog** any other way, with Escape or its close button, leaves the import waiting, to be reviewed later.

A change that names a host or a server that is not here, such as a rule for a server the file adds, says so: **It names the server example-web, which this file adds: accept that too.** Accepted without it, it is not applied. One that changed in Tureen since the import was listed is not applied either, and you import the file again to see it as it is now.

**An import from elsewhere**, from a command or another window, is offered in each Tureen window by a notice at the foot, **tureen-settings.json: 3 changes wait for confirmation**, with **Review…**, which opens the confirmation. It is never a dialog over what you are doing. A window offers each import once: as it is told of it, or, if it missed that, when it next becomes the active window or connects to Tureen's background service again. While any import waits, the **Settings File** group in Preferences says how many, **1 import waits for confirmation**, with **Review…**. Imports are reviewed one at a time, the oldest first; once one is applied or dismissed, the next opens.

**How long an import waits:** until a window applies or dismisses it, or until Tureen's background service stops. Imports that wait are kept in its memory only. With no Tureen window open and nothing else attached to it, the background service ends by itself shortly after the command, and what waited is gone: import from a command while Tureen's window is open, or import again.

## What an import changes

**Nothing is removed.** What the file does not name is left as it is, and of what it names, only the fields the file gives are compared.

- **A host** is matched by its name and type. A new one is added; for one here, its address, short name, whether it is paid, its switches, its region and its price ceiling change, one the file does not name staying as it is, and it can be made the default but never made not the default. A host whose address moves to another server loses its saved key, as in the host manager (see [API keys](hosts-and-providers.md#api-keys)).
- **A server** is matched by its name, whatever its case. **A new server arrives switched off, with no tool accepted**: open it in Preferences, then test it and save it, or connect to it, to accept its tools, as after **Import Servers**. **A change to a server here switches it off** in the same change, and says so: **The import switches this server off; switch it on again in Preferences.** A change that makes it another program says what is removed with it: its approval rules, its tools' settings, and its tools are to be accepted again.
- **A folder** is matched by its real path. A new one is granted, as a folder chosen in Preferences is; for one here, its trust level, network switch and the switch for secret files change. Where the file's path is a link, a note names it.
- **A setting** is set to the file's value. The agents outside clients may start (`mcp_server.agents`) are kept by the ids of this computer's saved agents, which the file does not hold, so on another computer that change is refused: allow the agents there in Preferences. So are the collections shared with outside clients (`mcp_server.collections`), kept by the ids of this computer's collections: share them there in Preferences. [Your instructions](agents.md#your-instructions) for every agent (`agent.own_instructions`) are in the file and wait for your yes. They are shown whole before you give it, since every agent is sent them. So are the [four more instructions](agents.md#four-more-instructions) you may change, where you set one (`agent.planning_instructions`, `agent.delegating_instructions`, `agent.later_task_instructions`, `agent.summary_instructions`). Whether agents have a [memory](agents.md#memory) (`agent.memory`) is in the file too, and waits the same way; the notes themselves are never in it.
- **A rule** is added, or a rule here that allows is made one that refuses. A rule here that refuses is never made one that allows.
- **Allowed models** are added to the list of that profile, never taken from it.
- **A role** is added, or bound to the file's model. A role the file names with no model changes nothing.
- **Environment values, headers, a server's sandbox folders and a folder's bound-back folders** are joined with those here; for a name both have, the file's value wins.

**Secrets on arrival.** A file holds no secret, so none arrives:

- A host whose type may have a key arrives with none: **Its API key is not in the file: edit the host to enter it.**
- A server's or a folder's value marked secret is kept where the one here already has a secret of that name; otherwise it is left out, and a note names it, to enter once the import is done.
- A server's client ID is in the file and its client secret is only marked, as a secret header is: the secret here is kept while the client ID stays the same. That you signed in to a server is never in the file.
- An address that had a user and a password: **Its address had a user and a password, which the file does not hold: edit the address to enter them.**

### What cannot be imported

These are listed with **Cannot Be Imported:** and no switch:

- **A host of a type that needs an API key** (Ollama Cloud, OpenAI, OpenRouter, the Vercel AI Gateway): **A host of this type needs an API key, which a settings file never holds: add it in the host manager, with its key.** A setting or a role that names it can be applied once it is there.
- A host of a type this Tureen does not have, and a host that two hosts here match by name and type.
- **A server reached another way** than the one here of that name (stdio for HTTP, or the reverse).
- **A server that keeps secret values**, whose command, arguments or working folder would change, or whose address would name another server: a file cannot send its secrets to another address or give them to another program. Change it in Preferences.
- **A host** given a privacy switch, a region or a price ceiling that its type does not have.
- **A rule that allows** where a rule here refuses: remove that rule in Preferences first.
- A role of another kind than the one here of that name.
- **A folder** that is not there or is not a folder, that a grant in Preferences would refuse (the whole file system, or a folder that is, or lies inside, Tureen's own data or settings), or that holds your home folder, which only Preferences grants, after its second question.
- **Every folder in the Flatpak:** **In the Flatpak a folder is granted by choosing it in Preferences, where the file dialog gives Tureen access to it.**

### What is refused

The whole file is refused, and nothing changes, when it:

- is larger than 1 MiB, is not text in UTF-8 or is not JSON;
- is not a Tureen settings file, or was made by a newer version of Tureen;
- has a member or a field a settings file does not have, or a value of the wrong kind;
- has more than 1,000 entries in one member, more than 1,000 models in one allowed list, or more than 1,000 items in a list inside an entry;
- names a setting Tureen does not have, gives a setting a profile it may not have, or a value the setting does not take;
- names the same thing twice, or two hosts as the default;
- has an address with a user or a password in it.

The words name the field, such as `hosts[2].url`, counting from 1.

At most 8 imports wait at once. A ninth is refused before anything of it is applied: **As many imports as Tureen keeps wait to be confirmed already: confirm or dismiss one in Tureen’s window first.**

## From a terminal

`tureen settings import FILE` prints **Applied** and each setting it set, then **3 changes wait for confirmation in Tureen’s window** and each change with its lines under it, or **The file changes nothing here.** Changes are confirmed only in Tureen's window: no command can.

| Status | When |
| --- | --- |
| 0 | The file was imported, whether or not changes wait |
| 2 | The file was refused: one larger than 1 MiB is refused before anything is sent; a file that cannot be read; or as many imports wait as Tureen keeps |
| 3 | The command was started by Tureen's own agent, which may export but not import |

`--json` prints the call's answer: `applied`, the settings set, `waiting`, each change with what it is now and what it becomes, and `importId`, which is null when nothing waits. `tureen settings export` ends with 0; 1 when the file could not be written; 2 when `-o` names a place it cannot write to. See [Command line](command-line.md#settings-and-rules).

## Related

- [Data and upgrades](data-and-upgrades.md): where Tureen keeps your data.
- [Hosts and providers](hosts-and-providers.md), [Outside MCP servers](mcp-client.md), [Files, commands and git](os-agent.md#granting-a-folder): what each kind of entry is.
- [Recipes](recipes.md): a recipe is moved between computers in a file of its own.
