# Asking questions

Type a question in your own words. Veyra answers when it can account for every word, shows how it read them, and otherwise asks. It does not drop a condition it did not understand.

## What can be asked

| Kind | Example |
| --- | --- |
| Counts and totals | How many customers from US or Canada · total revenue by country |
| Ranges | orders between 50 and 100 · orders over $100 |
| Leaving out | revenue excluding refunded orders · customers not from US |
| Averages | average order value · revenue per order ("by order" lists them) · average orders per customer · median order value |
| Shares | what percentage of customers purchased · what percentage of customers had revenue over 1000 · what percentage of customers placed an order within 30 days of signing up |
| Two or more figures | average order value and number of refunds by month in 2026 |
| Rankings | top 5 customers by revenue in March |
| Dates | revenue last quarter · orders between March 1 and March 15 2025 · new customers per month |
| Change | revenue growth month over month · compare revenue in March vs April |
| What people did | customers who never ordered · customers with more than 3 orders |
| Time between two dates | average days from signup to first order by country · median days from order to delivery · how many customers took more than 30 days to place their first order · average days between orders · average days from first to second order |
| Single rows | last 5 orders · revenue for user 5 |

Retention, funnels, experiments and "why did it change" open the page that calculates them.

## Check how it was read

Every answer starts with a line such as "Read as: Gross revenue for each region, only where segment is Enterprise, June 2026 (2026-06-01 to 2026-06-30)". Compare it with what you meant.

Veyra also compares your question with the query that ran. When something you said has no part in it, the figure is held back. You see the reading and the reason, then choose **That is right, show the answer** or **Reword it**. Examples:

- a word, number or period you gave is not used
- you asked how many, and it adds up money
- you asked for a figure by region, and it is not split

This catches some misreadings, not all: see the [benchmark report](benchmark-report.md#checking-how-a-question-was-read). An answer shown without a check can still be wrong.

## Follow-up questions

After an answer, ask the next one in the box below it: "only enterprise", "by region", "what about the month before?". The rest of the question stays as it was, and the answer lists every condition in force. "Start over" clears it.

## Business definitions

Define your measures once in **Schema Explorer → Business definitions**, such as revenue as completed orders only. Every answer that uses one shows its definition. Without definitions, Veyra adds up the columns it finds and asks more often. See [semantic contracts](semantic-contracts.md).

## How words are read

- **A month without a year** is the one in your data. If there are several, Veyra asks which.
- **"Not US"** keeps rows with no country. "Per customer" includes customers with none.
- **Between** two dates includes both days.
- **Days from signup to first order** are whole calendar days, averaged over people who have ordered. The answer says how many have not, and are left out. A period picks people by when they signed up, so "in 2025" alone is asked about. Veyra cannot yet measure to the second, last or next order.
- **Your saved row filters** apply, as on the dashboards. Choose **Use all rows** to ask without them. A filter on a column the question mentions is not applied, and the answer says so.
- **Words Veyra does not know** can be taught from the question itself.

Every reading that could have been different is listed under the answer.

## The AI model

A local model (Ollama) is optional. When Veyra declines a question, the model may suggest other wordings. It does not write the query:

- A rewording that keeps every condition and adds nothing is answered, and the new wording is shown.
- A rewording that adds a measure or condition, or leaves out a word Veyra does not know ("left-handed"), is offered as a choice.
- A rewording that loses a name, number, period, "not" or the kind of calculation, or invents a number or month, is discarded.

The check compares words, so read the wording shown before relying on the answer.

### What a real model did

Measured on 24 deliberately casual questions over the test shop database, three of which that data cannot answer ("what is the weather").

- Before Veyra read casual wording itself, it answered none of them, and the default 1.5B model's rewordings added no answers.
- Veyra now answers 14 without the model. The other 10 ask.
- On those 10, `qwen2.5:3b` and `qwen2.5:7b` led to no answers either. They produced suggestions, some useful ("Total amount for refunded orders") and some not.
- The default model reworded "lowest" as "top" in one test. A rewording like that is now discarded.

So the model is a source of suggestions, not of answers. Teach Veyra your team's words, so a question needs no rewording. This is a small sample on one database, not a general accuracy figure.
