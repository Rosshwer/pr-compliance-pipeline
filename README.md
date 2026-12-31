# PR Compliance Pipeline

Audits merged pull requests from any GitHub repository (`owner/repo`) to check whether each PR passed **code review** and **automated check** controls before merging. Outputs an interactive dashboard, a shareable Markdown summary, a PNG overview chart, and CSV/Parquet datasets.

## How It Works

Each run executes three stages in order (plus an optional dashboard launch):

1. **Extract (`src/extract.py`)** — Fetches merged PRs, reviews, GitHub Actions check runs, and commit statuses from the GitHub REST API for the chosen UTC date range (1–30 days max). Saves one cached JSON bundle per PR plus a `manifest.json` run log under `data/raw/{owner}__{repo}/`. Re-runs skip PRs that are already cached unless `--refresh` is used.
2. **Transform (`src/transform.py`)** — Evaluates compliance rules offline against the cached PR files and writes `data/processed/pr_compliance.json`.
3. **Report (`src/report.py`)** — Reads the processed JSON and overwrites:
   - `data/processed/pr_compliance.csv` and `data/processed/pr_compliance.parquet`
   - `reports/compliance_chart.png`
   - `reports/summary.md`
4. **Dashboard (`src/app.py`)** — Launches a local Streamlit app reading the latest `data/processed/` dataset and matching `manifest.json` (inferred from the PR URLs).

> **Important:** `data/raw/` stores cached files per repository (`{owner}__{repo}/`), while `data/processed/` and `reports/` always reflect the **most recent run**. Running a new repository or date window overwrites the previous exports, chart, `summary.md`, and dashboard view. Raw PR files from earlier runs remain cached so you can regenerate any previous report offline with zero API calls.

## One-Time Setup

### 1. Install Python and dependencies

```powershell
# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS/Linux, activate with `source .venv/bin/activate` before running `pip install`.

### 2. Add a GitHub Token

Copy `.env.example` to `.env` in the project root and set a GitHub personal access token (`Contents` / `Pull requests` read access — `Public repositories (read-only)` for public repos, or the appropriate org read scope for private repos):

```text
GITHUB_TOKEN=your_github_token_here
```

Never commit `.env` to Git.

## Quick Start (Recommended for Day-to-Day Use)

### Option A: Press Play in VS Code

1. Open this folder in VS Code.
2. Open **Run and Debug** from the left sidebar (or press `Ctrl+Shift+D`).
3. Select **`PR Pipeline (Interactive)`** from the dropdown at the top.
4. Click the green **Play** button (or press `F5`).
5. Follow the terminal prompts:
   - **Repository:** enter `owner/repo` (required; blank or invalid input re-prompts).
   - **Run mode:** choose `[1]` **Pull from GitHub + Analyze**, or `[2]` **Offline only** using cached raw PR files.
   - **Date window:** choose an inclusive UTC range (**1–30 days max**). Pulls over 7 days display a rate-limit reminder and ask for confirmation; offline mode defaults to the saved `manifest.json` window.
   - **Launch dashboard:** press `Enter` (or `y`) when finished to open `http://localhost:8501`.

Other VS Code presets in `.vscode/launch.json`:

- **`PR Pipeline (Quick Pick -> Dashboard)`** — prompts for `owner/repo` and lookback window (`1`, `7`, `14`, or `30` days), runs automatically, and opens the dashboard.
- **`PR Pipeline (Offline Only -> Dashboard)`** — skips GitHub API calls, rebuilds outputs from cached files for the selected repo, and opens the dashboard.
- **`Launch Dashboard Only`** — opens the dashboard directly using the last generated dataset.

### Option B: Run from the Terminal

```powershell
python main.py
```

## Viewing & Using the Outputs

### Shareable Files

After a run finishes, share or archive these generated files:

- **`reports/summary.md`** — Executive overview with compliance rates, risk signals, top non-compliant authors, a full non-compliant PR table with links, and methodology notes.
- **`reports/compliance_chart.png`** — Visual summary auto-bucketed in UTC (6-hour buckets up to 3 days, daily up to 21 days, Monday-aligned weekly above 21 days).
- **`data/processed/pr_compliance.csv`** — Spreadsheet-friendly export (one row per merged PR).
- **`data/processed/pr_compliance.parquet`** — Typed export used by the dashboard.

### Interactive Dashboard

To reopen the dashboard later without re-running the pipeline:

```powershell
python -m streamlit run src/app.py
```

If raw files live outside `data/raw`, pass the custom root folder after `--`:

```powershell
python -m streamlit run src/app.py -- --raw-root path/to/raw
```

Key controls inside the dashboard (open at `http://localhost:8501`):

- **Compliance Strictness Toggle** (sidebar) — Switch live between:
  - **Strict** *(default)*: Requires at least 1 pre-merge human approval on the final commit, zero unresolved human change requests, and all automated checks passing.
  - **Allow Self-Merge**: Also passes PRs merged by their own author without an external human approval (unresolved change requests and failing checks still fail).
  - **Allow Self-Merge + Bot Reviews**: Additionally counts formal pre-merge bot `APPROVED` verdicts on the final commit. Unresolved human change requests and failing checks still fail, and bot change requests do not retroactively fail PRs that passed `Strict`.
  - Switching policies updates KPIs, charts, risk signals, author rankings, the PR table, and the downloadable CSV without modifying saved files.
- **Quick-range presets (UTC)** — `1D`, `7D`, `14D`, `30D`, `All`, and `Custom`, scoped automatically to the loaded dataset.
- **Filters & gap warnings** — Flags calendar days with zero merged PRs, and filters by date range, compliance status, bot-authored PRs, author (missing/deleted accounts appear as `(deleted)`), and search text (PR #, title, author, or failure reason).
- **CSV export** — Downloads the currently filtered view as `pr_compliance_filtered.csv`.

## Scripted / Automation CLI Usage

For scheduled jobs or CI pipelines, pass explicit flags (`--repo` is required in non-interactive mode):

```powershell
# Pull the last 7 UTC days and generate all outputs
python main.py --repo owner/repo --days 7 --no-prompt

# Pull an explicit inclusive UTC date window (max 30 days)
python main.py --repo owner/repo --start YYYY-MM-DD --end YYYY-MM-DD --no-prompt

# Rebuild outputs offline from cached raw PR files (0 API calls)
python main.py --repo owner/repo --skip-extract --no-prompt

# Run a small smoke test capped at 5 PRs using isolated folders
python main.py --repo owner/repo --days 7 --limit 5 --no-prompt `
  --raw-dir tmp_raw --data-dir tmp_proc --report-dir tmp_rep
```

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--repo` | Required (non-interactive) | Target GitHub repository in `owner/repo` format |
| `--days` | `7` | Inclusive UTC lookback window (`1`–`30` days) |
| `--start`, `--end` | Today (UTC) | Explicit `YYYY-MM-DD` merge dates (overrides `--days`, max 30-day span) |
| `--raw-dir` | `data/raw` | Root folder for raw PR JSON files and `manifest.json` |
| `--data-dir` | `data/processed` | Folder for processed JSON, CSV, and Parquet exports |
| `--report-dir` | `reports` | Folder for `compliance_chart.png` and `summary.md` |
| `--chunk-days` | `5` | GitHub Search API window size in days |
| `--limit` | None | Optional cap on PRs fetched (useful for smoke tests) |
| `--refresh` | Off | Re-download PRs even if already cached locally |
| `--skip-extract` | Off | Reuse cached raw PR files (uses `manifest.json` window when it matches `--repo` and no dates are passed) |
| `--skip-transform` | Off | Reuse existing `pr_compliance.json` |
| `--skip-report` | Off | Skip CSV/Parquet exports, chart, and `summary.md` |
| `--no-prompt` | Off | Disable interactive setup and dashboard launch prompts |
| `--launch-dashboard` | Off | Open the Streamlit dashboard automatically after completion |

Individual stages can also be executed directly:

```powershell
python -m src.extract --repo owner/repo --days 2 --limit 5
python -m src.transform --repo owner/repo --start YYYY-MM-DD --end YYYY-MM-DD
python -m src.report
```

## Compliance Rules & Known Limitations

- **Pre-merge review cutoff:** Reviews submitted after `merged_at` and unsubmitted `PENDING` drafts are ignored. Plain `COMMENTED` notes do not overwrite earlier verdicts; `DISMISSED` clears an earlier verdict without adding approval.
- **Automated checks:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`), and duplicate named commit statuses keep the newest entry. Both `success` and `skipped` conclusions pass; `neutral`, `cancelled`, incomplete runs, and PRs with zero checks configured fail.
- **Conservative check scope:** Reading branch-protection required-check rules via the GitHub API typically requires admin access. Without it, all reported check runs and external commit statuses on the head commit are evaluated rather than only required checks—so some check-only failures may reflect non-blocking jobs.
- **Check timing:** Unlike reviews, automated checks are evaluated from the latest snapshot retrieved at extract time (not filtered to `completed_at <= merged_at`).
- **Cross-API labels:** Check runs and commit statuses are deduplicated separately within each endpoint, so tools that report the same job to both endpoints can appear twice in `failed_checks` without changing the pass/fail verdict.
- **API limits:** Extraction caps each run at 30 inclusive UTC days, splits search windows that hit GitHub's 1,000-result cap, and retries transient/rate-limit errors automatically.

## Troubleshooting

- **Missing or invalid token:** Verify `.env` exists in the project root with a valid `GITHUB_TOKEN`.
- **No PRs found / empty report error:** If a quiet window has zero merged PRs, `src/report.py` stops instead of generating blank charts. Pick a wider date window (up to 30 days) or a more active repository.
- **Missing bot-review columns warning in dashboard:** If loading an older processed file, run `python main.py --repo owner/repo --skip-extract --no-prompt` once offline to add them.
- **Running tests:** Run the offline unit test suite (`111` tests) with:

  ```powershell
  python -m pytest -q
  ```

## Project Structure

```text
pr-compliance-pipeline/
├── .vscode/launch.json       # VS Code Run & Debug presets
├── docs/design.md            # Technical architecture and edge-case rules
├── explore.py                # One-shot API diagnostic script
├── main.py                   # Interactive CLI & full pipeline runner
├── reports/                  # Latest generated compliance_chart.png and summary.md
├── src/
│   ├── app.py                # Streamlit interactive dashboard
│   ├── extract.py            # GitHub API extractor (1-30 day guardrail)
│   ├── report.py             # CSV/Parquet exports, chart, and summary.md
│   ├── transform.py          # Review & check rules (+ bot review tracking)
│   └── utils.py              # Shared defaults, repo/path helpers, logging, atomic JSON
├── tests/                    # Offline pytest unit test suite
├── data/
│   ├── raw/                  # Cached PR JSON bundles & manifest.json (per repo)
│   └── processed/            # Latest pr_compliance.{json,csv,parquet}
└── requirements.txt
```