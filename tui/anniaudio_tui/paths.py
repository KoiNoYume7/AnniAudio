"""Locations of the repo, binaries, configs and logs."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """The AnniAudio checkout this package lives in (tui/anniaudio_tui/ -> repo)."""
    return Path(__file__).resolve().parents[2]


def route_cli_path() -> Path:
    """The mixer executable.

    ANNI_ROUTE_CLI overrides; otherwise the Release build, then the Debug build.
    The returned path may not exist (not built yet); callers report that.
    """
    override = os.environ.get("ANNI_ROUTE_CLI")
    if override:
        return Path(override)
    root = repo_root()
    for config in ("Release", "Debug"):
        candidate = root / "build" / "bin" / config / "route_cli.exe"
        if candidate.exists():
            return candidate
    return root / "build" / "bin" / "Release" / "route_cli.exe"


def build_dir() -> Path:
    return Path(os.environ.get("ANNI_BUILD_DIR", repo_root() / "build"))


def live_config_path() -> Path:
    return repo_root() / "config" / "mixers" / "main.json"


def live_log_path() -> Path:
    return repo_root() / "logs" / "mixer.log"


DEFAULT_PORT = 8850
