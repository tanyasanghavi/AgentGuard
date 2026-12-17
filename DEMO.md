# Two-minute demonstration

## Before recording

- Run the 25 offline tests and make sure they pass on your machine.
- Start a fresh server with `python main.py --serve --orders 1000 --exceptions-per-control 3 --output output_demo` (use a new folder name if needed).
- Open http://127.0.0.1:8765. Confirm the baseline shows 1,000 orders and 24 control-level exception records for seed 42.
- If demonstrating Claude, load the key and model in the terminal before starting the server, and request one analysis on the baseline run. Confirm it says Claude API and validated; if not, show the clearly labeled offline mode instead. Do not record credentials, private files or billing pages.

## Walkthrough

| Time | Show | Explain |
| --- | --- | --- |
| 0:00–0:20 | Overview | Synthetic brokerage controls, exceptions and source quality |
| 0:20–0:45 | Control testing and one C01 evidence record | SQL detects an exception; source timestamps and authorization evidence explain why |
| 0:45–1:10 | AI agent | Claude retrieves the same evidence; Python checks structured claims and IDs; prose stays tentative |
| 1:10–1:30 | Investigations | Record a review rationale and inspect the persistent review history |
| 1:30–1:50 | Monitoring | Inject a 100-order synthetic batch, see another run and new signals without spending API credits |
| 1:50–2:00 | Workpapers | Export evidence, SQL results and review documentation |

## Questions to practice

- Why separate deterministic testing from an AI-generated hypothesis?
- What makes a partial fill different from a duplicate source fill?
- Why are exception counts not the same as unique incidents?
- What happens when source checks fail?
- What does the numeric validator verify, and what does it not verify?
- How would you scale a full-population batch audit to larger production data?
- What limitations would need to be addressed before using this for real assurance?

Use your own explanation. Be transparent about AI-assisted implementation and which portions you personally tested, understand and modified. Do not claim production or real-world accuracy, deployment, or Databricks experience on the strength of this project alone.
