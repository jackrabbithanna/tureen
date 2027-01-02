# Development

How to build Tureen natively, run its checks, and understand how it is put together. For the quickest way to build and run it, see [Build](../README.md#build) in the README.

## Native build with Meson

### Requirements

- Python 3.11+ and PyGObject
- GTK 4.18+, libadwaita 1.9+, libsoup 3. A later version is planned to need GTK 4.22
- libsecret 0.20+ with Secret 1 introspection
- jsonschema 4.26+, pypdf, and Markdown
- sqlite-vec 0.1.9, and SQLite 3.41+ with extension loading
- [PyYAML](https://pyyaml.org) 6.0 (MIT), to read the header of a skill's `SKILL.md`
- [GTKSourceView](https://wiki.gnome.org/Projects/GtkSourceView) 5, for code highlighting
- The librsvg introspection data (Rsvg 2.0) and pycairo, for equations and for diagrams
- [ziamath](https://ziamath.readthedocs.io) (in `requirements.lock`), for equations
- JavaScriptCore 6.0 with its introspection data (part of WebKitGTK), for diagrams

Without ziamath, display equations are shown as TeX source and simple inline equations as plain text. Without librsvg or pycairo, equations are drawn through GTK's image loader, which can fail inside a sandbox.

A diagram needs JavaScriptCore to be drawn at all, and librsvg and pycairo to be shown or made a PNG. Without JavaScriptCore, diagrams are shown as their Mermaid source. With JavaScriptCore alone, `tureen diagram` still prints one in characters, checks one and writes an SVG.

The Flatpak manifest uses GNOME 51 and builds the current checkout. It bundles checksum-pinned dependencies for aarch64 and x86_64, including sqlite-vec 0.1.9 and pypdf 6.18.0. librsvg, pycairo and JavaScriptCore come from the GNOME runtime.

### Building

On a Debian/Ubuntu installation whose GTK and libadwaita packages meet the minimum versions above, install the development and introspection packages, then the locked Python dependencies:

```bash
sudo apt-get install meson ninja-build gettext desktop-file-utils python3-venv python3-gi \
  libgtk-4-dev libadwaita-1-dev libsoup-3.0-dev libsecret-1-dev \
  gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-soup-3.0 gir1.2-secret-1 \
  libgtksourceview-5-dev gir1.2-gtksource-5 gir1.2-rsvg-2.0 python3-gi-cairo \
  gir1.2-javascriptcoregtk-6.0
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python -m pip install -r requirements.lock
```

On Fedora, the package with JavaScriptCore and its introspection data is `javascriptcoregtk6.0`.

Then build and install:

```bash
meson setup build
meson compile -C build
meson install -C build
```

Run `tureen` to start the application.

### Installing another build

Each build carries a stamp, a hash of the Python sources, schemas, built-in skills and Mermaid file it installs. The next time Tureen starts, it closes a background service of another build with the same version number and starts its own, so the code just installed is what runs.

- **Close Tureen's window before you install.** A window open during an install keeps its old code, and starting Tureen again only raises that window.
- **Runs that are working are closed as interrupted;** those waiting for an answer stay as they wait. A command never interrupts a run: see [Another version running](command-line.md#another-version-running).
- **The `tureen mcp` connections of outside MCP clients end** with the background service. Each client connects again by its own means.
- **The same code installed again interrupts nothing:** its stamp is the same.

## Validation

Run `meson test -C build --print-errorlogs` after building.

- Regression tests use temporary databases and a local HTTP fixture server; they never contact your model servers.
- GTK tests require a display. Set `TUREEN_REQUIRE_DISPLAY=1` to reject missing GTK coverage, as CI does. `tools/ci-test.sh` runs the complete suite under Xvfb.
- CI also runs `ruff check .` and `mypy`, configured in `pyproject.toml`, and fails on any finding. Install the versions pinned in `.github/workflows/validation.yml` to run them locally.
- CI builds the GNOME 51 Flatpak on x86_64 for every push to a pull request and runs core compatibility tests on Python 3.11. It builds and tests on aarch64 as well where the pushed commit's message holds `[arm]`, on a push to `main`, and when the workflow is started by hand: do so before a pull request is merged.
- CI runs the regression tests in each Flatpak as five jobs and the core tests on Python 3.11 as three, each with about the same time. `TUREEN_TEST_PART=1/2 meson test -C build` runs the first half here and `2/2` the second; the test files are dealt out by the seconds each took in CI (`tests/seconds.json`, written by `tools/test_seconds.py`), and a new file needs no list. Without the variable the whole suite runs. A run of more than one file ends with the seconds each file took.
- `TUREEN_TEST_NAMES` runs only the tests whose names hold one of its words, separated by spaces or commas; a word with `*` is a pattern for the whole name, `module.Class.method`. `TUREEN_TEST_PATTERN` takes one glob of files or several with spaces between. With `TUREEN_TEST_PATTERN=test_chat_view.py TUREEN_TEST_NAMES=too_long` only that file is loaded and only its tests with `too_long` in their names run. A run that finds no such test fails.

GNOME Builder builds the repository Flatpak manifest from the current checkout. For a command-line Flatpak build without installing, use:

```bash
flatpak-builder --user --force-clean /tmp/tureen-flatpak-build io.github.jackrabbithanna.Tureen.json
```

Translations have their own checks; see the [translation guide](../po/README.md).

### Keeping up with new models

Most of what Tureen knows of a model comes from the host's list at run time, but some tables and figures are kept by hand in the source, and go stale as providers ship models and change their APIs. [What to update as new models come out](model-updates.md) lists each one, where its truth is and how to check it without cost, with a prompt to give Claude Code from time to time to check them all.

### Updating Mermaid

Mermaid, which draws the [diagrams](diagrams.md), is in the source tree, in `src/diagrams/mermaid/`:

| File | What it is |
| --- | --- |
| `mermaid.min.js`, `LICENSE`, `THIRD_PARTY_NOTICES` | Mermaid's own, copied unchanged from its npm package |
| `SOURCE` | Which version they are, where the package came from, and its hashes |
| `adwaita-sans.json` | Tureen's own: the widths of the letters of Adwaita Sans, by which Mermaid measures text without the font |

For a new version:

1. **Fetch the package** from the npm registry, check its SHA-512 against the `integrity` the registry gives for that version, and unpack it outside the source tree.
2. **Copy the three files,** unchanged. Write the version, the address, the date and the new hashes into `SOURCE`, and the version and the address into `THIRD-PARTY-NOTICES` at the top of the source tree.
3. **Make the font table again** with `tools/mermaid_font_table.mjs`, which needs Node.js. Its first lines have the command, and `SOURCE` says which font file it takes.
4. **Look at the configuration.** `SECURE` in `src/diagrams/settings.py` lists every key of Mermaid's configuration, so that a diagram's text can set none. Compare it with the keys of the new version, and add the new ones.
5. **Draw the test set anew** with `python3 -B tests/test_diagram_set.py write`, in the environment Tureen runs in, and read what `git diff` shows under `tests/fixtures/diagrams`. Look at the pictures that changed: each change should be one you can explain.
6. **Run the tests of the renderer, the hints and the skill:** `test_diagrams.py`, `test_diagram_set.py`, `test_diagram_faults.py` and `test_builtin_skills.py`. They hold the hints of `src/diagrams` and the examples and rules of the built-in skill `tureen-diagrams` to what this Mermaid takes. Mend the hint or the skill's page where Mermaid now says something else.
7. **Read Mermaid's list of changes** for new kinds of diagram, and for anything that loads a file or an address.

What must stay true: Mermaid's bytes are the package's own, held to the hash in `SOURCE` by a test; nothing is downloaded when Tureen is built or run; and no address a diagram's text names is fetched or left in its picture.

## Architecture

`Services` owns four inference workers, two control/read workers, two discovery workers, and two transfer workers.

- Model lists and selected-model capabilities use separate shared requests with a 60-second cache and digest-based capability identities. Subscribers do not occupy workers while waiting for another subscriber's request. Empty lists are not cached, and interacting with an empty selector refreshes discovery.
- Knowledge processing keeps its own bounded queues.
- An ordered writer serializes retryable transactions on one long-lived SQLite connection, and each worker thread keeps its own read connection. Submitted prompts consume only their matching draft revision.
- Message writes append or update changed records and keep unchanged attachment rows.
- History and library lists load in pages of 100, and conversation messages in pages of 50. Streaming updates are coalesced to at most 20 per second.

## Retrieval performance

Knowledge search is exact, using sqlite-vec. Cosine uses vec0 nearest-neighbor search; Euclidean and Manhattan use sqlite-vec's native distance functions over the selected vectors.

For the pinned sqlite-vec 0.1.9 layout, distance searches reuse read-only vector block handles, validate slot mappings, and keep only the best candidates in memory. Other extension versions fall back to the public scalar-query interface.

Benchmarks on GNOME 50, aarch64, excluding embedding time on the host:

- **10,000 vectors at 1,024 dimensions** matched reference rankings, taking about 0.04 seconds for cosine, 0.19 seconds for Euclidean, and 0.21 seconds for Manhattan.
- **50,000 vectors at 1,024 dimensions** returned the same top six results as the earlier batched NumPy ranking. Whole-library retrieval took 0.15–0.19 seconds, selecting one 25,000-vector document took 0.17–0.18 seconds, and selecting 25,000 individual chunks took 0.42–0.44 seconds.

## Evaluation tools

- The **performance fixture** creates and removes its own database of 10,000 conversations, 10,000 documents, a 1,000-message conversation with attachments, and 50,000 vectors. It asserts bounded page reads and writes proportional to changed messages. Its timings are machine-dependent comparisons, not performance guarantees.
- The **retrieval fixture** ranks a versioned corpus of answerable, unanswerable, follow-up, misleading-source, and untrusted-document cases with recorded embeddings. It checks the stored-vector retrieval path, not the quality of a live model.
- The **layout review** renders real GTK widgets from fixture data with mocked responses. Add `--language ar` for right-to-left captures.

Run them in the configured Python/SDK environment:

```bash
python3 tools/benchmark_workspace.py --output workspace-benchmark.json
python3 tools/evaluate_retrieval.py --output retrieval-evaluation.json
python3 tools/review_layout.py --resource build/src/tureen.gresource --output validation-screenshots
```

Live retrieval evaluation is opt-in and contacts only the host and models you supply. It records model digests, ranked passages, recall@6, reciprocal rank, and optional generated answers for human review of correctness and citation support:

```bash
python3 tools/evaluate_retrieval.py --live-host http://localhost:11434 \
  --embedding-model embeddinggemma --answer-model qwen3:4b --output live-evaluation.json
```
