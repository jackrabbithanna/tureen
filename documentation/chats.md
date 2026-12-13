# Chats and responses

The **Chats** section is where you talk to models. It holds multi-turn chats and single responses. [Comparisons](comparisons.md) and [model-to-model conversations](model-conversations.md) also live here and have their own pages.

## Chat and Response tabs

- **New Chat** starts a multi-turn conversation. Each turn is sent with the conversation so far, so the model keeps the context.
- **New Response** sends a single prompt with no history, which is useful for prompt engineering and testing. It uses Ollama's `/api/generate` and is available on Ollama servers and Ollama Cloud.

The host and model selectors stay visible at the top of every tab. Expand **Options** for thinking, tools, output formatting, and **Chat Settings…**; its label summarizes which controls are active.

## Writing prompts

Enter sends a prompt; Shift+Enter inserts a newline. The composer and the system instructions accept multiline text without stripping indentation.

### Attaching images

Attach one or more images to a prompt for vision-capable models.

- Paste a copied image, a screenshot, or an image file into the composer (Ctrl+V) to attach it. Clipboards that also offer plain text paste as text.
- Models that explicitly lack vision cannot receive new attachments. Earlier images stay visible and saved, but are left out of the history sent to those models, with a notice in the composer.
- Hosts without capability metadata keep manual image support, marked as unknown.

### Drafts

Unsent text, images, and settings are saved after 500 ms and flushed when the tab closes. Reopen an existing chat to recover its draft, or open **Drafts** in the sidebar for unsent Chat, Response, and Comparison editors. **Discard Draft** removes the saved draft. Completed Response output stays temporary and is not saved to history.

While you [edit a message](#run-again-and-edit), the draft that was in the composer is held aside, and that held draft is what is saved, even if the tab or Tureen is closed during the edit. **Cancel**, or sending the edit, puts it back in the composer.

## Run Again and Edit

In a chat, any turn can be asked again, as it was or changed:

- **Run Again**, the round-arrow button beside **Copy Answer** under a reply, asks that turn's prompt again, with its attachments, its tools and its own knowledge search. The composer and its draft are not touched.
- **Edit**, the pencil button under one of your messages, puts its text and attachments into the composer. A bar above the composer says **Editing a message. Send replaces its turn and every turn after it.**, with **Cancel**. Change the message, then send it as any message; send waits until its attachments are back in the composer.

Either one uses the model and options the composer has as it stands, as a send does, and **replaces that turn and every turn after it**. On any turn but the last, it asks first, every time: **Replace Turns?**, saying how many turns it replaces, with **Cancel**, the default, and **Run Again**, or **Send Message** for an edit. For an edit, the question comes when you send it. A model that cannot see images cannot run a turn that has them again: **This turn has images: select a vision model to run it again.**

The two buttons are off while the chat's run works or waits for an answer, while something is being sent, while an edit is held in the composer, and while the connection to Tureen's background service is lost. They are in chats only: not in a single response, a comparison, a model conversation, an agent's session, quick ask or the command line.

### Earlier versions

Nothing replaced is deleted. The chat shows the current turns only; under a turn that replaced others, a line says how many, **1 earlier version** or **2 earlier versions**, and opens **Earlier Versions**: each earlier version of that turn, newest first, headed **Asked at** and the time it was asked, with its question, its images and its replies, or how it failed. Nothing can be sent from there; **Copy Answer** copies a reply, and **Close** closes it. Tool calls of an earlier version are not drawn there.

- **What a model is sent** with a later turn is the current turns only, never a replaced one.
- **The sidebar's search** no longer finds the words of a replaced turn.
- **A turn that ended before its host was asked**, such as one stopped while its knowledge sources were searched, has still replaced the turns after it. The chat draws it, with how it ended, the line to what it replaced, and its own **Run Again** and **Edit**. Its question was not sent to any model.
- `tureen history show` prints every turn, a replaced one as any other, with no mark (see [history](command-line.md#history)).

## Chat Settings

**Chat Settings…** opens an adaptive dialog for:

- system instructions
- generation limits and sampling (including Top K, Min P, and context size where the host supports them)
- [model retention](hosts-and-providers.md#model-retention)
- diagnostics such as token probabilities (logprobs)

Empty numeric fields keep the server defaults. Invalid values show an explanation beside the field.

![Chat Settings dialog with system instructions and generation limits](../screenshots/tureen-chat-settings.png)

## Reading responses

- **Markdown and code**: responses render Markdown, with code syntax highlighting from GTKSourceView 5. Copy actions keep literal code, including fenced Markdown. **Preview Markdown** is an optional rendering of that source.
- **Thinking**: models that think show their reasoning separately from the answer, with thinking controls that depend on the model.
- **Statistics**: expand the details below an answer for generation statistics, including cached prompt tokens, the finish reason, tokens per second, and logprobs when requested.
- **Stop**: stop a response at any time. The partial answer is kept in the chat history. Pending history writes finish before the application quits.
- **A reply cut off as the model reasoned**: a reply that is only reasoning, cut off at its length limit before the model said anything, fails the turn at once and says why: **The reply was cut off at its length limit of 300 tokens while the model was still reasoning, so it gave no answer. Raise Maximum output tokens, or turn thinking off.** The number is the chat's **Maximum output tokens**; where the chat set none, the words say the host cut it off. Where the reasoning held tool calls written as text, the words add that Tureen does not run them. The model is not asked again by itself. A single response ends the same way, quick ask says it with **Retry**, and `tureen chat` prints it and ends with status 1. A reply cut off after it said something is kept as an answer cut short, its finish reason `length`.
- **Long answers**: chat bubbles resize with the window. API details wrap, while code keeps its formatting and scrolls horizontally only when a line is wider than the window.

### Math

TeX in responses is typeset as equations that follow the theme's text colour and font size.

- **Display equations** (`\[ … \]`, `$$ … $$`, a bare `\begin{…}` environment, or a line that is only TeX) are centred on their own line, with a button to copy the TeX source.
- **Inline equations** (`\( … \)`, `$ … $`) are drawn within the text, including inside tables. Prices such as `$5` and anything in code are left as written.
- Selecting and copying text copies a placeholder character for each inline equation rather than its TeX.

## Long conversations

Conversations first show their latest 50 messages. **Load Older Messages** loads earlier ones while keeping your reading position. During generation, scroll upward to stop following the response; use **Jump to latest** to resume.

## History and the sidebar

Every chat, comparison, and model conversation is saved automatically, together with its model settings.

The Chats sidebar separates **Recent chats**, **Recent comparisons**, and **Recent model conversations**; pinned items share **Pinned**, and unsent editors appear under **Drafts**. Each category shows its five most recently updated entries, each with its own icon. **Show more** expands a category to its full list; **Show less** returns to five. Categories with five or fewer entries need no expansion control. Library lists load in pages of 100.

Use the three-dot menu on any saved item to **Pin**, **Rename**, or **Delete** it.

![History sidebar](../screenshots/tureen-history.png)

### Search

Search filters every category as you type, including entries hidden by the five-item limit. It searches titles, user and assistant messages, and draft text using literal token prefixes.

- Matching message passages appear below conversation titles. Selecting a conversation opens it at its matching message.
- The autocomplete menu suggests titles: choose one with the mouse, or use Up/Down followed by Enter or Tab, to fill the search field. Escape dismisses the suggestions.
- Each filtered category can expand independently. Clearing the search restores your previous expansions.

![Search autocomplete in the history sidebar](../screenshots/tureen-history-autocomplete.png)

### Export

The conversation menu exports **Markdown** or versioned **JSON** after pending saves finish. JSON preserves settings, thinking, outcomes, tool rounds, retrieval snapshots, and embedded attachments. Credentials and their references are never included.

A chat with [earlier versions](#earlier-versions) exports its current turns only as Markdown. Its JSON holds every message, and each message of a replaced turn has `"replacedBy"` with the id of the run that replaced it. `tureen history export` writes the same files.

## Navigation

The header switches between five sections: **Chats**, **Decisions**, **Images**, **Agents**, and **Knowledge**. Chats, Decisions, Images, and [Agents](agents.md) each have their own tabs and their own sidebar, with its own search and its own Drafts and Pinned groups. Starting or reopening a decision, an image, or an agent run shows its section.

- Tabs can be reordered and show a loading indicator while a response is running.
- Sidebars collapse on narrow windows.
- **Ctrl+W** closes a tab, **Ctrl+Page Up/Down** switches tabs, and **F9** toggles the sidebar in the section shown.

![Chat on a narrow window](../screenshots/tureen-chat-narrow.png)
