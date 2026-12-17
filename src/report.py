"""Task 4 - Report: export CSV/Parquet, compliance chart, and manager summary."""

# --- Built-in Python library imports ---
import argparse               # Parses CLI flags like --in, --data-dir, --report-dir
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
            reasons.append(f"Checks: {int(row['failed_checks'])} failed")

    return "; ".join(reasons)


def save_tabular_exports(df: pd.DataFrame, csv_path: Path, parquet_path: Path) -> None:
    """Save the transformed PR dataset as both CSV and Parquet."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    parquet_path.parent.mkdir(parents=True, exist_ok=True)

    # Keep exact schema from pr_compliance.json; index=False omits pandas row numbers.
    df.to_csv(csv_path, index=False, encoding="utf-8")
    df.to_parquet(parquet_path, index=False)


def build_compliance_chart(df: pd.DataFrame, out_path: Path) -> None:
    """Create a 2-panel PNG: 6-hour compliance volume and control pass/fail counts."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Parse ISO timestamps into UTC datetime objects without mutating `df`.
    merged_ts = pd.to_datetime(df["merged_at"], utc=True)
    bucket_df = pd.DataFrame({
        "bucket": merged_ts.dt.floor("6h"),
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

    # --- Panel 1: Stacked PR volume & compliance by 6-hour UTC window ---
    x = list(range(len(grouped)))
    labels = [ts.strftime("%b %d\n%H:%M") for ts in grouped.index]
    comp_vals = grouped["compliant"].to_numpy()
    non_comp_vals = grouped["non_compliant"].to_numpy()
    totals = grouped["total"].to_numpy()

    ax1.bar(x, comp_vals, color=pass_color, label="Compliant")
    ax1.bar(x, non_comp_vals, bottom=comp_vals, color=fail_color, label="Non-compliant")

    for i, (comp, tot) in enumerate(zip(comp_vals, totals)):
        ax1.text(i, tot + 0.3, f"{_pct(int(comp), int(tot)):.0f}%", ha="center", va="bottom", fontsize=9)

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=8)
    ax1.set_ylim(0, max(totals) * 1.2)
    ax1.set_ylabel("Merged PRs")
    ax1.set_xlabel("Merge Window (6h UTC buckets)")
    ax1.set_title("Compliance Rate by 6-Hour Merge Window")
    ax1.legend(frameon=False)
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

    for i, p in enumerate(passed_counts):
        ax2.text(
            i,
            total_prs + 1.2,
            f"{p}/{total_prs} ({_pct(p, total_prs):.1f}%)",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
        )

    ax2.set_xticks(cx)
    ax2.set_xticklabels(controls, fontsize=9)
    ax2.set_ylim(0, total_prs * 1.18)
    ax2.set_ylabel("Merged PRs")
    ax2.set_title("Control Pass vs Fail Breakdown")
    ax2.legend(frameon=False)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)
    ax2.set_axisbelow(True)

    fig.suptitle(f"PR Compliance Audit — home-assistant/core ({total_prs} Merged PRs)", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def build_summary_markdown(df: pd.DataFrame, chart_filename: str = "compliance_chart.png") -> str:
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

    merged_ts = pd.to_datetime(df["merged_at"], utc=True)
    span_start = merged_ts.min().strftime("%Y-%m-%d %H:%M UTC")
    span_end = merged_ts.max().strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# PR Compliance Audit Summary",
        "",
        f"**Repository:** `home-assistant/core`  ",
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
        "## Non-Compliant Pull Requests",
        "",
    ]

    failed_df = df[~df["compliant"]].sort_values("pr_number")
    if failed_df.empty:
        lines.append("All merged PRs in this window passed both code review and automated checks.")
    else:
        lines.extend([
            "| PR | Author | Time to Merge (hrs) | Failure Reason | Title |",
            "|---|---|---|---|---|",
        ])
        for _, row in failed_df.iterrows():
            safe_title = str(row["title"]).replace("|", "\\|")
            pr_link = f"[#{int(row['pr_number'])}]({row['html_url']})"
            lines.append(
                f"| {pr_link} | `{row['author']}` | {row['time_to_merge_hours']} | "
                f"{_failure_reason(row)} | {safe_title} |"
            )

    lines.extend([
        "",
        "## Methodology & Limitations",
        "",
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
) -> dict:
    """Load processed compliance JSON and generate CSV, Parquet, PNG, and summary.md."""
    records = read_json(Path(in_path))
    if not records:
        raise ValueError(f"No PR records found in {in_path}; cannot generate report.")

    df = pd.DataFrame(records)

    csv_path = Path(data_dir) / "pr_compliance.csv"
    parquet_path = Path(data_dir) / "pr_compliance.parquet"
    chart_path = Path(report_dir) / "compliance_chart.png"
    summary_path = Path(report_dir) / "summary.md"

    save_tabular_exports(df, csv_path, parquet_path)
    build_compliance_chart(df, chart_path)

    summary_text = build_summary_markdown(df, chart_filename=chart_path.name)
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
    args = parser.parse_args()

    setup_logging()
    run_report(args.in_path, args.data_dir, args.report_dir)


if __name__ == "__main__":
    main()