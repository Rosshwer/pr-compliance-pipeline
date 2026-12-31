"""Unit tests for Task 6 - main.py CLI entry point."""

# --- Built-in Python library imports ---
from datetime import date          # Fixed calendar dates for deterministic range assertions
from pathlib import Path           # Cross-platform temporary path checks
from types import SimpleNamespace  # Lightweight fake CompletedProcess for subprocess mocks
from unittest.mock import patch    # Replaces pipeline stages / launcher during isolated CLI tests

# --- Third-party test runner ---
import pytest

# --- Module under test ---
import main
from src.utils import DEFAULT_RAW_ROOT


def test_parse_args_defaults():
    """Verify default CLI flag values when invoked with no arguments."""
    args = main.parse_args([])
    assert args.repo is None
    assert args.days == 7
    assert args.chunk_days == 5
    assert args.raw_dir == "data/raw"
    assert args.data_dir == "data/processed"
    assert args.report_dir == "reports"
    assert args.limit is None
    assert not args.refresh
    assert not args.skip_extract
    assert not args.skip_transform
    assert not args.skip_report


@pytest.mark.parametrize(
    "bad_argv",
    [
        ["--repo", "no-slash"],                               # Missing owner/repo separator
        ["--repo", "a/b/c"],                                  # Extra slash segment
        ["--repo", "owner/"],                                 # Empty repo name
        ["--repo", "owner/my repo"],                          # Whitespace in repo slug
        ["--repo", "../evil"],                                # Parent-directory traversal segment
        ["--repo", "owner/."],                                # Current-directory dot segment
        ["--repo", "owner\\repo"],                            # Backslash in repo slug
        ["--days", "0"],                                      # Below 1-day minimum
        ["--days", "31"],                                     # Exceeds 30-day maximum
        ["--chunk-days", "0"],                                # Chunk size must be >= 1
        ["--limit", "0"],                                     # Limit must be >= 1
        ["--start", "2026-12-15", "--end", "2026-12-12"],     # Inverted dates
        ["--start", "2026-11-01", "--end", "2026-12-05"],     # Span exceeds 30 days
        ["--skip-extract", "--skip-transform", "--skip-report"],  # Nothing left to run
    ],
)
def test_parse_args_rejects_invalid_values(bad_argv):
    """Argparse validation errors should exit immediately with code 2."""
    with pytest.raises(SystemExit) as exc_info:
        main.parse_args(bad_argv)
    assert exc_info.value.code == 2


def test_main_non_interactive_requires_repo():
    """Non-interactive runs missing --repo exit with code 2 before running any stage."""
    with patch.object(main, "run_pipeline") as mock_pipeline:
        assert main.main(["--skip-extract", "--skip-transform"]) == 2
        assert main.main(["--no-prompt"]) == 2
    mock_pipeline.assert_not_called()


def test_resolve_date_range_days_and_explicit():
    """Check inclusive --days math and explicit --start/--end override behavior."""
    args_days = main.parse_args(["--days", "3"])
    assert main.resolve_date_range(args_days, today=date(2026, 12, 18)) == (
        date(2026, 12, 16),
        date(2026, 12, 18),
    )

    args_explicit = main.parse_args(["--start", "2026-12-01", "--end", "2026-12-10"])
    assert main.resolve_date_range(args_explicit, today=date(2026, 12, 18)) == (
        date(2026, 12, 1),
        date(2026, 12, 10),
    )


def test_resolve_date_range_future_start_raises():
    """Starting after today (implicit --end) must raise ValueError."""
    args = main.parse_args(["--start", "2026-12-25"])
    with pytest.raises(ValueError, match="cannot be after"):
        main.resolve_date_range(args, today=date(2026, 12, 18))


def test_build_paths_uses_double_underscore_slug():
    """Repo slugs swap '/' for '__' so paths stay flat and Windows-safe."""
    paths = main.build_paths("org/demo-repo", "r", "d", "rep")
    assert paths["prs_dir"] == Path("r/org__demo-repo/prs")
    assert paths["manifest_path"] == Path("r/org__demo-repo/manifest.json")
    assert paths["processed_json"] == Path("d/pr_compliance.json")


def test_main_runs_all_three_stages_in_order(tmp_path):
    """End-to-end orchestration check with mocked extract/transform/report stages."""
    calls = []

    def fake_extract(**kwargs):
        calls.append(("extract", kwargs))
        # Create minimal raw files expected by Stage 2 and Stage 3 existence checks.
        repo_dir = Path(kwargs["out_root"]) / kwargs["repo"].replace("/", "__")
        (repo_dir / "prs").mkdir(parents=True, exist_ok=True)
        (repo_dir / "prs" / "pr_1.json").write_text("{}", encoding="utf-8")
        (repo_dir / "manifest.json").write_text("{}", encoding="utf-8")
        return {
            "prs_found": 1,
            "prs_fetched_this_run": 1,
            "prs_skipped_already_saved": 0,
            "failures": [],
            "api_calls_this_run": 4,
        }

    def fake_transform(**kwargs):
        calls.append(("transform", kwargs))
        # Create processed JSON expected by Stage 3 existence check.
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[{}]", encoding="utf-8")
        return [{}]

    def fake_report(**kwargs):
        calls.append(("report", kwargs))
        return {"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0}

    with (
        patch.object(main, "run_extract", side_effect=fake_extract),
        patch.object(main, "run_transform", side_effect=fake_transform),
        patch.object(main, "run_report", side_effect=fake_report),
    ):
        rc = main.main([
            "--repo", "org/demo",
            "--start", "2026-12-12",
            "--end", "2026-12-13",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "proc"),
            "--report-dir", str(tmp_path / "rep"),
            "--chunk-days", "2",
            "--limit", "5",
            "--refresh",
        ])

    # Confirm exact call order and forwarded keyword arguments across all 3 stages.
    assert rc == 0
    assert [name for name, _ in calls] == ["extract", "transform", "report"]
    assert calls[0][1] == {
        "repo": "org/demo",
        "start": date(2026, 12, 12),
        "end": date(2026, 12, 13),
        "out_root": str(tmp_path / "raw"),
        "refresh": True,
        "chunk_days": 2,
        "limit": 5,
    }
    assert calls[1][1] == {
        "raw_dir": str(tmp_path / "raw" / "org__demo" / "prs"),
        "out_path": str(tmp_path / "proc" / "pr_compliance.json"),
        "start": date(2026, 12, 12),
        "end": date(2026, 12, 13),
    }
    assert calls[2][1] == {
        "in_path": str(tmp_path / "proc" / "pr_compliance.json"),
        "data_dir": str(tmp_path / "proc"),
        "report_dir": str(tmp_path / "rep"),
        "manifest_path": str(tmp_path / "raw" / "org__demo" / "manifest.json"),
    }


def test_main_missing_raw_files_stops_before_transform(tmp_path):
    """Offline run without cached PR JSON must return exit code 1 before transform."""
    with patch.object(main, "run_transform") as mock_transform:
        rc = main.main([
            "--skip-extract",
            "--repo", "org/missing",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "proc"),
            "--report-dir", str(tmp_path / "rep"),
        ])
    assert rc == 1
    mock_transform.assert_not_called()


def test_main_missing_processed_json_stops_before_report(tmp_path):
    """Skipping both extract and transform without processed JSON must return exit code 1."""
    with patch.object(main, "run_report") as mock_report:
        rc = main.main([
            "--skip-extract",
            "--skip-transform",
            "--repo", "org/demo",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "empty_proc"),
            "--report-dir", str(tmp_path / "rep"),
        ])
    assert rc == 1
    mock_report.assert_not_called()


def test_main_passes_none_manifest_when_absent_and_respects_skip_report(tmp_path):
    """Missing manifest passes None cleanly, and --skip-report prevents report execution."""
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir(parents=True)
    (proc_dir / "pr_compliance.json").write_text("[{}]", encoding="utf-8")

    with patch.object(
        main,
        "run_report",
        return_value={"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0},
    ) as mock_report:
        rc = main.main([
            "--skip-extract",
            "--skip-transform",
            "--repo", "org/no-manifest",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(proc_dir),
            "--report-dir", str(tmp_path / "rep"),
        ])
    assert rc == 0
    assert mock_report.call_args.kwargs["manifest_path"] is None

    prs_dir = tmp_path / "raw" / "org__demo" / "prs"
    prs_dir.mkdir(parents=True)
    (prs_dir / "pr_1.json").write_text("{}", encoding="utf-8")

    with (
        patch.object(main, "run_transform", return_value=[{}]) as mock_transform,
        patch.object(main, "run_report") as mock_report_skipped,
    ):
        rc_skip = main.main([
            "--skip-extract",
            "--skip-report",
            "--repo", "org/demo",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(proc_dir),
            "--report-dir", str(tmp_path / "rep"),
        ])
    assert rc_skip == 0
    mock_transform.assert_called_once()
    mock_report_skipped.assert_not_called()


def test_skip_extract_uses_manifest_window_when_no_dates_given(tmp_path):
    """Offline re-runs reuse manifest.json's saved window and pass manifest stats to report."""
    repo_dir = tmp_path / "raw" / "org__demo"
    (repo_dir / "prs").mkdir(parents=True)
    (repo_dir / "prs" / "pr_1.json").write_text("{}", encoding="utf-8")
    manifest_path = repo_dir / "manifest.json"
    manifest_path.write_text('{"start": "2026-12-07", "end": "2026-12-13"}', encoding="utf-8")

    def fake_transform(**kwargs):
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[{}]", encoding="utf-8")
        return [{}]

    with (
        patch.object(main, "run_transform", side_effect=fake_transform) as mock_transform,
        patch.object(
            main,
            "run_report",
            return_value={"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0},
        ) as mock_report,
    ):
        rc = main.main([
            "--skip-extract",
            "--repo", "org/demo",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "proc"),
            "--report-dir", str(tmp_path / "rep"),
        ])

    assert rc == 0
    assert mock_transform.call_args.kwargs["start"] == date(2026, 12, 7)
    assert mock_transform.call_args.kwargs["end"] == date(2026, 12, 13)
    assert mock_report.call_args.kwargs["manifest_path"] == str(manifest_path)


def test_skip_extract_ignores_mismatched_manifest_repo(tmp_path):
    """Offline runs ignore a manifest belonging to a different repository."""
    repo_dir = tmp_path / "raw" / "org__demo"
    (repo_dir / "prs").mkdir(parents=True)
    (repo_dir / "prs" / "pr_1.json").write_text("{}", encoding="utf-8")
    (repo_dir / "manifest.json").write_text(
        '{"repo": "other/repo", "start": "2026-12-07", "end": "2026-12-13"}',
        encoding="utf-8",
    )

    def fake_transform(**kwargs):
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[{}]", encoding="utf-8")
        return [{}]

    with (
        patch.object(main, "run_transform", side_effect=fake_transform) as mock_transform,
        patch.object(
            main,
            "run_report",
            return_value={"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0},
        ) as mock_report,
    ):
        rc = main.main([
            "--skip-extract",
            "--repo", "org/demo",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "proc"),
            "--report-dir", str(tmp_path / "rep"),
        ])

    assert rc == 0
    assert mock_transform.call_args.kwargs["start"] is None
    assert mock_transform.call_args.kwargs["end"] is None
    assert mock_report.call_args.kwargs["manifest_path"] is None


def test_skip_extract_explicit_dates_override_and_drop_mismatched_manifest(tmp_path):
    """Explicit offline dates override manifest.json and omit mismatched manifest stats."""
    repo_dir = tmp_path / "raw" / "org__demo"
    (repo_dir / "prs").mkdir(parents=True)
    (repo_dir / "prs" / "pr_1.json").write_text("{}", encoding="utf-8")
    (repo_dir / "manifest.json").write_text(
        '{"start": "2026-12-07", "end": "2026-12-13"}',
        encoding="utf-8",
    )

    def fake_transform(**kwargs):
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[{}]", encoding="utf-8")
        return [{}]

    with (
        patch.object(main, "run_transform", side_effect=fake_transform) as mock_transform,
        patch.object(
            main,
            "run_report",
            return_value={"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0},
        ) as mock_report,
    ):
        rc = main.main([
            "--skip-extract",
            "--repo", "org/demo",
            "--start", "2026-12-17",
            "--end", "2026-12-23",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(tmp_path / "proc"),
            "--report-dir", str(tmp_path / "rep"),
        ])

    assert rc == 0
    assert mock_transform.call_args.kwargs["start"] == date(2026, 12, 17)
    assert mock_transform.call_args.kwargs["end"] == date(2026, 12, 23)
    assert mock_report.call_args.kwargs["manifest_path"] is None


def test_resolve_date_range_accepts_30_days_and_rejects_31():
    """Confirm the exact 30-day inclusive boundary passes while wider spans raise."""
    args_30 = main.parse_args(["--days", "30"])
    assert main.resolve_date_range(args_30, today=date(2026, 12, 30)) == (
        date(2026, 12, 1),
        date(2026, 12, 30),
    )

    args_too_wide = main.parse_args(["--start", "2026-11-20"])
    with pytest.raises(ValueError, match="30-day maximum"):
        main.resolve_date_range(args_too_wide, today=date(2026, 12, 30))


def test_prompt_for_run_options_defaults_and_custom_validation(capsys):
    """Simulate interactive terminal answers for blank-repo retry, defaults, validation, and cancel."""
    # Blank repo re-prompts until a valid owner/repo is entered; blanks keep pull mode and 7 days.
    answers_default = iter(["", "org/demo", "", ""])
    res = main.prompt_for_run_options(main.parse_args([]), input_fn=lambda _: next(answers_default))
    assert res is not None
    assert res.repo == "org/demo"
    assert res.skip_extract is False
    assert res.days == 7

    # Invalid repo, custom days out of range (45 -> loops back to window menu),
    # then choose "5" again, valid 12 days + confirm.
    answers_custom = iter(["badrepo", "org/app", "1", "5", "45", "5", "12", "y"])
    res_custom = main.prompt_for_run_options(
        main.parse_args([]),
        input_fn=lambda _: next(answers_custom),
        today=date(2026, 12, 24),
    )
    assert res_custom is not None
    assert res_custom.repo == "org/app"
    assert res_custom.days == 12

    out = capsys.readouterr().out
    assert "home-assistant/core" not in out
    assert "5,000 requests/hr" in out

    # Cancelling at the >7-day confirmation prompt returns None.
    answers_cancel = iter(["org/app", "1", "4", "n"])
    assert main.prompt_for_run_options(
        main.parse_args([]),
        input_fn=lambda _: next(answers_cancel),
        today=date(2026, 12, 24),
    ) is None


def test_prompt_for_run_options_offline_manifest_default():
    """Choosing offline mode + option 1 clears start/end so manifest.json is used."""
    answers = iter(["org/app", "2", "1"])
    res = main.prompt_for_run_options(main.parse_args([]), input_fn=lambda _: next(answers))
    assert res is not None
    assert res.repo == "org/app"
    assert res.skip_extract is True
    assert res.start is None
    assert res.end is None


def test_prompt_launch_dashboard():
    """Blank Enter and 'y' launch the dashboard; 'n' declines."""
    assert main.prompt_launch_dashboard(input_fn=lambda _: "") is True
    assert main.prompt_launch_dashboard(input_fn=lambda _: "y") is True
    assert main.prompt_launch_dashboard(input_fn=lambda _: "n") is False


def test_launch_dashboard_forwards_custom_raw_dir(tmp_path):
    """launch_dashboard() forwards --raw-root only when raw_dir differs from DEFAULT_RAW_ROOT."""
    custom_raw = tmp_path / "custom_raw"
    fake_completed = SimpleNamespace(returncode=0)

    with patch.object(main.subprocess, "run", return_value=fake_completed) as mock_run:
        assert main.launch_dashboard(app_path=tmp_path / "app.py", raw_dir=DEFAULT_RAW_ROOT) == 0
        assert "--raw-root" not in mock_run.call_args.args[0]

        assert main.launch_dashboard(app_path=tmp_path / "app.py", raw_dir=custom_raw) == 0
        assert mock_run.call_args.args[0][-3:] == ["--", "--raw-root", str(custom_raw)]


def test_main_launch_dashboard_flag_invokes_launcher(tmp_path):
    """Passing --launch-dashboard invokes launch_dashboard() with raw_dir after completion."""
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir(parents=True)
    (proc_dir / "pr_compliance.json").write_text("[{}]", encoding="utf-8")

    with (
        patch.object(
            main,
            "run_report",
            return_value={"total_prs": 1, "compliant_prs": 1, "compliance_rate": 100.0},
        ),
        patch.object(main, "launch_dashboard", return_value=0) as mock_launch,
    ):
        rc = main.main([
            "--skip-extract",
            "--skip-transform",
            "--repo", "org/demo",
            "--launch-dashboard",
            "--raw-dir", str(tmp_path / "raw"),
            "--data-dir", str(proc_dir),
            "--report-dir", str(tmp_path / "rep"),
        ])

    assert rc == 0
    mock_launch.assert_called_once_with(raw_dir=str(tmp_path / "raw"))