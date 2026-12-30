# Semantic contracts

A contract says once what a business word means. Questions refer to it by name, and every answer shows the ones it used. Contracts are kept per database, edited in **Schema Explorer → Business definitions**, or sent to `POST /api/context`.

The benchmark's contracts are in [`contracts.json`](../benchmarks/ground_truth/contracts.json). They are an example, not a default: Veyra does not ship an opinion on what your revenue is.

## Metrics

| Field | Meaning |
| --- | --- |
| `id`, `name`, `also_called` | The words people use |
| `kind` | `count`, `sum`, `average`, `median`, `min`, `max`, `count_distinct`, `ratio`, `difference`, `repeat`, `returning`, `first`, `elapsed` |
| `table`, `column` | What is measured. No SQL can be entered |
| `date` | The date a period applies to, here or on a table each row belongs to |
| `only` | Values to keep or leave out, such as `status` is `completed` |
| `of`, `by`, `minus` | The two metrics a ratio or difference is made from |
| `first`, `summary` | For `elapsed`, the days from `date` to `column`: `first` counts only the first row for each person or thing that `date` describes, and `summary` is `average`, `median`, `min` or `max` |
| `pick`, `since` | For `elapsed` with `first`: which later row ends the wait, `first`, `second`, `third` or `last`. `since` leaves out rows from before `date`. To measure between rows of one table, `date` is a column of that table, `start` names the table of the people, and `pick` can also be `next` |
| `default_days` | The period used when none is named |
| `detail` | The same measure one level down, for questions about products rather than orders |
| `description`, `unit` | What the reader is shown |

## Dimensions and segments

A **dimension** names a way to split numbers and every column that holds it. "Channel" can be the customer's channel for revenue and the campaign's channel for spend. A **segment** is a named set of its values: "paid channels" is paid search and paid social.

## Rules that never vary

1. **Ratios are divided after adding up.** Average order value for two regions is total revenue over total orders, not the mean of two averages.
2. **Each part of a measure keeps its own date.** A refund lowers net revenue in the month it is paid, not the month of the order.
3. **A join that would count a row twice is refused.** Refunds belong to orders, so "refunds by product" is declined.
4. **Periods.** "Last N days" is N whole days before today. "Last month" is the calendar month. A period that is not over is compared with the whole one before it, and the answer says so; "month to date vs last month" compares the same number of days. Weeks start on Monday. Days are UTC.
5. **Empty is not zero.** A rate or average with nothing in it has no value, and cannot be compared with one that has. Rows with no region are shown as "(not recorded)".
6. **Averages per day, week or month** divide by every one in the period, including those with nothing.
7. **Saved row filters** apply to everything built from the filtered rows.

## The benchmark's definitions

| Metric | Definition |
| --- | --- |
| Gross revenue | order totals of completed orders, by order date |
| Net revenue | gross revenue less refunded amount, each by its own date |
| Active customers | different customers with an event; the last 30 days if no period is named |
| Conversion rate | purchasing customers ÷ active customers, same period |
| Average order value | gross revenue ÷ completed orders |
| Revenue per customer | gross revenue ÷ purchasing customers |
| Refund rate | refunded amount ÷ gross revenue: money, not orders |
| Repeat purchase rate | of customers with a completed order, the share with two or more |
| 30-day retention | of customers who signed up at least 30 days ago, the share with an event 1 to 30 days later |
| Return on ad spend | paid-channel revenue ÷ paid-channel spend |

## From question to number

1. The question is read into a plan: metrics, groups, filters, period, comparison, ranking. Every meaningful word has to be accounted for, or Veyra says which it did not understand.
2. The plan is checked against the schema. A definition that points at a missing column cannot be saved, and pauses if the schema changes.
3. SQL is compiled from the plan, checked again, and run read-only.
4. The answer states the figure, definitions, period and conditions. It never offers a cause.

A follow-up edits the previous plan. "Only enterprise" adds a filter; "what about last month?" moves the period; the rest stays. The app sends the plan back with the next question, so a returned plan is checked as strictly as any other input. "Start over" clears it.

Asking happens when two readings give different numbers. A usual choice that is harmless is applied and shown.

## Checking a definition

Open **SQL** under any answer. For a second opinion that shares no code with Veyra, compare with hand-written SQL as in [`cases_a.py`](../benchmarks/ground_truth/cases_a.py).
