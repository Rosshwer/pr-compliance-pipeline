"""Task 3 - Transform: apply compliance rules to raw PR JSON files."""

# --- Built-in Python library imports ---
import argparse                                # Parses command-line flags like --repo, --raw-dir, and --out
import logging                                 # Writes timestamped status logs (INFO/WARNING/ERROR)
from datetime import date, datetime, timezone  # Converts timestamp strings and handles UTC date filtering
from pathlib import Path                       # Handles file paths cleanly across Windows, Mac, and Linux

# --- Project helpers and shared defaults (from src/utils.py) ---
from src.utils import (
    DEFAULT_COMPLIANCE_JSON,
    DEFAULT_RAW_ROOT,
    is_valid_repo,
    raw_prs_dir,
    read_json,
    setup_logging,
    write_json,
)

# Create a logger instance tagged with this file's module name (__name__).
# Shows which pipeline stage emitted each log message when run together in main.py.
log = logging.getLogger(__name__)

# Set of GitHub check-run conclusions treated as passing.
# "skipped" passes because repositories commonly skip unrelated conditional jobs per PR.
PASSING_CONCLUSIONS = {"success", "skipped"}


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    text = value.strip()
    # Normalize trailing "Z"/"z" to explicit "+00:00" for compatibility across Python versions.
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        # Treat timezone-naive timestamps as UTC.
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _status_sort_key(st: dict) -> tuple[datetime, int]:
    """Order commit statuses oldest -> newest using timestamp then numeric id."""
    raw_ts = st.get("updated_at") or st.get("created_at")
    if raw_ts:
        try:
            ts = _parse_iso_utc(raw_ts)
        except (TypeError, ValueError):
            ts = datetime.min.replace(tzinfo=timezone.utc)
    else:
        ts = datetime.min.replace(tzinfo=timezone.utc)
    return (ts, st.get("id") or 0)


def _pr_file_sort_key(path: Path) -> tuple[int, int, str]:
    """Sort pr_123.json files numerically by PR number (non-numeric names last)."""
    suffix = path.stem.removeprefix("pr_")
    if suffix.isdigit():
        return (0, int(suffix), path.name)
    return (1, 0, path.name)


def resolve_raw_prs_dir(
    raw_dir: str | Path | None = None,
    repo: str | None = None,
    raw_root: str | Path = DEFAULT_RAW_ROOT,
) -> Path:
    """Resolve the raw `prs/` directory without hardcoding a specific repository."""
    if raw_dir is not None and repo is not None:
        raise ValueError("Specify either raw_dir or repo, not both.")
    if raw_dir is not None:
        return Path(raw_dir)
    if repo is not None:
        return raw_prs_dir(repo, raw_root)

    # Auto-detect only when raw_root unambiguously contains a single repo's prs/ folder.
    root = Path(raw_root)
    candidates = (
        sorted(d / "prs" for d in root.iterdir() if d.is_dir() and (d / "prs").is_dir())
        if root.exists()
        else []
    )
    if len(candidates) == 1:
        log.info("Auto-detected raw PR directory: %s", candidates[0])
        return candidates[0]
    if not candidates:
        raise FileNotFoundError(
            f"No raw PR directories found under {root}. Pass --repo owner/name or --raw-dir."
        )
    found = ", ".join(str(path) for path in candidates)
    raise ValueError(
        f"Multiple raw PR directories found under {root} ({found}). "
        "Pass --repo owner/name or --raw-dir to choose one."
    )


def is_bot(user: dict | None) -> bool:
    """Return True if a GitHub user object belongs to a bot account."""
    # Guard against deleted/missing user accounts (None or empty dict {}).
    # Returning False avoids a crash when trying to read keys from None.
    if not user:
        return False

    # Safely grab the username; default to "" if missing/None so .endswith() cannot crash.
    login = user.get("login") or ""

    # GitHub marks bots via type="Bot" and/or a username ending in "[bot]".
    return user.get("type") == "Bot" or login.endswith("[bot]")


def evaluate_reviews(pr: dict, reviews: list[dict]) -> dict:
    """Apply your code-review rules to one PR's reviews list."""
    # Safely extract reference fields from the PR dict.
    # "(pr.get('user') or {})" guards against deleted accounts where the value is None.
    author = (pr.get("user") or {}).get("login")
    author_lc = author.lower() if author else None
    merged_by = (pr.get("merged_by") or {}).get("login")
    merged_by_lc = merged_by.lower() if merged_by else None
    head_sha = pr["head"]["sha"]   # 40-char ID of the final commit merged into the branch
    merged_at = pr.get("merged_at")
    if not merged_at:
        raise ValueError(f"PR #{pr.get('number')} is missing merged_at.")
    merged_dt = _parse_iso_utc(merged_at)

    # STEP 1: Keep only reviews submitted at or before merge, then sort oldest -> newest.
    # Compare parsed UTC datetimes (not raw ISO strings) so fractional seconds and non-UTC
    # offsets evaluate accurately, breaking same-timestamp ties with numeric review `id`.
    pre_merge_pairs: list[tuple[datetime, int, dict]] = []
    for rev in reviews:
        submitted_at = rev.get("submitted_at")
        # Skip unsubmitted PENDING drafts (where submitted_at is None).
        if not submitted_at:
            continue
        submitted_dt = _parse_iso_utc(submitted_at)
        if submitted_dt <= merged_dt:
            pre_merge_pairs.append((submitted_dt, rev.get("id") or 0, rev))
    pre_merge_pairs.sort(key=lambda item: (item[0], item[1]))

    # STEP 2: Track each eligible human reviewer's (and separately each bot reviewer's)
    # latest decisive review. Keys are lowercased logins so case changes cannot double-count.
    valid_reviews = {}
    valid_bot_reviews = {}
    for _, _, rev in pre_merge_pairs:
        user = rev.get("user") or {}
        reviewer = user.get("login")

        # Skip missing accounts and the PR author reviewing themselves (case-insensitive).
        if not reviewer or (author_lc is not None and reviewer.lower() == author_lc):
            continue

        # Only decisive verdicts update a reviewer's slot.
        # Plain COMMENTED reviews are ignored so a follow-up comment doesn't erase an approval.
        # DISMISSED overwrites an earlier verdict to clear it without adding an approval.
        if rev.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            # Separate bot verdicts from human verdicts so Strict mode stays untouched while
            # the dashboard's relaxed policy toggle can still read bot approvals on demand.
            reviewer_key = reviewer.lower()
            if is_bot(user):
                valid_bot_reviews[reviewer_key] = rev
            else:
                valid_reviews[reviewer_key] = rev

    # STEP 3: Tally final states across distinct human reviewers.
    approver_count = 0
    has_unresolved_changes_requested = False
    approved_on_older_commit = False

    # Loop through only the final decisive review dict for each human reviewer.
    for rev in valid_reviews.values():
        if rev.get("state") == "APPROVED" and rev.get("commit_id") == head_sha:
            # Valid approval on the exact final commit that was merged.
            approver_count += 1
        elif rev.get("state") == "APPROVED" and rev.get("commit_id") != head_sha:
            # Reviewer approved an earlier commit, then more commits were pushed without re-approval.
            approved_on_older_commit = True
        elif rev.get("state") == "CHANGES_REQUESTED":
            # Any unresolved CHANGES_REQUESTED acts as a blocker even if others approved.
            has_unresolved_changes_requested = True

    # STEP 4: Tally final states across distinct bot reviewers (for relaxed dashboard modes only).
    bot_approver_count = 0
    bot_has_unresolved_changes_requested = False
    bot_approved_on_older_commit = False

    for rev in valid_bot_reviews.values():
        if rev.get("state") == "APPROVED" and rev.get("commit_id") == head_sha:
            # Formal bot approval matching the exact final commit merged into the branch.
            bot_approver_count += 1
        elif rev.get("state") == "APPROVED" and rev.get("commit_id") != head_sha:
            # Bot approved an earlier commit before later pushes updated head_sha.
            bot_approved_on_older_commit = True
        elif rev.get("state") == "CHANGES_REQUESTED":
            # Recorded for transparency; never retroactively fails a PR that passed Strict mode.
            bot_has_unresolved_changes_requested = True

    # Strict review verdict: >= 1 valid human approval on head_sha AND zero unresolved human change requests.
    review_passed = (approver_count >= 1) and (not has_unresolved_changes_requested)

    # Diagnostic flag: True when a known author merged their own PR with zero valid approvals.
    # Guard against `None == None` if both author and merged_by accounts are missing/deleted.
    self_merged_without_review = (
        (merged_by_lc is not None)
        and (author_lc is not None)
        and (merged_by_lc == author_lc)
        and (approver_count == 0)
    )

    return {
        "review_passed": review_passed,
        "approver_count": approver_count,
        "has_unresolved_changes_requested": has_unresolved_changes_requested,
        "approved_on_older_commit": approved_on_older_commit,
        "self_merged_without_review": self_merged_without_review,
        "bot_approver_count": bot_approver_count,
        "bot_has_unresolved_changes_requested": bot_has_unresolved_changes_requested,
        "bot_approved_on_older_commit": bot_approved_on_older_commit,
    }


def evaluate_checks(pr: dict, check_runs: list[dict], combined_status: dict) -> dict:
    """Apply your automated-check rules to check_runs and combined_status.

    Note: `pr` is kept in the signature to match evaluate_reviews() and allow
    future PR-level rules (e.g., comparing check timestamps to merged_at).
    """
    # STEP 1: Deduplicate `check_runs` by job `name`, keeping the newest execution (highest `id`).
    # Dictionary shape: { "check_name": winning_check_run_dict }
    latest_runs = {}
    had_check_reruns = False

    for run in check_runs:
        name = run.get("name")
        if not name:
            # Skip any malformed check-run entry missing a name.
            continue

        if name in latest_runs:
            # Same job name seen more than once -> a check was re-run.
            had_check_reruns = True
            # Use `or 0` so an explicit `"id": None` cannot raise TypeError during comparison.
            if (run.get("id") or 0) > (latest_runs[name].get("id") or 0):
                latest_runs[name] = run
        else:
            # First time seeing this check name; record it.
            latest_runs[name] = run

    # Shared counters and failing-name list across BOTH check_runs (Step 2) and statuses (Step 3).
    total_checks = 0
    passed_checks = 0
    failed_checks = []

    # STEP 2: Evaluate each deduplicated GitHub Actions check run.
    for name, c in latest_runs.items():
        total_checks += 1
        # Must be finished ("completed") AND have a conclusion in {"success", "skipped"}.
        # Everything else (failure, cancelled, timed_out, neutral, in_progress, etc.) fails.
        if c.get("status") == "completed" and c.get("conclusion") in PASSING_CONCLUSIONS:
            passed_checks += 1
        else:
            failed_checks.append(name)

    # STEP 3: Deduplicate named external commit statuses by `context` (keeping the newest by
    # timestamp then `id`), while keeping unnamed entries separate so missing-context entries
    # still report individually using the "unknown-status" fallback.
    latest_statuses = {}
    unnamed_statuses = []
    for st in (combined_status or {}).get("statuses") or []:
        context = st.get("context")
        if not context:
            unnamed_statuses.append(st)
            continue
        if (
            context not in latest_statuses
            or _status_sort_key(st) >= _status_sort_key(latest_statuses[context])
        ):
            latest_statuses[context] = st

    for st in [*latest_statuses.values(), *unnamed_statuses]:
        total_checks += 1
        # Only state == "success" passes; pending, failure, or error all count as failing.
        if st.get("state") == "success":
            passed_checks += 1
        else:
            status_name = st.get("context") or "unknown-status"
            failed_checks.append(status_name)

    # STEP 4: Sort failing names for stable output, then compute count and final booleans.
    failed_checks.sort()
    failed_check_count = len(failed_checks)
    no_checks_configured = (total_checks == 0)
    # Require at least 1 check to exist AND zero failures across all checks/statuses.
    checks_passed = (total_checks > 0) and (failed_check_count == 0)

    return {
        "checks_passed": checks_passed,
        "total_checks": total_checks,
        "passed_checks": passed_checks,
        "failed_checks": failed_checks,
        "failed_check_count": failed_check_count,
        "had_check_reruns": had_check_reruns,
        "no_checks_configured": no_checks_configured,
    }


def transform_pr(bundle: dict) -> dict:
    """Transform one raw PR bundle into one flat compliance record."""
    # Unpack the main PR dict and its author dict safely.
    pr = bundle["pr"]
    user = pr.get("user") or {}

    created_at = pr.get("created_at")
    merged_at = pr.get("merged_at")
    if not created_at or not merged_at:
        raise ValueError(f"PR #{pr.get('number')} is missing created_at or merged_at.")

    created = _parse_iso_utc(created_at)
    merged = _parse_iso_utc(merged_at)

    # Elapsed time between opening and merging, converted from seconds to hours (2 decimals).
    time_to_merge_hours = round((merged - created).total_seconds() / 3600, 2)

    # Start the flat output dictionary with core PR metadata.
    record = {
        "pr_number": pr["number"],
        "title": pr["title"],
        "author": user.get("login"),
        "author_is_bot": is_bot(user),
        "merged_by": (pr.get("merged_by") or {}).get("login"),
        "created_at": created_at,
        "merged_at": merged_at,
        "time_to_merge_hours": time_to_merge_hours,
        "head_sha": pr["head"]["sha"],
        "html_url": pr["html_url"],
    }

    # Merge the review verdict fields and check verdict fields into this single flat record.
    # Use `or` guards in case a raw JSON file contains explicit nulls for these keys.
    record.update(evaluate_reviews(pr, bundle.get("reviews") or []))
    record.update(
        evaluate_checks(pr, bundle.get("check_runs") or [], bundle.get("combined_status") or {})
    )

    # Overall compliance requires BOTH controls (code review AND automated checks) to pass.
    record["compliant"] = record["review_passed"] and record["checks_passed"]
    return record


def _merged_utc_date(bundle: dict) -> date | None:
    """Return the PR's merge date in UTC, or None if merged_at is missing."""
    merged_at = (bundle.get("pr") or {}).get("merged_at")
    if not merged_at:
        return None
    return _parse_iso_utc(merged_at).date()


def run_transform(
    raw_dir: str | Path | None = None,
    out_path: str | Path = DEFAULT_COMPLIANCE_JSON,
    start: date | None = None,
    end: date | None = None,
    repo: str | None = None,
    raw_root: str | Path = DEFAULT_RAW_ROOT,
) -> list[dict]:
    """Read raw PR files, optionally filter by inclusive UTC merge date, and save records."""
    # Guard against inverted date ranges before scanning raw files.
    if start and end and start > end:
        raise ValueError(f"Start date ({start}) cannot be after end date ({end}).")

    resolved_raw_dir = resolve_raw_prs_dir(raw_dir=raw_dir, repo=repo, raw_root=raw_root)
    if not resolved_raw_dir.exists():
        # A 0-PR extract run writes manifest.json without creating prs/, so warn and write [].
        log.warning("Raw PR directory does not exist yet: %s", resolved_raw_dir)
        pr_files = []
    else:
        pr_files = sorted(resolved_raw_dir.glob("pr_*.json"), key=_pr_file_sort_key)

    records: list[dict] = []
    skipped_outside_window = 0
    skipped_missing_merged_at = 0

    for path in pr_files:
        bundle = read_json(path)
        if start is not None or end is not None:
            merged_date = _merged_utc_date(bundle)
            if merged_date is None:
                skipped_missing_merged_at += 1
                continue
            if (start is not None and merged_date < start) or (
                end is not None and merged_date > end
            ):
                skipped_outside_window += 1
                continue
        records.append(transform_pr(bundle))

    write_json(Path(out_path), records)

    compliant = sum(1 for r in records if r["compliant"])
    review_pass = sum(1 for r in records if r["review_passed"])
    checks_pass = sum(1 for r in records if r["checks_passed"])
    log.info(
        "Transformed %d PR(s) -> %s (compliant=%d, review_passed=%d, checks_passed=%d, "
        "skipped_outside_window=%d, skipped_missing_merged_at=%d).",
        len(records),
        out_path,
        compliant,
        review_pass,
        checks_pass,
        skipped_outside_window,
        skipped_missing_merged_at,
    )
    return records


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for standalone `python -m src.transform` runs."""
    parser = argparse.ArgumentParser(
        description="Transform raw PR JSON bundles into processed compliance records."
    )
    parser.add_argument(
        "--raw-dir",
        default=None,
        help="Direct path to a folder containing pr_*.json files.",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="GitHub repository in owner/repo format (auto-detected if only one exists under --raw-root).",
    )
    parser.add_argument(
        "--raw-root",
        default=DEFAULT_RAW_ROOT.as_posix(),
        help=f"Root folder containing <owner>__<repo>/prs (default: {DEFAULT_RAW_ROOT.as_posix()}).",
    )
    parser.add_argument(
        "--out",
        default=DEFAULT_COMPLIANCE_JSON.as_posix(),
        help=f"Output path for processed JSON (default: {DEFAULT_COMPLIANCE_JSON.as_posix()}).",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        default=None,
        help="Optional inclusive UTC start merge date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        default=None,
        help="Optional inclusive UTC end merge date (YYYY-MM-DD).",
    )
    args = parser.parse_args(argv)

    if args.raw_dir is not None and args.repo is not None:
        parser.error("Pass either --raw-dir or --repo, not both.")
    if args.repo is not None and not is_valid_repo(args.repo):
        parser.error(f"Invalid --repo {args.repo!r}. Expected 'owner/repo'.")
    if args.start is not None and args.end is not None and args.start > args.end:
        parser.error(f"Start date ({args.start}) cannot be after end date ({args.end}).")
    return args


def main(argv: list[str] | None = None) -> None:
    """CLI entry point for `python -m src.transform`."""
    args = parse_args(argv)
    setup_logging()
    run_transform(
        raw_dir=args.raw_dir,
        out_path=args.out,
        start=args.start,
        end=args.end,
        repo=args.repo,
        raw_root=args.raw_root,
    )


if __name__ == "__main__":
    main()