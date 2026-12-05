"""P3 (restart-race R1-B): a boot failure leaves a recoverable traceback.

These spawn a REAL child interpreter (never the live daemon, never a restart) in a
scratch dir and assert the traceback lands in the per-boot log:
  * an exception raised BEFORE logging setup is captured by the excepthook;
  * a native crash (faulthandler) leaves a stack in the file;
  * the launcher redirects stdout/stderr to the boot log and fails before spawn
    when no log can be opened (exactly one child spawn).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.lifecycle import high_il_launch

ROOT = Path(__file__).resolve().parent.parent


def _child_env(boot_log: Path) -> dict:
    env = dict(os.environ)
    for k in ("ORCHESTRATOR_HOME", "ORCHESTRATOR_PROJECT", "ORCHESTRATOR_PROJECT_PATH",
              "PYTHONHOME", "ORCH_LOCK_HOLDER_TRACE"):
        env.pop(k, None)
    env["PYTHONPATH"] = str(ROOT)
    env["ORCHESTRATOR_BOOT_LOG"] = str(boot_log)
    env["PYTHONUNBUFFERED"] = "1"
    env["ORCHESTRATOR_SESSIONS_DB"] = str(boot_log.parent / "unused_sessions.db")
    return env


class TestServerBootTraceback(unittest.TestCase):
    def test_pre_logging_exception_lands_in_boot_log(self):
        with tempfile.TemporaryDirectory() as td:
            boot = Path(td) / "server_boot_test.log"
            code = (
                "from orchestrator.lifecycle.boot_traceback import install_boot_traceback\n"
                "install_boot_traceback()\n"
                "raise RuntimeError('RRFIX_BOOT_SENTINEL pre-logging failure')\n"
            )
            proc = subprocess.run([sys.executable, "-B", "-c", code],
                                  env=_child_env(boot), capture_output=True,
                                  text=True, timeout=60, cwd=str(ROOT))
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(boot.exists(), "boot log was not created")
            text = boot.read_text(encoding="utf-8", errors="replace")
            self.assertIn("RRFIX_BOOT_SENTINEL", text)
            self.assertIn("Traceback", text)

    def test_faulthandler_native_crash_lands_in_boot_log(self):
        with tempfile.TemporaryDirectory() as td:
            boot = Path(td) / "server_boot_crash.log"
            code = (
                "from orchestrator.lifecycle.boot_traceback import install_boot_traceback\n"
                "install_boot_traceback()\n"
                "import faulthandler\n"
                "faulthandler._sigsegv()\n"
            )
            proc = subprocess.run([sys.executable, "-B", "-c", code],
                                  env=_child_env(boot), capture_output=True,
                                  text=True, timeout=60, cwd=str(ROOT))
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(boot.exists(), "boot log was not created")
            text = boot.read_text(encoding="utf-8", errors="replace")
            self.assertIn("Fatal Python error", text)

    def test_launcher_redirects_and_single_spawn(self):
        # The launcher opens the boot log BEFORE spawn and passes stdout=file,
        # stderr=STDOUT; exactly one subprocess.run call (no second spawn after a
        # late OSError).
        with mock.patch("orchestrator.lifecycle.console_warp.has_console", return_value=False), \
             mock.patch.object(high_il_launch.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0)
            rc = high_il_launch.launch_server(ROOT, Path("pythonw.exe"))
        self.assertEqual(rc, 0)
        self.assertEqual(run.call_count, 1)
        kwargs = run.call_args.kwargs
        self.assertIsNotNone(kwargs.get("stdout"))
        self.assertEqual(kwargs.get("stderr"), subprocess.STDOUT)

    def test_launcher_fail_before_spawn_when_no_log(self):
        with mock.patch.object(high_il_launch, "open_boot_log",
                               return_value=(None, None, "[boot-log-unavailable]")), \
             mock.patch.object(high_il_launch.subprocess, "run") as run:
            rc = high_il_launch.launch_server(ROOT, Path("pythonw.exe"))
        self.assertEqual(rc, 1)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()