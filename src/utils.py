"""Shared helpers used by every stage of the pipeline."""
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv


def setup_logging(level=logging.INFO):
    """Configure logging once, so every module prints timestamped messages."""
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
    load_dotenv()
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN not found. Create a .env file (see .env.example)."
        )
    return token.strip()


def write_json(path, data, indent=2):
    """Save a Python object as JSON, creating folders if needed.

    The data is written to a temporary file first and then renamed, so a
    crash halfway through can never leave a half-written file behind.
    indent=None writes compact JSON (smaller files, used for raw data).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        if indent is None:
            json.dump(data, f, separators=(",", ":"))
        else:
            json.dump(data, f, indent=indent)
    os.replace(temp_path, path)


def read_json(path):
    """Load a JSON file back into Python lists and dictionaries."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
