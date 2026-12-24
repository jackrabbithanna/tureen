# A whole skill, and why it is written so

The folder `trip-reports` holds SKILL.md and one template, assets/report.md.

## SKILL.md

```
---
name: trip-reports
description: Writes a trip report from notes and receipts in the form the office takes. Use it when someone asks for a trip report, an expense summary or the costs of a journey.
---

# Trip reports

1. Find the notes and the receipts. If the dates of the trip are not in them, ask for them: the office sends back a
   report without dates.
2. List the costs, one line for each receipt: the date, what it was for, the amount and the currency.
3. Change each amount to euros at the rate of the day it was paid, not of today. Say which rate you used.
4. Fill in assets/report.md, in this skill's folder. Keep its headings and their order.
5. Check the report (see below), then give it.

## Traps

- A hotel bill often has the city tax on a line of its own. It goes under "Taxes", not under "Lodging".
- Meals that were part of a conference fee are not listed again.

## Check

- The sum of the lines is the total.
- Every receipt is in the list, and every line has a receipt or the words "no receipt".
```

## assets/report.md

```
# Trip to PLACE, FIRST DAY to LAST DAY

Purpose: ONE SENTENCE

## Costs

| Date | For | Amount | In euros |
| --- | --- | --- | --- |

Total: AMOUNT

## Outcome

TWO TO FIVE SENTENCES
```

## Why

- **The description** says what comes out, then the three ways people ask for it. A request for a travel plan is near and is not among them.
- **The steps** hold what a model could not know: that dates are required, which day's rate counts, that the order of the headings matters. They do not explain what a receipt is.
- **The template** is a file of its own, as it is copied and not read for advice.
- **The traps** come from reports that were sent back. Add to them each time something goes wrong.
- **The check** can be done with the report and the receipts alone.
- **There is no script:** adding up a few lines needs none. With hundreds of receipts, one that adds them up would be worth it.
