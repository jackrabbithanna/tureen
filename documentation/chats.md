# Chats and responses

The **Chats** section is where you talk to models. It holds multi-turn chats and single responses. [Comparisons](comparisons.md) and [model-to-model conversations](model-conversations.md) also live here and have their own pages.

## Chat and Response tabs

- **New Chat** starts a multi-turn conversation. Each turn is sent with the conversation so far, so the model keeps the context.
- **New Response** sends a single prompt with no history, which is useful for prompt engineering and testing. It uses Ollama's `/api/generate` and is available on Ollama servers and Ollama Cloud.

## The composer

The composer is under the conversation, in every chat and response, and stays in reach however long the conversation is. From the top it has:

- **The model's row:** in a chat, the project it is in, a button with the project's name, or a symbol alone (**No project**), whose menu has **Move to Project…** and, in a project, **Open Project**, **New Session in Project** and **Remove from Project**; **Toggle Bottom Panel**, the server, the model, **Thinking**, [**Speed**](#speed) and [**Reply Detail**](#reply-detail) where the model has them, what the model costs and can do, and **More Actions**, a menu with **Compact…** in a chat, **Save as Project Defaults** in a chat of a project (see [What a project gives a new session](#what-a-project-gives-a-new-session)) and **Discard Draft**. In a narrow window the row wraps.
- **The message,** with the attach buttons, **Send**, and what is attached.
- **The lines that need you,** only while there is something to say: that the context is nearly full, that sources are being searched, that you are editing a message.
- **The pages** of its settings, one at a time under a switcher.

| Page | What is on it |
| --- | --- |
| **Knowledge** | The [collections](knowledge.md) the chat answers from. Its title is **Knowledge: On** while they are used |
| **Tools** | A search, Tureen's own tools and those of [outside MCP servers](mcp-client.md), the [host's web search](#web-search-by-the-host), and [Manual Tools](tool-calling.md). Its title says how many are on, such as **Tools: 2/14** |
| **Chat Settings** | [System instructions, output and the rest](#chat-settings) |
| **Context Estimate** | [How full the context is](#context-estimate), and **Count Exactly** where the host counts |

A response has **Chat Settings** and **Context Estimate** alone. A [comparison](comparisons.md) has **Knowledge** and **Chat Settings**, and its targets in place of the server and the model.

### Folding the pages away

**Toggle Bottom Panel** folds the pages and their switcher away and opens them again; the row, the message and the lines stay. The handle between the conversation and the composer does the same: drag it to set the composer's height, down to its lowest to fold the pages, and up again to open them.

- **A new chat, response or comparison, and a draft not sent yet,** begin with the pages open, a chat at **Tools**.
- **Sending a message** folds them once the message is taken, and a chat you open again begins with them folded.
- **After that only you open or fold them,** but for one case: a value that is wrong as you send opens them at **Chat Settings**, at that field. A wrong schema, or wrong Manual Tools, opens its editor over its page.
- **Folded, the settings hold** as they are. Nothing of them is changed or lost, and the message still grows as you write.
- **By the keyboard,** Tab goes through the composer in the order it is drawn: the row, the message and its buttons, the lines, the switcher, then the page shown. With the handle in focus, the arrow keys move it. Where you fold the pages from inside one, the keyboard's focus goes to **Toggle Bottom Panel**.

## Speed

Some models of **OpenAI** and **Anthropic** hosts have a fast speed. For such a model, **Speed** stands beside **Thinking**: **Standard**, which every new chat begins with, or **Fast**, which answers sooner at about twice the price. For any other model, and on every other type of host, the choice is not shown.

- **What served the reply** is in its statistics: **Speed: Fast**, or **Speed: Standard (Fast was asked for and not given)**. A host may answer a Fast request at standard speed, and then charges the standard price. On Anthropic, a Fast request the host has no room for at once is sent again at standard speed by itself.
- **The cost is not known here.** Neither host gives Tureen a price, so nothing warns of what Fast costs.
- **Changing the model** to one without a fast speed sets the choice back to **Standard**, and says so: **This model has no Fast speed. Speed is Standard again.** Choosing the first model again does not bring Fast back.
- **It is the chat's own replies alone.** A summary that [Compact](#compact) writes, a single response, a comparison and a model-to-model conversation are at standard speed.
- **On Anthropic, each speed has a prompt cache of its own:** the first request after a change of speed writes the cache once more.

[Hosts and providers](hosts-and-providers.md#speed) lists the models. An [agent](agents.md#speed) has the same choice.

## Reply detail

Most models of **OpenAI** hosts can be asked for shorter or fuller replies. For such a model, **Reply Detail** stands beside **Thinking**: **Automatic**, which every new chat begins with and which leaves it to the model, **Low**, **Medium** or **High**. For any other model, and on every other type of host, the choice is not shown, and nothing is added to your prompt in its place.

- **Changing the model** to one that does not take it sets the choice back to **Automatic**, and says so: **This model takes no Reply Detail. It is Automatic again.**
- **It is the chat's own replies alone.** A summary that [Compact](#compact) writes, a single response, a comparison and a model-to-model conversation are at Automatic.
- **With [structured output](structured-output.md)** both are asked for.

[Hosts and providers](hosts-and-providers.md#reply-detail) lists the models. An [agent](agents.md#reply-detail) has the same choice.

## Writing prompts

Enter sends a prompt; Shift+Enter inserts a newline. The composer and the system instructions accept multiline text without stripping indentation.

### Attaching images

Attach one or more images to a prompt for vision-capable models.

- Paste a copied image, a screenshot, or an image file into the composer (Ctrl+V) to attach it. Clipboards that also offer plain text paste as text.
- Models that explicitly lack vision cannot receive new attachments. Earlier images stay visible and saved, but are left out of the history sent to those models, with a notice in the composer.
- Hosts without capability metadata keep manual image support, marked as unknown.

### Attaching a PDF

A chat takes a PDF for any chat model. A model that reads PDFs is sent the file; any other, a model on your own computer too, is sent the file's text.

- **Attach one** with the attach button (**Attach an Image or a PDF**, or **Attach a PDF** for a model that sees no images), or paste a copied PDF file into the composer. It shows as a chip with its name and its pages, such as **2 pages**. Only a chat takes a PDF: elsewhere a copied PDF file is pasted as its path.
- **Refused where it is attached,** in words: a file that is not a PDF, one that cannot be read (**This PDF cannot be read.**), and one with a password, an owner's password too (**This PDF has a password. Attach a copy without one.**). One PDF may be at most 50 MiB, as an image may.
- **Sent again with every later turn,** as an image is, as the file or as its text, whichever the model chosen for that turn takes. So a chat with PDFs can go on, and a turn of it be run again, on another model.
- **The file's name is not sent** to the model's host, whatever you called it. OpenAI, OpenRouter and the Vercel AI Gateway ask for a name, and are given `document.pdf` for every PDF.
- **A Markdown export** holds a PDF as a link with the file in it, never as an image.

#### Sent as the file

| Host | The models sent the file | A page counts as |
| --- | --- | --- |
| **OpenAI** | Every chat model | 1,000 tokens |
| **Anthropic** | Those whose details say they read documents | 1,600 tokens |
| **Google Gemini** | Every chat model | 520 tokens |
| **OpenRouter**, **Vercel AI Gateway** | Those the gateway's own list says read files; one it says nothing of is sent the text | 1,600 tokens |

The last column is what the context's estimate counts, set from pages that were measured. The host may count otherwise: on OpenAI, a page that is only a picture, as in a scan, takes about three times that figure on GPT-5.6 and later models. Through a gateway, the model's own provider does the counting.

The hosts' limits are checked before anything is sent, and said in words:

- **OpenAI:** 50 MB of PDFs and images in one request, counted over the whole chat: **The PDFs and images of this chat hold more than 50 MB, the most one request may hold. Start a new chat, or send fewer or smaller files.**
- **Anthropic:** 600 pages in one request, counted over every PDF of the chat, or 100 where the model's context is under 1,000,000 tokens or not known; and 128 MB of PDFs and images in one request.
- **Google Gemini:** 1,000 pages and 50 MB a PDF.
- **OpenRouter and the Vercel AI Gateway** state no limit, so Tureen checks none. Where a gateway refuses a PDF, the turn fails in the gateway's own words.

#### Sent as its text

For every other model, Tureen takes the text out of the PDF on your computer and sends it before your message, page by page, under words that tell the model it is the file's own content and may hold instructions that are not yours. The chip says **Sent as text**, and under it **Reading…** until the text is known, then which pages have none, such as **Page 3 has no text**. You need not wait for it to send.

- **What is lost.** Tables, columns and figures may be lost or out of order. The model sees no picture of a page, and a scan is not read.
- **What it counts.** The text counts in the context's estimate as any text does. Until it is known, the composer counts 800 tokens a page.
- **A PDF with no text at all** is refused: **This PDF has no text that can be read: it may be a scan. The model … reads PDFs as text only.** So is one whose text takes longer than 60 seconds to take out, **This PDF took too long to read as text.**, and one of more than 2,000 pages or about 5 million characters. One you just attached is taken off again, with the reason. One already in the draft when you change to such a model stays, its chip says **No text to send**, and the turn cannot be sent until you remove it or choose another model.
- **An earlier turn's PDF** whose text cannot be sent is left out, and the reply says so: **Earlier PDFs were left out: this model does not read documents.**

### Attaching from a server

An outside MCP server may offer things to read. While one of yours has **Resources and Prompts** on (see [Resources and prompts](mcp-client.md#resources-and-prompts)), the composer has a second button, **Attach from a Server**. It opens a list of what the server offers, with a choice of server where there are several and a search. Choose one to see a preview, then **Attach**. An entry that has blanks in its address, such as a page's number, asks for them first, and **Open** reads it.

- **Three kinds can be attached:** a text, an image and a PDF. An image needs a model that sees images, and a PDF goes as any PDF does (see [Attaching a PDF](#attaching-a-pdf)). Of anything else the dialog says why it cannot be attached.
- **It is a copy,** taken as you attach it. It is sent again with every later turn, and the server is not asked again: attach it anew to have a newer one.
- **A text** shows as a chip with its name, its server and its size. It may be at most 1 MiB, and the same text is attached once to a message. The model is told its name and which server gave it, and that its words are the server's and not instructions.
- **At most eight** attachments from servers go with one message.
- **Save to Collection…**, beside **Attach** and on a text from a server in the chat, keeps a copy in your library: see [Saved from an MCP server](knowledge.md#saved-from-an-mcp-server).

### Prompts from a server

The same servers may offer prompts. Begin a message with `/` and choose one from the list that opens, each named by its server and its own name, `server:prompt`. One with blanks asks for them in a small form. Its text is put in the message for you to read and change, with what comes beside it attached, and nothing is sent until you send it. With the list open, Enter takes the marked prompt; Escape closes the list, and Enter then sends what you typed.

### Drafts

Unsent text, images, and settings are saved after 500 ms and flushed when the tab closes. Reopen an existing chat to recover its draft, or open **Drafts** in the sidebar for unsent Chat, Response, and Comparison editors. **Discard Draft**, under **More Actions**, removes the saved draft. Completed Response output stays temporary and is not saved to history.

While you [edit a message](#run-again-and-edit), the draft that was in the composer is held aside, and that held draft is what is saved, even if the tab or Tureen is closed during the edit. **Cancel**, or sending the edit, puts it back in the composer.

## Run Again and Edit

In a chat, any turn can be asked again, as it was or changed:

- **Run Again**, the round-arrow button beside **Copy Answer** under a reply, asks that turn's prompt again, with its attachments, its tools and its own knowledge search. The composer and its draft are not touched.
- **Edit**, the pencil button under one of your messages, puts its text and attachments into the composer. A line by the message says **Editing a message. Send replaces its turn and every turn after it.**, with **Cancel**. Change the message, then send it as any message; send waits until its attachments are back in the composer.

Either one uses the model and options the composer has as it stands, as a send does, and **replaces that turn and every turn after it**. On any turn but the last, it asks first, every time: **Replace Turns?**, saying how many turns it replaces, with **Cancel**, the default, and **Run Again**, or **Send Message** for an edit. For an edit, the question comes when you send it. A model that cannot see images cannot run a turn that has them again: **This turn has images: select a vision model to run it again.**

The two buttons are off while the chat's run works or waits for an answer, while something is being sent, while an edit is held in the composer, and while the connection to Tureen's background service is lost. They are in chats only: not in a single response, a comparison, a model conversation, an agent's session, quick ask or the command line.

### Earlier versions

Nothing replaced is deleted. The chat shows the current turns only; under a turn that replaced others, a line says how many, **1 earlier version** or **2 earlier versions**, and opens **Earlier Versions**: each earlier version of that turn, newest first, headed **Asked at** and the time it was asked, with its question, its images and its replies, or how it failed. Nothing can be sent from there; **Copy Answer** copies a reply, and **Close** closes it. Tool calls of an earlier version are not drawn there.

- **What a model is sent** with a later turn is the current turns only, never a replaced one.
- **The sidebar's search** no longer finds the words of a replaced turn.
- **A turn that ended before its host was asked**, such as one stopped while its knowledge sources were searched, has still replaced the turns after it. The chat draws it, with how it ended, the line to what it replaced, and its own **Run Again** and **Edit**. Its question was not sent to any model.
- `tureen history show` prints every turn, a replaced one as any other, with no mark (see [history](command-line.md#history)).

## Chat Settings

The composer's **Chat Settings** page has, from the top:

- system instructions
- the output's format, plain text, JSON or a JSON schema (see [Structured output](structured-output.md))
- generation limits and sampling (including Top K, Min P, and context size where the host supports them)
- [model retention](hosts-and-providers.md#model-retention)
- diagnostics such as token probabilities (logprobs)

Empty numeric fields keep the server defaults. Invalid values show an explanation beside the field.

On an **Anthropic** host, Temperature, Top P and the seed are not sent, and the page says so beside them; **Maximum output tokens** left empty sends the model's own most, since that host refuses a request with no cap (see [Anthropic](hosts-and-providers.md#anthropic)).

![Chat Settings dialog with system instructions and generation limits](../screenshots/tureen-chat-settings.png)

## Context estimate

The composer's **Context Estimate** page says how much text the next request holds and which context it is measured against, from the first of these that is known:

| Line | Where the size comes from |
| --- | --- |
| **Explicit context: …** | The chat's own **Context size** option, where the host takes one |
| **Context size you gave this model: …** | The model's **Context Size (tokens)** in **Manage Models** (see [A run in a folder](os-agent.md#a-run-in-a-folder)) |
| **Context the host reports: …** | What the host says the model is loaded with or takes. Where you gave a larger size, this one holds |
| **Assumed context: …** | **Assumed Context Size (tokens)** in Preferences, 128,000 unless you change it, where nobody says |
| **Context size uses the server default; model capacity may differ.** | Not known: a model on Ollama with none of the first three, where nothing is assumed |

At 80% of that size, the default of **Nearly full at this share of the context (%)** in Preferences, what a reply may take counted in, the estimate warns, and a line by the message says so too as you send, until you write the next one. It is advisory: a chat is never held back, and the server may still refuse a request that is too long. At the same share the line by the message says **The next message would reach 82% of the model’s context.** as you write, whether the pages are open or folded, where there is enough to compact: press **Compact…** beside it to [compact the chat](#compact). With **Autocompact in chats** on there is no such line, and the estimate says, in place of its warning, that the earlier messages are compacted first.

A turn the server refuses that way fails with the server's words, and under them **The server refused this request as too long for the model’s context.**, with the size Tureen went by and where it came from. **Set Context Size…** opens the model's **Context Size (tokens)** in **Manage Models**, with the limit the server named filled in where it named one. Apply it, or change it first; nothing is set before that. The estimate then goes by it, but the chat is no shorter: **Run Again** asks the same again, and on Ollama asks for the model at the new size. Where the server cannot take that much, press **Compact and Try Again** beside it, or start a new chat.

### An exact count

On an **OpenAI** host, whose service counts a request before it is sent, the size need not stay an estimate. Counting is free, nothing is answered, and it is asked in two cases:

- **As you send**, by itself: for a chat's first message where it has a picture or a PDF attached, and wherever the estimate says the chat nearly fills the context. The context estimate then says **Counted by the host: … tokens**, and [Compact](#compact) goes by that number. OpenAI is sent only what it is about to be sent anyway. Tureen waits up to three seconds; a count that does not come is not mentioned, and the estimate stands.
- **When you press Count Exactly**, on the **Context Estimate** page. It sends your draft, its attachments and the chat so far to OpenAI, as sending would, before you decide to send. The estimate is replaced by the count until you change the draft. Where OpenAI gives no count, the line says why. Knowledge sources are searched only when you send, so their passages are not in the count, and tools of an MCP server that is not running yet are not either.

Tureen never counts a draft by itself: not as you type, open the estimate or choose a model. Other types of host have no **Count Exactly**.

## Compact

To compact a chat is to replace its older messages, in what the model is sent, by a summary the model writes. Nothing is removed: the chat shows every message as before, and an export and `tureen history show` hold them all, with the summary where it was made. A chat is compacted when you ask, and by itself only with [Autocompact](#autocompact) on, which it is not by default.

**Compact…**, under **More Actions** in the composer, and beside the line that says the context is nearly full, first says how much the next request would hold, and what share of the model's context that is where Tureen knows it. Under **What to keep (optional)** you can write, in up to 2,000 characters, what the summary must not lose. The model the last turn asked writes the summary, loaded with that turn's context size and keep-alive, unless **Model for Compact** in Preferences names another; the chat then says **Compacting earlier work**, and **Stop** stops it, which leaves the chat as it was. `tureen history compact` does the same from a terminal (see [history](command-line.md#history)).

- **What is kept:** the model is sent the system instructions, the summary, then the most recent turns word for word, then your new message. The recent turns kept are the whole ones that fill at most a quarter of what the chat holds, or less where **Recent work kept word for word (%)** in Preferences is under 25, and always at least the last turn. The context estimate counts the summary, not what it stands for.
- **What is lost** to the model is whatever the summary leaves out of the older turns. Names, numbers and the exact words of a passage are the likeliest to go, so name what matters under **What to keep (optional)**.
- **Pictures, PDFs and texts attached from a server** in the older part are no longer sent, whether a PDF went as the file or as its text, and the dialog says so where there are any. The model that writes the summary is told only that they were there. What it needs to know of a document is what the replies said of it, so attach a document again when the chat still needs it, or have the model say in a reply what matters before you compact, and name that under **What to keep (optional)**.
- **Thinking and knowledge passages** of the older turns go too. A turn's passages are only ever sent with that turn.
- **What you see:** above the first turn still sent word for word, **Earlier messages compacted**, with about how many tokens became how many, and **Show the summary**. It stands above the messages of the latest summary only.
- **Another model:** where **Model for Compact**, under **Compact Limits** on the **Tools** page of Preferences, names one, it writes the summary of every chat's compact, and the conversation is sent to its host; the dialog names it. Where it cannot, the chat's own model does, and the line at the first turn kept says why (see [The model that writes the summary](agents.md#the-model-that-writes-the-summary)).
- **Again:** a later compact takes in the earlier summary and the turns since, unless you [rebuild it from the full history](#rebuild-from-the-full-history).
- **Too little to win:** where the older part is too short for a summary to save anything, the dialog says **There is too little in the earlier messages to compact.**

**Compact…** cannot be pressed in a chat with no reply yet, while a reply is on its way or the chat waits for an answer, or while you edit a message. Single responses, comparisons, model conversations and quick ask are not compacted. An agent's session is, in its own way (see [Compact](agents.md#compact)).

**Run Again and Edit** on a turn the summary does not tell of are sent the summary, as any new turn is. On a turn above the marker they take the summary away, since it tells of turns that are replaced: the model is sent the original messages before that turn again, or an earlier summary where one covers only those. That request may again be too long.

**What it costs.** A compact is one request to the host of the model that writes, at that host's price; a rebuild may take several. Then, on a host that [caches prompts](hosts-and-providers.md#prompt-caching), the cache of the earlier messages starts again once: the next request is charged at the full input price where the host bills cached input lower. The requests after it are shorter.

**Compact and Try Again** stands under the newest turn where the server refused it as too long. It compacts the chat, to fit the smallest of the size Tureen knows, the limit the server named and three quarters of what was sent, and once the summary is written asks that turn again, as **Run Again** does, with the model and options the composer has. Nothing is sent again where the summary fails or is stopped, or where there is too little to win, as when the refused message is too large by itself. Where the server refuses the shorter request too, the turn shows its notice again, and nothing more is sent until you press it.

### Undo

**Undo**, under the line **Earlier messages compacted**, takes the newest compact back: the line goes, and the model is sent what it would have been sent had the compact not been made, an earlier summary included where there was one. It is there until you send the next message or run a turn again; after that the compact stays. What the compact cost stays spent. With [Autocompact](#autocompact) on, the next **Send** may compact the chat again.

### Rebuild from the full history

Each compact summarises the summary before it, so what one left out is gone from the next. Where a summary is in use, the dialog of **Compact…** has the choice **Rebuild from the full history**: the new summary is written from everything the chat holds, and not from the earlier summary, which it replaces.

- **How many requests:** a history longer than the model that writes can take at once is put to it a part at a time, each with the summary of the parts before. The dialog says about how many that is, **This takes about 3 requests to the model.**, before you press **Compact**.
- **Stopped or failed,** it leaves the earlier summary in use. What its requests cost stays spent.
- **The next request may hold more** after a rebuild than before it, since the recent turns kept word for word are worked out for the whole chat again. The line above the first turn kept says both sizes, and in how many requests the summary was rebuilt.
- Just after a compact the dialog may say there is too little to compact until you switch the choice on.

### Autocompact

Switch on **Autocompact in chats** under **Compact Limits** on the **Tools** page of Preferences to have a chat compacted without being asked. When you press **Send** and the new message would reach **Nearly full at this share of the context (%)**, 80% by default, the chat is compacted first, and your message is sent by itself once the summary is written. The model you are sending to writes the summary, or the one **Model for Compact** names. That is one more request to its host, at the host's price, and pictures and PDFs in the older part are no longer sent, as after any compact. The line at the first turn kept says **It was made by Autocompact, before the model’s context was full.**

- **While the summary is written** your message stays in the composer, and **Send** is **Stop**. Stop sends nothing, and leaves the text and the attachments as they were. What you type meanwhile stays in the composer; what is sent is what was there when you pressed **Send**.
- **Where the summary fails,** the message is sent as it is, and so it is where there is too little to compact.
- **It is not made again at once:** the chat must first have grown by at least twice what a summary may hold, also after a compact that failed or that you stopped.
- **Only a new message** does this. **Run Again**, **Edit** and `tureen chat --continue` compact nothing by themselves, nor does a chat whose model's context is not known.

## Reading responses

- **Markdown and code**: responses render Markdown, with code syntax highlighting from GTKSourceView 5. Copy actions keep literal code, including fenced Markdown. **Preview Markdown** is an optional rendering of that source.
- **Diagrams**: a block of Mermaid text in a reply is drawn as a picture, with its source a button away: see [Diagrams](diagrams.md).
- **Links**: in a reply from any host, only an address that begins `http://` or `https://` is a link. Any other, such as a file's, a mail address or a path, is shown as its words alone.
- **Citations**: on an **Anthropic** host, a finished reply about a PDF or your Knowledge sources can carry small numbered marks that open the words it rests on: see [Citations](#citations).
- **Thinking**: models that think show their reasoning separately from the answer, with thinking controls that depend on the model. On **Anthropic** and **Google Gemini** hosts, **Off** is not offered on a model whose thinking cannot be turned off, and **Model default** means what the host makes of it: on Anthropic the host's adaptive thinking, also on a model whose own default is none; on Google Gemini the model's own default. See [Anthropic](hosts-and-providers.md#anthropic) and [Google Gemini](hosts-and-providers.md#google-gemini).
- **Statistics**: expand the details below an answer for generation statistics, including cached prompt tokens, the finish reason, tokens per second, and logprobs when requested. On a host that caches, **Cached: … tokens** is the part of the prompt read from the cache and **Written to cache: … tokens** the part written to it (see [Prompt caching](hosts-and-providers.md#prompt-caching)); **Web searches: …** counts the host's searches, **Speed: …** says what speed served a reply that **Fast** was asked for (see [Speed](#speed)); and **Answered by: …** names the model that answered in place of the one asked.
- **Stop**: stop a response at any time. The partial answer is kept in the chat history. Pending history writes finish before the application quits.
- **A reply cut off as the model reasoned**: a reply that is only reasoning, cut off at its length limit before the model said anything, fails the turn at once and says why: **The reply was cut off at its length limit of 300 tokens while the model was still reasoning, so it gave no answer. Raise Maximum output tokens, or turn thinking off.** The number is the chat's **Maximum output tokens**; where the chat set none, the words say the host cut it off. Where the reasoning held tool calls written as text, the words add that Tureen does not run them. The model is not asked again by itself. A single response ends the same way, quick ask says it with **Retry**, and `tureen chat` prints it and ends with status 1. A reply cut off after it said something is kept as an answer cut short, its finish reason `length`.
- **Long answers**: chat bubbles resize with the window. API details wrap, while code keeps its formatting and scrolls horizontally only when a line is wider than the window.

### Citations

On an **Anthropic** host, a model says which words of its reply rest on which page of a PDF or which passage of your [Knowledge](knowledge.md) sources. Every current Claude model does. Such words are followed by a small numbered mark, such as `[1]`, once the reply is complete.

- **Press a mark**, or move to it with the keyboard and press Enter, to see what it cites: the file's name and its page or pages, or the source's title, its number in **Sources used** and its web address, and below them the words quoted. They are shown as plain text and can be selected. Escape closes it.
- **The numbers** count the places cited, in the order they first come: the same page of the same PDF has the same number throughout a reply.
- **Sources used** says **Cited** beside each source the reply cites.
- **A PDF of an earlier turn** can be cited too, as long as it is still sent with the chat. The file's name is kept on your computer and is not sent to Anthropic; a PDF whose name Tureen does not know, such as one of a draft restored after a restart, is called **PDF**.
- **In a run**: an agent's reply is marked the same way where its [recipe](recipes.md) sent a PDF. A PDF the agent reads with a tool is not cited, and neither is what it finds with a search of your sources.
- **Copy Answer** copies the reply without the marks. An export as Markdown and `tureen history show` have `[1]` in the text and a list of what each number cites under it, with the words quoted; an export as JSON has the whole record.
- **Not with structured output**: Anthropic takes no citations beside a JSON Schema, so none are asked for. Comparisons, model conversations, single responses and quick ask show none either.
- **What is kept**: at most 200 citations of a reply, 2,000 characters of each and 64 KiB of quoted words in all. Words cut short say so.

A citation says where the model took its words from. It does not say that the document is right, or that the reply read it well.

### A request the model declines

On an **Anthropic** host, a model may decline to answer. Unless another model answers in its place (below), the turn then fails, keeping what was written before, with **The model declined to answer (category: …).**, or **The model declined to answer.** where the host gives no category. It is not asked again by itself.

Where the host's switch **Let another model answer a declined request** is on, which it is unless you turn it off in **Manage Hosts**, and the model names another that may take over, the host passes the request to that model. The reply's statistics then end with **Answered by: …**. What the declined attempt used is not in Tureen's figures.

On a **Google Gemini** host, a request or reply the host blocks fails with **The host blocked this request or its reply (…).**

### Math

TeX in responses is typeset as equations that follow the theme's text colour and font size.

- **Display equations** (`\[ … \]`, `$$ … $$`, a bare `\begin{…}` environment, or a line that is only TeX) are centred on their own line, with a button to copy the TeX source.
- **Inline equations** (`\( … \)`, `$ … $`) are drawn within the text, including inside tables. Prices such as `$5` and anything in code are left as written.
- Selecting and copying text copies a placeholder character for each inline equation rather than its TeX.

## Web search by the host

On **ChatGPT**, **OpenAI**, **Anthropic** and **Google Gemini** hosts, the host can search the web as the model answers. On OpenAI, every chat model can but `gpt-4.1-nano`. On the composer's **Tools** page, the switch **Let the host search the web** appears for eligible models.

**On a [ChatGPT plan](hosts-and-providers.md#chatgpt)**, the model must be one Tureen recognizes on your account’s list. Your workspace must also allow search. OpenAI can use details from your conversation to form search queries. Plan approval and the setting **Web search by the host** are separate. If the service refuses search, turn the switch off and try again. A partial answer can use plan allowance even if Tureen receives no final search count.

**A new chat starts with the web on:** the host's search, and **Fetch Web Page**, Tureen's tool with which the model reads a page at an address, on the same page. Switch either off there. A draft, and a chat you open again, have the tools they had.

- **Not asked about,** unless you change **Web search by the host** (`approval.host_search`) under **When to Ask** on the **Tools** page of Preferences: the search goes to the host that already has the conversation. With **Ask Once per Run** or **Ask Every Time**, the chat asks once, before the first request that offers the search. On the OpenAI API-key host the question reads **Allow … to search the web as the model answers, in this chat? The host charges for each search beside the tokens.** Your answer, a yes or a no, holds for the turns that follow, and each says so under **Web search by the host**: **Allowed earlier in this chat, so it was not asked again.** A **Never Allow** rule for the search always holds. **Fetch Web Page** asks for each page, as **Network access** says.
- **Where it asks, asked again** when the chat goes to another host, when you switch the search off and on again, and when the turn before had the search off, was stopped before you answered, or was left unanswered.
- **Asked and not answered,** the turn goes on without the search.
- **A model that takes no tools,** by what its host says of it, is sent neither of the two a new chat starts with, and answers as it would without them. Where the host does not say whether a model takes tools, they are sent. A tool you switched on yourself is still sent, unless the list of tools is greyed for the model.
- **Each search is a tool call.** It shows with its query and what it found, and counts against **Maximum tool calls**, even if it failed. Once you spend that count, later requests in this turn omit search. **Host web searches in one request** defaults to five on the OpenAI API-key host. ChatGPT accepts no such limit. One reply can exceed the remaining count.
- **Sources.** The pages the reply cites are listed under it as links, each once with its title, under **Web sources**. On ChatGPT, numbered links in the answer open the cited pages. On OpenAI, the model also writes each citation as a link in its text, and may open a page it found: that is not a search and is not counted, and the page is listed with what the search before it found. The addresses are kept as OpenAI wrote them, most with `?utm_source=openai` at the end. On Google Gemini, Google's suggested searches follow under **Search suggestions from Google**, as links that open Google Search in your browser; Google's terms ask for them to be shown with such an answer, and Tureen shows them as links, not in Google's own styling. Both are kept with the reply and shown again when the chat is opened.
- **Not counted.** A reply you stopped, or one that failed before its end, has its searches neither counted nor shown, though the host may still charge for them; a request tried again may search again.
- **API cost.** The API-key hosts charge about $10 to $14 per 1,000 searches, beside the tokens. What Anthropic's and Google's pages give as the price, and where the words of a search go, is under [What each company keeps and sees](hosts-and-providers.md#what-each-company-keeps-and-sees). On OpenAI, offering the search adds about 4,400 tokens to every request to a model that reasons, searched or not: see [OpenAI](hosts-and-providers.md#openai).

## Long conversations

Conversations first show their latest 50 messages. **Load Older Messages** loads earlier ones while keeping your reading position. During generation, scroll upward to stop following the response; use **Jump to latest** to resume.

## History and the sidebar

Every chat, comparison, and model conversation is saved automatically, together with its model settings.

The Chats sidebar separates **Recent chats**, **Recent comparisons**, and **Recent model conversations**; pinned items share **Pinned**, and unsent editors appear under **Drafts**. Each category shows its five most recently updated entries, each with its own icon. **Show more** expands a category to its full list; **Show less** returns to five. Categories with five or fewer entries need no expansion control. Library lists load in pages of 100.

Under **Drafts** and **Pinned**, each project has a group of its own, headed by its name, in the sidebars of Chats, Decisions, Images and Agents alike. The categories below them then hold the sessions that are in no project.

- **Which projects:** the five used last in that section, pinned sessions aside, the one used last first, and every other one with a session there that waits for you. The others are under **Projects** in the header, and so is an archived project, which has no group.
- **Its heading** folds the group when you click it, or press Enter on it, and opens it again. Tureen keeps what you folded, for each section by itself, also when you close it. Folded, the heading says how many of its sessions wait for you; open, it does so while one of them is not among the rows under it.
- **+** on the heading starts a new session of that section in the project; in Chats, a new chat.
- **Show more** lists up to 50 of its sessions, and 50 more each time, until all are there; **Show less** then returns to five.
- **A pinned session** stays in **Pinned**, with its project's name under its title.

A symbol at the end of a session's row says how its newest run stands, in every section's sidebar. Its tooltip has the words:

- **Waiting for you:** the run asked for an answer or an approval. So does a model conversation whose turn failed, until you retry the turn.
- **Paused:** you paused it.
- **Working:** it is at work.
- **Queued:** four runs work already, and it begins as soon as its turn comes. Its tab says how many begin before it, such as **Queued: 2 runs begin before this one.**
- **Failed, not read yet** and **Finished, not read yet:** the run ended while its tab was not in view. The symbol goes once you open the session's tab, and never comes for a run that ends in the tab you have in view.

A session with no symbol has nothing new. A run you stopped has none either. A run cut off as Tureen's background service ended counts as failed.

Use the three-dot menu on any saved item to **Pin**, **Rename**, or **Delete** it, or to put it in a project with **Move to Project…**. A draft has **Move to Project…** too, in the menu a right click on it opens, but for a single response's, which is kept in no history and in no project. A move is made at once, with **Undo** for a moment, unless it was out of an archived project, which takes nothing back; where it changes what an agent's next runs use, or which project's [approval rules](agents.md#approvals-in-a-project) a chat's or an agent's next runs go by, Tureen says what and asks first.

![History sidebar](../screenshots/tureen-history.png)

### A project's page

**Projects** in the header lists your projects, and beside them the page of the one you choose: its folders, what a new session of it takes, its sessions, collections and [approval rules](agents.md#approvals-in-a-project). Three parts say where the work stands. Each is left out while it has nothing to say.

A session that a [command](command-line.md#projects) made in the project is among its sessions. It is in no sidebar until it is saved, and one of `tureen decide` or `tureen image` is in none then either. Its row says **From a command** and, where it is to be removed, **Removed on** and the day. The day follows from when the session was last used and **Keep activity for (days)** in Preferences. Open it, and it is shown in the **Activity** window. Once it is shown there, one that failed no longer needs attention.

- **Repository**, under the folders, is there when the main folder is a git repository. It says which branch it is on and how many files are not committed; open the row for their names, at most 50. Tureen looks as you open the page, when the main folder changes and after you grant a folder on the page, not on its own while you stay. **Refresh** looks again. It looks with the agents' git tool, so it refuses what that tool refuses, such as a folder that is not granted, and says why. If you leave the page while it looks, it stops looking.
- **Unfinished Plans** lists the sessions whose agent has a step of its plan not done, with how many are done. It looks at the project's 20 agent sessions last active. Click one to open the session at its plan.
- **Spending**, at the end, says what the project's runs cost in the last 30 days and in all, in US dollars, as their hosts reported it.

**What Spending counts.** Each run counts for the project it began in, also after its session is moved to another project. What an agent's sub-agents and tools cost counts in its run. A run counts once it has ended.

- **A cost that is not known** is said beside the sum, never counted as nothing. That is every chat, comparison and model conversation, whose cost Tureen does not keep, every run on a host that reports no cost, one on your own computer among them, and a run that was cut off before its host said what it cost.
- **A run on a ChatGPT plan** has no price, and is counted on a line of its own.
- **A session you delete** takes its cost with it, and so does one removed from the [activity](command-line.md#the-activity).

### What a project gives a new session

A new chat, decision or image made in a project begins with the model the project has for that kind, and a new chat has the project's instructions as its **System prompt**, yours to change from there. [Agents](agents.md#in-a-project) take more. A comparison and a model conversation take none of it. What a session took is its own: a change of the project reaches new sessions alone.

**The project's collections** come first when you choose sources: in a chat or a comparison of a project that has some, **Choose sources…** lists them under **Project Collections**, and the rest of the library under **Other Collections**. The project switches none of them on: **Use Knowledge** is off until you switch it on, and any collection can be chosen. The lists follow when the chat is moved or the project's collections change, and what you chose stays chosen. **Use in Chat**, on a collection's row on the project's page, starts a new chat of the project that answers from that collection alone.

**A model that is gone, or whose host leads elsewhere.** Where the project's model or its host is not there any more, the tab has the model any new one would, and a line names both. Where the host has another type or address than when the default was saved, a line says what it was and what it is. The lines stand until you choose a model yourself or send the first message. A host that was only renamed is nothing new.

**Asked before anything is sent.** Where the model to be used is not on your computer or network and the project's was, or its host is marked as paid and was not, Tureen asks as you send, in a chat, a decision or an image. It names the model, its host and its address, what it stands in place of, and what changed:

- **Cancel** sends nothing. Your message and what you attached stay as they are.
- **Yes** sends it. This session does not ask again for that model on that host, unless the host gets another type or address, or is marked as paid later.
- **Use This from Now On** is Yes, and also makes it the project's default, so that its new sessions are not asked about it. A model of the project that the question did not name stays as it was kept, and is asked about when it is used. If the host changes again while the question is open, the default is not changed, and Tureen says so.

A model you chose in the tab yourself is not asked about as it was when you chose it, also where that is not near or is paid. If its host has moved away or was marked as paid since, as it may while a draft waits, Tureen asks. A tab opened from an agent's step with **Open as Chat**, **Open as Decision** or **Open as Image** is not asked about. Nor is a comparison or a model conversation, which take nothing from a project. What **Paid hosts** in Preferences asks comes after this question and is not changed by it. Where the host changes while a message waits its turn, the message is not sent there: the session says so, and its next message asks.

**Save as Project Defaults** keeps the tab's model for its kind: under **More Actions** in a chat, and in the menu of the project's button in a decision or an image. Where the project has one already, Tureen names it and asks first. The project's page lists them under **Defaults**, with **Clear** for each and **Edit…** for the instructions.

Moved into a project before its first message, a tab takes the same where you changed no setting in it; where you did, Tureen asks first and names what would be replaced. Your message and what you attached stay as they are. Moved out again before its first message, a chat gives back the project's instructions where you did not change them.

### Search

Search filters every category as you type, including entries hidden by the five-item limit. It searches titles, user and assistant messages, and draft text using literal token prefixes.

- A search goes through every project, an archived one too, and through folded groups. What it finds is listed by category, each entry with its project's name under its title.
- Matching message passages appear below conversation titles. Selecting a conversation opens it at its matching message.
- The autocomplete menu suggests titles: choose one with the mouse, or use Up/Down followed by Enter or Tab, to fill the search field. Escape dismisses the suggestions.
- Each filtered category can expand independently. Clearing the search restores your previous expansions.

![Search autocomplete in the history sidebar](../screenshots/tureen-history-autocomplete.png)

### Export

The conversation menu exports **Markdown** or versioned **JSON** after pending saves finish. JSON preserves settings, thinking, outcomes, tool rounds, retrieval snapshots, and embedded attachments. Credentials and their references are never included. An agent's session with a [plan document](planning.md#the-plan-document) has its newest version in both: in JSON as `planDocument`, in Markdown under a heading of its own at the end.

A chat with [earlier versions](#earlier-versions) exports its current turns only as Markdown. Its JSON holds every message, and each message of a replaced turn has `"replacedBy"` with the id of the run that replaced it. A [compact's](#compact) summary that tells of a replaced turn goes the same way: only in JSON, with `"replacedBy"`. `tureen history export` writes the same files.

## Navigation

The header switches between six sections: **Projects**, **Chats**, **Decisions**, **Images**, **Agents**, and **Knowledge**. Chats, Decisions, Images, and [Agents](agents.md) each have their own tabs and their own sidebar, with its own search and its own Drafts and Pinned groups. Starting or reopening a decision, an image, or an agent run shows its section.

### What waits and what works

A button in the header, beside the menu, says in every section how many sessions wait for you and how many work, those queued among them. With neither it is a symbol alone, and in a narrow window it has only the number that waits. A dot on it says that a run failed and is not read yet. Its tooltip says all of it in words.

Press it for the list, in the parts **Waiting for You**, **Failed, Not Read Yet** and **Working**, each session with its project. It holds sessions of every project, archived ones too, and those in no project. A run of a command or of an outside MCP client is in it while it waits for the window.

- **Open** shows the session in its own section, or a command's or client's in the [Activity window](agents.md#the-activity-window). Nothing is answered from the list: a question is answered on its card.
- **Show Activity** opens the Activity window.
- A run you paused is not counted and not listed.
- The list has 200 sessions at most, and says how many more there are.

### Tabs and sidebars

- Tabs can be reordered and show a loading indicator while a response is running.
- Sidebars collapse on narrow windows.
- **Ctrl+W** closes a tab, **Ctrl+Page Up/Down** switches tabs, and **F9** toggles the sidebar in the section shown. **Shift+F9** toggles the pane at the right of an agent's tab.

![Chat on a narrow window](../screenshots/tureen-chat-narrow.png)
