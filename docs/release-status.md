# Release status

This is a runnable local product-intelligence prototype, not a completed implementation of every item in the original master outline.

The [local-preview guide](local-preview-guide.md) covers the user-facing onboarding pass: schema-derived starter questions, import/privacy guidance, view recovery, clearer technical-validation labels, empty/partial results and offline SQL inspection. This is a local preview, not a public deployment certification. Browser tests open every page at desktop and phone width, check accessibility rules, and run the import, ask, save and replace workflow on each push.

## Implemented

- Natural-language SQLite querying, schema/value discovery, explicit FK joins, safety validation and bounded model correction
- [Everyday questions](asking-questions.md): shares, averages per person, comparisons, growth, medians, exclusions, latest rows, and who did or did not do something
- [CSV and Excel import](importing-files.md), and replacing a database without losing its setup
- Saved questions as a live dashboard, and recent questions in the browser
- Dashboard tables, columns and row filters chosen per database, applied to questions as well
- A chosen activation event and experiment control group
- Database upload/selection and schema explorer
- Explicit in-app multi-source SQLite snapshots with source provenance; not live federation or automatic metric mappings
- Engagement, exact-day signup retention, ordered conversion funnels
- Conversion experimentation, assignment diagnostics, relative/absolute effects, z-tests, Welch session guardrails and planning calculator
- Composition-aware conversion investigations
- Growth/revenue and acquisition summaries
- Logistic regression and random forest churn holdout evaluation; standardized K-means engagement clusters
- 58 reference-query benchmark cases with optional direct/schema-aware model baselines
- CSV result export, local launch/stop scripts and backend regression suite

## Remaining against the original outline

- Live connections such as PostgreSQL. Questions are written, checked and dated in SQLite's own terms, so another engine needs its own compiler and validator, not only a driver. Export to CSV or SQLite until then
- Subscription/product-category mappings and custom churn definitions beyond the implemented inactivity contract
- Free-text experimentation routing; investigation metrics beyond conversion, revenue and active users
- Benchmark coverage of advanced analytical questions, separate syntax/memory instrumentation and persisted evaluation history
- Sequential inference, multi-arm experiments, multiple-testing correction and configurable continuous guardrails
- Temporal model validation across multiple cutoffs and prediction serving
- Individual user accounts and permissions, needed before anyone outside one trusted workspace uses it

Observed model metrics use synthetic data and a fixed historical user split. They do not establish real-world predictive quality. Optional LLM benchmark results are absent until run against an available local model. Analytics modules require compatible product tables and do not infer semantic mappings from arbitrary schemas.
