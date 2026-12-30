# Query benchmark

The fifty reference cases live in `backend/app/metrics/evaluation.py` and run through POST `/api/evaluation`. The Evaluation screen presents the measured per-case results. Optional model baselines use `?include_models=true` and require the configured Ollama model.

Results depend on the active database. The demo run during release verification achieved 50/50 for the current querying suite after correcting a country/count tokenization bug. This is not a claim of general natural-language accuracy. Advanced retention, experiment and cohort correctness is currently verified by dedicated tests, not represented in this benchmark score.

No direct-LLM or schema-aware score is published when the model is unavailable. No model-score comparison can be concluded from a VEYRA-only run.

## Natural-language benchmark

300 annotated questions over a fixed synthetic commerce dataset, scored through the real `POST /api/query` endpoint. Expected results come from hand-written SQL that never touches Veyra.

| Path | What it holds |
| --- | --- |
| `ground_truth/build_fixture.py` | The dataset, from a fixed seed. Its hash is checked before every run. |
| `ground_truth/contracts.json` | The authoritative metric, dimension and segment definitions |
| `ground_truth/cases_a.py`, `cases_b.py`, `sqlkit.py` | Questions and their reference SQL |
| `ground_truth/build_cases.py` | Writes the annotated cases; `--check` proves the committed files match |
| `nl_queries/*.jsonl` | 180 development, 60 validation and 60 test cases |
| `run_benchmark.py` | The harness and its deterministic scoring |
| `results/` | Runs before and after the improvements |

```bash
python benchmarks/run_benchmark.py --split development --show
```

Use `--backend path/to/other/checkout/backend` to score another version under the same conditions. Read failures only on the development split. The test split is for final measurement: its failures are written to the output file but never printed.
