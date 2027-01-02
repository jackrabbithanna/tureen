# The recorded runs

`tools/recorded.sh` plays a fixed set of runs of Tureen's against a scripted host and writes down all that came of them. Two
recordings are compared, and the comparison says in words what differs. It is how a change that is to change nothing is proved to.

```sh
tools/recorded.sh compare                 # record this tree, and compare it with the kept recording (about a minute)
tools/recorded.sh record /var/tmp/now     # record it into a folder; `record FOLDER chat own_plan` plays those scenes alone
tools/recorded.sh record kept             # record it in place of the kept one: for a new scene, on the source the kept one is of
tools/recorded.sh compare /var/tmp/now    # compare a recording with the kept one; a second folder takes the kept one's place
```

A copy of the tree elsewhere records itself. It has no Flatpak build folder of its own, so it is told of one:
`TUREEN_FLATPAK=/path/to/tureen/_flatpak tools/recorded.sh compare`.

It is not a test of the suite, and CI does not run it. `tests/test_recorded.py` tests the comparison and the labels alone.

| File | What it is |
| --- | --- |
| `reach.py` | **Every import of Tureen's and every patch,** with the reason of each. A move of Tureen's files is mended here alone |
| `scenes.py` | What is played |
| `play.py` | How a scene is played, and what is taken down of it |
| `host.py` | The scripted host: an HTTP server and a WebSocket, in the wire forms of Ollama, Anthropic, OpenAI, OpenRouter and a ChatGPT plan |
| `outside.py` | An outside MCP server, which writes down all it is sent |
| `folder.py`, `folder.tar.xz` | The data folder each scene begins with, and what made it. **It is an input:** it is not made again, for a later Tureen has to open it |
| `labels.py` | What of a recording is replaced because it cannot be fixed: one table, with the reasons |
| `keeping.py` | How a recording is kept: what is long and comes again is in `kept.json`, once |
| `comparing.py` | The comparison |
| `recording/` | The kept recording |
| [`accepted.md`](accepted.md) | The mends that changed it |

**What a scene holds:**

- Every request as the host had it, with the headers Tureen set and the order of the body's members; and every message the outside
  MCP server was sent.
- Each call of a client with its answer or refusal; each run's events as a subscriber was given them, and how their stream ended;
  the notices; the text of what was exported.
- Every row of every table that is new, changed or gone against the folder the scene began with, and what the database is made of;
  the files likewise. Where a scene looks in between, or the daemon is started again, what is stored then too.
- How often each tool ran, counted where it runs; the warnings in the daemon's log; what it wrote to its output, and the code it
  ended with.

**What fails a scene,** so that there is no recording: a request or a reply nobody expected, a notice of a request nobody made, a
run in another state than the script says, a stream that does not end, a daemon that ends by itself or keeps no log, an id inside
a longer word, and the path of this tree in what is kept.

**What it would not notice:**

- Two things that happen at once and may come in either order, where the scene does not hold one of them; and in which order a
  notice of one kind came against one of another.
- Anything a window draws, and how long something takes.
- What a command says while it runs, but in `agent_in_a_folder`: whether a short one is looked at before it ends is chance.
- A limit, a wait or a refusal that no scene reaches; hosts of other kinds; Tureen as an MCP server; a command that runs contained
  (in the folder containment is off, for the sandbox the scenes play in lets no other be made in it).
- SkillsMP and GitHub, for Tureen asks them at public addresses alone, and over TLS, which the scripted host is not; and a
  notification that is really sent: there is no desktop here, and the scene answers for the window that it was shown.
- The table `removed_sessions_notice`, which no scene writes: only the upgrade of a database older than version 47 does. And the
  full text search's own tables, whose content is compared as the rows of the tables they serve.
- What the table in `labels.py` replaces.

**A new scene** is a function in `scenes.py` under `@scene`. Play it ten times before it is kept: where two threads may finish in
either order, hold one (`host.Gate`) until the log has what the other does. Then read its docstring against the recording: that it
plays to its end does not say that it reached what it is for.
