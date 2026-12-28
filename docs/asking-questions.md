# Asking questions

Type a question in your own words. Veyra answers when it can account for every word, shows how it read them, and otherwise asks. It does not drop a condition it did not understand.

## What can be asked

| Kind | Example |
| --- | --- |
| Counts and totals | How many customers from US or Canada · total revenue by country |
| Ranges | orders between 50 and 100 · orders over $100 |
| Leaving out | revenue excluding refunded orders · customers not from US |
| Averages | average order value · average orders per customer · median order value |
| Shares | what percentage of customers purchased |
| Rankings | top 5 customers by revenue in March |
| Dates | revenue last quarter · orders between March 1 and March 15 2025 · new customers per month |
| Change | revenue growth month over month · compare revenue in March vs April |
| What people did | customers who never ordered · customers with more than 3 orders |
| Single rows | last 5 orders · revenue for user 5 |

Retention, funnels, experiments and "why did it change" open the page that calculates them.

## How words are read

- **A month without a year** is the one in your data. If there are several, Veyra asks which.
- **"Not US"** keeps rows with no country. "Per customer" includes customers with none.
- **Between** two dates includes both days.
- **Your saved row filters** apply, as on the dashboards. Choose **Use all rows** to ask without them. A filter on a column the question mentions is not applied, and the answer says so.
- **Words Veyra does not know** can be taught from the question itself.

Every reading that could have been different is listed under the answer.

## The AI model

A local model (Ollama) is optional. When Veyra declines a question, the model may suggest other wordings. It does not write the query:

- A rewording that keeps every condition and adds nothing is answered, and the new wording is shown.
- A rewording that adds a measure, value or date is offered as a choice.
- A rewording that loses a name, number, period or "not" is discarded.

The check compares words, so read the wording shown before relying on the answer.
