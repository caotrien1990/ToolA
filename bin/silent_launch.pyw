"""silent_launch.pyw - windowless launcher for scheduled-task PowerShell workers.

Runs the target .ps1 (argv[1]) with optional forwarded arguments (argv[2:])
under powershell.exe with CREATE_NO_WINDOW (0x08000000) so Windows 11 Default
Terminal (WindowsTerminal.exe -Embedding) is never allocated.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000


def _log(line: str) -> None:
    try:
        log_path = Path(__file__).resolve().parent.parent / ".tmp" / "silent_launch.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    worker = sys.argv[1]
    extra_args = sys.argv[2:]
    stamp = datetime.now().isoformat(timespec="seconds")
    cmd = [
        r"C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        worker,
        *extra_args,
    ]
    try:
        rc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        ).returncode
    except Exception as exc:
        _log(f"{stamp} target={worker} launch_error={exc!r}")
        return 1
    _log(f"{stamp} target={worker} exit={rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())