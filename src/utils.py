"""Shared helpers used by every stage of the pipeline."""

# --- Built-in Python library imports ---
import json               # Reads and writes JSON data files
import logging            # Emits formatted, timestamped status messages
import os                 # Reads environment variables and performs atomic file replacement
from pathlib import Path  # Cross-platform file path handling (Windows/Mac/Linux)

# --- Third-party imports ---
from dotenv import load_dotenv  # Loads key/value secrets (like GITHUB_TOKEN) from a local .env file


def setup_logging(level=logging.INFO):
    """Configure logging once, so every module prints timestamped messages."""
    # Example output: "23:16:54 INFO    src.transform: Transformed 607 PRs -> ..."
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def load_token():
    """Return the GitHub token from the environment or the .env file.

    Raises a clear error if it is missing, instead of letting a confusing
    401 error appear later.
    """
    # Populate os.environ with any variables defined in the project's .env file
    # (already-exported shell variables keep precedence).
    load_dotenv()
    token = os.getenv("GITHUB_TOKEN")

    # Fail fast with an actionable message if no token is configured.
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN not found. Create a .env file (see .env.example)."
        )

    # Strip accidental leading/trailing whitespace or newlines from .env edits.
    return token.strip()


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
    with open(temp_path, "w", encoding="utf-8") as f:
        if indent is None:
            # Compact single-line JSON with no extra spaces (minimizes disk usage for raw PR bundles).
            json.dump(data, f, separators=(",", ":"))
        else:
            # Pretty-printed JSON for human-readable processed files and manifests.
            json.dump(data, f, indent=indent)

    # Atomic swap on the same filesystem: replaces the destination in one OS operation.
    os.replace(temp_path, path)


def read_json(path):
    """Load a JSON file back into Python lists and dictionaries."""
    # Always specify UTF-8 so non-ASCII PR titles, names, and emojis decode cleanly on Windows.
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)