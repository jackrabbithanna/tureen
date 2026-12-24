# Tasks and calls for sub-agents

The names, paths and handles are examples.

## A poor task, and a good one

Poor:

> Check the links we talked about and fix them.

The sub-agent does not know which links, in which files, what counts as broken, whether it may change files, or what to say when it is done.

Good:

> Find broken links between the pages in /home/ann/site/docs (Markdown files, about 40). A link is broken when it names a file that does not exist, or a heading that is not in the file it names. Links to other sites do not matter: leave them out. Change no file. Answer with a list, one broken link on each line: the file, the line number, the link as written, and what it should probably be. If there are none, say so. Say also which files you could not read.

It has the goal, the place, the rule, the bounds and the form of the answer.

## One that only looks

Call `spawn_agent` with:

```json
{
  "name": "links",
  "task": "Find broken links between the pages in /home/ann/site/docs (Markdown files, about 40). A link is broken when it names a file that does not exist. Change no file. Answer with one broken link on each line: the file, the line number and the link as written. If there are none, say so.",
  "tools": ["ls", "find", "grep", "read"]
}
```

Name only tools that you have yourself: one you do not have is an error, and nothing is started.

## One with a stored text and a plan

Call `spawn_agent` with:

```json
{
  "name": "summary",
  "task": "Below is a report. Write a summary for a reader who knows nothing of the subject: at most 200 words, no figures that are not in the report. Answer with the summary alone.\n\n{{text#1}}",
  "plan": ["List the report's main points", "Write the summary", "Check each figure against the report"]
}
```

## Two at once, then the answers

Start both, each with files of its own. Call `spawn_agent` with:

```json
{"name": "tests", "task": "In /home/ann/app, write unit tests for src/dates.py in tests/test_dates.py. Change no other file. Run them. Answer with the names of the tests and the last lines of the run."}
```

Call `spawn_agent` with:

```json
{"name": "guide", "task": "In /home/ann/app, bring docs/dates.md in line with what src/dates.py does now. Change no other file. Answer with each statement you changed, before and after."}
```

Then wait for whichever is first. Call `wait_agent` with:

```json
{"seconds": 600}
```

Read the answer that came, then wait for the other one by its name. Call `wait_agent` with:

```json
{"agents": ["guide"], "seconds": 600}
```

## Sending more

One that has ended still knows what it read. Call `send_input` with:

```json
{"agent": "links", "message": "Now do the same for /home/ann/site/index.md, and answer in the same form."}
```

One that works on the wrong thing. Call `send_input` with:

```json
{"agent": "tests", "message": "Stop: leave src/dates.py as it is. Write only tests, also where they fail, and list the failures.", "interrupt": true}
```

## When it needs to know something

A sub-agent cannot ask the person. Say in the task what to do instead:

> If it is not clear which of the two date formats is meant, do not choose: answer with the question and what each choice would change.

Then settle it, by asking the person or by yourself, and send the reply with `send_input`.
