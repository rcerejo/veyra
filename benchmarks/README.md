# Natural-language benchmark

300 annotated questions over a fixed synthetic commerce dataset, scored through the real `POST /api/query` endpoint. Expected results come from hand-written SQL that never touches Veyra.

| Path | What it holds |
| --- | --- |
| `ground_truth/build_fixture.py` | The dataset, from a fixed seed. Its hash is checked before every run. |
| `ground_truth/contracts.json` | The authoritative metric, dimension and segment definitions |
| `ground_truth/cases_a.py`, `cases_b.py`, `sqlkit.py` | Questions and their reference SQL |
| `ground_truth/build_cases.py` | Writes the annotated cases; `--check` proves the committed files match |
| `nl_queries/*.jsonl` | 180 development, 60 validation and 60 test cases |
| `run_benchmark.py` | The harness and its deterministic scoring |
| `results/baseline`, `results/improved` | Runs before and after the improvements, each also without definitions (`words-only`) |
| `results/first-held-out-look` | The first run of the test questions, kept as it was |

```bash
python benchmarks/run_benchmark.py --split development --show
```

Use `--backend path/to/other/checkout/backend` to score another version under the same conditions. Read failures only on the development split. The test split is for final measurement: its failures are written to the output file but never printed.

Results and their limits: [benchmark report](../docs/benchmark-report.md).

The older 58-case check of the demo database lives in `backend/app/metrics/evaluation.py`; run it with `scripts/run_benchmark.py` or from the Evaluation screen. It checks known question shapes, not general accuracy.
