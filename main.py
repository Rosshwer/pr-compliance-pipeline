"""Task 6 - CLI entry point running extract -> transform -> report.

Run interactively (prompts for repo, 1-30 day window, and dashboard launch):
    python main.py

Or pass explicit flags for scripted / non-interactive runs:
    python main.py --repo owner/name --days 7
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
from src.utils import (
    DEFAULT_CHART_FILENAME,
    DEFAULT_COMPLIANCE_JSON,
    DEFAULT_PROCESSED_DIR,
    DEFAULT_RAW_ROOT,
    DEFAULT_REPORT_DIR,
    DEFAULT_SUMMARY_FILENAME,
    is_valid_repo,
    manifest_path_for_repo,
    raw_prs_dir,
    raw_repo_dir,
    read_json,
    setup_logging,
)

# Logger tagged with this module's name so log lines show they came from `main`.
log = logging.getLogger(__name__)

# Absolute path to the Streamlit dashboard script (works regardless of current working directory).
APP_PATH = Path(__file__).resolve().parent / "src" / "app.py"


def _is_valid_repo(repo: str) -> bool:
    """Return True if repo matches `owner/repo` with no whitespace, backslashes, or dot segments."""
    return is_valid_repo(repo)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and validate command-line flags for the full compliance pipeline."""
    default_raw = DEFAULT_RAW_ROOT.as_posix()
    default_processed = DEFAULT_PROCESSED_DIR.as_posix()
    default_reports = DEFAULT_REPORT_DIR.as_posix()

    parser = argparse.ArgumentParser(
        description="Run the PR compliance pipeline: extract -> transform -> report."
    )

    # --- Repository & date window flags ---
    parser.add_argument(
        "--repo",
        default=None,
        help="GitHub repository in owner/repo format (required for non-interactive runs).",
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
        default=default_raw,
        help=f"Root folder for raw extracted JSON and manifest (default: {default_raw}).",
    )
    parser.add_argument(
        "--data-dir",
        default=default_processed,
        help=f"Folder for processed JSON, CSV, and Parquet outputs (default: {default_processed}).",
    )
    parser.add_argument(
        "--report-dir",
        default=default_reports,
        help=(
            f"Folder for {DEFAULT_CHART_FILENAME} and {DEFAULT_SUMMARY_FILENAME} "
            f"(default: {default_reports})."
        ),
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
        help=f"Skip transformation and reuse saved {DEFAULT_COMPLIANCE_JSON.name}.",
    )
    parser.add_argument(
        "--skip-report",
        action="store_true",
        help=f"Skip CSV/Parquet export, chart generation, and {DEFAULT_SUMMARY_FILENAME}.",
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
    # Allow args.repo=None here so zero-flag interactive runs can prompt for it in main().
    if args.repo is not None and not _is_valid_repo(args.repo):
        parser.error("--repo must be in owner/repo format (no spaces, backslashes, or '.'/'..' segments).")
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


def build_paths(
    repo: str,
    raw_dir: str | Path,
    data_dir: str | Path,
    report_dir: str | Path,
) -> dict[str, Path]:
    """Derive consistent file and folder paths matching extract, transform, and report."""
    return {
        "repo_dir": raw_repo_dir(repo, raw_dir),
        "prs_dir": raw_prs_dir(repo, raw_dir),
        "manifest_path": manifest_path_for_repo(repo, raw_dir),
        "processed_json": Path(data_dir) / DEFAULT_COMPLIANCE_JSON.name,
        "data_dir": Path(data_dir),
        "report_dir": Path(report_dir),
    }


def read_manifest_window(
    manifest_path: Path,
    expected_repo: str | None = None,
) -> tuple[date, date] | None:
    """Read inclusive (start, end) dates from manifest.json, or None if unavailable or mismatched."""
    if not manifest_path.exists():
        return None
    try:
        manifest = read_json(manifest_path)
        m_repo = manifest.get("repo")
        # Ignore a manifest copied from a different repository instead of using its window.
        if expected_repo and m_repo not in (None, expected_repo):
            log.warning(
                "Manifest in '%s' is for '%s' (expected '%s'); ignoring.",
                manifest_path,
                m_repo,
                expected_repo,
            )
            return None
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
        # 1. Repository (prompts explicitly when no default is set; Enter keeps args.repo if provided)
        repo_prompt = f"Repository [{args.repo}]: " if args.repo else "Repository (owner/repo): "
        while True:
            repo_input = input_fn(repo_prompt).strip()
            candidate = repo_input or args.repo
            if candidate and _is_valid_repo(candidate):
                args.repo = candidate
                break
            print("  Please enter owner/repo format (no spaces, backslashes, or '.'/'..' segments).")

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

        # 3b. Online download window presets (1..MAX_WINDOW_DAYS inclusive UTC)
        print(f"\nDate window to download (max {MAX_WINDOW_DAYS} days, inclusive UTC):")
        print(f"  [1] Last {DEFAULT_DAYS} days (default)")
        print("  [2] Last 1 day (24h)")
        print("  [3] Last 14 days")
        print(f"  [4] Last {MAX_WINDOW_DAYS} days")
        print(f"  [5] Custom number of days (1-{MAX_WINDOW_DAYS})")
        print(f"  [6] Custom start/end dates (YYYY-MM-DD, max {MAX_WINDOW_DAYS} days)")
        preset_days = {"1": DEFAULT_DAYS, "2": 1, "3": 14, "4": MAX_WINDOW_DAYS}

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

        # Warn before running large (> DEFAULT_DAYS) downloads with a repo-agnostic quota reminder.
        start, end = resolve_date_range(args, today=today)
        span_days = (end - start).days + 1
        if span_days > DEFAULT_DAYS:
            print(
                f"\nNote: {span_days}-day window selected ({start} to {end}). "
                "Already-cached PRs are skipped automatically."
            )
            print(
                "  GitHub's authenticated REST quota is 5,000 requests/hr "
                "(roughly 4 API calls per uncached PR, more when paginated)."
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


def launch_dashboard(app_path: Path = APP_PATH, raw_dir: str | Path | None = None) -> int:
    """Start the Streamlit dashboard using the currently active Python interpreter."""
    # Use sys.executable so Streamlit runs inside the active .venv even without global PATH setup.
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_path)]
    # Forward custom --raw-dir so src/app.py locates the matching manifest.json.
    if raw_dir is not None and Path(raw_dir).resolve() != DEFAULT_RAW_ROOT.resolve():
        cmd.extend(["--", "--raw-root", str(raw_dir)])

    log.info("Launching Streamlit dashboard: %s", " ".join(cmd))
    try:
        completed = subprocess.run(cmd, check=False)
        return completed.returncode
    except KeyboardInterrupt:
        # Ctrl+C stops Streamlit cleanly with exit code 0.
        return 0


def run_pipeline(args: argparse.Namespace, today: date | None = None) -> dict:
    """Execute the selected pipeline stages in order and return stage summaries."""
    if not args.repo or not _is_valid_repo(args.repo):
        raise ValueError(
            f"Invalid or missing repository: {args.repo!r}. Expected 'owner/repo'."
        )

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
        manifest_window = read_manifest_window(manifest_path, expected_repo=args.repo)
        if args.start is not None or args.end is not None:
            window = resolve_date_range(args, today=today)
        elif manifest_window is not None:
            window = manifest_window

    # --- Stage 2: Transform ---
    if not args.skip_transform:
        prs_dir = paths["prs_dir"]
        # Fail with a clear message if no cached pr_*.json bundles exist yet.
        if not prs_dir.exists() or not any(prs_dir.glob("pr_*.json")):
            hint = " Run without --skip-extract first." if args.skip_extract else " No PRs were saved during extract."
            raise FileNotFoundError(f"No raw PR files found in '{prs_dir}'.{hint}")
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

    if not args.repo:
        log.error("--repo is required in non-interactive mode (example: python main.py --repo owner/name).")
        return 2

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
        return launch_dashboard(raw_dir=args.raw_dir)
    if interactive and prompt_launch_dashboard():
        return launch_dashboard(raw_dir=args.raw_dir)

    if Path(args.raw_dir).resolve() != DEFAULT_RAW_ROOT.resolve():
        log.info("Launch dashboard anytime with: python -m streamlit run src/app.py -- --raw-root %s", args.raw_dir)
    else:
        log.info("Launch dashboard anytime with: python -m streamlit run src/app.py")
    return 0


# Pass main()'s numeric return value directly to the OS as the process exit code.
if __name__ == "__main__":
    raise SystemExit(main())