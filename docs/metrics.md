# Metric semantics

Deterministic product metric definitions are Phase 2 scope. Phase 1 exposes raw counts and simple groupings only; it does not label those outputs as retention, conversion, churn, or activation. Phase 2 will define every metric's numerator, denominator, eligible population, events, window, cohort, UTC assumption, and incomplete-window policy before implementing it.

## Period boundaries

Weekly and monthly active users start on the calendar boundary (Monday, or the first of the month) and stop at the selected end date, so DAU/MAU compares a day with the month to date. The funnel and retention use all dates.
