# Hosts and providers

A *host* is where Tureen sends requests: a model server on your computer or network, or a cloud service reached with an API key or a ChatGPT sign-in. You can add as many hosts as you like, mix local and cloud hosts, and choose a different host in every tab.

## Adding a host

Open **Manage Hosts**, add a host, and choose its type. Give it a name you will recognize in the host selectors, fill in the address if the type needs one, and save. The type determines which tabs can use it. One host can be marked as the default for new tabs.

| Host type | Address | API key | Where to get a key |
| --- | --- | --- | --- |
| **Ollama Server** | Your server, e.g. `http://localhost:11434` | Not needed | — |
| **LM Studio** | `http://localhost:1234` by default; enable the server in LM Studio's Developer tab | Optional | Only if you turned on authentication in LM Studio |
| **Ubuntu Inference Manager** | `http://localhost:8400` by default | None | — |
| **OpenAI-Compatible Server** | Your server, e.g. `http://localhost:8080` (`/v1` is added if needed) | Optional | Whatever your server expects |
| **Ollama Cloud** | Filled in automatically | Required | [ollama.com/settings/keys](https://ollama.com/settings/keys) |
| **ChatGPT** | Fixed at <https://api.openai.com> | None | [Continue with ChatGPT](#chatgpt) |
| **OpenAI** | Filled in automatically | Required | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| **OpenRouter** | Filled in automatically | Required | [openrouter.ai/keys](https://openrouter.ai/keys) |
| **Vercel AI Gateway** | Filled in automatically | Required | Your Vercel dashboard, under **AI Gateway → API Keys** |
| **Anthropic** | Filled in automatically | Required | [platform.claude.com/settings/keys](https://platform.claude.com/settings/keys) |
| **Google Gemini** | Filled in automatically | Required | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |

Host records keep their name and address labels, validate the address as you type, and show a **Test Connection** action.

**Test Connection** lists the host's models. For Ubuntu Inference Manager it first checks that the address really is that service, and suggests the OpenAI-Compatible Server type if it isn't. For OpenAI, Anthropic, Google Gemini and the Vercel AI Gateway it also confirms the key is accepted, since their model lists need it. Ollama Cloud and OpenRouter publish their model lists, so for them a successful test confirms only that the service is reachable, and the key is checked when you first generate a response.

![Manage Hosts listing Ollama, Ollama Cloud, LM Studio, OpenRouter, and Vercel AI Gateway servers](../screenshots/tureen-manage-hosts.png)

## What each host type supports

| | Ollama Server | LM Studio | Ubuntu Inference Manager | OpenAI-Compatible | Ollama Cloud | OpenAI | OpenRouter | Vercel AI Gateway | Anthropic | Google Gemini | ChatGPT |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| Chat, tools, thinking | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| [Quick Ask](desktop.md#quick-ask) (text) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Structured output | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Single responses (`/api/generate`) | ✓ | | | | ✓ | | | | | |  |
| Embeddings for Knowledge | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | | ✓ |  |
| Image embeddings | ✓ | | | ✓ | | | ✓ | | | ✓ |  |
| Decisions | ✓ | ✓ | ✓ | | | ✓ | ✓ | ✓ | | ✓ |  |
| Image generation | | | | | | ✓ | ✓ | ✓ | | ✓ |  |
| Download and delete models | ✓ | | | | | | | | | |  |
| [See which models are loaded, and unload them](#managing-models-on-ollama-servers) | ✓ | ✓ | | | | | | | | |  |
| [Load a model with the context size you give it](#loading-models-on-lm-studio) | | ✓ | | | | | | | | |  |
| Model retention | ✓ | | | | | | | | | |  |
| [Reasoning carried between turns](#reasoning-carried-between-turns) | | | | | | ✓ | | | ✓ | ✓ | ✓ |
| [PDFs in a chat](chats.md#attaching-a-pdf), as the file or as its text | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| [PDFs sent as the file](chats.md#sent-as-the-file), to a model that reads them | | | | | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| [Web search by the host](chats.md#web-search-by-the-host) | | | | | | ✓ | | | ✓ | ✓ | ✓ |
| [An exact count of a request](chats.md#an-exact-count) | | | | | | ✓ | | | | |  |
| [Citations of PDFs and sources](chats.md#citations) | | | | | | | | | ✓ | |  |
| [Another model answers a declined request](chats.md#a-request-the-model-declines) | | | | | | | | | ✓ | |  |
| [A fast speed](#speed), on the models that have one | | | | | | ✓ | | | ✓ | |  |
| [Reply detail](#reply-detail), on the models that take it | | | | | | ✓ | | | | |  |
| [A cache kept for an hour](#a-cache-kept-for-an-hour), in an agent's run | | | | | | | | | ✓ | |  |
| [Which providers a gateway may use](#which-providers-a-gateway-may-use); a region on the Vercel AI Gateway alone | | | | | | | ✓ | ✓ | | |  |
| [A price ceiling](#a-price-ceiling) | | | | | | | ✓ | | | |  |
| [Fallback models](#fallback-models) | | | | | | | ✓ | ✓ | | |  |
| [What is left on the account](#what-is-left-on-the-account) | | | | | | | ✓ | ✓ | | |  |

Model names come directly from each host. Image input, tool calling, and thinking controls follow each model's reported capabilities. OpenAI-compatible servers don't report these, so Tureen doesn't check them there; hosts without capability metadata keep manual image support, marked as unknown. If a tab uses a setting the selected host can't take, such as structured output on Ollama Cloud or Temperature on an Anthropic host, Tureen names it instead of sending the request. The setting stays saved in the tab for hosts that support it.

[Prompt caching](#prompt-caching) is used wherever a host takes it, with no setting.

### Ubuntu Inference Manager

[Inference Manager](https://github.com/canonical/inference) (the `inference` snap) serves every model installed through it at one address, `http://localhost:8400`, with no API key. Models are listed as `provider/model`, for example `smollm2/smollm2-135m`.

The server doesn't say what its models can do, so Tureen reads the catalogue the service keeps on its machine, `/var/snap/inference/common/onboarded-snaps.json`, and the installed providers' model manifests under `/snap`, which tell which catalogue model each served name is. That gives each model's image, tool, and thinking support, its quantization, and its size on disk, and marks embedding models so they are offered only in **Knowledge**. Thinking can be turned on or off. Text for **Knowledge** is split into pieces of at most 512 tokens, the most the service's embedding servers accept in one input. Decision models, such as Clef Flash, are offered in **Decision** tabs. They need instructions on every question, and they don't answer box questions. Where the catalogue can't be read, the manifests alone give the same details except the provider's name. A model neither of them describes is used with its capabilities unknown, as on any OpenAI-compatible server; so is every model on another computer, or in the Flatpak build, which can read neither. There, image, tool, and thinking support aren't checked, and embedding models such as Nomic Embed also appear in chat model lists; choose a chat model by name. The native build doesn't have this limit. Context length isn't reported, so your own setting applies.

If no models are listed, install one on the server, for example `sudo inference install gemma4`. A provider that is stopped (`sudo snap stop <provider>`) drops out of the list until it is started again.

#### A server on another computer

The service listens only on its own computer by default. There are two ways to reach it from another one:

- **Over SSH (recommended).** Leave the server as it is and forward a port to it, then add the host as `http://localhost:8401`:

  ```sh
  ssh -N -L 8401:127.0.0.1:8400 user@other-computer
  ```

  The connection is encrypted, and nothing is opened to the network. Port 8401 is used here so as not to clash with a service on your own computer; any free port will do.
- **On the network.** On the server, run `sudo snap set inference http.host=0.0.0.0`, then add the host as `http://other-computer:8400`. The connection is not encrypted and the server has no password, so anyone on the network can use its models; the host editor says so for any address that is not this computer. To close it again, run `sudo snap set inference http.host=127.0.0.1`.

Tureen learns what a model can do from files on the computer the service runs on, so on another computer the models' image, tool, and thinking support is not checked, and embedding models also appear in chat model lists. Through an SSH tunnel the address is `localhost`, but the files are still on the other computer. If this computer has Inference Manager installed too, its own catalogue fills in for models served under their catalogue name, such as SmolLM2 or Clef Flash, and its own providers for the models they serve.

A provider's server sizes the model's context to the memory that is free, so a model can take far more memory than its size on disk: on a 16 GB computer, Qwen 3.5 4B took 12 GB. Installing a provider installs its default model; choose a smaller one with the provider's own command, for example `sudo qwen3-5 use-model qwen3.5-0.8b`, then `qwen3-5 prune-cache`.

### ChatGPT

Read the [privacy notice](#chatgpt-privacy-notice) first. In **Manage Hosts**, add **ChatGPT**, give it a distinctive local name and save. Choose **Continue with ChatGPT**. A working desktop keyring is required. Finish in your browser within ten minutes or choose **Cancel**. Never paste tokens, cookies or passwords into Tureen.

Signing in identifies you. You can decline plan use and choose **Enable plan use** later. Tureen remembers across restarts that you allowed plan use, and whether you want to be asked [before each use](#when-tureen-asks-before-using-the-plan). **Check sign-in** appears where it has not seen that permission yet and verifies the saved connection. Give each account or workspace registration its own host. Check the name and local label even if two registrations share an email address.

When you see **Using ChatGPT plan**, choose **Refresh models list** and pick a model from the account's list. **Test Connection** reads that list without sending a prompt. Availability depends on the model, account and workspace. It can change between the test and your next message.

Use a chat, an [agent](agents.md#cost-and-context) or a prompt recipe. Check the host and model before you start. While a task uses the plan, the line **Using ChatGPT plan** beside it names the host and model, with **Manage usage**. Supported models take local tools, thinking levels, images and inline PDFs. An unfamiliar model starts with text only. In [Quick Ask](desktop.md#quick-ask), check the account and workspace label before you send a question. Closing cancels the exchange and deletes Tureen’s temporary copy. A question already sent can still use your allowance. The plan currently excludes comparisons, model conversations, single responses, Decisions, image generation and embeddings.

[Web search by the host](chats.md#web-search-by-the-host) is available for recognized models on the account’s list that support it, subject to workspace policy. The [plan interface](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) accepts no limit on searches in a single reply. **Host web searches in one request** still applies on the separate OpenAI API-key host. **Maximum tool calls** counts every reported search on either host, including failed searches. When the count runs out, later requests in that run omit search.

Eligible requests use your existing allowance and may spend credits under your ChatGPT settings. Tureen charges no fee and requires no upgrade for plan use. At a limit, open **[Manage usage](https://chatgpt.com/settings/usage)** first. After review choose **I reviewed usage. Allow new requests.** and decide whether to try again. A partial answer can still count. Tureen never repeats a started stream automatically or switches to an API key. The separate **OpenAI** host keeps its own key, models and billing.

#### The connection a run keeps open

A chat's turn, an agent's run and a prompt recipe on a plan send their requests to OpenAI over one connection, which stays open between replies. Each sub-agent has one of its own. The reason is OpenAI's cache: on a plan, most of what an earlier request sent was found there only over the connection that sent it. In a trial on 28 December 2026 with `gpt-6.3-astra`, 92 to 94% of a reply's input was read from the cache on one connection, from the second reply on, and 24 to 32% over separate requests. That was one short task on one plan. Another plan may count cached input otherwise.

- **How long it stays.** While a run works or waits for you, up to 15 minutes after its last reply. After a run you started in the window has ended by itself, 10 minutes more, so that the session's next run from the same window can take it. A connection 55 minutes old is replaced at the next request, because OpenAI ends one at 60. At most eight stay open with no request under way: one more closes the one unused longest.
- **When it closes sooner.** At **Stop** and **Sign Out**, when you sign in again, when you change or delete the host, when you delete the session, and when you close the window or quit Tureen. A run that may [use the plan after the window closes](#when-tureen-asks-before-using-the-plan) keeps its connection until it ends. A sub-agent's closes when the sub-agent ends, and that of a command in a terminal with its run.
- **What stays the same.** Each request holds the whole conversation, as a separate one would. For each, Tureen checks the sign-in, your permission and the plan's limit. An open connection permits nothing by itself, and Tureen asks where you set it to ask.
- **What does not use it.** Quick Ask, summaries, compacts, **Generate Text** and the model list go as separate requests.
- **Where it cannot be opened,** as on a network that blocks it, the run sends separate requests to its end. Nothing is shown. You lose the saving, and up to 10 seconds in which Tureen tries.
- **To see it at work,** look for **Cached: … tokens** in a reply's figures. The background service's log, `daemon.log` in the data folder (see [Data and upgrades](data-and-upgrades.md)), has a line as each connection opens and closes, such as `ChatGPT connection closed for run …: its rest is over; 900 seconds old, 6 requests`. These lines hold nothing of the conversation, the account or its tokens.
- **What is not known.** How long OpenAI's cache holds while nothing is sent, and whether a new connection finds what an earlier one sent. After a long wait, or where a router cut the connection, expect one reply with little read from the cache. OpenAI may change how a plan's requests are cached.

#### When Tureen asks before using the plan

Each ChatGPT host you are signed in to with plan use has two switches in **Manage Hosts**, under its connection. They are kept on this computer with that sign-in, apart from your settings, so no export holds them and no import, recipe or saved agent can change them.

- **Ask before each use.** Off after a new sign-in: what you start in Tureen's window uses the plan without a question. That covers chats, agents, prompt recipes and Quick Ask, and the roles, tools and sub-agents of those runs. When it is on, Tureen asks for each run, with **Allow for This Run**, and Quick Ask asks for each question, with **Allow Once**. It is on for a host you had allowed plan use on before Tureen had this switch, until you turn it off.
- **Let runs use the plan after I close the window.** Off at first: a run that uses the plan ends when you close the window. When it is on, such a run carries on. It cannot begin to use another plan host, or begin to use the plan at all, once the window has closed. The switch counts where Tureen does not ask. Where it asks, the check box in the question decides for that run. Closing Quick Ask always cancels its question.

A change counts from the next run you start or continue. A run already working keeps what it began with. Each host has its own switches, so a run that reaches two of them may ask about one and not the other.

Some things stay as they are whatever the switches say. [Commands in a terminal](command-line.md#chatgpt) ask every time, and so do **Refresh models list** and **Test Connection**. Piped input, unattended jobs and [other programs over MCP](mcp-server.md) cannot use the plan. Questions about tools, network access and paid models are separate, and appear where your settings ask for them.

**Sign Out**, deleting the host, or losing plan use clears both choices. Signing in again because the connection ran out keeps them.

### ChatGPT privacy notice

- **Who can use it.** Use only your own connected account for your own work in Tureen. No sharing, pooling, proxy use or bypassing limits. Exclude personal data of children under 13 or below the applicable age of digital consent.
- **Connecting.** OpenAI receives a random installation identifier shared across your local ChatGPT hosts. It stays across upgrades and sign-outs. Your browser returns to a temporary listener on this computer. The daemon verifies your identity. The desktop keyring keeps the registration, verified identity, permissions and tokens. Local files hold the installation identifier and session markers, which say whether you are signed in, whether you allowed plan use, and how you set the two switches for it. Connecting imports no ChatGPT history, memories or API key.
- **Asking.** Once you allow plan use, Tureen uses it for what you start in its window without asking each time, unless **Ask before each use** is on for that host in **Manage Hosts**. [Which uses are asked about](#when-tureen-asks-before-using-the-plan) has the details.
- **Sending.** Tureen sends requests directly to OpenAI, including the chosen model and, as needed, instructions, conversation history, attachments, retrieved passages, tool definitions and results such as file contents. Encrypted reasoning and reply phases go back only for the originating registration and model. Tureen keeps session history locally according to the way you started the run. Deleting it or signing out cannot withdraw data already sent. `store: false` alone establishes no retention period or training policy. Check the terms and controls for your account or workspace.
- **Keeping a connection open.** A chat, an agent's run or a prompt recipe keeps [a connection to OpenAI open](#the-connection-a-run-keeps-open) between its requests, for up to 15 minutes at a time, and for up to 10 minutes after it has ended. Each sub-agent has one of its own until it ends. Between requests Tureen sends a small keep-alive signal every 30 seconds, answers OpenAI's own, and sends nothing else. Your requests hold no more than they would without it. OpenAI can see that the connection is open. **Stop**, **Sign Out**, changing or deleting the host, deleting the session, and closing the window close it, except that a run you let use the plan after the window closes keeps it until it ends.
- **Searching.** When your setting **Web search by the host** and your rules allow search, OpenAI can use details of the request in web queries. Tureen keeps the reported queries, results and citations with the reply locally. Opening a citation takes you to that site in your browser.
- **Stopping.** **Stop** ends a run. A run that uses the plan ends when you close the window, unless you turned on **Let runs use the plan after I close the window** in **Manage Hosts** or, where Tureen asks, checked **Let this run use the plan after I close the window** in the question. **Sign Out** stops local use and attempts remote revocation. Check the result and retry failed keyring cleanup. Deleting the host also forgets the registration. To revoke access in ChatGPT, choose **Settings → Security and login → Sign in with ChatGPT → Disconnect**. See [profiles and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions).
- **Security.** Keep credentials, browser return URLs and private content out of reports. Project maintainers handle security reports and should promptly alert OpenAI to vulnerabilities or breaches that may affect users. See the [Sign in with ChatGPT Terms](https://openai.com/policies/sign-in-with-chatgpt-terms/) and [interface guidelines](https://developers.openai.com/siwc/ui-ux-guidelines).

### OpenAI

**OpenAI** is OpenAI's own API, at the fixed address `https://api.openai.com`. It needs a key, from the address in the table above.

- **The models' context.** OpenAI's model list names each model and nothing else, so the context of each model and the most a reply may hold are Tureen's own figures, from what is published for each model: from GPT-5.4 on, 1,050,000 tokens for most models and 400,000 for GPT-5.4 mini, GPT-5.4 nano and GPT-5.6 cyber, with 128,000 tokens of reply for each. A dated snapshot or a healthcare variant has the figures of its model. A chat model newer than Tureen's figures takes 400,000 tokens of context and 128,000 of reply, the least of the current models, so its context is always known; a model smaller than that would be refused by the host as too long, and an agent's run then [compacts](agents.md#compact) its earlier work and tries again.
- **The web search.** Every chat model can [search the web](chats.md#web-search-by-the-host) as it answers but `gpt-4.1-nano`. OpenAI charges for each search: $10 per 1,000, by [its price page](https://developers.openai.com/api/docs/pricing) as read on 24 December 2026, and what a search finds is charged as tokens the model reads. A page the model opens is not charged as a search.
- **An exact count.** OpenAI counts the tokens of a request without answering it, for free. Tureen asks it before sending where the [context estimate](chats.md#an-exact-count) says a request is nearly full, or a chat or an [agent's run](agents.md#cost-and-context) begins with a picture or a PDF, and says nothing where no count comes. **Count Exactly** in a chat sends the draft and the chat so far to OpenAI to be counted when you press it, and only then.
- **What offering the search costs.** While the search is on, every request holds OpenAI's description of it, whether the model searches or not: about 4,400 tokens on a model that reasons, and about 300 on `gpt-4.1` and `gpt-4o` (measured on 25 December 2026). After the first request it can be read from the [cache](#prompt-caching). Switch the search off where you do not need it.
- **PDFs.** Every chat model is sent a chat's [PDFs](chats.md#attaching-a-pdf) as the files they are, again with each later turn, under the name `document.pdf`. The PDFs and images of one request may hold 50 MB together. None is uploaded to be kept: each goes inside its request, and every chat request asks OpenAI to store nothing (`store: false`).
- **Speed.** Most chat models have a fast speed: see [Speed](#speed).
- **Reply detail.** Most chat models can be asked for shorter or fuller replies: see [Reply detail](#reply-detail).

### Anthropic

**Anthropic** is Anthropic's own API, at the fixed address `https://api.anthropic.com`. It needs a key, from the address in the table above. Its models chat, compare, talk to each other and run agents; it has no embedding, image or decision models, so **Knowledge**, **Images** and **Decisions** do not use it.

- **The models** and what each takes come from Anthropic's model list: the context, the most a reply may hold, images, PDFs, structured output, the web search, and the thinking levels.
- **No sampling options.** Temperature, Top P and the seed are not sent: the settings say so beside them, and a request that asks for one is refused before it is sent.
- **A cap is always sent,** since the host refuses a request without one: **Maximum output tokens** where it is set, else the model's own most.
- **Thinking** is offered by model. **Off** is missing on models whose thinking cannot be turned off. **Model default** asks for the host's adaptive thinking, with a summary, on every model that has it, so such a model thinks also where its own default is not to; choose **Off** for none. A model the list does not describe offers **Model default** alone.
- **Structured output** takes a JSON Schema only: see [Structured output](structured-output.md#on-anthropic-and-google-gemini-hosts).
- **Citations.** A reply says which page of a PDF and which passage of your sources it cites: see [Citations](chats.md#citations). A PDF is sent without its file's name.
- **Speed.** Three models have a fast speed: see [Speed](#speed).
- **A declined request.** A model may decline to answer, and the host may then let another of its models answer: see [A request the model declines](chats.md#a-request-the-model-declines). The host editor's switch **Let another model answer a declined request** is shown for this type alone, and is on for a new host.
- **The cache of an agent's run** can be kept for an hour and not five minutes, by the host editor's switch **Keep an Agent Run’s Cache for an Hour**, shown for this type alone and off for a new host: see [A cache kept for an hour](#a-cache-kept-for-an-hour).
- **Cost.** The host reports no cost and its model list gives no prices, so a reply's cost is not known, and an agent's **Cost budget** does not count it (see [Cost and context](agents.md#cost-and-context)).

### Google Gemini

**Google Gemini** is Google's Gemini API, at the fixed address `https://generativelanguage.googleapis.com`. It needs a key, from the address in the table above. Beside its chat models it has embedding models for **Knowledge** ([On a Google Gemini host](knowledge.md#on-a-google-gemini-host)), image models ([On a Google Gemini host](images.md#on-a-google-gemini-host)) and a decision model ([On a Google Gemini host](decisions.md#on-a-google-gemini-host)), each listed only where it is used.

- **Nothing stored, by Tureen's request.** Every chat and image request asks Google to store nothing (`store: false`); what Google keeps all the same is under [What each company keeps and sees](#what-each-company-keeps-and-sees).
- **Thinking** is offered by model, from levels Tureen keeps for each family of models. **Off** is offered only where the model takes Google's lowest level, and a model Tureen does not know offers **On** alone. **Model default** sends no level, and the model thinks as it does by default, which differs by model.
- **The reasoning sent back.** A model's call of a tool must be sent back with the model's reasoning. Where the host refuses a request that held it, Tureen sends the request once more with no reasoning and the latest calls and their results written as text, which the host takes: such a request is sent twice.
- **A blocked request.** Where the host blocks a request or its reply, it fails with **The host blocked this request or its reply (…).**, naming Google's reason.
- **Models no longer served.** Google's list holds some models it no longer serves to new users. A request to one fails in the host's words, which name the model to use instead.
- **The free tier.** Google's terms for its free tier differ from those for paid use: see [What Google keeps and sees](#what-google-keeps-and-sees).
- **Cost.** The host reports no cost and its model list gives no prices, so a reply's cost is not known, and an agent's **Cost budget** does not count it.

### OpenRouter and the Vercel AI Gateway

**OpenRouter** and the **Vercel AI Gateway** each pass a request on to the provider of the model you chose.

- **PDFs.** A model whose entry in the gateway's own list says it reads files is sent a chat's [PDFs](chats.md#attaching-a-pdf) as the files they are, under the name `document.pdf`. Any other is sent their text, one the list says nothing of among them. Neither gateway states a limit of size or pages; a refusal is shown in the gateway's own words, which may say little.
- **No paid reading of a PDF on OpenRouter.** OpenRouter can read a PDF for a model that does not, with parsers of its own, some of which it charges for by the page. Tureen never asks for one: each request with a PDF asks for the model's own reading of the file (`native`).
- **No web search by the host.** Tureen does not offer the gateways' own search tools.
- **Who may have a request.** Two switches in the host's editor, and on Vercel a region, narrow which providers a gateway may use: see below.
- **What a request may cost, and who answers in a model's place.** On OpenRouter a host may have a [price ceiling](#a-price-ceiling), and on both gateways a chat model may have [fallback models](#fallback-models).
- **What is left on the account** is shown in the host's editor, and by `tureen hosts account`: see [below](#what-is-left-on-the-account).

#### Which providers a gateway may use

The host editor shows these below the key for an **OpenRouter** and a **Vercel AI Gateway** host, as you add it and when you edit it. The switches are off, and the region is **Any**, to begin with. A change counts from the next request.

- **Only Providers That Keep Nothing:** requests go only to providers with zero data retention.
- **Only Providers That Do Not Train on Requests:** requests go only to providers that do not train on them.
- **Region,** on the Vercel AI Gateway alone: **Any**, **United States**, **European Union**, **Australia** or **Japan**, where the model runs.

They go with every request that holds anything of yours: a chat's, an agent's, a summary's, an image's, a decision's, and a text's for **Knowledge**. A request for a list of models holds nothing of yours and is sent without them.

**Fewer models answer.** Where no provider of a model meets the switches, or none runs it in the region, the gateway refuses the request before it is answered. Tureen says so, with the gateway's own words after it: choose another model, or change the host. For a chat model on Vercel with no endpoint in the host's region, the line beside the model selector and the model's page in **Manage Models** say so beforehand; the model can still be chosen.

What each promises, and what it does not, is under [What the gateways promise](#what-the-gateways-promise).

#### A price ceiling

The host editor shows two more fields for an **OpenRouter** host: **Most per 1M Input Tokens (US dollars)** and **Most per 1M Output Tokens (US dollars)**. Fill in one, both or neither; left empty there is no ceiling. OpenRouter then sends a request to a chat model only to a provider whose listed rates are within the figures.

- **It holds the rate, not what a run costs.** A long run at a low rate can still cost a lot. For a run's total there is the agent's **Cost budget** (see [Limits](agents.md#limits)).
- **A free model** is always within it.
- **It holds for chat models:** a chat's requests, an agent's, a summary's and a recipe's. Pictures, embeddings and decisions are not held to it.

A model whose listed price is over a figure says so in the line beside the model selector, in the list of **Manage Models** and on its own page. It can still be chosen: OpenRouter refuses the request, unless a [fallback](#fallback-models) is within the ceiling, and Tureen says which ceiling, of which host, it was over, with OpenRouter's own words after it. To change it, open **Manage Hosts** and edit the host.

The Vercel AI Gateway has no such ceiling.

#### Fallback models

On **OpenRouter** and the **Vercel AI Gateway**, a chat model may have up to three others of the same host, which the gateway asks in order where the model cannot answer: its providers are down or too busy, or refuse the request. Set them on the model's page in **Manage Models**, under **Fallback Models**, or with [`tureen settings model --fallback`](command-line.md#settings-and-rules). A model you choose where another stands changes places with it.

- **They go with every request to the model,** whoever makes it: a chat, an agent's run, a summary, or a tool that asks a model. Each request begins again with the model itself.
- **A fallback that takes no tools** is left out of a request that has tools, as every request of an agent has. One the host's list no longer has is left out too.
- **The context is the smallest among them.** A chat's estimate, an agent's warnings, and when a run is compacted go by the smallest context of the model and the fallbacks the request is sent with, and the reply's cap by the least any of them writes: any of them may answer.
- **Who answered** is in the reply's statistics, **Answered by: …**, where it was a fallback. It costs what that model costs.
- **The page warns,** under the list, of a paid model after a free one, of one that costs more than the model, of one that takes no tools, and of one with a smaller context.
- **The host's own rules** hold for a fallback too: the privacy switches, the region and the price ceiling.

OpenRouter refuses every request that names a fallback it no longer has, and Tureen then says which, and on which model's page to take it out.

#### What is left on the account

The editor of a saved **OpenRouter** or **Vercel AI Gateway** host has a part **Account**, below the key, in US dollars. [`tureen hosts account`](command-line.md#hosts) prints the same.

- **On OpenRouter, the key's own figures:** what this key has spent in all, today, this week and this month (days, weeks from Monday and months in UTC), and **This key’s limit**, what is left of it and how often it begins again, or **No limit**.
- **On OpenRouter, Account balance:** what is left of the credit that was bought for the account. In an organization's account only some keys may read it; for another, Tureen says so and shows the key's figures alone.
- **On the Vercel AI Gateway, Account balance** and what the account has spent. The gateway says nothing of one key.

**A key's limit is not the account's balance.** The limit is the most this key may spend; a key with much left of its limit is refused all the same once the account's credit is gone.

**Unknown** means that the host gave no figure Tureen could read, not that nothing is left or was spent.

The host is asked only when you look: once as you open the editor, and again with **Refresh** or by the command. Tureen never asks in the background, and keeps none of it.

### Model lists

Model lists appear before capability checks, and only the selected model is checked. Models known to be embedding-only are left out of every generation mode, but stay available in **Knowledge** and **Manage Models**. Decision and image models are listed only in their own tabs. Opening an empty model selector retries discovery. Unknown capabilities remain supported for older servers.

### Speed

**Fast**, chosen in a [chat](chats.md#speed) or for an [agent](agents.md#speed), answers sooner at about twice the price. It is offered for the models known to have it, and for no other type of host:

- **OpenAI:** `gpt-4o`, `gpt-4o-mini`, `gpt-4.1`, `gpt-4.1-mini`, `gpt-5.1`, `gpt-5.2`, `gpt-5.3-codex`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.5`, GPT-5.6 luna, sol and terra, GPT-6 luna, sol and astra, GPT-6.1 sol and terra, GPT-6.2 sol and astra, and GPT-6.3 astra, with their dated snapshots and healthcare variants. At **Standard**, Tureen names no speed, so one set in your OpenAI project holds.
- **Anthropic:** Claude Fable 5.2, Claude Mythos 5.2 and Claude Opus 5.5.

A host may answer a Fast request at standard speed, and then charges the standard price; a reply's statistics say what served it. On Anthropic, Fast has limits of its own: a request refused over them, or because the host is overloaded, before anything was answered is sent once more at standard speed. Each speed also has its own [prompt cache](#prompt-caching) there, so the first request after a change of speed writes the cache once more; no thinking is lost by it.

### Reply detail

**Reply Detail**, chosen in a [chat](chats.md#reply-detail) or for an [agent](agents.md#reply-detail), asks the model for shorter or fuller replies. It is offered for the **OpenAI** models known to take it, and for no other type of host: `gpt-5`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5-pro`, `gpt-5.1`, `gpt-5.2`, `gpt-5.2-pro`, `gpt-5.3-codex`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.4-nano`, `gpt-5.4-pro`, `gpt-5.5`, `gpt-5.5-pro`, GPT-5.6 luna, sol and terra, GPT-6 luna, sol and astra, GPT-6.1 sol and terra, GPT-6.2 sol and astra, and GPT-6.3 astra, with their dated snapshots and healthcare variants. At **Automatic**, Tureen asks for nothing and the model decides.

## Prompt caching

A host that caches keeps the start of a request for a short while, and a later request that begins the same way reads that part from the cache instead of the host working through it again. A chat's later turns and an agent's requests each begin with everything the one before sent, so most of each request can be read from the cache.

- **Always on, with no switch.** Tureen marks two places in each request, the end of the system prompt and the end of the conversation, where the host takes markers: on an **Anthropic** host for every model, and on **OpenRouter** and the **Vercel AI Gateway** for Anthropic's models, those whose name begins `anthropic/`. Every other host and model is sent what it was sent before. Google's models cache by themselves, on a **Google Gemini** host and through the gateways, with no marker.
- **In a reply's figures,** **Cached: … tokens** is the part of the prompt read from a cache, and **Written to cache: … tokens** the part written to one for the next request to read. The second is shown only where it is above zero. Below it, **Of it for an hour: … tokens** is what was written to be [kept for an hour](#a-cache-kept-for-an-hour).
- **What it costs,** as measured on these hosts: a request sent once, with nothing after it to read what it wrote, cost a little more with the markers than without; an agent's run of several requests cost much less, since each request after the first read nearly all of itself from the cache. A [compact](agents.md#compact) of an agent's earlier work, **Generate Text** and a comparison's columns are requests sent once.
- **What ends it.** A change near the start of a request, such as other tools or another system prompt, means the rest is written again. In a chat that uses [knowledge](knowledge.md), each turn's passages go with that turn only, so a later turn reads only the system prompt from the cache.

### A cache kept for an hour

An **Anthropic** host keeps its cache for five minutes after it was last used. An agent's run that waits longer, for an approval, a long command or a sub-agent, finds it gone and pays to write all of it again. With **Keep an Agent Run’s Cache for an Hour** on, in the host's editor under **Manage Hosts**, what a run writes to the cache is kept for an hour.

- **What it costs.** Writing to the cache then costs 2 times the input's price, and not 1.25 times. Reading from it costs the same as before.
- **When it pays.** Only where a run waits more than five minutes. For runs that go on without waiting, leave it off, as it is to begin with.
- **Agents' runs alone,** with their sub-agents. A chat, a [compact](agents.md#compact) and every request sent once keep the five minutes.
- **From the next run.** A run goes on to its end by the switch as it was when the run began, also after it waited or Tureen was started again.

## Reasoning carried between turns

On **OpenAI**, **Anthropic** and **Google Gemini** hosts, a model's reasoning comes back beside its reply, signed or encrypted by the host, and Tureen keeps it as it came and sends it back, unread, in its place in the later turns of the chat or the run. The model then goes on from its own reasoning, rather than from its answers alone.

- It goes back only to the host and the model that made it. After a change of host or model, none is sent.
- It is not shown (the thinking a reply shows is the host's summary), and it is not in an export or the sidebar's search.
- Where the host refuses a request for what it carried, such as after the host's key was changed to another account's, the request is sent once more without it, and that reasoning is not sent again.

## What each company keeps and sees

A cloud host is sent everything a request holds: the system prompt, the conversation so far, its images and PDFs (each as the file or as its text), the tools offered, and in an agent's run each tool's result, such as a file the agent read. What a company keeps of it, and for how long, is that company's own: Tureen cannot change it. Below is what the companies' pages said when they were read, Anthropic's and Google's on 17 December 2026, OpenAI's, OpenRouter's and Vercel's on 26 December 2026; pages change, so read them again before sending anything private. For anything that must stay on your computer, use a local host.

### What OpenAI keeps and sees

This section covers the **OpenAI** API-key host. For plan use, read the [ChatGPT privacy notice](#chatgpt-privacy-notice).

- **Training.** "As of March 1, 2023, data sent to the OpenAI API is not used to train or improve OpenAI models (unless you explicitly opt in to share data with us)." ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.)
- **How long.** "By default, abuse monitoring logs are generated for all API feature usage and retained for up to 30 days, unless longer retention is required by law..." ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.) Another page says it so: "Except for certain endpoints and features listed in our platform documentation, OpenAI may securely retain API inputs and outputs for up to 30 days to provide the services and to identify abuse." ([OpenAI's page on enterprise privacy](https://openai.com/enterprise-privacy/), updated January 8, 2026, read on 26 December 2026.)
- **Nothing stored, by Tureen's request.** Every request to a chat model, a chat's or an agent's, asks OpenAI to store nothing (`store: false`); one for an image, a decision or an embedding, or to have a request counted, has no such field. Tureen asks chat models through OpenAI's Responses API, which "has a 30 day Application State retention period by default, or when the `store` parameter is set to `true`". The page read does not say in so many words what `store: false` changes there. Of another of OpenAI's APIs, chat completions, it says that the field skips saving the completion, and "It doesn't change abuse monitoring retention." By its table, the abuse monitoring logs of the Responses API are kept for 30 days. ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.)
- **Zero data retention** is an agreement between you and OpenAI, and Tureen has no setting for it. OpenAI says of it, and of its Modified Abuse Monitoring: "Currently, these controls are subject to prior approval by OpenAI and acceptance of additional requirements." ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.)
- **A web search.** The page read does not say where the queries of the host's search go, or how long they are kept. ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.) What a search costs is under [OpenAI](#openai).
- **Images and files.** "Image and file inputs are scanned for CSAM content upon submission." Where one is flagged, "the image will be retained for manual review, even if Zero Data Retention…", the sentence going on to its other controls. The page read does not say whether a file sent inside a request is kept as part of it. ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.) How Tureen sends a PDF is under [OpenAI](#openai).
- **Prompt caching.** "Prompt caching may store encrypted key/value tensors in GPU-local storage as application state. This data is stored on the local GPU machines and is not retained after the 24-hour expiration." ([OpenAI's page on your data](https://developers.openai.com/api/docs/guides/your-data), no date shown, read on 26 December 2026.)

### What Anthropic keeps and sees

- **How long.** Anthropic says it deletes inputs and outputs on its backend within 30 days of receipt or generation. Its exceptions: a service with longer keeping under your control, such as its Files API, which Tureen does not use; an agreement that says otherwise, such as one for zero data retention; enforcing its Usage Policy; and the law. Inputs and outputs flagged by its automated systems are kept for up to 2 years, and their trust and safety classification scores for up to 7 years. ([Anthropic's privacy page on how long it stores an organization's data](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data), dated July 1, 2026, read on 17 December 2026.)
- **Training.** Anthropic says it will not use inputs or outputs from its commercial products to train its models by default, unless you report feedback on them or choose to allow it; feedback is kept for up to 5 years. ([Anthropic's privacy page on model training](https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training), dated August 18, 2026, read on 17 December 2026.)
- **A web search.** With the host's search on, the words of each search go to Anthropic: "The API runs the searches and provides Claude with the results." The page does not say which search service runs them, or where the queries go from there. On the Claude API a search costs $10 per 1,000 searches, beside the tokens, and a search that failed is not billed. ([Anthropic's page on the web search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool), no date shown, read on 17 December 2026.)

### What Google keeps and sees

- **Nothing stored, by Tureen's request.** Every chat and image request asks Google to store nothing (`store: false`); a decision's request has no such field. The pages read say nothing of what that changes. What follows is Google's own all the same.
- **Paid use.** Google says it does not use your prompts or responses to improve its products, and "logs prompts and responses for a limited period of time, solely for detecting and preventing violations". ([Gemini API Additional Terms of Service](https://ai.google.dev/gemini-api/terms), effective March 23, 2026, read on 17 December 2026.)
- **Logs.** Google says it keeps the data it uses to detect violations for 55 days ([Gemini API usage policies](https://ai.google.dev/gemini-api/docs/usage-policies), no date shown, read on 17 December 2026). Logging is on by default for calls of the Interactions API, which Tureen's chats and images use, and logs are kept for at most 55 days by default, or 7, 14 or 28 days as set ([Gemini API logs policy](https://ai.google.dev/gemini-api/docs/logs-policy), no date shown, read on 17 December 2026).
- **The free tier is different.** For its unpaid services, Google says it uses what you send and the responses "to provide, improve, and develop Google products", and that "human reviewers may read, annotate, and process your API input and output". Which terms apply is a matter of your Google account, not of Tureen. ([Gemini API Additional Terms of Service](https://ai.google.dev/gemini-api/terms), effective March 23, 2026, read on 17 December 2026.)
- **A web search.** With the host's search on, the model writes one or more search queries and Google runs them on Google Search. Google bills each search query the model decides to run: $14 per 1,000, with 5,000 a month free on Gemini 3 and later models. ([Grounding with Google Search](https://ai.google.dev/gemini-api/docs/google-search), no date shown, read on 17 December 2026.) Google's terms ask that an answer grounded on a search be shown with its search suggestions; Tureen shows them as links under the reply, not in Google's own styling ([Gemini API Additional Terms of Service](https://ai.google.dev/gemini-api/terms), effective March 23, 2026, read on 17 December 2026).
- **Images.** "All generated images include a SynthID watermark." ([Gemini API image generation](https://ai.google.dev/gemini-api/docs/image-generation), no date shown, read on 17 December 2026.)

### What the gateways promise

A gateway passes each request on to a provider, which has its own rules. So two companies see it: the gateway, and the provider that answers. What follows is what the gateways said on 26 December 2026.

What each gateway keeps itself:

- **OpenRouter.** "we do not retain prompts or responses after processing, except when you explicitly choose to have us store them or when retention is needed for CSAM review". ([OpenRouter's page on zero data retention](https://openrouter.ai/docs/guides/features/zdr), no date shown, read on 26 December 2026.) Its privacy policy says: "Any text or data you input into the Service ("Inputs") that include personal data will also be collected by us." It also says "We do not persist image, audio or video files beyond the duration necessary to route the request, except as required for abuse detection, security, billing, or legal compliance" and "OpenRouter does not use your Inputs or Outputs for model training." ([OpenRouter's privacy policy](https://openrouter.ai/privacy), last updated December 2, 2026, read on 26 December 2026.)
- **The Vercel AI Gateway.** "AI Gateway has a ZDR policy and does not retain the prompts or responses in your requests." It does "record request metadata for billing, observability, and debugging, such as the model, provider, token usage, cost, and duration." ([Vercel's page on zero data retention](https://vercel.com/docs/ai-gateway/security-and-compliance/zdr), last updated 2026-12-17, read on 26 December 2026.) "AI Gateway does not use your prompts or responses for training purposes." ([Vercel's page on prompt training](https://vercel.com/docs/ai-gateway/security-and-compliance/disallow-prompt-training), last updated 2026-12-15, read on 26 December 2026.)

What the providers do is another matter, and is what the host editor's switches are for ([Which providers a gateway may use](#which-providers-a-gateway-may-use)). They ask the gateway to choose by the providers' rules; Tureen cannot check what a provider then does. With both off, and nothing set in your account there, the gateways' own defaults hold:

- **OpenRouter:** "Some Model Providers may use your Inputs and Outputs for model training or improvement." ([OpenRouter's privacy policy](https://openrouter.ai/privacy), last updated December 2, 2026, read on 26 December 2026.) By default it allows "providers which store user data non-transiently and may train on it." ([OpenRouter's page on choosing providers](https://openrouter.ai/docs/guides/routing/provider-selection), no date shown, read on 26 December 2026.)
- **The Vercel AI Gateway:** "By default, AI Gateway does not route based on the data retention policy of providers." ([Vercel's page on zero data retention](https://vercel.com/docs/ai-gateway/security-and-compliance/zdr), last updated 2026-12-17, read on 26 December 2026.) "By default, AI Gateway doesn't filter providers by their training policies." ([Vercel's page on prompt training](https://vercel.com/docs/ai-gateway/security-and-compliance/disallow-prompt-training), last updated 2026-12-15, read on 26 December 2026.)

What each switch and the region promise:

- **OpenRouter, Only Providers That Keep Nothing.** Requests go only to providers with zero data retention, which OpenRouter says "means no routine storage of prompts or responses after processing, apart from the CSAM exception described on this page."
  - It still allows providers that may keep a request only to prevent abuse, which it calls Safety Retention, unless your OpenRouter account itself is set to **ZDR only**, in its privacy settings. Google, for one, "may retain prompts that its safety classifiers flag, for up to 90 days, for abuse monitoring."
  - A provider's cache in memory is not counted: "OpenRouter has taken the stance that in-memory caching of prompts is *not* considered "retaining" data."
  - It covers the choice of a provider alone: "It does not apply to plugins and tools you choose to enable, such as web search." ([OpenRouter's page on zero data retention](https://openrouter.ai/docs/guides/features/zdr), no date shown, read on 26 December 2026.)
  - The switch adds to your account's settings and never loosens them.
- **OpenRouter, Only Providers That Do Not Train on Requests.** Requests go only to providers that do not collect them or train on them; in OpenRouter's words, "use only providers which do not collect user data." ([OpenRouter's page on choosing providers](https://openrouter.ai/docs/guides/routing/provider-selection), no date shown, read on 26 December 2026.) A free model that trains on requests is then refused.
- **Vercel, Only Providers That Keep Nothing.** Requests go only "to providers that commit to zero data retention for the selected model."
  - Vercel does not vouch for it: "Provider ZDR on AI Gateway is self-reported."
  - It needs a paid plan, bought credits or a Token Pass: "Paid Pro and Enterprise teams can use ZDR. Hobby and Pro trial teams need purchased AI Gateway credits or an active Token Pass."
  - It does not cover "tools that a provider runs."
  - A provider's cache, which "can be up to 24 hours", is allowed: "AI Gateway doesn't count this short-lived cache as retaining data."
  - Provider keys of your own are skipped by default while it is on. ([Vercel's page on zero data retention](https://vercel.com/docs/ai-gateway/security-and-compliance/zdr), last updated 2026-12-17, read on 26 December 2026.)
  - Without a paid plan, bought credits or a Token Pass, Vercel refuses each request and says so.
- **Vercel, Only Providers That Do Not Train on Requests.** Requests that use Vercel's own provider keys go "only to providers that don't train on your prompts or responses. For requests that use your own provider keys, your agreement with the provider applies." ([Vercel's page on prompt training](https://vercel.com/docs/ai-gateway/security-and-compliance/disallow-prompt-training), last updated 2026-12-15, read on 26 December 2026.)
- **Vercel, Region.** "Regional inference controls where a provider runs your model." It does not say where Vercel receives the request: "It doesn't pin where your request reaches AI Gateway: your request can terminate and be processed in any Vercel region before AI Gateway forwards it to the provider." "Abuse and safety monitoring is separate": a provider keeps flagged requests under its own policies. ([Vercel's page on regional inference](https://vercel.com/docs/ai-gateway/security-and-compliance/regional-inference), last updated 2026-12-16, read on 26 December 2026.) A model with no endpoint in the region is refused, and picture models have none.

## API keys

Keys are stored through libsecret in the desktop keyring (using its portal backend in Flatpak), separately from the host database and conversation history. They are never written to the database or included in exports.

- Leave the key field blank when editing a host to keep its existing key: **Leave blank to keep the existing key.**
- **A key is sent only to the server it was saved for.** When you change a host's address to another server, its saved key is removed: another server is another scheme (`http` or `https`), another host name, or another port. A port written out that is the scheme's own, such as `https://example.org:443` for `https://example.org`, is the same server, and case does not count in the scheme and the host name. A change of the path alone, a trailing slash, or the user and password in the address keeps the key. An address that cannot be read counts as another server. While you type such an address, the hint under the key field no longer says the key is kept; a key typed there then is saved for the new address. Saved with no key typed, the host manager says **Its address now names another server, so its saved API key was removed and is not sent there. Edit this host to enter a key for the new address.** The host is then one with no key. Of the types that take a key, only those whose key is optional, LM Studio and OpenAI-Compatible Server, have an address you can change: a type that requires a key has a fixed one.
- If the keyring is unavailable, **Use for This Session** keeps the entered key in memory until Tureen exits. After restarting, enter it again unless a previously saved key is available.
- Removing a host also removes its saved key. A keyring failure leaves the host in place so you can retry.
- The keyring also holds, each kind apart from the others and from hosts' keys: the secret values of [MCP servers](mcp-client.md) and of granted folders, the token of [MCP over HTTP](mcp-server.md), and a token for SkillsMP, if you save one on the Skill Manager's **Search SkillsMP** page. That token is sent to skillsmp.com with a search and nowhere else, is never shown again, and is removed with **Clear** on the same page. Without a keyring it cannot be saved, and the search works without it.
- [The settings file](settings-file.md) carries your hosts to another computer without their keys: a host whose key is optional arrives with none, to be entered by editing it, and one of a type that requires a key is added in the host manager, with its key.

## Managing models on Ollama servers

**Manage Models** works with Ollama servers:

- **Download Model…** pulls a model, with a progress bar and expandable download details.
- Delete models you no longer need. When a model has been used for knowledge embeddings, the confirmation reports the affected documents, indexes, and vectors; see [Knowledge and RAG](knowledge.md#deleting-embedding-models).
- View model details, including size, parameters, Modelfile, template, and license.
- Switch between **Installed** and **Running** models for the selected host. Running models show memory, VRAM, context length, and expiry, and refresh every five seconds while that view is visible.
- **Unload** a running model to free its memory while keeping its downloaded files. Unload is unavailable while Tureen has an active response using the model.

Cloud hosts show their available models without download, deletion, running-model, or unload controls.

![Tureen model manager](../screenshots/tureen-manage-models.png)

## Loading models on LM Studio

On an **LM Studio** host, **Manage Models** loads and unloads the models LM Studio has. It does not download or delete them: do that in LM Studio.

**Load** is on a model's details, under **In Memory**, which says how the model stands:

| It says | What it means |
| --- | --- |
| **Not loaded** | **Load** loads it, with the **Context Size (tokens)** you gave it above, or with LM Studio's own size where you gave none |
| **Loading…** | A load can take minutes. It goes on if you close the page or **Manage Models**, and is shown again when you open the page; it is given up after ten minutes |
| **Loaded** | The model is loaded with the size shown, which is yours where you gave one |
| **Loaded with another context size** | Both sizes are shown. **Reload** unloads the model and loads it with yours |
| **Not known** | LM Studio did not say, and why. An older LM Studio cannot say which models are loaded, nor load them for Tureen, so there is no button |

- **A size larger than the model takes** is refused before LM Studio is asked. A load LM Studio refuses, for too little memory for instance, says so in LM Studio's own words. After a failed **Reload** the model is no longer loaded.
- **Running** lists what is loaded, with its context size and **Unload**. LM Studio can hold several copies of one model; each has a row. A request to the model is answered by the first. Tureen never loads a second copy: **Reload** unloads every copy first.
- **Others may use the same server.** **Unload** and **Reload** take the model from them too. Tureen refuses both only while something in Tureen itself is using the model.
- **While a model is loading,** a chat or a run with it is refused until the load ends.
- **A request never makes Tureen load or reload a model.** Where none is loaded, LM Studio may load the model itself as the request comes, and then with its own context size, not yours. To have yours, press **Load** first.

## Model retention

On Ollama servers, the composer's **Chat Settings** page sets how long a model stays loaded after a request: the server default, unload after the reply, five or thirty minutes, indefinitely, or a custom duration in seconds. The setting applies to requests from that tab. Ollama Cloud manages model retention itself.
