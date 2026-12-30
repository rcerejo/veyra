# Benchmark report: before and after

300 questions, asked through the real `POST /api/query`, scored against SQL written by hand that shares no code with Veyra.

## Result

On the 60 held-out questions, right answers rose from **38% to 92%** (23 to 55). That is the figure to quote. The 98% over all 300 includes questions the work was tuned on.

| Held-out questions | Baseline | Improved | 95% range | Target | Met? |
| --- | --- | --- | --- | --- | --- |
| End to end | 23/60 (38.3%) | **55/60 (91.7%)** | 82–96% | – | – |
| Straightforward (simple and joins) | 6/14 | **10/14 (71%)** | 45–88% | ≥ 95% | **No** |
| Semantic accuracy | 15/42 | 42/42 | 92–100% | ≥ 90% | Yes |
| Multi-turn context | 0/6 | 6/6 | 61–100% | ≥ 90% | Yes, on few cases |
| Ambiguous or unanswerable, withheld | 13/13 | 13/13 | 77–100% | ≥ 95% | Yes, on few cases |
| Right when it answered | 8/9 | 42/45 (93.3%) | 82–98% | – | – |

**Three of the 45 held-out answers were wrong without warning.** The other two misses were questions it declined. All five are simple, joined or dated questions, not metric or conversation ones. Straightforward accuracy missed its target: 66 of 70 (94.3%) over all questions, and well short on the held-out ones.

## All 300 questions

| Measure | Baseline | Improved | Change |
| --- | --- | --- | --- |
| End-to-end answer accuracy | 37.0% | 98.0% | +61.0 points |
| Semantic accuracy | 36.2% (76/210) | 100% (210/210) | +63.8 |
| Multi-turn context accuracy | 3.2% (1/31) | 100% (31/31) | +96.8 |
| Clarification accuracy (withheld when it should) | 98.5% (65/66) | 100% (66/66) | +1.5 |
| Asked about the right thing | 77.8% (28/36) | 88.9% (32/36) | +11.1 |
| Executable query rate, where an answer exists | 28.2% | 98.3% | +70.1 |
| Unsupported-claim rate | 0.3% (1/300) | 0% (0/300) | −0.3 |
| P50 latency | 38.8 ms | 33.1 ms | −5.7 ms |
| P95 latency | 50.0 ms | 56.7 ms | +6.7 ms |
| Cost per query | 0 | 0 | none |

Both versions were timed side by side on the same machine. An earlier pair gave a P95 of 42.6 and 53.5 ms, so the slowest questions take roughly 13 to 26% longer: many that used to be declined now run a query. It was accepted because it stays far below a second.

| Set | Baseline | Improved |
| --- | --- | --- |
| Development, 180, open while improving | 68 (37.8%) | 179 (99.4%) |
| Validation, 60 | 20 (33.3%) | 60 (100%) |
| **Held-out, 60** | 23 (38.3%) | **55 (91.7%)** |

Validation was **51 of 60 (85.0%)** the first time the new engine saw it. Its failures were then read and fixed, so its 100% is not evidence of general accuracy.

| Category | Baseline | Improved | Held-out, improved |
| --- | --- | --- | --- |
| Simple | 19/35 | 34/35 | 6/7 |
| Joins | 14/35 | 32/35 | 4/7 |
| Metric definitions | 1/45 | 45/45 | 9/9 |
| Dates | 3/35 | 34/35 | 6/7 |
| Conversation | 2/40 | 40/40 | 8/8 |
| Ambiguous | 30/30 | 30/30 | 6/6 |
| Complex | 0/30 | 29/30 | 6/6 |
| Edge cases | 22/30 | 30/30 | 6/6 |
| Unsupported | 20/20 | 20/20 | 4/4 |

## What went wrong in the baseline

| Failure | Cases | Severity | Effort | Cause |
| --- | --- | --- | --- | --- |
| Incorrect refusal | 135 | High | Large | no metric definitions; few comparisons and periods |
| Lost conversational context | 30 | High | Medium | each question read alone |
| Wrong metric definition | 21 | **Critical** | Medium | revenue included cancelled orders; net equalled gross |
| Wrong aggregation | 2 | **Critical** | Small | summed the wrong column |
| Failure to clarify | 1 | High | Small | "the last 0 days" was answered |

By severity, the 24 wrong answers came first. Definitions fixed those and most refusals, so they were built first.

Left after the work: 3 incorrect refusals, 2 wrong aggregations, 1 wrong table.

## What made the difference

| All 300 | Without definitions | With definitions |
| --- | --- | --- |
| Baseline | 111 (37.0%) | not possible: nowhere to store them |
| Improved | 172 (57.3%) | 294 (98.0%) |

Better reading of questions gives about 20 points. **Definitions give the other 41.** On a database where nobody has defined the measures, expect the lower figure: more questions are declined.

## A second check, with new questions

After the measurement, 220 more questions were written in one go, in batches: 180 on the shop data and 40 on a clinic with a different schema. Each batch was asked before anything was changed for it.

| Batch | Asked | Declined | Wrong without warning |
| --- | --- | --- | --- |
| Shop 1 | 60 | 15 | 5 |
| Shop 2 | 60 | 13 | 3 |
| Shop 3 | 60 | 15 | 2 |
| Clinic | 40 | 9 | 1 |

So 11 of 168 answers (about 7%) were wrong, in line with the held-out set. Whether an answer was wrong or only laid out differently was judged by hand. All 11 are fixed, and their kinds are now [tests](../backend/tests/test_commerce_questions.py). Checking this documentation against the app found one more: "this month vs last month" set a half-finished month against a whole one without saying so. It now says so, and "month to date vs last month" compares equal lengths. No new batch has been asked since, so the present rate is not known; the honest estimate is "a few percent".

## Checking how a question was read

Each answer now says how the question was read. A separate check compares the question with the SQL and, when they do not fit, asks the reader to confirm first.

| Answers | Wrong ones held for checking | Right ones held (a nuisance) |
| --- | --- | --- |
| Development and validation | none were wrong | 1 of 185 |
| 122 new questions, before anything was changed for them | **0 of 6** | 1 of 78 |
| Held-out, one run on the finished code | **0 of 2** | 0 of 43 |
| Misreadings from an earlier version, used to build the check | 13 of 17 | – |

**It has not yet caught a wrong answer it was not built on.** It recognises kinds of mistake it has been shown, and rarely gets in the way. When one condition, period or measure was changed on purpose in right answers to questions it was tuned on, it noticed 902 of 1,053 changes. It cannot see a wrong definition, or a subtle one such as leaving out empty days.

The "Read as" line does more for a new kind of mistake, if it is read: in 4 of those 6 it plainly said something other than what was asked. That is the author's judgement, not a measurement with other people. Five are fixed, their kinds are now noticed, and they are [tests](../backend/tests/test_reading_preview.py). The sixth, "Revenue per order", listed every order. It was fixed later and now gives the average.

The held-out set gave 56 of 60 on this version (55 before), with 2 of 45 answers wrong. One more right answer is within chance. The tables above are from the earlier version and have not been replaced.

The time between two dates ("days from signup to first order") was added later. It was the one development question still declined, so that set is now 180 of 180 and validation 60 of 60. Both sets were open while this was built, so neither says how new questions will do. The held-out set was not run again. The scorer marks that answer as an unsupported claim (1 of 180), because its note "270 of 900 customers have no first order yet" comes from a second count that is not in the result shown. The count is checked against hand-written SQL in the [tests](../backend/tests/test_elapsed.py); the scorer was left as it is.

## How far to trust this

- **Not blind.** The questions, reference SQL and product changes have the same author. Someone else's questions would probably score lower.
- **The held-out set was run on four versions**: first at `2ed704c`, then on `c22d93e` and `af1bb86`, each giving 55 of 60, and once with the reading check, giving 56. Its questions and failures were never opened; only counts and failure types were. The first run is kept in [`first-held-out-look`](../benchmarks/results/first-held-out-look/).
- **The scorer was corrected during the work**, for example to accept equivalent layouts. Both versions were scored with the same final scorer. No question or expected answer has changed since the baseline was committed.
- **One invented business**, with clean data. Real data is messier.
- **60 questions is few.** The range is 82 to 96%.
- **No language model was involved**, so nothing here says how one would do.

## Conditions

| | Baseline | Improved |
| --- | --- | --- |
| Commit | `f1973f6` | `af1bb86` |
| Model, prompt, tokens | none: planning is deterministic | same |
| Runs | 3, identical in all 900 answers | 3, identical in all 900 answers |
| Data | `commerce-v1`, SHA-256 `306ea747a814…` | same |
| Definitions | taught words only | `commerce-contracts-v1`, SHA-256 `7278e795da9c…` |
| Held-out questions | SHA-256 `ab08dc95ca4e…` | same |
| Today | 2026-07-15 | same |

```bash
python benchmarks/run_benchmark.py --split development --show
```

CI runs the development and validation questions on every push. It fails below 98%, or when over 2% of right answers are held back for checking. The held-out set is not run there. Its failures are never printed; keep it that way, and write a new set once it has been read.

## What should come next

1. **Questions from someone else.** Have two or three analysts write 100 questions over their own data without seeing Veyra. This is the only way to learn the real rate.
2. **Fewer silent misreadings of plain questions.** The reading is now shown; the check behind it needs misreadings from real use to learn from. The question log counts the doubts and shows which questions are declined.
3. **Approval and history for definitions**, since most of the accuracy now rests on them.
