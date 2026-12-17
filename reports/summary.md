# PR Compliance Audit Summary

**Repository:** `home-assistant/core`  
**Window Covered:** 2026-12-12 00:04 UTC to 2026-12-13 12:00 UTC (55 merged PRs)

## Headline Results

| Metric | Passed / Count | Rate |
|---|---|---|
| **Overall Compliant** (review + checks) | 48 / 55 | **87.3%** |
| **Code Review Passed** | 53 / 55 | 96.4% |
| **Automated Checks Passed** | 50 / 55 | 90.9% |
| Non-compliant: review only | 2 | 3.6% |
| Non-compliant: checks only | 5 | 9.1% |
| Non-compliant: both failed | 0 | 0.0% |

![PR Compliance Overview](compliance_chart.png)

## Key Findings & Risk Signals

* **Merge speed:** Median time from open to merge was **16.74 hours** (average: **101.91 hours**).
* **Unresolved change requests:** **0** PRs were merged while a reviewer still had an open change request.
* **Stale approvals:** **2** PR(s) were approved on an earlier commit, then updated before merge without a fresh approval.
* **Self-merged without review:** **1** PR(s) were merged by their own author with zero qualifying human approvals.
* **Bot-authored PRs:** **5** PR(s) were opened by automation/bots (bots are excluded from counting as human reviewers).
* **Check reliability:** **19** PR(s) required at least one CI check re-run; **0** PRs had zero checks configured.

## Top 5 Authors with Non-Compliant Merges

| Author | Non-Compliant PRs | Total Merged PRs | Non-Compliance Rate | Failure Breakdown |
|---|---|---|---|---|
| `darkrain-nl` | 2 | 4 | 50.0% | 0 review, 2 checks |
| `renovate[bot]` | 1 | 5 | 20.0% | 0 review, 1 checks |
| `timlaing` | 1 | 5 | 20.0% | 0 review, 1 checks |
| `Bre77` | 1 | 2 | 50.0% | 1 review, 0 checks |
| `natekspencer` | 1 | 1 | 100.0% | 0 review, 1 checks |

## Non-Compliant Pull Requests

| PR | Author | Time to Merge (hrs) | Failure Reason | Title |
|---|---|---|---|---|
| [#195733](https://github.com/home-assistant/core/pull/195733) | `Bre77` | 290.75 | Review: approved on older commit only | Refresh a rejected Teslemetry token before starting reauth |
| [#197916](https://github.com/home-assistant/core/pull/197916) | `natekspencer` | 20.07 | Checks: 1 failed | Bump pybalboa to 1.3.0 |
| [#197935](https://github.com/home-assistant/core/pull/197935) | `timlaing` | 33.78 | Checks: 1 failed | Bump pyicloud to 2026.12.0 |
| [#198001](https://github.com/home-assistant/core/pull/198001) | `zweckj` | 16.74 | Review: approved on older commit only, self-merged without review | Add water heater platform to La Marzocco |
| [#198060](https://github.com/home-assistant/core/pull/198060) | `renovate[bot]` | 8.41 | Checks: 1 failed | Update types-pexpect to 4.9.0.20261205 |
| [#198085](https://github.com/home-assistant/core/pull/198085) | `darkrain-nl` | 0.42 | Checks: 8 failed | Bump sofar-modbus to 0.33.1 |
| [#198086](https://github.com/home-assistant/core/pull/198086) | `darkrain-nl` | 0.05 | Checks: 1 failed | Revert the apt cache action update to v2.0.3 |

## Data Quality

* **Duplicate PR rows:** 0
* **Missing `merged_at` timestamps:** 0
* **PRs with zero checks configured:** 0
* **Extract window (manifest):** 2026-12-12 to 2026-12-13
* **PRs found / fetched / cached:** 55 found — 45 fetched this run, 10 skipped (already saved)
* **Extract failures:** 0
* **API calls (latest run):** 181 (counts only PRs fetched in the latest run, not cached PRs)
* **Rate-limit waits (latest run):** 0
* **Extract finished at:** `2026-12-13T13:47:39.650433+00:00`

## Methodology & Limitations

* **Chart time buckets:** Used 6-hour UTC buckets (auto-selected because the dataset spans 1.5 days; switches to daily above 3 days and weekly above 21 days).
* **Pre-merge cutoff:** Only reviews submitted at or before `merged_at` are evaluated; bots, self-reviews, and plain comments cannot satisfy review approval.
* **Check deduplication:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`). Both `success` and `skipped` count as passing.
* **Conservative check scope:** GitHub branch-protection rules were inaccessible (HTTP 403) without admin access, so every reported check run and external commit status is evaluated rather than only required checks. A small number of check-only failures may therefore reflect non-blocking jobs.
