# AgentFlow

AgentFlow draws agents, their tools and how work passes between them. It is new: you have probably not seen it before. Do not guess it, and do not write a flowchart in its place. All you need is here.

```mermaid
agentflow TB
global
  rules["House rules"]@{ shape: refdoc }
end
connector post["Mail server"]
post@{ protocol: "http" }
flow lead["Lead agent"]
  question["The question"]@{ shape: input }
  good["Good enough?"]@{ shape: decision }
  send["Send the answer"]@{ shape: action, connectorRef: "post.send" }
  flow finder["Search agent"]
    search["Search the web"]@{ shape: tool }
    retry["Try other words"]@{ shape: task }
    sum["Sum it up"]@{ shape: task }
  end
end
lead@{ model: "large", instruction: "Decide, then answer." }
question --> search
search -- results --> sum
search -- nothing found --x retry
retry --> sum
sum -.- rules
sum --> good
good -- yes --> send
good -- no --> search
```

- **First line:** "agentflow TB", from the top down, or "agentflow LR".
- **An agent is a container:** "flow", an id, the name in brackets and quotes, its nodes, and "end". One may stand inside another.
- **A node** is an id, a label in brackets and quotes, and its shape: "task", "tool", "input", "decision", "refdoc" (a document) or "action". No other word is safe there: "agent" is a fault.
- **Lines:** the arrow passes work or data on. The dotted line without a head goes from a node to what it consults. The line that ends in "x" is the way on failure. A text stands inside the line, as above.
- **Shared nodes** stand between "global" and "end".
- **An outside system** is a connector with a protocol. A tool or an action uses it by "connectorRef": the connector's id, a dot and what it does there. Draw no line to it.
- **More of an agent,** its model and its instruction, stands after its container, by its id. It is kept in the source and not drawn: what the person must see goes in a label.

## What goes wrong

- **A keyword as an id.** These words cannot be ids: "call", "class", "classDef", "click", "connector", "end", "flow", "global", "href", "linkStyle", "style". An agent for style is "styleAgent", with the label "Style agent".
- **A label without quotes** that holds brackets. Quote every label, and write #quot; for a quotation mark in it.
- **A container without its "end".** Count them.
