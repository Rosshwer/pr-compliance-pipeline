# PR Review Compliance Pipeline — Design Note

## 1. Target Repository & Scope
- **Target Repository:** `home-assistant/core` (public, actively maintained, >1,000 merged PRs; ~800+ merged PRs per week).
- **Authentication:** Fine-grained Personal Access Token (`GITHUB_TOKEN`) with `Public repositories (read-only)` access loaded from `.env` (5,000 REST requests/hour primary quota; 30 Search requests/minute).

---

## 2. Entity Relationship Diagram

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

## 3. GitHub REST API Endpoints

| Stage | Endpoint | Purpose & Justification |
| :--- | :--- | :--- |
| **Discover Merged PRs** | `GET /search/issues?q=repo:{owner}/{repo}+is:pr+is:merged+merged:{start}..{end}` | Filters server-side to merged PRs within a date window instead of paging through tens of thousands of unmerged closed PRs. Sliced into sub-windows to stay below GitHub's 1,000-result search cap. |
| **PR Metadata** | `GET /repos/{owner}/{repo}/pulls/{pull_number}` | Required because the summary list omits `merged_by` (verified `None` in list vs. populated in single-PR payload) and provides `head.sha`, `created_at`, and `merged_at`. |
| **Code Reviews** | `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews` | Returns all reviews in chronological order (`user`, `state`, `submitted_at`, `commit_id`). Paginated (`per_page=100`). |
| **Check Runs** | `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs` | Captures modern CI jobs (GitHub Actions). Paginated (`per_page=100`, `filter=all` to include re-runs). |
| **Commit Statuses** | `GET /repos/{owner}/{repo}/commits/{head_sha}/status` | Captures legacy/external webhook statuses (e.g., `CodeRabbit`, `ha-bot`) that do not appear in Check Runs. |
| **Branch Protection** | `GET /repos/{owner}/{repo}/branches/{base_ref}/protection` | Queried once per run to verify and log the expected `403` permission boundary. |

---

## 4. Compliance Definitions & Edge-Case Rules

### A. Code Review Control (`review_passed`)
A PR passes review (`review_passed = True`) if and only if **`approver_count >= 1`** and **`has_unresolved_changes_requested == False`**, evaluated strictly on reviews submitted at or before `merged_at` (`submitted_at <= merged_at`).

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Merged with no review at all** | `approver_count = 0` -> `review_passed = False`. `self_merged_without_review = True` when `merged_by == author` and `approver_count == 0`. |
| **Reviewer approved then requested changes (or reverse)** | Pre-merge reviews (`submitted_at <= merged_at`) are sorted chronologically. Only each human reviewer's latest decisive state (`APPROVED`, `CHANGES_REQUESTED`, or `DISMISSED`) counts. `COMMENTED` and `PENDING` reviews do not overwrite an earlier verdict; `DISMISSED` clears an earlier verdict without adding an approval. Post-merge reviews (`submitted_at > merged_at`) are ignored. |
| **PR author approving their own PR** | Excluded (`reviewer != author`). Self-approval does not satisfy independent peer review. |
| **Bot accounts as reviewers or authors** | **Reviewers:** Any account with `user.type == "Bot"` or login ending in `[bot]` is excluded from `approver_count`. **Authors:** Bot-authored PRs (e.g., `dependabot[bot]`) remain in the dataset (`author_is_bot = True`) and still require human approval. |
| **Commits pushed after approval** | Compared via `review.commit_id == pr.head.sha`. If a reviewer approved an earlier commit (`commit_id != head.sha`), that approval does not count (`review_passed = False`) and sets `approved_on_older_commit = True`. |

### B. Automated Checks Control (`checks_passed`)
Both **Check Runs** and **Commit Statuses** on `pr.head.sha` are evaluated together. A PR passes (`checks_passed = True`) when `total_checks > 0` and `failed_checks == 0`.

| Edge Case | Rule & Rationale |
| :--- | :--- |
| **Re-run checks** | Check runs are deduplicated by `name`, keeping only the latest execution (highest `id`), and setting `had_check_reruns = True` when duplicates exist. |
| **`skipped` vs. `neutral` and `cancelled` check runs** | **`skipped`:** Treated as **passing** (`PASSING_CONCLUSIONS = {"success", "skipped"}`), because `home-assistant/core` routinely skips ~14 unrelated integration jobs per PR. **`neutral` and `cancelled`:** Treated as **failing** (`failed_checks += 1`, `checks_passed = False`). |
| **`failure`, `timed_out`, `action_required`, `stale`, or incomplete (`status != "completed"`)** | Treated as **failing** (`failed_checks += 1`, `checks_passed = False`). |
| **Commit statuses (`error`, `failure`, `pending`)** | Every entry in `combined_status.statuses` must have `state == "success"`; any `pending`, `error`, or `failure` increments `failed_checks` and sets `checks_passed = False`. |
| **PRs with no checks configured** | If deduplicated `check_runs` plus `statuses` equals `0` (`total_checks == 0`), `no_checks_configured = True` and `checks_passed = False` (every merged PR must show evidence of automated checks passing). |

---

## 5. Known Limitation: Required Checks
- **Finding:** Calling `GET /repos/home-assistant/core/branches/dev/protection` with a read-only public PAT returns `HTTP 403 (Resource not accessible by personal access token)` because branch protection settings require repository `Administration: read` permission.
- **Approximation & Impact:** Because we cannot programmatically distinguish mandatory status checks from optional ones, **all check runs and commit statuses attached to `head.sha` are treated as required**. This conservative approximation may flag a PR as `checks_passed = False` if a non-blocking informational check failed or was cancelled. This limitation is surfaced in both `summary.md` and the Streamlit dashboard's Data Quality panel.