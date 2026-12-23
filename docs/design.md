# PR Review Compliance Pipeline — Design Note

## 1. Target Repository & Scope
- **Target Repository:** `home-assistant/core` (public, actively maintained, >1,000 merged PRs; **607** merged PRs in the 2026-12-07 to 2026-12-13 UTC audit window).
- **Authentication:** Fine-grained Personal Access Token (`GITHUB_TOKEN`) with `Public repositories (read-only)` access loaded from `.env` (5,000 REST requests/hour primary quota; 30 Search requests/minute).

---

## 2. Pipeline Architecture & Paths

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Orchestrator** | `main.py` | Runs Extract -> Transform -> Report end-to-end (supports `--skip-extract` for offline re-runs). |
| **Extract** | `src/extract.py` | Fetches merged PR bundles and writes raw JSON + `manifest.json` under `data/raw/home-assistant__core/` (`prs/pr_*.json`). |
| **Transform** | `src/transform.py` | Applies review and check compliance rules offline and writes `data/processed/pr_compliance.json`. |
| **Report** | `src/report.py` | Exports `data/processed/pr_compliance.csv`, `data/processed/pr_compliance.parquet`, `reports/compliance_chart.png`, and `reports/summary.md`. |
| **Dashboard** | `src/app.py` | Interactive Streamlit dashboard (`python -m streamlit run src/app.py`) reading Parquet (JSON fallback) and `manifest.json`. |
| **Shared Helpers** | `src/utils.py` | Logging setup and atomic JSON read/write helpers. |
| **Tests** | `tests/` | Offline `pytest` suite covering extract, transform, report, app helpers, and CLI orchestration (`65` tests). |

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
| **Discover Merged PRs** | `GET /search/issues?q=repo:{owner}/{repo}+is:pr+is:merged+merged:{start}..{end}` | Filters server-side to merged PRs within a date window instead of paging through tens of thousands of unmerged closed PRs. Sliced into sub-windows to stay below GitHub's 1,000-result search cap. |
| **PR Metadata** | `GET /repos/{owner}/{repo}/pulls/{pull_number}` | Required because the summary list omits `merged_by` (verified `None` in list vs. populated in single-PR payload) and provides `head.sha`, `created_at`, and `merged_at`. |
| **Code Reviews** | `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews` | Returns all reviews in chronological order (`user`, `state`, `submitted_at`, `commit_id`). Paginated (`per_page=100`). |
| **Check Runs** | `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs` | Captures modern CI jobs (GitHub Actions). Paginated (`per_page=100`, `filter=all` to include re-runs). |
| **Commit Statuses** | `GET /repos/{owner}/{repo}/commits/{head_sha}/status` | Captures legacy/external webhook statuses (e.g., `CodeRabbit`, `ha-bot`) that do not appear in Check Runs. |
| **Branch Protection** | `GET /repos/{owner}/{repo}/branches/{base_ref}/protection` | Queried once per run to verify and log the expected `403` permission boundary. |

---

## 5. Compliance Definitions & Edge-Case Rules

### A. Code Review Control (`review_passed`)
A PR passes review (`review_passed = True`) if and only if **`approver_count >= 1`** and **`has_unresolved_changes_requested == False`**, evaluated strictly on reviews submitted at or before `merged_at` (`submitted_at <= merged_at`).

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Merged with no review at all** | `approver_count = 0` -> `review_passed = False`. `self_merged_without_review = True` when `(merged_by is not None) and (merged_by == author) and (approver_count == 0)` (the `is not None` guard prevents two missing/deleted accounts from matching as `None == None`). |
| **Reviewer approved then requested changes (or reverse)** | Pre-merge reviews (`submitted_at <= merged_at`) are sorted chronologically. Only each human reviewer's latest decisive state (`APPROVED`, `CHANGES_REQUESTED`, or `DISMISSED`) counts. `COMMENTED` and `PENDING` reviews do not overwrite an earlier verdict; `DISMISSED` clears an earlier verdict without adding an approval. Post-merge reviews (`submitted_at > merged_at`) are ignored. |
| **PR author approving their own PR** | Excluded (`reviewer != author`). Self-approval does not satisfy independent peer review. |
| **Bot accounts as reviewers or authors** | **Reviewers:** Any account with `user.type == "Bot"` or login ending in `[bot]` is excluded from `approver_count`. **Authors:** Bot-authored PRs (e.g., `dependabot[bot]`, `renovate[bot]`) remain in the dataset (`author_is_bot = True`) and still require human approval. |
| **Commits pushed after approval** | Compared via `review.commit_id == pr.head.sha`. If a reviewer approved an earlier commit (`commit_id != head.sha`), that approval does not count (`review_passed = False`) and sets `approved_on_older_commit = True`. |

### B. Automated Checks Control (`checks_passed`)
Both **Check Runs** and **Commit Statuses** on `pr.head.sha` are evaluated together. Failing job/status names are collected into a sorted `failed_checks` list alongside `failed_check_count = len(failed_checks)`. A PR passes (`checks_passed = True`) when `total_checks > 0` and `failed_check_count == 0`.

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Re-run checks** | Check runs are deduplicated by `name`, keeping only the latest execution (highest numeric `id`), and setting `had_check_reruns = True` when duplicates exist. |
| **`skipped` vs. `neutral` and `cancelled` check runs** | **`skipped`:** Treated as **passing** (`PASSING_CONCLUSIONS = {"success", "skipped"}`), because `home-assistant/core` routinely skips ~14 unrelated integration jobs per PR. **`neutral` and `cancelled`:** Treated as **failing** (appended to `failed_checks`, `checks_passed = False`). |
| **`failure`, `timed_out`, `action_required`, `stale`, or incomplete (`status != "completed"`)** | Treated as **failing** (appended to `failed_checks`, `checks_passed = False`). |
| **Commit statuses (`error`, `failure`, `pending`)** | Every entry in `combined_status.statuses` must have `state == "success"`; any `pending`, `error`, or `failure` appends `context` (or `"unknown-status"` if missing/`None`) to `failed_checks` and sets `checks_passed = False`. |
| **PRs with no checks configured** | If deduplicated `check_runs` plus `statuses` equals `0` (`total_checks == 0`), `no_checks_configured = True` and `checks_passed = False` (every merged PR must show evidence of automated checks passing). |

---

## 6. Known Limitations & Future Enhancements

### A. Required Checks Inaccessible (HTTP 403)
- **Finding:** Calling `GET /repos/home-assistant/core/branches/dev/protection` with a read-only public PAT returns `HTTP 403 (Resource not accessible by personal access token)` because branch protection settings require repository `Administration: read` permission.
- **Approximation & Impact:** Because we cannot programmatically distinguish mandatory status checks from optional ones, **all check runs and commit statuses attached to `head.sha` are treated as required**. In the 607-PR audit window (2026-12-07 to 2026-12-13; **540 / 607 compliant, 89.0%**), **15** of the **51** check-failing PRs failed `codecov/project` or `codecov/patch` and **5** failed `Audit licenses (3.14.10)`. For example, on PR `#196829`, `codecov/project/required` passed (`99.44%`) while non-required `codecov/project` failed (`92.51% (-0.10%)`). This limitation is surfaced in `reports/summary.md` (**Methodology & Limitations**) and in `src/app.py` (**Data Quality & Methodology**).

### B. Post-Merge Check Timing (No `merged_at` Cutoff on Checks)
- **Finding:** Unlike `evaluate_reviews()`, `evaluate_checks()` evaluates the latest check-run snapshot retrieved at extract time (highest numeric `id` per `name`) without filtering by `completed_at <= merged_at`.
- **Observed Rate:** In the 607-PR window, **20 / 607 PRs (3.3%)** had at least one raw check run with `completed_at > merged_at`.
- **Trade-off & Future Work:** Without branch-protection data (and because legacy `combined_status` entries lack a `completed_at` field), enforcing a strict pre-merge timestamp cutoff could falsely flag PRs where optional jobs wrapped up after merge. Recorded as a documented limitation and candidate future enhancement (e.g., an informational `has_post_merge_checks` flag or pre-merge filtering before deduplication).

### C. Dual-Reported Checks Across APIs (e.g., Codecov)
- **Finding:** `evaluate_checks()` deduplicates re-runs inside `check_runs` by `name`, but evaluates `combined_status.statuses` separately without cross-API deduplication.
- **Observed Example:** On PR `#196829`, Codecov posted all four labels (`codecov/project`, `codecov/project/required`, `codecov/patch`, `codecov/patch/required`) to both APIs, causing `reports/summary.md` to display `Checks: 2 failed (codecov/project, codecov/project)`.
- **Impact:** Does not alter `checks_passed` (a single failure already fails the control), though it duplicates the label and inflates `total_checks` and `failed_check_count` for affected PRs.