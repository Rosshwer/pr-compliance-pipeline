"""Task 6 - CLI entry point running extract -> transform -> report.

Provides one command to orchestrate all three batch pipeline stages in order:
    python main.py --repo home-assistant/core --days 7

Use --skip-extract, --skip-transform, or --skip-report to re-run only part of
the pipeline against files that are already saved on disk.
"""

# --- Built-in Python library imports ---
import argparse                                           # Parses and validates CLI flags like --repo and --days
import logging                                            # Writes timestamped INFO/ERROR logs across all stages
from datetime import date, datetime, timedelta, timezone  # Handles inclusive UTC date-range math
from pathlib import Path                                  # Builds cross-platform paths cleanly (Windows/Mac/Linux)

# --- Project pipeline stage imports ---
# Importing the runner functions directly lets main.py pass consistent paths
# between stages and lets tests swap in fake runners without calling GitHub.
from src.extract import run_extract
from src.report import run_report
from src.transform import run_transform
from src.utils import read_json, setup_logging

# Logger tagged with this module's name so log lines show they came from `main`.
log = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and validate command-line flags for the full compliance pipeline.

    Accepts an optional `argv` list so unit tests can pass fake CLI arguments
    without touching sys.argv.
    """
    parser = argparse.ArgumentParser(
        description="Run the PR compliance pipeline: extract -> transform -> report."
    )

    # --- Repository & date window flags ---
    parser.add_argument(
        "--repo",
        default="home-assistant/core",
        help="GitHub repository in owner/repo format (default: home-assistant/core).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of days back to extract, including --end (default: 7).",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,   # Automatically rejects strings not formatted as YYYY-MM-DD
        help="First merge date in YYYY-MM-DD format (overrides --days).",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,   # Automatically rejects strings not formatted as YYYY-MM-DD
        help="Last merge date in YYYY-MM-DD format (default: today UTC).",
    )

    # --- Folder path flags ---
    # Named explicitly (--raw-dir, --data-dir, --report-dir) to avoid ambiguity,
    # since extract.py and transform.py both call their output flag `--out`.
    parser.add_argument(
        "--raw-dir",
        default="data/raw",
        help="Root folder for raw extracted JSON and manifest (default: data/raw).",
    )
    parser.add_argument(
        "--data-dir",
        default="data/processed",
        help="Folder for processed JSON, CSV, and Parquet outputs (default: data/processed).",
    )
    parser.add_argument(
        "--report-dir",
        default="reports",
        help="Folder for compliance_chart.png and summary.md (default: reports).",
    )

    # --- Extract behavior flags (passed straight through to run_extract) ---
    parser.add_argument(
        "--chunk-days",
        type=int,
        default=5,
        help="Search window size in days for extract (default: 5).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Optional cap on PRs fetched during extract (handy for smoke tests).",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",       # Flag defaults to False; becomes True only when passed
        help="Re-download PRs during extract even if already cached.",
    )

    # --- Stage skip flags (can be combined freely except all three at once) ---
    parser.add_argument(
        "--skip-extract",
        action="store_true",
        help="Skip GitHub API extraction and reuse saved raw PR JSON files.",
    )
    parser.add_argument(
        "--skip-transform",
        action="store_true",
        help="Skip transformation and reuse saved pr_compliance.json.",
    )
    parser.add_argument(
        "--skip-report",
        action="store_true",
        help="Skip CSV/Parquet export, chart generation, and summary.md.",
    )

    args = parser.parse_args(argv)

    # --- Up-front argument validation (exits with standard CLI code 2 on error) ---
    # Require exactly one slash with non-empty, whitespace-free owner and repo names.
    parts = args.repo.split("/")
    if len(parts) != 2 or not all(part and not any(ch.isspace() for ch in part) for part in parts):
        parser.error("--repo must be in owner/repo format (for example: home-assistant/core).")
    if args.days < 1:
        parser.error("--days must be at least 1.")
    if args.chunk_days < 1:
        parser.error("--chunk-days must be at least 1.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1.")
    # Catch reversed dates right away when both --start and --end are supplied.
    # (If only --start is passed, resolve_date_range() checks it against today UTC.)
    if args.start and args.end and args.start > args.end:
        parser.error("--start cannot be after --end.")
    # Block running with every stage turned off so the CLI never silently does nothing.
    if args.skip_extract and args.skip_transform and args.skip_report:
        parser.error("Nothing to do: cannot skip extract, transform, and report together.")

    return args


def resolve_date_range(args: argparse.Namespace, today: date | None = None) -> tuple[date, date]:
    """Compute inclusive (start, end) merge dates using UTC today by default.

    `today` is optional and exists strictly so unit tests can pin the clock
    instead of depending on whatever date pytest runs.
    """
    end = args.end or today or datetime.now(timezone.utc).date()
    # Subtract (days - 1) so the range is inclusive of both endpoints (e.g., 1 day -> today..today).
    start = args.start or (end - timedelta(days=args.days - 1))
    # Catches the case where --start is in the future relative to the default UTC end date.
    if start > end:
        raise ValueError(f"Start date ({start}) cannot be after end date ({end}).")
    return start, end


def build_paths(repo: str, raw_dir: str, data_dir: str, report_dir: str) -> dict[str, Path]:
    """Derive consistent file and folder paths matching extract, transform, and report."""
    # Match extract.py's folder naming convention ("owner/repo" -> "owner__repo") so
    # transform and report always point at the exact repo being run instead of transform's
    # hardcoded default for home-assistant/core.
    repo_dir = Path(raw_dir) / repo.replace("/", "__")
    return {
        "repo_dir": repo_dir,
        "prs_dir": repo_dir / "prs",
        "manifest_path": repo_dir / "manifest.json",
        "processed_json": Path(data_dir) / "pr_compliance.json",
        "data_dir": Path(data_dir),
        "report_dir": Path(report_dir),
    }


def read_manifest_window(manifest_path: Path) -> tuple[date, date] | None:
    """Read inclusive (start, end) dates from manifest.json, or None if unavailable."""
    if not manifest_path.exists():
        return None
    try:
        manifest = read_json(manifest_path)
        start = date.fromisoformat(manifest["start"])
        end = date.fromisoformat(manifest["end"])
        if start > end:
            log.warning("Manifest window in '%s' has start > end; ignoring.", manifest_path)
            return None
        return start, end
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("Could not read date window from '%s'; skipping window filter.", manifest_path)
        return None


def run_pipeline(args: argparse.Namespace, today: date | None = None) -> dict:
    """Execute the selected pipeline stages in order and return stage summaries."""
    paths = build_paths(args.repo, args.raw_dir, args.data_dir, args.report_dir)
    manifest_path = paths["manifest_path"]
    manifest_window: tuple[date, date] | None = None
    window: tuple[date, date] | None = None
    # Collect each stage's result so callers and main() can log a final summary.
    summary: dict = {
        "repo": args.repo,
        "extract": None,
        "transform_count": None,
        "report": None,
    }

    # --- Stage 1: Extract (calls GitHub API; skipped when --skip-extract is set) ---
    if not args.skip_extract:
        window = resolve_date_range(args, today=today)
        start, end = window
        log.info("Stage 1/3 - Extract: %s (%s to %s)", args.repo, start, end)
        manifest = run_extract(
            repo=args.repo,
            start=start,
            end=end,
            out_root=args.raw_dir,
            refresh=args.refresh,
            chunk_days=args.chunk_days,
            limit=args.limit,
        )
        summary["extract"] = manifest
        log.info(
            "Extract done: %d fetched, %d skipped, %d failed, %d API calls.",
            manifest["prs_fetched_this_run"],
            manifest["prs_skipped_already_saved"],
            len(manifest["failures"]),
            manifest["api_calls_this_run"],
        )
    else:
        log.info("Stage 1/3 - Extract: skipped")
        # When skipping extract, use explicit --start/--end if supplied; otherwise reuse
        # the saved manifest window so --days's default of 7 never hijacks offline runs.
        manifest_window = read_manifest_window(manifest_path)
        if args.start is not None or args.end is not None:
            window = resolve_date_range(args, today=today)
        elif manifest_window is not None:
            window = manifest_window

    # --- Stage 2: Transform (offline; converts raw pr_*.json files into compliance records) ---
    if not args.skip_transform:
        prs_dir = paths["prs_dir"]
        # Guard before calling run_transform(): otherwise an empty/missing folder would
        # make transform overwrite pr_compliance.json with an empty list [].
        if not prs_dir.exists() or not any(prs_dir.glob("pr_*.json")):
            raise FileNotFoundError(
                f"No raw PR files found in '{prs_dir}'. Run without --skip-extract first."
            )
        t_start, t_end = window if window is not None else (None, None)
        if window is not None:
            log.info(
                "Stage 2/3 - Transform: %s (%s to %s) -> %s",
                prs_dir,
                t_start,
                t_end,
                paths["processed_json"],
            )
        else:
            log.info("Stage 2/3 - Transform: %s -> %s", prs_dir, paths["processed_json"])
        records = run_transform(
            raw_dir=str(prs_dir),
            out_path=str(paths["processed_json"]),
            start=t_start,
            end=t_end,
        )
        summary["transform_count"] = len(records)
    else:
        log.info("Stage 2/3 - Transform: skipped")

    # --- Stage 3: Report (exports CSV, Parquet, PNG chart, and summary.md) ---
    if not args.skip_report:
        processed_json = paths["processed_json"]
        # Fail clearly before calling run_report() if pr_compliance.json hasn't been created yet.
        if not processed_json.exists():
            raise FileNotFoundError(
                f"Processed file not found at '{processed_json}'. Run without --skip-transform first."
            )
        # Attach manifest stats only when they describe the same window being reported.
        if not manifest_path.exists():
            manifest_arg = None
        elif args.skip_extract and (manifest_window is None or window != manifest_window):
            if manifest_window is not None and window is not None:
                log.info(
                    "Skipping manifest stats in report: window %s..%s does not match manifest %s..%s.",
                    window[0],
                    window[1],
                    manifest_window[0],
                    manifest_window[1],
                )
            manifest_arg = None
        else:
            manifest_arg = str(manifest_path)

        log.info("Stage 3/3 - Report: %s -> %s", processed_json, paths["report_dir"])
        summary["report"] = run_report(
            in_path=str(processed_json),
            data_dir=str(paths["data_dir"]),
            report_dir=str(paths["report_dir"]),
            manifest_path=manifest_arg,
        )
    else:
        log.info("Stage 3/3 - Report: skipped")

    return summary


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `python main.py`; returns a shell exit code (0, 1, or 2)."""
    # parse_args() exits with code 2 on bad CLI flags.
    args = parse_args(argv)
    setup_logging()

    try:
        summary = run_pipeline(args)
    except (FileNotFoundError, ValueError) as exc:
        # Turn expected missing-file or bad-date errors into a clean log line + exit code 1.
        # Unexpected bugs (e.g., bad token or HTTP 401) still raise loudly with a traceback.
        log.error("%s", exc)
        return 1

    # Print final headline numbers when report ran and returned the expected keys;
    # otherwise fall back to a generic completion line. The Streamlit dashboard stays
    # separate because it is a long-running web server, not a batch job.
    rep = summary["report"]
    if isinstance(rep, dict) and {"compliant_prs", "total_prs", "compliance_rate"}.issubset(rep):
        log.info(
            "Pipeline finished: %d/%d compliant (%.1f%%). Launch dashboard with: "
            "python -m streamlit run src/app.py",
            rep["compliant_prs"],
            rep["total_prs"],
            rep["compliance_rate"],
        )
    else:
        log.info("Pipeline finished. Launch dashboard with: python -m streamlit run src/app.py")
    return 0


# Only run main() when executed directly (`python main.py`), NOT when imported by pytest.
# Passing the returned int to SystemExit exposes exit codes (0/1/2) to terminals and schedulers.
if __name__ == "__main__":
    raise SystemExit(main())