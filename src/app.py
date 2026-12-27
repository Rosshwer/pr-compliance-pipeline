"""Task 5 - Interactive Streamlit PR compliance dashboard."""

# --- Built-in Python library imports ---
from datetime import date, timedelta  # Handles UTC date bounds and preset day math
from pathlib import Path              # Cross-platform file path handling
import sys                            # Adds project root to sys.path for Streamlit imports

# Ensure `from src.*` imports work whether launched via `streamlit run src/app.py`
# or `python -m streamlit run src/app.py`.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# --- Third-party visualization and dashboard libraries ---
import altair as alt      # Interactive Vega-Lite stacked bar charts with hover tooltips
import pandas as pd       # Tabular filtering, grouping, and aggregations
import streamlit as st    # Web UI framework, sidebar controls, caching, and layout

# --- Project helper imports ---
from src.report import _choose_time_bucket, _failure_reason, _pct
from src.utils import read_json

# --- Default input file paths (matching main.py and src/report.py) ---
DEFAULT_PARQUET_PATH = Path("data/processed/pr_compliance.parquet")
DEFAULT_JSON_FALLBACK_PATH = Path("data/processed/pr_compliance.json")
DEFAULT_MANIFEST_PATH = Path("data/raw/home-assistant__core/manifest.json")

# --- Shared visual styling and sidebar option constants ---
PASS_COLOR = "#2e8b57"
FAIL_COLOR = "#c94c4c"
STATUS_OPTIONS = ["All", "Compliant", "Non-compliant", "Failed Review", "Failed Checks"]
PRESET_DAYS_MAP = {"1D": 1, "7D": 7, "14D": 14, "30D": 30}

# --- Cumulative compliance strictness policy labels and explanations ---
POLICY_STRICT = "Strict"
POLICY_SELF_MERGE = "Allow Self-Merge"
POLICY_BOT_REVIEWS = "Allow Self-Merge + Bot Reviews"
STRICTNESS_OPTIONS = [POLICY_STRICT, POLICY_SELF_MERGE, POLICY_BOT_REVIEWS]

STRICTNESS_DESCRIPTIONS = {
    POLICY_STRICT: (
        "Default rules: requires ≥1 pre-merge human approval on `head_sha`, "
        "no unresolved human change requests, and all automated checks passing."
    ),
    POLICY_SELF_MERGE: (
        "Same as Strict, plus allows the PR author to merge their own PR (`merged_by == author`) "
        "without another human approval. Unresolved human change requests and checks still apply."
    ),
    POLICY_BOT_REVIEWS: (
        "Same as Allow Self-Merge, plus counts pre-merge bot `APPROVED` reviews on `head_sha` "
        "as valid approvals. Unresolved human change requests and checks still apply."
    ),
}


def load_compliance_data(
    parquet_path: Path = DEFAULT_PARQUET_PATH,
    json_fallback_path: Path | None = DEFAULT_JSON_FALLBACK_PATH,
) -> pd.DataFrame:
    """Load processed PR compliance records from Parquet, falling back to JSON."""
    # Prefer Parquet because it is faster and preserves list[str] types natively.
    if parquet_path.exists():
        return pd.read_parquet(parquet_path)
    # Fall back to the transformed JSON file if Parquet has not been exported yet.
    if json_fallback_path is not None and json_fallback_path.exists():
        return pd.DataFrame(read_json(json_fallback_path))
    raise FileNotFoundError(
        f"No processed PR compliance dataset found at '{parquet_path}'"
        + (f" or '{json_fallback_path}'" if json_fallback_path else "")
        + ". Run extract, transform, and report first."
    )


def load_manifest(manifest_path: Path = DEFAULT_MANIFEST_PATH) -> dict | None:
    """Return parsed extract manifest JSON if present, otherwise None."""
    if manifest_path.exists():
        return read_json(manifest_path)
    return None


def prepare_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Add parsed UTC timestamps and plain-English failure reasons without mutating input."""
    out = df.copy()
    if out.empty:
        # Preserve expected derived column schemas even for empty DataFrames.
        out["merged_dt"] = pd.Series(dtype="datetime64[ns, UTC]")
        out["failure_reason"] = pd.Series(dtype="object")
        return out

    # Parse ISO-8601 merge timestamps once upfront so filters/charts stay fast.
    out["merged_dt"] = pd.to_datetime(out["merged_at"], utc=True, format="ISO8601")
    out["failure_reason"] = [
        "" if bool(row["compliant"]) else _failure_reason(row)
        for _, row in out.iterrows()
    ]
    return out


def has_bot_review_data(df: pd.DataFrame) -> bool:
    """Return True if the dataset includes bot-review tracking columns from transform."""
    return {"bot_approver_count", "bot_approved_on_older_commit"}.issubset(df.columns)


def _policy_failure_reason(row: pd.Series, policy: str) -> str:
    """Build a plain-English failure reason aligned with the active strictness policy."""
    if bool(row["compliant"]):
        return ""
    # Reuse src/report.py's canonical phrasing when running under the default Strict policy.
    if policy == POLICY_STRICT:
        return _failure_reason(row)

    reasons = []
    if not bool(row["review_passed"]):
        rev_notes = []
        if bool(row["has_unresolved_changes_requested"]):
            rev_notes.append("unresolved change request")
        if bool(row["approved_on_older_commit"]):
            rev_notes.append("approved on older commit only")
        # Include stale bot-approval context only in the bot-reviews tier when column exists.
        if (
            policy == POLICY_BOT_REVIEWS
            and "bot_approved_on_older_commit" in row.index
            and pd.notna(row["bot_approved_on_older_commit"])
            and bool(row["bot_approved_on_older_commit"])
        ):
            rev_notes.append("bot approved on older commit only")
        if not rev_notes:
            if policy == POLICY_BOT_REVIEWS:
                rev_notes.append("no qualifying human or bot approval")
            else:
                rev_notes.append("no qualifying human approval")
        reasons.append(f"Review: {', '.join(rev_notes)}")

    if not bool(row["checks_passed"]):
        # Temporarily mark review_passed=True so _failure_reason() returns only the check text.
        check_row = row.copy()
        check_row["review_passed"] = True
        reasons.append(_failure_reason(check_row))

    return "; ".join(reasons)


def apply_strictness_policy(df: pd.DataFrame, policy: str = POLICY_STRICT) -> pd.DataFrame:
    """Recompute review_passed, compliant, and failure_reason for the selected policy."""
    if policy not in STRICTNESS_DESCRIPTIONS:
        raise ValueError(f"Unknown strictness policy: {policy!r}")
    if df.empty:
        return df.copy()

    out = df.copy()
    if "merged_dt" not in out.columns or "failure_reason" not in out.columns:
        out = prepare_dataframe(out)

    # Always derive from the raw counters/flags so switching modes back and forth is idempotent.
    human_ok = out["approver_count"].fillna(0).astype(int) >= 1
    no_cr = ~out["has_unresolved_changes_requested"].fillna(False).astype(bool)
    self_merged = out["self_merged_without_review"].fillna(False).astype(bool)
    checks_ok = out["checks_passed"].fillna(False).astype(bool)

    if policy == POLICY_STRICT:
        review_ok = human_ok & no_cr
    elif policy == POLICY_SELF_MERGE:
        review_ok = (human_ok | self_merged) & no_cr
    else:
        # Gracefully treat bot approvals as 0 if reading an older processed file without bot columns.
        bot_ok = (
            out["bot_approver_count"].fillna(0).astype(int) >= 1
            if "bot_approver_count" in out.columns
            else pd.Series(False, index=out.index)
        )
        review_ok = (human_ok | self_merged | bot_ok) & no_cr

    out["review_passed"] = review_ok
    out["compliant"] = review_ok & checks_ok
    out["failure_reason"] = [_policy_failure_reason(row, policy) for _, row in out.iterrows()]
    return out


def summarize_policy_impact(df: pd.DataFrame, policy: str) -> dict:
    """Count how many PRs flipped to review-passing and overall compliant vs Strict."""
    if df.empty or policy == POLICY_STRICT:
        return {
            "review_flipped": 0,
            "compliant_flipped": 0,
            "self_merge_overrides": 0,
            "bot_review_overrides": 0,
        }

    # Reconstruct Strict pass masks so deltas reflect the exact active filter slice.
    human_ok = df["approver_count"].fillna(0).astype(int) >= 1
    no_cr = ~df["has_unresolved_changes_requested"].fillna(False).astype(bool)
    strict_review = human_ok & no_cr
    strict_compliant = strict_review & df["checks_passed"].fillna(False).astype(bool)

    self_merged = df["self_merged_without_review"].fillna(False).astype(bool)
    bot_ok = (
        df["bot_approver_count"].fillna(0).astype(int) >= 1
        if "bot_approver_count" in df.columns
        else pd.Series(False, index=df.index)
    )

    # Credit self-merge overrides first so a PR that is BOTH self-merged and bot-approved is never double-counted.
    self_merge_overrides = (~strict_review) & self_merged & no_cr
    if policy == POLICY_SELF_MERGE:
        bot_review_overrides = pd.Series(False, index=df.index)
    else:
        bot_review_overrides = (~strict_review) & (~self_merged) & bot_ok & no_cr

    return {
        "review_flipped": int((df["review_passed"].astype(bool) & ~strict_review).sum()),
        "compliant_flipped": int((df["compliant"].astype(bool) & ~strict_compliant).sum()),
        "self_merge_overrides": int(self_merge_overrides.sum()),
        "bot_review_overrides": int(bot_review_overrides.sum()),
    }


def build_day_presets(min_date: date, max_date: date) -> tuple[list[str], str, list[str], int]:
    """Build quick-filter preset options scoped to the loaded UTC date span.

    Returns (options, default_option, unavailable_labels, loaded_span_days).
    """
    # Inclusive span in calendar days (e.g., Dec 7..Dec 13 = 7 days).
    span_days = (max_date - min_date).days + 1
    unavailable = [label for label, days in PRESET_DAYS_MAP.items() if days > span_days]

    if span_days == 1:
        return ["1D", "Custom"], "1D", unavailable, span_days

    # When loaded span matches a standard preset exactly, default straight to that preset.
    if span_days in (7, 14, 30):
        available = [label for label, days in PRESET_DAYS_MAP.items() if days <= span_days]
        return available + ["Custom"], f"{span_days}D", unavailable, span_days

    # Non-standard spans (e.g., 10 days) expose "All" plus any strictly shorter presets.
    available = [label for label, days in PRESET_DAYS_MAP.items() if days < span_days]
    return ["All"] + available + ["Custom"], "All", unavailable, span_days


def resolve_preset_range(preset: str, min_date: date, max_date: date) -> tuple[date, date]:
    """Convert a preset label into an inclusive (start, end) date range within bounds."""
    if preset == "All":
        return min_date, max_date
    days = PRESET_DAYS_MAP.get(preset)
    if days is None:
        return min_date, max_date
    # Clamp start date so presets never fall earlier than the loaded dataset.
    start = max(min_date, max_date - timedelta(days=days - 1))
    return start, max_date


def find_missing_dates(df: pd.DataFrame, start_date: date, end_date: date) -> list[date]:
    """Return sorted UTC calendar dates inside start_date..end_date with zero merged PRs."""
    if start_date > end_date:
        return []
    work = df if "merged_dt" in df.columns else prepare_dataframe(df)
    present = set(work["merged_dt"].dropna().dt.date.tolist()) if not work.empty else set()
    missing = []
    cur = start_date
    while cur <= end_date:
        if cur not in present:
            missing.append(cur)
        cur += timedelta(days=1)
    return missing


def filter_prs(
    df: pd.DataFrame,
    date_range: tuple[date, date] | None = None,
    status: str = "All",
    include_bots: bool = True,
    authors: list[str] | None = None,
    search_query: str = "",
) -> pd.DataFrame:
    """Apply sidebar filters to the compliance DataFrame."""
    if df.empty:
        return df.copy()

    filtered = df.copy()
    if "merged_dt" not in filtered.columns or "failure_reason" not in filtered.columns:
        filtered = prepare_dataframe(filtered)

    # 1. Inclusive UTC date range filter.
    if date_range is not None:
        start_date, end_date = date_range
        merged_dates = filtered["merged_dt"].dt.date
        filtered = filtered[(merged_dates >= start_date) & (merged_dates <= end_date)]

    # 2. Compliance status dropdown filter.
    if status == "Compliant":
        filtered = filtered[filtered["compliant"].astype(bool)]
    elif status == "Non-compliant":
        filtered = filtered[~filtered["compliant"].astype(bool)]
    elif status == "Failed Review":
        filtered = filtered[~filtered["review_passed"].astype(bool)]
    elif status == "Failed Checks":
        filtered = filtered[~filtered["checks_passed"].astype(bool)]

    # 3. Bot-authored PR toggle (separate from bot-submitted reviews).
    if not include_bots:
        filtered = filtered[~filtered["author_is_bot"].astype(bool)]

    # 4. Specific author multiselect filter.
    if authors:
        filtered = filtered[filtered["author"].isin(authors)]

    # 5. Case-insensitive literal substring search across PR #, title, author, and reason.
    query = search_query.strip().lower()
    if query:
        haystack = (
            filtered["pr_number"].astype(str)
            + " "
            + filtered["title"].fillna("").astype(str)
            + " "
            + filtered["author"].fillna("").astype(str)
            + " "
            + filtered["failure_reason"].fillna("").astype(str)
        ).str.lower()
        # regex=False prevents characters like "[" or "(" in user searches from crashing.
        filtered = filtered[haystack.str.contains(query, regex=False)]

    return filtered


def compute_kpis(df: pd.DataFrame) -> dict:
    """Compute headline compliance and risk-signal metrics safely (including empty slices)."""
    total = len(df)
    if total == 0:
        return {
            "total_prs": 0,
            "compliant_prs": 0,
            "non_compliant_prs": 0,
            "compliance_rate": 0.0,
            "review_passed": 0,
            "review_rate": 0.0,
            "checks_passed": 0,
            "checks_rate": 0.0,
            "both_failed": 0,
            "both_failed_rate": 0.0,
            "median_hours": 0.0,
            "mean_hours": 0.0,
            "unresolved_cr": 0,
            "older_commit": 0,
            "self_merged": 0,
            "bot_prs": 0,
            "reruns": 0,
            "no_checks": 0,
        }

    comp_mask = df["compliant"].astype(bool)
    rev_mask = df["review_passed"].astype(bool)
    chk_mask = df["checks_passed"].astype(bool)

    compliant = int(comp_mask.sum())
    review_pass = int(rev_mask.sum())
    checks_pass = int(chk_mask.sum())
    both_failed = int((~rev_mask & ~chk_mask).sum())

    return {
        "total_prs": total,
        "compliant_prs": compliant,
        "non_compliant_prs": total - compliant,
        "compliance_rate": _pct(compliant, total),
        "review_passed": review_pass,
        "review_rate": _pct(review_pass, total),
        "checks_passed": checks_pass,
        "checks_rate": _pct(checks_pass, total),
        "both_failed": both_failed,
        "both_failed_rate": _pct(both_failed, total),
        "median_hours": round(float(df["time_to_merge_hours"].median()), 2),
        "mean_hours": round(float(df["time_to_merge_hours"].mean()), 2),
        "unresolved_cr": int(df["has_unresolved_changes_requested"].astype(bool).sum()),
        "older_commit": int(df["approved_on_older_commit"].astype(bool).sum()),
        "self_merged": int(df["self_merged_without_review"].astype(bool).sum()),
        "bot_prs": int(df["author_is_bot"].astype(bool).sum()),
        "reruns": int(df["had_check_reruns"].astype(bool).sum()),
        "no_checks": int(df["no_checks_configured"].astype(bool).sum()),
    }


def build_time_bucket_table(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str], dict]:
    """Build long-format stacked bar data using Task 4's auto-selected UTC buckets."""
    merged_ts = pd.to_datetime(df["merged_at"], utc=True, format="ISO8601")
    bucket_info = _choose_time_bucket(merged_ts)
    # Altair displays single-line axis labels more cleanly than Matplotlib's multi-line "\n".
    label_fmt = bucket_info["label_fmt"].replace("\n", " ")

    bucket_df = pd.DataFrame({
        "bucket": bucket_info["buckets"],
        "compliant": df["compliant"].astype(bool),
    })
    grouped = (
        bucket_df.groupby("bucket")["compliant"]
        .agg(total="count", compliant="sum")
        .sort_index()
    )
    grouped["non_compliant"] = grouped["total"] - grouped["compliant"]

    # Preserve chronological label order so Altair does not sort month strings alphabetically.
    ordered_labels = [ts.strftime(label_fmt) for ts in grouped.index]
    rows = []
    for (_, row), label in zip(grouped.iterrows(), ordered_labels):
        tot = int(row["total"])
        comp = int(row["compliant"])
        non_comp = int(row["non_compliant"])
        rate = _pct(comp, tot)
        rows.append({
            "window": label,
            "status": "Compliant",
            "count": comp,
            "stack_order": 0,   # Bottom stack segment (green)
            "bucket_total": tot,
            "compliance_pct": rate,
        })
        rows.append({
            "window": label,
            "status": "Non-compliant",
            "count": non_comp,
            "stack_order": 1,   # Top stack segment (red)
            "bucket_total": tot,
            "compliance_pct": rate,
        })

    return pd.DataFrame(rows), ordered_labels, bucket_info


def build_control_breakdown_table(df: pd.DataFrame) -> pd.DataFrame:
    """Build long-format stacked bar data for Overall, Code Review, and Automated Checks."""
    total = len(df)
    specs = [
        ("Overall Compliant", int(df["compliant"].astype(bool).sum())),
        ("Code Review", int(df["review_passed"].astype(bool).sum())),
        ("Automated Checks", int(df["checks_passed"].astype(bool).sum())),
    ]
    rows = []
    for control, passed in specs:
        rate = _pct(passed, total)
        rows.append({
            "control": control,
            "status": "Passed",
            "count": passed,
            "stack_order": 0,
            "total": total,
            "pass_rate": rate,
        })
        rows.append({
            "control": control,
            "status": "Failed",
            "count": total - passed,
            "stack_order": 1,
            "total": total,
            "pass_rate": rate,
        })
    return pd.DataFrame(rows)


def build_top_authors_table(df: pd.DataFrame, limit: int | None = 10) -> pd.DataFrame:
    """Rank authors with non-compliant PRs (matching Task 4's tie-break ordering)."""
    cols = [
        "Author",
        "Non-Compliant PRs",
        "Total Merged PRs",
        "Non-Compliance Rate (%)",
        "Review Failures",
        "Check Failures",
    ]
    if df.empty:
        return pd.DataFrame(columns=cols)

    failed_df = df[~df["compliant"].astype(bool)]
    if failed_df.empty:
        return pd.DataFrame(columns=cols)

    # Denominator uses all merged PRs by each author in the filtered slice.
    total_by_author = df.groupby("author", dropna=False)["pr_number"].count()
    rows = []
    for author, grp in failed_df.groupby("author", dropna=False):
        non_comp = len(grp)
        tot_author = int(total_by_author[author])
        rows.append((
            str(author),
            non_comp,
            tot_author,
            _pct(non_comp, tot_author),
            int((~grp["review_passed"].astype(bool)).sum()),
            int((~grp["checks_passed"].astype(bool)).sum()),
        ))

    # Sort: most non-compliant desc, total merged desc, then author login asc.
    rows.sort(key=lambda r: (-r[1], -r[2], r[0]))
    if limit is not None:
        rows = rows[:limit]
    return pd.DataFrame(rows, columns=cols)


def build_pr_display_table(df: pd.DataFrame) -> pd.DataFrame:
    """Return a clean, newest-first table formatted for Streamlit display and CSV download."""
    cols = [
        "PR",
        "Status",
        "Author",
        "Bot",
        "Merged At (UTC)",
        "Time to Merge (hrs)",
        "Title",
        "Failure Reason",
        "pr_number",
    ]
    if df.empty:
        return pd.DataFrame(columns=cols)

    work = df.copy()
    if "merged_dt" not in work.columns or "failure_reason" not in work.columns:
        work = prepare_dataframe(work)
    work = work.sort_values("merged_dt", ascending=False)

    return pd.DataFrame({
        "PR": work["html_url"].astype(str),
        "Status": work["compliant"].astype(bool).map({True: "Compliant", False: "Non-compliant"}),
        "Author": work["author"].astype(str),
        "Bot": work["author_is_bot"].astype(bool),
        "Merged At (UTC)": work["merged_dt"].dt.strftime("%Y-%m-%d %H:%M"),
        "Time to Merge (hrs)": work["time_to_merge_hours"].astype(float).round(2),
        "Title": work["title"].astype(str),
        "Failure Reason": work["failure_reason"].astype(str),
        "pr_number": work["pr_number"].astype(int),
    })


def _make_time_chart(bucket_long_df: pd.DataFrame, ordered_labels: list[str], bucket_info: dict) -> alt.Chart:
    """Create the interactive stacked compliance-over-time Altair bar chart."""
    # Tilt labels once more than 8 buckets appear so timestamps don't overlap.
    angle = -30 if len(ordered_labels) > 8 else 0
    return (
        alt.Chart(bucket_long_df)
        .mark_bar()
        .encode(
            x=alt.X(
                "window:N",
                sort=ordered_labels,
                title=bucket_info["xlabel"],
                axis=alt.Axis(labelAngle=angle),
            ),
            y=alt.Y("count:Q", title="Merged PRs"),
            color=alt.Color(
                "status:N",
                scale=alt.Scale(
                    domain=["Compliant", "Non-compliant"],
                    range=[PASS_COLOR, FAIL_COLOR],
                ),
                legend=alt.Legend(orient="top", title=None),
            ),
            order=alt.Order("stack_order:Q"),
            tooltip=[
                alt.Tooltip("window:N", title="Window (UTC)"),
                alt.Tooltip("status:N", title="Status"),
                alt.Tooltip("count:Q", title="PRs"),
                alt.Tooltip("bucket_total:Q", title="Window Total"),
                alt.Tooltip("compliance_pct:Q", title="Compliance %", format=".1f"),
            ],
        )
        .properties(title=bucket_info["title"], height=340)
    )


def _make_control_chart(control_df: pd.DataFrame) -> alt.Chart:
    """Create the interactive Overall vs Code Review vs Automated Checks bar chart."""
    return (
        alt.Chart(control_df)
        .mark_bar()
        .encode(
            x=alt.X(
                "control:N",
                sort=["Overall Compliant", "Code Review", "Automated Checks"],
                title=None,
                axis=alt.Axis(labelAngle=0),
            ),
            y=alt.Y("count:Q", title="Merged PRs"),
            color=alt.Color(
                "status:N",
                scale=alt.Scale(
                    domain=["Passed", "Failed"],
                    range=[PASS_COLOR, FAIL_COLOR],
                ),
                legend=alt.Legend(orient="top", title=None),
            ),
            order=alt.Order("stack_order:Q"),
            tooltip=[
                alt.Tooltip("control:N", title="Control"),
                alt.Tooltip("status:N", title="Status"),
                alt.Tooltip("count:Q", title="PRs"),
                alt.Tooltip("total:Q", title="Total PRs"),
                alt.Tooltip("pass_rate:Q", title="Pass Rate %", format=".1f"),
            ],
        )
        .properties(title="Control Pass vs Fail Breakdown", height=340)
    )


def _file_mtime(path: Path) -> int:
    """Return file modification time in nanoseconds (0 if missing) to bust Streamlit cache."""
    return path.stat().st_mtime_ns if path.exists() else 0


@st.cache_data(show_spinner=False)
def _cached_load_prepared(
    parquet_path_str: str,
    json_fallback_str: str,
    parquet_mtime: int,
    json_mtime: int,
) -> pd.DataFrame:
    """Cache the loaded and prepared dataset until either source file changes on disk."""
    _ = (parquet_mtime, json_mtime)  # busts cache when pipeline writes fresh outputs
    raw_df = load_compliance_data(Path(parquet_path_str), Path(json_fallback_str))
    return prepare_dataframe(raw_df)


@st.cache_data(show_spinner=False)
def _cached_load_manifest(manifest_path_str: str, manifest_mtime: int) -> dict | None:
    """Cache manifest.json until it changes on disk."""
    _ = manifest_mtime
    return load_manifest(Path(manifest_path_str))


def main() -> None:
    """Render the Streamlit PR Compliance Dashboard."""
    st.set_page_config(
        page_title="PR Compliance Audit Dashboard",
        page_icon="✅",
        layout="wide",
    )

    # --- Load processed dataset and optional extract manifest ---
    try:
        base_df = _cached_load_prepared(
            str(DEFAULT_PARQUET_PATH),
            str(DEFAULT_JSON_FALLBACK_PATH),
            _file_mtime(DEFAULT_PARQUET_PATH),
            _file_mtime(DEFAULT_JSON_FALLBACK_PATH),
        )
    except FileNotFoundError as exc:
        st.error(str(exc))
        st.info(
            "Run the pipeline first:\n\n"
            "```powershell\n"
            "python main.py\n"
            "```"
        )
        st.stop()

    manifest = _cached_load_manifest(str(DEFAULT_MANIFEST_PATH), _file_mtime(DEFAULT_MANIFEST_PATH))
    repo_name = (manifest or {}).get("repo") or "home-assistant/core"

    if base_df.empty:
        st.warning("The compliance dataset is empty.")
        st.stop()

    # --- Sidebar: live compliance strictness policy selector ---
    st.sidebar.header("Filters")
    strictness_policy = st.sidebar.radio(
        "Compliance strictness",
        options=STRICTNESS_OPTIONS,
        index=0,
        key="strictness_policy",
    )
    st.sidebar.caption(STRICTNESS_DESCRIPTIONS[strictness_policy])
    st.sidebar.divider()

    # Recompute review_passed, compliant, and failure_reason on a copy for the chosen policy.
    df = apply_strictness_policy(base_df, strictness_policy)

    # --- Sidebar: quick-range presets kept in sync with manual date picker ---
    min_date = df["merged_dt"].min().date()
    max_date = df["merged_dt"].max().date()
    preset_options, default_preset, unavailable_presets, loaded_span_days = build_day_presets(
        min_date, max_date
    )

    # Reset widget defaults only when a newly loaded dataset has different date bounds.
    bounds = (min_date, max_date)
    if st.session_state.get("_loaded_bounds") != bounds:
        st.session_state["_loaded_bounds"] = bounds
        st.session_state["window_preset"] = default_preset
        st.session_state["date_range_input"] = bounds
    elif st.session_state.get("window_preset") not in preset_options:
        st.session_state["window_preset"] = default_preset

    def _on_preset_change() -> None:
        # Clicking a preset updates the date picker to match that range.
        chosen = st.session_state.get("window_preset")
        if chosen and chosen != "Custom":
            st.session_state["date_range_input"] = resolve_preset_range(chosen, min_date, max_date)

    def _on_date_input_change() -> None:
        # Editing dates manually flips the preset indicator to "Custom".
        st.session_state["window_preset"] = "Custom"

    st.sidebar.segmented_control(
        "Quick range (UTC)",
        options=preset_options,
        required=True,
        key="window_preset",
        width="stretch",
        on_change=_on_preset_change,
    )
    if unavailable_presets:
        day_word = "day" if loaded_span_days == 1 else "days"
        st.sidebar.caption(
            f"Loaded window: **{loaded_span_days} {day_word}** ({min_date} to {max_date}). "
            f"Re-run `main.py` with more days (max 30) to unlock: {', '.join(unavailable_presets)}."
        )

    picked_dates = st.sidebar.date_input(
        "Merge date range (UTC)",
        min_value=min_date,
        max_value=max_date,
        key="date_range_input",
        on_change=_on_date_input_change,
    )
    # Streamlit returns a 1-element tuple while the user is halfway through picking a range.
    if isinstance(picked_dates, tuple):
        if len(picked_dates) == 2:
            date_range = (picked_dates[0], picked_dates[1])
        elif len(picked_dates) == 1:
            date_range = (picked_dates[0], picked_dates[0])
        else:
            date_range = (min_date, max_date)
    else:
        date_range = (picked_dates, picked_dates)

    # --- Sidebar: status, bot-author, author, and text search filters ---
    status_filter = st.sidebar.selectbox("Compliance status", STATUS_OPTIONS, index=0)
    include_bots = st.sidebar.checkbox("Include bot-authored PRs", value=True)
    all_authors = sorted(df["author"].dropna().astype(str).unique().tolist())
    selected_authors = st.sidebar.multiselect("Filter by author", options=all_authors)
    search_query = st.sidebar.text_input(
        "Search PR #, title, author, or reason",
        placeholder="e.g. 198085, renovate, older commit",
    )

    filtered_df = filter_prs(
        df,
        date_range=date_range,
        status=status_filter,
        include_bots=include_bots,
        authors=selected_authors,
        search_query=search_query,
    )

    st.sidebar.divider()
    st.sidebar.caption(f"Showing **{len(filtered_df)}** of **{len(df)}** merged PRs")

    # --- Page header ---
    span_start = df["merged_dt"].min().strftime("%Y-%m-%d %H:%M UTC")
    span_end = df["merged_dt"].max().strftime("%Y-%m-%d %H:%M UTC")
    st.title("PR Compliance Audit Dashboard")
    st.caption(
        f"Repository: `{repo_name}`  |  Full window: {span_start} to {span_end} ({len(df)} merged PRs)"
        f"  |  Policy: **{strictness_policy}**"
    )

    # Prompt user to re-run offline transform if viewing an older file without bot columns.
    if strictness_policy == POLICY_BOT_REVIEWS and not has_bot_review_data(base_df):
        st.warning(
            "This processed dataset was generated before bot-review tracking was added. "
            "Run `python main.py --skip-extract --no-prompt` once (offline, no API calls) "
            "to load bot approvals from your cached PR files."
        )

    # Warn if any calendar day inside the selected range has zero PRs in the loaded dataset.
    missing_days = find_missing_dates(df, date_range[0], date_range[1])
    if missing_days:
        preview = ", ".join(d.isoformat() for d in missing_days[:7])
        extra = f" (+{len(missing_days) - 7} more)" if len(missing_days) > 7 else ""
        st.warning(
            f"No merged PRs present in the loaded dataset for {len(missing_days)} day(s) "
            f"inside the selected range: {preview}{extra}. "
            "This may indicate quiet UTC days or an uncached gap."
        )

    if filtered_df.empty:
        st.info("No merged PRs match the current filters. Try widening the date range or clearing filters.")
        st.stop()

    # Show exact override counts whenever a relaxed policy is active.
    impact = summarize_policy_impact(filtered_df, strictness_policy)
    if strictness_policy != POLICY_STRICT:
        parts = []
        if impact["self_merge_overrides"]:
            parts.append(f"{impact['self_merge_overrides']} self-merge override(s)")
        if impact["bot_review_overrides"]:
            parts.append(f"{impact['bot_review_overrides']} bot approval override(s)")
        detail = f" ({', '.join(parts)})" if parts else ""
        st.info(
            f"Active policy: **{strictness_policy}** — flipped **{impact['compliant_flipped']}** PR(s) "
            f"to compliant and **{impact['review_flipped']}** PR(s) to review-passing "
            f"vs **Strict**{detail}."
        )

    kpis = compute_kpis(filtered_df)

    # --- Headline KPI cards ---
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Merged PRs", kpis["total_prs"])
    c2.metric(
        "Overall Compliance",
        f"{kpis['compliance_rate']:.1f}%",
        f"{kpis['compliant_prs']} / {kpis['total_prs']} passed",
        delta_color="off",
        delta_arrow="off",
    )
    c3.metric(
        "Review Passed",
        f"{kpis['review_rate']:.1f}%",
        f"{kpis['review_passed']} / {kpis['total_prs']} passed",
        delta_color="off",
        delta_arrow="off",
    )
    c4.metric(
        "Checks Passed",
        f"{kpis['checks_rate']:.1f}%",
        f"{kpis['checks_passed']} / {kpis['total_prs']} passed",
        delta_color="off",
        delta_arrow="off",
    )
    c5.metric(
        "Failed Both",
        f"{kpis['both_failed_rate']:.1f}%",
        f"{kpis['both_failed']} / {kpis['total_prs']} failed both",
        delta_color="off",
        delta_arrow="off",
    )
    c6.metric(
        "Median Time to Merge",
        f"{kpis['median_hours']} hrs",
        f"Avg: {kpis['mean_hours']} hrs",
        delta_color="off",
        delta_arrow="off",
    )

    st.divider()

    # --- Side-by-side interactive Altair charts ---
    time_long_df, ordered_labels, bucket_info = build_time_bucket_table(filtered_df)
    control_df = build_control_breakdown_table(filtered_df)

    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        st.altair_chart(
            _make_time_chart(time_long_df, ordered_labels, bucket_info),
            width="stretch",
        )
    with chart_col2:
        st.altair_chart(_make_control_chart(control_df), width="stretch")

    st.caption(f"Chart time buckets: {bucket_info['summary_note']}.")

    # --- Risk Signal counters ---
    st.subheader("Key Risk Signals")
    r1, r2, r3, r4, r5 = st.columns(5)
    r1.metric("Stale Approvals", kpis["older_commit"])
    r2.metric("Unresolved CRs", kpis["unresolved_cr"])
    r3.metric("Self-Merged (No Review)", kpis["self_merged"])
    r4.metric("Bot-Authored PRs", kpis["bot_prs"])
    r5.metric("PRs w/ Check Re-runs", kpis["reruns"])

    st.divider()

    # --- Top Authors table ---
    st.subheader("Top Authors with Non-Compliant Merges")
    top_authors_df = build_top_authors_table(filtered_df, limit=10)
    if top_authors_df.empty:
        st.success("No authors have non-compliant merges in the current filter selection.")
    else:
        st.dataframe(
            top_authors_df,
            width="stretch",
            hide_index=True,
            column_config={
                "Non-Compliance Rate (%)": st.column_config.NumberColumn(format="%.1f%%"),
            },
        )
        st.caption("Sorted by non-compliant PR count (desc), then total merged PRs (desc), then author name (asc).")

    st.divider()

    # --- Pull Requests table + filtered CSV download ---
    header_col, btn_col = st.columns([4, 1])
    with header_col:
        st.subheader(f"Pull Requests ({len(filtered_df)})")

    display_df = build_pr_display_table(filtered_df)
    export_df = display_df.drop(columns=["pr_number"]).rename(columns={"PR": "PR URL"})
    with btn_col:
        st.download_button(
            label="Download CSV",
            data=export_df.to_csv(index=False).encode("utf-8"),
            file_name="pr_compliance_filtered.csv",
            mime="text/csv",
        )

    st.dataframe(
        display_df.drop(columns=["pr_number"]),
        width="stretch",
        hide_index=True,
        column_config={
            "PR": st.column_config.LinkColumn(
                "PR #",
                display_text=r"pull/(\d+)$",
                width="small",
            ),
            "Bot": st.column_config.CheckboxColumn("Bot", width=55),
            "Merged At (UTC)": st.column_config.TextColumn("Merged (UTC)"),
            "Time to Merge (hrs)": st.column_config.NumberColumn("Merge (hrs)", format="%.2f"),
            "Title": st.column_config.TextColumn("Title", width=260),
            "Failure Reason": st.column_config.TextColumn("Failure Reason", width=260),
        },
    )

    # --- Collapsible Data Quality & Methodology notes ---
    with st.expander("Data Quality & Methodology"):
        dup_prs = int(base_df["pr_number"].duplicated().sum())
        missing_merged = int(base_df["merged_dt"].isna().sum())
        zero_checks = int(base_df["no_checks_configured"].astype(bool).sum())
        bot_cols_status = "available" if has_bot_review_data(base_df) else "not in processed file yet"
        st.markdown(
            f"* **Active strictness policy:** `{strictness_policy}` — {STRICTNESS_DESCRIPTIONS[strictness_policy]}\n"
            f"* **Policy progression note:** Bot `CHANGES_REQUESTED` reviews do not retroactively fail PRs that already passed `Strict`, so each level strictly relaxes the previous one.\n"
            f"* **Bot-review tracking columns:** {bot_cols_status}\n"
            f"* **Duplicate PR rows (full dataset):** {dup_prs}\n"
            f"* **Missing `merged_at` timestamps:** {missing_merged}\n"
            f"* **PRs with zero checks configured:** {zero_checks}\n"
            f"* **Pre-merge cutoff:** Only reviews submitted at or before `merged_at` count; plain comments and unsubmitted pending drafts cannot satisfy review approval.\n"
            f"* **Check deduplication:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`). Both `success` and `skipped` count as passing.\n"
            f"* **Conservative check scope:** Branch-protection rules were inaccessible (HTTP 403) without admin access, so all reported check runs and external commit statuses are evaluated rather than only required checks."
        )
        # Only display extract manifest stats when the saved manifest window covers this dataset.
        if manifest:
            m_start = manifest.get("start")
            m_end = manifest.get("end")
            manifest_matches = (
                m_start is not None
                and m_end is not None
                and m_start <= min_date.isoformat()
                and m_end >= max_date.isoformat()
            )
            if manifest_matches:
                failures_count = len(manifest.get("failures") or [])
                st.markdown(
                    f"* **Extract window (manifest):** {m_start} to {m_end}\n"
                    f"* **PRs found / fetched / cached:** {manifest.get('prs_found', 'n/a')} found — "
                    f"{manifest.get('prs_fetched_this_run', 'n/a')} fetched this run, "
                    f"{manifest.get('prs_skipped_already_saved', 'n/a')} skipped (already saved)\n"
                    f"* **Extract failures:** {failures_count}\n"
                    f"* **API calls (latest run):** {manifest.get('api_calls_this_run', 'n/a')} "
                    "(counts only PRs fetched in the latest run, not cached PRs)\n"
                    f"* **Rate-limit waits (latest run):** {manifest.get('rate_limit_waits', 'n/a')}\n"
                    f"* **Extract finished at:** `{manifest.get('finished_at', 'n/a')}`"
                )
            else:
                st.markdown(
                    f"* **Extract manifest window mismatch:** Saved manifest covers `{m_start}` to `{m_end}`, "
                    f"which does not match this dataset (`{min_date}` to `{max_date}`); "
                    "API call and failure stats are omitted."
                )
        else:
            st.markdown(
                "* **Extract manifest:** Not found (API call, failure, and rate-limit stats omitted)."
            )


# Execute main() only when invoked as a script (by Streamlit), not when imported by pytest.
if __name__ == "__main__":
    main()