# What to update as new models come out

What Tureen knows of a model mostly comes from the host's own list of models at run time: its name, and on most hosts its context, its most for a reply, what it takes and its prices. That needs no upkeep. This page lists what the source holds by hand instead, which goes stale when a provider ships a model or changes its API, and how to check each against its source of truth.

Each row's id, such as `openai-limits`, is also a comment `# model-updates: <id>` above the constant or function it names in `src/`. `tests/test_model_updates_documentation.py` holds the two together: a row without its comment, a comment without its row, a name the page gives that the source does not define, or a table of models under `src/providers/` that no row names fails it. A new hand-kept table gets a row here and its comment there.

## The prompt

Paste this into Claude Code in this repository, from time to time:

```text
Read documentation/model-updates.md in this repository, then check every row of it against the row's source of truth, as its "Check" line says.

These rules hold for the whole task:
- Never start Tureen or a daemon against real data, never open the real tureen.db, and never read the keyring.
- Read a key file only inside the one command that sends the request, and never print a key.
- Send free requests alone (a provider's list of models, a published page) unless I allow a cost. Before a paid request, say what it is expected to cost and wait for my word.
- Never signal a process group: no kill -1, killall or pkill. End only a process you started, by its PID.
- No sudo, no installs, and no model loaded on this machine.
- Send nothing that names me or this project to an outside service.
- No commit or push unless I ask.

1. For each row, compare what the source holds with its source of truth. List what is out of date, row by row, before you change anything.
2. Then change, one host type at a time: the table or constant, its tests, and its recorded fixture where the row names one; the user's pages the row names; and the row itself (what it holds, the newest model it knows, the date). Run the tests the row names, then ruff and mypy.
3. Do not change without asking: anything that needs a paid measurement, and any figure the row calls a decision.
4. End with a table: each row checked, what you found, what you changed, what you left and why, and, for each row that needs a paid measurement, what it would cost.
```

## How to check without cost

- **A list of models is free.** OpenRouter's (`https://openrouter.ai/api/v1/models`) and the Vercel AI Gateway's (`https://ai-gateway.vercel.sh/v1/models`) are public and need no key; OpenRouter's also gives each OpenAI model's published context and most for a reply. OpenAI's (`https://api.openai.com/v1/models`), Anthropic's (`https://api.anthropic.com/v1/models`, with the `anthropic-version` header) and Google's (`https://generativelanguage.googleapis.com/v1beta/models`) need a key, and cost nothing. Each address is the host type's `URL` in the source with the path it lists models at.
- **A published page is free:** a provider's model reference, its API changelog or its documentation of a tool.
- **A key** is read from a key file inside the one command that sends the request, as `curl -H "Authorization: Bearer $(cat KEY_FILE)" …`, and never printed, logged or written to a file. The keyring is never read.
- **What needs a paid request** says so in its row: a model's thinking levels and how it takes sampling were measured by sending each level and each setting to each model, and an image model's sizes by asking it for each. The source and the plans do not say what a measurement cost. It is done only on the person's word, after saying what it is expected to cost.
- **The tests** run one file at a time, as `TUREEN_TEST_PATTERN=test_openai_platform.py meson test -C build --print-errorlogs` (see [Development](development.md#validation)); no test makes a request.

## ChatGPT

Check [models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) and the [preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) separately from the API-key host. In `src/providers/chatgpt.py`, `GET /v1/models` reads visible entries (`visibility` equal to `list`) from `models` in server order. Show `display_name` and send `slug`. Check `describe` against the exact names in `openai_platform.MODELS` and context figures in `LIMITS`. Keep unfamiliar models text-only until verified.

Check the streaming `POST /v1/responses` body with `store: false`, local history and functions grouped under the `tureen` namespace. Require `response.completed`. Omit sampling, reply and tool caps, background, conversation IDs, metadata and tier overrides. Keep the host comparison and [privacy notice](hosts-and-providers.md#chatgpt-privacy-notice) current.

Before release, recheck the linked terms, disclosures and supported requests. Scripted tests leave live checks outstanding in both native and Flatpak builds. With the account owner's permission, check browser cancellation and return, desktop keyring, consent and refusal, model order, a follow-up and a tool round, usage review, sign-out, restart and remote disconnect. Live replies may spend allowance or credits. Keep identifying details out of test reports.

## OpenAI

**`openai-limits`: each model's context and most for a reply.** `src/providers/openai_platform.py`: `LIMITS`, `DEFAULT_LIMITS`, `limits`
- **Holds:** the figures by a model's base name, from `gpt-4.1` to `gpt-6.3-astra`; from `gpt-5.4` on as OpenRouter's public list gave them for OpenAI's models on 2026-12-20. OpenAI's own list gives no context.
- **When stale:** a new chat model's context is taken as 400,000 tokens and its reply as 128,000; one smaller than that is refused by the host as too long.
- **Truth:** OpenAI's published figures, as OpenRouter's list gives them (`context_length`, `top_provider.max_completion_tokens` of each `openai/` entry); OpenAI's model reference.
- **Check:** OpenAI's list for the names, OpenRouter's for the figures. Free.
- **A decision:** `DEFAULT_LIMITS`, the least context of the current models, for a chat model the table does not name.
- **Held by:** `tests/test_openai_platform.py`, `tests/test_step11_documentation.py`; the user's pages [Hosts and providers](hosts-and-providers.md#openai) and [Agent runs](agents.md#limits).

**`openai-thinking`: the thinking efforts and sampling each model takes.** `src/providers/openai_platform.py`: `MODELS`, `model_settings`
- **Holds:** each model's efforts and whether it takes temperature, Top P and logprobs, "measured on 2026-11-24 by sending each effort and setting to each model"; newest `gpt-6.3-astra`, measured the same way on 2026-12-26: Low to Max, no Off, no temperature or Top P. A healthcare variant (a name that ends in `-healthcare`) has the row of its model, whose efforts two of them were seen to take on that day. It lacks `gpt-5.6-cyber` and the `-pro` names from `gpt-5.6` on.
- **When stale:** a new model offers Low to High alone, with no Off or Max and no temperature, or a `-pro` model High alone; a level it does not take is refused by the host.
- **Truth:** not stated in the source beyond the measurement; OpenAI's model reference gives the efforts, and only a request shows how sampling is taken.
- **Check:** the names are free (OpenAI's list); the efforts and sampling cost one request a model and a setting. Paid.
- **A decision:** what `model_settings` gives a model the table does not name.
- **Held by:** `tests/test_openai_platform.py`, `tests/fixtures/openai_models.json`.

**`openai-images`: what an image model takes.** `src/providers/openai_platform.py`: `SIZES`, `IMAGE_SETTINGS`, `OPAQUE`
- **Holds:** the sizes, qualities, formats, backgrounds, count and references every `gpt-image` model takes, measured on 2026-11-24; the models that refuse a transparent background (`gpt-image-2`). On 2026-12-26 the `flare` and `sunburst` models of `gpt-image-2.5` and `gpt-image-2.6` were each asked for one transparent PNG of 1024x1024 at low quality and made it, and named the same qualities.
- **When stale:** a new image model is offered a size, quality or background it refuses, or not one it takes.
- **Truth:** OpenAI's images API reference.
- **Check:** the reference is free; a model's answer to each setting costs an image a setting. Paid.
- **Held by:** `tests/test_image_providers.py`, `tests/fixtures/images_openai.json`.

**`openai-deciders`: which models decide.** `src/providers/openai_platform.py`: `DECIDERS`, `QUESTION_TYPES`
- **Holds:** `gpt-6-luna`, "the one its reference lists, and the only one of the listed models it accepted on 2026-11-24"; the most questions a decision takes is 400, in the host type's capabilities.
- **When stale:** a new decision model does not appear in **Decisions**.
- **Truth:** OpenAI's Decisions API reference; the model list does not say which decide.
- **Check:** the reference is free; a model's acceptance costs a decision a model. Paid.
- **Held by:** `tests/test_decision_providers.py`, `tests/fixtures/decisions_openai.json`.

**`openai-kinds`: what a listed name is.** `src/providers/openai_platform.py`: `LEFT_OUT`, `SNAPSHOT`, `base_name`, `kind`
- **Holds:** the words of names left out (speech, transcription, realtime, moderation, search, `dall-e`), the endings a name is read without (a snapshot's date, `-healthcare`), and the prefixes of embedding (`text-embedding-`) and image (`gpt-image-`, `chatgpt-image`) models; any other `gpt-`, `o` or `chat` name is a chat model.
- **When stale:** a new kind of model, such as video or speech under a new word, is listed as a chat model and fails; a new embedding or image prefix is not listed.
- **Truth:** OpenAI's list of models, read against its model reference.
- **Check:** OpenAI's list. Free.
- **Held by:** `tests/test_openai_platform.py`, `tests/fixtures/openai_models.json`.

**`openai-capabilities`: what every chat model is said to take.** `src/providers/openai_platform.py`: `describe`
- **Holds:** images, PDFs and tools for every chat model, with structured output; the web search for every one but those of the next row.
- **When stale:** a new model without images or tools is offered them, and the host refuses the request.
- **Truth:** OpenAI's model reference.
- **Check:** the reference. Free.
- **Held by:** `tests/test_openai_platform.py`.

**`openai-search`: the chat models that cannot search the web, and the search's names.** `src/providers/openai_platform.py`: `NO_SEARCH`, `SEARCH_TOOL`, `SEARCH_SOURCES`, `SEARCH_CALL`, `OPENED`
- **Holds:** `gpt-4.1-nano` alone, by base name, measured on 2026-12-25: the 37 others OpenAI answered for took it (`o3` was gone for the account that asked); the tool `web_search`, which each of them took at every effort but `minimal`, an effort Tureen never sends; the names of a search's item in a reply and of what it did.
- **When stale:** a new model that cannot search is offered the switch, and OpenAI refuses the request; the host's web search fails once the tool is renamed.
- **Truth:** what OpenAI answers for the model; [OpenAI's guide to web search](https://developers.openai.com/api/docs/guides/tools-web-search).
- **Check:** OpenAI's count call, `POST /v1/responses/input_tokens`, for each new chat model, with `model`, a short `input` and `"tools": [{"type": "web_search"}]`: it generates nothing, and refuses what a real request refuses, in the same words. Add `reasoning.effort` to try an effort. Free; a search itself is paid.
- **Held by:** `tests/test_openai_search.py`, `tests/fixtures/openai_search.json`.

**`openai-fast`: the chat models with a fast speed.** `src/providers/openai_platform.py`: `FAST_MODELS`, `FAST_TIERS`
- **Holds:** twenty-one models by base name, from `gpt-4o` to `gpt-6.3-astra`, each measured on 2026-12-26 to answer at a fast tier; the two names a reply gives such a tier, `priority` to `gpt-5.6` and `fast` after. Asked and answered at the standard tier: `gpt-5.4-nano`, `chat-latest`, `gpt-5.2-pro`, `gpt-5.4-pro` and `gpt-5.5-pro`. Not asked, or gone for the account that asked: `gpt-5`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5-pro`, `gpt-4.1-nano` and `o3`.
- **When stale:** a new model with a fast tier is offered no **Fast**; one that lost it answers at standard speed, which the reply says. A new name for the tier is taken for standard.
- **Truth:** the `service_tier` of a reply. OpenAI refuses the word for no model, so its count call does not tell.
- **Check:** one small request to `POST /v1/responses` for each new chat model, with `"service_tier": "fast"` and a small `max_output_tokens`, and the reply's own `service_tier` read: `fast` or `priority` has it, `default` has not. Paid, a fraction of a cent each on most models.
- **Held by:** `tests/test_speed.py`; the user's page [Hosts and providers](hosts-and-providers.md#speed).

**`openai-verbosity`: the chat models that take Reply Detail.** `src/providers/openai_platform.py`: `VERBOSITY_MODELS`, `has_verbosity`
- **Holds:** twenty-five models by base name, from `gpt-5` to `gpt-6.3-astra`, each measured on 2026-12-26 to take `text.verbosity` `low`. Refused all but `medium`, so not offered: `gpt-4o`, `gpt-4o-mini`, `gpt-4.1`, `gpt-4.1-mini`, `gpt-4.1-nano` and `chat-latest`. Not asked, being gone for the account that asked, and not offered: `o3`.
- **When stale:** a new model that takes it is offered no **Reply Detail**; one that no longer does refuses a request that names it: **Unsupported value**.
- **Truth:** OpenAI's count call, which checks the value and generates nothing.
- **Check:** `POST /v1/responses/input_tokens` for each new chat model, with `model`, a short `input` and `"text": {"verbosity": "low"}`: a count means it is taken, a 400 names the values that are. Free.
- **Held by:** `tests/test_verbosity.py`; the user's page [Hosts and providers](hosts-and-providers.md#reply-detail).

**`openai-count`: what the count call refuses of a request.** `src/providers/openai_platform.py`: `NOT_COUNTED`, `count_body`
- **Holds:** nine fields, each refused on 2026-12-26 with 400 **Unknown parameter**: `stream`, `store`, `max_output_tokens`, `include`, `max_tool_calls`, `service_tier`, `temperature`, `top_p` and `top_logprobs`. The rest of what Tureen sends is taken, and the count is the request's own `input_tokens`.
- **When stale:** a request that holds a new field the call refuses is never counted: a run and a chat go by the estimate, silently, and **Count Exactly** gives OpenAI's words.
- **Truth:** OpenAI's count call.
- **Check:** `POST /v1/responses/input_tokens` with `model`, a short `input` and each field Tureen sends in a request, one at a time: a 400 that names the field means it belongs in the list. Free.
- **Held by:** `tests/test_exact_count.py`.

**`openai-documents`: a PDF's measure and limit.** `src/providers/openai_platform.py`: `PAGE_TOKENS`, `MOST_FILES`
- **Holds:** 1,000 tokens a page: a full page of text with room. Measured on 2026-12-25: a page is charged as its text and about 13 tokens more (815 for a page of 45 full lines), and a page that is a picture alone as an image, 956 tokens before GPT-5.6 and 2,878 from it on, about three times the figure. 50 MB for the files of one request together, by OpenAI's guide, which states no limit of pages; the images beside the PDFs are counted too.
- **When stale:** the context's estimate is wrong for a chat with a PDF; a PDF is refused before it is sent that OpenAI would take, or the reverse.
- **Truth:** what OpenAI's count call answers; [OpenAI's guide to PDF files](https://developers.openai.com/api/docs/guides/pdf-files).
- **Check:** the count call, `POST /v1/responses/input_tokens`, with the PDF as an `input_file` part (`filename`, and `file_data` as a `data:application/pdf;base64,` address) before a short text, and again with the text alone: the difference, by the PDF's pages, is a page. Once with full pages of text, once with a page that is a picture, on a model before GPT-5.6 and on one after. It generates nothing and is exact. Free.
- **Held by:** `tests/test_documents.py`.

**`openai-embedding-context`: an embedding model's input.** `src/providers/openai_platform.py`: `EMBEDDING_CONTEXT`
- **Holds:** 8,191 tokens for every `text-embedding-` model; no source is given.
- **When stale:** a new embedding model with another limit has text cut too soon, or refused.
- **Truth:** not stated in the source; OpenAI's embeddings reference would settle it.
- **Check:** the reference. Free.
- **Held by:** `tests/test_openai_platform.py`.

**`openai-api`: the API Tureen speaks.** `src/providers/openai_platform.py`: `URL`, `REASONING`, `ENCRYPTED`, `PHASE`, `NOT_VERIFIED`, `OPTION_NAMES`
- **Holds:** the address and the Responses API's names: the reasoning carried between turns (measured on 2026-12-13), the `phase` of a reply's messages, which goes back with them as it came (measured on 2026-12-26), the code of a refused carried item, and the sampling options it takes (no seed or stop sequences).
- **When stale:** every request fails, or the reasoning or the phases are no longer carried.
- **Truth:** OpenAI's API reference and changelog.
- **Check:** the changelog. Free.
- **Held by:** `tests/test_openai_platform.py`, `tests/test_openai_phase.py`, the `tests/fixtures/openai_responses_*.txt` streams.

## Anthropic

**`anthropic-api-version`: the API version and betas sent.** `src/providers/anthropic.py`: `VERSION`, `BINDING_BETA`, `FALLBACK_BETA`, `OPTION_NAMES`
- **Holds:** `anthropic-version` 2026-10-21 on every request; the betas `thinking-binding-controls-2026-08-01` and `server-side-fallback-2026-07-01`; no temperature, Top P or Top K "at this version".
- **When stale:** a retired version or beta fails every request, or the model list loses which models another may answer for.
- **Truth:** Anthropic's API documentation on versions and betas, and its release notes.
- **Check:** the release notes, and a list request sent with the version and the fallback beta, which a retired one refuses. Free.
- **Held by:** `tests/test_anthropic.py`, `tests/fixtures/anthropic_models.json`.

**`anthropic-search-tool`: the host's web search.** `src/providers/anthropic.py`: `SEARCH_TOOL`, `SEARCHED`, `THOUGHTS`
- **Holds:** `web_search_20250305`, the older tool version, "about half the tokens of the newer one" (measured); the blocks a reply carries back.
- **When stale:** the host's web search fails once that version is retired.
- **Truth:** [Anthropic's page on the web search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool).
- **Check:** the page. Free; a search to try a new version is paid.
- **Held by:** `tests/test_anthropic.py`, `tests/fixtures/anthropic_search.json`.

**`anthropic-fast`: the models with a fast mode.** `src/providers/anthropic.py`: `FAST_MODELS`, `has_fast`
- **Holds:** `claude-fable-5-2`, `claude-mythos-5-2` and `claude-opus-5-5`, by name without a snapshot's date, as Anthropic's page on fast mode gave them for the Claude API on 2026-12-26. The model list does not say it.
- **When stale:** a new model with fast mode is offered no **Fast**; one that lost it refuses a Fast request, in words that name `speed`.
- **Truth:** Anthropic's page on fast mode, its list of supported models.
- **Check:** the page. Free; a request with `"speed": "fast"` is paid where the model takes it.
- **Held by:** `tests/test_speed.py`; the user's page [Hosts and providers](hosts-and-providers.md#speed).

**`anthropic-cache-hour`: the hour's cache marker and what it costs.** `src/providers/anthropic.py`: `CACHED`, `CACHED_HOUR`; `src/host_manager.py`: `cache_words`
- **Holds:** the marker `{"type": "ephemeral", "ttl": "1h"}`, taken on 2026-12-26 with no beta header; a write charged 2 times the input's price for an hour and 1.25 times for five minutes, as Anthropic's page on prompt caching gave them that day; the usage's `cache_creation.ephemeral_1h_input_tokens`.
- **When stale:** a changed price makes the switch's words in the host editor untrue; a marker the API no longer takes refuses every turn of an agent's run on a host with the switch on.
- **Truth:** Anthropic's page on prompt caching, its table of prices and of `ttl`.
- **Check:** the page; and one request with the marker on a system prompt over the least a cache takes, whose usage names the hour's tokens. A few cents on the cheapest model.
- **Held by:** `tests/test_cache_hour.py`; the user's page [Hosts and providers](hosts-and-providers.md#a-cache-kept-for-an-hour).

**`anthropic-schema`: the schema words the API refuses.** `src/providers/anthropic.py`: `UNFIT`
- **Holds:** `minimum`, `maximum` and `maxItems` (measured), taken out of a schema before it is sent.
- **When stale:** a schema loses words the host now takes, or a new refusal fails a request.
- **Truth:** Anthropic's documentation of structured output.
- **Check:** the documentation. Free; a request to confirm is paid.
- **Held by:** `tests/test_anthropic.py`; the user's page [Structured output](structured-output.md#on-anthropic-and-google-gemini-hosts).

**`anthropic-thinking`: the efforts and the reply cap.** `src/providers/anthropic.py`: `EFFORTS`, `BUDGET_LEAST`, `OUTPUT`, `thinking_field`
- **Holds:** the efforts offered (no xhigh), the least thinking budget (1,024), the cap of a model whose details give none (8,192), and the thinking types `adaptive`, `enabled`, `disabled` and `between_tools`.
- **When stale:** a new effort or thinking type is not offered, or is sent wrong and refused.
- **Truth:** Anthropic's documentation of extended thinking; each model's tree in the list gives its efforts.
- **Check:** Anthropic's list and the documentation. Free.
- **Held by:** `tests/test_anthropic.py`, `tests/fixtures/anthropic_models.json`.

**`anthropic-citations`: what a reply cites.** `src/providers/anthropic.py`: `CITING`, `CITED`
- **Holds:** which models cite is read from the list (`capabilities.citations.supported`), so no table names them; the citation types read and the field of each that counts the request's documents or passages; that documents ask for citations all or none, and none beside an output format (measured on 2026-12-26). The end of a citation's pages is the page after the last.
- **When stale:** a citation of a type not named is left out of a reply's record, or a request that asks for them is refused.
- **Truth:** Anthropic's page on citations and on search results; a streamed reply about a PDF of two pages, for the types, the counts and the end page.
- **Check:** the documentation. Free; a reply about a PDF is paid.
- **Held by:** `tests/test_citations.py`, `tests/fixtures/anthropic_models.json`; the user's page [Citations](chats.md#citations).

**`anthropic-documents`: a PDF's measure and limits.** `src/providers/anthropic.py`: `PAGE_TOKENS`, `MOST_PAGES`, `NARROW_PAGES`, `WIDE_CONTEXT`, `MOST_REQUEST`
- **Holds:** 1,600 tokens a page ("1,580 measured for a page of text on Haiku 5.5"), 600 pages, 100 under a context of 1,000,000, 128 MB a request, "by the documentation".
- **When stale:** a PDF is refused before it is sent that the host would take, or the reverse.
- **Truth:** Anthropic's documentation of PDF support.
- **Check:** the documentation. Free; measuring a page is paid.
- **Held by:** `tests/test_documents.py`; the user's page [Chats and responses](chats.md#attaching-a-pdf).

## Google Gemini

**`gemini-levels`: the thinking levels each model takes.** `src/providers/gemini.py`: `LEVELS`, `SENT`
- **Holds:** levels by the start of a name, "sent to each model on 2026-12-13"; newest `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-3.8-flash`. The recorded list already holds `gemini-4-argon` and the `-latest` names, which it lacks.
- **When stale:** a new model offers **On** alone, with no Off, levels or Max.
- **Truth:** Google's Gemini API documentation of thinking; only a request shows what a model takes.
- **Check:** Google's list for the names. Free; the levels cost a request a model and a level. Paid.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_models.json`.

**`gemini-image-models`: what each image model takes.** `src/providers/gemini.py`: `IMAGE_MODELS`, `UNKNOWN_IMAGE`, `RATIOS`, `IMAGE_FORMATS`, `IMAGE_REFERENCES`, `IMAGE_WAIT`
- **Holds:** sizes and backgrounds by the start of a name, each measured on 2026-12-13 or "from the documentation, not asked"; 14 ratios, PNG and JPEG, 14 references "by the documentation".
- **When stale:** a new image model is offered 1K alone.
- **Truth:** [Google's page on image generation](https://ai.google.dev/gemini-api/docs/image-generation).
- **Check:** the page and Google's list. Free; asking a model each size is paid.
- **Held by:** `tests/test_gemini.py`, `tests/test_image_providers.py`, `tests/fixtures/gemini_images.json`; the user's page [Image generation](images.md#on-a-google-gemini-host).

**`gemini-kinds`: which listed models are not chat models.** `src/providers/gemini.py`: `IMAGE_WORDS`, `NOT_CHAT`
- **Holds:** the words of a name that make it an image model (`image`, `banana`) or no chat model (speech, music, transcription, robotics, agents, research, embeddings, decisions…), measured in WP-242.
- **When stale:** a new kind of model under a new word is listed as a chat model and fails; an image model without either word is not listed as one.
- **Truth:** Google's list of models.
- **Check:** Google's list. Free.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_models.json`.

**`gemini-embeddings`: what an embedding model takes.** `src/providers/gemini.py`: `EMBEDS_IMAGES`, `EMBEDDING_SIZE`, `BATCH`
- **Holds:** images for `gemini-embedding-2` and not for `gemini-embedding-001` ("the list does not say"); 100 inputs a batch (measured).
- **When stale:** a new embedding model is not known to take images.
- **Truth:** Google's documentation of embeddings.
- **Check:** the documentation. Free.
- **A decision:** `EMBEDDING_SIZE`, 768, where a collection asks for none.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_embeddings.json`; the user's page [Knowledge and RAG](knowledge.md#on-a-google-gemini-host).

**`gemini-api`: the API Tureen speaks.** `src/providers/gemini.py`: `URL`, `_address`, `SKIP`
- **Holds:** the address, the `/v1beta` path, the Interactions API for chat and images, and the signature that stands in for a thought's (measured).
- **When stale:** every request fails.
- **Truth:** Google's Gemini API documentation and changelog.
- **Check:** the changelog. Free.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_streams.json`.

**`gemini-search`: the host's web search.** `src/providers/gemini.py`: `SEARCH_TOOL`, `SEARCH_CALL`, `SEARCH_RESULT`
- **Holds:** `google_search`, which "every chat model takes", measured on 2026-12-17.
- **When stale:** the host's web search fails.
- **Truth:** [Google's page on grounding with Google Search](https://ai.google.dev/gemini-api/docs/google-search).
- **Check:** the page. Free.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_search.json`.

**`gemini-capabilities`: what every chat model is said to take.** `src/providers/gemini.py`: `describe`
- **Holds:** tools, structured output, thinking, the web search and PDFs for every chat model, and images for a `gemini-` name alone.
- **When stale:** a new model is offered what it refuses.
- **Truth:** Google's model reference.
- **Check:** the reference. Free.
- **Held by:** `tests/test_gemini.py`.

**`gemini-documents`: a PDF's measure and limits.** `src/providers/gemini.py`: `PAGE_TOKENS`, `DOCUMENT_PAGES`, `DOCUMENT_BYTES`
- **Holds:** 520 tokens a page (measured), 1,000 pages and 50 MB "by the documentation".
- **When stale:** a PDF is refused before it is sent that the host would take, or the reverse.
- **Truth:** Google's documentation of document understanding.
- **Check:** the documentation. Free; measuring a page is paid.
- **Held by:** `tests/test_documents.py`; the user's page [Chats and responses](chats.md#attaching-a-pdf).

**`gemini-decisions`: what a decision takes.** `src/providers/gemini.py`: `DECISION_TYPES`, `DECISION_QUESTIONS`
- **Holds:** yes/no, choice and score (measured); 1,000 questions "by the documentation: not measured".
- **When stale:** a decision is refused, or a type is not offered.
- **Truth:** Google's documentation of the Decisions API.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_gemini.py`, `tests/fixtures/gemini_decisions.json`; the user's page [Decisions](decisions.md#on-a-google-gemini-host).

## OpenRouter

**`openrouter-cache`: which models are sent a cache's markers.** `src/providers/openrouter.py`: `CACHE_MARKED`
- **Holds:** `anthropic/` alone; a Gemini model cost more with them (measured).
- **When stale:** another vendor's models that need markers are not cached, and cost more.
- **Truth:** OpenRouter's documentation of prompt caching.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_openrouter.py`; the user's page [Hosts and providers](hosts-and-providers.md#prompt-caching).

**`openrouter-efforts`: the efforts sent.** `src/providers/openrouter.py`: `EFFORTS`, `thinking_levels`
- **Holds:** none, low, medium, high and max, with `xhigh` taken as Max.
- **When stale:** a new effort a model lists is not offered.
- **Truth:** each model's `reasoning` in OpenRouter's list.
- **Check:** OpenRouter's list. Free.
- **Held by:** `tests/test_openrouter.py`, `tests/fixtures/openrouter_models.json`.

**`openrouter-privacy`: how a host's privacy switches are asked for and refused.** `src/providers/openrouter.py`: `DATA_POLICY`, `routing`; `src/host_manager.py`: `routing_words`
- **Holds:** `provider.zdr: true` and `provider.data_collection: "deny"`, taken on 2026-12-26 by chat completions, embeddings, the Image API and decisions; the refusal's 404 with `metadata.failed_routing_step` "Filter by Data Policy"; what the switches promise, in the host editor's words.
- **When stale:** a renamed field is refused on every chat request of a host with a switch on, or, worse, ignored by another kind of request; a renamed step shows the refusal in OpenRouter's words alone; a changed promise makes the switches' words untrue.
- **Truth:** OpenRouter's documentation of provider routing and of zero data retention.
- **Check:** the documentation; and a chat request, an embedding and a decision to a free model with `zdr: true`, each of which is refused with that step and costs nothing.
- **Held by:** `tests/test_gateway_routing.py`; the user's page [Hosts and providers](hosts-and-providers.md#what-the-gateways-promise).

**`openrouter-ceiling`: how a price ceiling is asked for and refused.** `src/providers/openrouter.py`: `MAX_PRICE`, `_ceiling`; `src/host_manager.py`: `ceiling_help`
- **Holds:** `provider.max_price` with `prompt` and `completion`, numbers in dollars a million tokens, taken on 2026-12-26 by chat completions; the refusal's 404 with `metadata.failed_routing_step` "Filter by Max Price"; that a free model passes any ceiling, and that the Image API ignores the field.
- **When stale:** a renamed field is refused on every chat request of a host with a ceiling; a renamed step shows the refusal in OpenRouter's words alone; were the Image API to read it, the host editor's words would say too little.
- **Truth:** OpenRouter's documentation of provider routing.
- **Check:** the documentation; and a chat request to a paid model with a ceiling nothing meets, which is refused with that step and costs nothing. Not a picture: one was made, and paid for.
- **Held by:** `tests/test_ceiling_fallbacks.py`; the user's page [Hosts and providers](hosts-and-providers.md#a-price-ceiling).

**`openrouter-account`: what is left on the account.** `src/providers/openrouter.py`: `key_figures`, `account`
- **Holds:** the fields of `GET /key` (`usage`, `usage_daily`, `usage_weekly`, `usage_monthly`, `limit`, `limit_remaining`, `limit_reset`) and of `GET /credits` (`total_credits`, `total_usage`), numbers of dollars, read on 2026-12-26; that a `limit` of null is a key with none; that a 401 or 403 of `/credits` alone is a key that may not read the account's (by the documentation, not seen).
- **When stale:** a renamed field is said to be **Unknown**, in the host editor and by `tureen hosts account`.
- **Truth:** OpenRouter's API reference, its current key and its credits.
- **Check:** `tureen hosts account` of an OpenRouter host. Free.
- **Held by:** `tests/test_host_account.py`; the user's page [Hosts and providers](hosts-and-providers.md#what-is-left-on-the-account).

**`gateway-fallbacks`: the models asked in a model's place.** `src/providers/openrouter.py`: `FALLBACKS`, `UNKNOWN_MODEL`, `_explain_fallback`; `src/providers/openai.py`: `BUILD_DATE`, `named_as`, `answered_by`
- **Holds:** at most three names, in `models` on OpenRouter and in `providerOptions.gateway.models` on Vercel, taken on 2026-12-26; OpenRouter's 400 "… is not a valid model ID" for a name it does not know, which refuses the whole request; that the reply's `model` names who answered, in a stream too, as it was asked or with a date after it (`maker/name-20261208:free`).
- **When stale:** a lower limit refuses every request of a model with three; a reply that names its model in another way does not say that a fallback gave it, and it is then priced as the first model's where the gateway gives no cost.
- **Truth:** each gateway's documentation of model fallbacks.
- **Check:** the documentation; and on each gateway a request with a fallback whose first model cannot answer, to free models: OpenRouter with `zdr: true` for a first model with no such endpoint, Vercel with a region the first does not have.
- **Held by:** `tests/test_ceiling_fallbacks.py`; the user's page [Hosts and providers](hosts-and-providers.md#fallback-models).

**`gateway-documents`: a PDF's measure through a gateway.** `src/providers/openrouter.py`: `PAGE_TOKENS`
- **Holds:** 1,600 tokens a page, for OpenRouter and the Vercel AI Gateway both. Each passes the PDF on, and the model's own provider counts it: measured on 2026-12-25 with the two short pages of the tests, 76 tokens in all on an OpenAI model, about 270 a page on a Google one and about 1,600 a page on an Anthropic one. The figure is the highest of them, so that the estimate errs high. No limit of size or pages: neither gateway states one. Which models read a PDF is not held here: each gateway's list says.
- **When stale:** the context's estimate is too low for a chat with a PDF, where a provider counts more for a page.
- **Truth:** what a gateway's usage counts for a request with a PDF; the rows `anthropic-documents`, `gemini-documents` and `openai-documents`, whose hosts count the same pages.
- **Check:** those rows first, free where they are: take the highest page of the three. Then, if one has changed, one request through a gateway with the PDF as a `file` part before a short text, and one with the text alone: the difference in `prompt_tokens`, by the PDF's pages, is a page. On OpenRouter with `"plugins": [{"id": "file-parser", "pdf": {"engine": "native"}}]`, or it may charge to parse the PDF. Paid, under a cent.
- **Held by:** `tests/test_documents.py`.

## Vercel AI Gateway

**`vercel-images`: what an image request takes.** `src/providers/vercel.py`: `ASPECT_RATIOS`, `IMAGE_COUNT`, `REFERENCES`
- **Holds:** five ratios that "every image model the gateway lists takes", seen honoured on 2026-11-24; four images a request; 16 references on the images route and 14 on the chat route.
- **When stale:** a new image model's other ratios are not offered.
- **Truth:** the gateway's documentation of images; each model's entry in its list.
- **Check:** the gateway's list and documentation. Free.
- **Held by:** `tests/test_image_providers.py`, `tests/fixtures/images_vercel.json`.

**`vercel-privacy`: how a host's privacy switches are asked for and refused.** `src/providers/vercel.py`: `NO_ZERO_RETENTION`, `NO_TRAINING`, `NO_REGION`, `routing`; `src/host_manager.py`: `routing_words`
- **Holds:** `zeroDataRetention`, `disallowPromptTraining` and `inferenceRegion` in `providerOptions.gateway`, taken on 2026-12-26 by chat completions, embeddings, image generations and decisions, the edit of an image not asked; a refusal's 400 by its `type`, its first words or its `param.name`; that zero retention needs a paid plan or credits, and what else the host editor's words promise. The words of a refusal for training are the documentation's, not seen.
- **When stale:** an unknown field is ignored without a word, so a request would go to any provider with the switch on; a refusal is shown in Vercel's words alone; a changed promise makes the switches' words untrue.
- **Truth:** the gateway's documentation of zero data retention, of prompt training and of regional inference.
- **Check:** the documentation; and a request with each field: a chat reply's `provider_metadata.gateway` says `enabledZeroDataRetention`, and `inferenceEndpoint` names the region. Under a cent.
- **Held by:** `tests/test_gateway_routing.py`; the user's page [Hosts and providers](hosts-and-providers.md#what-the-gateways-promise).

**`vercel-regions`: the regions offered.** `src/providers/vercel.py`: `REGIONS`; `src/records.py`: `region_words`
- **Holds:** `us`, `eu`, `au` and `jp`, the codes of `inferenceRegion.geoRegion`, and their names; which models run in one is not held here: each model's `regions` in the gateway's list says.
- **When stale:** a new region is not offered; one no longer served refuses every request of a host set to it, in the same words as a region a model does not have.
- **Truth:** the gateway's documentation of regional inference; the `regions` of its list.
- **Check:** every code among the `regions` of the gateway's list. Free.
- **Held by:** `tests/test_gateway_routing.py`, `tests/test_vercel.py`.

**`vercel-account`: what is left on the account.** `src/providers/vercel.py`: `AMOUNT`, `account`
- **Holds:** `balance` and `total_used` of `GET /credits`, dollars written as text, read on 2026-12-26.
- **When stale:** a renamed field, or an amount written in another way, is said to be **Unknown**, in the host editor and by `tureen hosts account`.
- **Truth:** the gateway's documentation of its credits.
- **Check:** `tureen hosts account` of a Vercel host. Free.
- **Held by:** `tests/test_host_account.py`; the user's page [Hosts and providers](hosts-and-providers.md#what-is-left-on-the-account).

**`vercel-cache`: which models are sent a cache's markers.** `src/providers/vercel.py`: `CACHE_MARKED`
- **Holds:** `anthropic/` alone (measured).
- **When stale:** another vendor's models that need markers are not cached.
- **Truth:** the gateway's documentation of prompt caching.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_vercel.py`.

**`vercel-levels`: the efforts offered.** `src/providers/vercel.py`: `LEVELS`
- **Holds:** low, medium, high and max.
- **When stale:** a new effort a model lists is not offered.
- **Truth:** each model's `reasoning_options` in the gateway's list.
- **Check:** the gateway's list. Free.
- **Held by:** `tests/test_vercel.py`, `tests/fixtures/vercel_models.json`.

**`vercel-prices`: the prices read.** `src/providers/vercel.py`: `PRICES`
- **Holds:** input, output, cache read and cache write; "the units of the others are not known".
- **When stale:** a new kind of price is not counted in a run's cost.
- **Truth:** each model's `pricing` in the gateway's list.
- **Check:** the gateway's list. Free.
- **Held by:** `tests/test_vercel.py`, `tests/test_agent_cost.py`.

**`gateway-images-header`: the header a gateway asks for images.** `src/providers/systemone.py`: `IMAGES_HEADER`
- **Holds:** `TypeSafe-Danger-Zone-Images`, sent before a decision with an image or a box question.
- **When stale:** a decision with an image is refused through the gateway.
- **Truth:** the gateway's documentation of decisions.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_decision_providers.py`, `tests/fixtures/systemone_vercel.json`.

## OpenAI-compatible servers

**`compatible-parameters`: what a server's list must name.** `src/providers/openai.py`: `FLAG_PARAMETERS`, `OPTION_PARAMETERS`, `THINKING_LEVELS`
- **Holds:** the `supported_parameters` names that stand for each capability and option, and Low to High offered on a server that lists none.
- **When stale:** a capability a list names in a new word is not offered.
- **Truth:** OpenRouter's and the gateway's lists, which use these names.
- **Check:** those lists. Free.
- **Held by:** `tests/test_model_capabilities.py`, `tests/test_openrouter.py`, `tests/test_vercel.py`.

## LM Studio

**`lmstudio-levels`: a model's options as thinking settings.** `src/providers/lmstudio.py`: `LEVELS`, `EFFORTS`
- **Holds:** the `allowed_options` names off, on, low, medium and high, and Max sent as `xhigh`.
- **When stale:** a new option name, such as `xhigh` or `max`, is not offered.
- **Truth:** LM Studio's documentation of its REST API.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_lmstudio.py`, `tests/fixtures/lmstudio_models.json`.

**`lmstudio-loading`: loading and unloading.** `src/providers/lmstudio.py`: `copy_of`, `loaded`, `_change`, `load`, `unload`
- **Holds:** `loaded_instances` of the list (`id`, `config.context_length`); `POST /api/v1/models/load` with `model`, `context_length` and `echo_load_config`, which answers with `instance_id` and `load_config`, and loads another copy each time; `POST /api/v1/models/unload` with `instance_id`; that a request by the model's key is answered by the first copy; that a 404 for a model says `error.type`. Measured on 2026-12-26.
- **When stale:** a renamed field is said to be an LM Studio too old for it, and there is no button; a size LM Studio changes as it loads is shown as another size than the person's.
- **Truth:** LM Studio's documentation of its REST API.
- **Check:** **Load** and **Unload** of a small model in **Manage Models**. Free, on a server you may load a model on.
- **Held by:** `tests/test_model_load.py`; the user's page [Hosts and providers](hosts-and-providers.md#loading-models-on-lm-studio).

## Ubuntu Inference Manager

**`inference-manager-embedding-input`: an embedding model's input.** `src/providers/inference_manager.py`: `EMBEDDING_INPUT`
- **Holds:** 512 tokens, "llama.cpp's physical batch at its default", for a model named as `text-embedding`.
- **When stale:** a provider that takes more has text cut too soon, or one that takes less refuses it.
- **Truth:** the provider's own settings, in its snap.
- **Check:** the catalogue and the snap's manifests. Free.
- **Held by:** `tests/test_inference_manager.py`, `tests/fixtures/inference_manager_catalogue.json`.

**`inference-manager-thinking`: thinking on or off.** `src/providers/inference_manager.py`: `THINKING`
- **Holds:** on and off alone: a provider "ignores `reasoning_effort`".
- **When stale:** a provider that takes efforts is offered none.
- **Truth:** the provider's documentation.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_inference_manager.py`.

## Ollama

**`ollama-no-off`: a family that cannot be turned off.** `src/providers/base.py`: `thinking_values`
- **Holds:** the family `gptoss`, offered its levels and no Off.
- **When stale:** another family that cannot stop thinking is offered Off, and the request is refused.
- **Truth:** Ollama's documentation of thinking.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_ui.py`.

**`ollama-context`: where a model's context is read.** `src/providers/ollama.py`: `context_length`
- **Holds:** the `<architecture>.context_length` key of a model's details.
- **When stale:** a model's context is not known.
- **Truth:** Ollama's API documentation of `/api/show`.
- **Check:** the documentation. Free.
- **Held by:** `tests/test_ui.py`, `tests/test_model_summary.py`.

## What every host shares

**`too-long-wordings`: how a host says a request is too long.** `src/providers/transport.py`: `_TOO_LONG_COMMON`, `_TOO_LONG_CODES`, `_TOO_LONG`, `_TOO_LONG_ALWAYS`; `src/too_long.py`: `_LIMITS`, `named_limit`
- **Holds:** each host's words, codes and statuses for a request too long for the context; and, for the wordings that name the model's limit, where in them the number is, which the notice of a refusal offers as the model's context size. Look at both together.
- **When stale:** a host that rewords its error has an agent's run fail where it would summarise and try again. A limit no longer read is not offered; a number read wrongly would be offered as the size.
- **Truth:** each host's error reference.
- **Check:** the references. Free.
- **Held by:** `tests/test_agent_summary.py`, `tests/test_anthropic.py`, `tests/test_gemini.py`, `tests/test_too_long.py`.

**`output-cap`: the automatic reply cap.** `src/agent/context.py`: `FLAT_OUTPUT`; `src/settings_registry.py`: `DEFAULT_AUTO_OUTPUT_MOST`, `DEFAULT_AUTO_OUTPUT_SHARE`
- **Holds:** 8,192 where neither the model's most nor its context is known, which is a model on Ollama not loaded yet (elsewhere a context is assumed, `DEFAULT_ASSUMED_CONTEXT` in `src/settings_registry.py`, 128,000); and the defaults of two settings, 32,768 at most and a quarter of the context. The settings' help repeats both, in all 14 catalogues.
- **When stale:** a model that writes longer replies is cut at 32,768, unless the person sets more.
- **A decision:** every figure.
- **Check:** none: changed only on the person's word.
- **Held by:** `tests/test_agent_cost.py`, `tests/test_agent_summary.py`, `tests/test_sent_figures.py`; the user's page [Agent runs](agents.md#limits).

**`result-limit`: what a model reads of one tool's result.** `src/agent/context.py`: `AUTO_SHARE`, `AUTO_RESULT`, `UNKNOWN_RESULT`, `RESULT_FLOOR`, `RESULT_BYTES_PER_TOKEN`
- **Holds:** an eighth of the context and 32,768 tokens while the settings are empty, 4,096 where the context is not known (on Ollama before the model is loaded; elsewhere one is assumed), 256 at least, four bytes a token. The settings' help in `src/settings_registry.py` repeats 32,768 and 4,096, in all 14 catalogues.
- **When stale:** a model of a much larger context reads less of a result than it could, as does one whose host says none and which has more than the 128,000 assumed.
- **A decision:** every figure.
- **Check:** none: changed only on the person's word.
- **Held by:** `tests/test_result_limit.py`, `tests/test_step11_documentation.py`, `tests/test_os_agent_documentation.py`; the user's pages [Agent runs](agents.md#limits), [Files, commands and git](os-agent.md#what-a-tool-gives-a-model) and [Tool calling playground](tool-calling.md#results-of-tureens-tools-in-a-chat).

**`tool-result-bytes`: a result with no calling model.** `src/tools/types.py`: `RESULT_BYTES`
- **Holds:** 16 KiB, "some four thousand tokens", for a tool run and an outside client of Tureen's server.
- **When stale:** never by a model; it follows `UNKNOWN_RESULT`.
- **A decision:** the figure.
- **Check:** none.
- **Held by:** `tests/test_result_limit.py`, `tests/test_tureen_tools.py`.

**`token-estimate`: the estimate of a request's tokens.** `src/context.py`: `estimate_tokens`
- **Holds:** four bytes of UTF-8 a token.
- **When stale:** a model whose tokens are much shorter fills its context sooner than the meter says.
- **A decision:** the measure.
- **Check:** none.
- **Held by:** `tests/test_new_agent.py`, `tests/test_find_tools.py`.

**`image-tokens`: what an image counts as.** `src/agent/context.py`: `IMAGE_TOKENS`, `FRAME_TOKENS`
- **Holds:** 1,024 tokens an image ("hosts do not say before, and models differ widely") and 8 a message's frame.
- **When stale:** a request of many images is measured short of what the host counts.
- **A decision:** both figures.
- **Check:** none.
- **Held by:** `tests/test_agent_cost.py`.

**`summary-joined`: the hosts whose templates refuse two user turns.** `src/agent/summary.py`: `JOINED`, `CAP`
- **Holds:** LM Studio, Inference Manager and the OpenAI-compatible type; 1,024 tokens for a summary where nothing else gives a cap.
- **When stale:** a summary on a new kind of host is refused for its template.
- **Check:** none: changed when a host type is added.
- **Held by:** `tests/test_agent_summary.py`.

**`summary-outline`: what a summary of an agent's work holds.** `src/settings_registry.py`: `DEFAULT_SUMMARY`; `src/agent/summary.py`: `OUTLINE`, `ASK`, `KEEP`, `EARLIER`, `PREFIX`, `BEGINS`, `ENDS`, `TRUNCATED`, `CLOSING`, `PLAN`
- **Holds:** what the model that compacts an agent's session is told to write, in English: the headings, what must not be lost first; the line before the older work; how the person's words on what to keep follow; and what stands before an earlier summary. Then the note the agent is sent in the older work's place: its first line, the marks around the summary, the words where it was cut off, the closing words that call it a record and not an instruction, and the line before the plan. A chat's note has the same but for its first line. What the model is told is the default of the setting `agent.summary_instructions`: a text a person set is sent in its place.
- **When stale:** a model writes a summary that loses paths and handles, goes on with the task instead, or runs to its length limit; or an agent takes what the note tells of for a new instruction.
- **A decision:** the words.
- **Check:** compact a long agent's session on a small model, read the summary under **Show the summary**, and let the agent go on. Free on a model of one's own.
- **Held by:** `tests/test_agent_summary.py`, `tests/test_compact_now.py`; the user's page [Agents](agents.md#compact).

**`chat-summary-outline`: what a chat's summary holds.** `src/agent/summary.py`: `CHAT_OUTLINE`, `CHAT_ASK`, `CHAT_KEEP`, `CHAT_PREFIX`
- **Holds:** what the model that compacts a chat is told to write, in English: the headings, what must not be lost first; the line before the older messages; how the person's words on what to keep follow; and the first line of the note the chat's model is then sent, which says "conversation" where an agent's says "work" (`PREFIX`).
- **When stale:** a model writes a summary that loses names and figures, answers the user instead, or runs to its length limit.
- **A decision:** the words.
- **Check:** compact a long chat on a small model and read the summary under **Show the summary**. Free on a model of one's own.
- **Held by:** `tests/test_compact_chat.py`; the user's page [Chats and responses](chats.md#compact).

**`trimmed-result`: what stands for an old tool result no longer sent.** `src/agent/trimming.py`: `WORDS`, `LEAST`, `SHARE`, `PLAN_WORDS`, `PLAN_LEFT`, `DIAGRAM_WORDS`, `DIAGRAM_LEFT`, `PLAN_GONE`, `PLAN_SHARE`
- **Holds:** the English line an agent's model is sent in place of a large old result: the tool, about how many tokens it took, the handle it is kept as and how to read it again. A result is trimmed from 1,024 tokens, and only where what is left is at most a quarter of it. What was read of a project's plan has no handle: the old reads of one plan in one version go together, each from half of what the model reads of one result and from 1,024 tokens at most, where what is left is at most half of them all; the first has a line that names them and the call that reads one again, each other a few words. The pages read of one diagram of the project go the same way. A run that cannot read that plan again, since it is another project's or **Project Plans** is off, is sent one fixed line for each, with no name and no call.
- **When stale:** a model takes the line for the tool's answer, says a file is empty, or runs the tool again rather than read the handle.
- **A decision:** the words and the figures.
- **Check:** let an agent on a small model read several large files or pages past its context's share, then ask about the first. Free on a model of one's own.
- **Held by:** `tests/test_trimming.py`, `tests/test_project_plan_long.py`, `tests/test_project_plan_left.py`, `tests/test_project_diagrams.py`; the user's page [Agents](agents.md#compact).

**`host-search-most`: searches a request may make.** `src/settings_policy.py`: `DEFAULT_HOST_SEARCHES`
- **Holds:** five, the default of a setting, whose help repeats it in all 14 catalogues.
- **When stale:** never by a model; a host's own most may change.
- **A decision:** the figure.
- **Check:** none.
- **Held by:** `tests/test_host_search.py`, `tests/test_sent_figures.py`; the user's pages [Agent runs](agents.md#web-search-by-the-host) and [Chats and responses](chats.md#web-search-by-the-host).

**`plan-note`: what a run is told of the project's plan it works on.** `src/agent/project_note.py`: `ON_PLAN_WORDS`, `TASK_WORDS`, `REVIEW_WORDS`, `HOLDS`, `HOLDS_LATER`, `HOLDS_AGAIN`, `STILL_HOLDS`, `STILL_PARTS`, `STILL_BUT`, `NOT_GIVEN`, `NEW_TEXT`, `NEW_NAMES`, `MARKING`, `SECTION_BEGINS`, `SECTION_GOES_ON`, `SECTION_HAS_MORE`, `GOES_ON`, `REFERS`, `THIS_RUN_DID`, `IS_DONE`, `WHAT_IS_LEFT`, `NOT_WHOLE`, `SHORT`, `DONE_TASK`, `DONE_TASK_ALONE`, `BEGINNING`, `TASKS_MOST`, `CHANGES_MOST`, `LINKS_MOST`; `src/agent/project_news.py`: `SAID`, `HEAD`, `AS_NOW`, `NO_MORE`, `REVIEW_GOES_ON`, `SECTION`, `TOO_LONG`
- **Holds:** the English words of the note a run that works on a project's plan begins with: what a run on the plan, one that does a task and one that reviews a task are to do, that the note takes the place of what was said before, and that it is short; what a later note says of the text of the document given before it, which still holds, and of what is new or changed; the call that marks the task, written out, and what stands in the place of the order once it is done; that a section is not all there, and where it leads; the least it has of the task's section, and the most tasks, changed sections and links it names. And what a run at work is told when somebody else changes its task or that task's section.
- **When stale:** a new model takes a second task, marks one done that it did not check or leaves its own unmarked, answers from the beginning of a section as if it were all, changes files in a review, reads the whole document though the note has its section, asks for what the note says, reads again in a later run what an earlier note gave, or goes on by the old words of a task after news of it.
- **Truth:** only a run shows it: a run for each of the three on a larger model and on a small one, and a second run of each session, read by a person.
- **Check:** one short run for each of the three. Paid on a paid host.
- **A decision:** the words and the figures.
- **Held by:** `tests/test_project_note.py`, `tests/test_project_note_sent.py`, `tests/test_project_note_later.py`, `tests/test_project_news.py`; the user's page [Projects](projects.md#instructions-notes-and-collections).

**`plan-words`: what a model is told of the plan.** `src/settings_registry.py`: `DEFAULT_PLANNING`, `DEFAULT_LATER_TASK`; `src/agent/plan_first.py`: `INSTRUCTIONS`, `DOCUMENT_INSTRUCTIONS`, `CHILD`; `src/agent/plan_document.py`: `DESCRIPTION`, `GIVEN`, `NOT_THIS`; `src/agent/own_note.py`: `STANDS`, `PART_STANDS`, `IS_LONG`, `NO_ROOM`, `PASSAGES`; `src/agent/plan.py`: `DESCRIPTION`, `ONE_OF`, `NO_LIST`, `NO_STEP`; `src/agent/own_plan.py`: `UNSEEN_DOCUMENT`, `UNREADABLE_DOCUMENT`, `LONG_DOCUMENT`, `UNSEEN_STEPS`, `UNREADABLE_STEPS`; `src/tools/policy.py`: `PLANNING_WORDS`, `PLANNING_DOCUMENT_WORDS`
- **Holds:** the instructions of a run that plans first, what a call refused while it plans is answered, the words of `write_plan` and `update_plan`, what a call of either is answered that would replace a plan the model was not given whole, and the words of the note that gives a later run the session's plan document, says that it stands above, or that it has no room, and after how many changed passages it is given once more. The two in `settings_registry.py` are the defaults of `agent.planning_instructions` and `agent.later_task_instructions`: a text a person set is sent in their place.
- **When stale:** a new model writes a thin plan or no document, stops to ask where it should plan, clears a plan nobody asked it to clear, adds nothing to the plan for work done since, says `new` of a plan it only changes, so as not to read it, or goes on by an older text of the plan than the one it was told of.
- **Truth:** only a run shows it: a planning run on a larger model and on a small one, read by a person.
- **Check:** one short planning run a model. Paid on a paid host.
- **A decision:** the instructions' words.
- **Held by:** `tests/test_plan_first.py`, `tests/test_plan_approval.py`, `tests/test_plan_document.py`, `tests/test_plan_given.py`, `tests/test_own_plan_seen.py`, `tests/test_own_plan_note.py`, `tests/test_own_plan_sent.py`.

## Knowledge and decisions

**`preset-by-name`: the retrieval preset a model's name calls for.** `src/cli/collections.py`: `preset_for`; `src/widgets/knowledge_common.py`: `_model_changed`
- **Holds:** `embeddinggemma` and `gemini-embedding-2`, `nomic-embed-text`, `qwen3-embedding`; the window's choice and the command's must agree.
- **When stale:** a new model or version of these families is given **Plain**, and retrieves worse.
- **Truth:** each model's card, for the words it is trained with.
- **Check:** the model cards. Free.
- **Held by:** `tests/test_cli_collections.py`, `tests/test_knowledge.py`; the user's page [Knowledge and RAG](knowledge.md#presets-and-prefixes).

**`retrieval-presets`: the words of each preset.** `src/knowledge.py`: `PRESETS`
- **Holds:** the document and query prefixes of EmbeddingGemma, Nomic and Qwen3.
- **When stale:** a family that changes its prefixes retrieves worse.
- **Truth:** each model's card.
- **Check:** the model cards. Free.
- **Held by:** `tests/test_knowledge.py`, `tests/test_vectors.py`.

**`vector-dimensions`: the largest vector.** `src/vectors.py`: `MAX_DIMENSIONS`
- **Holds:** 8,192.
- **When stale:** a model of larger vectors cannot be used.
- **A decision:** the figure.
- **Check:** none.
- **Held by:** `tests/test_vectors.py`; the user's page [Knowledge and RAG](knowledge.md#dimensions-and-chunks).

**`box-sides`: an image's sides for a box question.** `src/decision.py`: `BOX_SIDES`
- **Holds:** 256 to 1,568 pixels, "of an image that the models known to answer box questions take".
- **When stale:** a new model's other sides are warned of, or its own are not.
- **Truth:** not stated in the source; the decision models' references would settle it.
- **Check:** the references. Free.
- **Held by:** `tests/test_decision.py`, `tests/test_decision_view.py`; the user's page [Decisions](decisions.md#images).

## The user's pages

These state a figure, a price or a model's name, and change with the rows they follow.

| Page and section | What it states | Follows |
| --- | --- | --- |
| [Hosts and providers](hosts-and-providers.md#openai), OpenAI | OpenAI's contexts and the default | `openai-limits` |
| [Hosts and providers](hosts-and-providers.md#openai), OpenAI | the model that cannot search, what offering the search adds to a request, a search's price "read on 24 December 2026", and the 50 MB of files a request | `openai-search`, `openai-documents`, the page it links |
| [Hosts and providers](hosts-and-providers.md#speed) | the models with a fast speed, and "about twice the price" (also in [Chats and responses](chats.md#speed) and [Agent runs](agents.md#speed)) | `openai-fast`, `anthropic-fast` |
| [Hosts and providers](hosts-and-providers.md#reply-detail) | the models that take Reply Detail | `openai-verbosity` |
| [Hosts and providers](hosts-and-providers.md#a-cache-kept-for-an-hour) | a cache's write at 2 times and 1.25 times the input's price (also the switch's words in the host editor) | `anthropic-cache-hour` |
| [Hosts and providers](hosts-and-providers.md#what-each-company-keeps-and-sees) | prices of a search, and what each company keeps, each with the day it was read: Anthropic's and Google's on 17 December 2026, OpenAI's on 26 December 2026 | the pages it links |
| [Hosts and providers](hosts-and-providers.md#what-the-gateways-promise) | what each gateway keeps itself, and what each privacy switch and a region promise, as "said on 26 December 2026", and the four regions (the promises also the rows' words in the host editor) | `openrouter-privacy`, `vercel-privacy`, `vercel-regions` |
| [Hosts and providers](hosts-and-providers.md#a-price-ceiling) | that pictures, embeddings and decisions are not held to the ceiling, and that Vercel has none (the first also the fields' words in the host editor) | `openrouter-ceiling` |
| [Hosts and providers](hosts-and-providers.md#fallback-models) | up to three fallback models, and that OpenRouter refuses a request that names one it no longer has | `gateway-fallbacks` |
| [Hosts and providers](hosts-and-providers.md#prompt-caching) | markers sent to Anthropic's models alone | `openrouter-cache`, `vercel-cache` |
| [Agent runs](agents.md#limits) | the reply cap and the result table, 4,096 where a context is not known | `output-cap`, `result-limit`, `openai-limits` |
| [Files, commands and git](os-agent.md#what-a-tool-gives-a-model) | what each file tool gives by context | `result-limit` |
| [Tool calling playground](tool-calling.md#results-of-tureens-tools-in-a-chat) | 4,096 where a context is not known | `result-limit` |
| [Chats and responses](chats.md#citations) | every current Claude model cites, and none beside a JSON Schema | `anthropic-citations` |
| [Chats and responses](chats.md#attaching-a-pdf) | tokens a page and each host's PDF limits | `openai-documents`, `anthropic-documents`, `gemini-documents`, `gateway-documents` |
| [Chats and responses](chats.md#web-search-by-the-host) and [Agent runs](agents.md#web-search-by-the-host) | the OpenAI model that cannot search | `openai-search` |
| [Image generation](images.md#on-a-google-gemini-host) | Gemini's image models, ratios, references and sizes | `gemini-image-models` |
| [Knowledge and RAG](knowledge.md#on-a-google-gemini-host) | Gemini's embedding models and their presets | `gemini-embeddings`, `preset-by-name` |
| [Decisions](decisions.md#on-a-google-gemini-host) | `gemini-decision-1` and its 1,000 questions | `gemini-decisions` |
| [Structured output](structured-output.md#on-anthropic-and-google-gemini-hosts) | the schema words Anthropic refuses | `anthropic-schema` |

## The recorded lists

Each was recorded from the host and is read by the tests in place of it. Refresh one with the rows that read it, from the same free list, and keep out every key, account and request id: the tests check that none is there.

| Fixture | Last changed in git | Rows |
| --- | --- | --- |
| `tests/fixtures/openai_models.json` | 2026-11-24 | `openai-limits`, `openai-thinking`, `openai-kinds` |
| `tests/fixtures/anthropic_models.json` | 2026-12-13 | `anthropic-api-version`, `anthropic-thinking` |
| `tests/fixtures/gemini_models.json` | 2026-12-13 | `gemini-levels`, `gemini-kinds` |
| `tests/fixtures/gemini_images.json` | 2026-12-13 | `gemini-image-models` |
| `tests/fixtures/gemini_embeddings.json` | 2026-12-13 | `gemini-embeddings` |
| `tests/fixtures/openrouter_models.json` | 2026-11-24 | `openrouter-efforts`, `compatible-parameters` |
| `tests/fixtures/vercel_models.json` | 2026-11-24 | `vercel-levels`, `vercel-prices` |
| `tests/fixtures/lmstudio_models.json` | 2026-11-24 | `lmstudio-levels` |

## When a provider ships a model

- **A chat model on OpenAI:** `openai-limits`, then `openai-thinking` (paid), `openai-capabilities`, `openai-kinds`, and `openai-documents` if it counts a page otherwise; the recorded list; the user's pages that `openai-limits` names.
- **A chat model on Google Gemini:** `gemini-levels` (paid), `gemini-kinds`, `gemini-capabilities`; the recorded list.
- **A chat model on Anthropic:** nothing by hand for its figures, which the list gives; `anthropic-thinking` if it brings a new effort or thinking type, and `anthropic-documents` if its PDF limits differ.
- **An image model:** `openai-images` or `gemini-image-models` (paid to measure), `vercel-images`, then the user's page on images.
- **An embedding model:** `openai-embedding-context`, `gemini-embeddings`, `preset-by-name` and `retrieval-presets`, `vector-dimensions`.
- **A changed API version or tool version:** `openai-api`, `anthropic-api-version`, `anthropic-search-tool`, `gemini-api`, `gemini-search`, then `too-long-wordings`.
- **Any model you plan with:** `plan-words`, `plan-note`.
