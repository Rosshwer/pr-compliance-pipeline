# PR Compliance Pipeline

Audits merged pull requests from any GitHub repository (`owner/repo`) to verify whether each PR satisfied **code review** and **automated check** rules before merging.

## Current Audit Snapshot

- **Repository:** `home-assistant/core`
- **Window:** `2026-12-07` to `2026-12-13` UTC (**607** merged PRs)
- **Strict baseline (default):** **540 / 607 (89.0%)** — Code Review `589 / 607 (97.0%)`, Automated Checks `556 / 607 (91.6%)`, Failed Both `2 / 607 (0.3%)`
- **Merge speed:** Median **7.38 hrs** (average **140.7 hrs**)
- **Reports:** See [`reports/summary.md`](reports/summary.md) and [`reports/compliance_chart.png`](reports/compliance_chart.png)
- **Architecture & edge-case rules:** See [`docs/design.md`](docs/design.md)

### Strictness Toggle Comparison (Dashboard)

| Policy | Overall Compliant | Code Review | Automated Checks | Failed Both | Change vs Strict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Strict** | 540 / 607 (89.0%) | 589 / 607 (97.0%) | 556 / 607 (91.6%) | 2 / 607 (0.3%) | Baseline |
| **Allow Self-Merge** | 550 / 607 (90.6%) | 600 / 607 (98.8%) | 556 / 607 (91.6%) | 1 / 607 (0.2%) | +10 compliant, +11 review |
| **Allow Self-Merge + Bot Reviews** | 550 / 607 (90.6%) | 600 / 607 (98.8%) | 556 / 607 (91.6%) | 1 / 607 (0.2%) | +10 compliant, +11 review (0 bot overrides) |

In this window, bots submitted only `COMMENTED` or `DISMISSED` reviews (zero formal `APPROVED` or `CHANGES_REQUESTED` verdicts): `copilot-pull-request-reviewer[bot]` (1,379 `COMMENTED`), `github-actions[bot]` (15 `COMMENTED`), `chatgpt-codex-connector[bot]` (6 `COMMENTED`), and `home-assistant[bot]` (6 `DISMISSED`). Formal pre-merge bot approvals on `head_sha` are automatically counted when auditing repos or windows that use them.

## Setup

1. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Create a `.env` file in the project root (matching `.env.example`) with a GitHub personal access token:

   ```text
   GITHUB_TOKEN=your_github_token_here
   ```

## Running the Pipeline

### Interactive Setup (Recommended)

Run `main.py` with no flags in an interactive terminal:

```powershell
python main.py
```

The setup prompt walks you through:

1. **Repository** (`owner/repo`, required — no default; re-prompts if blank or invalid)
2. **Run mode** (`[1]` Pull from GitHub + Analyze, or `[2]` Offline only using cached raw PR files)
3. **Date window** (inclusive UTC, **1–30 days max**; shows a generic API quota reminder and asks confirmation for pulls over 7 days, or defaults to the saved `manifest.json` window in offline mode)
4. **Dashboard launch** (prompts to open the Streamlit app when finished)

### Non-Interactive CLI Flags

Pass explicit flags for scripted or CI runs (`--repo` is required):

```powershell
# Pull the last 7 days (default) and generate all outputs
python main.py --repo owner/repo --days 7

# Explicit inclusive UTC date range (max 30 days)
python main.py --repo owner/repo --start 2026-12-07 --end 2026-12-13 --no-prompt

# Offline re-run using cached PRs and the saved manifest.json window (0 API calls)
python main.py --repo owner/repo --skip-extract --no-prompt

# Run and immediately open the Streamlit dashboard
python main.py --repo owner/repo --skip-extract --no-prompt --launch-dashboard
```

Key flags:

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--repo` | Required (non-interactive) | Target GitHub repository in `owner/repo` format (no spaces, backslashes, or `.`/`..` segments) |
| `--days` | `7` | Inclusive UTC lookback window (`1`–`30` days) |
| `--start`, `--end` | Today (UTC) | Explicit `YYYY-MM-DD` merge dates (overrides `--days`, max 30-day span) |
| `--raw-dir` | `data/raw` | Root folder for raw PR JSON files and `manifest.json` |
| `--data-dir` | `data/processed` | Folder for processed JSON, CSV, and Parquet exports |
| `--report-dir` | `reports` | Folder for `compliance_chart.png` and `summary.md` |
| `--chunk-days` | `5` | GitHub Search API window size in days |
| `--limit` | None | Optional cap on PRs fetched (useful for smoke tests) |
| `--refresh` | Off | Re-download PRs even if already cached locally |
| `--skip-extract` | Off | Reuse cached raw PR files (defaults to `manifest.json` window when it matches `--repo` and no dates are passed; omits mismatched manifest stats from reports) |
| `--skip-transform` | Off | Reuse existing `pr_compliance.json` |
| `--skip-report` | Off | Skip CSV/Parquet exports, chart, and `summary.md` |
| `--no-prompt` | Off | Disable interactive setup and dashboard launch prompts |
| `--launch-dashboard` | Off | Start the Streamlit dashboard automatically after completion |

Individual stages can also be run directly:

```powershell
python -m src.extract --repo owner/repo --days 2 --limit 5
python -m src.transform --start 2026-12-07 --end 2026-12-13  # auto-detects when one repo is cached under data/raw
python -m src.report                                          # auto-detects manifest.json from PR URLs under --raw-root
```

## Interactive Dashboard

Launch the Streamlit dashboard anytime after running the pipeline:

```powershell
python -m streamlit run src/app.py
```

If raw files live outside `data/raw`, pass the custom folder after `--` (`main.py --launch-dashboard` forwards this automatically):

```powershell
python -m streamlit run src/app.py -- --raw-root path/to/raw
```

Open `http://localhost:8501` in your browser. Features include:

- **Compliance strictness toggle** (sidebar): Switch live between **Strict** (default), **Allow Self-Merge**, and **Allow Self-Merge + Bot Reviews**. KPIs, charts, risk signals, top non-compliant authors, the PR table, and the CSV export recalculate instantly with a banner showing exact override counts vs `Strict`.
  - If an older processed file lacks bot-review tracking columns (`bot_approver_count`, `bot_approved_on_older_commit`), run `python main.py --repo owner/repo --skip-extract --no-prompt` once offline to populate them with zero API calls.
- **Quick-range presets (UTC):** `1D`, `7D`, `14D`, `30D`, `All`, and `Custom` segmented controls scoped automatically to the loaded dataset's date span.
- **Gap warnings & filters:** Flags calendar days inside the selected range with zero merged PRs, and filters by date range, compliance status, bot-authored PRs, author (grouping missing/deleted logins as `(deleted)`), and text search (PR #, title, author, or failure reason).
- **Charts & export:** Auto-bucketed compliance-over-time chart (6-hour UTC buckets up to 3 days, daily up to 21 days, Monday-aligned weekly above 21 days), control pass/fail breakdown, risk signal metrics, top 10 authors table, clickable PR links, and filtered CSV download (`pr_compliance_filtered.csv`).

## VS Code Launch Configurations

Open **Run and Debug** (`Ctrl+Shift+D`) to run any preset defined in `.vscode/launch.json`:

- **PR Pipeline (Interactive)** — launches `main.py` with interactive terminal prompts
- **PR Pipeline (Quick Pick -> Dashboard)** — prompts for `owner/repo` and lookback window (`1`, `7`, `14`, or `30` days), then opens the dashboard
- **PR Pipeline (Offline Only -> Dashboard)** — skips extraction, reuses cached files, and opens the dashboard
- **Launch Dashboard Only** — starts `streamlit run src/app.py` directly

## Testing

Run the full offline test suite (`111` unit tests across extraction, transformation, reporting, dashboard helpers, and CLI orchestration):

```powershell
python -m pytest -q
```

In VS Code, use the **Testing** beaker icon or `python -m pytest` rather than the editor's top-right Run Python File button so imports resolve from the project root.

## Compliance Rules & Limitations

- **Strict baseline (default):** Requires at least 1 pre-merge human `APPROVED` review on the final commit (`head_sha`), zero unresolved human `CHANGES_REQUESTED`, and all automated checks passing.
- **Relaxed dashboard policies:** **Allow Self-Merge** also passes PRs merged by their author (`merged_by == author`) without another human approval. **Allow Self-Merge + Bot Reviews** additionally counts pre-merge bot `APPROVED` reviews on `head_sha`. Unresolved human change requests and failing checks still fail across all modes, and bot `CHANGES_REQUESTED` does not retroactively fail PRs that already passed `Strict`.
- **Pre-merge review cutoff:** Reviews submitted after `merged_at` and unsubmitted `PENDING` drafts are ignored. Plain `COMMENTED` reviews do not overwrite decisive verdicts; `DISMISSED` clears an earlier verdict without adding approval.
- **Automated checks:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`), and duplicate named commit statuses keep the newest entry. Both `success` and `skipped` conclusions pass; `no_checks_configured` fails.
- **Conservative check scope:** Branch-protection required-check rules typically require admin access to read via the GitHub API, so every reported check run and external commit status is evaluated rather than only required checks. Some check-only failures may therefore reflect non-blocking jobs.
- **Caching & API safety:** `src/extract.py` caps windows at 30 inclusive UTC days, saves one raw JSON per PR, skips already-cached PRs on re-runs, splits search windows meeting or exceeding GitHub's 1,000-result cap, and retries transient failures with rate-limit backoff.

## Project Structure

```text
pr-compliance-pipeline/
├── .vscode/launch.json       # VS Code Run & Debug configurations
├── docs/design.md            # Architecture and edge-case rules
├── main.py                   # Interactive CLI & full pipeline runner
├── reports/                  # compliance_chart.png and summary.md
├── src/
│   ├── app.py                # Streamlit interactive dashboard
│   ├── extract.py            # GitHub API extractor (1-30 day guardrail)
│   ├── report.py             # CSV/Parquet exports, chart, and summary.md
│   ├── transform.py          # Review & check rules (+ bot review tracking)
│   └── utils.py              # Shared defaults, repo/path helpers, logging, token loader, atomic JSON
├── tests/
│   ├── test_app.py
│   ├── test_extract.py
│   ├── test_main.py
│   ├── test_report.py
│   └── test_transform.py
├── data/
│   ├── raw/                  # Cached PR JSON bundles & manifest.json
│   └── processed/            # pr_compliance.{json,csv,parquet}
└── requirements.txt
```