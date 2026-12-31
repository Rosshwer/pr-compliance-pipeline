"""Task 4 - Report: export CSV/Parquet, compliance chart, and manager summary."""

# --- Built-in Python library imports ---
import argparse               # Parses CLI flags like --in, --data-dir, --report-dir, --raw-root, --manifest
import logging                # Writes timestamped status logs matching transform.py
from pathlib import Path      # Cross-platform file path handling

# --- Third-party reporting libraries ---
import matplotlib
matplotlib.use("Agg")         # Headless backend so PNG rendering never opens a GUI window
import matplotlib.pyplot as plt
import pandas as pd

# --- Project helpers and shared defaults (from src/utils.py) ---
from src.utils import (
    DEFAULT_CHART_FILENAME,
    DEFAULT_COMPLIANCE_CSV,
    DEFAULT_COMPLIANCE_JSON,
    DEFAULT_COMPLIANCE_PARQUET,
    DEFAULT_PROCESSED_DIR,
    DEFAULT_RAW_ROOT,
    DEFAULT_REPORT_DIR,
    DEFAULT_SUMMARY_FILENAME,
    UNKNOWN_REPO_LABEL,
    manifest_path_for_repo,
    parse_repo_from_pr_url,
    read_json,
    setup_logging,
)

log = logging.getLogger(__name__)


def _pct(part: int, total: int) -> float:
    """Return percentage rounded to 1 decimal place (0.0 if total is zero)."""
    return round((part / total) * 100, 1) if total else 0.0


def _is_true(value) -> bool:
    """Return True only for non-null truthy values (prevents bool(NaN) == True)."""
    return bool(value) if pd.notna(value) else False


def _bool_series(df: pd.DataFrame, col: str) -> pd.Series:
    """Return a clean non-null boolean Series for `col` without pandas fillna warnings."""
    return df[col].map(_is_true).astype(bool)


def _display_author(value) -> str:
    """Format author logins, replacing missing/deleted/blank accounts cleanly."""
    if value is None or pd.isna(value):
        return "(deleted)"
    text = str(value).strip()
    return text if text else "(deleted)"


def _md_cell(value) -> str:
    """Escape pipe characters and collapse newlines for safe Markdown table cells."""
    if value is None or pd.isna(value):
        return ""
    return (
        str(value)
        .replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
    )


def infer_repo_from_df(df: pd.DataFrame) -> str | None:
    """Extract a validated `owner/repo` from the first GitHub PR URL in `df`, if available."""
    if df.empty or "html_url" not in df.columns:
        return None
    for url in df["html_url"].dropna().astype(str):
        repo = parse_repo_from_pr_url(url)
        if repo:
            return repo
    return None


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
        return [str(item) for item in value if pd.notna(item) and str(item)]
    return []


def _failure_reason(row: pd.Series) -> str:
    """Build a plain-English reason string for one non-compliant PR."""
    reasons = []
    if not _is_true(row["review_passed"]):
        rev_notes = []
        if _is_true(row["has_unresolved_changes_requested"]):
            rev_notes.append("unresolved change request")
        if _is_true(row["approved_on_older_commit"]):
            rev_notes.append("approved on older commit only")
        if _is_true(row["self_merged_without_review"]):
            rev_notes.append("self-merged without review")
        label = ", ".join(rev_notes) if rev_notes else "no qualifying human approval"
        reasons.append(f"Review: {label}")

    if not _is_true(row["checks_passed"]):
        if _is_true(row["no_checks_configured"]):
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
    repo_name: str = UNKNOWN_REPO_LABEL,
) -> None:
    """Create a 2-panel PNG: auto-bucketed compliance volume and control pass/fail counts."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Parse ISO timestamps into UTC datetime objects without mutating `df`.
    merged_ts = pd.to_datetime(df["merged_at"], utc=True, format="ISO8601")
    valid_mask = merged_ts.notna()
    if not valid_mask.any():
        raise ValueError("No valid merged_at timestamps found; cannot build compliance chart.")

    valid_ts = merged_ts[valid_mask]
    bucket_info = _choose_time_bucket(valid_ts)
    comp_bool = _bool_series(df, "compliant")
    rev_bool = _bool_series(df, "review_passed")
    chk_bool = _bool_series(df, "checks_passed")

    bucket_df = pd.DataFrame({
        "bucket": bucket_info["buckets"],
        "compliant": comp_bool[valid_mask],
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
        int(comp_bool.sum()),
        int(rev_bool.sum()),
        int(chk_bool.sum()),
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
    chart_filename: str = DEFAULT_CHART_FILENAME,
    manifest: dict | None = None,
) -> str:
    """Generate a plain-language manager summary in Markdown."""
    total_prs = len(df)
    comp_bool = _bool_series(df, "compliant")
    rev_bool = _bool_series(df, "review_passed")
    chk_bool = _bool_series(df, "checks_passed")

    compliant = int(comp_bool.sum())
    review_pass = int(rev_bool.sum())
    checks_pass = int(chk_bool.sum())

    review_only_fail = int((~rev_bool & chk_bool).sum())
    checks_only_fail = int((rev_bool & ~chk_bool).sum())
    both_fail = int((~rev_bool & ~chk_bool).sum())

    bot_prs = int(_bool_series(df, "author_is_bot").sum())
    older_commit = int(_bool_series(df, "approved_on_older_commit").sum())
    unresolved_cr = int(_bool_series(df, "has_unresolved_changes_requested").sum())
    self_merged = int(_bool_series(df, "self_merged_without_review").sum())
    no_checks = int(_bool_series(df, "no_checks_configured").sum())
    reruns = int(_bool_series(df, "had_check_reruns").sum())

    hours = df["time_to_merge_hours"].dropna()
    median_hours = round(float(hours.median()), 2) if not hours.empty else 0.0
    mean_hours = round(float(hours.mean()), 2) if not hours.empty else 0.0

    merged_ts = pd.to_datetime(df["merged_at"], utc=True, format="ISO8601")
    valid_ts = merged_ts.dropna()
    if valid_ts.empty:
        span_start = span_end = "n/a"
        bucket_note = "unavailable (no valid merged_at timestamps)"
    else:
        span_start = valid_ts.min().strftime("%Y-%m-%d %H:%M UTC")
        span_end = valid_ts.max().strftime("%Y-%m-%d %H:%M UTC")
        bucket_note = _choose_time_bucket(valid_ts)["summary_note"]

    # Prefer manifest repo, then infer from PR URLs, then neutral unknown label.
    repo_name = (manifest or {}).get("repo") or infer_repo_from_df(df) or UNKNOWN_REPO_LABEL
    cr_phrase = "PR was" if unresolved_cr == 1 else "PRs were"
    no_checks_word = "PR" if no_checks == 1 else "PRs"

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
        f"* **Unresolved change requests:** **{unresolved_cr}** {cr_phrase} merged while a reviewer still had an open change request.",
        f"* **Stale approvals:** **{older_commit}** PR(s) were approved on an earlier commit, then updated before merge without a fresh approval.",
        f"* **Self-merged without review:** **{self_merged}** PR(s) were merged by their own author with zero qualifying human approvals.",
        f"* **Bot-authored PRs:** **{bot_prs}** PR(s) were opened by automation/bots (bots are excluded from counting as human reviewers).",
        f"* **Check reliability:** **{reruns}** PR(s) required at least one CI check re-run; **{no_checks}** {no_checks_word} had zero checks configured.",
        "",
        "## Top 5 Authors with Non-Compliant Merges",
        "",
    ]

    failed_df = df[~comp_bool].sort_values("pr_number")
    if failed_df.empty:
        lines.append("No authors had non-compliant merges in this window.")
    else:
        # Normalize missing/deleted logins identically on both sides to prevent KeyError and `nan`.
        author_key = df["author"].map(_display_author)
        failed_author_key = failed_df["author"].map(_display_author)
        total_by_author = author_key.value_counts()

        author_rows = []
        for author, grp in failed_df.groupby(failed_author_key):
            non_comp = len(grp)
            tot_author = int(total_by_author[author])
            rev_fail = int((~_bool_series(grp, "review_passed")).sum())
            chk_fail = int((~_bool_series(grp, "checks_passed")).sum())
            author_rows.append((author, non_comp, tot_author, rev_fail, chk_fail))

        # Most non-compliant first, then highest total PRs, then alphabetical tie-break.
        author_rows.sort(key=lambda r: (-r[1], -r[2], r[0]))
        top_rows = author_rows[:5]

        lines.extend([
            "| Author | Non-Compliant PRs | Total Merged PRs | Non-Compliance Rate | Failure Breakdown |",
            "|---|---|---|---|---|",
        ])
        for author, non_comp, tot_author, rev_fail, chk_fail in top_rows:
            lines.append(
                f"| `{_md_cell(author)}` | {non_comp} | {tot_author} | "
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
            safe_author = _md_cell(_display_author(row["author"]))
            safe_title = _md_cell(row["title"])
            safe_reason = _md_cell(_failure_reason(row))
            pr_num = int(row["pr_number"])
            html_url = row["html_url"]
            pr_link = (
                f"[#{pr_num}]({html_url})"
                if pd.notna(html_url) and str(html_url).strip()
                else f"#{pr_num}"
            )
            hours_display = (
                row["time_to_merge_hours"] if pd.notna(row["time_to_merge_hours"]) else "n/a"
            )
            lines.append(
                f"| {pr_link} | `{safe_author}` | {hours_display} | "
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
        found = manifest.get("prs_found", "n/a")
        targeted = manifest.get("prs_targeted")
        # Show targeted count when --limit caused a subset of discovered PRs to be processed.
        found_label = (
            f"{found} found ({targeted} targeted)"
            if targeted is not None and targeted != found
            else f"{found} found"
        )
        lines.extend([
            f"* **Extract window (manifest):** {manifest.get('start', 'n/a')} to {manifest.get('end', 'n/a')}",
            f"* **PRs found / fetched / cached:** {found_label} — "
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
        "* **Conservative check scope:** Branch-protection required-check rules typically require admin access to read via the GitHub API, so every reported check run and external commit status is evaluated rather than only required checks. Some check-only failures may therefore reflect non-blocking jobs.",
        "",
    ])

    return "\n".join(lines)


def run_report(
    in_path: str | Path = DEFAULT_COMPLIANCE_JSON,
    data_dir: str | Path = DEFAULT_PROCESSED_DIR,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
    manifest_path: str | Path | None = None,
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

    df = pd.DataFrame(records)
    repo_name = (manifest or {}).get("repo") or infer_repo_from_df(df) or UNKNOWN_REPO_LABEL

    csv_path = Path(data_dir) / DEFAULT_COMPLIANCE_CSV.name
    parquet_path = Path(data_dir) / DEFAULT_COMPLIANCE_PARQUET.name
    chart_path = Path(report_dir) / DEFAULT_CHART_FILENAME
    summary_path = Path(report_dir) / DEFAULT_SUMMARY_FILENAME

    save_tabular_exports(df, csv_path, parquet_path)
    build_compliance_chart(df, chart_path, repo_name=repo_name)

    summary_text = build_summary_markdown(
        df,
        chart_filename=chart_path.name,
        manifest=manifest,
    )
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(summary_text, encoding="utf-8")

    compliant_count = int(_bool_series(df, "compliant").sum())
    log.info("Wrote CSV -> %s", csv_path)
    log.info("Wrote Parquet -> %s", parquet_path)
    log.info("Wrote chart -> %s", chart_path)
    log.info("Wrote summary -> %s", summary_path)

    return {
        "total_prs": len(df),
        "compliant_prs": compliant_count,
        "compliance_rate": _pct(compliant_count, len(df)),
        "csv_path": str(csv_path),
        "parquet_path": str(parquet_path),
        "chart_path": str(chart_path),
        "summary_path": str(summary_path),
    }


def main() -> None:
    """CLI entry point for `python -m src.report`."""
    default_in = DEFAULT_COMPLIANCE_JSON.as_posix()
    default_data_dir = DEFAULT_PROCESSED_DIR.as_posix()
    default_report_dir = DEFAULT_REPORT_DIR.as_posix()
    default_raw_root = DEFAULT_RAW_ROOT.as_posix()

    parser = argparse.ArgumentParser(description="Generate compliance exports, chart, and summary.")
    parser.add_argument("--in", dest="in_path", default=default_in)
    parser.add_argument("--data-dir", default=default_data_dir)
    parser.add_argument("--report-dir", default=default_report_dir)
    parser.add_argument(
        "--raw-root",
        default=default_raw_root,
        help=f"Root folder used to auto-detect manifest.json when --manifest is omitted (default {default_raw_root}).",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="Optional path to extract manifest.json (auto-detected from PR URLs under --raw-root if omitted).",
    )
    args = parser.parse_args()

    setup_logging()
    manifest_arg = args.manifest
    if manifest_arg is None and Path(args.in_path).exists():
        records = read_json(Path(args.in_path))
        if isinstance(records, list) and records:
            inferred = infer_repo_from_df(pd.DataFrame(records))
            if inferred:
                candidate = manifest_path_for_repo(inferred, args.raw_root)
                if candidate.exists():
                    manifest_arg = str(candidate)

    run_report(args.in_path, args.data_dir, args.report_dir, manifest_arg)


if __name__ == "__main__":
    main()