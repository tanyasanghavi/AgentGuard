# AgentGuard v3 | Brokerage control assurance

A standalone educational internal-audit application. AgentGuard tests fictional brokerage controls over synthetic records, produces source-linked evidence and workpapers, and optionally asks Claude to draft reviewable hypotheses. No trading capability, no actual brokerage/customer data, no affiliation with Robinhood.

## Quick start (Windows PowerShell)

Extract this ZIP to a **new folder**. Open the folder containing `main.py` in VS Code. Python 3.10+ is required; Python 3.13 was used for automated testing. There are no third-party Python or JavaScript dependencies.

```powershell
python -m unittest discover -s tests -v
python main.py --serve --orders 1000 --exceptions-per-control 3 --output output_v3
```

Open **http://127.0.0.1:8765** in your browser. Keep the terminal running. To stop the server, press Ctrl+C. To resume later, run `python main.py --serve --output output_v3`. If port 8765 is in use, add `--port 8766` and use that port in the browser. The output directory persists between sessions; choose a fresh directory for a fresh simulation. Do not point v3 at your old v1/v2 output folders: the schema has changed.

### Demonstration

1. **Overview:** inspect scope, counts, severity and risk signals.
2. **Control testing:** inspect population and test SQL; select a control to filter evidence.
3. **Investigations:** select an evidence ID, inspect source facts, choose a review status and enter a reviewer name and rationale. The review history persists in `review.sqlite`. Reviews are run-specific; select historical runs to revisit old decisions. Repeated exceptions in later runs start pending; no cross-run automatic sign-off.
4. **AI agent:** optional Claude analysis; see below.
5. **Monitoring:** inject 100 synthetic orders with eight control-level exception records (including one overlap). Watch the new audit run, historical trend and new signals. Automatic mode runs one batch every 20 seconds up to 10 batches, while the local server runs; stop it at any time. No background API spending. The demo caps source size at 100,000 orders; each batch reruns the full population rather than an incremental stream.
6. **Workpapers:** export report, draft, review history and workpaper; see source quality and synthetic validation.

### Optional real Claude API

In the same PowerShell terminal **before launching the server**, set the model you previously verified and load the key securely. Never paste the key into code, chat, screenshots or GitHub.

```powershell
$env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Claude API key' -AsSecureString)).Password.Trim()
$env:CLAUDE_MODEL = 'claude-sonnet-5-5'
python main.py --serve --orders 1000 --exceptions-per-control 3 --output output_v3
```

If the server is already running, stop it with Ctrl+C first. Navigate to **AI agent**, click **Run Claude on this audit** once, and wait for the status to update. This consumes API credits. You can also start a fresh CLI run with `python main.py --live-claude --orders 1000 --exceptions-per-control 3 --output output_live_v3`. Offline mode is the default; API failures are clearly labeled, never reported as live. No credentials are included in this package. The live HTTP integration uses the Anthropic Messages endpoint and was tested with a mock transport, not with a real API key in this environment. Availability and billing depend on your account.

### Static report only

`python main.py --orders 1000 --exceptions-per-control 3 --output output_static_v3` produces `dashboard.html`, `audit_report.json`, `exceptions.csv`, `workpaper.md`, `draft_findings.json`, `evaluation.json`, `ground_truth.json`, `sql/` and a database. Opening the HTML directly supports navigation, filters and exports but not saved reviews, monitoring or API calls. Use the server for those features.

## Control design

| ID | Test | Population unit |
|---|---|---|
| C01 | Authorization valid at execution | Executed orders |
| C02 | Recomputed projected position/sector exposure | Executed orders |
| C03 | Repeated source fill identifier (legitimate partial fills permitted) | Executed orders |
| C04 | Filled quantity vs. raw recorded executions | Filled orders |
| C05 | Rejected order has execution records | Rejected orders |
| C06 | At least eight orders within ten minutes, one earliest qualifying window per account | Accounts |
| C07 | Projected buy exceeds pre-trade cash | Executed orders |

Synthetic positions are pre-trade holdings valued at integer cents, with a separate cash row. C02 calculates projected buy exposure from quantity, price and holdings rather than trusting provided exposure fields. C07 is a cash-only buying-power simulation. C03 duplicates may also trigger C04, by design; do not call total exception records unique orders or incidents. C06 is an investigative triage indicator, not an AML determination. Time comparisons require second-precision canonical UTC (+00:00) and reject invalid calendar timestamps. Quality failure blocks all control SQL, evaluation and AI calls. Source reads are query-only; explicit closing and transaction contexts release SQLite files. Indexed execution/order/account lookups support the demo. Source SHA-256 and read-only snapshots assume no external database writers; the server serializes its own writes and audits.

## AI and review architecture

The agent may only list controls, retrieve evidence and submit draft findings. It cannot execute SQL or change the source. Python checks complete control coverage, retrieved evidence IDs, counts and numeric claims against structured evidence facts. The agent's free-text hypotheses and recommendations are **not** verified by this mechanism. Token usage and tool activity are shown for live or mock runs. Human review remains required. The review ledger records decisions, reviewer-supplied name, rationale, timestamp and chained hashes. It is a local demonstration, not an authenticated workflow, externally anchored ledger or production security system. The server binds only to loopback; do not expose it publicly.

## Testing and limitations

`python -W error::ResourceWarning -m unittest discover -s tests -v` runs the 25 tests. On this Linux/Python 3.13 environment all passed; Windows was not directly tested. A 10,000-order run (seed 42, 12 injections per type) detected 96 seeded control-level records with no false positives or missed records; the 1,000-order example detected 24. These are tests against the same synthetic generator, not real-world accuracy or independent assurance. HTTP endpoints for saved review and batch insertion were exercised using Python; static HTML navigation and evidence drawers were smoke-tested in Chromium. Browser policy prevented direct localhost navigation in the build environment, so full browser-to-server interaction must be verified on the user's machine.

This package is a complete replacement based on the earlier uploaded project and the later engine source pasted in chat, not a byte-for-byte patch of the newer local project (its complete code was unavailable). It does not migrate prior run data or reviews. No SmplAnalysis, Superset or Databricks integration. No real holdings reconciliation, sell-side trades, market feed, broker integration or regulatory compliance claims. Source-level checks cannot prove completeness or source-system reliability. The included demo is useful for explaining design tradeoffs, not for actual internal audit assurance.
