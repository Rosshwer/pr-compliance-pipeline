# PR Compliance Pipeline — Design Note

## 1. Purpose & Scope
- **Scope:** Audits merged pull requests from any GitHub repository in `owner/repo` format. No repository is hardcoded; `--repo` is required for non-interactive runs and prompted for during interactive `python main.py` setup.
- **Authentication:** GitHub Personal Access Token (`GITHUB_TOKEN`) loaded from the environment or a local `.env` file (`Public repositories (read-only)` for public repositories, or equivalent read permissions for private/organization repositories). Standard authenticated quotas apply (5,000 REST requests/hour; 30 Search requests/minute).
- **Outputs:** Produces a reusable raw cache per repository plus processed JSON, CSV, Parquet, a PNG overview chart, a Markdown summary (`summary.md`), and an interactive Streamlit dashboard.

---

## 2. Pipeline Architecture & Paths

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Orchestrator** | `main.py` | Runs Extract -> Transform -> Report end-to-end. Launches an interactive setup prompt when invoked with zero flags in a terminal; supports `--skip-extract`, `--skip-transform`, `--skip-report`, `--no-prompt`, and `--launch-dashboard`. Validates `owner/repo`, ignores `manifest.json` if its recorded repo mismatches, and forwards custom `--raw-dir` values via `-- --raw-root <dir>` when launching the dashboard. |
| **Extract** | `src/extract.py` | Fetches merged PR bundles (1–30 inclusive UTC day cap), caches raw JSON and `manifest.json` under `data/raw/{owner}__{repo}/` (`prs/pr_*.json`), records `prs_found` separately from `prs_targeted` when `--limit` is used, and retries transient or rate-limit errors (numeric or HTTP-date `Retry-After` and proactive low-quota sleep). |
| **Transform** | `src/transform.py` | Applies review and check compliance rules offline (plus separate bot-review tracking fields for relaxed dashboard policies), sorts `pr_*.json` numerically, resolves `raw_dir`, `repo` + `raw_root`, or single-repo auto-detection, and writes `data/processed/pr_compliance.json`. |
| **Report** | `src/report.py` | Exports `data/processed/pr_compliance.csv`, `data/processed/pr_compliance.parquet`, `reports/compliance_chart.png`, and `reports/summary.md`. Infers the repository name from PR URLs (with a neutral fallback when unavailable), auto-detects `manifest.json` under `--raw-root` when `--manifest` is omitted, and reports `prs_targeted` when it differs from `prs_found`. |
| **Dashboard** | `src/app.py` | Interactive Streamlit dashboard (`python -m streamlit run src/app.py`, or `-- --raw-root <dir>`) reading Parquet (JSON fallback) and resolving `manifest.json` from PR URLs. Provides live policy toggles (`Strict`, `Allow Self-Merge`, `Allow Self-Merge + Bot Reviews`), UTC date presets, gap warnings, filters, charts, and filtered CSV export. |
| **API Explorer** | `explore.py` | Optional one-shot diagnostic script (`python explore.py --repo owner/name`, optional `--pr` / `--out`) saving raw API payloads under `data/explore/` and probing branch-protection access with URL-encoded branch names. |
| **Shared Helpers** | `src/utils.py` | Shared default paths and filenames, repository validation (`is_valid_repo`, rejecting whitespace, backslashes, and `.`/`..` segments), slug/path builders, logging setup, and atomic JSON read/write helpers. |
| **Tests** | `tests/` | Offline `pytest` suite (`111` tests) covering extract, transform, report, dashboard helpers, and CLI orchestration without network access. |

---

## 3. Data Model (Entity Relationship Diagram)

```mermaid
erDiagram
    PULL_REQUEST ||--o{ REVIEW : "pull_number"
    PULL_REQUEST ||--o{ CHECK_RUN : "head.sha"
    PULL_REQUEST ||--o{ COMMIT_STATUS : "head.sha"

    PULL_REQUEST {
        int number PK
        string title
        string author_login
        string author_type
        datetime created_at
        datetime merged_at
        string merged_by_login
        string head_sha FK
        string base_ref
    }

    REVIEW {
        int id PK
        int pull_number FK
        string reviewer_login
        string reviewer_type
        string state
        datetime submitted_at
        string commit_id
    }

    CHECK_RUN {
        int id PK
        string head_sha FK
        string name
        string status
        string conclusion
        datetime completed_at
    }

    COMMIT_STATUS {
        int id PK
        string head_sha FK
        string context
        string state
        datetime updated_at
    }
```

---

## 4. GitHub REST API Endpoints

| Stage | Endpoint | Purpose & Design Rationale |
| :--- | :--- | :--- |
| **Discover Merged PRs** | `GET /search/issues?q=repo:{owner}/{repo}+is:pr+is:merged+merged:{start}..{end}` | Filters server-side to merged PRs inside a UTC date window instead of paging through unmerged closed PRs. Recursively splits windows meeting or exceeding GitHub's 1,000-result cap (`total_count >= 1000`). |
| **PR Metadata** | `GET /repos/{owner}/{repo}/pulls/{pull_number}` | Supplies fields omitted from search/list summaries (notably `merged_by`, `head.sha`, `created_at`, and `merged_at`). |
| **Code Reviews** | `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews` | Returns submitted review verdicts (`user`, `state`, `submitted_at`, `commit_id`). Paginated (`per_page=100`). |
| **Check Runs** | `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs` | Captures modern CI jobs (such as GitHub Actions). Paginated (`per_page=100`, `filter=all` to include re-runs). |
| **Commit Statuses** | `GET /repos/{owner}/{repo}/commits/{head_sha}/status` | Captures legacy or external webhook statuses that do not appear in Check Runs. Paginated (`per_page=100`, follows `Link: next`, preserves page 1 top-level metadata). |
| **Branch Protection** | `GET /repos/{owner}/{repo}/branches/{base_ref}/protection` | Probed only by `explore.py` (with URL-encoded `base_ref`) to check whether the configured token has permission to read required-check rules. |

---

## 5. Compliance Definitions & Edge-Case Rules

### A. Code Review Control (`review_passed`)
Under the **Strict baseline** (used by `src/transform.py`, `src/report.py`, and the default dashboard view), a PR passes code review (`review_passed = True`) if and only if **`approver_count >= 1`** and **`has_unresolved_changes_requested == False`**, evaluated strictly on pre-merge reviews (`submitted_at <= merged_at`).

In `src/app.py`, two cumulative relaxed policies recalculate metrics live without modifying processed files:
- **Allow Self-Merge:** Also passes PRs with `self_merged_without_review == True` provided `has_unresolved_changes_requested == False` (automated checks remain enforced).
- **Allow Self-Merge + Bot Reviews:** Additionally counts pre-merge bot `APPROVED` verdicts on `head_sha` (`bot_approver_count >= 1`). Unresolved human change requests and failing checks still fail across all modes, and bot `CHANGES_REQUESTED` verdicts do not retroactively fail PRs that passed `Strict`. Older processed files lacking bot-review columns still load and support self-merge overrides.

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Merged with no review** | `approver_count = 0` -> `review_passed = False`. `self_merged_without_review = True` when `merged_by` and `author` are both present and match case-insensitively with `approver_count == 0` (the non-null guard prevents two missing/deleted accounts from matching as `None == None`). |
| **Multiple verdicts by the same reviewer** | Pre-merge reviews (`submitted_at <= merged_at`) are parsed as UTC datetimes (handling fractional seconds and non-UTC offsets) and sorted chronologically, breaking ties by numeric review `id`. Logins match case-insensitively so casing changes share one reviewer slot. Only each reviewer's latest decisive state (`APPROVED`, `CHANGES_REQUESTED`, or `DISMISSED`) counts. `COMMENTED` and `PENDING` do not overwrite an earlier verdict; `DISMISSED` clears it without adding an approval. Post-merge reviews (`submitted_at > merged_at`) are ignored. |
| **Self-approval** | Excluded (`reviewer != author`, case-insensitive). Self-approval does not satisfy independent peer review. |
| **Bot accounts** | **As reviewers:** Accounts with `type == "Bot"` or login ending in `[bot]` are excluded from `approver_count` in `Strict` mode and tracked separately (`bot_approver_count`, `bot_has_unresolved_changes_requested`, `bot_approved_on_older_commit`) using the same cutoff, commit-SHA, dismissal, and self-review rules. **As authors:** Bot-authored PRs remain in the dataset (`author_is_bot = True`) and still require qualifying review in `Strict` mode. |
| **Commits pushed after approval** | Compared via `review.commit_id == pr.head.sha`. An approval on an earlier commit does not count (`review_passed = False`) and sets `approved_on_older_commit = True` (or `bot_approved_on_older_commit = True` for bots). |
| **Deleted or missing accounts** | `None` or blank logins do not crash, never trigger `self_merged_without_review`, and display as `(deleted)` in `src/report.py` and `src/app.py`. |

### B. Automated Checks Control (`checks_passed`)
Both **Check Runs** and **Commit Statuses** on `pr.head.sha` are evaluated together. Failing names are collected into a sorted `failed_checks` list with `failed_check_count = len(failed_checks)`. A PR passes (`checks_passed = True`) when `total_checks > 0` and `failed_check_count == 0`.

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Re-run check runs** | Check runs missing a `name` are skipped. Named runs are deduplicated by `name`, keeping the highest numeric `id` (safely handling `id: None`) and setting `had_check_reruns = True` when duplicates exist. |
| **`skipped` vs. `neutral` / `cancelled`** | **`skipped`:** Treated as **passing** (`PASSING_CONCLUSIONS = {"success", "skipped"}`) because CI workflows routinely skip unrelated conditional or path-filtered jobs. **`neutral` and `cancelled`:** Treated as **failing**. |
| **Failing or incomplete runs** | Any check run not in `status == "completed"` with a passing conclusion (`failure`, `timed_out`, `action_required`, `stale`, `in_progress`, etc.) is recorded as failing. |
| **Commit statuses** | Duplicate named statuses are deduplicated by `context`, keeping the newest entry by `updated_at` (or `created_at`) and then numeric `id`. Unnamed statuses are evaluated individually using `"unknown-status"` as the fallback label. Only `state == "success"` passes (`pending`, `error`, and `failure` fail). |
| **No checks configured** | If deduplicated check runs plus commit statuses equal `0`, `no_checks_configured = True` and `checks_passed = False` (merged PRs must show passing automated check evidence). |
| **Missing/NaN values in outputs** | Missing boolean flags (`NaN`) evaluate as `False`. Missing `merged_at` timestamps are excluded from date filters, displayed as `n/a`, and sorted last. Empty datasets (or datasets with no valid `merged_at` values) fail explicitly in report chart generation rather than creating blank outputs. Markdown titles escape `|` and collapse newlines. |

---

## 6. Known Limitations & Future Enhancements

### A. Required Checks Inaccessible Without Admin Permissions
- **Constraint:** Reading branch-protection required-check rules via the GitHub API typically requires repository `Administration: read` access; standard read-only tokens generally receive `HTTP 403` or `HTTP 404`.
- **Trade-off:** Because mandatory checks cannot be distinguished programmatically from optional ones without that permission, **all reported check runs and commit statuses on `head_sha` are treated as required**. Some check-only failures may therefore reflect non-blocking or informational jobs.

### B. No Pre-Merge Timestamp Cutoff on Checks
- **Constraint:** Unlike `evaluate_reviews()`, `evaluate_checks()` evaluates the latest check snapshot available at extract time without filtering by `completed_at <= merged_at`.
- **Trade-off:** Without branch-protection rules (and because legacy commit statuses lack a `completed_at` field), enforcing a strict pre-merge cutoff could falsely fail PRs whose checks finished slightly after merge. A future enhancement could add an informational `has_post_merge_checks` flag.

### C. No Cross-API Deduplication
- **Constraint:** Re-runs are deduplicated separately within `check_runs` (by `name`) and `combined_status.statuses` (by `context`), without matching names across the two endpoints.
- **Impact:** If an external tool posts the same check name to both APIs, a failure can appear twice in `failed_checks` and inflate `total_checks` / `failed_check_count`. Pass/fail compliance (`checks_passed`) is unaffected.

### D. Shared Output Directories Across Runs
- **Constraint:** Raw caches are separated per repository (`data/raw/{owner}__{repo}/`), while `data/processed/` and `reports/` hold only the **most recent run**.
- **Impact:** Running a second repository or date window overwrites the previous exports, chart, `summary.md`, and dashboard dataset. Previous reports can still be regenerated offline from `data/raw/`, or output paths can be overridden with `--data-dir` and `--report-dir`. A future enhancement could namespace `data/processed/` and `reports/` by `{owner}__{repo}` and add a repository selector in `src/app.py`.