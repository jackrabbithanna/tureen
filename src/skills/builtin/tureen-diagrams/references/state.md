# State diagram

```mermaid
stateDiagram-v2
  state "Waiting for payment" as waiting
  state good <<choice>>
  [*] --> waiting
  waiting --> good : the bank answers
  good --> Paid : approved
  good --> waiting : refused, try again
  waiting --> [*] : 3 days pass
  state Paid {
    [*] --> Packing
    Packing --> Sent : the van is loaded
  }
  Paid --> [*]
```

- The star in brackets is the beginning where an arrow leaves it, and the end where one goes to it.
- The text after the colon says what moves the thing on: an event or a condition.
- States inside another stand between its braces, with a beginning of their own.
- Show one thing's states. What several parts say to each other is a sequence diagram.

## What goes wrong

- **A state of several words, written as it is.** Each word becomes a state of its own, and no fault is said. Give it an id with "state", the name in quotes, and "as", as in the first line above.
- **A semicolon ends the statement here too.** The words after it become states, and no fault is said. Write a comma.
- **A hyphen in an id.** Write it as one word.
- **A keyword as an id.** These words cannot be ids, in small or capital letters: "class", "classDef", "click", "default", "href", "note", "state", "style".
