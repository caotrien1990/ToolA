"""P3 (restart-race R1-B): recoverable boot traceback for the windowless daemon.

The High-IL launcher spawns pythonw orchestrator_server.py with CREATE_NO_WINDOW
and, before this fix, NO stdout/stderr redirection -- a boot that died before
logging setup left zero recoverable trace (the 2026-12-03 outage's silent boots).
This module gives the child a real per-boot file for stdout/stderr, arms
faulthandler against native crashes (the 0xC0000005 precedent), and installs a
sys.excepthook so an uncaught exception is written to BOTH the boot log and the
main orchestrator.log. It is stdlib-only and imported by the server BEFORE its
heavy local imports, so a failure in those imports is still captured.

The launcher opens the per-boot file (see high_il_launch.open_boot_log) and passes
its path via ORCHESTRATOR_BOOT_LOG; the child re-opens that path in append mode so
faulthandler has a real OS-level file descriptor. A per-boot timestamped filename
avoids rotate-in-place WinError 32 when a previous boot's handle is still open.
"""
from __future__ import annotations

import faulthandler
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

_BOOT_HANDLE = None
_BOOT_PATH = None
_PREV_EXCEPTHOOK = None


def _resolve_boot_path() -> Path | None:
    env = os.environ.get("ORCHESTRATOR_BOOT_LOG")
    if env:
        return Path(env)
    here = Path(__file__).resolve().parents[2]
    cache = here / ".orchestrator_cache"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return cache / f"server_boot_{stamp}_{os.getpid()}.log"


def install_boot_traceback(boot_log_path: str | os.PathLike | None = None) -> Path | None:
    """Arm faulthandler + sys.excepthook against a real per-boot file.

    Returns the boot log path on success, or None when no file could be opened
    (the child then still runs; the launcher's redirect remains the backstop).
    Idempotent: a second call keeps the first handle.
    """
    global _BOOT_HANDLE, _BOOT_PATH, _PREV_EXCEPTHOOK
    if _BOOT_HANDLE is not None:
        return _BOOT_PATH
    path = Path(boot_log_path) if boot_log_path else _resolve_boot_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return None
    _BOOT_HANDLE = handle
    _BOOT_PATH = path
    try:
        handle.write(
            f"===== boot traceback armed {datetime.now().isoformat(timespec='seconds')} "
            f"pid={os.getpid()} exe={sys.executable} =====\n")
        handle.flush()
    except OSError:
        pass
    try:
        faulthandler.enable(file=handle, all_threads=True)
    except (RuntimeError, ValueError, OSError):
        pass
    _PREV_EXCEPTHOOK = sys.excepthook
    sys.excepthook = _excepthook
    return path


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    if _BOOT_HANDLE is not None:
        try:
            _BOOT_HANDLE.write(text)
            _BOOT_HANDLE.flush()
        except OSError:
            pass
    try:
        import logging
        logging.getLogger("orchestrator.boot").critical(
            "uncaught exception during boot:\n%s", text)
    except Exception:
        pass
    if _PREV_EXCEPTHOOK is not None:
        try:
            _PREV_EXCEPTHOOK(exc_type, exc_value, exc_tb)
        except Exception:
            pass


def boot_log_path() -> Path | None:
    return _BOOT_PATH