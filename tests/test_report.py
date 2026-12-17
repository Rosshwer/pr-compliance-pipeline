"""Unit tests for Task 4 - src/report.py."""
import pandas as pd
import pytest

from src.report import (
    _failure_reason,
    _pct,
    build_compliance_chart,
    build_summary_markdown,
    run_report,
    save_tabular_exports,
)
from src.utils import write_json


def _make_record(**overrides) -> dict:
    """Build a valid compliant PR compliance record with optional overrides."""
    base = {
        "pr_number": 100,
        "title": "Sample PR title",
        "author": "alice",
        "author_is_bot": False,
        "merged_by": "bob",
        "created_at": "2026-12-12T00:00:00Z",
        "merged_at": "2026-12-12T06:00:00Z",
        "time_to_merge_hours": 6.0,
        "head_sha": "abc123",
        "html_url": "https://github.com/home-assistant/core/pull/100",
        "review_passed": True,
        "approver_count": 1,
        "has_unresolved_changes_requested": False,
        "approved_on_older_commit": False,
        "self_merged_without_review": False,
        "checks_passed": True,
        "total_checks": 5,
        "passed_checks": 5,
        "failed_checks": 0,
        "had_check_reruns": False,
        "no_checks_configured": False,
        "compliant": True,
    }
    base.update(overrides)
    return base


def test_pct_normal_and_zero():
    assert _pct(48, 55) == 87.3
    assert _pct(1, 3) == 33.3
    assert _pct(0, 0) == 0.0


def test_failure_reason_variants():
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
        failed_checks=0,
        no_checks_configured=True,
        compliant=False,
    ))
    assert _failure_reason(row_no_checks) == "Checks: none configured"

    # Both failed
    row_both = pd.Series(_make_record(
        review_passed=False,
        approver_count=0,
        checks_passed=False,
        failed_checks=2,
        passed_checks=3,
        compliant=False,
    ))
    assert _failure_reason(row_both) == "Review: no qualifying human approval; Checks: 2 failed"


def test_save_tabular_exports_round_trip(tmp_path):
    df = pd.DataFrame([
        _make_record(pr_number=1),
        _make_record(pr_number=2, compliant=False, checks_passed=False, failed_checks=1),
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


def test_build_compliance_chart_creates_png(tmp_path):
    df = pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-12T02:00:00Z"),
        _make_record(
            pr_number=2,
            merged_at="2026-12-12T10:00:00Z",
            checks_passed=False,
            failed_checks=1,
            compliant=False,
        ),
    ])
    chart_path = tmp_path / "reports" / "compliance_chart.png"

    build_compliance_chart(df, chart_path)

    assert chart_path.exists()
    # Verify real PNG signature header bytes.
    assert chart_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_build_summary_markdown_counts_and_escaping():
    df = pd.DataFrame([
        _make_record(pr_number=101),
        _make_record(
            pr_number=102,
            title="Fix A | B",
            html_url="https://github.com/home-assistant/core/pull/102",
            review_passed=False,
            approved_on_older_commit=True,
            approver_count=0,
            compliant=False,
        ),
    ])

    md = build_summary_markdown(df, chart_filename="my_chart.png")

    assert "1 / 2 | **50.0%**" in md
    assert "![PR Compliance Overview](my_chart.png)" in md
    assert "[#102](https://github.com/home-assistant/core/pull/102)" in md
    assert "Fix A \\| B" in md
    assert "Review: approved on older commit only" in md


def test_build_summary_markdown_all_compliant():
    df = pd.DataFrame([_make_record(pr_number=1)])
    md = build_summary_markdown(df)
    assert "All merged PRs in this window passed both code review and automated checks." in md


def test_run_report_end_to_end(tmp_path):
    in_path = tmp_path / "pr_compliance.json"
    data_dir = tmp_path / "processed"
    report_dir = tmp_path / "reports"

    write_json(in_path, [
        _make_record(pr_number=1, merged_at="2026-12-12T04:00:00Z"),
        _make_record(
            pr_number=2,
            merged_at="2026-12-12T12:00:00Z",
            checks_passed=False,
            failed_checks=3,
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


def test_run_report_empty_input_raises(tmp_path):
    in_path = tmp_path / "empty.json"
    write_json(in_path, [])

    with pytest.raises(ValueError, match="No PR records found"):
        run_report(str(in_path), str(tmp_path / "out"), str(tmp_path / "reports"))