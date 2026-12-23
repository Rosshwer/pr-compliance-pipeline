"""Task 4 - Report: export CSV/Parquet, compliance chart, and manager summary."""

# --- Built-in Python library imports ---
import argparse               # Parses CLI flags like --in, --data-dir, --report-dir, --manifest
import logging                # Writes timestamped status logs matching transform.py
from pathlib import Path      # Cross-platform file path handling

# --- Third-party reporting libraries ---
import matplotlib
matplotlib.use("Agg")         # Headless backend so PNG rendering never opens a GUI window
import matplotlib.pyplot as plt
import pandas as pd

# --- Project helper imports (from src/utils.py) ---
from src.utils import read_json, setup_logging

log = logging.getLogger(__name__)


def _pct(part: int, total: int) -> float:
    """Return percentage rounded to 1 decimal place (0.0 if total is zero)."""
    return round((part / total) * 100, 1) if total else 0.0


def _choose_time_bucket(merged_ts: pd.Series) -> dict:
    """Pick chart time buckets automatically based on dataset date span."""
    span_hours = (merged_ts.max() - merged_ts.min()).total_seconds() / 3600
    span_days = span_hours / 24

    if span_hours <= 72:
        return {
            "buckets": merged_ts.dt.floor("6h"),
            "label_fmt": "%b %d\n%H:%M",
            "xlabel": "Merge Window (6h UTC buckets)",
            "title": "Compliance Rate by 6-Hour Merge Window",
            "summary_note": (
                f"6-hour UTC buckets (auto-selected because the dataset spans "
                f"{span_days:.1f} days; switches to daily above 3 days and weekly above 21 days)"
            ),
        }

    if span_hours <= 21 * 24:
        return {
            "buckets": merged_ts.dt.floor("D"),
            "label_fmt": "%b %d",
            "xlabel": "Merge Date (daily UTC buckets)",
            "title": "Compliance Rate by Day",
            "summary_note": (
                f"daily UTC buckets (auto-selected because the dataset spans "
                f"{span_days:.1f} days; uses 6-hour up to 3 days and weekly above 21 days)"
            ),
        }

    # Align to Monday 00:00 UTC using fixed timedelta math (safe across pandas versions).
    day_start = merged_ts.dt.floor("D")
    week_start = day_start - pd.to_timedelta(day_start.dt.day_of_week, unit="D")
    return {
        "buckets": week_start,
        "label_fmt": "%b %d",
        "xlabel": "Week Starting (Monday UTC)",
        "title": "Compliance Rate by Week",
        "summary_note": (
            f"weekly Monday-aligned UTC buckets (auto-selected because the dataset spans "
            f"{span_days:.1f} days; uses 6-hour up to 3 days and daily up to 21 days)"
        ),
    }


def _extract_failed_check_names(value) -> list[str]:
    """Convert failed_checks from JSON list, Parquet array, or CSV text into a list[str]."""
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)) or (
        pd.api.types.is_list_like(value) and not isinstance(value, dict)
    ):
        return [str(item) for item in value if item is not None and str(item)]
    return []


def _failure_reason(row: pd.Series) -> str:
    """Build a plain-English reason string for one non-compliant PR."""
    reasons = []
    if not row["review_passed"]:
        rev_notes = []
        if row["has_unresolved_changes_requested"]:
            rev_notes.append("unresolved change request")
        if row["approved_on_older_commit"]:
            rev_notes.append("approved on older commit only")
        if row["self_merged_without_review"]:
            rev_notes.append("self-merged without review")
        label = ", ".join(rev_notes) if rev_notes else "no qualifying human approval"
        reasons.append(f"Review: {label}")

    if not row["checks_passed"]:
        if row["no_checks_configured"]:
            reasons.append("Checks: none configured")
        else:
            failed_names = _extract_failed_check_names(row["failed_checks"])
            count = (
                int(row["failed_check_count"])
                if "failed_check_count" in row.index and pd.notna(row["failed_check_count"])
                else len(failed_names)
            )
            if failed_names:
                reasons.append(f"Checks: {count} failed ({', '.join(failed_names)})")
            else:
                reasons.append(f"Checks: {count} failed")

    return "; ".join(reasons)


def save_tabular_exports(df: pd.DataFrame, csv_path: Path, parquet_path: Path) -> None:
    """Save the transformed PR dataset as both CSV and Parquet."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    parquet_path.parent.mkdir(parents=True, exist_ok=True)

    # Keep the structured list[str] intact in Parquet without mutating the caller's df.
    df.to_parquet(parquet_path, index=False)

    # Flatten failed_checks to plain comma-separated text only in the CSV copy for Excel.
    csv_df = df.copy()
    if "failed_checks" in csv_df.columns:
        csv_df["failed_checks"] = csv_df["failed_checks"].apply(
            lambda value: ", ".join(_extract_failed_check_names(value))
        )
    csv_df.to_csv(csv_path, index=False, encoding="utf-8")


def build_compliance_chart(
    df: pd.DataFrame,
    out_path: Path,
    repo_name: str = "home-assistant/core",
) -> None:
    """Create a 2-panel PNG: auto-bucketed compliance volume and control pass/fail counts."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Parse ISO timestamps into UTC datetime objects without mutating `df`.
    merged_ts = pd.to_datetime(df["merged_at"], utc=True, format="ISO8601")
    bucket_info = _choose_time_bucket(merged_ts)

    bucket_df = pd.DataFrame({
        "bucket": bucket_info["buckets"],
        "compliant": df["compliant"].astype(bool),
    })

    grouped = (
        bucket_df.groupby("bucket")["compliant"]
        .agg(total="count", compliant="sum")
        .sort_index()
    )
    grouped["non_compliant"] = grouped["total"] - grouped["compliant"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
    pass_color = "#2e8b57"
    fail_color = "#c94c4c"

    # --- Panel 1: Stacked PR volume & compliance by auto-selected UTC window ---
    x = list(range(len(grouped)))
    labels = [ts.strftime(bucket_info["label_fmt"]) for ts in grouped.index]
    comp_vals = grouped["compliant"].to_numpy()
    non_comp_vals = grouped["non_compliant"].to_numpy()
    totals = grouped["total"].to_numpy()

    ax1.bar(x, comp_vals, color=pass_color, label="Compliant")
    ax1.bar(x, non_comp_vals, bottom=comp_vals, color=fail_color, label="Non-compliant")

    label_offset_1 = max(0.3, float(totals.max()) * 0.015)
    for i, (comp, tot) in enumerate(zip(comp_vals, totals)):
        ax1.text(
            i,
            tot + label_offset_1,
            f"{_pct(int(comp), int(tot)):.0f}%",
            ha="center",
            va="bottom",
            fontsize=9,
        )

    ax1.set_xticks(x)
    if len(grouped) > 10:
        ax1.set_xticklabels(labels, fontsize=8, rotation=35, ha="right")
    else:
        ax1.set_xticklabels(labels, fontsize=8)
    ax1.set_ylim(0, float(totals.max()) * 1.25)
    ax1.set_ylabel("Merged PRs")
    ax1.set_xlabel(bucket_info["xlabel"])
    ax1.set_title(bucket_info["title"])
    ax1.legend(loc="upper center", ncol=2, frameon=False)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.set_axisbelow(True)

    # --- Panel 2: Overall vs Review vs Automated Checks ---
    total_prs = len(df)
    controls = ["Overall\nCompliant", "Code\nReview", "Automated\nChecks"]
    passed_counts = [
        int(df["compliant"].sum()),
        int(df["review_passed"].sum()),
        int(df["checks_passed"].sum()),
    ]
    failed_counts = [total_prs - p for p in passed_counts]

    cx = list(range(len(controls)))
    ax2.bar(cx, passed_counts, color=pass_color, label="Passed")
    ax2.bar(cx, failed_counts, bottom=passed_counts, color=fail_color, label="Failed")

    label_offset_2 = max(0.4, total_prs * 0.02)
    for i, p in enumerate(passed_counts):
        ax2.text(
            i,
            total_prs + label_offset_2,
            f"{p}/{total_prs} ({_pct(p, total_prs):.1f}%)",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
        )

    ax2.set_xticks(cx)
    ax2.set_xticklabels(controls, fontsize=9)
    ax2.set_ylim(0, total_prs * 1.28)
    ax2.set_ylabel("Merged PRs")
    ax2.set_title("Control Pass vs Fail Breakdown")
    ax2.legend(loc="upper center", ncol=2, frameon=False)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)
    ax2.set_axisbelow(True)

    fig.suptitle(
        f"PR Compliance Audit — {repo_name} ({total_prs} Merged PRs)",
        fontsize=13,
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def build_summary_markdown(
    df: pd.DataFrame,
    chart_filename: str = "compliance_chart.png",
    manifest: dict | None = None,
) -> str:
    """Generate a plain-language manager summary in Markdown."""
    total_prs = len(df)
    compliant = int(df["compliant"].sum())
    review_pass = int(df["review_passed"].sum())
    checks_pass = int(df["checks_passed"].sum())

    review_only_fail = int((~df["review_passed"] & df["checks_passed"]).sum())
    checks_only_fail = int((df["review_passed"] & ~df["checks_passed"]).sum())
    both_fail = int((~df["review_passed"] & ~df["checks_passed"]).sum())

    bot_prs = int(df["author_is_bot"].sum())
    older_commit = int(df["approved_on_older_commit"].sum())
    unresolved_cr = int(df["has_unresolved_changes_requested"].sum())
    self_merged = int(df["self_merged_without_review"].sum())
    no_checks = int(df["no_checks_configured"].sum())
    reruns = int(df["had_check_reruns"].sum())

    median_hours = round(float(df["time_to_merge_hours"].median()), 2)
    mean_hours = round(float(df["time_to_merge_hours"].mean()), 2)

    merged_ts = pd.to_datetime(df["merged_at"], utc=True, format="ISO8601")
    span_start = merged_ts.min().strftime("%Y-%m-%d %H:%M UTC")
    span_end = merged_ts.max().strftime("%Y-%m-%d %H:%M UTC")
    bucket_note = _choose_time_bucket(merged_ts)["summary_note"]
    repo_name = (manifest or {}).get("repo") or "home-assistant/core"

    lines = [
        "# PR Compliance Audit Summary",
        "",
        f"**Repository:** `{repo_name}`  ",
        f"**Window Covered:** {span_start} to {span_end} ({total_prs} merged PRs)",
        "",
        "## Headline Results",
        "",
        "| Metric | Passed / Count | Rate |",
        "|---|---|---|",
        f"| **Overall Compliant** (review + checks) | {compliant} / {total_prs} | **{_pct(compliant, total_prs):.1f}%** |",
        f"| **Code Review Passed** | {review_pass} / {total_prs} | {_pct(review_pass, total_prs):.1f}% |",
        f"| **Automated Checks Passed** | {checks_pass} / {total_prs} | {_pct(checks_pass, total_prs):.1f}% |",
        f"| Non-compliant: review only | {review_only_fail} | {_pct(review_only_fail, total_prs):.1f}% |",
        f"| Non-compliant: checks only | {checks_only_fail} | {_pct(checks_only_fail, total_prs):.1f}% |",
        f"| Non-compliant: both failed | {both_fail} | {_pct(both_fail, total_prs):.1f}% |",
        "",
        f"![PR Compliance Overview]({chart_filename})",
        "",
        "## Key Findings & Risk Signals",
        "",
        f"* **Merge speed:** Median time from open to merge was **{median_hours} hours** (average: **{mean_hours} hours**).",
        f"* **Unresolved change requests:** **{unresolved_cr}** PRs were merged while a reviewer still had an open change request.",
        f"* **Stale approvals:** **{older_commit}** PR(s) were approved on an earlier commit, then updated before merge without a fresh approval.",
        f"* **Self-merged without review:** **{self_merged}** PR(s) were merged by their own author with zero qualifying human approvals.",
        f"* **Bot-authored PRs:** **{bot_prs}** PR(s) were opened by automation/bots (bots are excluded from counting as human reviewers).",
        f"* **Check reliability:** **{reruns}** PR(s) required at least one CI check re-run; **{no_checks}** PRs had zero checks configured.",
        "",
        "## Top 5 Authors with Non-Compliant Merges",
        "",
    ]

    failed_df = df[~df["compliant"]].sort_values("pr_number")
    if failed_df.empty:
        lines.append("No authors had non-compliant merges in this window.")
    else:
        total_by_author = df.groupby("author", dropna=False)["pr_number"].count()
        author_rows = []
        for author, grp in failed_df.groupby("author", dropna=False):
            non_comp = len(grp)
            tot_author = int(total_by_author[author])
            rev_fail = int((~grp["review_passed"]).sum())
            chk_fail = int((~grp["checks_passed"]).sum())
            author_rows.append((author, non_comp, tot_author, rev_fail, chk_fail))

        # Most non-compliant first, then highest total PRs, then alphabetical tie-break.
        author_rows.sort(key=lambda r: (-r[1], -r[2], str(r[0])))
        top_rows = author_rows[:5]

        lines.extend([
            "| Author | Non-Compliant PRs | Total Merged PRs | Non-Compliance Rate | Failure Breakdown |",
            "|---|---|---|---|---|",
        ])
        for author, non_comp, tot_author, rev_fail, chk_fail in top_rows:
            safe_author = str(author).replace("|", "\\|")
            lines.append(
                f"| `{safe_author}` | {non_comp} | {tot_author} | "
                f"{_pct(non_comp, tot_author):.1f}% | {rev_fail} review, {chk_fail} checks |"
            )

    lines.extend([
        "",
        "## Non-Compliant Pull Requests",
        "",
    ])

    if failed_df.empty:
        lines.append("All merged PRs in this window passed both code review and automated checks.")
    else:
        lines.extend([
            "| PR | Author | Time to Merge (hrs) | Failure Reason | Title |",
            "|---|---|---|---|---|",
        ])
        for _, row in failed_df.iterrows():
            safe_title = str(row["title"]).replace("|", "\\|")
            safe_reason = _failure_reason(row).replace("|", "\\|")
            pr_link = f"[#{int(row['pr_number'])}]({row['html_url']})"
            lines.append(
                f"| {pr_link} | `{row['author']}` | {row['time_to_merge_hours']} | "
                f"{safe_reason} | {safe_title} |"
            )

    dup_prs = int(df["pr_number"].duplicated().sum())
    missing_merged_at = int(merged_ts.isna().sum())

    lines.extend([
        "",
        "## Data Quality",
        "",
        f"* **Duplicate PR rows:** {dup_prs}",
        f"* **Missing `merged_at` timestamps:** {missing_merged_at}",
        f"* **PRs with zero checks configured:** {no_checks}",
    ])

    if manifest:
        failures_count = len(manifest.get("failures") or [])
        lines.extend([
            f"* **Extract window (manifest):** {manifest.get('start', 'n/a')} to {manifest.get('end', 'n/a')}",
            f"* **PRs found / fetched / cached:** {manifest.get('prs_found', 'n/a')} found — "
            f"{manifest.get('prs_fetched_this_run', 'n/a')} fetched this run, "
            f"{manifest.get('prs_skipped_already_saved', 'n/a')} skipped (already saved)",
            f"* **Extract failures:** {failures_count}",
            f"* **API calls (latest run):** {manifest.get('api_calls_this_run', 'n/a')} "
            "(counts only PRs fetched in the latest run, not cached PRs)",
            f"* **Rate-limit waits (latest run):** {manifest.get('rate_limit_waits', 'n/a')}",
            f"* **Extract finished at:** `{manifest.get('finished_at', 'n/a')}`",
        ])
    else:
        lines.append(
            "* **Extract manifest:** Not provided or not found (API call, failure, and rate-limit stats omitted)."
        )

    lines.extend([
        "",
        "## Methodology & Limitations",
        "",
        f"* **Chart time buckets:** Used {bucket_note}.",
        "* **Pre-merge cutoff:** Only reviews submitted at or before `merged_at` are evaluated; bots, self-reviews, and plain comments cannot satisfy review approval.",
        "* **Check deduplication:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`). Both `success` and `skipped` count as passing.",
        "* **Conservative check scope:** GitHub branch-protection rules were inaccessible (HTTP 403) without admin access, so every reported check run and external commit status is evaluated rather than only required checks. A small number of check-only failures may therefore reflect non-blocking jobs.",
        "",
    ])

    return "\n".join(lines)


def run_report(
    in_path: str = "data/processed/pr_compliance.json",
    data_dir: str = "data/processed",
    report_dir: str = "reports",
    manifest_path: str | None = None,
) -> dict:
    """Load processed compliance JSON and generate CSV, Parquet, PNG, and summary.md."""
    records = read_json(Path(in_path))
    if not records:
        raise ValueError(f"No PR records found in {in_path}; cannot generate report.")

    manifest = None
    if manifest_path:
        mp = Path(manifest_path)
        if mp.exists():
            manifest = read_json(mp)
        else:
            log.warning("Manifest not found at %s; skipping extract stats.", mp)

    repo_name = (manifest or {}).get("repo") or "home-assistant/core"
    df = pd.DataFrame(records)

    csv_path = Path(data_dir) / "pr_compliance.csv"
    parquet_path = Path(data_dir) / "pr_compliance.parquet"
    chart_path = Path(report_dir) / "compliance_chart.png"
    summary_path = Path(report_dir) / "summary.md"

    save_tabular_exports(df, csv_path, parquet_path)
    build_compliance_chart(df, chart_path, repo_name=repo_name)

    summary_text = build_summary_markdown(
        df,
        chart_filename=chart_path.name,
        manifest=manifest,
    )
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(summary_text, encoding="utf-8")

    log.info("Wrote CSV -> %s", csv_path)
    log.info("Wrote Parquet -> %s", parquet_path)
    log.info("Wrote chart -> %s", chart_path)
    log.info("Wrote summary -> %s", summary_path)

    return {
        "total_prs": len(df),
        "compliant_prs": int(df["compliant"].sum()),
        "compliance_rate": _pct(int(df["compliant"].sum()), len(df)),
        "csv_path": str(csv_path),
        "parquet_path": str(parquet_path),
        "chart_path": str(chart_path),
        "summary_path": str(summary_path),
    }


def main() -> None:
    """CLI entry point for `python -m src.report`."""
    parser = argparse.ArgumentParser(description="Generate compliance exports, chart, and summary.")
    parser.add_argument("--in", dest="in_path", default="data/processed/pr_compliance.json")
    parser.add_argument("--data-dir", default="data/processed")
    parser.add_argument("--report-dir", default="reports")
    parser.add_argument(
        "--manifest",
        default="data/raw/home-assistant__core/manifest.json",
        help="Optional path to extract manifest.json for Data Quality stats.",
    )
    args = parser.parse_args()

    setup_logging()
    run_report(args.in_path, args.data_dir, args.report_dir, args.manifest)


if __name__ == "__main__":
    main()