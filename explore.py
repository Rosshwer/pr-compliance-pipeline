"""
explore.py — One-shot GitHub API exploration script.

Fetches a single merged PR plus its reviews, check runs, combined commit status,
search results, and branch protection status, saving every JSON response under
data/explore/ and printing verification checks for every "(to verify)" note.
"""

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests


def load_token() -> str | None:
    """Load GITHUB_TOKEN from environment or a local .env file without extra deps."""
    token = os.getenv("GITHUB_TOKEN")
    if token:
        return token.strip()

    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key.strip() == "GITHUB_TOKEN":
                return val.strip().strip('"').strip("'")
    return None


def save_json(out_dir: Path, filename: str, payload: object) -> None:
    """Save formatted JSON to disk."""
    path = out_dir / filename
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"  -> Saved {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Explore GitHub PR & CI check payloads.")
    parser.add_argument(
        "--repo",
        default="home-assistant/core",
        help="Target public repository in owner/repo format (default: home-assistant/core)",
    )
    parser.add_argument(
        "--pr",
        type=int,
        default=None,
        help="Optional specific merged PR number to inspect (auto-picks latest if omitted)",
    )
    parser.add_argument(
        "--out",
        default="data/explore",
        help="Directory to store raw JSON replies (default: data/explore)",
    )
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    token = load_token()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2026-03-10",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
        print("Auth: Using GITHUB_TOKEN from environment/.env")
    else:
        print("Auth: WARNING — No GITHUB_TOKEN found; running unauthenticated (60 req/hr limit)")

    session = requests.Session()
    session.headers.update(headers)
    base_url = f"https://api.github.com/repos/{args.repo}"

    # -------------------------------------------------------------------------
    # 1. List closed PRs (summary endpoint) & verify whether merged_by exists
    # -------------------------------------------------------------------------
    print("\n[1/7] Fetching closed PRs list...")
    r_list = session.get(f"{base_url}/pulls", params={"state": "closed", "per_page": 30})
    r_list.raise_for_status()
    pulls_list = r_list.json()
    save_json(out_dir, "01_pulls_list.json", pulls_list)

    merged_prs = [pr for pr in pulls_list if pr.get("merged_at") is not None]
    if not merged_prs and args.pr is None:
        raise RuntimeError("No merged PRs found in the first 30 closed PRs.")

    sample_summary = (
        next((pr for pr in merged_prs if pr["number"] == args.pr), merged_prs[0])
        if args.pr
        else merged_prs[0]
    )
    pr_number = args.pr or sample_summary["number"]
    print(f"  Selected merged PR #{pr_number}: {sample_summary.get('title')!r}")
    print(f"  [VERIFY] 'merged_by' in list summary? -> {sample_summary.get('merged_by')!r}")
    print(f"  [VERIFY] Link header present on list?   -> {bool(r_list.headers.get('Link'))}")

    # -------------------------------------------------------------------------
    # 2. Fetch single PR details & verify merged_by + head SHA
    # -------------------------------------------------------------------------
    print(f"\n[2/7] Fetching single PR #{pr_number} details...")
    r_pr = session.get(f"{base_url}/pulls/{pr_number}")
    r_pr.raise_for_status()
    pr_detail = r_pr.json()
    save_json(out_dir, "02_single_pr.json", pr_detail)

    head_sha = pr_detail["head"]["sha"]
    base_branch = pr_detail["base"]["ref"]
    merged_by = (pr_detail.get("merged_by") or {}).get("login")
    print(f"  [VERIFY] 'merged_by' in single PR?      -> {merged_by!r}")
    print(f"  Head SHA: {head_sha} | Base branch: {base_branch}")

    # -------------------------------------------------------------------------
    # 3. Search endpoint test (is:pr is:merged merged:>=DATE)
    # -------------------------------------------------------------------------
    since_date = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    search_query = f"repo:{args.repo} is:pr is:merged merged:>={since_date}"
    print(f"\n[3/7] Testing Search API ({search_query})...")
    r_search = session.get(
        "https://api.github.com/search/issues",
        params={"q": search_query, "per_page": 5},
    )
    r_search.raise_for_status()
    search_data = r_search.json()
    save_json(out_dir, "03_search_merged_prs.json", search_data)
    print(f"  [VERIFY] Search total_count since {since_date} -> {search_data.get('total_count')}")

    # -------------------------------------------------------------------------
    # 4. List PR reviews & verify states + commit_id comparison
    # -------------------------------------------------------------------------
    print(f"\n[4/7] Fetching reviews for PR #{pr_number}...")
    r_reviews = session.get(f"{base_url}/pulls/{pr_number}/reviews", params={"per_page": 100})
    r_reviews.raise_for_status()
    reviews = r_reviews.json()
    save_json(out_dir, "04_reviews.json", reviews)

    print(f"  Total reviews returned: {len(reviews)}")
    for rev in reviews:
        reviewer = (rev.get("user") or {}).get("login")
        state = rev.get("state")
        rev_sha = rev.get("commit_id")
        matches_head = rev_sha == head_sha
        print(
            f"    - {reviewer}: state={state}, submitted_at={rev.get('submitted_at')}, "
            f"matches_final_head={matches_head}"
        )

    # -------------------------------------------------------------------------
    # 5. List check runs on head SHA & verify duplicate names (re-runs)
    # -------------------------------------------------------------------------
    print(f"\n[5/7] Fetching check runs for head SHA {head_sha[:10]}...")
    r_checks = session.get(f"{base_url}/commits/{head_sha}/check-runs", params={"per_page": 100})
    r_checks.raise_for_status()
    checks_data = r_checks.json()
    save_json(out_dir, "05_check_runs.json", checks_data)

    runs = checks_data.get("check_runs", [])
    name_counts = Counter(run["name"] for run in runs)
    duplicates = {name: count for name, count in name_counts.items() if count > 1}
    conclusions = Counter(run.get("conclusion") or f"status:{run.get('status')}" for run in runs)
    print(f"  Total check runs: {checks_data.get('total_count')} (fetched {len(runs)})")
    print(f"  Conclusion breakdown: {dict(conclusions)}")
    print(f"  [VERIFY] Re-run duplicate check names on commit -> {duplicates or 'None on this PR'}")

    # -------------------------------------------------------------------------
    # 6. Get combined commit status on head SHA & check "empty -> pending"
    # -------------------------------------------------------------------------
    print(f"\n[6/7] Fetching combined commit status for head SHA {head_sha[:10]}...")
    r_status = session.get(f"{base_url}/commits/{head_sha}/status")
    r_status.raise_for_status()
    status_data = r_status.json()
    save_json(out_dir, "06_combined_status.json", status_data)

    print(
        f"  Combined state={status_data.get('state')!r} | "
        f"total_count={status_data.get('total_count')}"
    )
    for st in status_data.get("statuses", []):
        print(f"    - context={st.get('context')!r}: state={st.get('state')!r}")

    # -------------------------------------------------------------------------
    # 7. Branch protection check (confirm expected 403/404 with read-only PAT)
    # -------------------------------------------------------------------------
    print(f"\n[7/7] Testing branch protection access on '{base_branch}'...")
    r_prot = session.get(f"{base_url}/branches/{base_branch}/protection")
    try:
        prot_body = r_prot.json()
    except ValueError:
        prot_body = {"raw_text": r_prot.text}
    save_json(
        out_dir,
        "07_branch_protection.json",
        {"http_status": r_prot.status_code, "response": prot_body},
    )
    print(
        f"  [VERIFY] Branch protection HTTP status -> {r_prot.status_code} "
        f"({prot_body.get('message', 'OK')})"
    )

    # -------------------------------------------------------------------------
    # Rate limit summary
    # -------------------------------------------------------------------------
    print("\n--- Rate Limit Status ---")
    print(
        f"Limit: {r_prot.headers.get('x-ratelimit-limit')} | "
        f"Remaining: {r_prot.headers.get('x-ratelimit-remaining')} | "
        f"Used: {r_prot.headers.get('x-ratelimit-used')} | "
        f"Reset (UTC epoch): {r_prot.headers.get('x-ratelimit-reset')}"
    )


if __name__ == "__main__":
    main()