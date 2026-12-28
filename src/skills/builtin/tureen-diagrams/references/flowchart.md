# Flowchart

```mermaid
flowchart TD
  start([An order comes in]) --> stock{"In stock?"}
  stock -- yes --> pack[Pack it]
  stock -- no --> buy["Order more (by mail)"]
  buy -. two days .-> pack
  subgraph depot [The depot]
    pack --> parcels[(Parcels)]
  end
  parcels --> van[Hand to the van]
```

- The first line gives the direction: "TD" from the top down, "LR" from the left to the right. A long chain is easier to read from the top down.
- A shape is the brackets around the label: a box, a rounded end, a decision or a store, as above.
- A solid arrow is the usual way, a dotted one something looser. Text on an arrow stands inside it.
- A label is given once. After that, write the id alone.

## What goes wrong

- **Brackets, braces or a slash at the start of a label.** Put the whole label in double quotes, as in the box "Order more (by mail)". The same holds for the text on an arrow, which then stands between bars:

```mermaid
flowchart LR
  shop["Web shop [beta]"] -->|"asks (twice)"| api["/api/orders"]
  api --> said["It says #quot;done#quot;"]
```

- **A quotation mark inside a label.** Write #quot; for it, and quote the label.
- **A keyword as an id.** These words cannot be ids: "call", "class", "classDef", "click", "end", "flowchart", "graph", "href", "linkStyle", "style", "subgraph". As labels they are fine.
- **An id that begins with "o" or "x" right after a line.** It is read as the end of the arrow. Leave a space before the id.
