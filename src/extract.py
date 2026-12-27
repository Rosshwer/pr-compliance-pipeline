"""Task 2 - Extract: download merged pull requests and their review data.

For every merged PR in a date range this saves ONE raw JSON file containing:
the PR itself, its reviews, the check runs on its final (head) commit, and
the combined commit status. Later stages read these files and never need to
call the API again.

Run from the project root (not with the VS Code play button):
    python -m src.extract --days 2 --limit 5
"""

# --- Built-in Python library imports ---
import argparse                                           # Parses CLI flags for standalone extraction
import logging                                            # Writes timestamped progress and warning logs
import random                                             # Adds jitter to exponential retry delays
import time                                               # Sleeps for rate-limit resets and search pacing
from datetime import date, datetime, timedelta, timezone  # Computes inclusive UTC date windows and timestamps
from pathlib import Path                                  # Cross-platform path handling

# --- Third-party HTTP client ---
import requests

# --- Project helper imports (from src/utils.py) ---
from src.utils import load_token, setup_logging, write_json

# Module-scoped logger ("src.extract").
log = logging.getLogger(__name__)

# --- GitHub REST API settings and safety guardrails ---
API_URL = "https://api.github.com"
API_VERSION = "2026-03-10"        # Current calendar-versioned GitHub REST API header value
DEFAULT_DAYS = 7                  # Default lookback window (inclusive)
MAX_WINDOW_DAYS = 30              # Hard cap on inclusive extraction/audit window
SEARCH_RESULT_CAP = 1000          # GitHub's search endpoint returns at most 1,000 results per query
SEARCH_PAUSE_SECONDS = 2.1        # Keeps Search API pace under 30 requests/minute (~1 req per 2 s)
LOW_QUOTA_THRESHOLD = 10          # Sleep until quota reset once this few REST calls remain
RETRYABLE_STATUS = {500, 502, 503, 504}  # Transient upstream/gateway errors safe to retry
MAX_RATE_LIMIT_WAITS = 10         # Abort if still rate-limited after this many sleep cycles


def validate_date_range(start: date, end: date, max_days: int = MAX_WINDOW_DAYS) -> int:
    """Validate an inclusive (start, end) date range and return its length in days."""
    if start > end:
        raise ValueError(f"Start date ({start}) cannot be after end date ({end}).")
    # Add 1 because both endpoints are inclusive (e.g., Dec 7..Dec 13 spans 7 days).
    span_days = (end - start).days + 1
    if span_days > max_days:
        raise ValueError(
            f"Date range spans {span_days} days ({start} to {end}), "
            f"exceeding the {max_days}-day maximum."
        )
    return span_days


# ---------------------------------------------------------------------------
# API client: authentication, pagination, rate limits, retries, call counting
# ---------------------------------------------------------------------------

class GitHubClient:
    """Thin wrapper around requests.Session that is polite to the GitHub API."""

    def __init__(self, token, max_retries=5, base_delay=2.0):
        # Reuse one HTTP Session for connection pooling and shared auth/version headers.
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": API_VERSION,
        })
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.call_count = 0          # Every HTTP request sent, including retries
        self.rate_limit_waits = 0    # How many times we had to sleep for quota/rate limits

    def get(self, url, params=None):
        """GET one URL, retrying transient errors and waiting out rate limits."""
        # Allow callers to pass relative API paths (e.g. "/repos/...") or full pagination URLs.
        if url.startswith("/"):
            url = API_URL + url
        errors = 0
        waits = 0
        while True:
            # --- Send request (retry transient network drops/timeouts) ---
            try:
                self.call_count += 1
                response = self.session.get(url, params=params, timeout=30)
            except (requests.ConnectionError, requests.Timeout) as exc:
                errors += 1
                if errors > self.max_retries:
                    raise
                self._backoff(errors, f"network error ({type(exc).__name__})")
                continue

            # --- Respect primary and secondary rate-limit rejections (403/429) ---
            wait = self._rate_limit_wait(response)
            if wait is not None:
                waits += 1
                self.rate_limit_waits += 1
                if waits > MAX_RATE_LIMIT_WAITS:
                    raise RuntimeError(f"Still rate limited after {waits} waits: {url}")
                log.warning("Rate limited. Sleeping %.0f s before retrying.", wait)
                time.sleep(wait)
                continue

            # --- Retry transient 5xx server failures with exponential backoff ---
            if response.status_code in RETRYABLE_STATUS:
                errors += 1
                if errors > self.max_retries:
                    response.raise_for_status()
                self._backoff(errors, f"server error {response.status_code}")
                continue

            # Non-retryable 4xx client errors (401, 404, 422, etc.) raise immediately.
            response.raise_for_status()
            # Proactively pause if X-RateLimit-Remaining drops near zero.
            self._pause_if_quota_low(response)
            return response

    def get_paged(self, url, params=None, items_key=None):
        """Follow the Link header's rel="next" until the last page; return all items.

        items_key is the name of the list inside the reply when the reply is a
        dictionary (e.g. "check_runs"); leave it None when the reply is a list.
        """
        params = dict(params or {})
        params.setdefault("per_page", 100)  # Max page size to minimize API calls
        items = []
        while url:
            response = self.get(url, params)
            data = response.json()
            # Extract nested list when the endpoint wraps items in an object (e.g. check_runs).
            items.extend(data[items_key] if items_key else data)
            # Follow RFC 5988 Link header pagination until no "next" link remains.
            url = response.links.get("next", {}).get("url")
            params = None        # The next URL already includes its own query parameters
        return items

    # -- helpers ------------------------------------------------------------

    def _rate_limit_wait(self, response):
        """Seconds to wait if this reply is a rate-limit rejection, otherwise None."""
        if response.status_code not in (403, 429):
            return None
        # 1. Explicit Retry-After header (seconds) takes highest priority.
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            return float(retry_after) + 1
        # 2. Primary quota exhausted -> sleep until X-RateLimit-Reset (UTC epoch seconds).
        if response.headers.get("X-RateLimit-Remaining") == "0":
            reset = float(response.headers.get("X-RateLimit-Reset", 0))
            return max(reset - time.time(), 0) + 1
        # 3. Secondary/abuse limit without timing headers -> conservative 60 s pause.
        if "rate limit" in response.text.lower():
            return 60.0
        return None

    def _pause_if_quota_low(self, response):
        """Sleep until the quota resets when only a few calls remain."""
        remaining = response.headers.get("X-RateLimit-Remaining")
        if remaining is None or int(remaining) > LOW_QUOTA_THRESHOLD:
            return
        reset = float(response.headers.get("X-RateLimit-Reset", 0))
        # Clamp negative values to 0 in case local clock is slightly ahead of GitHub's reset epoch.
        wait = max(reset - time.time(), 0) + 1
        log.warning("Only %s calls left. Sleeping %.0f s until the quota resets.", remaining, wait)
        time.sleep(wait)

    def _backoff(self, attempt, reason):
        """Exponential backoff: wait 2 s, 4 s, 8 s ... (max 60 s) plus a little jitter."""
        # Random 0..1 s jitter helps prevent synchronized retry bursts.
        delay = min(self.base_delay * 2 ** (attempt - 1), 60) + random.uniform(0, 1)
        log.warning("%s. Retry %d/%d in %.1f s.", reason, attempt, self.max_retries, delay)
        time.sleep(delay)


# ---------------------------------------------------------------------------
# Finding merged PRs (Search API, in date windows)
# ---------------------------------------------------------------------------

def date_windows(start, end, days):
    """Split start..end (inclusive) into consecutive windows of at most `days` days."""
    current = start
    while current <= end:
        window_end = min(current + timedelta(days=days - 1), end)
        yield current, window_end
        current = window_end + timedelta(days=1)


def search_merged_prs(client, repo, start, end):
    """Return the set of PR numbers merged from start to end (inclusive).

    GitHub search shows at most 1,000 results per query, so if a window holds
    more than that it is split in half and each half is searched separately.
    """
    query = f"repo:{repo} is:pr is:merged merged:{start.isoformat()}..{end.isoformat()}"
    time.sleep(SEARCH_PAUSE_SECONDS)
    first = client.get("/search/issues", {"q": query, "per_page": 100})
    data = first.json()
    total = data["total_count"]

    # Recursively halve multi-day windows that exceed GitHub's 1,000-result cap.
    if total > SEARCH_RESULT_CAP and start < end:
        middle = start + (end - start) // 2
        log.info("%s..%s has %d results (over the cap). Splitting the window.", start, end, total)
        return (search_merged_prs(client, repo, start, middle)
                | search_merged_prs(client, repo, middle + timedelta(days=1), end))
    if total > SEARCH_RESULT_CAP:
        # Single-day overflow cannot be split further by calendar date; warn and continue.
        log.warning("%s has %d merged PRs but only %d can be listed.", start, total, SEARCH_RESULT_CAP)
    if data.get("incomplete_results"):
        log.warning("GitHub says the search results for %s..%s may be incomplete.", start, end)

    # Collect PR numbers from page 1, then paginate through remaining search pages.
    numbers = {item["number"] for item in data["items"]}
    next_url = first.links.get("next", {}).get("url")
    while next_url:
        time.sleep(SEARCH_PAUSE_SECONDS)
        page = client.get(next_url)
        numbers |= {item["number"] for item in page.json()["items"]}
        next_url = page.links.get("next", {}).get("url")
    return numbers


# ---------------------------------------------------------------------------
# Fetching everything about one PR
# ---------------------------------------------------------------------------

def fetch_pr_bundle(client, repo, number):
    """Download one PR plus its reviews, check runs and combined commit status."""
    pr = client.get(f"/repos/{repo}/pulls/{number}").json()
    head_sha = pr["head"]["sha"]  # Final commit SHA merged into the base branch
    reviews = client.get_paged(f"/repos/{repo}/pulls/{number}/reviews")
    check_runs = client.get_paged(
        f"/repos/{repo}/commits/{head_sha}/check-runs",
        {"filter": "all"},           # Include re-runs so transform can deduplicate by highest ID
        items_key="check_runs",
    )
    combined_status = client.get(
        f"/repos/{repo}/commits/{head_sha}/status", {"per_page": 100}
    ).json()
    return {
        "pr": pr,
        "reviews": reviews,
        "check_runs": check_runs,
        "combined_status": combined_status,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# The whole extract stage
# ---------------------------------------------------------------------------

def run_extract(repo, start, end, out_root="data/raw", refresh=False,
                chunk_days=5, limit=None, client=None):
    """Download all merged PRs for the date range and save them as raw JSON.

    A PR whose file already exists is skipped, so an interrupted run can simply
    be started again. Use refresh=True to download everything again.
    Returns a summary dictionary, which is also saved as manifest.json.
    """
    validate_date_range(start, end)
    # Allow injecting a fake client in offline unit tests; otherwise load GITHUB_TOKEN.
    client = client or GitHubClient(load_token())
    out_dir = Path(out_root) / repo.replace("/", "__")
    pr_dir = out_dir / "prs"

    # Gather unique merged PR numbers across all chunked search windows.
    numbers = set()
    for window_start, window_end in date_windows(start, end, chunk_days):
        found = search_merged_prs(client, repo, window_start, window_end)
        log.info("Window %s..%s: %d merged PRs", window_start, window_end, len(found))
        numbers |= found
    numbers = sorted(numbers, reverse=True)           # Process newest PR numbers first
    if limit:
        numbers = numbers[:limit]
    log.info("%d merged PRs to process for %s (%s to %s)", len(numbers), repo, start, end)

    # Fetch and cache each PR bundle atomically (indent=None saves compact raw JSON).
    fetched = skipped = 0
    failures = []
    for index, number in enumerate(numbers, start=1):
        path = pr_dir / f"pr_{number}.json"
        # Incremental caching: skip PRs already downloaded unless --refresh is set.
        if path.exists() and not refresh:
            skipped += 1
            continue
        try:
            bundle = fetch_pr_bundle(client, repo, number)
        except requests.RequestException as exc:
            # Record individual PR failures and keep downloading the rest of the batch.
            log.error("PR #%d failed: %s", number, exc)
            failures.append({"pr_number": number, "error": str(exc)})
            continue
        write_json(path, bundle, indent=None)
        fetched += 1
        log.info("[%d/%d] PR #%d saved (API calls so far: %d)",
                 index, len(numbers), number, client.call_count)

    # Save run metadata so transform/report/dashboard can display window and data-quality stats.
    manifest = {
        "repo": repo,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "prs_found": len(numbers),
        "prs_fetched_this_run": fetched,
        "prs_skipped_already_saved": skipped,
        "failures": failures,
        "api_calls_this_run": client.call_count,
        "rate_limit_waits": client.rate_limit_waits,
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    write_json(out_dir / "manifest.json", manifest)
    return manifest


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def parse_args(argv=None):
    """Parse and validate CLI flags for `python -m src.extract`."""
    parser = argparse.ArgumentParser(description="Download merged PRs and their review/check data.")
    parser.add_argument("--repo", default="home-assistant/core", help="owner/repo (default: home-assistant/core)")
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"how many days back, including today (default {DEFAULT_DAYS}, max {MAX_WINDOW_DAYS})",
    )
    parser.add_argument("--start", type=date.fromisoformat, help="first merge date, YYYY-MM-DD (overrides --days)")
    parser.add_argument("--end", type=date.fromisoformat, help="last merge date, YYYY-MM-DD (default today, UTC)")
    parser.add_argument("--out", default="data/raw", help="output folder (default data/raw)")
    parser.add_argument("--chunk-days", type=int, default=5, help="search window size in days (default 5)")
    parser.add_argument("--limit", type=int, help="only fetch this many PRs (handy for testing)")
    parser.add_argument("--refresh", action="store_true", help="download PRs again even if already saved")
    args = parser.parse_args(argv)

    # Validate bounds before returning parsed arguments.
    if args.days < 1 or args.days > MAX_WINDOW_DAYS:
        parser.error(f"--days must be between 1 and {MAX_WINDOW_DAYS}.")
    if args.chunk_days < 1:
        parser.error("--chunk-days must be at least 1.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1.")
    if args.start and args.end:
        try:
            validate_date_range(args.start, args.end)
        except ValueError as exc:
            parser.error(str(exc))
    return args


def main(argv=None):
    """CLI entry point for standalone extraction runs."""
    args = parse_args(argv)
    setup_logging()
    end = args.end or datetime.now(timezone.utc).date()
    start = args.start or end - timedelta(days=args.days - 1)
    validate_date_range(start, end)
    manifest = run_extract(args.repo, start, end, out_root=args.out, refresh=args.refresh,
                           chunk_days=args.chunk_days, limit=args.limit)
    log.info("Done: %d fetched, %d skipped, %d failed, %d API calls.",
             manifest["prs_fetched_this_run"], manifest["prs_skipped_already_saved"],
             len(manifest["failures"]), manifest["api_calls_this_run"])


# Run main() only when executed directly (`python -m src.extract`), not when imported.
if __name__ == "__main__":
    main()