# ER diagram

```mermaid
erDiagram
  CUSTOMER ||--o{ ORDER : places
  ORDER ||--|{ ORDER-LINE : "is made of"
  PRODUCT ||--o{ ORDER-LINE : "is sold in"
  ORDER {
    int id PK
    int customer FK "who placed it"
    decimal(10,2) total
    date sent "empty until it leaves"
  }
```

- Each end of a line says how many: two bars for exactly one, a circle and a bar for none or one, a circle and a crow's foot for none or more, a bar and a crow's foot for one or more. The crow's foot opens toward the table there are many of.
- An attribute is its type, then its name, then "PK", "FK" or "UK" where it is a key, then a comment in quotes.

## What goes wrong

- **A relation without a label.** Every one needs a colon and a word after it, and a label of several words needs quotes.
- **More than a type and a name.** "NOT NULL" after a name is drawn as an attribute of its own, and an odd word is a fault. Say such things in the comment.
- **Quotes or a list of values in a type.** Write a plain type, and the values in the comment.
- **A keyword as an id.** These words cannot be ids, in small or capital letters: "class", "classDef", "end", "many", "one", "style", "subgraph", "to".
