# Tureen on the GNOME desktop

Tureen meets the GNOME desktop in three places besides its own window. Typing in the Activities overview can find your chats. Files can hand an image or a document to Tureen with **Open With**. And **Quick Ask** is a small window for one question and its answer, which a key can open.

Session links and the launcher's other actions (**New Chat** and the rest) are described with the command line, in [Session links and desktop actions](command-line.md#session-links-and-desktop-actions). Notifications are described in [Agent runs](agents.md#notifications).

## Desktop search

With desktop search switched on, typing in the Activities overview shows Tureen's sessions whose titles match, under Tureen's name and icon, from the first two letters. Pressing Enter on one, or clicking it, opens that session in Tureen, in its section, starting Tureen if it is not running. Clicking Tureen's own icon beside its results opens Tureen and does nothing more.

**What is found:** the sessions the sidebars list, the history of each section: chats, comparisons, model-to-model conversations, decisions, images and agent runs. Each word you type is matched as the start of a word, and every word must match, as the sidebar's own search does. At most ten results are shown. The second line of a result is its kind (**Chat**, **Comparison**, **Model to Model Conversation**, **Decision**, **Image** or **Agent Run**), or, for a session found by its text, the line of text that matched.

**What is never found:** what a command or an outside MCP client did (the [Activity window](agents.md#the-activity-window) lists those, until you keep one in the history), single responses, quick ask's sessions, collections, documents and recipes.

**The two switches** are in Preferences, on the **General** page, under **Desktop Search**. Both are off until you switch them on.

| Switch | What the overview shows |
| --- | --- |
| **Show sessions in desktop search** (`search.enabled`) | Off: nothing from Tureen. On: sessions found by their titles |
| **Include message text** (`search.message_text`) | On: sessions found by what you and the model wrote too, with the line found. Tool results and thinking are never searched. It can be changed only while the first switch is on |

GNOME Settings, under **Search**, also has a switch of its own for Tureen. Either one off, and Tureen shows nothing in the overview. In the Flatpak, GNOME's switch for Tureen is off to begin with: switch Tureen on there as well as in Preferences. With a native install it is on to begin with.

**Nothing is sent anywhere.** The desktop asks a small program of Tureen's, which opens Tureen's own database read-only, reads the two switches and the matching titles or messages, and answers. It never writes to the database, never starts Tureen's background service and never connects to a model. While the database is being upgraded, or is of another version than the program knows, it shows nothing. Where the database is, is in [Data and upgrades](data-and-upgrades.md#where-tureen-keeps-your-data).

**Two limits seen on a real desktop:**

- **With Tureen's window already open, a result may open in it without bringing it forward.** The session opens, but the desktop shows a notice that Tureen is ready instead, and clicking the notice brings the window forward. GNOME gives a search provider no activation token, only a time, and without one the desktop does not let a window that is already open take the focus. No way around it was found. With Tureen closed, the window that opens has the focus as usual.
- **With two installs of Tureen, a native one and a Flatpak, one of them answers the desktop's search, not both,** and the desktop may start the other to open a result. Both use the same application id, and the desktop takes the files of whichever install comes first in its list of data folders. Keep one install, or expect search and the launcher to reach that one.

Desktop search has been tried on GNOME 50 with a native install, and in the Flatpak on 2026-12-13: once GNOME's switch for Tureen was on, sessions were found by their titles and by message text, and a result opened Tureen with Tureen closed.

## Open With

In Files, right-click a file → **Open With** offers Tureen for these types. Tureen is never made the default application for any of them.

| Type | MIME type | What Tureen does |
| --- | --- | --- |
| PNG, JPEG, WebP and GIF images | `image/png`, `image/jpeg`, `image/webp`, `image/gif` | Attaches it to a new chat |
| PDF | `application/pdf` | Asks: import it into a collection, or cancel |
| Plain text and Markdown | `text/plain`, `text/markdown` | Asks: attach its text to a new chat, import it into a collection, or cancel |

From a terminal, `tureen` followed by a file's address does the same, several files at once too:

```sh
tureen file:///home/you/notes/ideas.md
```

A bare path such as `tureen notes.md` is not a file to open: it is taken as a command, and refused as one.

**What a file is** is decided from its content, never its name: a PNG named `.txt` is attached as an image, text named `.png` is asked about as text, and bytes named `.png` that are no image, PDF or text are refused. Any UTF-8 text with no NUL byte is text, source code too; UTF-16 text is refused, as `tureen chat --file` refuses it.

**Nothing is ever sent.** Opening puts the files into Tureen for you to look at; only you send.

- **Images** attach to one new chat, all of them together, as an image pasted into the composer does (see [Attaching images](chats.md#attaching-images)). If the chat's model turns out to take no images, the chat says so and will not send them.
- **Documents** get one question for all the documents opened together: **Open “ideas.md”?** for one, **Open Documents?** for several. **Cancel** is the default and does nothing.
  - **Attach to a New Chat** is offered when one of them is text. Each text file's text goes into the new chat's composer under a line with the file's name, as `tureen chat --file` puts it into a prompt, after anything the composer already holds, a blank line between. Images opened at the same time are in that same chat. A PDF cannot be attached; one among them is named in a notice and left out.
  - **Import into a Collection…** opens **Add Files** with the files already in it. Choose a collection or make one there, then **Import**: each file is extracted and shown for review before it is added, as an import from the library is (see [Importing](knowledge.md#importing)).
- **The largest files:** an image 50 MiB, a text file 16 MiB, a PDF 50 MiB. An image is also refused, as one that cannot be read, when it declares more than 64 million pixels, its width times its height: Tureen reads the size from the file's header before anything decodes it, so a small file that declares a huge picture costs nothing. The same bound holds wherever Tureen shows or sends an image file.

The header is read for PNG, JPEG, GIF, WebP, TIFF and BMP. An image of another format, which only a file attached by its path can bring (AVIF, HEIF, SVG and the like), is bounded by its size in bytes alone, and so is an image pasted from the clipboard, which the toolkit decodes before Tureen sees it.

**Refused, in one notice that names each file:** a folder, a file that cannot be read, a file of a type Tureen does not open, a file larger than its limit, and a web address (`http`, `https`, `ftp`), which is never fetched. The files that were not refused open as above.

Open With has been tried on GNOME 50 with a native install, every type above among them, and in the Flatpak on 2026-12-13 with an image from a folder the Flatpak has no permission for, and a text file: each was attached to a new chat.

## Quick ask

Quick ask is a small window with no header bar: a line to type a question, and the answer streamed beneath it as formatted text. Tureen's main window is not opened.

It is a **plain chat**: no tools, no knowledge, no attachments, no presets and no recipes. Nothing it does needs your approval.

**Opening it:**

- **Quick Ask** in the menu of Tureen's icon in the dock or the app grid (right-click).
- The command `tureen quick-ask`. With Tureen running, the running Tureen opens it and the command ends at once; with none, the command is Tureen, running for as long as quick ask is open. It prints nothing and takes no arguments.
- A key, once you bind one: see [Binding a key](#binding-a-key).

With quick ask already open, each of these brings the same window forward.

**Its model** is the setting **Quick ask model** (`quick_ask.model`), any model of any host. With none chosen, it asks the **Default model** (`default_model`) on the default host. Both are in Preferences, on the **General** page, under **Models**. The picker in the quick ask window lists the models a chat tab may use and sets **Quick ask model**; its first entry, **Default model**, clears it. With neither set, the window says so: **No model is set for quick ask. Choose one below, or fill “Quick ask model” or “Default model” in Preferences, under General.**, with **Open Preferences**.

**Using a ChatGPT plan.** Connect your account in [Manage Hosts](hosts-and-providers.md#chatgpt). Opening Quick Ask leaves the plan idle. Choose the host and **Refresh models list** to see its models. Check the host, the local label for your account and workspace, and the model beside your question. This also works with **Default model**. If the selection changes, check it before sending again.

Quick Ask uses the plan without a question while **Ask before each use** is off for that host in [Manage Hosts](hosts-and-providers.md#when-tureen-asks-before-using-the-plan). When it is on, choose **Allow Once** for each question, follow-up or **Retry**. The line **Using ChatGPT plan** shows either way. Quick Ask sends text and the earlier turns, without tools, web search, Knowledge or files. At a limit, open **Manage usage** and review usage before trying again. If the model is unavailable, choose another in the picker. Sign in again only through **Manage Hosts**.

Closing cancels plan use and removes Tureen’s temporary copy. A question already sent can still count against your plan. After the answer finishes or you stop it, **Continue in Tureen** keeps the exchange without sending it again. The next turn is a chat's: Tureen asks about it if **Ask before each use** is on.

**Asking:**

- **Enter** sends the question. The answer streams in beneath it.
- **Stop** stops the answer; what came is kept.
- Another question follows in the same exchange: the model sees the earlier questions and answers, and they stay in view above it.
- **Escape** closes the window.

**Continue in Tureen** moves the exchange into Tureen's history as an ordinary chat, titled as any chat is from its first question, and opens it in the main window, starting the main window if it is not open. Quick ask then closes, and the chat stays. From there it is a chat like any other: listed, searched, exported, and found by desktop search if that is on.

**Closing forgets.** Closing quick ask any other way (Escape, closing the window, quitting Tureen) deletes the exchange, a reply still coming included. It never appears in the history, the sidebar's search, desktop search, the Activity window or an export, no notification is sent for it, and no draft is kept. While quick ask is open, the exchange is kept in Tureen's database like any run; if Tureen stops before it can delete it, it is deleted the next time Tureen's background service starts.

**When something fails,** the reason is said in words under the question, with **Retry**, which asks the same question again in its place. If you then **Continue in Tureen**, the chat shows the turn asked again, with its answer, and under it a line, "1 earlier version", that opens the turn that failed, with its failure, to read. A lost connection to Tureen's background service is said too, and the next question connects again; if the background service had started again in the meantime, the earlier questions are gone, and quick ask says the new one starts afresh.

## Binding a key

Two ways, which can be used together.

| | The command | **Set Shortcut…** in Preferences |
| --- | --- | --- |
| Where | GNOME Settings, as a custom shortcut | Preferences → General → Models → **Quick ask shortcut** |
| Works when | Always: it also starts Tureen | Only while Tureen is running: its window or quick ask is open |
| Who chooses the key | You, in GNOME Settings | You, in the desktop's own dialog |
| Shown | Everywhere | Only where the desktop offers the Global Shortcuts portal |

### The command

This is the way that always works.

1. Open GNOME Settings → **Keyboard** → **View and Customize Shortcuts** → **Custom Shortcuts**.
2. **Add Shortcut**. Give it a name, such as Quick Ask, and as its command:
   - for a native install:

     ```sh
     tureen quick-ask
     ```

   - for the Flatpak:

     ```sh
     flatpak run io.github.jackrabbithanna.Tureen quick-ask
     ```

3. Set the key, then **Add**.

Preferences, under **Models**, gives the same steps and the command for the install you are running, ready to select and copy.

### Set Shortcut… in Preferences

Where the desktop offers it, through its Global Shortcuts portal, Preferences has a row **Quick ask shortcut** under **Models**. Where the desktop does not, the row is not shown, and the command above is the way.

- **Set Shortcut…** asks the desktop, which shows its own dialog: there you confirm the key, or choose another. Tureen proposes Ctrl+Alt+Q; the desktop and you decide. Once bound, the row shows the key in the desktop's words. Cancelled, nothing changes.
- **The key works only while Tureen is running,** with its main window or quick ask open. With Tureen closed, the key does nothing; the command above starts Tureen as well.
- **As Tureen starts,** it asks the desktop for the key again, and the desktop answers without a dialog while it remembers the key.
- **Turn Off** stops Tureen listening for the key, and Tureen no longer asks for it as it starts.
- **The key itself is the desktop's.** It is changed or removed in the desktop's settings, not in Tureen. If you remove it there, the next start of Tureen shows the desktop's dialog again; cancelling it turns **Quick ask shortcut** off.
- Pressing the key opens quick ask, or brings it forward if it is open. The desktop sends an activation token with the key, and Tureen gives it to the window, so that the window can take the focus from another application.

**What was tried.** On GNOME 50 with a native install, a trial of the calls Tureen makes showed the desktop's dialog, the key bound, the key arriving with another application's window focused, and, at a second start, the desktop answering without a dialog. Tureen's own row, the focus of the window the key opens, and a key removed in the desktop's settings are still to be seen there. In the Flatpak on 2026-12-13, **Quick Ask** from the launcher, `flatpak run io.github.jackrabbithanna.Tureen quick-ask` and the shortcut set with **Set Shortcut…** in Preferences, through the desktop's portal, each opened quick ask; a key bound in GNOME's Custom Shortcuts was not tried there.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| **Show sessions in desktop search** (`search.enabled`) | Off | Shows the history's sessions in the Activities overview, found by their titles |
| **Include message text** (`search.message_text`) | Off | Finds them by what you and the model wrote too, and shows the line found |
| **Quick ask model** (`quick_ask.model`) | None | The model quick ask asks, on any host; none, and it asks the default model |
| **Default model** (`default_model`) | None | The model commands and quick ask use on the default host |
| **Quick ask shortcut** (`quick_ask.shortcut`) | Off | Whether Tureen asks the desktop for quick ask's key as it starts; set by **Set Shortcut…** and **Turn Off** |

| Command | What it does |
| --- | --- |
| `tureen quick-ask` | Opens quick ask, starting Tureen if it is not running |
| `flatpak run io.github.jackrabbithanna.Tureen quick-ask` | The same, for the Flatpak |
