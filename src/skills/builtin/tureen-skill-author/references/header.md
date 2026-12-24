# The header's fields, and what can be wrong with it

The header is YAML: one field on each line, its name, a colon, a space and its value. It may hold at most 8,192 characters.

## Fields

| Field | Must it be there | What it holds |
| --- | --- | --- |
| name | yes | The skill's name, the same as its folder's |
| description | yes | What it does and when to use it, at most 1,024 characters |
| license | no | The licence's name, or the name of a file in the folder that has it |
| compatibility | no | What the skill needs, such as a program, at most 500 characters. Leave it out if it needs nothing special |
| metadata | no | Further named values, each a text, such as an author. Tureen shows a version from here |
| allowed-tools | no | In the standard, tools that need no question. Tureen keeps it, shows it and never acts on it |

Other programs have fields of their own, such as `hooks`, `model` or `context`. Tureen keeps them, warns that the standard does not have them, and acts on none. Leave them out of a new skill.

A header with every field of the standard that is of use:

```
---
name: trip-reports
description: "Writes a trip report from notes and receipts. Use it for: trip reports, expense summaries, the costs of a journey."
license: MIT
compatibility: Needs Python 3.11 or later for the script that adds up receipts.
metadata:
  author: Ann
  version: "1.2"
---
```

Put a number or a date in quotes where it is meant as text, as the version is here.

## Why Tureen would not read a skill

- The first line of SKILL.md is not three hyphens, or the header has no closing line of three hyphens.
- The header is not valid YAML. The usual cause is a quotation mark that is not closed, or lines that are not lined up.
- There is no description, or it is empty.
- The name holds a character that cannot be seen, or an angle bracket.
- Neither the name nor the folder's name is one that a skill may have.
- SKILL.md is a link that leads out of the skill's folder.

## What Tureen reads with a warning

- **A name that breaks a rule,** such as one with capitals: the folder's name is used in its place.
- **No name,** in which case the folder's name is used, or a name that is not the folder's. Make them the same.
- **A plain value that holds a colon and a space,** as in "Use it for: reports". Put the value in double quotes.
- **A description longer than 1,024 characters,** or with characters that cannot be seen, which are taken out.
- **A file named skill.md** in small letters. Name it SKILL.md.
- **Text that is not UTF-8,** or a SKILL.md longer than 256 KiB, of which only the beginning is read.

A skill that is written well gives none of these.
