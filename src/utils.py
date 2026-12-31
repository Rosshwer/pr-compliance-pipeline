"""Shared helpers, default paths, and repository utilities for every pipeline stage."""

# --- Built-in Python library imports ---
import json               # Reads and writes JSON data files
import logging            # Emits formatted, timestamped status messages
import os                 # Reads environment variables and performs atomic file replacement
import re                 # Validates and extracts owner/repo names from GitHub PR URLs
from pathlib import Path  # Cross-platform file path handling (Windows/Mac/Linux)

# --- Third-party imports ---
from dotenv import load_dotenv  # Loads key/value secrets (like GITHUB_TOKEN) from a local .env file


# --- Shared default pipeline paths & labels (single source of truth) ---
DEFAULT_RAW_ROOT = Path("data/raw")
DEFAULT_PROCESSED_DIR = Path("data/processed")
DEFAULT_REPORT_DIR = Path("reports")
DEFAULT_COMPLIANCE_JSON = DEFAULT_PROCESSED_DIR / "pr_compliance.json"
DEFAULT_COMPLIANCE_CSV = DEFAULT_PROCESSED_DIR / "pr_compliance.csv"
DEFAULT_COMPLIANCE_PARQUET = DEFAULT_PROCESSED_DIR / "pr_compliance.parquet"
DEFAULT_CHART_FILENAME = "compliance_chart.png"
DEFAULT_SUMMARY_FILENAME = "summary.md"
UNKNOWN_REPO_LABEL = "unknown/repo"

# Matches standard GitHub PR URLs such as https://github.com/owner/repo/pull/123
# (with optional www., trailing slash, query string, or fragment).
_PR_URL_REPO_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+/[^/\s]+)/pull/\d+/?(?:[?#].*)?$",
    re.IGNORECASE,
)


def setup_logging(level=logging.INFO):
    """Configure logging once, so every module prints timestamped messages."""
    # Example output: "23:16:54 INFO    src.transform: Transformed 607 PRs -> ..."
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def is_valid_repo(repo: str) -> bool:
    """Return True if repo matches `owner/repo` with no whitespace, backslashes, or dot segments."""
    if not isinstance(repo, str):
        return False
    parts = repo.split("/")
    # Reject empty segments, "." / ".." path traversal segments, backslashes, and whitespace.
    return len(parts) == 2 and all(
        part
        and part not in {".", ".."}
        and "\\" not in part
        and not any(ch.isspace() for ch in part)
        for part in parts
    )


def repo_slug(repo: str) -> str:
    """Convert a validated `owner/repo` string into a filesystem-safe folder name."""
    if not is_valid_repo(repo):
        raise ValueError(f"Invalid repository name: {repo!r}. Expected 'owner/repo'.")
    return repo.replace("/", "__")


def raw_repo_dir(repo: str, raw_root: str | Path = DEFAULT_RAW_ROOT) -> Path:
    """Return `<raw_root>/<owner>__<repo>` for a repository."""
    return Path(raw_root) / repo_slug(repo)


def raw_prs_dir(repo: str, raw_root: str | Path = DEFAULT_RAW_ROOT) -> Path:
    """Return `<raw_root>/<owner>__<repo>/prs` for a repository."""
    return raw_repo_dir(repo, raw_root) / "prs"


def manifest_path_for_repo(repo: str, raw_root: str | Path = DEFAULT_RAW_ROOT) -> Path:
    """Return `<raw_root>/<owner>__<repo>/manifest.json` for a repository."""
    return raw_repo_dir(repo, raw_root) / "manifest.json"


def parse_repo_from_pr_url(url: str | None) -> str | None:
    """Extract a validated `owner/repo` from a GitHub pull request URL, or None."""
    if not url or not isinstance(url, str):
        return None
    match = _PR_URL_REPO_RE.match(url.strip())
    if not match:
        return None
    repo = match.group(1)
    # Double-check the captured segments against the same safety rules as CLI inputs.
    return repo if is_valid_repo(repo) else None


def load_token():
    """Return the GitHub token from the environment or the .env file.

    Raises a clear error if it is missing or blank, instead of letting a
    confusing 401 error appear later.
    """
    # Populate os.environ with any variables defined in the project's .env file
    # (already-exported shell variables keep precedence).
    load_dotenv()

    # Strip accidental whitespace/newlines before checking so a blank token fails fast.
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN not found or empty. Create a .env file (see .env.example)."
        )

    return token


def write_json(path, data, indent=2):
    """Save a Python object as JSON, creating folders if needed.

    The data is written to a temporary file first and then renamed, so a
    crash halfway through can never leave a half-written file behind.
    indent=None writes compact JSON (smaller files, used for raw data).
    """
    path = Path(path)
    # Ensure parent directories exist before attempting to open the output file.
    path.parent.mkdir(parents=True, exist_ok=True)

    # Write into a sibling ".tmp" file first so the target stays untouched until write finishes.
    temp_path = path.with_name(path.name + ".tmp")
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            if indent is None:
                # Compact single-line JSON with no extra spaces (minimizes disk usage for raw PR bundles).
                json.dump(data, f, separators=(",", ":"))
            else:
                # Pretty-printed JSON for human-readable processed files and manifests.
                json.dump(data, f, indent=indent)

        # Atomic swap on the same filesystem: replaces the destination in one OS operation.
        os.replace(temp_path, path)
    except BaseException:
        # Remove the partial temp file on serialization errors, disk errors, or interrupts.
        temp_path.unlink(missing_ok=True)
        raise


def read_json(path):
    """Load a JSON file back into Python lists and dictionaries."""
    # Always specify UTF-8 so non-ASCII PR titles, names, and emojis decode cleanly on Windows.
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)