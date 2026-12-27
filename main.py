"""Task 6 - CLI entry point running extract -> transform -> report.

Run interactively (prompts for repo, 1-30 day window, and dashboard launch):
    python main.py

Or pass explicit flags for scripted / non-interactive runs:
    python main.py --repo home-assistant/core --days 7
"""

# --- Built-in Python library imports ---
import argparse                                           # Parses and validates CLI flags like --repo and --days
import logging                                            # Writes timestamped INFO/ERROR logs across all stages
import subprocess                                         # Launches Streamlit using the active .venv interpreter
import sys                                                # Detects interactive terminals (isatty) and active Python
from datetime import date, datetime, timedelta, timezone  # Handles inclusive UTC date-range math
from pathlib import Path                                  # Builds cross-platform paths cleanly (Windows/Mac/Linux)
from typing import Callable                               # Type hint for injectable input() functions in tests

# --- Project pipeline stage imports ---
from src.extract import DEFAULT_DAYS, MAX_WINDOW_DAYS, run_extract, validate_date_range
from src.report import run_report
from src.transform import run_transform
from src.utils import read_json, setup_logging

# Logger tagged with this module's name so log lines show they came from `main`.
log = logging.getLogger(__name__)

# Absolute path to the Streamlit dashboard script (works regardless of current working directory).
APP_PATH = Path(__file__).resolve().parent / "src" / "app.py"
DEFAULT_REPO = "home-assistant/core"


def _is_valid_repo(repo: str) -> bool:
    """Return True if repo matches `owner/repo` with no whitespace."""
    parts = repo.split("/")
    # Must contain exactly one "/", with non-empty owner and repo names and no spaces/tabs.
    return len(parts) == 2 and all(part and not any(ch.isspace() for ch in part) for part in parts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and validate command-line flags for the full compliance pipeline."""
    parser = argparse.ArgumentParser(
        description="Run the PR compliance pipeline: extract -> transform -> report."
    )

    # --- Repository & date window flags ---
    parser.add_argument(
        "--repo",
        default=DEFAULT_REPO,
        help=f"GitHub repository in owner/repo format (default: {DEFAULT_REPO}).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"Number of days back to extract, including --end (default: {DEFAULT_DAYS}, max: {MAX_WINDOW_DAYS}).",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        help=f"First merge date in YYYY-MM-DD format (overrides --days; max span {MAX_WINDOW_DAYS} days).",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        help="Last merge date in YYYY-MM-DD format (default: today UTC).",
    )

    # --- Folder path flags ---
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

    # --- Extract behavior flags ---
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
        action="store_true",
        help="Re-download PRs during extract even if already cached.",
    )

    # --- Stage skip flags ---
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

    # --- Interactive / dashboard flags ---
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Disable interactive setup and dashboard approval prompts.",
    )
    parser.add_argument(
        "--launch-dashboard",
        action="store_true",
        help="Launch the Streamlit dashboard automatically after the pipeline finishes.",
    )

    args = parser.parse_args(argv)

    # --- Up-front argument validation (exit code 2 on error) ---
    if not _is_valid_repo(args.repo):
        parser.error(f"--repo must be in owner/repo format (for example: {DEFAULT_REPO}).")
    if args.days < 1 or args.days > MAX_WINDOW_DAYS:
        parser.error(f"--days must be between 1 and {MAX_WINDOW_DAYS}.")
    if args.chunk_days < 1:
        parser.error("--chunk-days must be at least 1.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1.")
    # Check start/end immediately when both flags are passed so invalid spans fail before any API work.
    if args.start and args.end:
        try:
            validate_date_range(args.start, args.end)
        except ValueError as exc:
            parser.error(str(exc))
    if args.skip_extract and args.skip_transform and args.skip_report:
        parser.error("Nothing to do: cannot skip extract, transform, and report together.")

    return args


def resolve_date_range(args: argparse.Namespace, today: date | None = None) -> tuple[date, date]:
    """Compute inclusive (start, end) merge dates using UTC today by default."""
    # `today` can be injected by unit tests for deterministic date math.
    end = args.end or today or datetime.now(timezone.utc).date()
    # Subtract (days - 1) because both start and end are inclusive (e.g., 7 days = today - 6 .. today).
    start = args.start or (end - timedelta(days=args.days - 1))
    validate_date_range(start, end)
    return start, end


def build_paths(repo: str, raw_dir: str, data_dir: str, report_dir: str) -> dict[str, Path]:
    """Derive consistent file and folder paths matching extract, transform, and report."""
    # Replace "/" with "__" so "owner/repo" becomes a safe flat folder name on Windows and Unix.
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
        # Ignore corrupted/inverted manifests instead of crashing an offline run.
        if start > end:
            log.warning("Manifest window in '%s' has start > end; ignoring.", manifest_path)
            return None
        return start, end
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("Could not read date window from '%s'; skipping window filter.", manifest_path)
        return None


def _prompt_custom_dates(input_fn: Callable[[str], str]) -> tuple[date, date]:
    """Loop until the user enters a valid inclusive YYYY-MM-DD range within MAX_WINDOW_DAYS."""
    while True:
        raw_start = input_fn("  Start date (YYYY-MM-DD UTC): ").strip()
        raw_end = input_fn("  End date   (YYYY-MM-DD UTC): ").strip()
        try:
            start = date.fromisoformat(raw_start)
            end = date.fromisoformat(raw_end)
            validate_date_range(start, end)
            return start, end
        except ValueError as exc:
            print(f"  Invalid range: {exc}. Please try again.")


def prompt_for_run_options(
    args: argparse.Namespace,
    input_fn: Callable[[str], str] = input,
    today: date | None = None,
) -> argparse.Namespace | None:
    """Interactively collect repo, mode, and 1-30 day window; return None if cancelled."""
    print("\n=== PR Compliance Pipeline Setup ===")
    try:
        # 1. Repository (accepts blank Enter to keep default args.repo)
        while True:
            repo_input = input_fn(f"Repository [{args.repo}]: ").strip()
            candidate = repo_input or args.repo
            if _is_valid_repo(candidate):
                args.repo = candidate
                break
            print(f"  Please use owner/repo format (for example: {DEFAULT_REPO}).")

        # 2. Mode (live GitHub pull vs offline cached re-run)
        print("\nRun mode:")
        print("  [1] Pull from GitHub + Analyze (default)")
        print("  [2] Offline only (reuse cached PR files)")
        while True:
            mode_choice = input_fn("Choose mode [1]: ").strip() or "1"
            if mode_choice == "1":
                args.skip_extract = False
                break
            if mode_choice == "2":
                args.skip_extract = True
                break
            print("  Enter 1 or 2.")

        # 3a. Offline date window (defaults to manifest.json window when choice is 1)
        if args.skip_extract:
            print("\nOffline date window:")
            print("  [1] Use saved manifest.json window (default)")
            print(f"  [2] Custom start/end dates (max {MAX_WINDOW_DAYS} days)")
            while True:
                off_choice = input_fn("Choose window [1]: ").strip() or "1"
                if off_choice == "1":
                    args.start = None
                    args.end = None
                    return args
                if off_choice == "2":
                    args.start, args.end = _prompt_custom_dates(input_fn)
                    return args
                print("  Enter 1 or 2.")

        # 3b. Online download window presets (1..30 days inclusive UTC)
        print(f"\nDate window to download (max {MAX_WINDOW_DAYS} days, inclusive UTC):")
        print(f"  [1] Last {DEFAULT_DAYS} days (default)")
        print("  [2] Last 1 day (24h)")
        print("  [3] Last 14 days")
        print(f"  [4] Last {MAX_WINDOW_DAYS} days")
        print(f"  [5] Custom number of days (1-{MAX_WINDOW_DAYS})")
        print(f"  [6] Custom start/end dates (YYYY-MM-DD, max {MAX_WINDOW_DAYS} days)")
        preset_days = {"1": 7, "2": 1, "3": 14, "4": 30}

        while True:
            choice = input_fn("Choose window [1]: ").strip() or "1"
            if choice in preset_days:
                args.days = preset_days[choice]
                args.start = None
                args.end = None
                break
            if choice == "5":
                raw_days = input_fn(f"  Enter days (1-{MAX_WINDOW_DAYS}): ").strip()
                try:
                    n = int(raw_days)
                    if 1 <= n <= MAX_WINDOW_DAYS:
                        args.days = n
                        args.start = None
                        args.end = None
                        break
                except ValueError:
                    pass
                print(f"  Please enter a whole number from 1 to {MAX_WINDOW_DAYS}.")
                continue
            if choice == "6":
                args.start, args.end = _prompt_custom_dates(input_fn)
                break
            print("  Enter a choice from 1 to 6.")

        # Warn before running large (> 7 day) downloads and estimate quota usage for default repo.
        start, end = resolve_date_range(args, today=today)
        span_days = (end - start).days + 1
        if span_days > DEFAULT_DAYS:
            print(
                f"\nNote: {span_days}-day window selected ({start} to {end}). "
                "Already-cached PRs are skipped automatically."
            )
            if args.repo == DEFAULT_REPO:
                est_prs = span_days * 87
                est_calls = est_prs * 4
                print(
                    f"  For {DEFAULT_REPO} (~87 PRs/day, ~4 API calls/PR), a cold pull is "
                    f"roughly ~{est_prs:,} PRs / ~{est_calls:,} API calls (GitHub quota: 5,000/hr)."
                )
            else:
                print(
                    "  GitHub's authenticated REST quota is 5,000 requests/hr; "
                    "smaller business repos typically finish quickly."
                )
            confirm = input_fn("Proceed? [Y/n]: ").strip().lower()
            if confirm in {"n", "no"}:
                print("Cancelled.")
                return None

        return args
    except (EOFError, KeyboardInterrupt):
        # Gracefully cancel on Ctrl+C or closed stdin instead of printing a traceback.
        print("\nCancelled.")
        return None


def prompt_launch_dashboard(input_fn: Callable[[str], str] = input) -> bool:
    """Ask the user whether to start the Streamlit dashboard."""
    try:
        reply = input_fn("\nLaunch Streamlit dashboard now? [Y/n]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    # Pressing Enter (empty string) defaults to Yes.
    return reply not in {"n", "no"}


def launch_dashboard(app_path: Path = APP_PATH) -> int:
    """Start the Streamlit dashboard using the currently active Python interpreter."""
    log.info("Launching Streamlit dashboard: %s", app_path)
    try:
        # Use sys.executable so Streamlit runs inside the active .venv even without global PATH setup.
        completed = subprocess.run(
            [sys.executable, "-m", "streamlit", "run", str(app_path)],
            check=False,
        )
        return completed.returncode
    except KeyboardInterrupt:
        # Ctrl+C stops Streamlit cleanly with exit code 0.
        return 0


def run_pipeline(args: argparse.Namespace, today: date | None = None) -> dict:
    """Execute the selected pipeline stages in order and return stage summaries."""
    paths = build_paths(args.repo, args.raw_dir, args.data_dir, args.report_dir)
    manifest_path = paths["manifest_path"]
    manifest_window: tuple[date, date] | None = None
    window: tuple[date, date] | None = None
    summary: dict = {
        "repo": args.repo,
        "extract": None,
        "transform_count": None,
        "report": None,
    }

    # --- Stage 1: Extract ---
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
        # Reuse the saved manifest window offline unless the caller explicitly passed --start/--end.
        manifest_window = read_manifest_window(manifest_path)
        if args.start is not None or args.end is not None:
            window = resolve_date_range(args, today=today)
        elif manifest_window is not None:
            window = manifest_window

    # --- Stage 2: Transform ---
    if not args.skip_transform:
        prs_dir = paths["prs_dir"]
        # Fail with a clear message if no cached pr_*.json bundles exist yet.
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

    # --- Stage 3: Report ---
    if not args.skip_report:
        processed_json = paths["processed_json"]
        if not processed_json.exists():
            raise FileNotFoundError(
                f"Processed file not found at '{processed_json}'. Run without --skip-transform first."
            )
        # Omit extract manifest stats when an offline run analyzes a different window than manifest.json.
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
    effective_argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    # Enter interactive setup only when run with zero flags inside a real terminal (not piped/CI).
    interactive = (len(effective_argv) == 0) and (not args.no_prompt) and sys.stdin.isatty()

    if interactive:
        updated = prompt_for_run_options(args)
        if updated is None:
            return 0
        args = updated

    setup_logging()

    try:
        summary = run_pipeline(args)
    except (FileNotFoundError, ValueError) as exc:
        # Convert expected runtime/config issues into a clean error log and exit code 1.
        log.error("%s", exc)
        return 1

    # Log the headline pass count when the report stage ran and returned metrics.
    rep = summary["report"]
    if isinstance(rep, dict) and {"compliant_prs", "total_prs", "compliance_rate"}.issubset(rep):
        log.info(
            "Pipeline finished: %d/%d compliant (%.1f%%).",
            rep["compliant_prs"],
            rep["total_prs"],
            rep["compliance_rate"],
        )
    else:
        log.info("Pipeline finished.")

    # Auto-launch dashboard if requested by flag, or prompt if running interactively.
    if args.launch_dashboard:
        return launch_dashboard()
    if interactive and prompt_launch_dashboard():
        return launch_dashboard()

    log.info("Launch dashboard anytime with: python -m streamlit run src/app.py")
    return 0


# Pass main()'s numeric return value directly to the OS as the process exit code.
if __name__ == "__main__":
    raise SystemExit(main())