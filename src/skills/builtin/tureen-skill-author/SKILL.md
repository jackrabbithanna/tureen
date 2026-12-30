---
name: tureen-skill-author
description: How to write a skill in the Agent Skills form, a folder with a SKILL.md, so that Tureen reads it without a warning and an agent finds it and follows it. Load it when asked to write, improve or check a skill.
license: GPL-3.0-or-later
---

# Writing a skill

A skill is a folder of instructions that an agent reads when a task calls for it. Until then, the agent knows only the skill's name and its description.

## How an agent comes to read it

1. As a run begins, its agent is given a list: the name and the description of each skill that is on.
2. When a task matches a description, the agent calls `load_skill`, if it has it, with the name. It is given the body of SKILL.md and the names of the other files.
3. It reads one of those files with `read_skill_resource`, a page at a time, when the body tells it to.
4. Where there are too many skills to describe, the list holds names alone, or only their number. Then the agent, if it has `search_skills`, finds a skill by words of its name and description.

A sub-agent has the list too, and loads what it needs itself: what another agent of the run has loaded is not loaded for it.

So the description must be enough to choose by, and the body enough to begin with. A skill written now is in the list of a later run, once the person has switched it on. One installed with `create_skill` is switched on already.

## How to put it in the library

If you have `create_skill`, use it: give the name, the description, the body and the other files, and expect the person to be shown all of it and asked. If you do not have it, say that the person can switch it on with **Create skills**, under **Tools** in the side pane of the agent's tab. It is on by default, and a run that a program outside Tureen started never has it.

## Before you write

1. Find out what the skill is for: ask for, or look up, two or three real tasks it should help with, and what went wrong without it.
2. Gather what a capable model would not know: the project's own rules, names and formats, the order in which steps must be done, the traps. That is the content. Leave out what any model knows, such as what a PDF is.
3. Keep to one kind of work. Two kinds that are never needed together are two skills.

## Lay out the folder

```
trip-reports/
  SKILL.md
  references/
    fields.md
  assets/
    report.md
```

- **SKILL.md** is the only file that must be there, with its name in capitals as here.
- **references/** holds longer matter, read only when the body says so: a table, a format, worked examples.
- **assets/** holds files to be used as they are, such as a template.
- **scripts/** holds programs, for a skill that has any. See "Scripts" below.

Name a file in the body by its path from the skill's folder, and say when to read it: "Read references/fields.md before you fill in a report." Do not say only "see references". Keep these files one level deep, and do not have one send the reader on to another.

## Write the header

SKILL.md begins with a header between two lines of three hyphens:

```
---
name: trip-reports
description: Writes a trip report from notes and receipts in the form the office takes. Use it when someone asks for a trip report, an expense summary or the costs of a journey.
---
```

**The name:**

- 1 to 64 characters: small letters a to z, digits and single hyphens.
- No hyphen at the beginning or the end, and no two in a row.
- The same as the folder's name.
- Not beginning with "tureen-": those names are kept for Tureen's own skills, and another skill with such a name is never on.

**The description** is what an agent chooses by, so it matters more than any other line:

- Say what the skill does, then when to use it.
- Use the words that a person would use when asking, also those that do not name the subject: "costs of a journey" as well as "trip report".
- One line of text, one to three sentences, at most 1,024 characters. Shorter is better, since each agent reads the descriptions of all its skills.
- Put it in double quotes if it holds a colon followed by a space.

The name and the description are all that a skill needs. `references/header.md`, in this skill's folder, has the other fields, and what Tureen says of a header that is wrong: read it when you want one of them, or when Tureen gives a warning.

## Write the body

After the header comes plain Markdown, written to the agent that will do the work.

- **Say what to do,** in order, as numbered steps where the order matters.
- **Give one way,** the one that works, and another only for when it does not. A list of equal choices leaves the agent to guess.
- **Be exact where a mistake is costly:** the command itself, the field's name, the format. Where judgement is better, say what to aim for and why.
- **Show the form of the result** with a short template or an example. That says more than a description of it.
- **List the traps** that you know of: what looks right and is not.
- **End with a check** that the agent can do itself: what must be true when the work is done.

Name a tool only as something the agent may have: "if you have a shell, run ...; else ...". The skill may be read by an agent with other tools than yours.

**Length.** Keep the body under 500 lines and about 5,000 tokens, some 17,000 characters. The whole of it is read each time the skill is used. Move what only some tasks need into a file in references.

## Scripts

Use a script where the same exact steps are done each time and a mistake is likely. Else write the steps in words.

- In Tureen a skill's script does not run by itself. The agent runs it as a command, so it needs the `shell` tool, and the script of a skill kept outside the project runs only where the person has allowed that skill's scripts. When the files change, that has to be allowed again.
- So write the skill to be of use without them: say what the script does and how to do it by hand.
- A script gets no input while it runs, so it must ask nothing. Take everything from its arguments, and say in an error what was wrong and what was expected.
- Do not count on the network, or on writing into the skill's own folder. Say in the body what the script needs to be installed.
- Make it print little, and end with a status other than 0 when it fails.

## What a skill cannot do

A skill is text that an agent reads. It gives no permission and changes no rule: what is asked about, allowed or refused stays the same. Fields that try to, such as `allowed-tools`, hooks or a model, are kept and shown to the person, and Tureen acts on none of them. Do not write that something is allowed, and never tell the agent to go around a refusal.

Put no password, key or private detail in a skill: it is a plain file that others may read.

## Check it

1. The folder's name and the header's name are the same, and the header has a description.
2. Every file the body names is there, at that path.
3. Someone who has only the folder could do the task. Read it once as if you knew nothing else.
4. Think of three requests that should lead to this skill and three near ones that should not. The description alone must tell them apart.
5. Do one real task with it if you can. Where you had to guess, the skill lacks a line; where a line changed nothing, take it out.

`references/example.md`, in this skill's folder, is a whole skill, with the reason for each part. Read it if you have not written one before.
