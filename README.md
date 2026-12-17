# AgentGuard

**Evidence-first internal audit and risk monitoring for a simulated brokerage.**

AgentGuard is a standalone portfolio project exploring how SQL control testing, AI-assisted investigations and human review can work together. The audit engine tests synthetic orders, executions, authorizations and holdings against fictional policies. Claude can draft hypotheses from retrieved evidence, but the model does not decide which transactions violate controls.

![AgentGuard overview, synthetic 1,000-order run](docs/overview.png)

The included [browser snapshot](docs/index.html) can be downloaded and opened in a browser without Python or an API key. It is read-only; the full application runs locally. See [setup and operations](USAGE.md) for all commands and [demo walkthrough](DEMO.md) for a short end-to-end example.

## Results

| Measure | Offline synthetic evaluation |
| --- | ---: |
| Orders | 10,000 |
| Controls | 7 |
| Seeded control-level exception records detected | 96 / 96 |
| False positives / false negatives | 0 / 0 |
| Automated tests | 25 passed |

Configuration: seed 42, 12 injected cases per type. One duplicate can trigger two controls; records are not necessarily unique incidents. The evaluation is against generator-defined ground truth, not real-world detection accuracy. See [test output](TEST_RESULTS.txt). The live Claude path is optional and the v3 transport was tested with mock responses; real API verification is separate.

## What it does

| ID | Control | Purpose |
| --- | --- | --- |
| C01 | Agent authorization | Check permissions at execution time |
| C02 | Exposure limits | Recalculate projected exposure from synthetic holdings and prices |
| C03 | Execution uniqueness | Identify repeated source fill IDs without flagging valid partial fills |
| C04 | Order reconciliation | Compare requested and recorded execution quantities |
| C05 | Rejection enforcement | Identify executions associated with rejected orders |
| C06 | Order velocity | Flag unusual account-level order bursts for investigation |
| C07 | Cash sufficiency | Compare projected buy cost with available cash |

The six dashboard views cover risk overview, control testing, evidence investigation, AI findings, monitoring and workpapers. Monitoring appends synthetic batches and reruns controls without using the API. Review decisions are recorded in a separate local hash-chained ledger.

## Architecture

```mermaid
flowchart TD
    A[Synthetic brokerage records] --> B[Source quality gate]
    B -->|Pass| C[Read-only SQL control engine]
    B -->|Fail| X[Blocked audit]
    C --> D[Evidence and workpapers]
    D --> E[Risk dashboard]
    D --> F[Optional bounded Claude agent]
    F --> G[Python evidence and numeric claim validation]
    G --> E
    E --> H[Human review and local review ledger]
    I[Simulated transaction batches] --> A
```

**Stack:** Python 3.10+, SQLite, SQL, HTML/CSS/JavaScript, Anthropic Messages API (optional), unittest. No third-party Python dependencies or API credentials required for the offline application.

## Run locally

From the repository root (Windows PowerShell):

```powershell
python -W error::ResourceWarning -m unittest discover -s tests -v
python main.py --serve --orders 1000 --exceptions-per-control 3 --output output_demo
```

Open <http://127.0.0.1:8765> and keep the terminal running. On systems where Python is installed as `python3`, substitute that command. The first run creates a local database; subsequent runs with the same output folder resume it. Press Ctrl+C to stop the server. No API calls are made by default.

For live Claude, set `ANTHROPIC_API_KEY` and `CLAUDE_MODEL` in your terminal **before** starting the server; follow [the secure setup instructions](USAGE.md#optional-real-claude-api). The AI agent view makes a paid request only when explicitly requested. Never commit credentials or local outputs.

## Design choices and limitations

- A failed data-quality check prevents SQL control testing and AI analysis.
- Deterministic queries identify exceptions; the agent can retrieve evidence and submit draft findings, not execute SQL or modify source records. Structured numeric claims and evidence references are checked, but free-text hypotheses require human review.
- The source is read-only during audits; the synthetic generator is the only application component that appends transactions. The review ledger is locally tamper-evident, not an authenticated or externally anchored system.
- The simulation uses buy-side, cash-only policies and point-in-time holdings snapshots. No real trading, customer data, production assurance, formal regulatory conclusions or affiliation with Robinhood. Velocity alerts are triage signals, not determinations of financial crime.
- Continuous monitoring is simulated batch processing, not a live market stream. The public demo is an offline snapshot, not a hosted Python backend.

Development used AI-assisted coding; test results and limitations are documented so the implementation can be inspected and reproduced. See [full technical notes](USAGE.md).
