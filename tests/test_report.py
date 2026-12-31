"""Unit tests for Task 4 - src/report.py."""

# --- Third-party libraries ---
import pandas as pd
import pytest

# --- Module and helpers under test ---
from src.report import (
    _choose_time_bucket,
    _failure_reason,
    _pct,
    build_compliance_chart,
    build_summary_markdown,
    infer_repo_from_df,
    main as report_main,
    run_report,
    save_tabular_exports,
)
from src.utils import UNKNOWN_REPO_LABEL, write_json


def _make_record(repo: str = "o/r", **overrides) -> dict:
    """Build a valid compliant PR compliance record with optional overrides."""
    pr_number = overrides.get("pr_number", 100)
    base = {
        "pr_number": pr_number,
        "title": "Sample PR title",
        "author": "alice",
        "author_is_bot": False,
        "merged_by": "bob",
        "created_at": "2026-12-12T00:00:00Z",
        "merged_at": "2026-12-12T06:00:00Z",
        "time_to_merge_hours": 6.0,
        "head_sha": "abc123",
        "html_url": f"https://github.com/{repo}/pull/{pr_number}",
        "review_passed": True,
        "approver_count": 1,
        "has_unresolved_changes_requested": False,
        "approved_on_older_commit": False,
        "self_merged_without_review": False,
        "checks_passed": True,
        "total_checks": 5,
        "passed_checks": 5,
        "failed_checks": [],
        "failed_check_count": 0,
        "had_check_reruns": False,
        "no_checks_configured": False,
        "compliant": True,
    }
    base.update(overrides)
    return base


def test_pct_normal_and_zero():
    """Percentages round to 1 decimal place and safely return 0.0 when total is zero."""
    assert _pct(48, 55) == 87.3
    assert _pct(1, 3) == 33.3
    assert _pct(0, 0) == 0.0


def test_failure_reason_variants():
    """Verify plain-English failure reason strings for review, check, combined, CSV, and NaN inputs."""
    # Review: older commit + self-merged
    row_rev = pd.Series(_make_record(
        review_passed=False,
        approved_on_older_commit=True,
        self_merged_without_review=True,
        compliant=False,
    ))
    assert _failure_reason(row_rev) == (
        "Review: approved on older commit only, self-merged without review"
    )

    # Review: unresolved CR
    row_cr = pd.Series(_make_record(
        review_passed=False,
        has_unresolved_changes_requested=True,
        compliant=False,
    ))
    assert _failure_reason(row_cr) == "Review: unresolved change request"

    # Review: fallback when no specific flag is set
    row_none = pd.Series(_make_record(review_passed=False, approver_count=0, compliant=False))
    assert _failure_reason(row_none) == "Review: no qualifying human approval"

    # Checks: no checks configured
    row_no_checks = pd.Series(_make_record(
        checks_passed=False,
        total_checks=0,
        passed_checks=0,
        failed_checks=[],
        failed_check_count=0,
        no_checks_configured=True,
        compliant=False,
    ))
    assert _failure_reason(row_no_checks) == "Checks: none configured"

    # Both failed
    row_both = pd.Series(_make_record(
        review_passed=False,
        approver_count=0,
        checks_passed=False,
        failed_checks=["lint", "pytest"],
        failed_check_count=2,
        passed_checks=3,
        compliant=False,
    ))
    assert _failure_reason(row_both) == (
        "Review: no qualifying human approval; Checks: 2 failed (lint, pytest)"
    )

    # Checks: works when failed_checks was read back as a CSV string
    row_csv = pd.Series(_make_record(
        checks_passed=False,
        failed_checks="lint, pytest",
        failed_check_count=2,
        compliant=False,
    ))
    assert _failure_reason(row_csv) == "Checks: 2 failed (lint, pytest)"

    # NaN boolean flags must be treated as False rather than truthy
    row_nan = pd.Series(_make_record(
        review_passed=False,
        approver_count=0,
        has_unresolved_changes_requested=float("nan"),
        approved_on_older_commit=float("nan"),
        self_merged_without_review=float("nan"),
        checks_passed=False,
        no_checks_configured=float("nan"),
        failed_checks=["pytest"],
        failed_check_count=1,
        compliant=False,
    ))
    assert _failure_reason(row_nan) == (
        "Review: no qualifying human approval; Checks: 1 failed (pytest)"
    )


def test_infer_repo_from_df_and_unknown_fallback():
    """infer_repo_from_df() extracts owner/repo from PR URLs and falls back cleanly."""
    assert infer_repo_from_df(pd.DataFrame()) is None
    assert infer_repo_from_df(pd.DataFrame([{"pr_number": 1}])) is None

    df_mixed = pd.DataFrame([
        _make_record(pr_number=1, html_url=None),
        _make_record(pr_number=2, html_url="https://example.com/not-github/1"),
        _make_record(pr_number=3, repo="acme/widget"),
    ])
    assert infer_repo_from_df(df_mixed) == "acme/widget"

    df_unknown = pd.DataFrame([_make_record(pr_number=1, html_url=None)])
    md = build_summary_markdown(df_unknown)
    assert f"**Repository:** `{UNKNOWN_REPO_LABEL}`" in md


def test_save_tabular_exports_round_trip(tmp_path):
    """CSV flattens failed_checks text while Parquet keeps list[str] without mutating df."""
    df = pd.DataFrame([
        _make_record(pr_number=1),
        _make_record(
            pr_number=2,
            compliant=False,
            checks_passed=False,
            failed_checks=["lint", "pytest"],
            failed_check_count=2,
        ),
    ])
    csv_path = tmp_path / "data" / "pr_compliance.csv"
    parquet_path = tmp_path / "data" / "pr_compliance.parquet"

    save_tabular_exports(df, csv_path, parquet_path)

    csv_df = pd.read_csv(csv_path)
    pq_df = pd.read_parquet(parquet_path)

    assert len(csv_df) == 2
    assert len(pq_df) == 2
    assert list(csv_df.columns) == list(df.columns)
    assert list(pq_df.columns) == list(df.columns)
    assert bool(pq_df.loc[0, "compliant"]) is True
    assert bool(pq_df.loc[1, "compliant"]) is False
    # CSV flattens failed_checks to plain text; empty cell reads back as NaN
    assert pd.isna(csv_df.loc[0, "failed_checks"])
    assert csv_df.loc[1, "failed_checks"] == "lint, pytest"
    assert int(csv_df.loc[1, "failed_check_count"]) == 2
    # Parquet preserves structured list[str], and original df is untouched
    assert list(pq_df.loc[0, "failed_checks"]) == []
    assert list(pq_df.loc[1, "failed_checks"]) == ["lint", "pytest"]
    assert df.loc[1, "failed_checks"] == ["lint", "pytest"]


def test_build_compliance_chart_creates_png(tmp_path):
    """Chart builder writes a real PNG image file (verified via 8-byte PNG magic header)."""
    df = pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-12T02:00:00Z"),
        _make_record(
            pr_number=2,
            merged_at="2026-12-12T10:00:00Z",
            checks_passed=False,
            failed_checks=["pytest"],
            failed_check_count=1,
            compliant=False,
        ),
    ])
    chart_path = tmp_path / "reports" / "compliance_chart.png"

    build_compliance_chart(df, chart_path)

    assert chart_path.exists()
    # Verify real PNG signature header bytes.
    assert chart_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_build_compliance_chart_rejects_all_missing_timestamps(tmp_path):
    """Chart builder raises ValueError when every merged_at timestamp is missing."""
    df = pd.DataFrame([_make_record(pr_number=1, merged_at=None)])
    with pytest.raises(ValueError, match="No valid merged_at timestamps"):
        build_compliance_chart(df, tmp_path / "compliance_chart.png")


def test_build_summary_markdown_counts_and_escaping():
    """Verify summary rates, inferred repo, chart/PR links, pipe escaping, and newline collapsing."""
    df = pd.DataFrame([
        _make_record(pr_number=101),
        _make_record(
            pr_number=102,
            title="Fix A | B\nline 2",
            html_url="https://github.com/o/r/pull/102",
            review_passed=False,
            approved_on_older_commit=True,
            approver_count=0,
            compliant=False,
        ),
    ])

    md = build_summary_markdown(df, chart_filename="my_chart.png")

    assert "**Repository:** `o/r`" in md
    assert "1 / 2 | **50.0%**" in md
    assert "![PR Compliance Overview](my_chart.png)" in md
    assert "[#102](https://github.com/o/r/pull/102)" in md
    assert "Fix A \\| B line 2" in md
    assert "Review: approved on older commit only" in md


def test_build_summary_markdown_all_compliant():
    """Clean datasets render the 'all merged PRs passed' message instead of an empty table."""
    df = pd.DataFrame([_make_record(pr_number=1)])
    md = build_summary_markdown(df)
    assert "All merged PRs in this window passed both code review and automated checks." in md


def test_build_summary_markdown_handles_nulls_deleted_authors_and_grammar():
    """Handle missing timestamps/hours/URLs, deleted authors, NaN flags, and singular grammar."""
    df_nulls = pd.DataFrame([
        _make_record(
            pr_number=10,
            author=None,
            merged_at=None,
            time_to_merge_hours=float("nan"),
            html_url=None,
            title="Null | row\nsecond line",
            review_passed=False,
            approver_count=0,
            has_unresolved_changes_requested=float("nan"),
            approved_on_older_commit=float("nan"),
            self_merged_without_review=float("nan"),
            author_is_bot=float("nan"),
            had_check_reruns=float("nan"),
            no_checks_configured=float("nan"),
            compliant=False,
        ),
        _make_record(
            pr_number=11,
            author="   ",
            merged_at=None,
            time_to_merge_hours=float("nan"),
            html_url=None,
            compliant=True,
        ),
    ])

    md_nulls = build_summary_markdown(df_nulls)
    assert "**Window Covered:** n/a to n/a (2 merged PRs)" in md_nulls
    assert "unavailable (no valid merged_at timestamps)" in md_nulls
    assert "**0.0 hours** (average: **0.0 hours**)" in md_nulls
    assert "**0** PRs were merged while a reviewer still had an open change request." in md_nulls
    assert "**0** PRs had zero checks configured." in md_nulls
    assert "| `(deleted)` | 1 | 2 | 50.0% | 1 review, 0 checks |" in md_nulls
    assert "| #10 | `(deleted)` | n/a | Review: no qualifying human approval | Null \\| row second line |" in md_nulls
    assert "**Missing `merged_at` timestamps:** 2" in md_nulls

    # Singular grammar when exactly 1 unresolved CR and 1 zero-checks PR exist.
    df_singular = pd.DataFrame([
        _make_record(
            pr_number=20,
            review_passed=False,
            approver_count=0,
            has_unresolved_changes_requested=True,
            checks_passed=False,
            total_checks=0,
            passed_checks=0,
            no_checks_configured=True,
            compliant=False,
        ),
    ])
    md_singular = build_summary_markdown(df_singular)
    assert "**1** PR was merged while a reviewer still had an open change request." in md_singular
    assert "**1** PR had zero checks configured." in md_singular


def test_build_summary_markdown_shows_targeted_count_and_neutral_methodology():
    """Display prs_targeted only when it differs from prs_found, without hardcoded HTTP 403 text."""
    df = pd.DataFrame([_make_record(pr_number=1)])

    md_limited = build_summary_markdown(df, manifest={
        "repo": "org/demo",
        "start": "2026-12-12",
        "end": "2026-12-12",
        "prs_found": 20,
        "prs_targeted": 5,
        "prs_fetched_this_run": 5,
        "prs_skipped_already_saved": 0,
        "failures": [],
        "api_calls_this_run": 20,
        "rate_limit_waits": 0,
        "finished_at": "2026-12-12T12:00:00+00:00",
    })
    assert "20 found (5 targeted)" in md_limited
    assert "HTTP 403" not in md_limited
    assert "typically require admin access" in md_limited

    md_full = build_summary_markdown(df, manifest={
        "repo": "org/demo",
        "start": "2026-12-12",
        "end": "2026-12-12",
        "prs_found": 5,
        "prs_targeted": 5,
        "prs_fetched_this_run": 5,
        "prs_skipped_already_saved": 0,
        "failures": [],
        "api_calls_this_run": 20,
        "rate_limit_waits": 0,
        "finished_at": "2026-12-12T12:00:00+00:00",
    })
    assert "5 found —" in md_full
    assert "targeted" not in md_full


def test_run_report_end_to_end(tmp_path):
    """End-to-end check verifying CSV, Parquet, chart PNG, summary.md, and return metrics."""
    in_path = tmp_path / "pr_compliance.json"
    data_dir = tmp_path / "processed"
    report_dir = tmp_path / "reports"

    write_json(in_path, [
        _make_record(pr_number=1, merged_at="2026-12-12T04:00:00Z"),
        _make_record(
            pr_number=2,
            merged_at="2026-12-12T12:00:00Z",
            checks_passed=False,
            failed_checks=["build", "lint", "pytest"],
            failed_check_count=3,
            compliant=False,
        ),
    ])

    result = run_report(str(in_path), str(data_dir), str(report_dir))

    assert result["total_prs"] == 2
    assert result["compliant_prs"] == 1
    assert result["compliance_rate"] == 50.0
    assert (data_dir / "pr_compliance.csv").exists()
    assert (data_dir / "pr_compliance.parquet").exists()
    assert (report_dir / "compliance_chart.png").exists()
    assert (report_dir / "summary.md").exists()
    summary = (report_dir / "summary.md").read_text(encoding="utf-8")
    assert "**Repository:** `o/r`" in summary
    assert "Checks: 3 failed (build, lint, pytest)" in summary


def test_run_report_empty_input_raises(tmp_path):
    """Empty processed JSON raises ValueError instead of creating blank artifacts."""
    in_path = tmp_path / "empty.json"
    write_json(in_path, [])

    with pytest.raises(ValueError, match="No PR records found"):
        run_report(str(in_path), str(tmp_path / "out"), str(tmp_path / "reports"))


def test_choose_time_bucket_switches_by_span():
    """Buckets switch automatically: 6-hour (<=3d), daily (<=21d), Monday-aligned weekly (>21d)."""
    ts_6h = pd.to_datetime(
        pd.Series(["2026-12-12T00:00:00Z", "2026-12-13T12:00:00Z"]),
        utc=True,
        format="ISO8601",
    )
    res_6h = _choose_time_bucket(ts_6h)
    assert res_6h["title"] == "Compliance Rate by 6-Hour Merge Window"
    assert "6-hour UTC buckets" in res_6h["summary_note"]

    # Boundary: exactly 3 days stays in 6-hour buckets.
    ts_exact_3d = pd.to_datetime(
        pd.Series(["2026-12-10T00:00:00Z", "2026-12-13T00:00:00Z"]),
        utc=True,
        format="ISO8601",
    )
    assert _choose_time_bucket(ts_exact_3d)["title"] == "Compliance Rate by 6-Hour Merge Window"

    # Between 3 and 21 days -> daily.
    ts_daily = pd.to_datetime(
        pd.Series(["2026-12-01T00:00:00Z", "2026-12-10T00:00:00Z"]),
        utc=True,
        format="ISO8601",
    )
    res_daily = _choose_time_bucket(ts_daily)
    assert res_daily["title"] == "Compliance Rate by Day"
    assert "daily UTC buckets" in res_daily["summary_note"]

    # Over 21 days -> weekly Monday-aligned UTC buckets.
    ts_weekly = pd.to_datetime(
        pd.Series(["2026-10-08T14:00:00Z", "2026-11-15T18:00:00Z"]),
        utc=True,
        format="ISO8601",
    )
    res_weekly = _choose_time_bucket(ts_weekly)
    assert res_weekly["title"] == "Compliance Rate by Week"
    assert (res_weekly["buckets"].dt.day_of_week == 0).all()
    assert res_weekly["buckets"].iloc[0] == pd.Timestamp("2026-10-05T00:00:00Z")


def test_build_summary_markdown_top_five_authors():
    """Top 5 table orders by non-compliant count, total PRs, then name — excluding rank #6."""
    records = [
        _make_record(pr_number=1, author="top_author", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=2, author="top_author", compliant=False, review_passed=False, approver_count=0),
        _make_record(pr_number=3, author="top_author", compliant=True),
        _make_record(pr_number=4, author="busy_one", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=5, author="busy_one", compliant=True),
        _make_record(pr_number=6, author="busy_one", compliant=True),
        _make_record(pr_number=7, author="alpha", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=8, author="beta", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=9, author="gamma", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=10, author="zeta", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
    ]

    md = build_summary_markdown(pd.DataFrame(records))

    assert "## Top 5 Authors with Non-Compliant Merges" in md
    assert "| `top_author` | 2 | 3 | 66.7% | 1 review, 1 checks |" in md
    assert "| `busy_one` | 1 | 3 | 33.3% | 0 review, 1 checks |" in md
    assert "| `alpha` | 1 | 1 | 100.0% | 0 review, 1 checks |" in md
    assert "| `beta` | 1 | 1 | 100.0% | 0 review, 1 checks |" in md
    assert "| `gamma` | 1 | 1 | 100.0% | 0 review, 1 checks |" in md

    # zeta ranks #6 alphabetically and should appear in the full PR table, not the Top 5 table.
    top5_section = (
        md.split("## Top 5 Authors with Non-Compliant Merges")[1]
        .split("## Non-Compliant Pull Requests")[0]
    )
    assert "`zeta`" not in top5_section
    assert "`zeta`" in md


def test_build_summary_markdown_manifest_fallback_and_no_failed_authors():
    """Verify graceful placeholder text when manifest is omitted and zero authors failed."""
    df = pd.DataFrame([_make_record(pr_number=1)])
    md = build_summary_markdown(df)
    assert "No authors had non-compliant merges in this window." in md
    assert "**Extract manifest:** Not provided or not found" in md


def test_run_report_with_manifest_and_missing_manifest(tmp_path):
    """Manifest stats render when present and fall back cleanly with a warning when missing."""
    in_path = tmp_path / "pr_compliance.json"
    manifest_path = tmp_path / "manifest.json"

    write_json(in_path, [
        _make_record(pr_number=1, merged_at="2026-12-01T02:00:00Z"),
        _make_record(
            pr_number=2,
            merged_at="2026-12-10T02:00:00Z",
            compliant=False,
            checks_passed=False,
            failed_checks=["pytest"],
            failed_check_count=1,
        ),
    ])
    write_json(manifest_path, {
        "repo": "org/example-repo",
        "start": "2026-12-01",
        "end": "2026-12-10",
        "prs_found": 20,
        "prs_fetched_this_run": 15,
        "prs_skipped_already_saved": 5,
        "failures": [{"pr": 99, "error": "timeout"}],
        "api_calls_this_run": 60,
        "rate_limit_waits": 1,
        "finished_at": "2026-12-10T12:00:00+00:00",
    })

    # Manifest exists -> includes repo name and extract quality stats.
    res = run_report(
        str(in_path),
        str(tmp_path / "proc1"),
        str(tmp_path / "rep1"),
        manifest_path=str(manifest_path),
    )
    summary = (tmp_path / "rep1" / "summary.md").read_text(encoding="utf-8")
    assert "**Repository:** `org/example-repo`" in summary
    assert "**Extract failures:** 1" in summary
    assert "**API calls (latest run):** 60" in summary
    assert "**Rate-limit waits (latest run):** 1" in summary
    assert "daily UTC buckets" in summary
    assert res["total_prs"] == 2

    # Missing manifest path -> warns and falls back cleanly without crashing.
    run_report(
        str(in_path),
        str(tmp_path / "proc2"),
        str(tmp_path / "rep2"),
        manifest_path=str(tmp_path / "missing.json"),
    )
    summary_missing = (tmp_path / "rep2" / "summary.md").read_text(encoding="utf-8")
    assert "**Extract manifest:** Not provided or not found" in summary_missing


def test_report_main_auto_detects_manifest_from_raw_root(tmp_path, monkeypatch):
    """CLI main() locates manifest.json from PR URLs under --raw-root when --manifest is omitted."""
    in_path = tmp_path / "processed" / "pr_compliance.json"
    data_dir = tmp_path / "processed"
    report_dir = tmp_path / "reports"
    raw_root = tmp_path / "raw"

    write_json(in_path, [_make_record(pr_number=1, repo="org/demo")])
    write_json(raw_root / "org__demo" / "manifest.json", {
        "repo": "org/demo",
        "start": "2026-12-12",
        "end": "2026-12-12",
        "prs_found": 1,
        "prs_fetched_this_run": 1,
        "prs_skipped_already_saved": 0,
        "failures": [],
        "api_calls_this_run": 12,
        "rate_limit_waits": 0,
        "finished_at": "2026-12-12T12:00:00+00:00",
    })

    monkeypatch.setattr(
        "sys.argv",
        [
            "src.report",
            "--in", str(in_path),
            "--data-dir", str(data_dir),
            "--report-dir", str(report_dir),
            "--raw-root", str(raw_root),
        ],
    )
    report_main()

    summary = (report_dir / "summary.md").read_text(encoding="utf-8")
    assert "**Repository:** `org/demo`" in summary
    assert "**API calls (latest run):** 12" in summary