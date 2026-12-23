# PR Compliance Pipeline

Audits merged pull requests from a GitHub repository (`home-assistant/core` by default) to verify whether each PR satisfied **code review** and **automated check** rules before merging.

## Current Audit Snapshot

* **Repository:** `home-assistant/core`
* **Window:** `2026-12-07` to `2026-12-13` UTC (**607** merged PRs)
* **Overall compliance:** **540 / 607 (89.0%)** — Code Review `589 / 607 (97.0%)`, Automated Checks `556 / 607 (91.6%)`
* **Reports:** See [`reports/summary.md`](reports/summary.md) and [`reports/compliance_chart.png`](reports/compliance_chart.png)
* **Architecture & edge-case rules:** See [`docs/design.md`](docs/design.md)

## Setup

1. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt