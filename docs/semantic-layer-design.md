# Semantic mapping audit and next implementation contract

Status: vocabulary, documentation, default dates, dashboard tables and [metric definitions](semantic-contracts.md) are implemented. Mapping transforms, canonical projections and an approval workflow remain design only.

## Implemented: workspace vocabulary

People can name existing tables, columns and stored text values in their own words, in Schema Explorer or directly from an unanswered question. `backend/app/query_engine/context.py` rewrites those phrases to schema names before planning, so every existing coverage check still applies to the result.

- A term is vocabulary only. It cannot define a metric, join, condition or SQL expression, and words the planner already interprets (such as "total" or "retention") are rejected.
- Terms are stored as JSON in `.veyra-context/` beside the databases, never inside them. Each file belongs to one database and one schema fingerprint. If the schema changes, the terms pause until someone reviews and saves them again.
- Saves check the database, fingerprint and version, so a stale tab cannot overwrite newer terms or write to a different database. Only the latest version is kept; there is no history yet.
- Responses list each reading in `interpretations`, including the small set of built-in synonyms. Those apply only when the word is absent from the schema and exactly one table matches.
- Anyone who can use the workspace can edit terms. This is not an authenticated approval or audit system.

## Implemented: documentation

Tables and columns can carry plain-language descriptions, stored with the vocabulary and paused by the same schema check.

- Sources: a CSV with the columns `table,column,description,also_called` (Schema Explorer offers a template listing every column), inline editing, and `-- comments` found in the database's own `CREATE TABLE` text. A person's description replaces a database comment.
- `also_called` names become vocabulary terms and can answer questions. Descriptions cannot: when a question uses an unknown word that appears in a description, Veyra offers the rewritten question as a suggestion. Prose such as "not the same as turnover" must not act as a definition.
- Undocumented columns with coded names, single vague names such as `status`, or undeclared links to another table are listed for review. The list checks names only; it does not judge data.
- Descriptions are included in prompts to the configured model as untrusted data.

## Implemented: default dates

A table with several dates can have one default, chosen in Schema Explorer and stored, versioned and paused like the vocabulary. The date is resolved in this order: the one the question names ("shipped in March"), then the workspace default, then a clarification offering a question per date. A word already used as a filter ("paid orders in March") does not name a date unless it sits next to the period. Naming two dates asks. An applied default is reported with the answer, and a column whose stored values are not ISO dates cannot be a default. The choice applies to Ask Veyra, including its built-in templates, not to the fixed metrics on Product Analytics.

## Implemented: dashboard tables

The dashboards calculate from fixed tables (`users`, `events`, `sessions`, `orders`, `experiments`, `experiment_assignments`). A workspace can choose which of its own tables and columns fill each one.

- The choice creates temporary, connection-local views; the formulas are the same for every database and the file is never written to. Ask Veyra keeps the real names, and applies the saved row filters.
- Matches guessed from names are offered in the form but do nothing until someone saves them.
- Saving is refused when it would give wrong numbers: a missing required column, text in place of an amount, unreadable dates, a users table with repeated IDs, or tables whose user IDs never match. Dates may be ISO text or Unix seconds or milliseconds.
- Choices are stored, versioned and paused with the vocabulary. After a schema change, choices that point at removed columns are dropped from the review.
- Each table can use only, or leave out, rows holding chosen values of up to five columns. Empty cells count as a value and are kept unless left out. Leaving out a person also leaves out their events, sessions, orders and assignments; IDs that are not in the users table are unaffected. Active filters are shown on every dashboard page, and Ask Veyra applies them too.
- A saved choice is checked when it changes, not again when other notes are edited, so later data cannot block unrelated edits.
- Not covered: filters by number range or date, joining several tables into one. The activation event is chosen on Product Analytics and the control group in Experimentation Lab; both are choices for that view.
- Dates later than tomorrow are left out of dashboards with a warning, unless every date is in the future. One mistyped year would otherwise become "today".

## Current behavior

`ActivityMetricService` declares canonical required fields in `ACTIVITY_DEFINITIONS` and checks them before calculation. Retention directly requires users.user_id/signup_date and events.user_id/event_timestamp. Funnels require the canonical events table and an explicitly supplied step list/window. Experimentation requires experiments, experiment_assignments and events, with an optional compatible sessions table. Growth and prediction also use canonical product fields. These checks are safety contracts, not a semantic mapping system.

`SchemaCatalog` discovers identifiers and explicit foreign-key paths. The NL semantic planner matches lexical names (including camelCase and common abbreviations), sampled categorical values, and values on parent tables reached through declared foreign keys. Workspace vocabulary persists names; metric definitions persist meanings, without an approval step. The registry stores a globally selected database, not user/workspace-scoped metadata. The Settings page uploads/selects databases; Schema Explorer displays structure and edits vocabulary. Neither approves business definitions.

## Proposed minimal implementation

1. Store metadata separately from uploaded SQLite data, keyed by a database identity and schema fingerprint. A schema fingerprint alone must not cause mappings to be shared between unrelated databases.
2. Maintain immutable mapping versions with draft/approved state and a content hash. Approval must be an explicit action, not a default. Changed source schemas invalidate approval. Results include the approved mapping version/hash, resolved parameters and data snapshot identity; a mapping version alone cannot reproduce results from a mutable database.
3. Restrict initial mapping expressions to validated identifier references and allowlisted transforms; do not accept arbitrary user-provided SQL expressions. Define source grain, unique entity keys, foreign keys, duplicate handling, null policies, timestamp representation/timezone and observation watermark.
4. Support independently optional users, events, sessions and revenue sources. Map event identifiers/user/timestamp/type; normalized event catalogs require explicit validated joins. Sessions need explicit start/end units and user relation. Revenue needs amount scale, currency, refunds and recognition definition; do not silently combine currencies.
5. Activation needs a chosen qualifying event or rule and eligibility/window definition. Retention needs an anchor, qualifying activity, exact-day versus rolling definition and maturity cutoff. Conversion needs ordered/unordered steps, denominator, entry selection, timestamp tie handling and observation window. An unresolved concept stays unavailable rather than borrowing another database's definition.
6. Produce validated read-only canonical projections for compatible existing services, so their tested calculations can be reused. Check collision handling and never overwrite source tables. Mapped experimentation additionally requires experiment/assignment keys, variants, assignment time and explicit event/session relations; user/event mappings alone are insufficient.
7. UI: show source fields and relationships, missing requirements, proposed definitions and sample validation summaries without copying raw sensitive values into telemetry. Allow editing, explicit review/approval, version history and invalidation warnings. Do not call a draft compatible or enable a metric until all its requirements pass.

## Acceptance tests before activation

- Canonical versus mapped workflow parity on a development-only renamed fixture (never the frozen evaluation schemas).
- Missing/ambiguous fields, unsupported transforms, stale fingerprints, duplicate IDs, invalid timestamp representations, unapproved edits and currency conflicts fail closed.
- Retention denominators and funnel ordering/maturity are preserved exactly.
- Experiment assignments preserve one-user-one-variant grain and follow-up boundaries.
- Switching databases cannot reuse approval accidentally; source databases are never mutated.
- Approval persistence/reload and response provenance are tested end to end.

This is a local-workspace feature until authentication and tenant-scoped state are implemented. An approval button is a local analyst confirmation, not an authenticated governance or audit system.
