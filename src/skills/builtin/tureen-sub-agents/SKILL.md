---
name: tureen-sub-agents
description: How to give parts of a task to sub-agents in Tureen, when it is worth it and when it is not, how to write a task one can do alone, and how to wait for, correct and collect their work. Load it before starting a sub-agent.
license: GPL-3.0-or-later
---

# Working with sub-agents

This is for an agent that has `spawn_agent` among its tools. If you do not have it, you cannot start sub-agents: do the work yourself. An argument is written here after its tool, as `spawn_agent.task`: in the call its name is the last part, "task".

## Decide whether to start one

Start a sub-agent when all of these are true:

- You can write down the whole of the part, so that somebody who has read nothing else could do it.
- You can use its answer without having seen how it got there.
- It is long enough to be worth it: much reading that you need only the outcome of, or a question of its own.

Do the work yourself when:

- It takes a few calls. Writing the task and reading the answer cost more than that.
- It needs what the person said, or what you found out, in more detail than you can write down.
- The next step depends on it and you have nothing else to do meanwhile.
- Two parts would change the same files.

**Sub-agents do not always save time.** Several that ask one model on one computer usually take turns, and together are no faster than you alone. They save time when their models are on different hosts, or on a host that answers several requests at once. What they always save is room in your own context: you read an answer, not the work behind it.

## Write the task

`spawn_agent.task` is all that the sub-agent knows of the work. Put in it:

1. **The goal,** in one or two sentences, and what it is for if that changes how to do it.
2. **What it starts from:** full paths, addresses and names, and what you have already found out or ruled out. Give a stored text by its handle, such as `{{text#1}}`: the text is put in its place. An image is named by its handle, as `image#2`, for a sub-agent that has `view_image`.
3. **The bounds:** what it may change and what it must leave alone, and where to stop.
4. **The answer you want back:** its form, its length, and what must be in it, such as file names with line numbers. Only its last reply reaches you, so ask for all you need there.

Write "the file /home/ann/site/index.html", never "the file we looked at".

`references/examples.md`, in this skill's folder, has a poor task made into a good one, and calls to copy from. Read it before you write your first task.

## Start it

Call `spawn_agent` with the task and, only where you need them:

- `spawn_agent.name`: a short name that says what it does, such as "links". The result gives the name it got, which is another one if yours was taken: use the one in the result.
- `spawn_agent.tools`: some of your own tools, by name. Without it, the sub-agent has all of yours that a sub-agent may have. Give fewer to one that should only look: it then cannot change anything by mistake.
- `spawn_agent.role` or `spawn_agent.model`: another model for it. Without them, it has yours. Choose a model that can call tools, unless it needs none.
- `spawn_agent.thinking`: how much it thinks: "default", "off", "on", "low", "medium", "high" or "max". `list_models` says which of them a model takes, and one it does not take is an error that lists them. Without it, the sub-agent thinks as much as you on your model, and as another model does by itself. Less will do for a simple search. It cannot be changed later.
- `spawn_agent.plan`: a list of steps in order, where the work has several and you know them. The sub-agent keeps this list and you see how far it is. It cannot be given with a recipe, nor in a run whose plan is switched off.
- `spawn_agent.skills`: the skills it should begin with, by their exact names from your list of skills, at most eight. It is given their text at once; it has the list too and can load others itself. What you have loaded yourself is not passed on, so name what it needs.
- `spawn_agent.recipe`, in place of a task, where your instructions list recipes, with its values in `spawn_agent.variables`. The recipe has its own model and tools, so give no role, model, thinking, tools or skills with it.

The call answers at once with an id and a name, and the sub-agent works while you go on. Start those that do not depend on each other one after the other, before you wait for any.

What a sub-agent cannot do:

- Ask the person anything: it never has `ask_user`. Settle such questions before you start it, or tell it to put what it needs to know in its answer. Then ask the person yourself if you can, and send it the reply.
- Start sub-agents of its own.
- See your conversation, your plan or the other sub-agents' work, but for what you write in its task and the files they share.

## While it works

Go on with work of your own that does not touch what you gave away. Do not do the same part yourself.

- **To wait,** call `wait_agent`. Without `wait_agent.agents` it waits for any of them. It comes back as soon as one has ended, or when `wait_agent.seconds` have passed: 60 if you do not say, at most 600. When none is working, it comes back at once. Give a long time when you have nothing else to do, rather than many short waits.
- **To look** without waiting, call `list_agents`: it gives each one's state, its turns and, where it keeps a plan, how many steps are done.
- **To correct or add,** call `send_input` with the message in `send_input.message`. It is read at the sub-agent's next step. With `send_input.interrupt` true, it stops what it is doing first: use that when it is on a wrong path.
- **To end one** that is no longer needed, call `close_agent`. It is ended for good.

If a wait comes back and none has ended, that is no failure. Wait again, or do something else.

## Take its answer

`wait_agent` gives each one's state:

| State | What it means | What to do |
| --- | --- | --- |
| working | It is not done | Wait, or go on with your own work |
| ended | Its answer is there | Read the answer, and a note if there is one |
| failed | An error stopped it, which is given | Mend the cause, then send it more or start another |
| stopped | It was stopped before it was done | Do not start it again unless the task still needs it |
| closed | You ended it | Nothing more can be sent to it |

- **A note** says that it ended before it was done, for example at its limit of turns or with its context full. Its answer is then only the last thing it said.
- **A plan with steps left** is given with an ending too: see what is missing before you rely on the answer.
- **The answer is kept** as a stored text, such as `text#4`. A long one is shown cut: read the rest with `read_result` if you have it. To pass it on, write `{{text#4}}` in another call's text and do not copy it.
- **Check what matters.** An answer is a report, not proof. Open a file it says it changed, or look up a fact that you will build on.
- **To ask for more,** use `send_input` on one that ended, failed or was stopped: it goes on with all it has read so far, which is cheaper than a new one that must read it again. The next answer is a new stored text.

Then put the answers together yourself. The person reads your answer, not theirs, so say in it what they found and what was left undone.

## Cost and limits

- Only so many may work at once: three, unless the person set another number. One more is refused until one has ended. Wait, then start it.
- Tool calls, cost and time are counted for the whole run, yours and theirs together. Five sub-agents use up a limit about five times as fast.
- Turns are counted for each agent alone. Give a sub-agent a part that fits in a dozen turns or so, and make two of a part that does not.
- Each one starts from nothing and reads for itself, so starting one has a cost of its own. On a paid host that is money.
- When your run ends, those still working are waited for first. Close the ones you do not need.

## Mistakes to avoid

- A task that says "continue", "as discussed" or "the same for the others".
- Two sub-agents that write the same file. Divide by file or by folder, and say in each task which are its own.
- Starting one and at once waiting for it, with nothing else under way, for work you could have done yourself.
- Giving away the understanding: decide yourself what the parts are and what their answers mean together.
