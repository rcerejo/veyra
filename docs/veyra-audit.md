# Audit: from a question to an answer

What stood between a plain-language question and a correct, checkable answer. The original is commit `f1973f6`; file and line references are to that commit. Everything marked *measured* comes from the [benchmark](benchmark-report.md).

**Summary.** The original was safe but knew little: it declined rather than guessed on most questions (135 of 300 were refused though the data could answer them). It had nowhere to define a business measure and no memory of the previous question. When it did answer, 24 of 66 answers were wrong, mostly because "revenue" meant every order, cancelled ones included.

## The path of a question

| Step | Original | Now |
| --- | --- | --- |
| Request | `QueryRequest`: one question, nothing about the last one | also carries the plan of the last answer |
| Words | `context.interpret` swaps taught words for table and column names | same |
| Meaning | four deterministic planners: `semantic.py`, `compositional.py`, `everyday.py`, `ranking.py` | `reading.py` reads the question against the definitions into one typed plan. The original planners still handle questions about plain tables |
| Definitions | none | `contracts.py`, saved with the workspace |
| Dates | four separate readers | `periods.py` for defined measures; the original readers were corrected |
| SQL | each planner wrote its own | `analysis.py` compiles the plan. No SQL comes from text |
| Checks | `validator.py` (one read-only query over known tables), `validate_coverage` | same, plus plan checks against the schema |
| Running | read-only connection, authorizer, time and size limits (`sqlite.py:120`) | same |
| Answer | a row table and a note on how the words were read | plus a sentence, the definitions, the period and the conditions used |
| Record | request method, status and time | plus one line per question: outcome, route, definitions, duration. Never the question itself |

The language model is optional and never writes SQL here. It may suggest another wording for a declined question.

## Findings, by priority

Severity is about trust: **critical** gives a wrong number without warning, **high** blocks ordinary use, **medium** limits it.

### Critical: wrong numbers given as answers

| # | Where | Cause | Error type | Status |
| --- | --- | --- | --- | --- |
| 1 | the original planners | "Revenue" was the sum of any amount column, with cancelled and pending orders. "Net revenue" gave the same figure. *Measured: 21 cases* | Wrong metric definition | Fixed: definitions |
| 2 | `semantic.py:117-124` | "Last 30 days" started 30 days back and ended tomorrow: 31 days, one unfinished. `temporal.py:39` used a different rule for other questions | Incorrect temporal logic | Fixed: one rule, whole days before today |
| 3 | `compositional.py:430` | "Year to date" was dropped and all-time revenue returned. "The week of July 6" gave one day. "Before March 2025" gave March. "After June 10" included June 10 | Incorrect temporal logic | Fixed |
| 4 | `everyday.py:340` | "Revenue per customer" was divided by every registered customer, buyers or not | Wrong metric definition | Fixed: definitions |
| 5 | `ranking.py:120` | "Most orders" ranked by order value | Wrong aggregation | Fixed |
| 6 | `mapping.py:148` | A saved row filter on customers was not applied to their orders in a question, so the answer disagreed with the dashboard | Wrong filter | Fixed |
| 7 | `everyday.py:340` | "Items per order" silently chose one of two readings | Unjustified assumption | Fixed: asks |
| 8 | the original planners | "How many product categories" counted products | Wrong aggregation | Fixed |

### High: ordinary questions that could not be asked

| # | Missing or limited | Error type | Status |
| --- | --- | --- | --- |
| 9 | **Missing:** any way to define a measure, a dimension or a named group. *Measured: 1 of 45 metric questions right* | Incorrect refusal | Fixed: [semantic contracts](semantic-contracts.md) |
| 10 | **Missing:** conversation. "What about last month?" was read alone. *Measured: 2 of 40 turns, no complete conversation* | Lost conversational context | Fixed: the plan is carried and edited |
| 11 | **Limited:** comparisons worked for one number over two periods. No comparison by group, no share of total, running total, quarter or half year. *Measured: 0 of 30 complex questions* | Incorrect refusal | Fixed |
| 12 | **Missing:** a sentence stating the result, and the definition behind it. *Measured: 0 of 67 answers stated the figure* | Incorrect result interpretation | Fixed |

### Medium

| # | Finding | Status |
| --- | --- | --- |
| 13 | "Which did you mean?" and "the data cannot show this" had the same form, so nobody could tell a question to reword from one to drop | Fixed: `kind` on every clarification |
| 14 | "Today" was always the clock, so a test or a historical file could not be reproduced | Fixed: `VEYRA_TODAY` |
| 15 | No record of which questions were declined or how they were routed | Fixed: `veyra.questions` log |
| 16 | The 58-question check ran on the demo data it was built with, and could not see any of findings 1 to 12 | Fixed: 300 questions with independent answers |

### Faults in the new code, found before it was finished

The benchmark did not show these. Questions written afterwards did, which is why those are now tests.

- "Neither in the East nor the West" gave customers **in** both.
- "Customers who logged in" counted registrations. "Customers who bought" counted cancelled orders.
- "Total value of cancelled orders" gave a count. "Paid search spend" gave revenue.
- "Average per day" left out days with nothing in them.
- "This month vs last month" did not say that this month is not over.

## What already worked

- Read-only running: a separate read-only connection, an authorizer that refuses writes, `ATTACH` and `PRAGMA`, and limits on time, rows and output size. None of this depends on a model.
- Refusal to join in a way that counts a row twice.
- Asking when a word fits two columns or two dates, and declining what the data does not hold. *Measured: withheld 65 of 66 times when it should have; all 50 ambiguous and unsupported cases right.*
- Taught vocabulary, column descriptions, and row filters on the table asked about.

## Isolation

Veyra has **no tenants**, users or roles, so "no cross-tenant violations" cannot be measured. What exists: a question runs on the one open database file and cannot attach another. Anyone who can reach the API can ask about that file. Serving several customers from one deployment needs identity and per-customer databases first; see [production readiness](production-readiness.md).

## Still open

| Limit | Effect | Effort |
| --- | --- | --- |
| Some everyday wordings of simple and joined questions are declined or, less often, misread | the largest remaining risk: 2 of 45 held-out answers were wrong on the latest version. Each answer now says [how it was read](benchmark-report.md#checking-how-a-question-was-read), but the automatic check caught neither | Medium, continuing |
| Definitions are typed by a person and nobody approves them | a wrong definition gives a consistently wrong answer | Medium |
| A share of people past a limit is one figure, not one for each group, and cannot use "less than" for money or counts, where people with nothing at all would be missed | declined | Small |
| Two measures in one question share every group, filter and period. "Revenue in the East and refunds in the West" is two questions | declined | Small |
| SQLite only; dates are UTC calendar days | no live warehouse | Large |
