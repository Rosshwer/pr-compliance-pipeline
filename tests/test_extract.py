"""Mocked tests for the extract stage: no real network calls are made."""

# --- Built-in Python library imports ---
import json                        # Decodes saved raw PR files and builds callback bodies
import time                        # Generates realistic X-RateLimit-Reset timestamps
from datetime import date          # Fixed UTC dates for window/range tests
from email.utils import formatdate # Builds RFC 9110 HTTP-date Retry-After header values
from unittest.mock import patch    # Replaces time.sleep so backoff tests run instantaneously

# --- Third-party testing and HTTP mocking libraries ---
import pytest
import requests
import responses                   # Intercepts requests calls and returns fake GitHub API responses

# --- Module under test ---
from src import extract
from src.extract import (
    GitHubClient,
    date_windows,
    fetch_pr_bundle,
    run_extract,
    search_merged_prs,
)

BASE = "https://api.github.com"


@pytest.fixture(autouse=True)
def no_sleep():
    """Replace time.sleep so tests run instantly, but record the requested delays."""
    with patch("src.extract.time.sleep") as fake:
        yield fake


def make_client():
    """Create a GitHubClient with short retry timing for unit tests."""
    return GitHubClient("fake-token", max_retries=3, base_delay=1)


@responses.activate
def test_pagination_follows_link_header():
    """Verify get_paged() follows rel='next' links across 3 pages and merges results."""
    responses.add(responses.GET, f"{BASE}/items", json=[1, 2],
                  headers={"Link": f'<{BASE}/items?page=2>; rel="next"'})
    responses.add(responses.GET, f"{BASE}/items?page=2", json=[3, 4],
                  headers={"Link": f'<{BASE}/items?page=3>; rel="next"'})
    responses.add(responses.GET, f"{BASE}/items?page=3", json=[5])
    client = make_client()
    assert client.get_paged("/items") == [1, 2, 3, 4, 5]
    assert client.call_count == 3


@responses.activate
def test_pagination_with_items_key():
    """Verify get_paged() extracts a nested list when items_key is supplied."""
    responses.add(responses.GET, f"{BASE}/runs", json={"total_count": 2, "check_runs": [{"n": 1}, {"n": 2}]})
    assert make_client().get_paged("/runs", items_key="check_runs") == [{"n": 1}, {"n": 2}]


@responses.activate
def test_retries_server_errors_with_exponential_backoff(no_sleep):
    """502/503 responses retry with doubling delays (plus 0..1 s jitter) until success."""
    responses.add(responses.GET, f"{BASE}/x", status=502)
    responses.add(responses.GET, f"{BASE}/x", status=503)
    responses.add(responses.GET, f"{BASE}/x", json={"ok": True})
    client = make_client()
    assert client.get("/x").json() == {"ok": True}
    assert client.call_count == 3
    delays = [c.args[0] for c in no_sleep.call_args_list]
    assert 1 <= delays[0] < 2.1 and 2 <= delays[1] < 3.1     # roughly 1 s then 2 s (plus jitter)


@responses.activate
def test_gives_up_after_max_retries():
    """Persistent 500 errors eventually raise HTTPError once retries are exhausted."""
    responses.add(responses.GET, f"{BASE}/x", status=500)
    with pytest.raises(requests.HTTPError):
        make_client().get("/x")


@responses.activate
def test_retries_network_errors():
    """Transient ConnectionError exceptions are retried just like 5xx responses."""
    responses.add(responses.GET, f"{BASE}/x", body=requests.ConnectionError("boom"))
    responses.add(responses.GET, f"{BASE}/x", json={"ok": 1})
    assert make_client().get("/x").json() == {"ok": 1}


@responses.activate
def test_waits_until_reset_when_primary_rate_limited(no_sleep):
    """403 with X-RateLimit-Remaining=0 sleeps until X-RateLimit-Reset and retries."""
    reset = str(int(time.time()) + 30)
    responses.add(responses.GET, f"{BASE}/x", status=403, json={"message": "API rate limit exceeded"},
                  headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": reset})
    responses.add(responses.GET, f"{BASE}/x", json={"ok": True})
    client = make_client()
    assert client.get("/x").json() == {"ok": True}
    assert client.rate_limit_waits == 1
    assert 25 <= no_sleep.call_args_list[0].args[0] <= 32


@responses.activate
def test_honours_retry_after_header(no_sleep):
    """429 with numeric Retry-After sleeps for Retry-After + 1 seconds before retrying."""
    responses.add(responses.GET, f"{BASE}/x", status=429, headers={"Retry-After": "7"})
    responses.add(responses.GET, f"{BASE}/x", json={})
    make_client().get("/x")
    assert no_sleep.call_args_list[0].args[0] == 8


@responses.activate
def test_honours_http_date_retry_after_header(no_sleep):
    """429 with RFC 9110 HTTP-date Retry-After parses the timestamp and waits until then."""
    retry_at = formatdate(time.time() + 25, usegmt=True)
    responses.add(responses.GET, f"{BASE}/x", status=429, headers={"Retry-After": retry_at})
    responses.add(responses.GET, f"{BASE}/x", json={"ok": True})
    client = make_client()
    assert client.get("/x").json() == {"ok": True}
    assert client.rate_limit_waits == 1
    assert 23 <= no_sleep.call_args_list[0].args[0] <= 28


@responses.activate
def test_non_rate_limit_403_is_not_retried():
    """Permission-denied 403 responses raise immediately without wasting retries."""
    responses.add(responses.GET, f"{BASE}/x", status=403, json={"message": "Resource not accessible by personal access token"})
    client = make_client()
    with pytest.raises(requests.HTTPError):
        client.get("/x")
    assert client.call_count == 1


@responses.activate
def test_sleeps_when_quota_is_nearly_empty(no_sleep):
    """Proactively sleeps when X-RateLimit-Remaining drops below LOW_QUOTA_THRESHOLD."""
    reset = str(int(time.time()) + 20)
    responses.add(responses.GET, f"{BASE}/x", json={}, headers={"X-RateLimit-Remaining": "3", "X-RateLimit-Reset": reset})
    make_client().get("/x")
    assert no_sleep.call_args_list[-1].args[0] >= 19


@responses.activate
def test_proactive_quota_sleep_increments_rate_limit_waits(no_sleep):
    """Proactive low-quota pauses increment rate_limit_waits and tolerate bad reset headers."""
    reset = str(int(time.time()) + 15)
    responses.add(
        responses.GET,
        f"{BASE}/x",
        json={},
        headers={"X-RateLimit-Remaining": "2", "X-RateLimit-Reset": reset},
    )
    responses.add(
        responses.GET,
        f"{BASE}/y",
        json={},
        headers={"X-RateLimit-Remaining": "2", "X-RateLimit-Reset": "not-a-number"},
    )
    client = make_client()
    client.get("/x")
    client.get("/y")
    assert client.rate_limit_waits == 2
    assert no_sleep.call_args_list[-1].args[0] == 60.0


def test_date_windows_cover_range_without_overlap():
    """12-day span chunked by 5 days yields 5 + 5 + 2 contiguous, non-overlapping windows."""
    windows = list(date_windows(date(2026, 12, 1), date(2026, 12, 12), 5))
    assert windows == [(date(2026, 12, 1), date(2026, 12, 5)),
                       (date(2026, 12, 6), date(2026, 12, 10)),
                       (date(2026, 12, 11), date(2026, 12, 12))]


@pytest.mark.parametrize("total_count", [1000, 1500])
@responses.activate
def test_search_splits_window_when_over_1000_results(total_count):
    """Windows hitting or exceeding the 1,000-result cap recursively split in half."""
    def callback(request):
        q = request.params["q"]
        wide = "2026-12-01..2026-12-04" in q
        if wide:
            body = {"total_count": total_count, "incomplete_results": False, "items": []}
        elif "2026-12-01..2026-12-02" in q:
            body = {"total_count": 2, "incomplete_results": False, "items": [{"number": 1}, {"number": 2}]}
        elif "2026-12-03..2026-12-04" in q:
            body = {"total_count": 2, "incomplete_results": False, "items": [{"number": 3}, {"number": 4}]}
        else:
            raise AssertionError(f"unexpected query {q}")
        return (200, {}, json.dumps(body))
    responses.add_callback(responses.GET, f"{BASE}/search/issues", callback=callback, content_type="application/json")
    result = search_merged_prs(make_client(), "o/r", date(2026, 12, 1), date(2026, 12, 4))
    assert result == {1, 2, 3, 4}


@responses.activate
def test_search_follows_pagination():
    """Search API results spanning multiple pages are unioned into one PR-number set."""
    responses.add(responses.GET, f"{BASE}/search/issues", json={"total_count": 3, "items": [{"number": 1}, {"number": 2}]},
                  headers={"Link": f'<{BASE}/search/issues?page=2>; rel="next"'})
    responses.add(responses.GET, f"{BASE}/search/issues?page=2", json={"total_count": 3, "items": [{"number": 3}]})
    assert search_merged_prs(make_client(), "o/r", date(2026, 12, 1), date(2026, 12, 1)) == {1, 2, 3}


def register_pr(number, sha="abc", reviews=None, runs=None):
    """Register fake responses for all 4 endpoints fetched by fetch_pr_bundle()."""
    responses.add(responses.GET, f"{BASE}/repos/o/r/pulls/{number}", json={"number": number, "head": {"sha": sha}})
    responses.add(responses.GET, f"{BASE}/repos/o/r/pulls/{number}/reviews", json=reviews or [])
    responses.add(responses.GET, f"{BASE}/repos/o/r/commits/{sha}/check-runs", json={"total_count": len(runs or []), "check_runs": runs or []})
    responses.add(responses.GET, f"{BASE}/repos/o/r/commits/{sha}/status", json={"state": "success", "statuses": []})


@responses.activate
def test_fetch_pr_bundle_paginates_combined_status():
    """fetch_pr_bundle() requests per_page=100 on /status, follows Link: next, and keeps page 1 metadata."""
    responses.add(responses.GET, f"{BASE}/repos/o/r/pulls/42", json={"number": 42, "head": {"sha": "sha42"}})
    responses.add(responses.GET, f"{BASE}/repos/o/r/pulls/42/reviews", json=[])
    responses.add(
        responses.GET,
        f"{BASE}/repos/o/r/commits/sha42/check-runs",
        json={"total_count": 0, "check_runs": []},
    )

    def status_callback(request):
        if request.params.get("page") == "2":
            return (
                200,
                {},
                json.dumps({
                    "state": "failure",
                    "statuses": [{"id": 2, "context": "ci/b", "state": "failure"}],
                }),
            )
        assert request.params.get("per_page") == "100"
        headers = {"Link": f'<{BASE}/repos/o/r/commits/sha42/status?page=2>; rel="next"'}
        return (
            200,
            headers,
            json.dumps({
                "state": "pending",
                "statuses": [{"id": 1, "context": "ci/a", "state": "success"}],
            }),
        )

    responses.add_callback(
        responses.GET,
        f"{BASE}/repos/o/r/commits/sha42/status",
        callback=status_callback,
        content_type="application/json",
    )

    bundle = fetch_pr_bundle(make_client(), "o/r", 42)
    assert bundle["combined_status"]["state"] == "pending"
    assert [s["context"] for s in bundle["combined_status"]["statuses"]] == ["ci/a", "ci/b"]


@responses.activate
def test_run_extract_saves_files_caches_and_records_failures(tmp_path):
    """Verify atomic saves, failure isolation (PR #12 404), and cache skipping on re-run."""
    responses.add(responses.GET, f"{BASE}/search/issues",
                  json={"total_count": 3, "items": [{"number": 10}, {"number": 11}, {"number": 12}]})
    register_pr(10, "sha10", reviews=[{"state": "APPROVED"}], runs=[{"name": "tests"}])
    register_pr(11, "sha11")
    responses.add(responses.GET, f"{BASE}/repos/o/r/pulls/12", status=404, json={"message": "Not Found"})

    client = make_client()
    manifest = run_extract("o/r", date(2026, 12, 1), date(2026, 12, 1), out_root=str(tmp_path), client=client)

    assert manifest["prs_found"] == 3 and manifest["prs_targeted"] == 3
    assert manifest["prs_fetched_this_run"] == 2
    assert [f["pr_number"] for f in manifest["failures"]] == [12]
    saved = json.loads((tmp_path / "o__r" / "prs" / "pr_10.json").read_text())
    assert saved["reviews"][0]["state"] == "APPROVED" and saved["check_runs"][0]["name"] == "tests"
    assert not list((tmp_path / "o__r" / "prs").glob("*.tmp"))          # no temporary files left

    # Re-running skips PR #10 and #11 from cache and retries only failed PR #12.
    calls_before = client.call_count
    second = run_extract("o/r", date(2026, 12, 1), date(2026, 12, 1), out_root=str(tmp_path), client=client)
    assert second["prs_skipped_already_saved"] == 2                      # cached: only 12 is retried
    assert client.call_count - calls_before == 1 + 1                     # one search call + the failed PR 12


@responses.activate
def test_run_extract_limit_preserves_prs_found_count(tmp_path):
    """Slicing with limit keeps the true discovered prs_found count and records prs_targeted."""
    responses.add(
        responses.GET,
        f"{BASE}/search/issues",
        json={"total_count": 3, "items": [{"number": 10}, {"number": 11}, {"number": 12}]},
    )
    register_pr(12, "sha12")  # Newest PR number is processed first

    manifest = run_extract(
        "o/r",
        date(2026, 12, 1),
        date(2026, 12, 1),
        out_root=str(tmp_path),
        limit=1,
        client=make_client(),
    )
    assert manifest["prs_found"] == 3
    assert manifest["prs_targeted"] == 1
    assert manifest["prs_fetched_this_run"] == 1


def test_run_extract_rejects_invalid_limit_and_chunk_days(tmp_path):
    """Direct Python calls and CLI parsing reject limit=0, chunk_days=0, days=0, and bad repos."""
    with pytest.raises(ValueError, match="days"):
        list(date_windows(date(2026, 12, 1), date(2026, 12, 2), 0))

    with pytest.raises(ValueError, match="limit"):
        run_extract("o/r", date(2026, 12, 1), date(2026, 12, 1),
                    out_root=str(tmp_path), limit=0, client=make_client())

    with pytest.raises(ValueError, match="chunk_days"):
        run_extract("o/r", date(2026, 12, 1), date(2026, 12, 1),
                    out_root=str(tmp_path), chunk_days=0, client=make_client())

    with pytest.raises(ValueError, match="Invalid repository"):
        run_extract("../evil", date(2026, 12, 1), date(2026, 12, 1),
                    out_root=str(tmp_path), client=make_client())

    for bad_argv in [
        ["--repo", "o/r", "--limit", "0"],
        ["--repo", "o/r", "--chunk-days", "0"],
    ]:
        with pytest.raises(SystemExit) as exc_info:
            extract.parse_args(bad_argv)
        assert exc_info.value.code == 2


def test_validate_date_range_accepts_30_days_and_rejects_over_limit():
    """validate_date_range() accepts exactly 30 days and rejects >30 days or start > end."""
    assert extract.validate_date_range(date(2026, 12, 1), date(2026, 12, 30)) == 30

    with pytest.raises(ValueError, match="30-day maximum"):
        extract.validate_date_range(date(2026, 12, 1), date(2026, 12, 31))

    with pytest.raises(ValueError, match="cannot be after"):
        extract.validate_date_range(date(2026, 12, 10), date(2026, 12, 5))


def test_extract_parse_args_enforces_30_day_cap():
    """CLI parser requires valid --repo, defaults to 7 days, accepts 30, and rejects bad spans."""
    assert extract.parse_args(["--repo", "o/r"]).days == 7
    assert extract.parse_args(["--repo", "o/r", "--days", "30"]).days == 30

    for bad_argv in [
        [],
        ["--repo", "../evil"],
        ["--repo", "owner/."],
        ["--repo", "o/r", "--days", "0"],
        ["--repo", "o/r", "--days", "31"],
        ["--repo", "o/r", "--start", "2026-11-01", "--end", "2026-12-02"],
    ]:
        with pytest.raises(SystemExit) as exc_info:
            extract.parse_args(bad_argv)
        assert exc_info.value.code == 2


def test_run_extract_rejects_span_over_30_days(tmp_path):
    """run_extract() enforces the 30-day cap even when called directly from Python."""
    with pytest.raises(ValueError, match="30-day maximum"):
        run_extract("o/r", date(2026, 11, 1), date(2026, 12, 2), out_root=str(tmp_path), client=make_client())