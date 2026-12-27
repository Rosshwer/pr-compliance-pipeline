"""Task 3 - Transform: apply compliance rules to raw PR JSON files."""

# --- Built-in Python library imports ---
import argparse                                # Parses command-line flags like --raw-dir and --out
import logging                                 # Writes timestamped status logs (INFO/WARNING/ERROR)
from datetime import date, datetime, timezone  # Converts timestamp strings and handles UTC date filtering
from pathlib import Path                       # Handles file paths cleanly across Windows, Mac, and Linux

# --- Project helper imports (from src/utils.py) ---
from src.utils import read_json, setup_logging, write_json

# Create a logger instance tagged with this file's module name (__name__).
# Shows which pipeline stage emitted each log message when run together in main.py.
log = logging.getLogger(__name__)

# Set of GitHub check-run conclusions treated as passing.
# "skipped" passes because home-assistant/core skips ~14 unrelated integration jobs per PR.
PASSING_CONCLUSIONS = {"success", "skipped"}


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
    merged_by = (pr.get("merged_by") or {}).get("login")
    head_sha = pr["head"]["sha"]   # 40-char ID of the final commit merged into the branch
    merged_at = pr["merged_at"]    # ISO-8601 UTC cutoff time when the PR was merged

    # STEP 1: Keep only reviews submitted at or before merge, then sort oldest -> newest.
    # - `rev.get("submitted_at")` drops unsubmitted PENDING drafts (where submitted_at is None).
    # - `<= merged_at` drops post-merge reviews so they cannot flip a pre-merge verdict.
    pre_merge_reviews = [
        rev for rev in reviews
        if rev.get("submitted_at") and rev["submitted_at"] <= merged_at
    ]
    # Sort ascending by UTC timestamp string so newer reviews naturally overwrite older ones below.
    pre_merge_reviews.sort(key=lambda rev: rev["submitted_at"])

    # STEP 2: Track each eligible human reviewer's (and separately each bot reviewer's)
    # latest decisive review. Dictionary shape: { "reviewer_username": latest_decisive_review_dict }
    valid_reviews = {}
    valid_bot_reviews = {}
    for rev in pre_merge_reviews:
        user = rev.get("user") or {}
        reviewer = user.get("login")

        # Skip missing accounts and the PR author reviewing themselves.
        if not reviewer or reviewer == author:
            continue

        # Only decisive verdicts update a reviewer's slot.
        # Plain COMMENTED reviews are ignored so a follow-up comment doesn't erase an approval.
        # DISMISSED overwrites an earlier verdict to clear it without adding an approval.
        if rev.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            # Separate bot verdicts from human verdicts so Strict mode stays untouched while
            # the dashboard's relaxed policy toggle can still read bot approvals on demand.
            if is_bot(user):
                valid_bot_reviews[reviewer] = rev
            else:
                valid_reviews[reviewer] = rev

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
        (merged_by is not None) and (merged_by == author) and (approver_count == 0)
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
            # Compare numeric `id` (not list order) because GitHub API order isn't guaranteed.
            if run.get("id", 0) > latest_runs[name].get("id", 0):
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

    # STEP 3: Evaluate legacy/external commit statuses (e.g., CodeRabbit, ha-bot).
    # Defaults to [] if "statuses" is missing from combined_status.
    for st in combined_status.get("statuses", []):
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

    # Convert UTC ISO strings ending in "Z" into timezone-aware datetime objects.
    # Replacing "Z" with "+00:00" ensures compatibility with Python's fromisoformat().
    created = datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
    merged = datetime.fromisoformat(pr["merged_at"].replace("Z", "+00:00"))

    # Elapsed time between opening and merging, converted from seconds to hours (2 decimals).
    time_to_merge_hours = round((merged - created).total_seconds() / 3600, 2)

    # Start the flat output dictionary with core PR metadata.
    record = {
        "pr_number": pr["number"],
        "title": pr["title"],
        "author": user.get("login"),
        "author_is_bot": is_bot(user),
        "merged_by": (pr.get("merged_by") or {}).get("login"),
        "created_at": pr["created_at"],
        "merged_at": pr["merged_at"],
        "time_to_merge_hours": time_to_merge_hours,
        "head_sha": pr["head"]["sha"],
        "html_url": pr["html_url"],
    }

    # Merge the review verdict fields and check verdict fields into this single flat record.
    record.update(evaluate_reviews(pr, bundle.get("reviews", [])))
    record.update(evaluate_checks(pr, bundle.get("check_runs", []), bundle.get("combined_status", {})))

    # Overall compliance requires BOTH controls (code review AND automated checks) to pass.
    record["compliant"] = record["review_passed"] and record["checks_passed"]
    return record


def _merged_utc_date(bundle: dict) -> date | None:
    """Return the PR's merge date in UTC, or None if merged_at is missing."""
    merged_at = (bundle.get("pr") or {}).get("merged_at")
    if not merged_at:
        return None
    # Parse ISO-8601 timestamp (normalizing trailing "Z" to explicit "+00:00" UTC offset).
    dt = datetime.fromisoformat(merged_at.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        # Treat timezone-naive strings as already being in UTC date terms.
        return dt.date()
    # Convert non-UTC offsets (e.g. "+02:00") to UTC before extracting the calendar date.
    return dt.astimezone(timezone.utc).date()


def run_transform(
    raw_dir: str = "data/raw/home-assistant__core/prs",
    out_path: str = "data/processed/pr_compliance.json",
    start: date | None = None,
    end: date | None = None,
) -> list[dict]:
    """Read raw PR files, optionally filter by inclusive UTC merge date, and save records."""
    # Guard against inverted date ranges before scanning raw files.
    if start and end and start > end:
        raise ValueError(f"Start date ({start}) cannot be after end date ({end}).")

    # Find every saved pr_*.json file in raw_dir and sort them in predictable order.
    pr_files = sorted(Path(raw_dir).glob("pr_*.json"))

    # Only filter by UTC merge date when at least one bound (start or end) is supplied.
    filtering = start is not None or end is not None
    records = []
    skipped_out_of_window = 0

    for path in pr_files:
        bundle = read_json(path)
        if filtering:
            merged_date = _merged_utc_date(bundle)
            # Exclude PRs with missing timestamps or merge dates outside [start, end] inclusive.
            if (
                merged_date is None
                or (start is not None and merged_date < start)
                or (end is not None and merged_date > end)
            ):
                skipped_out_of_window += 1
                continue
        records.append(transform_pr(bundle))

    # Atomically write the list of transformed records to the processed JSON output file.
    write_json(out_path, records)

    # Log a summary line showing how many PRs were processed (and skipped if filtered).
    if filtering:
        log.info(
            "Transformed %d PRs (%d skipped outside %s..%s) -> %s",
            len(records),
            skipped_out_of_window,
            start or "any",
            end or "any",
            out_path,
        )
    else:
        log.info("Transformed %d PRs -> %s", len(records), out_path)
    return records


def main():
    """CLI entry point for `python -m src.transform`."""
    # Configure optional command-line flags with defaults matching the project layout.
    parser = argparse.ArgumentParser(description="Transform raw PR JSON into compliance records.")
    parser.add_argument("--raw-dir", default="data/raw/home-assistant__core/prs")
    parser.add_argument("--out", default="data/processed/pr_compliance.json")
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        help="Optional first UTC merge date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        help="Optional last UTC merge date in YYYY-MM-DD format.",
    )
    args = parser.parse_args()

    # Report CLI-friendly usage error if --start falls after --end.
    if args.start and args.end and args.start > args.end:
        parser.error("--start cannot be after --end.")

    # Turn on formatted logging and run the offline transformation.
    setup_logging()
    run_transform(args.raw_dir, args.out, start=args.start, end=args.end)


# Run main() only when executed directly (`python -m src.transform`),
# NOT when imported by pytest or another module (like main.py).
if __name__ == "__main__":
    main()