# Class diagram

```mermaid
classDiagram
  class Order {
    +int number
    +List~Line~ lines
    +total() Money
  }
  class Line["Order line"] {
    +int count
  }
  class Payment {
    <<interface>>
    +pay(amount) bool
  }
  Order "1" *-- "1..*" Line : holds
  Order --> Payment : is paid by
  Payment <|.. Card
  Payment <|.. Transfer
```

- A member stands on a line of its own: "+" for public, "-" for private, "#" for protected. One with parentheses is a method, its type after them.
- The relations: a triangle and a solid line for a subclass, a triangle and a dotted line for one that implements, a filled diamond for a whole and its parts, an arrow for one that uses another. How many stand in quotes at each end.
- Show the members the plan is about, not all there are.

## What goes wrong

- **A name of two words.** Its parts are run together. Give an id and the name as a label in brackets and quotes, as "Order line" above.
- **A brace in a member,** as in a default value: leave the value out.
- **A keyword as an id.** These words cannot be ids: "call", "callback", "class", "classDef", "click", "cssClass", "href", "link", "namespace", "note", "style". With a capital letter they can.
