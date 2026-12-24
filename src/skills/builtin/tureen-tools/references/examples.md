# Whole calls

Each block holds the arguments of one call. The names of hosts, models and collections, and the numbers of handles, are examples: take yours from `list_models` and from the results.

## A summary in a fixed form

Call `fetch_url` with:

```json
{"url": "https://example.org/report.html"}
```

The page is stored, say as `text#1`. Then call `generate_text` with:

```json
{
  "prompt": "From the report below, give its title and up to five findings, one sentence each. Use only what the report says.\n\n{{text#1}}",
  "schema": {
    "type": "object",
    "properties": {
      "title": {"type": "string"},
      "findings": {"type": "array", "items": {"type": "string"}}
    },
    "required": ["title", "findings"]
  }
}
```

The reply is stored, say as `text#2`: `{{text#2.title}}` is its title, and `{{text#2.findings[0]}}` the first finding.

## A draft, judged and written again

Call `generate_text` with:

```json
{"prompt": "Write a notice of at most 80 words: the library is closed on Friday for repairs and open again on Saturday at 9."}
```

Then judge the draft, `text#3`. Call `decide` with:

```json
{
  "state": "{{text#3}}",
  "questions": {
    "complete": {"type": "noul", "criteria": "Does the notice give the day it is closed, the reason, and when it opens again?"}
  }
}
```

If the answer is low, ask again with the draft and with what is wrong. Call `generate_text` with:

```json
{"prompt": "This notice does not say when the library opens again (Saturday at 9). Correct that and keep the rest, at most 80 words.\n\n{{text#3}}"}
```

## A named model that looks at an image

Call `list_models` with:

```json
{"host": "Workshop", "query": "vision"}
```

Then call `generate_text` with:

```json
{
  "model": {"host": "Workshop", "name": "llama3.2-vision:11b"},
  "prompt": "List every label you can read in this diagram, one on each line.",
  "images": [{"ref": "image#1"}]
}
```

## An image, and another made from it

Call `generate_image` with:

```json
{"prompt": "A red bicycle against a white wall, morning light, no people", "aspect_ratio": "16:9", "count": 2}
```

Two images are stored, say `image#2` and `image#3`. Call `view_image` with:

```json
{"image": {"ref": "image#2"}}
```

If it is nearly right, start from it. Call `generate_image` with:

```json
{"prompt": "The same picture, with the bicycle in blue", "references": [{"ref": "image#2"}]}
```

## Passages, used without copying them

Call `search_collection` with:

```json
{"collection": "Manuals", "query": "replace the water filter", "count": 8}
```

The passages are stored, say as `passages#1`. Call `generate_text` with:

```json
{"prompt": "Using only these passages, list the steps to replace the filter, and name the document for each step.\n\n{{passages#1}}"}
```

## Reading on

To read one passage whole, call `read_result` with:

```json
{"result": {"ref": "passages#1"}, "path": "hits[3].text"}
```

To go on in a long text from where a page ended, call `read_result` with:

```json
{"result": {"ref": "text#1"}, "offset": 24000}
```
