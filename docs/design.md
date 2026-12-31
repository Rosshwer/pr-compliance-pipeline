# PR Review Compliance Pipeline — Design Note

## 1. Target Repository & Scope
- **Scope:** Audits any GitHub repository in `owner/repo` format (no hardcoded default repository; `--repo` is required for non-interactive runs and prompted for during interactive `python main.py` setup).
- **Reference Audit Dataset:** `home-assistant/core` (public, actively maintained, >1,000 merged PRs; **607** merged PRs in the `2026-12-07` to `2026-12-13` UTC audit window; **540 / 607 compliant, 89.0%** under `Strict` mode).
- **Authentication:** Fine-grained Personal Access Token (`GITHUB_TOKEN`) with `Public repositories (read-only)` access loaded from the environment or `.env` (5,000 REST requests/hour primary quota; 30 Search requests/minute).

---

## 2. Pipeline Architecture & Paths

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Orchestrator** | `main.py` | Runs Extract -> Transform -> Report end-to-end (interactive setup when invoked with zero flags in a TTY; supports `--skip-extract`, `--skip-transform`, `--skip-report`, `--no-prompt`, `--launch-dashboard`). Requires a valid `owner/repo`, ignores `manifest.json` if its `repo` mismatches, and forwards custom `--raw-dir` via `-- --raw-root <dir>` when launching the dashboard. |
| **Extract** | `src/extract.py` | Fetches merged PR bundles (1–30 inclusive UTC day cap, `API_VERSION = "2026-03-10"`), caches raw JSON + `manifest.json` under `data/raw/{owner}__{repo}/` (`prs/pr_*.json`), records `prs_found` separately from `prs_targeted` when `--limit` is used, and retries transient/rate-limit errors (numeric or HTTP-date `Retry-After` and proactive low-quota sleep). |
| **Transform** | `src/transform.py` | Applies review and check compliance rules offline (plus parallel bot-review tracking fields for the dashboard toggle), sorts `pr_*.json` numerically, resolves `raw_dir`, `repo` + `raw_root`, or single-repo auto-detection, and writes `data/processed/pr_compliance.json`. |
| **Report** | `src/report.py` | Exports `data/processed/pr_compliance.csv`, `data/processed/pr_compliance.parquet`, `reports/compliance_chart.png`, and `reports/summary.md`. Infers repo from PR URLs (`UNKNOWN_REPO_LABEL` fallback), auto-detects `manifest.json` under `--raw-root` when `--manifest` is omitted, and shows `prs_targeted` when it differs from `prs_found`. |
| **Dashboard** | `src/app.py` | Interactive Streamlit dashboard (`python -m streamlit run src/app.py`, or `-- --raw-root <dir>`) reading Parquet (JSON fallback) and resolving `manifest.json` from PR URLs. Provides live strictness toggle (`Strict`, `Allow Self-Merge`, `Allow Self-Merge + Bot Reviews`), UTC day presets, gap warnings, filters, charts, and filtered CSV export. |
| **API Explorer** | `explore.py` | One-shot diagnostic script (`python explore.py --repo owner/name`, optional `--pr` / `--out`) saving raw payloads under `data/explore/` and probing branch-protection access with URL-encoded branch names (`timeout=30`, truncation notices on paginated endpoints). |
| **Shared Helpers** | `src/utils.py` | Shared path/filename constants (`DEFAULT_RAW_ROOT`, `DEFAULT_PROCESSED_DIR`, `DEFAULT_REPORT_DIR`, `DEFAULT_COMPLIANCE_JSON`, `DEFAULT_CHART_FILENAME`, `DEFAULT_SUMMARY_FILENAME`, `UNKNOWN_REPO_LABEL`), repo validation (`is_valid_repo`, rejecting whitespace, backslashes, and `.`/`..` segments), slug/path helpers (`raw_repo_dir`, `raw_prs_dir`, `manifest_path_for_repo`), logging setup, and atomic JSON read/write helpers. |
| **Tests** | `tests/` | Offline `pytest` suite covering extract, transform, report, app helpers, and CLI orchestration (`111` tests: `22` extract, `22` transform, `17` report, `18` app, `32` main). |

---

## 3. Entity Relationship Diagram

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

| Stage | Endpoint | Purpose & Justification |
| :--- | :--- | :--- |
| **Discover Merged PRs** | `GET /search/issues?q=repo:{owner}/{repo}+is:pr+is:merged+merged:{start}..{end}` | Filters server-side to merged PRs within a date window instead of paging through tens of thousands of unmerged closed PRs. Recursively splits windows meeting or exceeding GitHub's 1,000-result cap (`total_count >= 1000`). |
| **PR Metadata** | `GET /repos/{owner}/{repo}/pulls/{pull_number}` | Required because the summary list omits `merged_by` (verified `None` in list vs. populated in single-PR payload) and provides `head.sha`, `created_at`, and `merged_at`. |
| **Code Reviews** | `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews` | Returns all reviews (`user`, `state`, `submitted_at`, `commit_id`). Paginated (`per_page=100`). |
| **Check Runs** | `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs` | Captures modern CI jobs (GitHub Actions). Paginated (`per_page=100`, `filter=all` to include re-runs). |
| **Commit Statuses** | `GET /repos/{owner}/{repo}/commits/{head_sha}/status` | Captures legacy/external webhook statuses (e.g., Codecov or CI bots) not listed in Check Runs. Paginated (`per_page=100`, follows `Link: next`, preserves page 1 top-level metadata). |
| **Branch Protection** | `GET /repos/{owner}/{repo}/branches/{base_ref}/protection` | Probed by `explore.py` (with `base_ref` URL-encoded via `quote(..., safe="")`) to check read-only permission boundaries (`403`/`404` without admin access). |

---

## 5. Compliance Definitions & Edge-Case Rules

### A. Code Review Control (`review_passed`)
Under the **Strict baseline** (used by `src/transform.py`, `src/report.py`, and default `src/app.py` mode), a PR passes review (`review_passed = True`) if and only if **`approver_count >= 1`** and **`has_unresolved_changes_requested == False`**, evaluated strictly on pre-merge reviews (`submitted_at <= merged_at`).

In `src/app.py`, two cumulative relaxed policies recalculate metrics live without modifying processed files:
- **Allow Self-Merge:** Also passes PRs with `self_merged_without_review == True` provided `has_unresolved_changes_requested == False` (checks remain enforced).
- **Allow Self-Merge + Bot Reviews:** Additionally counts pre-merge bot `APPROVED` verdicts on `head_sha` (`bot_approver_count >= 1`). Unresolved human change requests and failing checks still fail across all modes, and bot `CHANGES_REQUESTED` does not retroactively fail PRs that already passed `Strict`. Older processed files lacking bot-review columns still load and allow self-merge overrides (`has_bot_review_data()`).

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Merged with no review at all** | `approver_count = 0` -> `review_passed = False`. `self_merged_without_review = True` when `merged_by` and `author` are both present and match case-insensitively with `approver_count == 0` (the non-null guard prevents two missing/deleted accounts from matching as `None == None`). |
| **Reviewer approved then requested changes (or reverse)** | Pre-merge reviews (`submitted_at <= merged_at`) are compared as UTC datetimes (handling fractional seconds and non-UTC offsets), with ties broken by higher numeric `id`. Logins match case-insensitively so casing variants share one reviewer slot. Only each reviewer's latest decisive state (`APPROVED`, `CHANGES_REQUESTED`, or `DISMISSED`) counts. `COMMENTED` and `PENDING` do not overwrite an earlier verdict; `DISMISSED` clears it without adding approval. Post-merge reviews (`submitted_at > merged_at`) are ignored. |
| **PR author approving their own PR** | Excluded (`reviewer != author`, case-insensitive). Self-approval does not satisfy independent peer review. |
| **Bot accounts as reviewers or authors** | **Reviewers:** Any account with `user.type == "Bot"` or login ending in `[bot]` is excluded from `approver_count` in `Strict` mode and tracked separately (`bot_approver_count`, `bot_has_unresolved_changes_requested`, `bot_approved_on_older_commit`) using the same cutoff, stale-SHA, dismissal, change-request, and self-review rules. **Authors:** Bot-authored PRs (e.g., `dependabot[bot]`, `renovate[bot]`) remain in the dataset (`author_is_bot = True`) and still require human approval in `Strict` mode. |
| **Commits pushed after approval** | Compared via `review.commit_id == pr.head.sha`. An approval on an earlier commit does not count (`review_passed = False`) and sets `approved_on_older_commit = True` (or `bot_approved_on_older_commit = True` for bots). |
| **Deleted or blank accounts** | `None` or whitespace-only logins do not crash, never trigger `self_merged_without_review`, and normalize to `(deleted)` in `src/report.py` and `src/app.py`. |

### B. Automated Checks Control (`checks_passed`)
Both **Check Runs** and **Commit Statuses** on `pr.head.sha` are evaluated together. Failing job/status names are collected into a sorted `failed_checks` list alongside `failed_check_count = len(failed_checks)`. A PR passes (`checks_passed = True`) when `total_checks > 0` and `failed_check_count == 0`.

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Re-run check runs** | Check runs are deduplicated by `name`, keeping only the latest execution (highest numeric `id`; entries with `id: None` are handled safely without crashing), and setting `had_check_reruns = True` when duplicates exist. |
| **`skipped` vs. `neutral` and `cancelled` check runs** | **`skipped`:** Treated as **passing** (`PASSING_CONCLUSIONS = {"success", "skipped"}`), because CI workflows routinely skip unrelated path-filtered or matrix jobs (e.g., ~14 per PR in the `home-assistant/core` reference dataset). **`neutral` and `cancelled`:** Treated as **failing** (appended to `failed_checks`, `checks_passed = False`). |
| **`failure`, `timed_out`, `action_required`, `stale`, or incomplete (`status != "completed"`)** | Treated as **failing** (appended to `failed_checks`, `checks_passed = False`). |
| **Commit statuses (`error`, `failure`, `pending`)** | Duplicate named statuses are deduplicated (keeping the newest entry by `updated_at`, then numeric `id`). Every deduplicated entry in `combined_status.statuses` must have `state == "success"`; any `pending`, `error`, or `failure` appends `context` (or `"unknown-status"` if missing/`None`) to `failed_checks` and sets `checks_passed = False`. |
| **PRs with no checks configured** | If deduplicated `check_runs` plus `statuses` equals `0` (`total_checks == 0`), `no_checks_configured = True` and `checks_passed = False` (every merged PR must show evidence of automated checks passing). |
| **Null/NaN values in reporting & dashboard** | Missing boolean flags (`NaN`) evaluate as `False`. Missing `merged_at` timestamps are excluded from date filters, render as `n/a`, and sort last; chart generation raises `ValueError` when no valid `merged_at` timestamps exist. Missing `time_to_merge_hours` stays `NaN` in display tables and defaults to `0.0` in empty/all-NaN KPI aggregates. Markdown titles escape `|` and collapse newlines. |

---

## 6. Known Limitations & Future Enhancements

### A. Required Checks Inaccessible Without Admin Access
- **Finding:** Reading branch-protection required-check rules via the GitHub API typically requires repository admin access (`Administration: read`), returning `403`/`404` for standard read-only tokens. For example, in the reference dataset, `GET /repos/home-assistant/core/branches/dev/protection` returned `HTTP 403 (Resource not accessible by personal access token)`.
- **Approximation & Impact:** Because mandatory status checks cannot be distinguished programmatically from optional ones, **all check runs and commit statuses attached to `head.sha` are treated as required**. In the `home-assistant/core` reference window (`2026-12-07` to `2026-12-13`; **540 / 607 compliant, 89.0%**), **15** of the **51** check-failing PRs failed `codecov/project` or `codecov/patch` and **5** failed `Audit licenses (3.14.10)`. On PR `#196829`, `codecov/project/required` passed (`99.44%`) while non-required `codecov/project` failed (`92.51% (-0.10%)`). This limitation is surfaced in `reports/summary.md` (**Methodology & Limitations**) and in `src/app.py` (**Data Quality & Methodology**).

### B. Post-Merge Check Timing (No `merged_at` Cutoff on Checks)
- **Finding:** Unlike `evaluate_reviews()`, `evaluate_checks()` evaluates the latest check-run snapshot retrieved at extract time without filtering by `completed_at <= merged_at`.
- **Observed Rate:** In the 607-PR reference window, **20 / 607 PRs (3.3%)** had at least one raw check run with `completed_at > merged_at`.
- **Trade-off & Future Work:** Without branch-protection data (and because legacy `combined_status` entries lack a `completed_at` field), enforcing a strict pre-merge timestamp cutoff could falsely flag PRs where optional jobs wrapped up after merge. Candidate enhancement: add an informational `has_post_merge_checks` flag or pre-merge filtering before deduplication.

### C. Dual-Reported Checks Across APIs (e.g., Codecov)
- **Finding:** Within-API duplicates are deduplicated separately for `check_runs` (by `name`) and `combined_status.statuses` (by `context`), without cross-API deduplication between the two endpoints.
- **Observed Example:** In the reference dataset, on PR `#196829`, Codecov posted all four labels (`codecov/project`, `codecov/project/required`, `codecov/patch`, `codecov/patch/required`) to both APIs, causing `reports/summary.md` to display `Checks: 2 failed (codecov/project, codecov/project)`.
- **Impact:** Does not alter `checks_passed` (a single failure already fails the control), though it duplicates the label and inflates `total_checks` and `failed_check_count` for affected PRs.