"""Capture safe run-time version metadata for Explorer evidence."""

import platform
import subprocess
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _git(root: Path, *args: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), *args], stderr=subprocess.DEVNULL, text=True, timeout=3,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def capture_environment(root: Path) -> dict:
    manifest = root / "pyproject.toml"
    try:
        with manifest.open("rb") as source:
            project_version = tomllib.load(source).get("project", {}).get("version")
    except (OSError, ValueError):
        project_version = None
    try:
        playwright_version = version("playwright")
    except PackageNotFoundError:
        playwright_version = None
    revision = _git(root, "rev-parse", "--verify", "HEAD")
    status = _git(root, "status", "--porcelain", "--untracked-files=normal") if revision else None
    return {
        "project": {
            "version": project_version,
            "commit": revision,
            "branch": _git(root, "branch", "--show-current") if revision else None,
            "dirty": bool(status) if status is not None else None,
        },
        "runtime": {
            "python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()}",
            "architecture": platform.machine(),
            "playwright": playwright_version,
            "browser": "Chromium",
        },
    }
