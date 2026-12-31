"""Offline unit tests for Task 3 (src/transform.py) — one test per edge case."""

# --- Built-in Python library imports ---
from datetime import date  # Fixed UTC dates for window-filtering tests

# --- Third-party test runner ---
import pytest

# --- Module and helpers under test ---
from src.transform import (
    evaluate_checks,
    evaluate_reviews,
    is_bot,
    run_transform,
    transform_pr,
)
from src.utils import write_json


def make_bundle(
    number=101,
    repo="o/r",
    author="alice",
    author_type="User",
    merged_by="bob",
    head_sha="sha_head",
    created_at="2026-12-10T10:00:00Z",
    merged_at="2026-12-10T12:00:00Z",
    reviews=None,
    check_runs=None,
    statuses=None,
):
    """Build a minimal fake PR bundle matching extract.py's output format."""
    # Allow passing None for author/merged_by to simulate deleted GitHub accounts.
    user_obj = None if author is None else {"login": author, "type": author_type}
    merged_by_obj = None if merged_by is None else {"login": merged_by, "type": "User"}
    return {
        "pr": {
            "number": number,
            "title": f"Test PR #{number}",
            "user": user_obj,
            "merged_by": merged_by_obj,
            "created_at": created_at,
            "merged_at": merged_at,
            "head": {"sha": head_sha},
            "html_url": f"https://github.com/{repo}/pull/{number}",
        },
        "reviews": reviews or [],
        "check_runs": check_runs or [],
        "combined_status": {"statuses": statuses or []},
    }


def test_valid_approval_and_passing_checks_is_compliant():
    """Happy path: pre-merge human approval, passing/skipped checks, and success status."""
    bundle = make_bundle(
        reviews=[{
            "user": {"login": "bob", "type": "User"},
            "state": "APPROVED",
            "submitted_at": "2026-12-10T11:00:00Z",
            "commit_id": "sha_head",
        }],
        check_runs=[
            {"id": 1, "name": "pytest", "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "matrix-skip", "status": "completed", "conclusion": "skipped"},
        ],
        statuses=[{"context": "CodeRabbit", "state": "success"}],
    )
    rec = transform_pr(bundle)
    assert rec["review_passed"] is True
    assert rec["approver_count"] == 1
    assert rec["checks_passed"] is True
    assert rec["total_checks"] == 3
    assert rec["passed_checks"] == 3
    assert rec["failed_checks"] == []
    assert rec["failed_check_count"] == 0
    assert rec["compliant"] is True
    assert rec["time_to_merge_hours"] == 2.0


def test_merged_with_no_review_and_self_merge_flag():
    """Author merging their own PR with zero approvals fails Strict and sets self_merged flag."""
    bundle = make_bundle(author="alice", merged_by="alice", reviews=[])
    res = evaluate_reviews(bundle["pr"], bundle["reviews"])
    assert res["review_passed"] is False
    assert res["approver_count"] == 0
    assert res["self_merged_without_review"] is True


def test_reviewer_changed_mind_latest_decisive_state_wins():
    """A reviewer's newest decisive verdict (APPROVED vs CHANGES_REQUESTED) overwrites earlier ones."""
    # Approved first, then requested changes -> fails
    rev_fail = [
        {"user": {"login": "bob", "type": "User"}, "state": "APPROVED", "submitted_at": "2026-12-10T10:30:00Z", "commit_id": "sha_head"},
        {"user": {"login": "bob", "type": "User"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-12-10T11:30:00Z", "commit_id": "sha_head"},
    ]
    res_fail = evaluate_reviews(make_bundle()["pr"], rev_fail)
    assert res_fail["review_passed"] is False
    assert res_fail["has_unresolved_changes_requested"] is True

    # Requested changes first, then approved -> passes
    rev_pass = [
        {"user": {"login": "bob", "type": "User"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-12-10T10:30:00Z", "commit_id": "sha_head"},
        {"user": {"login": "bob", "type": "User"}, "state": "APPROVED", "submitted_at": "2026-12-10T11:30:00Z", "commit_id": "sha_head"},
    ]
    res_pass = evaluate_reviews(make_bundle()["pr"], rev_pass)
    assert res_pass["review_passed"] is True
    assert res_pass["has_unresolved_changes_requested"] is False


def test_commented_pending_and_dismissed_reviews():
    """COMMENTED/PENDING do not overwrite approvals, while DISMISSED clears them."""
    # COMMENTED and PENDING do not overwrite an approval
    revs = [
        {"user": {"login": "bob", "type": "User"}, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_head"},
        {"user": {"login": "bob", "type": "User"}, "state": "COMMENTED", "submitted_at": "2026-12-10T11:15:00Z", "commit_id": "sha_head"},
        {"user": {"login": "bob", "type": "User"}, "state": "PENDING", "submitted_at": None, "commit_id": "sha_head"},
    ]
    assert evaluate_reviews(make_bundle()["pr"], revs)["review_passed"] is True

    # DISMISSED clears an earlier approval without adding an approval
    dismissed_revs = revs + [
        {"user": {"login": "bob", "type": "User"}, "state": "DISMISSED", "submitted_at": "2026-12-10T11:30:00Z", "commit_id": "sha_head"},
    ]
    res = evaluate_reviews(make_bundle()["pr"], dismissed_revs)
    assert res["approver_count"] == 0
    assert res["review_passed"] is False


def test_post_merge_review_is_ignored():
    """Approvals submitted after merged_at cannot satisfy the pre-merge review requirement."""
    revs = [{
        "user": {"login": "bob", "type": "User"},
        "state": "APPROVED",
        "submitted_at": "2026-12-10T12:05:00Z",  # 5 min AFTER merged_at (12:00)
        "commit_id": "sha_head",
    }]
    res = evaluate_reviews(make_bundle()["pr"], revs)
    assert res["approver_count"] == 0
    assert res["review_passed"] is False


def test_review_timestamps_handle_fractional_seconds_offsets_and_id_tiebreaker():
    """Compare reviews as UTC datetimes, break ties by id, and match logins case-insensitively."""
    # Fractional second after merge ('.' < 'Z' in ASCII, so raw string comparison would fail).
    res_frac = evaluate_reviews(
        make_bundle(merged_at="2026-12-10T12:00:00Z")["pr"],
        [{
            "id": 1,
            "user": {"login": "bob", "type": "User"},
            "state": "APPROVED",
            "submitted_at": "2026-12-10T12:00:00.500Z",
            "commit_id": "sha_head",
        }],
    )
    assert res_frac["approver_count"] == 0
    assert res_frac["review_passed"] is False

    # Non-UTC offsets: 13:30+02:00 == 11:30Z (included); 14:30+02:00 == 12:30Z (excluded).
    res_tz = evaluate_reviews(
        make_bundle(merged_at="2026-12-10T12:00:00Z")["pr"],
        [
            {
                "id": 1,
                "user": {"login": "bob", "type": "User"},
                "state": "APPROVED",
                "submitted_at": "2026-12-10T13:30:00+02:00",
                "commit_id": "sha_head",
            },
            {
                "id": 2,
                "user": {"login": "carol", "type": "User"},
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-12-10T14:30:00+02:00",
                "commit_id": "sha_head",
            },
        ],
    )
    assert res_tz["approver_count"] == 1
    assert res_tz["has_unresolved_changes_requested"] is False
    assert res_tz["review_passed"] is True

    # Identical timestamp: higher numeric review id wins regardless of input list order.
    res_tie = evaluate_reviews(
        make_bundle()["pr"],
        [
            {
                "id": 20,
                "user": {"login": "bob", "type": "User"},
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-12-10T11:00:00Z",
                "commit_id": "sha_head",
            },
            {
                "id": 10,
                "user": {"login": "bob", "type": "User"},
                "state": "APPROVED",
                "submitted_at": "2026-12-10T11:00:00Z",
                "commit_id": "sha_head",
            },
        ],
    )
    assert res_tie["approver_count"] == 0
    assert res_tie["has_unresolved_changes_requested"] is True
    assert res_tie["review_passed"] is False

    # Case-insensitive author self-review, self-merge detection, and reviewer slot merging.
    res_case = evaluate_reviews(
        make_bundle(author="Alice", merged_by="alice")["pr"],
        [
            {
                "id": 1,
                "user": {"login": "alice", "type": "User"},
                "state": "APPROVED",
                "submitted_at": "2026-12-10T10:30:00Z",
                "commit_id": "sha_head",
            },
            {
                "id": 2,
                "user": {"login": "Bob", "type": "User"},
                "state": "APPROVED",
                "submitted_at": "2026-12-10T11:00:00Z",
                "commit_id": "sha_head",
            },
            {
                "id": 3,
                "user": {"login": "bob", "type": "User"},
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-12-10T11:05:00Z",
                "commit_id": "sha_head",
            },
        ],
    )
    assert res_case["approver_count"] == 0
    assert res_case["has_unresolved_changes_requested"] is True
    assert res_case["self_merged_without_review"] is True


def test_author_self_approval_ignored():
    """PR authors cannot satisfy review requirements by approving their own PR."""
    revs = [{
        "user": {"login": "alice", "type": "User"},
        "state": "APPROVED",
        "submitted_at": "2026-12-10T11:00:00Z",
        "commit_id": "sha_head",
    }]
    res = evaluate_reviews(make_bundle(author="alice")["pr"], revs)
    assert res["approver_count"] == 0
    assert res["review_passed"] is False


def test_bot_reviewer_ignored_and_bot_author_needs_human():
    """Bot approvals are tracked separately and still require human approval in Strict mode."""
    bot_rev = [{
        "user": {"login": "copilot-pull-request-reviewer[bot]", "type": "Bot"},
        "state": "APPROVED",
        "submitted_at": "2026-12-10T11:00:00Z",
        "commit_id": "sha_head",
    }]
    # Bot-only review fails strict mode
    bundle_bot_only = make_bundle(author="dependabot[bot]", author_type="Bot", reviews=bot_rev)
    rec1 = transform_pr(bundle_bot_only)
    assert rec1["author_is_bot"] is True
    assert rec1["review_passed"] is False
    assert rec1["bot_approver_count"] == 1

    # Bot review + human approval passes
    human_rev = [{
        "user": {"login": "bob", "type": "User"},
        "state": "APPROVED",
        "submitted_at": "2026-12-10T11:10:00Z",
        "commit_id": "sha_head",
    }]
    bundle_with_human = make_bundle(author="dependabot[bot]", author_type="Bot", reviews=bot_rev + human_rev)
    assert transform_pr(bundle_with_human)["review_passed"] is True


def test_bot_review_tracking_preserves_strict_verdict():
    """Follow-up bot COMMENTED reviews do not erase an earlier tracked bot approval."""
    bot_user = {"login": "copilot-pull-request-reviewer[bot]", "type": "Bot"}
    revs = [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_head"},
        {"user": bot_user, "state": "COMMENTED", "submitted_at": "2026-12-10T11:10:00Z", "commit_id": "sha_head"},
    ]
    res = evaluate_reviews(make_bundle()["pr"], revs)
    assert res["review_passed"] is False
    assert res["approver_count"] == 0
    assert res["bot_approver_count"] == 1
    assert res["bot_has_unresolved_changes_requested"] is False
    assert res["bot_approved_on_older_commit"] is False


def test_bot_review_state_transitions_and_cutoffs():
    """Verify bot reviews obey stale-SHA, dismissal, change-request, post-merge, and self-review rules."""
    bot_user = {"login": "review-bot[bot]", "type": "Bot"}

    # Older commit approval flagged, does not count as valid bot approval
    res_old = evaluate_reviews(make_bundle(head_sha="sha_head")["pr"], [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_old"},
    ])
    assert res_old["bot_approver_count"] == 0
    assert res_old["bot_approved_on_older_commit"] is True

    # Dismissed clears earlier bot approval
    res_dismissed = evaluate_reviews(make_bundle()["pr"], [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_head"},
        {"user": bot_user, "state": "DISMISSED", "submitted_at": "2026-12-10T11:15:00Z", "commit_id": "sha_head"},
    ])
    assert res_dismissed["bot_approver_count"] == 0

    # Latest bot CHANGES_REQUESTED overrides earlier approval
    res_cr = evaluate_reviews(make_bundle()["pr"], [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_head"},
        {"user": bot_user, "state": "CHANGES_REQUESTED", "submitted_at": "2026-12-10T11:20:00Z", "commit_id": "sha_head"},
    ])
    assert res_cr["bot_approver_count"] == 0
    assert res_cr["bot_has_unresolved_changes_requested"] is True

    # Post-merge bot approval is ignored
    res_post = evaluate_reviews(make_bundle()["pr"], [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T12:05:00Z", "commit_id": "sha_head"},
    ])
    assert res_post["bot_approver_count"] == 0

    # Bot reviewing its own PR is ignored
    res_self_bot = evaluate_reviews(make_bundle(author="review-bot[bot]", author_type="Bot")["pr"], [
        {"user": bot_user, "state": "APPROVED", "submitted_at": "2026-12-10T11:00:00Z", "commit_id": "sha_head"},
    ])
    assert res_self_bot["bot_approver_count"] == 0


def test_approval_on_older_commit_flagged_and_fails():
    """Approvals on an earlier commit fail and set approved_on_older_commit=True."""
    revs = [{
        "user": {"login": "bob", "type": "User"},
        "state": "APPROVED",
        "submitted_at": "2026-12-10T11:00:00Z",
        "commit_id": "sha_old_commit",
    }]
    res = evaluate_reviews(make_bundle(head_sha="sha_head")["pr"], revs)
    assert res["approver_count"] == 0
    assert res["approved_on_older_commit"] is True
    assert res["review_passed"] is False


def test_no_checks_configured_fails():
    """PRs with zero check runs and zero commit statuses fail automated checks."""
    res = evaluate_checks(make_bundle()["pr"], check_runs=[], combined_status={"statuses": []})
    assert res["no_checks_configured"] is True
    assert res["total_checks"] == 0
    assert res["failed_checks"] == []
    assert res["failed_check_count"] == 0
    assert res["checks_passed"] is False


def test_skipped_passes_but_neutral_and_cancelled_fail():
    """Only completed 'success' and 'skipped' pass; neutral, cancelled, and in-progress fail."""
    runs = [
        {"id": 1, "name": "ok-skip", "status": "completed", "conclusion": "skipped"},
        {"id": 2, "name": "bad-neutral", "status": "completed", "conclusion": "neutral"},
        {"id": 3, "name": "bad-cancel", "status": "completed", "conclusion": "cancelled"},
        {"id": 4, "name": "still-running", "status": "in_progress", "conclusion": None},
    ]
    res = evaluate_checks(make_bundle()["pr"], runs, {"statuses": []})
    assert res["total_checks"] == 4
    assert res["passed_checks"] == 1
    assert res["failed_checks"] == ["bad-cancel", "bad-neutral", "still-running"]
    assert res["failed_check_count"] == 3
    assert res["checks_passed"] is False


def test_check_reruns_deduplicated_by_highest_id():
    """Re-run jobs sharing a name keep only the execution with the highest numeric id."""
    runs = [
        {"id": 100, "name": "pytest", "status": "completed", "conclusion": "failure"},
        {"id": 200, "name": "pytest", "status": "completed", "conclusion": "success"},
    ]
    res = evaluate_checks(make_bundle()["pr"], runs, {"statuses": []})
    assert res["had_check_reruns"] is True
    assert res["total_checks"] == 1
    assert res["passed_checks"] == 1
    assert res["failed_checks"] == []
    assert res["failed_check_count"] == 0
    assert res["checks_passed"] is True


def test_check_run_none_id_and_duplicate_named_statuses():
    """id=None check runs never crash, and duplicate named commit statuses keep the newest entry."""
    runs = [
        {"id": None, "name": "pytest", "status": "completed", "conclusion": "failure"},
        {"id": 5, "name": "pytest", "status": "completed", "conclusion": "success"},
        {"id": None, "name": "pytest", "status": "completed", "conclusion": "failure"},
    ]
    statuses = [
        # Newer timestamp wins even when placed before the older entry.
        {"id": 2, "context": "codecov/project", "state": "success", "updated_at": "2026-12-10T11:30:00Z"},
        {"id": 1, "context": "codecov/project", "state": "pending", "updated_at": "2026-12-10T11:00:00Z"},
        # Same timestamp breaks ties by numeric id.
        {"id": 3, "context": "lint/status", "state": "failure", "updated_at": "2026-12-10T11:10:00Z"},
        {"id": 4, "context": "lint/status", "state": "success", "updated_at": "2026-12-10T11:10:00Z"},
    ]
    res = evaluate_checks(make_bundle()["pr"], runs, {"statuses": statuses})
    assert res["had_check_reruns"] is True
    assert res["total_checks"] == 3
    assert res["passed_checks"] == 3
    assert res["failed_checks"] == []
    assert res["failed_check_count"] == 0
    assert res["checks_passed"] is True


def test_combined_status_pending_or_failure_fails():
    """Non-success legacy commit statuses (e.g., pending) fail the checks control."""
    runs = [{"id": 1, "name": "pytest", "status": "completed", "conclusion": "success"}]
    statuses = [{"context": "ci-bot", "state": "pending"}]
    res = evaluate_checks(make_bundle()["pr"], runs, {"statuses": statuses})
    assert res["total_checks"] == 2
    assert res["failed_checks"] == ["ci-bot"]
    assert res["failed_check_count"] == 1
    assert res["checks_passed"] is False


def test_combined_status_missing_context_uses_fallback():
    """Statuses missing a context name fall back to 'unknown-status' instead of crashing."""
    statuses = [{"state": "failure"}, {"context": None, "state": "error"}]
    res = evaluate_checks(make_bundle()["pr"], [], {"statuses": statuses})
    assert res["failed_checks"] == ["unknown-status", "unknown-status"]
    assert res["failed_check_count"] == 2
    assert res["checks_passed"] is False


def test_deleted_user_none_does_not_crash():
    """Deleted GitHub accounts (None) are handled safely across author, merger, and reviewer."""
    bundle = make_bundle(author=None, merged_by=None, reviews=[{
        "user": None,
        "state": "APPROVED",
        "submitted_at": "2026-12-10T11:00:00Z",
        "commit_id": "sha_head",
    }])
    assert is_bot(None) is False
    rec = transform_pr(bundle)
    assert rec["author"] is None
    assert rec["merged_by"] is None
    assert rec["approver_count"] == 0
    assert rec["self_merged_without_review"] is False


def test_missing_author_or_merger_not_flagged_as_self_merge():
    """Missing author or merged_by never triggers a false-positive self_merged_without_review."""
    # Known author, missing merged_by -> not flagged as self-merge
    bundle_no_merger = make_bundle(author="alice", merged_by=None, reviews=[])
    assert evaluate_reviews(bundle_no_merger["pr"], bundle_no_merger["reviews"])["self_merged_without_review"] is False

    # Missing author, known merged_by -> not flagged as self-merge
    bundle_no_author = make_bundle(author=None, merged_by="bob", reviews=[])
    assert evaluate_reviews(bundle_no_author["pr"], bundle_no_author["reviews"])["self_merged_without_review"] is False


def test_run_transform_filters_by_inclusive_utc_date_window(tmp_path):
    """Verify inclusive UTC boundary checks and timezone offset conversion (+02:00 -> UTC)."""
    raw_dir = tmp_path / "raw"
    out_path = tmp_path / "out.json"
    cases = [
        (1, "2026-12-06T23:59:59Z"),       # Before start -> excluded
        (2, "2026-12-07T00:00:00Z"),       # Exact start -> included
        (3, "2026-12-13T23:59:59Z"),       # Exact end -> included
        (4, "2026-12-14T00:00:00Z"),       # After end -> excluded
        (5, "2026-12-14T00:30:00+02:00"),  # 2026-12-13T22:30:00Z in UTC -> included
    ]
    for number, merged_at in cases:
        bundle = make_bundle(number=number, merged_at=merged_at)
        write_json(raw_dir / f"pr_{number}.json", bundle)

    filtered = run_transform(
        raw_dir=str(raw_dir),
        out_path=str(out_path),
        start=date(2026, 12, 7),
        end=date(2026, 12, 13),
    )
    assert [r["pr_number"] for r in filtered] == [2, 3, 5]

    unfiltered = run_transform(raw_dir=str(raw_dir), out_path=str(out_path))
    assert [r["pr_number"] for r in unfiltered] == [1, 2, 3, 4, 5]


def test_run_transform_sorts_numerically_and_resolves_repo_dirs(tmp_path):
    """Sort pr_*.json numerically, auto-detect single repo dirs, and reject ambiguous roots."""
    raw_root = tmp_path / "raw"
    out_path = tmp_path / "out.json"

    # Empty raw_root cannot auto-detect a repo directory.
    with pytest.raises(FileNotFoundError, match="No raw PR directories"):
        run_transform(out_path=str(out_path), raw_root=raw_root)

    # Passing both raw_dir and repo is rejected explicitly.
    with pytest.raises(ValueError, match="not both"):
        run_transform(raw_dir=raw_root, repo="o/r", out_path=str(out_path))

    # Populate one repo with pr_10 and pr_2 to verify numeric sorting (2 before 10).
    write_json(raw_root / "o__r" / "prs" / "pr_10.json", make_bundle(number=10))
    write_json(raw_root / "o__r" / "prs" / "pr_2.json", make_bundle(number=2))

    auto_records = run_transform(out_path=str(out_path), raw_root=raw_root)
    assert [r["pr_number"] for r in auto_records] == [2, 10]

    by_repo = run_transform(out_path=str(out_path), repo="o/r", raw_root=raw_root)
    assert [r["pr_number"] for r in by_repo] == [2, 10]

    # Missing prs/ folder for an explicit repo (e.g., 0-PR extract) returns [].
    assert run_transform(out_path=str(out_path), repo="empty/repo", raw_root=raw_root) == []

    # Adding a second repo makes auto-detection ambiguous and raises ValueError.
    write_json(raw_root / "other__r" / "prs" / "pr_1.json", make_bundle(number=1, repo="other/r"))
    with pytest.raises(ValueError, match="Multiple raw PR directories"):
        run_transform(out_path=str(out_path), raw_root=raw_root)


def test_run_transform_rejects_reversed_dates(tmp_path):
    """Passing start > end raises ValueError before reading raw PR files."""
    with pytest.raises(ValueError, match="cannot be after"):
        run_transform(
            raw_dir=str(tmp_path / "raw"),
            out_path=str(tmp_path / "out.json"),
            start=date(2026, 12, 14),
            end=date(2026, 12, 13),
        )