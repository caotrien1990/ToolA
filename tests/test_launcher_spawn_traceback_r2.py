"""R2-M2/M3 (restart-race): spawn-failure traceback + startup faulthandler.

M2: a spawn failure must keep the ORIGINAL exception (no UnboundLocalError from
the finally block) and leave its traceback in the diagnostic handle that actually
opened (the fallback when the primary cache dir is unavailable). The top-level
main() handler must route its FATAL traceback to a fallback location when the
primary launcher log cannot be written. Exactly one spawn attempt, no retry.

M3: a NATIVE crash during an early server import (before install_boot_traceback
runs) must still leave "Fatal Python error" + file:line in the boot log, via
PYTHONFAULTHANDLER=1 set by the launcher FROM INTERPRETER STARTUP. The crash is
injected at orchestrator_server.py line 41 in a scratch clone; the child is a
REAL pythonw spawned through launch_server (never the live daemon).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from orchestrator.lifecycle import high_il_launch
from orchestrator.lifecycle.console_warp import CREATE_NO_WINDOW

ROOT = Path(__file__).resolve().parent.parent
REAL_PYW = ROOT / "venv312" / "Scripts" / "pythonw.exe"
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _blocked_candidate(tmp_path: Path) -> Path:
    # A FILE where the candidate's parent dir should be -> mkdir raises OSError.
    block = tmp_path / "blocked_primary"
    block.write_text("not a dir", encoding="utf-8")
    return block / "server_boot_test.log"


def _crash_clone_server(tmp_path: Path) -> Path:
    root = tmp_path / "srvclone"
    root.mkdir()
    src = (ROOT / "orchestrator_server.py").read_bytes().decode("utf-8")
    lines = src.splitlines(keepends=True)
    assert lines[40].startswith("from aiohttp import web"), "line 41 drifted"
    lines[40] = "import faulthandler; faulthandler._sigsegv()  # R2-M3 injected crash\n"
    (root / "orchestrator_server.py").write_bytes("".join(lines).encode("utf-8"))
    return root


# ---------------------------------------------------------------- M2


def test_spawn_failure_keeps_original_exception_and_fallback_traceback(tmp_path):
    fallback = tmp_path / "fb" / "server_boot_test.log"
    candidates = [_blocked_candidate(tmp_path), fallback]
    missing_exe = tmp_path / "no_such_pythonw.exe"
    real_run = subprocess.run
    calls = []

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_run(*args, **kwargs)

    with mock.patch.object(high_il_launch, "_boot_log_candidates",
                           return_value=candidates), \
         mock.patch("orchestrator.lifecycle.console_warp.has_console",
                    return_value=False), \
         mock.patch.object(high_il_launch.subprocess, "run", side_effect=spy):
        with pytest.raises(FileNotFoundError) as excinfo:
            high_il_launch.launch_server(tmp_path, missing_exe)
    # ORIGINAL exception preserved (pre-fix: UnboundLocalError on 'rc').
    # Windows CreateProcess FileNotFoundError carries no filename in str();
    # the ORIGINAL exception identity is proven by the args line in the log.
    assert excinfo.value.winerror == 2
    assert len(calls) == 1, "exactly one spawn attempt, no child retry"
    text = fallback.read_text(encoding="utf-8", errors="replace")
    assert "[launcher-spawn-error]" in text
    assert "FileNotFoundError" in text
    assert "Traceback" in text
    assert "UnboundLocalError" not in text
    assert "<spawn failed>" in text


def test_both_logs_unavailable_fail_before_spawn_zero_child(tmp_path):
    (tmp_path / "second").mkdir()
    candidates = [_blocked_candidate(tmp_path),
                  _blocked_candidate(tmp_path / "second")]
    with mock.patch.object(high_il_launch, "_boot_log_candidates",
                           return_value=candidates), \
         mock.patch.object(high_il_launch.subprocess, "run") as run:
        rc = high_il_launch.launch_server(tmp_path, REAL_PYW)
    assert rc == 1
    run.assert_not_called()


def test_main_fatal_traceback_routes_to_fallback_when_primary_unavailable(
        tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    # Primary launcher log AND first boot candidate are blocked by a file.
    (root / ".orchestrator_cache").write_text("not a dir", encoding="utf-8")
    fb = tmp_path / "fb"
    monkeypatch.setenv("LOCALAPPDATA", str(fb))
    monkeypatch.setattr(high_il_launch, "root_dir", lambda: root)

    def boom():
        raise RuntimeError("RRFIX_M2_SENTINEL launcher failure")

    monkeypatch.setattr(high_il_launch, "run_orchestrator", boom)
    with pytest.raises(RuntimeError, match="RRFIX_M2_SENTINEL"):
        high_il_launch.main([])
    landed = list(fb.rglob("server_boot_*.log"))
    assert landed, "FATAL traceback did not reach any fallback location"
    text = landed[0].read_text(encoding="utf-8", errors="replace")
    assert "[FATAL] launcher exception" in text
    assert "RRFIX_M2_SENTINEL" in text
    assert "Traceback" in text


@pytest.mark.skipif(os.name != "nt", reason="requires real Windows sharing lock")
@pytest.mark.parametrize("argv", [[], ["--force"]], ids=["normal", "force"])
@pytest.mark.parametrize(
    "initial,locked", [("stale", True), ("", True), ("stale", False)],
    ids=["stale-nonempty-locked", "empty-locked", "stale-nonempty-writable"],
)
def test_main_current_traceback_not_stale_primary_controls_fallback(
        tmp_path, monkeypatch, argv, initial, locked):
    import ctypes
    from ctypes import wintypes

    root = tmp_path / "root"
    primary = root / ".orchestrator_cache" / "high_il_start.log"
    primary.parent.mkdir(parents=True)
    primary.write_text(initial, encoding="utf-8")
    fallback = tmp_path / "distinct-fallback" / "server_boot_control.log"
    candidates = mock.Mock(return_value=[_blocked_candidate(tmp_path), fallback])
    monkeypatch.setattr(high_il_launch, "root_dir", lambda: root)
    monkeypatch.setattr(high_il_launch, "_boot_log_candidates", candidates)
    original = RuntimeError("RRFIX_R3_CURRENT_TRACEBACK_SENTINEL")

    def boom():
        raise original

    monkeypatch.setattr(high_il_launch, "run_orchestrator", boom)
    monkeypatch.setattr(high_il_launch, "run_force", boom)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = None
    try:
        if locked:
            # A real exclusive OS handle: stale bytes remain visible to stat(),
            # but append cannot open the file. No mocked write or ACL assumption.
            handle = kernel32.CreateFileW(str(primary), 0x80000000, 0, None,
                                          3, 0x80, None)
            assert handle != wintypes.HANDLE(-1).value, ctypes.WinError(
                ctypes.get_last_error())
            assert primary.stat().st_size == len(initial)
            with pytest.raises(PermissionError):
                with primary.open("a", encoding="utf-8"):
                    pass
        with pytest.raises(RuntimeError) as excinfo:
            high_il_launch.main(argv)
        assert excinfo.value is original, "preserve original exception identity"
    finally:
        if handle is not None and handle != wintypes.HANDLE(-1).value:
            assert kernel32.CloseHandle(handle), ctypes.WinError(
                ctypes.get_last_error())

    primary_text = primary.read_text(encoding="utf-8")
    if locked:
        assert primary_text == initial, "the current traceback never reached primary"
        candidates.assert_called_once_with(root)
        text = fallback.read_text(encoding="utf-8")
    else:
        candidates.assert_not_called()
        assert not fallback.exists(), "successful primary must not duplicate traceback"
        text = primary_text
        assert text.startswith(initial)
    assert "[FATAL] launcher exception" in text
    assert "Traceback (most recent call last)" in text
    assert "RuntimeError: RRFIX_R3_CURRENT_TRACEBACK_SENTINEL" in text


@pytest.mark.parametrize("failure", ["write", "close", "short"])
def test_append_log_reports_current_write_and_close_failure(tmp_path, failure):
    line = "RRFIX_R3_WRITE_RESULT"
    handle = mock.MagicMock()
    handle.__enter__.return_value = handle
    handle.write.return_value = len(line) + (0 if failure == "short" else 1)
    if failure == "write":
        handle.write.side_effect = OSError("write failed")
    if failure == "close":
        handle.__exit__.side_effect = OSError("close/flush failed")
    with mock.patch.object(Path, "open", return_value=handle):
        assert high_il_launch.append_log(tmp_path / "log.txt", line) is False


@pytest.mark.parametrize("available", [True, False], ids=["fallback", "all-blocked"])
def test_main_failed_primary_close_uses_fallback_and_preserves_exception(
        tmp_path, monkeypatch, available):
    root = tmp_path / "root"
    primary = root / ".orchestrator_cache" / "high_il_start.log"
    fallback = tmp_path / "distinct-fallback.log"
    candidates = [_blocked_candidate(tmp_path)]
    if available:
        candidates.append(fallback)
    monkeypatch.setattr(high_il_launch, "root_dir", lambda: root)
    monkeypatch.setattr(high_il_launch, "_boot_log_candidates", lambda _: candidates)
    original = RuntimeError("RRFIX_R3_CLOSE_SENTINEL")

    def boom():
        raise original

    monkeypatch.setattr(high_il_launch, "run_orchestrator", boom)
    real_open = Path.open
    primary_handle = mock.MagicMock()
    primary_handle.__enter__.return_value = primary_handle
    primary_handle.write.side_effect = len
    primary_handle.__exit__.side_effect = OSError("close/flush failed")

    def open_control(path, *args, **kwargs):
        if path == primary:
            return primary_handle
        return real_open(path, *args, **kwargs)

    with mock.patch.object(Path, "open", new=open_control):
        with pytest.raises(RuntimeError) as excinfo:
            high_il_launch.main([])
    assert excinfo.value is original
    primary_handle.write.assert_called_once()
    primary_handle.__exit__.assert_called_once()
    if available:
        text = fallback.read_text(encoding="utf-8")
        assert "Traceback (most recent call last)" in text
        assert "RuntimeError: RRFIX_R3_CLOSE_SENTINEL" in text
    else:
        assert not fallback.exists()


@pytest.mark.parametrize("failure", ["flush", "close"])
def test_spawn_exception_survives_boot_log_flush_or_close_failure(
        tmp_path, monkeypatch, failure):
    root = tmp_path / "root"
    root.mkdir()
    primary = root / ".orchestrator_cache" / "high_il_start.log"
    boot_log = tmp_path / "boot.log"
    original = FileNotFoundError(2, "RRFIX_R4_SPAWN_SENTINEL")

    class FaultyHandle:
        def __init__(self):
            self.text = ""
            self.close_calls = 0

        def write(self, text):
            self.text += text
            return len(text)

        def flush(self):
            if failure == "flush":
                raise OSError("flush failed")

        def close(self):
            self.close_calls += 1
            if failure == "close":
                raise OSError("close failed")

    handle = FaultyHandle()
    monkeypatch.setattr(high_il_launch, "root_dir", lambda: root)
    monkeypatch.setattr(
        high_il_launch, "open_boot_log",
        lambda _: (handle, boot_log, ""))
    monkeypatch.setattr(
        high_il_launch, "run_orchestrator",
        lambda: high_il_launch.launch_server(root, Path("missing.exe")))
    monkeypatch.setattr(
        high_il_launch, "child_creationflags", lambda _: 0)
    monkeypatch.setattr(
        high_il_launch, "child_startupinfo", lambda: None)
    with mock.patch.object(
            high_il_launch.subprocess, "run", side_effect=original) as spawn:
        with pytest.raises(FileNotFoundError) as excinfo:
            high_il_launch.main([])

    assert excinfo.value is original
    spawn.assert_called_once()
    assert handle.close_calls == 1
    text = primary.read_text(encoding="utf-8")
    assert "[FATAL] launcher exception" in text
    assert "FileNotFoundError" in text
    assert "RRFIX_R4_SPAWN_SENTINEL" in text


# ---------------------------------------------------------------- M3


def test_native_crash_before_install_leaves_stack_via_launcher_env(tmp_path):
    root = _crash_clone_server(tmp_path)
    with mock.patch("orchestrator.lifecycle.console_warp.has_console",
                    return_value=False):
        rc = high_il_launch.launch_server(root, REAL_PYW)
    assert rc != 0
    logs = list((root / ".orchestrator_cache").glob("server_boot_*.log"))
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8", errors="replace")
    assert "Fatal Python error" in text, "startup faulthandler did not arm"
    assert "orchestrator_server.py" in text
    assert "line 41" in text, "stack must name the injected crash line"


def test_negative_control_without_env_no_stack(tmp_path):
    root = _crash_clone_server(tmp_path)
    env = dict(os.environ)
    env.pop("PYTHONFAULTHANDLER", None)
    env["PYTHONUNBUFFERED"] = "1"
    boot = tmp_path / "neg_control.log"
    with open(boot, "a", encoding="utf-8") as fh:
        proc = subprocess.run(
            [str(REAL_PYW), str(root / "orchestrator_server.py")],
            cwd=str(root), env=env, stdout=fh, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW, timeout=60)
    assert proc.returncode != 0
    text = boot.read_text(encoding="utf-8", errors="replace")
    assert "Fatal Python error" not in text


def test_launcher_env_and_windowless_pins(tmp_path):
    with mock.patch("orchestrator.lifecycle.console_warp.has_console",
                    return_value=False), \
         mock.patch.object(high_il_launch.subprocess, "run") as run:
        run.return_value = mock.Mock(returncode=0)
        rc = high_il_launch.launch_server(tmp_path, REAL_PYW)
    assert rc == 0
    assert run.call_count == 1
    kwargs = run.call_args.kwargs
    env = kwargs["env"]
    assert env.get("PYTHONFAULTHANDLER") == "1"
    assert env.get("PYTHONUNBUFFERED") == "1"
    assert env.get("ORCHESTRATOR_BOOT_LOG")
    assert kwargs["args"][0].endswith("pythonw.exe")
    assert kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["stdout"] is not None
    flags = kwargs["creationflags"]
    assert flags & CREATE_NO_WINDOW
    assert not flags & DETACHED_PROCESS
    assert not flags & CREATE_BREAKAWAY_FROM_JOB