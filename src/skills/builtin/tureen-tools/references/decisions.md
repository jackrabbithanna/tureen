# Questions for `decide`, and their answers

Each question has a name of your own, a type, and criteria: one plain sentence that says what is asked. Ask one thing in each question. Short names without spaces are the easiest to use in a path later.

## The four types

| Type | Give beside the criteria | The answer |
| --- | --- | --- |
| noul (yes or no) | nothing | the probability of yes, a number from 0 to 1 |
| choice | options: 1 to 255, each with a name and, if it helps, a description | the name of one option |
| score | levels: 1 to 10 texts, from lowest to highest | a number from 0, the first level, to one less than the number of levels |
| box | nothing, but exactly one image in `decide.images` | a region: top, bottom, left and right, each a fraction of the image |

- A score may fall between two levels: with four levels, 2.4 lies between the third and the fourth.
- For a choice, add an option such as "none of these" where that can be true. The model can only pick from what you give.
- Not every model answers a box question or takes images, and some limit the number of questions. `list_models`, with `list_models.kind` "decision", says so for each.

## A call

Call `decide` with:

```json
{
  "state": "{{text#1}}",
  "questions": {
    "urgent": {"type": "noul", "criteria": "Does the writer need an answer today?"},
    "topic": {
      "type": "choice",
      "criteria": "What is the letter mainly about?",
      "options": [
        {"name": "billing", "description": "An invoice, a payment or a refund"},
        {"name": "fault", "description": "Something that does not work"},
        {"name": "other"}
      ]
    },
    "tone": {
      "type": "score",
      "criteria": "How angry is the writer?",
      "levels": ["calm", "annoyed", "angry", "furious"]
    }
  }
}
```

The result is stored, for example as `decision#1`, and looks like this. The numbers are only an example.

```
{
  "answers": {
    "urgent": {"type": "noul", "answer": 0.91},
    "topic": {"type": "choice", "answer": "fault", "probabilities": {"billing": 0.08, "fault": 0.87, "other": 0.05}},
    "tone": {"type": "score", "answer": 1.3}
  },
  "model": "judge-small"
}
```

A later call can use one answer in its text: `{{decision#1.answers.topic.answer}}`.

## Reading an answer

- **Yes or no:** near 1 is yes, near 0 is no, near 0.5 means that the model cannot tell. Say which it is; do not turn 0.55 into a plain yes.
- **Choice and score:** where there are probabilities, compare the first with the second. Two that are close mean a doubtful answer.
- **Confidence** is given by some models only, from 0 to 1. Without it, go by the probabilities.
- **A type you did not ask for** means that there is no answer to that question. With "refusal" the model declined it, with "missing" it left it out, with "invalid" its answer did not fit the question. Ask again in clearer words, or say that it was not answered.

When an answer is doubtful, give the model a better state (the part that matters, not the whole file), split the question in two, or read the material yourself.
