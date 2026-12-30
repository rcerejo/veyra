# Veyra

Veyra is a local product analytics workspace. It combines natural-language questions over SQLite, CSV and Excel files with dashboards for activation, retention, and funnels, plus tools for analyzing experiments and investigating metric changes. Setup creates a synthetic demo database. The core workflows run without a cloud account or API key.

## Try the demo

Install **Python 3.12** and **Node.js 24 LTS**, then run these commands from the repository root.

**Windows**

```powershell
py -3.12 scripts/setup.py
.\.venv\Scripts\python.exe scripts/run.py
```

**macOS or Linux**

```bash
python3.12 scripts/setup.py
.venv/bin/python scripts/run.py
```

Open [the local workspace](http://127.0.0.1:5173/). In **Ask Veyra**, try “What percentage of users purchased?” or “revenue growth month over month”, and see how each question was read. Save the ones you want to keep on **Saved**. Open **Experimentation Lab** to compare treatment and control, then use **Investigations** to compare March 1–7 with March 8–14, 2026. Press Ctrl+C to stop both servers.

## How it works

- **React and TypeScript** provide the browser workspace. **FastAPI** serves analytics, experiments, and queries against SQLite.
- For supported questions, the backend builds a typed query plan from the active schema. It validates the query and runs it over a read-only connection with execution limits. Ollama is optional.
- Settings can combine [two to five SQLite databases](docs/multi-source-snapshots.md) into a static snapshot using explicit keys, with provenance for the copied tables.
- You define what your numbers mean, such as revenue as completed orders only. Answers use those [definitions](docs/semantic-contracts.md), show them, and take follow-up questions.
- On 60 [held-out questions](docs/benchmark-report.md) over a synthetic shop, 55 were right, 2 were declined and 3 were wrong without warning. Check important figures against the SQL shown.

- Settings turns CSV and Excel files into [one linked database](docs/importing-files.md), and replaces a database with a newer copy without losing your setup.

## Read more

| Guide | What it covers |
| --- | --- |
| [First session](docs/local-preview-guide.md) | Demo workflow, imports, and interpreting model-generated results |
| [Asking questions](docs/asking-questions.md) | What can be asked, how words are read, and what the AI model may do |
| [Definitions](docs/semantic-contracts.md) | What a measure means, and how a question becomes a number |
| [Benchmark](docs/benchmark-report.md) and [audit](docs/veyra-audit.md) | How accurate answers are, what was wrong, and what still is |
| [Architecture](docs/architecture.md) | Planning, schema discovery, query validation, and execution |
| [Metrics](docs/metrics.md) and [experimentation](docs/experimentation.md) | Metric definitions, treatment comparisons, and sample-size planning |
| [Development guide](docs/developing-locally.md) | Setup checks, tests, optional Ollama, troubleshooting, and research history |
| [Release status](docs/release-status.md) | Implemented features and current limitations |

The app is a single-user local preview. Product metrics require compatible tables, and investigations describe changes in observed data.
