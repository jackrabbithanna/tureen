# Sequence diagram

```mermaid
sequenceDiagram
  actor P as Person
  participant S as Shop
  participant B as Bank
  P->>S: Pay for order 12
  S->>+B: Charge the card (EUR 40)
  alt the card is good
    B-->>S: Approved, with a receipt
  else it is not
    B-->>-S: Refused
  end
  Note over S,B: Asked again at most twice
  loop until the parcel leaves
    S-)P: Send the state of the order
  end
```

- Name everyone first, in the order they stand from left to right, each with a short id and the name after "as". Then use the ids.
- The solid arrow is a call, the dashed one its answer, and the one with an open end a message nobody waits for.
- "alt" with "else", "opt", "loop" and "par" with "and" each open a part that "end" closes.

## What goes wrong

- **A semicolon ends the statement.** What follows it is read as a new one, and the diagram is faulty. Never write one in a message, a note or the title of a part: write a comma, or #59; where a semicolon must be shown.
- **Quotation marks are shown.** Text after the colon needs none, whatever brackets it holds. Leave them out.
- **A keyword as an id.** These words cannot be ids, in small or capital letters: "activate", "actor", "alt", "and", "autonumber", "box", "break", "create", "critical", "deactivate", "destroy", "else", "end", "loop", "note", "opt", "over", "par", "participant", "rect", "title".
- **A minus after an arrow** ends the work of its sender, which a plus must have begun. Leave both out unless they tell the reader something.
