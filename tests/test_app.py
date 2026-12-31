"""Unit tests for Task 5 - src/app.py helper functions."""

# --- Built-in Python library imports ---
from datetime import date  # Fixed UTC dates for filter and preset assertions

# --- Third-party libraries ---
import pandas as pd
import pytest

# --- Module and helpers under test ---
from src.app import (
    POLICY_BOT_REVIEWS,
    POLICY_SELF_MERGE,
    POLICY_STRICT,
    _parse_raw_root,
    apply_strictness_policy,
    build_control_breakdown_table,
    build_day_presets,
    build_pr_display_table,
    build_time_bucket_table,
    build_top_authors_table,
    compute_kpis,
    filter_prs,
    find_missing_dates,
    has_bot_review_data,
    load_compliance_data,
    load_manifest,
    prepare_dataframe,
    resolve_manifest_path,
    resolve_preset_range,
    summarize_policy_impact,
)
from src.utils import DEFAULT_RAW_ROOT, UNKNOWN_REPO_LABEL, write_json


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
        "bot_approver_count": 0,
        "bot_has_unresolved_changes_requested": False,
        "bot_approved_on_older_commit": False,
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


def test_load_compliance_data_prefers_parquet_and_falls_back_to_json(tmp_path):
    """Loader reads JSON when Parquet is absent, and prefers Parquet when both exist."""
    parquet_path = tmp_path / "pr_compliance.parquet"
    json_path = tmp_path / "pr_compliance.json"

    write_json(json_path, [_make_record(pr_number=2)])
    # Fallback when parquet does not exist
    df_json = load_compliance_data(parquet_path, json_path)
    assert list(df_json["pr_number"]) == [2]

    # Prefer parquet when both exist
    pd.DataFrame([_make_record(pr_number=1)]).to_parquet(parquet_path, index=False)
    df_pq = load_compliance_data(parquet_path, json_path)
    assert list(df_pq["pr_number"]) == [1]


def test_load_compliance_data_missing_raises(tmp_path):
    """Missing both Parquet and JSON raises an actionable FileNotFoundError."""
    with pytest.raises(FileNotFoundError, match="No processed PR compliance dataset found"):
        load_compliance_data(tmp_path / "missing.parquet", tmp_path / "missing.json")


def test_load_manifest_present_and_missing(tmp_path):
    """Manifest loader returns None for None or absent paths and parsed dict when present."""
    assert load_manifest(None) is None

    mp = tmp_path / "manifest.json"
    assert load_manifest(mp) is None

    write_json(mp, {"repo": "org/demo", "prs_found": 5})
    assert load_manifest(mp) == {"repo": "org/demo", "prs_found": 5}


def test_resolve_manifest_path_and_parse_raw_root(tmp_path):
    """Infer manifest path from PR URLs and parse optional --raw-root cleanly."""
    df_known = pd.DataFrame([
        _make_record(pr_number=1, html_url=None),
        _make_record(pr_number=2, repo="acme/widget"),
    ])
    manifest_path, repo_name = resolve_manifest_path(df_known, raw_root=tmp_path)
    assert manifest_path == tmp_path / "acme__widget" / "manifest.json"
    assert repo_name == "acme/widget"

    df_unknown = pd.DataFrame([_make_record(pr_number=1, html_url="https://example.com/1")])
    assert resolve_manifest_path(df_unknown, raw_root=tmp_path) == (None, UNKNOWN_REPO_LABEL)

    assert _parse_raw_root([]) == DEFAULT_RAW_ROOT
    custom_root = tmp_path / "custom_raw"
    assert _parse_raw_root(["--raw-root", str(custom_root), "--other-flag", "123"]) == custom_root


def test_filter_prs_date_status_bots_authors_and_search():
    """Verify date, status, bot-author, author multiselect, and literal text search filters."""
    df = prepare_dataframe(pd.DataFrame([
        _make_record(
            pr_number=1,
            author="alice",
            merged_at="2026-12-12T13:00:00Z",
            review_passed=False,
            approved_on_older_commit=True,
            compliant=False,
            title="Fix auth token",
        ),
        _make_record(
            pr_number=2,
            author="dependabot[bot]",
            author_is_bot=True,
            merged_at="2026-12-13T07:00:00Z",
            checks_passed=False,
            failed_checks=["lint"],
            failed_check_count=1,
            compliant=False,
            title="Update dependency",
        ),
        _make_record(
            pr_number=3,
            author="bob",
            merged_at="2026-12-13T09:00:00Z",
            compliant=True,
            title="Clean change",
        ),
    ]))

    assert len(filter_prs(df, date_range=(date(2026, 12, 13), date(2026, 12, 13)))) == 2
    assert list(filter_prs(df, status="Compliant")["pr_number"]) == [3]
    assert list(filter_prs(df, status="Non-compliant")["pr_number"]) == [1, 2]
    assert list(filter_prs(df, status="Failed Review")["pr_number"]) == [1]
    assert list(filter_prs(df, status="Failed Checks")["pr_number"]) == [2]
    assert list(filter_prs(df, include_bots=False)["pr_number"]) == [1, 3]
    assert list(filter_prs(df, authors=["bob"])["pr_number"]) == [3]
    assert list(filter_prs(df, search_query="older commit")["pr_number"]) == [1]
    assert list(filter_prs(df, search_query="lint")["pr_number"]) == [2]
    assert list(filter_prs(df, search_query="[bot]")["pr_number"]) == [2]
    assert list(filter_prs(df, search_query="2")["pr_number"]) == [2]
    assert filter_prs(df, search_query="no-match").empty


def test_compute_kpis_populated_and_empty():
    """KPI calculator computes exact rates/medians and returns zeros safely on empty slices."""
    df = pd.DataFrame([
        _make_record(pr_number=1, time_to_merge_hours=2.0),
        _make_record(
            pr_number=2,
            time_to_merge_hours=10.0,
            review_passed=False,
            approved_on_older_commit=True,
            checks_passed=False,
            failed_checks=["lint", "pytest"],
            failed_check_count=2,
            had_check_reruns=True,
            compliant=False,
        ),
    ])

    kpis = compute_kpis(df)
    assert kpis["total_prs"] == 2
    assert kpis["compliant_prs"] == 1
    assert kpis["compliance_rate"] == 50.0
    assert kpis["both_failed"] == 1
    assert kpis["both_failed_rate"] == 50.0
    assert kpis["older_commit"] == 1
    assert kpis["reruns"] == 1
    assert kpis["median_hours"] == 6.0

    empty_kpis = compute_kpis(df.iloc[0:0])
    assert empty_kpis["total_prs"] == 0
    assert empty_kpis["compliance_rate"] == 0.0
    assert empty_kpis["both_failed"] == 0
    assert empty_kpis["both_failed_rate"] == 0.0
    assert empty_kpis["median_hours"] == 0.0


def test_build_time_bucket_table_utc_order_and_modes():
    """Time chart table uses single-line chronological UTC labels for 6-hour and daily modes."""
    df_short = pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-12T13:00:00Z", compliant=True),
        _make_record(pr_number=2, merged_at="2026-12-13T07:00:00Z", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
    ])
    long_df, ordered_labels, info = build_time_bucket_table(df_short)
    assert ordered_labels == ["Dec 12 12:00", "Dec 13 06:00"]
    assert all("\n" not in lbl for lbl in ordered_labels)
    assert "6-hour UTC buckets" in info["summary_note"]
    assert len(long_df) == 4  # 2 buckets * 2 statuses

    df_daily = pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-01T01:00:00Z"),
        _make_record(pr_number=2, merged_at="2026-12-10T01:00:00Z"),
    ])
    _, daily_labels, daily_info = build_time_bucket_table(df_daily)
    assert daily_labels == ["Dec 01", "Dec 10"]
    assert "daily UTC buckets" in daily_info["summary_note"]


def test_build_time_bucket_table_empty_all_nat_and_year_boundary():
    """Handle empty/all-NaT inputs cleanly and include years across New Year boundaries."""
    empty_df, empty_labels, empty_info = build_time_bucket_table(pd.DataFrame())
    assert empty_df.empty
    assert empty_labels == []
    assert empty_info["summary_note"] == "no data"

    nat_df, nat_labels, nat_info = build_time_bucket_table(
        pd.DataFrame([_make_record(pr_number=1, merged_at=None)])
    )
    assert nat_df.empty
    assert nat_labels == []
    assert nat_info["summary_note"] == "no valid timestamps"

    # Mixed valid + None row spanning Dec 31 -> Jan 1 (6h buckets with %Y suffix).
    df_new_year_6h = pd.DataFrame([
        _make_record(pr_number=1, merged_at=None),
        _make_record(pr_number=2, merged_at="2026-12-31T10:00:00Z"),
        _make_record(pr_number=3, merged_at="2027-01-01T10:00:00Z"),
    ])
    _, ny_6h_labels, _ = build_time_bucket_table(df_new_year_6h)
    assert ny_6h_labels == ["Dec 31 06:00 2026", "Jan 01 06:00 2027"]

    # Daily span crossing year boundary appends %Y.
    df_new_year_daily = pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-28T10:00:00Z"),
        _make_record(pr_number=2, merged_at="2027-01-02T10:00:00Z"),
    ])
    _, ny_daily_labels, _ = build_time_bucket_table(df_new_year_daily)
    assert ny_daily_labels == ["Dec 28 2026", "Jan 02 2027"]


def test_build_control_breakdown_and_top_authors():
    """Verify 6-row control breakdown (3 controls x Pass/Fail) and ranked top-authors table."""
    df = pd.DataFrame([
        _make_record(pr_number=1, author="alice", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=2, author="alice", compliant=False, review_passed=False, approver_count=0),
        _make_record(pr_number=3, author="alice", compliant=True),
        _make_record(pr_number=4, author="bob", compliant=False, checks_passed=False, failed_checks=["pytest"], failed_check_count=1),
        _make_record(pr_number=5, author="bob", compliant=True),
    ])

    ctrl = build_control_breakdown_table(df)
    assert len(ctrl) == 6
    overall_pass = ctrl[(ctrl["control"] == "Overall Compliant") & (ctrl["status"] == "Passed")].iloc[0]
    assert int(overall_pass["count"]) == 2
    assert float(overall_pass["pass_rate"]) == 40.0

    top = build_top_authors_table(df, limit=5)
    assert list(top["Author"]) == ["alice", "bob"]
    assert int(top.iloc[0]["Non-Compliant PRs"]) == 2
    assert int(top.iloc[0]["Total Merged PRs"]) == 3
    assert float(top.iloc[0]["Non-Compliance Rate (%)"]) == 66.7
    assert int(top.iloc[0]["Review Failures"]) == 1
    assert int(top.iloc[0]["Check Failures"]) == 1


def test_build_pr_display_table_sorting_and_empty():
    """Display table sorts newest merge first, formats failure reasons, and handles empty input."""
    df = pd.DataFrame([
        _make_record(pr_number=10, merged_at="2026-12-12T02:00:00Z", compliant=True),
        _make_record(
            pr_number=20,
            merged_at="2026-12-13T08:00:00Z",
            compliant=False,
            checks_passed=False,
            failed_checks=["build", "lint", "pytest"],
            failed_check_count=3,
        ),
    ])

    disp = build_pr_display_table(df)
    assert list(disp["pr_number"]) == [20, 10]
    assert disp.iloc[0]["Status"] == "Non-compliant"
    assert disp.iloc[0]["Failure Reason"] == "Checks: 3 failed (build, lint, pytest)"
    assert disp.iloc[1]["Status"] == "Compliant"
    assert disp.iloc[1]["Failure Reason"] == ""

    assert build_pr_display_table(df.iloc[0:0]).empty


def test_build_day_presets_scopes_to_loaded_window():
    """Quick-range preset buttons adapt to 1-day, 7-day, non-standard (10-day), and 30-day spans."""
    opts1, def1, unavail1, span1 = build_day_presets(date(2026, 12, 13), date(2026, 12, 13))
    assert (opts1, def1, unavail1, span1) == (["1D", "Custom"], "1D", ["7D", "14D", "30D"], 1)

    opts7, def7, unavail7, span7 = build_day_presets(date(2026, 12, 7), date(2026, 12, 13))
    assert (opts7, def7, unavail7, span7) == (["1D", "7D", "Custom"], "7D", ["14D", "30D"], 7)

    opts10, def10, unavail10, span10 = build_day_presets(date(2026, 12, 1), date(2026, 12, 10))
    assert (opts10, def10, unavail10, span10) == (["All", "1D", "7D", "Custom"], "All", ["14D", "30D"], 10)

    opts30, def30, unavail30, span30 = build_day_presets(date(2026, 12, 1), date(2026, 12, 30))
    assert (opts30, def30, unavail30, span30) == (["1D", "7D", "14D", "30D", "Custom"], "30D", [], 30)


def test_resolve_preset_range_clamps_to_loaded_bounds():
    """Presets clamp their start date so they never extend earlier than min_date."""
    min_d, max_d = date(2026, 12, 7), date(2026, 12, 13)
    assert resolve_preset_range("1D", min_d, max_d) == (date(2026, 12, 13), date(2026, 12, 13))
    assert resolve_preset_range("7D", min_d, max_d) == (date(2026, 12, 7), date(2026, 12, 13))
    assert resolve_preset_range("30D", min_d, max_d) == (date(2026, 12, 7), date(2026, 12, 13))
    assert resolve_preset_range("All", min_d, max_d) == (date(2026, 12, 7), date(2026, 12, 13))


def test_find_missing_dates_detects_gaps():
    """Gap detector lists UTC dates inside the selected span with zero merged PRs."""
    df = prepare_dataframe(pd.DataFrame([
        _make_record(pr_number=1, merged_at="2026-12-13T10:00:00Z"),
        _make_record(pr_number=2, merged_at="2026-12-17T08:00:00Z"),
    ]))
    assert find_missing_dates(df, date(2026, 12, 13), date(2026, 12, 17)) == [
        date(2026, 12, 14),
        date(2026, 12, 15),
        date(2026, 12, 16),
    ]
    assert find_missing_dates(df, date(2026, 12, 13), date(2026, 12, 13)) == []


def test_apply_strictness_policy_progression_and_guardrails():
    """Verify cumulative relaxation across Strict -> Self-Merge -> Bot Reviews while keeping CR/checks strict."""
    df = pd.DataFrame([
        # 1: Human approved -> passes everywhere
        _make_record(pr_number=1),
        # 2: Self-merged without review, no CR -> fails Strict, passes Self-Merge & Bot
        _make_record(pr_number=2, approver_count=0, self_merged_without_review=True, review_passed=False, compliant=False),
        # 3: Self-merged WITH unresolved human CR -> fails everywhere
        _make_record(
            pr_number=3,
            approver_count=0,
            self_merged_without_review=True,
            has_unresolved_changes_requested=True,
            review_passed=False,
            compliant=False,
        ),
        # 4: Bot approved head_sha, not self-merged -> passes only Bot mode
        _make_record(pr_number=4, approver_count=0, bot_approver_count=1, review_passed=False, compliant=False),
        # 5: Bot approved head_sha, checks FAILED -> review passes in Bot mode, overall stays non-compliant
        _make_record(
            pr_number=5,
            approver_count=0,
            bot_approver_count=1,
            review_passed=False,
            checks_passed=False,
            failed_checks=["pytest"],
            failed_check_count=1,
            compliant=False,
        ),
        # 6: Bot approved older commit only -> fails everywhere
        _make_record(
            pr_number=6,
            approver_count=0,
            bot_approved_on_older_commit=True,
            review_passed=False,
            compliant=False,
        ),
    ])

    strict_df = apply_strictness_policy(df, POLICY_STRICT)
    assert list(strict_df[strict_df["compliant"]]["pr_number"]) == [1]

    self_df = apply_strictness_policy(df, POLICY_SELF_MERGE)
    assert list(self_df[self_df["compliant"]]["pr_number"]) == [1, 2]
    assert list(self_df[self_df["review_passed"]]["pr_number"]) == [1, 2]

    bot_df = apply_strictness_policy(df, POLICY_BOT_REVIEWS)
    assert list(bot_df[bot_df["compliant"]]["pr_number"]) == [1, 2, 4]
    assert list(bot_df[bot_df["review_passed"]]["pr_number"]) == [1, 2, 4, 5]
    assert bot_df[bot_df["pr_number"] == 6].iloc[0]["failure_reason"] == "Review: bot approved on older commit only"

    # Switching back to Strict is idempotent
    roundtrip = apply_strictness_policy(bot_df, POLICY_STRICT)
    assert list(roundtrip[roundtrip["compliant"]]["pr_number"]) == [1]

    with pytest.raises(ValueError, match="Unknown strictness policy"):
        apply_strictness_policy(df, "InvalidMode")


def test_apply_strictness_policy_and_has_bot_review_data_without_bot_columns():
    """Older processed files without bot-review columns still load and allow self-merge overrides."""
    legacy = pd.DataFrame([
        _make_record(pr_number=1, approver_count=0, self_merged_without_review=True, review_passed=False, compliant=False),
        _make_record(pr_number=2, approver_count=0, review_passed=False, compliant=False),
    ]).drop(columns=["bot_approver_count", "bot_has_unresolved_changes_requested", "bot_approved_on_older_commit"])

    assert has_bot_review_data(legacy) is False
    assert has_bot_review_data(pd.DataFrame([_make_record()])) is True

    relaxed = apply_strictness_policy(legacy, POLICY_BOT_REVIEWS)
    assert list(relaxed[relaxed["compliant"]]["pr_number"]) == [1]


def test_summarize_policy_impact_and_filter_integration():
    """Impact counters work on raw or transformed DataFrames without double-counting overrides."""
    df = pd.DataFrame([
        _make_record(pr_number=1),
        # Self-merged AND bot-approved -> counted once under self_merge_overrides (no double count)
        _make_record(
            pr_number=2,
            approver_count=0,
            self_merged_without_review=True,
            bot_approver_count=1,
            review_passed=False,
            compliant=False,
        ),
        # Bot-approved only, checks fail -> review flips, overall compliance does not
        _make_record(
            pr_number=3,
            approver_count=0,
            bot_approver_count=1,
            review_passed=False,
            checks_passed=False,
            failed_checks=["lint"],
            failed_check_count=1,
            compliant=False,
        ),
    ])

    expected_bot_impact = {
        "review_flipped": 2,
        "compliant_flipped": 1,
        "self_merge_overrides": 1,
        "bot_review_overrides": 1,
    }
    # Accurate even before apply_strictness_policy() recomputes review_passed/compliant.
    assert summarize_policy_impact(df, POLICY_BOT_REVIEWS) == expected_bot_impact
    assert summarize_policy_impact(df, POLICY_SELF_MERGE) == {
        "review_flipped": 1,
        "compliant_flipped": 1,
        "self_merge_overrides": 1,
        "bot_review_overrides": 0,
    }

    bot_df = apply_strictness_policy(df, POLICY_BOT_REVIEWS)
    assert summarize_policy_impact(bot_df, POLICY_BOT_REVIEWS) == expected_bot_impact
    assert list(filter_prs(bot_df, status="Non-compliant")["pr_number"]) == [3]


def test_policy_failure_reasons_updated_for_relaxed_modes():
    """Failure reason text reflects relaxed review rules without dropping check failure details."""
    df = pd.DataFrame([
        _make_record(
            pr_number=1,
            approver_count=0,
            self_merged_without_review=True,
            has_unresolved_changes_requested=True,
            review_passed=False,
            compliant=False,
        ),
        _make_record(
            pr_number=2,
            approver_count=0,
            review_passed=False,
            checks_passed=False,
            failed_checks=["pytest"],
            failed_check_count=1,
            compliant=False,
        ),
    ])

    self_df = apply_strictness_policy(df, POLICY_SELF_MERGE)
    assert self_df[self_df["pr_number"] == 1].iloc[0]["failure_reason"] == "Review: unresolved change request"

    bot_df = apply_strictness_policy(df, POLICY_BOT_REVIEWS)
    assert (
        bot_df[bot_df["pr_number"] == 2].iloc[0]["failure_reason"]
        == "Review: no qualifying human or bot approval; Checks: 1 failed (pytest)"
    )


def test_null_nan_nat_and_deleted_authors_handled_safely():
    """Safely handle NaN flags/numbers, NaT dates, missing fields, and (deleted) authors."""
    df_raw = pd.DataFrame([
        _make_record(
            pr_number=1,
            author=None,
            merged_at=None,
            time_to_merge_hours=float("nan"),
            html_url=None,
            title=None,
            review_passed=False,
            approver_count=0,
            has_unresolved_changes_requested=float("nan"),
            approved_on_older_commit=float("nan"),
            self_merged_without_review=float("nan"),
            bot_approver_count=float("nan"),
            bot_approved_on_older_commit=float("nan"),
            author_is_bot=float("nan"),
            had_check_reruns=float("nan"),
            no_checks_configured=float("nan"),
            compliant=False,
        ),
        _make_record(
            pr_number=2,
            author="   ",
            merged_at="2026-12-12T10:00:00Z",
            time_to_merge_hours=float("nan"),
            review_passed=True,
            approver_count=1,
            has_unresolved_changes_requested=float("nan"),
            checks_passed=float("nan"),
            compliant=float("nan"),
        ),
    ])

    prepared = prepare_dataframe(df_raw)
    assert pd.isna(prepared.loc[0, "merged_dt"])
    assert prepared.loc[0, "failure_reason"] == "Review: no qualifying human approval"
    assert prepared.loc[1, "failure_reason"] == "Checks: 0 failed"

    relaxed = apply_strictness_policy(prepared, POLICY_BOT_REVIEWS)
    assert relaxed.loc[0, "failure_reason"] == "Review: no qualifying human or bot approval"
    assert relaxed.loc[1, "failure_reason"] == "Checks: 0 failed"

    kpis = compute_kpis(relaxed)
    assert kpis["total_prs"] == 2
    assert kpis["compliant_prs"] == 0
    assert kpis["review_passed"] == 1
    assert kpis["checks_passed"] == 1
    assert kpis["median_hours"] == 0.0
    assert kpis["mean_hours"] == 0.0
    assert kpis["unresolved_cr"] == 0
    assert kpis["bot_prs"] == 0

    assert list(filter_prs(relaxed, date_range=(date(2026, 12, 12), date(2026, 12, 12)))["pr_number"]) == [2]
    assert list(filter_prs(relaxed, authors=["(deleted)"])["pr_number"]) == [1, 2]
    assert list(filter_prs(relaxed, search_query="(deleted)")["pr_number"]) == [1, 2]

    top = build_top_authors_table(relaxed)
    assert list(top["Author"]) == ["(deleted)"]
    assert int(top.iloc[0]["Non-Compliant PRs"]) == 2
    assert int(top.iloc[0]["Total Merged PRs"]) == 2
    assert int(top.iloc[0]["Review Failures"]) == 1
    assert int(top.iloc[0]["Check Failures"]) == 1

    disp = build_pr_display_table(relaxed)
    assert list(disp["pr_number"]) == [2, 1]
    assert list(disp["Author"]) == ["(deleted)", "(deleted)"]
    assert disp.iloc[1]["Merged At (UTC)"] == "n/a"
    assert disp.iloc[1]["PR"] == ""
    assert disp.iloc[1]["Title"] == ""
    assert pd.isna(disp.iloc[0]["Time to Merge (hrs)"])
    assert pd.isna(disp.iloc[1]["Time to Merge (hrs)"])