"""Direct pythonw High-IL launcher — no cmd.exe, no start /b.

Task Scheduler action is:
  pythonw.exe -m orchestrator.lifecycle.high_il_launch
  pythonw.exe -m orchestrator.lifecycle.high_il_launch --force

The launcher process is the scheduled-task job owner. It stop-gates with
CREATE_NO_WINDOW, probes /livez in a daemon thread (no untitled start /b),
then waits on pythonw orchestrator_server.py without DETACHED_PROCESS or
CREATE_BREAKAWAY_FROM_JOB so schtasks /end still owns the server.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from orchestrator.lifecycle.as_bat_helpers import (
    cmd_probe_livez,
    run_hidden,
)
from orchestrator.lifecycle.console_warp import (
    child_creationflags,
    child_startupinfo,
    ensure_hidden_console,
)


DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

HIGH_IL_ENV = {
    "ORCH_SEM_READ": "48",
    "ORCH_SEM_COMMAND": "24",
    "ORCH_SEM_GIT": "16",
    "ORCH_SEM_SUBPROCESS": "16",
    "ORCH_SEM_TEST": "6",
    "ORCH_SEM_BROWSER": "2",
    "ORCH_SEM_BACKUP": "4",
    "ORCH_GLOBAL_CAP": "96",
    "ORCH_FAIR_ANONYMOUS_QUOTA": "32",
    "ORCH_FAIR_MAX_WAITERS_PER_PRINCIPAL": "256",
    "ORCH_FAIR_READ_IO_QUOTA": "16",
    "ORCH_FAIR_SEARCH_QUOTA": "12",
    "ORCH_FAIR_COMMAND_QUOTA": "8",
    "ORCH_FAIR_GIT_QUOTA": "8",
    "ORCH_FAIR_TEST_QUOTA": "4",
    "ORCH_FAIR_BACKUP_QUOTA": "2",
    "ORCH_FAIR_COUNCIL_PROVIDER_QUOTA": "8",
    "ORCH_FAIR_ANONYMOUS_READ_IO_QUOTA": "32",
    "ORCH_FAIR_ANONYMOUS_SEARCH_QUOTA": "24",
    "ORCH_FAIR_ANONYMOUS_COMMAND_QUOTA": "16",
    "ORCH_FAIR_ANONYMOUS_GIT_QUOTA": "12",
    "ORCH_FAIR_ANONYMOUS_TEST_QUOTA": "6",
    "ORCH_FAIR_ANONYMOUS_BACKUP_QUOTA": "4",
    "ORCH_FAIR_ANONYMOUS_COUNCIL_PROVIDER_QUOTA": "16",
    "ORCH_EXEC_READ_IO_QUEUE_WAIT_SECONDS": "15",
    "ORCH_EXEC_SEARCH_QUEUE_WAIT_SECONDS": "15",
    "ORCH_EXEC_COMMAND_QUEUE_WAIT_SECONDS": "20",
    "ORCH_EXEC_GIT_QUEUE_WAIT_SECONDS": "20",
    "ORCH_EXEC_TEST_QUEUE_WAIT_SECONDS": "30",
    "ORCH_EXEC_BACKUP_QUEUE_WAIT_SECONDS": "30",
    "ORCH_EXEC_COUNCIL_PROVIDER_QUEUE_WAIT_SECONDS": "30",
    "ORCH_EXEC_READ_IO_WORKERS": "48",
    "ORCH_EXEC_READ_IO_QUEUE": "192",
    "ORCH_EXEC_SEARCH_WORKERS": "32",
    "ORCH_EXEC_SEARCH_QUEUE": "128",
    "ORCH_EXEC_COMMAND_WORKERS": "24",
    "ORCH_EXEC_COMMAND_QUEUE": "96",
    "ORCH_EXEC_GIT_WORKERS": "20",
    "ORCH_EXEC_GIT_QUEUE": "80",
    "ORCH_EXEC_TEST_WORKERS": "8",
    "ORCH_EXEC_TEST_QUEUE": "24",
    "ORCH_EXEC_COUNCIL_PROVIDER_WORKERS": "24",
    "ORCH_EXEC_COUNCIL_PROVIDER_QUEUE": "96",
    "ORCH_EXEC_BACKUP_WORKERS": "4",
    "ORCH_EXEC_BACKUP_QUEUE": "12",
    "ORCH_DEFAULT_EXECUTOR_WORKERS": "56",
    "ORCH_PHASE_TIMING": "1",
    "ORCH_LOCK_HOLDER_TRACE": "1",
}


def root_dir() -> Path:
    return Path(__file__).resolve().parents[2]


def apply_env(root: Path) -> None:
    for key, value in HIGH_IL_ENV.items():
        os.environ[key] = value
    os.chdir(root)


def py_exes(root: Path) -> tuple[Path, Path]:
    py = root / "venv312" / "Scripts" / "python.exe"
    pyw = root / "venv312" / "Scripts" / "pythonw.exe"
    if not py.is_file():
        py = Path("python.exe")
    if not pyw.is_file():
        pyw = Path("pythonw.exe")
    return py, pyw


def append_log(log: Path, line: str) -> bool:
    """Report success only after the current append has flushed and closed."""
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            written = handle.write(line + "\n")
        return written == len(line) + 1
    except OSError:
        return False


def wipe_pycache(root: Path) -> None:
    target = root / "__pycache__"
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def stop_gate(root: Path, pyw: Path, log: Path, clear_timeout: int) -> int:
    script = root / "restart_orchestrator.py"
    argv = [str(pyw), str(script), "--clear-timeout", str(clear_timeout)]
    try:
        result = run_hidden(argv, timeout=float(clear_timeout) + 40.0)
    except subprocess.TimeoutExpired:
        append_log(log, "[FAIL] stop gate timeout")
        return 1
    if result.stdout:
        append_log(log, result.stdout.rstrip("\n"))
    if result.stderr:
        append_log(log, result.stderr.rstrip("\n"))
    return int(result.returncode)


def start_probe(log: Path) -> None:
    args = argparse.Namespace(log=str(log), timeout_s=120, mode="advisory")
    thread = threading.Thread(
        target=cmd_probe_livez,
        args=(args,),
        name="probe-livez",
        daemon=True,
    )
    thread.start()


def _boot_log_candidates(root: Path) -> list[Path]:
    """Per-boot timestamped boot-log locations, primary first.

    A unique filename per boot avoids rotate-in-place WinError 32 when a previous
    boot's handle is still open. The fallback diagnostic location is used only if
    the primary cache dir cannot be opened.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"server_boot_{stamp}_{os.getpid()}.log"
    candidates = [root / ".orchestrator_cache" / name]
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP")
    if local:
        candidates.append(Path(local) / "ToolA_orchestrator_boot" / name)
    candidates.append(Path(os.environ.get("ProgramData", r"C:\ProgramData"))
                      / "ToolA_orchestrator_boot" / name)
    return candidates


def open_boot_log(root: Path):
    """Open the per-boot append log BEFORE spawning the server child.

    Returns (handle, path, marker). If no location can be opened, returns
    (None, None, marker) and the caller MUST fail before spawn -- never run the
    child unredirected. ``marker`` records a fallback path for the terminal status.
    """
    candidates = _boot_log_candidates(root)
    marker = ""
    for index, path in enumerate(candidates):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(path, "a", encoding="utf-8", buffering=1)
        except OSError:
            continue
        if index > 0:
            marker = f"[boot-log-fallback] {path}"
        return handle, path, marker
    return None, None, "[boot-log-unavailable] no diagnostic location could be opened"


def launch_server(root: Path, pyw: Path) -> int:
    # Browser navigation is a user UI action, not a server lifecycle side effect.
    # Never let scheduled-task/logon/restart paths open /council. Users can open the
    # stable :8083 URL explicitly; test/CI helpers often use random ports.
    env = dict(os.environ)
    env.pop("ORCHESTRATOR_OPEN_COUNCIL_TAB", None)
    # P3: redirect the windowless child's stdout/stderr to a per-boot file opened
    # BEFORE spawn, so a boot that dies before logging setup still leaves a
    # recoverable traceback. Keep pythonw + CREATE_NO_WINDOW (no DETACHED/BREAKAWAY,
    # no cmd.exe). If no boot log can be opened, fail BEFORE spawn -- never run the
    # child unredirected, and never retry a second spawn after a late OSError.
    handle, boot_path, marker = open_boot_log(root)
    if handle is None:
        append_log(root / ".orchestrator_cache" / "high_il_start.log",
                   f"[FAIL] {marker}; refusing to spawn unredirected")
        return 1
    if marker:
        append_log(root / ".orchestrator_cache" / "high_il_start.log", marker)
    env["ORCHESTRATOR_BOOT_LOG"] = str(boot_path)
    env["PYTHONUNBUFFERED"] = "1"
    # R2-M3: arm faulthandler FROM INTERPRETER STARTUP so a native crash during
    # an early import (before install_boot_traceback runs) still leaves a stack.
    # Measured: pythonw + CREATE_NO_WINDOW + PYTHONFAULTHANDLER=1 + stdout=file
    # -> rc=3 with "Fatal Python error" + correct file:line in the boot log;
    # without it the same crash leaves 0 bytes. boot_traceback.install later
    # re-enables faulthandler against the same file handle (idempotent).
    env["PYTHONFAULTHANDLER"] = "1"
    operation_id = env.get("ORCHESTRATOR_OPERATION_ID", "")
    start_ts = datetime.now().isoformat(timespec="seconds")
    try:
        handle.write(
            f"===== boot {start_ts} operation_id={operation_id or '<none>'} "
            f"launcher_pid={os.getpid()} executable={pyw} =====\n")
        handle.flush()
    except OSError:
        pass
    kwargs: dict = {
        "args": [str(pyw), str(root / "orchestrator_server.py")],
        "cwd": str(root),
        "check": False,
        "env": env,
        "stdout": handle,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = child_creationflags(0)
        kwargs["startupinfo"] = child_startupinfo()
    rc = None
    spawn_failed = False
    try:
        rc = int(subprocess.run(**kwargs).returncode)
    except BaseException:
        spawn_failed = True
        # Preserve the spawn exception even if diagnostic writes or flushes fail.
        import traceback
        try:
            handle.write("[launcher-spawn-error] " + traceback.format_exc())
            handle.flush()
        except BaseException:
            pass
        raise
    finally:
        end_ts = datetime.now().isoformat(timespec="seconds")
        try:
            rc_text = str(rc) if rc is not None else "<spawn failed>"
            handle.write(f"===== boot end {end_ts} returncode={rc_text} =====\n")
            handle.flush()
        except BaseException:
            pass
        try:
            handle.close()
        except BaseException:
            if not spawn_failed:
                raise
    return rc


def run_orchestrator() -> int:
    ensure_hidden_console()
    root = root_dir()
    apply_env(root)
    log = root / ".orchestrator_cache" / "high_il_start.log"
    append_log(log, f"===== {datetime.now().isoformat(timespec='seconds')} high_il_launch start =====")
    wipe_pycache(root)
    _py, pyw = py_exes(root)
    append_log(log, f"[2] restart_orchestrator.py strict stop via {pyw}")
    kill_rc = stop_gate(root, pyw, log, 20)
    append_log(log, f"[2] stop_gate_rc={kill_rc}")
    if kill_rc != 0:
        append_log(log, f"[FAIL] strict stop gate blocked launch rc={kill_rc}")
        return kill_rc
    append_log(log, "[3] launch scheduler-owned pythonw orchestrator_server.py")
    start_probe(log)
    server_rc = launch_server(root, pyw)
    append_log(log, f"[4] server boot log: {os.environ.get('ORCHESTRATOR_BOOT_LOG', '<unavailable>')}")
    append_log(log, f"[5] scheduler-owned server exited rc={server_rc}")
    return server_rc


def run_force() -> int:
    ensure_hidden_console()
    root = root_dir()
    os.chdir(root)
    log = root / ".orchestrator_cache" / "force_restart.log"
    append_log(log, f"===== {datetime.now().isoformat(timespec='seconds')} force_restart =====")
    _py, pyw = py_exes(root)
    append_log(log, "[1] High-IL restart_orchestrator.py --clear-timeout 25")
    kill_rc = stop_gate(root, pyw, log, 25)
    append_log(log, f"[1] stop_gate_rc={kill_rc}")
    if kill_rc != 0:
        append_log(log, f"[FAIL] stop gate blocked ForceRestart rc={kill_rc}")
        return kill_rc
    append_log(log, "[2] schtasks /run ToolA_Orchestrator")
    try:
        result = run_hidden(["schtasks", "/run", "/tn", "ToolA_Orchestrator"], timeout=20)
    except subprocess.TimeoutExpired:
        append_log(log, "[FAIL] schtasks /run timeout")
        return 1
    append_log(log, f"[2] run_rc={result.returncode}")
    return int(result.returncode)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    # P3: a launcher exception must be recoverable too, not a silent windowless
    # death. Record it to the launcher log and re-raise so the exit code stays non-zero.
    try:
        if "--force" in args:
            return run_force()
        return run_orchestrator()
    except BaseException:
        import traceback
        text = "[FATAL] launcher exception:\n" + traceback.format_exc()
        # File metadata can belong to an older run. Only a successful append
        # of THIS traceback (including close/flush) may suppress fallback.
        primary = root_dir() / ".orchestrator_cache" / "high_il_start.log"
        if not append_log(primary, text):
            for cand in _boot_log_candidates(root_dir()):
                if append_log(cand, text):
                    break
        raise


if __name__ == "__main__":
    raise SystemExit(main())
